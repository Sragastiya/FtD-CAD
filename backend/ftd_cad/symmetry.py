"""Symmetry auditing and mirror-sync planning for construct-local X mirror planes (D21)."""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from typing import Any

from .blueprint import BlockRecord, LoadedBlueprint
from .catalog import Catalog, CatalogItem
from .rotations import blr_matrix, mirror_blr
from .serializer import decode_block_data_records, get_construct_node
from .voxel_graph import block_local_voxels

MAX_FINDINGS: int = 500
MAX_OPS_BLOCKS_PER_OP: int = 20_000

SYMMETRIC = "symmetric"
MISSING_COUNTERPART = "missing_counterpart"
MISMATCHED_ITEM = "mismatched_item"
MISMATCHED_ROTATION = "mismatched_rotation"
MISMATCHED_COLOR = "mismatched_color"
STRADDLING_ASYMMETRIC = "straddling_asymmetric"

ALL_STATUSES: tuple[str, ...] = (
    SYMMETRIC,
    MISSING_COUNTERPART,
    MISMATCHED_ITEM,
    MISMATCHED_ROTATION,
    MISMATCHED_COLOR,
    STRADDLING_ASYMMETRIC,
)


class SymmetryError(ValueError):
    """Raised when symmetry audit or mirror-sync parameters are invalid."""


def _require_int(value: Any, name: str) -> int:
    if isinstance(value, bool):
        raise SymmetryError(f"{name} must be an integer, not boolean")
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    raise SymmetryError(f"{name} must be an integer")


def _require_bool(value: Any, name: str) -> bool:
    if isinstance(value, bool):
        return value
    raise SymmetryError(f"{name} must be a boolean")


def _require_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise SymmetryError(f"{name} must be a finite number, not boolean")
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise SymmetryError(f"{name} must be a finite number") from exc
    if not math.isfinite(parsed):
        raise SymmetryError(f"{name} must be finite")
    return parsed


def _require_plane_x(value: Any) -> float:
    val = _require_finite_float(value, "plane_x")
    doubled = val * 2.0
    if not math.isfinite(doubled):
        raise SymmetryError("plane_x must be finite")
    rounded = round(doubled)
    if abs(doubled - rounded) > 1e-6:
        raise SymmetryError(
            f"plane_x must be an integer or .5 half-integer plane, got {value!r}"
        )
    if rounded == 0:
        return 0.0
    return float(rounded) * 0.5


def _require_construct_index(loaded: Any, value: Any) -> int:
    ci = _require_int(value, "construct_index")
    construct_blocks = getattr(loaded, "construct_blocks", None)
    if not isinstance(construct_blocks, (list, tuple)) or not construct_blocks:
        raise SymmetryError("construct_index out of range: blueprint has no constructs")
    if ci < 0 or ci >= len(construct_blocks):
        raise SymmetryError(
            f"construct_index out of range: {ci} (construct count: {len(construct_blocks)})"
        )
    return ci


def _require_pos3(raw: Any, name: str) -> tuple[int, int, int]:
    if not isinstance(raw, (list, tuple)) or len(raw) != 3:
        raise SymmetryError(f"{name} must be a 3-element integer coordinate")
    return (
        _require_int(raw[0], f"{name}[0]"),
        _require_int(raw[1], f"{name}[1]"),
        _require_int(raw[2], f"{name}[2]"),
    )


def _normalize_region(
    region: Any,
) -> tuple[tuple[int, int, int], tuple[int, int, int]] | None:
    if region is None:
        return None
    if not isinstance(region, dict):
        raise SymmetryError("region must be an object with min_pos and max_pos")
    if "min_pos" not in region or "max_pos" not in region:
        raise SymmetryError("region requires both min_pos and max_pos")
    pmin = _require_pos3(region.get("min_pos"), "region.min_pos")
    pmax = _require_pos3(region.get("max_pos"), "region.max_pos")
    lo = (min(pmin[0], pmax[0]), min(pmin[1], pmax[1]), min(pmin[2], pmax[2]))
    hi = (max(pmin[0], pmax[0]), max(pmin[1], pmax[1]), max(pmin[2], pmax[2]))
    return lo, hi


def _require_source_side(value: Any) -> str:
    if not isinstance(value, str):
        raise SymmetryError("source_side must be 'positive' or 'negative'")
    normalized = value.strip().lower()
    if normalized not in ("positive", "negative"):
        raise SymmetryError(
            f"source_side must be 'positive' or 'negative', got {value!r}"
        )
    return normalized


def _point_in_box(
    pt: tuple[int, int, int],
    lo: tuple[int, int, int],
    hi: tuple[int, int, int],
) -> bool:
    return (
        lo[0] <= pt[0] <= hi[0]
        and lo[1] <= pt[1] <= hi[1]
        and lo[2] <= pt[2] <= hi[2]
    )


def _voxels_intersect_region(
    voxels: list[tuple[int, int, int]] | tuple[tuple[int, int, int], ...],
    region: tuple[tuple[int, int, int], tuple[int, int, int]] | None,
) -> bool:
    if region is None:
        return True
    lo, hi = region
    for voxel in voxels:
        if _point_in_box(voxel, lo, hi):
            return True
    return False


def _block_is_decoration(block: BlockRecord, catalog: Catalog, item: CatalogItem | None = None) -> bool:
    roles = getattr(block, "roles", None) or ()
    if "decoration" in roles:
        return True
    if item is not None and "decoration" in (item.roles or ()):
        return True
    if item is None and block.guid:
        maybe_item = catalog.get(block.guid)
        if maybe_item is not None and "decoration" in (maybe_item.roles or ()):
            return True
    return False


def _rotated_offsets(
    size_neg: Any,
    size_pos: Any,
    blr: int,
) -> list[tuple[int, int, int]]:
    snx = max(0, int(size_neg[0]))
    sny = max(0, int(size_neg[1]))
    snz = max(0, int(size_neg[2]))
    spx = max(0, int(size_pos[0]))
    spy = max(0, int(size_pos[1]))
    spz = max(0, int(size_pos[2]))
    if snx == 0 and sny == 0 and snz == 0 and spx == 0 and spy == 0 and spz == 0:
        return [(0, 0, 0)]
    m = blr_matrix(blr)
    m00, m01, m02 = m[0]
    m10, m11, m12 = m[1]
    m20, m21, m22 = m[2]
    offsets: list[tuple[int, int, int]] = []
    for ox in range(-snx, spx + 1):
        mx0 = m00 * ox
        my0 = m10 * ox
        mz0 = m20 * ox
        for oy in range(-sny, spy + 1):
            mx1 = mx0 + m01 * oy
            my1 = my0 + m11 * oy
            mz1 = mz0 + m21 * oy
            for oz in range(-snz, spz + 1):
                offsets.append((mx1 + m02 * oz, my1 + m12 * oz, mz1 + m22 * oz))
    return offsets


def _mirror_voxels(
    voxels: list[tuple[int, int, int]] | tuple[tuple[int, int, int], ...],
    plane_x: float,
) -> list[tuple[int, int, int]]:
    doubled = 2.0 * plane_x
    return [
        (int(round(doubled - x)), y, z)
        for x, y, z in voxels
    ]


def _round_half_up(value: float) -> int:
    return math.floor(value + 0.5)


def _derive_expected_anchor(
    mirrored_voxels: list[tuple[int, int, int]],
    block: BlockRecord,
    catalog: Catalog,
    expected_blr: int,
    expected_item: CatalogItem | None,
    plane_x: float,
) -> tuple[int, int, int]:
    if expected_item is not None:
        size_neg = expected_item.size_neg
        size_pos = expected_item.size_pos
    else:
        size_neg = block.size_neg
        size_pos = block.size_pos
    offsets = _rotated_offsets(size_neg, size_pos, expected_blr)
    if mirrored_voxels and offsets:
        if len(offsets) == len(mirrored_voxels):
            min_m = (
                min(v[0] for v in mirrored_voxels),
                min(v[1] for v in mirrored_voxels),
                min(v[2] for v in mirrored_voxels),
            )
            min_o = (
                min(v[0] for v in offsets),
                min(v[1] for v in offsets),
                min(v[2] for v in offsets),
            )
            t = (min_m[0] - min_o[0], min_m[1] - min_o[1], min_m[2] - min_o[2])
            translated = {(o[0] + t[0], o[1] + t[1], o[2] + t[2]) for o in offsets}
            if translated == set(mirrored_voxels):
                return t
        # Shape mismatch (e.g. asymmetric catalog bounds): align bounding-box minima.
        min_m = (
            min(v[0] for v in mirrored_voxels),
            min(v[1] for v in mirrored_voxels),
            min(v[2] for v in mirrored_voxels),
        )
        min_o = (
            min(v[0] for v in offsets),
            min(v[1] for v in offsets),
            min(v[2] for v in offsets),
        )
        bounding_anchor = (min_m[0] - min_o[0], min_m[1] - min_o[1], min_m[2] - min_o[2])
        # If the bounding boxes agree, the anchor translation is exact for boxes.
        max_m = (
            max(v[0] for v in mirrored_voxels),
            max(v[1] for v in mirrored_voxels),
            max(v[2] for v in mirrored_voxels),
        )
        max_o = (
            max(v[0] for v in offsets),
            max(v[1] for v in offsets),
            max(v[2] for v in offsets),
        )
        if (
            max_m[0] - min_m[0] == max_o[0] - min_o[0]
            and max_m[1] - min_m[1] == max_o[1] - min_o[1]
            and max_m[2] - min_m[2] == max_o[2] - min_o[2]
        ):
            return bounding_anchor
    # Final fallback: reflect the oriented local-center like the editor mirror solver.
    orig_item = catalog.get(block.guid) if block.guid else None
    if orig_item is not None:
        lc = orig_item.local_center
        src_center = (
            float(block.local_position[0]) + blr_matrix(block.rotation_index)[0][0] * float(lc[0])
            + blr_matrix(block.rotation_index)[0][1] * float(lc[1])
            + blr_matrix(block.rotation_index)[0][2] * float(lc[2]),
            float(block.local_position[1]) + blr_matrix(block.rotation_index)[1][0] * float(lc[0])
            + blr_matrix(block.rotation_index)[1][1] * float(lc[1])
            + blr_matrix(block.rotation_index)[1][2] * float(lc[2]),
            float(block.local_position[2]) + blr_matrix(block.rotation_index)[2][0] * float(lc[0])
            + blr_matrix(block.rotation_index)[2][1] * float(lc[1])
            + blr_matrix(block.rotation_index)[2][2] * float(lc[2]),
        )
    else:
        src_center = (
            float(block.local_position[0]),
            float(block.local_position[1]),
            float(block.local_position[2]),
        )
    mirrored_center = [src_center[0], src_center[1], src_center[2]]
    mirrored_center[0] = 2.0 * plane_x - mirrored_center[0]
    if expected_item is not None:
        elc = expected_item.local_center
        em = blr_matrix(expected_blr)
        off = (
            em[0][0] * float(elc[0]) + em[0][1] * float(elc[1]) + em[0][2] * float(elc[2]),
            em[1][0] * float(elc[0]) + em[1][1] * float(elc[1]) + em[1][2] * float(elc[2]),
            em[2][0] * float(elc[0]) + em[2][1] * float(elc[1]) + em[2][2] * float(elc[2]),
        )
    else:
        off = (0.0, 0.0, 0.0)
    return (
        _round_half_up(mirrored_center[0] - off[0]),
        _round_half_up(mirrored_center[1] - off[1]),
        _round_half_up(mirrored_center[2] - off[2]),
    )


def _expected_mirror_placement(
    block: BlockRecord,
    catalog: Catalog,
    plane_x: float,
    voxels: list[tuple[int, int, int]] | None = None,
) -> dict[str, Any]:
    src_voxels = list(block_local_voxels(block)) if voxels is None else list(voxels)
    expected_blr = mirror_blr(int(block.rotation_index), "x", "x")
    orig_guid = block.guid
    item = catalog.get(orig_guid) if orig_guid else None
    mirror_candidate = getattr(block, "mirror_lateral_guid", None)
    if not mirror_candidate and item is not None:
        mirror_candidate = item.mirror_lateral_guid
    expected_guid = mirror_candidate or orig_guid
    expected_item = catalog.get(expected_guid) if expected_guid else None
    if expected_item is None and expected_guid != orig_guid:
        # Keep the chiral guid as authoritative for audit identity, but geometry can
        # still be derived from the source item when the replacement is unavailable.
        expected_item = item
    mirrored_voxels = _mirror_voxels(src_voxels, plane_x)
    expected_anchor = _derive_expected_anchor(
        mirrored_voxels, block, catalog, expected_blr, expected_item, plane_x
    )
    return {
        "voxels": src_voxels,
        "mirrored_voxels": mirrored_voxels,
        "expected_guid": expected_guid,
        "expected_blr": expected_blr,
        "expected_anchor": expected_anchor,
        "expected_item": expected_item,
    }


def _validate_slot_indices(
    slot_indices: Sequence[int] | None,
    expected_len: int,
) -> tuple[int, ...] | None:
    if slot_indices is None:
        return None
    if isinstance(slot_indices, (str, bytes, bytearray)) or not isinstance(
        slot_indices, Sequence
    ):
        raise SymmetryError("slot_indices must be a sequence of non-negative integers")
    if len(slot_indices) != expected_len:
        raise SymmetryError(
            f"slot_indices length ({len(slot_indices)}) must match construct block count ({expected_len})"
        )
    normalized: list[int] = []
    for idx, raw in enumerate(slot_indices):
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise SymmetryError(
                f"slot_indices[{idx}] must be a non-negative integer, got {raw!r}"
            )
        if raw < 0:
            raise SymmetryError(
                f"slot_indices[{idx}] must be non-negative, got {raw!r}"
            )
        normalized.append(raw)
    return tuple(normalized)


def _resolve_slot_index(block_index: int, slot_indices: Sequence[int] | None) -> int:
    if slot_indices is not None and 0 <= block_index < len(slot_indices):
        return int(slot_indices[block_index])
    return int(block_index)


def audit_construct_symmetry(
    loaded: LoadedBlueprint,
    catalog: Catalog,
    *,
    construct_index: int = 0,
    plane_x: float = 0.0,
    region: Any = None,
    check_color: bool = False,
    include_decorations: bool = False,
    slot_indices: Sequence[int] | None = None,
) -> dict[str, Any]:
    """Audit bilateral X symmetry of one construct against `plane_x`."""
    ci = _require_construct_index(loaded, construct_index)
    plane = _require_plane_x(plane_x)
    normalized_region = _normalize_region(region)
    check_color = _require_bool(check_color, "check_color")
    include_decorations = _require_bool(include_decorations, "include_decorations")

    blocks = list(loaded.construct_blocks[ci])
    resolved_slots = _validate_slot_indices(slot_indices, len(blocks))
    records: list[dict[str, Any]] = []
    voxel_key_map: dict[tuple[tuple[int, int, int], ...], list[int]] = {}
    for ord_idx, block in enumerate(blocks):
        item = catalog.get(block.guid) if block.guid else None
        is_deco = _block_is_decoration(block, catalog, item)
        if is_deco and not include_decorations:
            continue
        voxels = tuple(block_local_voxels(block))
        if not voxels:
            voxels = (tuple(int(v) for v in block.local_position),)  # type: ignore[assignment]
        key = tuple(sorted(voxels))
        rec = {
            "ord": ord_idx,
            "block": block,
            "voxels": voxels,
            "key": key,
            "is_deco": is_deco,
        }
        records.append(rec)
        voxel_key_map.setdefault(key, []).append(len(records) - 1)

    counts_by_status: dict[str, int] = {status: 0 for status in ALL_STATUSES}
    findings: list[dict[str, Any]] = []
    total_findings = 0
    audited_blocks = 0
    symmetric_blocks = 0

    for rec in records:
        block: BlockRecord = rec["block"]
        voxels = rec["voxels"]
        if not _voxels_intersect_region(voxels, normalized_region):
            continue
        audited_blocks += 1
        mirrored = _expected_mirror_placement(block, catalog, plane, list(voxels))
        mirrored_voxels = mirrored["mirrored_voxels"]
        expected_guid = mirrored["expected_guid"]
        expected_blr = mirrored["expected_blr"]
        expected_anchor = mirrored["expected_anchor"]
        expected_color = block.color_index
        mirrored_key = tuple(sorted(mirrored_voxels))
        straddles = min(v[0] for v in voxels) <= plane <= max(v[0] for v in voxels)

        best_rec: dict[str, Any] | None = None
        status: str
        if straddles:
            if mirrored_key != rec["key"]:
                status = STRADDLING_ASYMMETRIC
            elif block.guid != expected_guid or int(block.rotation_index) != expected_blr:
                status = STRADDLING_ASYMMETRIC
            else:
                status = SYMMETRIC
                best_rec = rec
        else:
            candidate_ords = voxel_key_map.get(mirrored_key, [])
            best_rank: int | None = None
            for cand_ord in candidate_ords:
                cand_rec = records[cand_ord]
                if cand_rec["is_deco"] != rec["is_deco"]:
                    continue
                cand_block: BlockRecord = cand_rec["block"]
                item_ok = cand_block.guid == expected_guid
                rot_ok = int(cand_block.rotation_index) == expected_blr
                color_ok = (not check_color) or (
                    int(cand_block.color_index) == int(expected_color)
                )
                if item_ok and rot_ok and color_ok:
                    rank = 0
                elif item_ok and rot_ok:
                    rank = 1
                elif item_ok:
                    rank = 2
                else:
                    rank = 3
                if best_rank is None or rank < best_rank or (
                    rank == best_rank
                    and best_rec is not None
                    and cand_block.block_index < best_rec["block"].block_index
                ):
                    best_rank = rank
                    best_rec = cand_rec
            if best_rank is None:
                status = MISSING_COUNTERPART
            elif best_rank == 0:
                status = SYMMETRIC
            elif best_rank == 1:
                status = MISMATCHED_COLOR
            elif best_rank == 2:
                status = MISMATCHED_ROTATION
            else:
                status = MISMATCHED_ITEM

        counts_by_status[status] = counts_by_status.get(status, 0) + 1
        if status == SYMMETRIC:
            symmetric_blocks += 1
            continue
        total_findings += 1
        if len(findings) < MAX_FINDINGS:
            findings.append(
                {
                    "block_index": _resolve_slot_index(int(block.block_index), resolved_slots),
                    "guid": block.guid,
                    "display_name": block.display_name,
                    "position": [int(v) for v in block.local_position],
                    "rotation_index": int(block.rotation_index),
                    "color_index": int(block.color_index),
                    "status": status,
                    "expected_guid": expected_guid,
                    "expected_position": [int(v) for v in expected_anchor],
                    "expected_rotation_index": int(expected_blr),
                    "expected_color_index": int(expected_color),
                    "counterpart_block_index": (
                        _resolve_slot_index(int(best_rec["block"].block_index), resolved_slots)
                        if best_rec is not None
                        else None
                    ),
                    "voxel_count": len(voxels),
                }
            )

    asymmetric_blocks = audited_blocks - symmetric_blocks
    symmetry_pct = (
        100.0 if audited_blocks == 0 else round(100.0 * symmetric_blocks / audited_blocks, 2)
    )
    return {
        "construct_index": ci,
        "plane_x": plane,
        "audited_blocks": audited_blocks,
        "symmetric_blocks": symmetric_blocks,
        "asymmetric_blocks": asymmetric_blocks,
        "symmetry_pct": symmetry_pct,
        "counts_by_status": counts_by_status,
        "findings": findings,
        "total_findings": total_findings,
        "truncated": total_findings > len(findings),
    }


def _block_data_indices_from_raw(
    raw_source: Any,
    construct_index: int,
) -> tuple[set[int] | None, str | None]:
    raw: Any = raw_source
    if isinstance(raw, LoadedBlueprint):
        raw = raw.raw_data
    if isinstance(raw, (bytes, bytearray)):
        try:
            raw = json.loads(bytes(raw).decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError):
            return None, "Raw blueprint bytes could not be decoded; BlockData warnings could not be inspected."
    elif isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None, "Raw blueprint text could not be decoded; BlockData warnings could not be inspected."
    if raw is None:
        return None, "Raw blueprint data not available; BlockData warnings could not be inspected."
    if not isinstance(raw, dict):
        return None, "Raw blueprint data was not a JSON object; BlockData warnings could not be inspected."
    try:
        node = get_construct_node(raw, construct_index)
    except (IndexError, ValueError) as exc:
        return None, f"Raw blueprint construct data unavailable: {exc}"
    raw_bd = node.get("BlockData")
    if not isinstance(raw_bd, str) or not raw_bd.strip():
        return set(), None
    try:
        decoded = decode_block_data_records(raw_bd)
    except ValueError as exc:
        return None, f"BlockData could not be decoded: {exc}"
    indices: set[int] = set()
    for block_idx, body in decoded.items():
        if isinstance(block_idx, bool):
            continue
        if isinstance(body, (bytes, bytearray, memoryview)) and len(body) > 0:
            try:
                indices.add(int(block_idx))
            except (TypeError, ValueError):
                continue
    return indices, None


def plan_mirror_sync(
    loaded: LoadedBlueprint,
    catalog: Catalog,
    *,
    construct_index: int = 0,
    plane_x: float = 0.0,
    source_side: str = "positive",
    region: Any = None,
    include_color: bool = True,
    include_decorations: bool = False,
    raw_blueprint: Any = None,
    slot_indices: Sequence[int] | None = None,
) -> dict[str, Any]:
    """Build a deterministic, collision-free `delete_blocks`/`place_blocks` plan
    that mirrors one side of `plane_x` onto the opposite side."""
    ci = _require_construct_index(loaded, construct_index)
    plane = _require_plane_x(plane_x)
    side = _require_source_side(source_side)
    normalized_region = _normalize_region(region)
    include_color = _require_bool(include_color, "include_color")
    include_decorations = _require_bool(include_decorations, "include_decorations")

    opposite = "negative" if side == "positive" else "positive"
    blocks = list(loaded.construct_blocks[ci])
    resolved_slots = _validate_slot_indices(slot_indices, len(blocks))

    protected_solid: set[tuple[int, int, int]] = set()
    protected_deco: set[tuple[int, int, int]] = set()
    source_records: list[dict[str, Any]] = []
    dest_records: list[dict[str, Any]] = []
    skipped_straddling = 0

    for idx, block in enumerate(blocks):
        item = catalog.get(block.guid) if block.guid else None
        is_deco = _block_is_decoration(block, catalog, item)
        voxels = tuple(block_local_voxels(block))
        if not voxels:
            voxels = (tuple(int(v) for v in block.local_position),)  # type: ignore[assignment]
        in_region = _voxels_intersect_region(voxels, normalized_region)
        min_x = min(v[0] for v in voxels)
        max_x = max(v[0] for v in voxels)
        if min_x > plane:
            block_side = "positive"
        elif max_x < plane:
            block_side = "negative"
        else:
            block_side = "straddling"

        rec = {
            "block": block,
            "voxels": voxels,
            "key": tuple(sorted(voxels)),
            "is_deco": is_deco,
            "in_region": in_region,
            "side": block_side,
        }
        if is_deco and not include_decorations:
            # Decorations are out of scope and never touched.
            continue
        if not in_region:
            target_set = protected_deco if is_deco else protected_solid
            target_set.update(voxels)
            continue
        if block_side == "straddling":
            skipped_straddling += 1
            target_set = protected_deco if is_deco else protected_solid
            target_set.update(voxels)
            continue
        if block_side == side:
            source_records.append(rec)
            target_set = protected_deco if is_deco else protected_solid
            target_set.update(voxels)
        else:
            dest_records.append(rec)

    desired_by_key: dict[tuple[tuple[tuple[int, int, int], ...], bool], dict[str, Any]] = {}
    skipped_unmapped = 0
    skipped_collisions = 0
    for rec in source_records:
        block = rec["block"]
        is_deco = rec["is_deco"]
        mirrored = _expected_mirror_placement(block, catalog, plane, list(rec["voxels"]))
        expected_guid = mirrored["expected_guid"]
        if not isinstance(expected_guid, str) or not expected_guid.strip():
            skipped_unmapped += 1
            continue
        if catalog.get(expected_guid) is None:
            skipped_unmapped += 1
            continue
        mirrored_voxels = mirrored["mirrored_voxels"]
        mirrored_key = tuple(sorted(mirrored_voxels))
        dkey = (mirrored_key, is_deco)
        if dkey in desired_by_key:
            skipped_collisions += 1
            continue
        desired_by_key[dkey] = {
            "guid": expected_guid,
            "position": [int(v) for v in mirrored["expected_anchor"]],
            "rotation_index": int(mirrored["expected_blr"]),
            "color_index": int(block.color_index) if include_color else 0,
            "voxels": tuple(mirrored_voxels),
            "voxel_key": mirrored_key,
            "is_deco": is_deco,
            "source_block_index": int(block.block_index),
        }

    delete_raw_indices: list[int] = []
    unchanged_blocks = 0
    satisfied: set[tuple[tuple[tuple[int, int, int], ...], bool]] = set()
    for rec in dest_records:
        block = rec["block"]
        is_deco = rec["is_deco"]
        dkey = (rec["key"], is_deco)
        desired = desired_by_key.get(dkey)
        if desired is not None and dkey not in satisfied:
            item_ok = block.guid == desired["guid"]
            rot_ok = int(block.rotation_index) == desired["rotation_index"]
            color_ok = (not include_color) or (
                int(block.color_index) == desired["color_index"]
            )
            pos_ok = tuple(int(v) for v in block.local_position) == tuple(desired["position"])
            if item_ok and rot_ok and color_ok and pos_ok:
                unchanged_blocks += 1
                satisfied.add(dkey)
                continue
        delete_raw_indices.append(int(block.block_index))

    delete_raw_indices = sorted(set(delete_raw_indices))
    delete_indices = sorted(
        {_resolve_slot_index(raw_idx, resolved_slots) for raw_idx in delete_raw_indices}
    )
    placements: list[dict[str, Any]] = []
    placed_solid_voxels: set[tuple[int, int, int]] = set()
    placed_deco_voxels: set[tuple[int, int, int]] = set()
    for dkey, desired in desired_by_key.items():
        if dkey in satisfied:
            continue
        protected = protected_deco if desired["is_deco"] else protected_solid
        placed_voxels = placed_deco_voxels if desired["is_deco"] else placed_solid_voxels
        if any(voxel in protected or voxel in placed_voxels for voxel in desired["voxels"]):
            skipped_collisions += 1
            continue
        placed_voxels.update(desired["voxels"])
        placements.append(desired)

    placements.sort(
        key=lambda p: (
            p["position"][0],
            p["position"][1],
            p["position"][2],
            p["guid"],
            p["rotation_index"],
            p["color_index"],
            p["is_deco"],
        )
    )

    ops: list[dict[str, Any]] = []
    for start in range(0, len(delete_indices), MAX_OPS_BLOCKS_PER_OP):
        ops.append(
            {
                "type": "delete_blocks",
                "construct_index": ci,
                "block_indices": delete_indices[start : start + MAX_OPS_BLOCKS_PER_OP],
            }
        )
    block_payloads = [
        {
            "guid": p["guid"],
            "position": list(p["position"]),
            "rotation_index": p["rotation_index"],
            "color_index": p["color_index"],
        }
        for p in placements
    ]
    for start in range(0, len(block_payloads), MAX_OPS_BLOCKS_PER_OP):
        ops.append(
            {
                "type": "place_blocks",
                "construct_index": ci,
                "blocks": block_payloads[start : start + MAX_OPS_BLOCKS_PER_OP],
            }
        )

    raw_source = raw_blueprint if raw_blueprint is not None else getattr(loaded, "raw_data", None)
    bd_indices, bd_note = _block_data_indices_from_raw(raw_source, ci)
    affected_indices = set(delete_raw_indices)
    affected_indices.update(int(p["source_block_index"]) for p in placements)
    if bd_indices is None:
        block_data_warning_count = 0
        block_data_checked = False
    else:
        block_data_warning_count = len(affected_indices & bd_indices)
        block_data_checked = True
        if block_data_warning_count > 0:
            bd_note = (
                f"{block_data_warning_count} affected block(s) carry non-empty BlockData; "
                "mirrored placements do not copy binary BlockData and may need re-linking in-game."
            )
        else:
            bd_note = None

    return {
        "construct_index": ci,
        "plane_x": plane,
        "source_side": side,
        "blocks_to_delete": len(delete_indices),
        "blocks_to_place": len(block_payloads),
        "unchanged_blocks": unchanged_blocks,
        "skipped_straddling": skipped_straddling,
        "skipped_unmapped": skipped_unmapped,
        "skipped_collisions": skipped_collisions,
        "block_data_warning_count": block_data_warning_count,
        "block_data_checked": block_data_checked,
        "block_data_note": bd_note,
        "ops": ops,
    }
