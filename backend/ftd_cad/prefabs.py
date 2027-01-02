"""Prefab/subobject metadata inspection and a bounded in-memory session store (D20 Part 1)."""

from __future__ import annotations

import copy
import json
import math
import threading
import uuid
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .blueprint import parse_blueprint_data
from .catalog import Catalog

PREFAB_KINDS = ("prefab", "subobject", "default_prefab", "mod_prefab")
VALID_SOURCE_KINDS = ("prefab", "subobject", "default_prefab", "mod_prefab", "session", "upload")
MAX_PREFAB_STORE_ENTRIES = 32
MAX_PREFAB_ENTRY_BYTES = 64 * 1024 * 1024
MAX_PREFAB_STORE_BYTES = 128 * 1024 * 1024

_UNIT_QUATERNION_TOLERANCE = 1e-3


class PrefabValidationError(ValueError):
    """Raised when prefab bytes or metadata fail validation."""


class PrefabTooLargeError(ValueError):
    """Raised when prefab bytes exceed a configured size cap."""


def _format_utc_now_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _coerce_bytes(raw_bytes: Any) -> bytes:
    if isinstance(raw_bytes, bytes):
        return raw_bytes
    if isinstance(raw_bytes, (bytearray, memoryview)):
        return bytes(raw_bytes)
    raise PrefabValidationError("Prefab payload must be bytes, bytearray, or memoryview.")


def _normalize_source_kind(source_kind: Any) -> str:
    if not isinstance(source_kind, str):
        raise PrefabValidationError(
            f"Invalid prefab source_kind: {source_kind!r} (expected string)."
        )
    normalized = source_kind.strip().lower()
    if normalized not in VALID_SOURCE_KINDS:
        raise PrefabValidationError(f"Invalid prefab source_kind: {source_kind!r}.")
    return normalized


def _parse_float_vector(raw: Any, count: int, default: list[float]) -> list[float]:
    """Parse an FtD vector/quat field into exactly `count` finite floats, or raise."""
    if raw is None:
        return list(default)
    if isinstance(raw, str):
        parts = raw.split(",")
        if len(parts) != count:
            raise PrefabValidationError(f"Malformed vector field: expected {count} comma-separated values.")
        try:
            values = [float(part) for part in parts]
        except ValueError as exc:
            raise PrefabValidationError(f"Malformed vector field: {exc}") from exc
    elif isinstance(raw, (list, tuple)):
        if len(raw) != count:
            raise PrefabValidationError(f"Malformed vector field: expected {count} values.")
        values = []
        for item in raw:
            if isinstance(item, bool):
                raise PrefabValidationError("Malformed vector field: boolean values are not numbers.")
            try:
                values.append(float(item))
            except (TypeError, ValueError) as exc:
                raise PrefabValidationError(f"Malformed vector field: {exc}") from exc
    elif isinstance(raw, dict):
        keys = ("x", "y", "z") if count == 3 else ("x", "y", "z", "w")
        values = []
        for i, key in enumerate(keys):
            item = raw.get(key, default[i])
            if isinstance(item, bool):
                raise PrefabValidationError("Malformed vector field: boolean values are not numbers.")
            try:
                values.append(float(item))
            except (TypeError, ValueError) as exc:
                raise PrefabValidationError(f"Malformed vector field: {exc}") from exc
    else:
        raise PrefabValidationError(f"Malformed vector field of type {type(raw).__name__}.")
    if not all(math.isfinite(value) for value in values):
        raise PrefabValidationError("Vector field contains non-finite values.")
    return values


def _parse_persistent_sub_object_index(raw: Any) -> int:
    if raw is None:
        return -1
    if isinstance(raw, bool):
        raise PrefabValidationError("PersistentSubObjectIndex must be an integer, not a boolean.")
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        stripped = raw.strip()
        try:
            return int(stripped)
        except ValueError as exc:
            raise PrefabValidationError(f"Malformed PersistentSubObjectIndex: {exc}") from exc
    raise PrefabValidationError(
        f"PersistentSubObjectIndex must be an integer, got {type(raw).__name__}."
    )


def _is_unit_quaternion(rotation: list[float]) -> bool:
    return abs(sum(component * component for component in rotation) - 1.0) <= _UNIT_QUATERNION_TOLERANCE


def _walk_construct(node: dict[str, Any]) -> tuple[int, int, int, bool, bool]:
    """Return (block_count, descendant_sc_count, subtree_total_blocks, has_block_data, has_non_zero_bci)."""
    blp = node.get("BLP")
    block_count = len(blp) if isinstance(blp, (list, tuple)) else 0

    block_data = node.get("BlockData")
    has_block_data = isinstance(block_data, str) and bool(block_data.strip())

    has_non_zero_bci = False
    bci = node.get("BCI")
    if isinstance(bci, (list, tuple)):
        for item in bci:
            if isinstance(item, bool):
                continue
            try:
                if int(item) != 0:
                    has_non_zero_bci = True
                    break
            except (TypeError, ValueError):
                continue

    scs_raw = node.get("SCs")
    descendant_sc_count = 0
    subtree_total_blocks = block_count
    child_has_block_data = False
    child_has_non_zero_bci = False
    if scs_raw is not None:
        if not isinstance(scs_raw, (list, tuple)):
            raise PrefabValidationError("SCs must be a list of sub-construct objects.")
        for sc in scs_raw:
            if not isinstance(sc, dict):
                raise PrefabValidationError("Each SCs entry must be a sub-construct object.")
            sc_blocks, sc_descendants, sc_subtree_total, sc_bd, sc_bci = _walk_construct(sc)
            descendant_sc_count += 1 + sc_descendants
            subtree_total_blocks += sc_subtree_total
            child_has_block_data = child_has_block_data or sc_bd
            child_has_non_zero_bci = child_has_non_zero_bci or sc_bci

    return (block_count, descendant_sc_count, subtree_total_blocks, has_block_data or child_has_block_data, has_non_zero_bci or child_has_non_zero_bci)


def _root_blp_bounds(blp: Any) -> tuple[list[int], list[int], list[int]]:
    """Compute integer (min, max, dimensions) bounds from root BLP entries; zeros when empty."""
    if not isinstance(blp, (list, tuple)) or not blp:
        return [0, 0, 0], [0, 0, 0], [0, 0, 0]
    min_coords: list[int] | None = None
    max_coords: list[int] | None = None
    for entry in blp:
        if isinstance(entry, str):
            parts = entry.split(",")
            if len(parts) != 3:
                continue
            try:
                coords = [int(part) for part in parts]
            except ValueError:
                try:
                    floats = [float(part) for part in parts]
                    if not all(math.isfinite(v) for v in floats):
                        continue
                    coords = [int(round(v)) for v in floats]
                except (ValueError, OverflowError):
                    continue
        elif isinstance(entry, (list, tuple)) and len(entry) >= 3:
            if any(isinstance(item, bool) for item in entry[:3]):
                continue
            try:
                floats = [float(item) for item in entry[:3]]
                if not all(math.isfinite(v) for v in floats):
                    continue
                coords = [int(round(v)) for v in floats]
            except (TypeError, ValueError, OverflowError):
                continue
        else:
            continue
        if min_coords is None:
            min_coords = list(coords)
            max_coords = list(coords)
        else:
            min_coords = [min(lo, hi) for lo, hi in zip(min_coords, coords)]
            max_coords = [max(lo, hi) for lo, hi in zip(max_coords, coords)]
    if min_coords is None or max_coords is None:
        return [0, 0, 0], [0, 0, 0], [0, 0, 0]
    dimensions = [hi - lo + 1 for lo, hi in zip(min_coords, max_coords)]
    return min_coords, max_coords, dimensions


def inspect_prefab_bytes(
    raw_bytes: bytes,
    *,
    source_kind: str = "prefab",
    name: str | None = None,
    path: str | None = None,
    read_only: bool = False,
    catalog: Catalog | None = None,
    max_bytes: int = MAX_PREFAB_ENTRY_BYTES,
) -> dict[str, Any]:
    """Validate and summarize prefab/subobject blueprint bytes into metadata for the inspector."""
    payload = _coerce_bytes(raw_bytes)
    if not payload:
        raise PrefabValidationError("Prefab payload must not be empty.")
    if len(payload) > max_bytes:
        raise PrefabTooLargeError(f"Prefab payload exceeds maximum allowed size ({max_bytes} bytes).")

    normalized_kind = _normalize_source_kind(source_kind)

    try:
        data = json.loads(payload.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PrefabValidationError(f"Prefab is not valid UTF-8 JSON: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("Blueprint"), dict):
        raise PrefabValidationError("Prefab JSON must be an object containing a 'Blueprint' object.")

    bp: dict[str, Any] = data["Blueprint"]
    local_position = _parse_float_vector(bp.get("LocalPosition"), 3, [0.0, 0.0, 0.0])
    local_rotation = _parse_float_vector(bp.get("LocalRotation"), 4, [0.0, 0.0, 0.0, 0.0])
    persistent_index = _parse_persistent_sub_object_index(bp.get("PersistentSubObjectIndex"))

    root_blocks, descendant_scs, total_blocks, has_block_data, has_non_zero_bci = _walk_construct(bp)
    is_multi_construct = descendant_scs > 0
    col_is_null = bp.get("COL") is None

    if normalized_kind == "subobject" or (
        persistent_index > 0 and _is_unit_quaternion(local_rotation)
    ):
        recommended_place_mode = "attach_subconstruct"
    else:
        recommended_place_mode = "stamp_blocks"

    if name is not None and isinstance(name, str) and name.strip():
        resolved_name = name.strip()
    elif isinstance(data.get("Name"), str) and data.get("Name").strip():
        resolved_name = data["Name"].strip()
    elif path:
        resolved_name = Path(path).stem
    else:
        resolved_name = "Untitled Prefab"

    if catalog is not None:
        try:
            loaded = parse_blueprint_data(data, catalog, name=resolved_name, keep_raw=False, copy_raw=False)
        except (ValueError, TypeError, AttributeError, OverflowError, KeyError) as exc:
            raise PrefabValidationError(f"Invalid prefab blueprint structure: {exc}") from exc
        summary = loaded.scene["summary"]
        bounds_min = summary["bounds_min"]
        bounds_max = summary["bounds_max"]
        dimensions = summary["dimensions"]
        calculated_block_cost = summary["calculated_block_cost"]
        total_weight = summary["total_weight"]
        unmapped_guid_count = summary["unmapped_guid_count"]
    else:
        bounds_min, bounds_max, dimensions = _root_blp_bounds(bp.get("BLP"))
        calculated_block_cost = None
        total_weight = None
        unmapped_guid_count = None

    return {
        "name": resolved_name,
        "source_kind": normalized_kind,
        "read_only": bool(read_only),
        "size_bytes": len(payload),
        "path": path,
        "local_position": local_position,
        "local_rotation": local_rotation,
        "persistent_sub_object_index": persistent_index,
        "root_block_count": root_blocks,
        "total_block_count": total_blocks,
        "subconstruct_count": descendant_scs,
        "is_multi_construct": is_multi_construct,
        "has_block_data": has_block_data,
        "has_non_zero_bci": has_non_zero_bci,
        "col_is_null": col_is_null,
        "recommended_place_mode": recommended_place_mode,
        "bounds_min": bounds_min,
        "bounds_max": bounds_max,
        "dimensions": dimensions,
        "calculated_block_cost": calculated_block_cost,
        "total_weight": total_weight,
        "unmapped_guid_count": unmapped_guid_count,
    }


class PrefabStore:
    """Thread-safe bounded LRU store for in-session prefab blueprints and their summaries."""

    def __init__(
        self,
        *,
        max_entries: int = MAX_PREFAB_STORE_ENTRIES,
        max_total_bytes: int = MAX_PREFAB_STORE_BYTES,
        max_entry_bytes: int = MAX_PREFAB_ENTRY_BYTES,
    ) -> None:
        for label, value in (
            ("max_entries", max_entries),
            ("max_total_bytes", max_total_bytes),
            ("max_entry_bytes", max_entry_bytes),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{label} must be a positive integer.")
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._total_bytes = 0
        self._max_entries = max_entries
        self._max_total_bytes = max_total_bytes
        self._max_entry_bytes = max_entry_bytes

    @property
    def entry_count(self) -> int:
        with self._lock:
            return len(self._entries)

    @property
    def total_bytes(self) -> int:
        with self._lock:
            return self._total_bytes

    def put(
        self,
        raw_bytes: bytes,
        *,
        summary: dict[str, Any],
        name: str | None = None,
        source_kind: str = "session",
        prefab_id: str | None = None,
    ) -> dict[str, Any]:
        payload = _coerce_bytes(raw_bytes)
        if not payload:
            raise PrefabValidationError("Prefab payload must not be empty.")
        if len(payload) > self._max_entry_bytes or len(payload) > self._max_total_bytes:
            raise PrefabTooLargeError(
                f"Prefab payload exceeds maximum allowed size (entry cap {self._max_entry_bytes} bytes, "
                f"store cap {self._max_total_bytes} bytes)."
            )
        normalized_kind = _normalize_source_kind(source_kind)
        if not isinstance(summary, dict):
            raise PrefabValidationError("Prefab summary must be a dictionary.")

        if prefab_id is not None:
            if not isinstance(prefab_id, str) or not prefab_id.strip() or "\x00" in prefab_id:
                raise PrefabValidationError("prefab_id must be a non-empty string without NUL bytes.")
            entry_id = prefab_id
        else:
            entry_id = f"pf_{uuid.uuid4().hex[:12]}"

        with self._lock:
            previous = self._entries.pop(entry_id, None)
            if previous is not None:
                self._total_bytes -= int(previous["size_bytes"])
            record = {
                "id": entry_id,
                "name": name,
                "source_kind": normalized_kind,
                "size_bytes": len(payload),
                "created_at": _format_utc_now_iso(),
                "summary": copy.deepcopy(summary),
                "_bytes": payload,
            }
            self._entries[entry_id] = record
            self._entries.move_to_end(entry_id)
            self._total_bytes += len(payload)
            while len(self._entries) > self._max_entries or self._total_bytes > self._max_total_bytes:
                _, evicted = self._entries.popitem(last=False)
                self._total_bytes -= int(evicted["size_bytes"])
            return self._entry_view(record)

    def _entry_view(self, record: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": record["id"],
            "name": record["name"],
            "source_kind": record["source_kind"],
            "size_bytes": record["size_bytes"],
            "created_at": record["created_at"],
            "summary": copy.deepcopy(record["summary"]),
        }

    def get_bytes(self, prefab_id: str) -> bytes | None:
        with self._lock:
            record = self._entries.get(prefab_id)
            if record is None:
                return None
            self._entries.move_to_end(prefab_id)
            return record["_bytes"]

    def get_entry(self, prefab_id: str) -> dict[str, Any] | None:
        with self._lock:
            record = self._entries.get(prefab_id)
            if record is None:
                return None
            self._entries.move_to_end(prefab_id)
            return self._entry_view(record)

    def list_entries(self) -> list[dict[str, Any]]:
        with self._lock:
            return [self._entry_view(record) for record in reversed(self._entries.values())]

    def delete(self, prefab_id: str) -> bool:
        with self._lock:
            record = self._entries.pop(prefab_id, None)
            if record is None:
                return False
            self._total_bytes -= int(record["size_bytes"])
            return True

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._total_bytes = 0
