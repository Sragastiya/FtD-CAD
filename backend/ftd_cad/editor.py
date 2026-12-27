"""Tier 4 command-driven CAD workspace engine for From The Depths blueprints."""

from __future__ import annotations

import copy
import math
import threading
import uuid
from dataclasses import dataclass
from typing import Any

from .blueprint import LoadedBlueprint, parse_blueprint_data
from .catalog import Catalog, CatalogItem
from .diff import LoadedDiff, diff_blueprints
from .linter import LintOptions, LoadedLint, lint_blueprint
from .rotations import blr_matrix, mat_apply, mirror_blr, parse_vec3
from .serializer import (
    apply_construct_mutations_to_raw,
    decode_block_data_records,
    decode_block_states,
    get_construct_node,
    make_blank_blueprint_raw,
    serialize_blueprint_json,
)

MAX_UNDO_DEPTH = 50
MAX_OPS_BLOCKS_PER_CALL = 20000
MAX_NAME_LENGTH = 128

_VALID_AXES: tuple[str, ...] = ("x", "y", "z")
_AXIS_INDEX: dict[str, int] = {"x": 0, "y": 1, "z": 2}
_SUPPORTED_OPS: frozenset[str] = frozenset({
    "place_blocks",
    "delete_blocks",
    "delete_region",
    "fill_box",
    "refit_material",
    "paint_region",
    "copy_paste_region",
    "mirror_region",
    "rename",
})


@dataclass(slots=True)
class MirrorConfig:
    """Symmetry mirror plane settings in construct-local coordinates."""

    enabled: bool = False
    axis: str = "x"
    plane: float = 0.0


def empty_instances_payload() -> dict[str, Any]:
    """Return a schema-valid empty `InstancesPayload` dict."""
    return {
        "count": 0,
        "centers": [],
        "anchors": [],
        "extents": [],
        "quaternions": [],
        "paint_colors": [],
        "lod_colors": [],
        "category_colors": [],
        "armour_colors": [],
        "mesh_palette": [None],
        "mesh_indices": [],
        "construct_indices": [],
        "block_indices": [],
    }


def strip_scene_instances(scene: dict[str, Any]) -> dict[str, Any]:
    """Return a shallow copy of a scene dict with heavy instance arrays cleared."""
    stripped = dict(scene)
    stripped["instances"] = empty_instances_payload()
    return stripped


def _round_half_up(value: float) -> int:
    return math.floor(value + 0.5)


def _require_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite number, not boolean")
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite number") from exc
    if not math.isfinite(parsed):
        raise ValueError(f"{name} must be finite")
    return parsed


def _require_int(value: Any, name: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be an integer, not boolean")
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    raise ValueError(f"{name} must be an integer")


def _require_pos(raw: Any, name: str) -> tuple[int, int, int]:
    if not isinstance(raw, (list, tuple)) or len(raw) != 3:
        raise ValueError(f"{name} must be a 3-element integer coordinate")
    return (
        _require_int(raw[0], f"{name}[0]"),
        _require_int(raw[1], f"{name}[1]"),
        _require_int(raw[2], f"{name}[2]"),
    )


def _require_axis(raw: Any, name: str = "axis") -> str:
    if not isinstance(raw, str):
        raise ValueError(f"{name} must be one of 'x', 'y', 'z'")
    axis = raw.strip().lower()
    if axis not in _VALID_AXES:
        raise ValueError(f"{name} must be one of 'x', 'y', 'z', got {raw!r}")
    return axis


def _require_blr(raw: Any, name: str = "rotation_index") -> int:
    blr = _require_int(raw, name)
    if blr < 0 or blr > 23:
        raise ValueError(f"{name} must be in 0..23, got {blr}")
    return blr


def _require_color_index(raw: Any, name: str = "color_index") -> int:
    ci = _require_int(raw, name)
    if ci < 0 or ci > 31:
        raise ValueError(f"{name} must be in 0..31, got {ci}")
    return ci


def _require_half_int_plane(raw: Any, name: str = "mirror.plane") -> float:
    val = _require_finite_float(raw, name)
    doubled = val * 2.0
    rounded = round(doubled)
    if abs(doubled - rounded) > 1e-6:
        raise ValueError(f"{name} must be an integer or .5 half-integer plane, got {raw!r}")
    return float(rounded) * 0.5


def _parse_mirror(raw: Any) -> MirrorConfig:
    if raw is None:
        return MirrorConfig()
    if isinstance(raw, MirrorConfig):
        axis = _require_axis(raw.axis, "mirror.axis")
        plane = _require_half_int_plane(raw.plane, "mirror.plane")
        return MirrorConfig(enabled=bool(raw.enabled), axis=axis, plane=plane)
    if not isinstance(raw, dict):
        raise ValueError("mirror must be an object or null")
    axis = _require_axis(raw.get("axis", "x"), "mirror.axis")
    plane = _require_half_int_plane(raw.get("plane", 0.0), "mirror.plane")
    return MirrorConfig(enabled=bool(raw.get("enabled", False)), axis=axis, plane=plane)


def _normalize_box(
    min_pos: tuple[int, int, int],
    max_pos: tuple[int, int, int],
) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    lo = (min(min_pos[0], max_pos[0]), min(min_pos[1], max_pos[1]), min(min_pos[2], max_pos[2]))
    hi = (max(min_pos[0], max_pos[0]), max(min_pos[1], max_pos[1]), max(min_pos[2], max_pos[2]))
    return lo, hi


def _mirror_box(
    lo: tuple[int, int, int],
    hi: tuple[int, int, int],
    mirror: MirrorConfig,
) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    ax_i = _AXIS_INDEX[mirror.axis]
    p1 = 2.0 * mirror.plane - lo[ax_i]
    p2 = 2.0 * mirror.plane - hi[ax_i]
    m_lo = list(lo)
    m_hi = list(hi)
    m_lo[ax_i] = _round_half_up(min(p1, p2))
    m_hi[ax_i] = _round_half_up(max(p1, p2))
    return (m_lo[0], m_lo[1], m_lo[2]), (m_hi[0], m_hi[1], m_hi[2])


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


def _is_decoration_item(item: CatalogItem | None) -> bool:
    return item is not None and "decoration" in item.roles


def _block_local_voxels(
    item: CatalogItem | None,
    pos: tuple[int, int, int],
    blr: int,
) -> list[tuple[int, int, int]]:
    if item is None:
        return [pos]
    sn = item.size_neg
    sp = item.size_pos
    if sn[0] == 0 and sn[1] == 0 and sn[2] == 0 and sp[0] == 0 and sp[1] == 0 and sp[2] == 0:
        return [pos]
    rot = blr_matrix(blr)
    px, py, pz = pos
    voxels: list[tuple[int, int, int]] = []
    for ox in range(-sn[0], sp[0] + 1):
        for oy in range(-sn[1], sp[1] + 1):
            for oz in range(-sn[2], sp[2] + 1):
                rx = rot[0][0] * ox + rot[0][1] * oy + rot[0][2] * oz
                ry = rot[1][0] * ox + rot[1][1] * oy + rot[1][2] * oz
                rz = rot[2][0] * ox + rot[2][1] * oy + rot[2][2] * oz
                voxels.append((px + rx, py + ry, pz + rz))
    return voxels


def _rotated_offset_bounds(item: CatalogItem, blr: int) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """Return `(min_offset, max_offset)` relative to anchor `(0, 0, 0)` after applying `blr_matrix(blr)`."""
    rm = blr_matrix(blr)
    snx, sny, snz = -item.size_neg[0], -item.size_neg[1], -item.size_neg[2]
    spx, spy, spz = item.size_pos[0], item.size_pos[1], item.size_pos[2]
    min_o = (
        min(rm[0][0] * snx, rm[0][0] * spx) + min(rm[0][1] * sny, rm[0][1] * spy) + min(rm[0][2] * snz, rm[0][2] * spz),
        min(rm[1][0] * snx, rm[1][0] * spx) + min(rm[1][1] * sny, rm[1][1] * spy) + min(rm[1][2] * snz, rm[1][2] * spz),
        min(rm[2][0] * snx, rm[2][0] * spx) + min(rm[2][1] * sny, rm[2][1] * spy) + min(rm[2][2] * snz, rm[2][2] * spz),
    )
    max_o = (
        max(rm[0][0] * snx, rm[0][0] * spx) + max(rm[0][1] * sny, rm[0][1] * spy) + max(rm[0][2] * snz, rm[0][2] * spz),
        max(rm[1][0] * snx, rm[1][0] * spx) + max(rm[1][1] * sny, rm[1][1] * spy) + max(rm[1][2] * snz, rm[1][2] * spz),
        max(rm[2][0] * snx, rm[2][0] * spx) + max(rm[2][1] * sny, rm[2][1] * spy) + max(rm[2][2] * snz, rm[2][2] * spz),
    )
    return min_o, max_o


def _rotated_extents(item: CatalogItem, blr: int) -> tuple[int, int, int]:
    min_o, max_o = _rotated_offset_bounds(item, blr)
    return (
        max(1, max_o[0] - min_o[0] + 1),
        max(1, max_o[1] - min_o[1] + 1),
        max(1, max_o[2] - min_o[2] + 1),
    )


def _block_intersects_box(
    item: CatalogItem | None,
    pos: tuple[int, int, int],
    blr: int,
    lo: tuple[int, int, int],
    hi: tuple[int, int, int],
) -> bool:
    if _point_in_box(pos, lo, hi):
        return True
    if item is None or _is_decoration_item(item):
        return False
    for voxel in _block_local_voxels(item, pos, blr):
        if _point_in_box(voxel, lo, hi):
            return True
    return False


def compute_mirrored_placement(
    catalog: Catalog,
    guid: str,
    position: tuple[int, int, int],
    rotation_index: int,
    mirror: MirrorConfig,
) -> tuple[str, tuple[int, int, int], int]:
    """Compute exact mirrored `(guid, position, blr)` across `mirror.axis` at `mirror.plane`.

    Reflects the original oriented `local_center` across the plane and subtracts the
    mirrored item's rotated `local_center`, preserving exact voxel occupancy for both
    1x1x1 blocks and asymmetric multi-voxel beams/slopes across integer and `.5` planes.
    """
    axis = _require_axis(mirror.axis, "mirror.axis")
    plane = _require_half_int_plane(mirror.plane, "mirror.plane")
    blr = _require_blr(rotation_index, "rotation_index")
    px, py, pz = (
        _require_int(position[0], "position[0]"),
        _require_int(position[1], "position[1]"),
        _require_int(position[2], "position[2]"),
    )

    # Verified across all real FtD structural .obj meshes and chiral replacement refs:
    # bilateral symmetry and Mirror*FlipReplacement meshes always reflect across local X.
    item = catalog.get(guid)
    if item is None:
        new_guid = guid
        new_blr = mirror_blr(blr, axis, "x")
        orig_center = (0.0, 0.0, 0.0)
        new_center = (0.0, 0.0, 0.0)
    else:
        lat_guid = item.mirror_lateral_guid if item.mirror_lateral_guid and catalog.get(item.mirror_lateral_guid) else None
        vert_guid = item.mirror_vertical_guid if item.mirror_vertical_guid and catalog.get(item.mirror_vertical_guid) else None

        if axis == "x":
            new_guid = lat_guid or guid
        elif axis == "y":
            new_guid = vert_guid or lat_guid or guid
        else:  # axis == "z"
            new_guid = lat_guid or guid
        new_blr = mirror_blr(blr, axis, "x")

        new_item = catalog.get(new_guid) or item
        orig_center = (item.local_center[0], item.local_center[1], item.local_center[2])
        new_center = (new_item.local_center[0], new_item.local_center[1], new_item.local_center[2])

    orig_off = mat_apply(blr_matrix(blr), orig_center)
    center = [px + orig_off[0], py + orig_off[1], pz + orig_off[2]]
    ax_i = _AXIS_INDEX[axis]
    center[ax_i] = 2.0 * plane - center[ax_i]

    new_off = mat_apply(blr_matrix(new_blr), new_center)
    new_pos = (
        _round_half_up(center[0] - new_off[0]),
        _round_half_up(center[1] - new_off[1]),
        _round_half_up(center[2] - new_off[2]),
    )
    return new_guid, new_pos, new_blr


def _validate_construct_index(raw: dict[str, Any], raw_index: Any) -> int:
    c_idx = _require_int(raw_index, "construct_index")
    if c_idx < 0:
        raise ValueError(f"construct_index must be >= 0, got {c_idx}")
    try:
        get_construct_node(raw, c_idx)
    except IndexError as exc:
        raise ValueError(f"construct_index out of range: {c_idx}") from exc
    return c_idx


def _extract_construct_blocks(raw: dict[str, Any], construct_index: int) -> list[dict[str, Any]]:
    node = get_construct_node(raw, construct_index)
    item_dict = {str(k): str(v) for k, v in (raw.get("ItemDictionary") or {}).items()}
    block_ids = node.get("BlockIds") or []
    blp_list = node.get("BLP") or []
    blr_list = node.get("BLR") or []
    bci_list = node.get("BCI") or []
    count = len(block_ids)

    block_data_map = decode_block_data_records(node.get("BlockData"))
    block_states = decode_block_states(node.get("BlockState"), count)

    string_data_map: dict[int, list[Any]] = {}
    string_ids = node.get("BlockStringDataIds") or []
    string_vals = node.get("BlockStringData") or []
    if isinstance(string_ids, list) and isinstance(string_vals, list):
        for s_idx, s_val in zip(string_ids, string_vals):
            try:
                string_data_map.setdefault(int(s_idx), []).append(copy.deepcopy(s_val))
            except (TypeError, ValueError):
                continue

    bp1_list = node.get("BP1") if isinstance(node.get("BP1"), list) and node.get("BP1") else None
    bp2_list = node.get("BP2") if isinstance(node.get("BP2"), list) and node.get("BP2") else None

    blocks: list[dict[str, Any]] = []
    for idx in range(count):
        raw_bid = block_ids[idx]
        if raw_bid is None:
            raise ValueError(f"Construct {construct_index} has null BlockId at index {idx}")
        bid = int(raw_bid)
        guid = item_dict.get(str(bid))
        fx, fy, fz = parse_vec3(blp_list[idx]) if idx < len(blp_list) else (0.0, 0.0, 0.0)
        pos = (int(round(fx)), int(round(fy)), int(round(fz)))
        raw_blr = blr_list[idx] if idx < len(blr_list) else 0
        raw_bci = bci_list[idx] if idx < len(bci_list) else 0
        blr = int(raw_blr) if raw_blr is not None else 0
        bci = int(raw_bci) if raw_bci is not None else 0
        rec: dict[str, Any] = {
            "old_index": idx,
            "block_id": bid,
            "guid": guid,
            "position": pos,
            "rotation_index": blr,
            "color_index": bci,
            "state": block_states[idx] if idx < len(block_states) else "0",
        }
        if idx in block_data_map:
            rec["block_data"] = block_data_map[idx]
        if idx in string_data_map:
            rec["string_data_entries"] = string_data_map[idx]
        if bp1_list is not None and idx < len(bp1_list):
            rec["bp1"] = bp1_list[idx]
        if bp2_list is not None and idx < len(bp2_list):
            rec["bp2"] = bp2_list[idx]
        blocks.append(rec)
    return blocks


def _validate_workspace_name(raw_name: Any) -> str:
    if not isinstance(raw_name, str):
        raise ValueError("name must be a string")
    cleaned = raw_name.strip()
    if not cleaned:
        raise ValueError("name must not be empty")
    if len(cleaned) > MAX_NAME_LENGTH:
        raise ValueError(f"name exceeds maximum length ({MAX_NAME_LENGTH})")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ValueError("name must not contain control characters")
    return cleaned


class _ConstructOccupancy:
    """Tracks solid voxel occupancy and decoration anchor occupancy for one construct."""

    def __init__(self, catalog: Catalog, blocks: list[dict[str, Any]]) -> None:
        self.catalog = catalog
        self.blocks = blocks
        self.alive: list[bool] = [True] * len(blocks)
        self.solid_occ: dict[tuple[int, int, int], set[int]] = {}
        self.deco_occ: dict[tuple[int, int, int], set[int]] = {}
        self.block_voxels: list[list[tuple[int, int, int]]] = []
        self.block_is_deco: list[bool] = []
        for idx, blk in enumerate(blocks):
            item = catalog.get(blk["guid"]) if blk["guid"] else None
            is_deco = _is_decoration_item(item)
            self.block_is_deco.append(is_deco)
            if is_deco:
                voxels = [blk["position"]]
                self.block_voxels.append(voxels)
                self.deco_occ.setdefault(blk["position"], set()).add(idx)
            else:
                voxels = _block_local_voxels(item, blk["position"], blk["rotation_index"])
                self.block_voxels.append(voxels)
                for vx in voxels:
                    self.solid_occ.setdefault(vx, set()).add(idx)

    def collisions(self, item: CatalogItem | None, pos: tuple[int, int, int], blr: int) -> set[int]:
        if _is_decoration_item(item):
            return set(self.deco_occ.get(pos, ()))
        hits: set[int] = set()
        for vx in _block_local_voxels(item, pos, blr):
            bucket = self.solid_occ.get(vx)
            if bucket:
                hits.update(bucket)
        return hits

    def voxels_for(self, item: CatalogItem | None, pos: tuple[int, int, int], blr: int) -> tuple[bool, list[tuple[int, int, int]]]:
        if _is_decoration_item(item):
            return True, [pos]
        return False, _block_local_voxels(item, pos, blr)

    def remove(self, idx: int) -> bool:
        if idx < 0 or idx >= len(self.alive) or not self.alive[idx]:
            return False
        self.alive[idx] = False
        occ = self.deco_occ if self.block_is_deco[idx] else self.solid_occ
        for vx in self.block_voxels[idx]:
            bucket = occ.get(vx)
            if bucket is not None:
                bucket.discard(idx)
                if not bucket:
                    del occ[vx]
        return True

    def add(self, blk: dict[str, Any]) -> int:
        idx = len(self.blocks)
        item = self.catalog.get(blk["guid"]) if blk["guid"] else None
        is_deco, voxels = self.voxels_for(item, blk["position"], blk["rotation_index"])
        self.blocks.append(blk)
        self.alive.append(True)
        self.block_is_deco.append(is_deco)
        self.block_voxels.append(voxels)
        occ = self.deco_occ if is_deco else self.solid_occ
        for vx in voxels:
            occ.setdefault(vx, set()).add(idx)
        return idx

    def find_mirror_counterpart(
        self,
        src_idx: int,
        mirror: MirrorConfig,
        *,
        limit_idx: int,
    ) -> int | None:
        blk = self.blocks[src_idx]
        if blk["guid"] is None:
            return None
        m_guid, m_pos, m_blr = compute_mirrored_placement(
            self.catalog,
            blk["guid"],
            blk["position"],
            blk["rotation_index"],
            mirror,
        )
        is_deco = self.block_is_deco[src_idx]
        occ = self.deco_occ if is_deco else self.solid_occ
        candidates = occ.get(m_pos, ())
        m_item = self.catalog.get(m_guid)
        expected_voxels = (
            {m_pos}
            if is_deco
            else set(_block_local_voxels(m_item, m_pos, m_blr))
        )
        exact_match: int | None = None
        voxel_match: int | None = None
        for cand_idx in candidates:
            if cand_idx == src_idx or cand_idx >= limit_idx or not self.alive[cand_idx]:
                continue
            cand = self.blocks[cand_idx]
            if cand["guid"] != m_guid:
                continue
            if cand["position"] == m_pos and cand["rotation_index"] == m_blr:
                exact_match = cand_idx
                break
            if voxel_match is None and set(self.block_voxels[cand_idx]) == expected_voxels:
                voxel_match = cand_idx
        return exact_match if exact_match is not None else voxel_match


class BlueprintWorkspace:
    """Thread-safe, undo-capable CAD workspace wrapping a deep copy of a blueprint."""

    def __init__(
        self,
        *,
        workspace_id: str,
        name: str,
        source_path: str | None,
        catalog: Catalog,
        raw_data: dict[str, Any],
        original_loaded: LoadedBlueprint | None = None,
    ) -> None:
        self.workspace_id = workspace_id
        self.name = name
        self._initial_name = name
        self.source_path = source_path
        self.catalog = catalog
        self._lock = threading.Lock()
        self.original_raw: dict[str, Any] = copy.deepcopy(raw_data)
        self.current_raw: dict[str, Any] = self.original_raw
        if name and self.current_raw.get("Name") != name:
            renamed = dict(self.current_raw)
            renamed["Name"] = name
            bp_node = renamed.get("Blueprint")
            if isinstance(bp_node, dict):
                bp_copy = dict(bp_node)
                bp_copy["blueprintName"] = name
                renamed["Blueprint"] = bp_copy
            self.original_raw = renamed
            self.current_raw = renamed
        self.revision = 0
        self._history_truncated = False
        self.undo_stack: list[tuple[str, dict[str, Any]]] = []
        self.redo_stack: list[tuple[str, dict[str, Any]]] = []

        if original_loaded is not None:
            self.original_loaded = original_loaded
        else:
            self.original_loaded = parse_blueprint_data(
                self.original_raw,
                catalog,
                source_path=source_path,
                name=name,
                blueprint_id=f"{workspace_id}_orig",
                keep_raw=False,
            )
        self.current_loaded = parse_blueprint_data(
            self.current_raw,
            catalog,
            source_path=source_path,
            name=name,
            blueprint_id=f"{workspace_id}_r0",
            keep_raw=False,
        )

    @classmethod
    def from_loaded(
        cls,
        loaded: LoadedBlueprint,
        catalog: Catalog,
        *,
        name: str | None = None,
        workspace_id: str | None = None,
    ) -> BlueprintWorkspace:
        if loaded.raw_data is None:
            raise ValueError("Blueprint was not loaded with lossless raw_data")
        ws_id = workspace_id or f"w_{uuid.uuid4().hex[:10]}"
        resolved_name = _validate_workspace_name(name) if name else (loaded.scene.get("name") or "Blueprint")
        return cls(
            workspace_id=ws_id,
            name=resolved_name,
            source_path=loaded.scene.get("source_path"),
            catalog=catalog,
            raw_data=loaded.raw_data,
            original_loaded=loaded,
        )

    @classmethod
    def create_blank(
        cls,
        catalog: Catalog,
        *,
        name: str = "New Blueprint",
        workspace_id: str | None = None,
    ) -> BlueprintWorkspace:
        ws_id = workspace_id or f"w_{uuid.uuid4().hex[:10]}"
        resolved_name = _validate_workspace_name(name)
        blank_raw = make_blank_blueprint_raw(name=resolved_name)
        return cls(
            workspace_id=ws_id,
            name=resolved_name,
            source_path=None,
            catalog=catalog,
            raw_data=blank_raw,
        )

    def _rebuild_current_loaded(self) -> None:
        self.current_loaded = parse_blueprint_data(
            self.current_raw,
            self.catalog,
            source_path=self.source_path,
            name=self.name,
            blueprint_id=f"{self.workspace_id}_r{self.revision}",
            keep_raw=False,
        )

    def _push_undo(self, label: str, prev_raw: dict[str, Any]) -> None:
        self.undo_stack.append((label, prev_raw))
        if len(self.undo_stack) > MAX_UNDO_DEPTH:
            self.undo_stack = self.undo_stack[-MAX_UNDO_DEPTH:]
            self._history_truncated = True
        self.redo_stack.clear()
        self.revision += 1

    def _commit_construct(
        self,
        *,
        construct_index: int,
        occ: _ConstructOccupancy,
        prev_raw: dict[str, Any],
        label: str,
    ) -> None:
        kept_blocks: list[dict[str, Any]] = []
        old_to_new_index: dict[int, int] = {}

        for idx, blk in enumerate(occ.blocks):
            if not occ.alive[idx]:
                continue
            new_idx = len(kept_blocks)
            old_idx = blk["old_index"]
            entry: dict[str, Any] = {
                "position": list(blk["position"]),
                "rotation_index": blk["rotation_index"],
                "color_index": blk["color_index"],
            }
            if blk["guid"] is not None:
                entry["guid"] = blk["guid"]
            else:
                entry["block_id"] = blk["block_id"]
            if old_idx is not None:
                old_to_new_index[old_idx] = new_idx
            else:
                if "block_data" in blk:
                    entry["block_data_body"] = blk["block_data"]
                if "string_data_entries" in blk:
                    entry["string_data_entries"] = copy.deepcopy(blk["string_data_entries"])
                if "bp1" in blk:
                    entry["bp1"] = blk["bp1"]
                if "bp2" in blk:
                    entry["bp2"] = blk["bp2"]
                if blk.get("state", "0") != "0":
                    entry["block_state"] = blk["state"]
            kept_blocks.append(entry)

        updated_raw = apply_construct_mutations_to_raw(
            self.current_raw,
            construct_index,
            catalog=self.catalog,
            new_blocks=kept_blocks,
            old_to_new_index=old_to_new_index,
        )

        self._push_undo(label, prev_raw)
        self.current_raw = updated_raw
        self._rebuild_current_loaded()

    def _try_place(
        self,
        occ: _ConstructOccupancy,
        *,
        item: CatalogItem | None,
        guid: str | None,
        block_id: int | None,
        pos: tuple[int, int, int],
        blr: int,
        bci: int,
        overwrite: bool,
        initial_count: int,
        protected_indices: set[int] | None = None,
        state: str = "0",
        block_data: bytes | None = None,
        string_data: Any = None,
        has_string_data: bool = False,
    ) -> tuple[int | None, int, int, int]:
        """Attempt to place one block, returning `(new_idx_or_none, placed_delta, deleted_delta, skipped_delta)`."""
        hits = occ.collisions(item, pos, blr)
        if hits:
            if not overwrite:
                return None, 0, 0, 1
            if protected_indices and (hits & protected_indices):
                return None, 0, 0, 1
            deleted_delta = 0
            placed_delta = 0
            for hit_idx in hits:
                if occ.remove(hit_idx):
                    if hit_idx < initial_count:
                        deleted_delta += 1
                    else:
                        placed_delta -= 1
        else:
            deleted_delta = 0
            placed_delta = 0

        rec: dict[str, Any] = {
            "old_index": None,
            "block_id": block_id if block_id is not None else -1,
            "guid": guid,
            "position": pos,
            "rotation_index": blr,
            "color_index": bci,
            "state": state,
        }
        if block_data is not None:
            rec["block_data"] = block_data
        if has_string_data:
            rec["string_data_entries"] = copy.deepcopy(string_data)
        new_idx = occ.add(rec)
        return new_idx, placed_delta + 1, deleted_delta, 0

    def apply_operation(self, op: dict[str, Any]) -> dict[str, Any]:
        """Apply one command dict to the workspace under lock and return `last_op` summary."""
        if not isinstance(op, dict):
            raise ValueError("Operation must be a JSON object")
        op_type = op.get("type")
        if not isinstance(op_type, str) or op_type not in _SUPPORTED_OPS:
            raise ValueError(f"Unsupported operation type: {op_type!r}")

        with self._lock:
            if op_type == "rename":
                return self._op_rename(op)

            c_idx = _validate_construct_index(self.current_raw, op.get("construct_index", 0))
            if op_type == "place_blocks":
                return self._op_place_blocks(c_idx, op)
            if op_type == "delete_blocks":
                return self._op_delete_blocks(c_idx, op)
            if op_type == "delete_region":
                return self._op_delete_region(c_idx, op)
            if op_type == "fill_box":
                return self._op_fill_box(c_idx, op)
            if op_type == "refit_material":
                return self._op_refit_material(c_idx, op)
            if op_type == "paint_region":
                return self._op_paint_region(c_idx, op)
            if op_type == "copy_paste_region":
                return self._op_copy_paste_region(c_idx, op)
            if op_type == "mirror_region":
                return self._op_mirror_region(c_idx, op)
            raise ValueError(f"Unsupported operation type: {op_type!r}")

    def _op_rename(self, op: dict[str, Any]) -> dict[str, Any]:
        new_name = _validate_workspace_name(op.get("name"))
        if new_name == self.name:
            return {
                "type": "rename",
                "label": f"Name already '{new_name}'",
                "placed": 0,
                "deleted": 0,
                "changed": 0,
                "skipped": 0,
            }
        prev_raw = self.current_raw
        label = f"Rename to {new_name}"
        renamed = dict(self.current_raw)
        renamed["Name"] = new_name
        bp_root = renamed.get("Blueprint")
        if isinstance(bp_root, dict):
            bp_copy = dict(bp_root)
            bp_copy["blueprintName"] = new_name
            renamed["Blueprint"] = bp_copy
        self._push_undo(label, prev_raw)
        self.name = new_name
        self.current_raw = renamed
        self._rebuild_current_loaded()
        return {
            "type": "rename",
            "label": label,
            "placed": 0,
            "deleted": 0,
            "changed": 1,
            "skipped": 0,
        }

    def _op_place_blocks(self, c_idx: int, op: dict[str, Any]) -> dict[str, Any]:
        raw_blocks = op.get("blocks")
        if not isinstance(raw_blocks, list):
            raise ValueError("place_blocks requires a 'blocks' list")
        if len(raw_blocks) > MAX_OPS_BLOCKS_PER_CALL:
            raise ValueError(f"place_blocks exceeds maximum of {MAX_OPS_BLOCKS_PER_CALL} blocks")
        overwrite = bool(op.get("overwrite", False))
        mirror = _parse_mirror(op.get("mirror"))

        # Validate entire batch upfront before mutating anything.
        validated: list[tuple[str, CatalogItem, tuple[int, int, int], int, int]] = []
        for idx, spec in enumerate(raw_blocks):
            if not isinstance(spec, dict):
                raise ValueError(f"blocks[{idx}] must be an object")
            guid = spec.get("guid")
            if not isinstance(guid, str) or not guid.strip():
                raise ValueError(f"blocks[{idx}].guid must be a non-empty string")
            guid = guid.strip()
            item = self.catalog.get(guid)
            if item is None:
                raise ValueError(f"Unknown block guid: {guid}")
            pos = _require_pos(spec.get("position"), f"blocks[{idx}].position")
            blr = _require_blr(spec.get("rotation_index", 0), f"blocks[{idx}].rotation_index")
            bci = _require_color_index(spec.get("color_index", 0), f"blocks[{idx}].color_index")
            validated.append((guid, item, pos, blr, bci))

        prev_raw = self.current_raw
        working = _extract_construct_blocks(self.current_raw, c_idx)
        initial_count = len(working)
        occ = _ConstructOccupancy(self.catalog, working)

        placed = 0
        deleted = 0
        skipped = 0
        for guid, item, pos, blr, bci in validated:
            primary_is_deco, primary_voxels = occ.voxels_for(item, pos, blr)
            primary_idx, dp, dd, ds = self._try_place(
                occ,
                item=item,
                guid=guid,
                block_id=None,
                pos=pos,
                blr=blr,
                bci=bci,
                overwrite=overwrite,
                initial_count=initial_count,
            )
            placed += dp
            deleted += dd
            skipped += ds

            if mirror.enabled:
                m_guid, m_pos, m_blr = compute_mirrored_placement(self.catalog, guid, pos, blr, mirror)
                if m_guid == guid and m_pos == pos and m_blr == blr:
                    continue
                m_item = self.catalog.get(m_guid) or item
                m_is_deco, m_voxels = occ.voxels_for(m_item, m_pos, m_blr)
                if m_is_deco == primary_is_deco and (set(m_voxels) & set(primary_voxels)):
                    continue
                _, mp, md, ms = self._try_place(
                    occ,
                    item=m_item,
                    guid=m_guid,
                    block_id=None,
                    pos=m_pos,
                    blr=m_blr,
                    bci=bci,
                    overwrite=overwrite,
                    initial_count=initial_count,
                    protected_indices={primary_idx} if primary_idx is not None else None,
                )
                placed += mp
                deleted += md
                skipped += ms

        label = f"Placed {placed} block{'s' if placed != 1 else ''}"
        if placed > 0 or deleted > 0:
            self._commit_construct(construct_index=c_idx, occ=occ, prev_raw=prev_raw, label=label)
        return {
            "type": "place_blocks",
            "label": label,
            "placed": placed,
            "deleted": deleted,
            "changed": 0,
            "skipped": skipped,
        }

    def _op_delete_blocks(self, c_idx: int, op: dict[str, Any]) -> dict[str, Any]:
        raw_indices = op.get("block_indices")
        if not isinstance(raw_indices, list):
            raise ValueError("delete_blocks requires a 'block_indices' list")
        mirror = _parse_mirror(op.get("mirror"))

        prev_raw = self.current_raw
        working = _extract_construct_blocks(self.current_raw, c_idx)
        initial_count = len(working)
        requested: list[int] = []
        seen: set[int] = set()
        for i, raw_idx in enumerate(raw_indices):
            b_idx = _require_int(raw_idx, f"block_indices[{i}]")
            if b_idx < 0 or b_idx >= initial_count:
                raise ValueError(f"block_index out of range: {b_idx}")
            if b_idx not in seen:
                seen.add(b_idx)
                requested.append(b_idx)

        occ = _ConstructOccupancy(self.catalog, working)
        to_delete: set[int] = set(requested)
        if mirror.enabled:
            for b_idx in requested:
                counter = occ.find_mirror_counterpart(b_idx, mirror, limit_idx=initial_count)
                if counter is not None:
                    to_delete.add(counter)

        deleted = sum(1 for b_idx in to_delete if occ.remove(b_idx))
        label = f"Deleted {deleted} block{'s' if deleted != 1 else ''}"
        if deleted > 0:
            self._commit_construct(construct_index=c_idx, occ=occ, prev_raw=prev_raw, label=label)
        return {
            "type": "delete_blocks",
            "label": label,
            "placed": 0,
            "deleted": deleted,
            "changed": 0,
            "skipped": 0,
        }

    def _op_delete_region(self, c_idx: int, op: dict[str, Any]) -> dict[str, Any]:
        min_pos = _require_pos(op.get("min_pos"), "min_pos")
        max_pos = _require_pos(op.get("max_pos"), "max_pos")
        lo, hi = _normalize_box(min_pos, max_pos)
        mirror = _parse_mirror(op.get("mirror"))
        m_box = _mirror_box(lo, hi, mirror) if mirror.enabled else None

        prev_raw = self.current_raw
        working = _extract_construct_blocks(self.current_raw, c_idx)
        occ = _ConstructOccupancy(self.catalog, working)

        to_delete: list[int] = []
        for idx, blk in enumerate(working):
            item = self.catalog.get(blk["guid"]) if blk["guid"] else None
            hit = _block_intersects_box(item, blk["position"], blk["rotation_index"], lo, hi)
            if not hit and m_box is not None:
                hit = _block_intersects_box(item, blk["position"], blk["rotation_index"], m_box[0], m_box[1])
            if hit:
                to_delete.append(idx)

        deleted = sum(1 for idx in to_delete if occ.remove(idx))
        label = f"Deleted {deleted} block{'s' if deleted != 1 else ''} in region"
        if deleted > 0:
            self._commit_construct(construct_index=c_idx, occ=occ, prev_raw=prev_raw, label=label)
        return {
            "type": "delete_region",
            "label": label,
            "placed": 0,
            "deleted": deleted,
            "changed": 0,
            "skipped": 0,
        }

    def _op_fill_box(self, c_idx: int, op: dict[str, Any]) -> dict[str, Any]:
        min_pos = _require_pos(op.get("min_pos"), "min_pos")
        max_pos = _require_pos(op.get("max_pos"), "max_pos")
        lo, hi = _normalize_box(min_pos, max_pos)

        guid = op.get("guid")
        if not isinstance(guid, str) or not guid.strip():
            raise ValueError("fill_box requires a non-empty 'guid'")
        guid = guid.strip()
        item = self.catalog.get(guid)
        if item is None:
            raise ValueError(f"Unknown block guid: {guid}")

        blr = _require_blr(op.get("rotation_index", 0), "rotation_index")
        bci = _require_color_index(op.get("color_index", 0), "color_index")
        overwrite = bool(op.get("overwrite", False))
        hollow = bool(op.get("hollow", False))
        mirror = _parse_mirror(op.get("mirror"))

        dx = hi[0] - lo[0] + 1
        dy = hi[1] - lo[1] + 1
        dz = hi[2] - lo[2] + 1
        min_o, max_o = _rotated_offset_bounds(item, blr)
        step_x = max(1, max_o[0] - min_o[0] + 1)
        step_y = max(1, max_o[1] - min_o[1] + 1)
        step_z = max(1, max_o[2] - min_o[2] + 1)

        if hollow:
            if dx <= 2 or dy <= 2 or dz <= 2:
                est_count = dx * dy * dz
            else:
                est_count = dx * dy * dz - (dx - 2) * (dy - 2) * (dz - 2)
        else:
            nx = dx // step_x
            ny = dy // step_y
            nz = dz // step_z
            est_count = nx * ny * nz

        total_est = est_count * (2 if mirror.enabled else 1)
        if total_est > MAX_OPS_BLOCKS_PER_CALL:
            raise ValueError(
                f"fill_box exceeds maximum of {MAX_OPS_BLOCKS_PER_CALL} blocks ({total_est} requested)"
            )

        positions: list[tuple[int, int, int]] = []
        if hollow:
            has_interior = dx > 2 and dy > 2 and dz > 2
            int_lo = (lo[0] + 1, lo[1] + 1, lo[2] + 1)
            int_hi = (hi[0] - 1, hi[1] - 1, hi[2] - 1)
            ax_start, ax_end = lo[0] - min_o[0], hi[0] - max_o[0]
            ay_start, ay_end = lo[1] - min_o[1], hi[1] - max_o[1]
            az_start, az_end = lo[2] - min_o[2], hi[2] - max_o[2]
            for x in range(ax_start, ax_end + 1):
                for y in range(ay_start, ay_end + 1):
                    for z in range(az_start, az_end + 1):
                        vx0, vx1 = x + min_o[0], x + max_o[0]
                        vy0, vy1 = y + min_o[1], y + max_o[1]
                        vz0, vz1 = z + min_o[2], z + max_o[2]
                        if has_interior:
                            if not (vx1 < int_lo[0] or vx0 > int_hi[0] or vy1 < int_lo[1] or vy0 > int_hi[1] or vz1 < int_lo[2] or vz0 > int_hi[2]):
                                continue
                        positions.append((x, y, z))
        else:
            x = lo[0] - min_o[0]
            while x + max_o[0] <= hi[0]:
                y = lo[1] - min_o[1]
                while y + max_o[1] <= hi[1]:
                    z = lo[2] - min_o[2]
                    while z + max_o[2] <= hi[2]:
                        positions.append((x, y, z))
                        z += step_z
                    y += step_y
                x += step_x

        prev_raw = self.current_raw
        working = _extract_construct_blocks(self.current_raw, c_idx)
        initial_count = len(working)
        occ = _ConstructOccupancy(self.catalog, working)
        batch_indices: set[int] = set()

        placed = 0
        deleted = 0
        skipped = 0
        attempts = 0
        for pos in positions:
            attempts += 1
            if attempts > MAX_OPS_BLOCKS_PER_CALL:
                raise ValueError(f"fill_box exceeds maximum of {MAX_OPS_BLOCKS_PER_CALL} placements")
            primary_is_deco, primary_voxels = occ.voxels_for(item, pos, blr)
            p_idx, dp, dd, ds = self._try_place(
                occ,
                item=item,
                guid=guid,
                block_id=None,
                pos=pos,
                blr=blr,
                bci=bci,
                overwrite=overwrite,
                initial_count=initial_count,
                protected_indices=batch_indices,
            )
            placed += dp
            deleted += dd
            skipped += ds
            if p_idx is not None:
                batch_indices.add(p_idx)

            if mirror.enabled:
                m_guid, m_pos, m_blr = compute_mirrored_placement(self.catalog, guid, pos, blr, mirror)
                if m_guid == guid and m_pos == pos and m_blr == blr:
                    continue
                m_item = self.catalog.get(m_guid) or item
                m_is_deco, m_voxels = occ.voxels_for(m_item, m_pos, m_blr)
                if m_is_deco == primary_is_deco and (set(m_voxels) & set(primary_voxels)):
                    continue
                attempts += 1
                if attempts > MAX_OPS_BLOCKS_PER_CALL:
                    raise ValueError(f"fill_box exceeds maximum of {MAX_OPS_BLOCKS_PER_CALL} mirrored placements")
                m_idx, mp, md, ms = self._try_place(
                    occ,
                    item=m_item,
                    guid=m_guid,
                    block_id=None,
                    pos=m_pos,
                    blr=m_blr,
                    bci=bci,
                    overwrite=overwrite,
                    initial_count=initial_count,
                    protected_indices=batch_indices,
                )
                placed += mp
                deleted += md
                skipped += ms
                if m_idx is not None:
                    batch_indices.add(m_idx)

        verb = "Hollow box" if hollow else "Fill box"
        label = f"{verb} placed {placed} block{'s' if placed != 1 else ''}"
        if placed > 0 or deleted > 0:
            self._commit_construct(construct_index=c_idx, occ=occ, prev_raw=prev_raw, label=label)
        return {
            "type": "fill_box",
            "label": label,
            "placed": placed,
            "deleted": deleted,
            "changed": 0,
            "skipped": skipped,
        }

    def _op_refit_material(self, c_idx: int, op: dict[str, Any]) -> dict[str, Any]:
        from_mat = op.get("from_material")
        to_mat = op.get("to_material")
        if not isinstance(from_mat, str) or not from_mat.strip():
            raise ValueError("refit_material requires a non-empty 'from_material'")
        if not isinstance(to_mat, str) or not to_mat.strip():
            raise ValueError("refit_material requires a non-empty 'to_material'")
        from_low = from_mat.strip().lower()
        to_clean = to_mat.strip()

        raw_min = op.get("min_pos")
        raw_max = op.get("max_pos")
        if (raw_min is None) != (raw_max is None):
            raise ValueError("Provide both min_pos and max_pos, or neither")
        box: tuple[tuple[int, int, int], tuple[int, int, int]] | None = None
        if raw_min is not None and raw_max is not None:
            box = _normalize_box(_require_pos(raw_min, "min_pos"), _require_pos(raw_max, "max_pos"))

        prev_raw = self.current_raw
        working = _extract_construct_blocks(self.current_raw, c_idx)
        occ = _ConstructOccupancy(self.catalog, working)

        changed = 0
        skipped = 0
        for blk in working:
            guid = blk["guid"]
            if not guid:
                continue
            item = self.catalog.get(guid)
            if item is None:
                continue
            if box is not None and not _block_intersects_box(item, blk["position"], blk["rotation_index"], box[0], box[1]):
                continue
            if item.material_group.strip().lower() != from_low:
                continue
            target = self.catalog.find_refit_target(guid, to_clean)
            if target is None:
                skipped += 1
                continue
            if target.guid == guid:
                continue
            blk["guid"] = target.guid
            changed += 1

        label = f"Refitted {changed} block{'s' if changed != 1 else ''} ({from_mat.strip()} -> {to_clean})"
        if changed > 0:
            self._commit_construct(construct_index=c_idx, occ=occ, prev_raw=prev_raw, label=label)
        return {
            "type": "refit_material",
            "label": label,
            "placed": 0,
            "deleted": 0,
            "changed": changed,
            "skipped": skipped,
        }

    def _op_paint_region(self, c_idx: int, op: dict[str, Any]) -> dict[str, Any]:
        bci = _require_color_index(op.get("color_index", 0), "color_index")
        raw_indices = op.get("block_indices")
        raw_min = op.get("min_pos")
        raw_max = op.get("max_pos")
        mirror = _parse_mirror(op.get("mirror"))

        has_indices = raw_indices is not None
        has_box = raw_min is not None or raw_max is not None
        if not has_indices and not has_box:
            raise ValueError("paint_region requires block_indices or min_pos/max_pos")
        if has_box and (raw_min is None or raw_max is None):
            raise ValueError("paint_region requires both min_pos and max_pos when using a box")

        prev_raw = self.current_raw
        working = _extract_construct_blocks(self.current_raw, c_idx)
        initial_count = len(working)
        occ = _ConstructOccupancy(self.catalog, working)

        targets: set[int] = set()
        if has_indices:
            if not isinstance(raw_indices, list):
                raise ValueError("block_indices must be a list")
            for i, raw_idx in enumerate(raw_indices):
                b_idx = _require_int(raw_idx, f"block_indices[{i}]")
                if b_idx < 0 or b_idx >= initial_count:
                    raise ValueError(f"block_index out of range: {b_idx}")
                targets.add(b_idx)
                if mirror.enabled:
                    counter = occ.find_mirror_counterpart(b_idx, mirror, limit_idx=initial_count)
                    if counter is not None:
                        targets.add(counter)

        if has_box:
            assert raw_min is not None and raw_max is not None
            lo, hi = _normalize_box(_require_pos(raw_min, "min_pos"), _require_pos(raw_max, "max_pos"))
            m_box = _mirror_box(lo, hi, mirror) if mirror.enabled else None
            for idx, blk in enumerate(working):
                item = self.catalog.get(blk["guid"]) if blk["guid"] else None
                hit = _block_intersects_box(item, blk["position"], blk["rotation_index"], lo, hi)
                if not hit and m_box is not None:
                    hit = _block_intersects_box(item, blk["position"], blk["rotation_index"], m_box[0], m_box[1])
                if hit:
                    targets.add(idx)

        changed = 0
        for idx in targets:
            if working[idx]["color_index"] != bci:
                working[idx]["color_index"] = bci
                changed += 1

        label = f"Painted {changed} block{'s' if changed != 1 else ''}"
        if changed > 0:
            self._commit_construct(construct_index=c_idx, occ=occ, prev_raw=prev_raw, label=label)
        return {
            "type": "paint_region",
            "label": label,
            "placed": 0,
            "deleted": 0,
            "changed": changed,
            "skipped": 0,
        }

    def _op_copy_paste_region(self, c_idx: int, op: dict[str, Any]) -> dict[str, Any]:
        lo, hi = _normalize_box(
            _require_pos(op.get("min_pos"), "min_pos"),
            _require_pos(op.get("max_pos"), "max_pos"),
        )
        offset = _require_pos(op.get("offset"), "offset")
        overwrite = bool(op.get("overwrite", False))

        prev_raw = self.current_raw
        working = _extract_construct_blocks(self.current_raw, c_idx)
        initial_count = len(working)
        occ = _ConstructOccupancy(self.catalog, working)

        sources: list[dict[str, Any]] = []
        for blk in working:
            item = self.catalog.get(blk["guid"]) if blk["guid"] else None
            if _block_intersects_box(item, blk["position"], blk["rotation_index"], lo, hi):
                sources.append(copy.deepcopy(blk))

        if len(sources) > MAX_OPS_BLOCKS_PER_CALL:
            raise ValueError(
                f"copy_paste_region exceeds maximum of {MAX_OPS_BLOCKS_PER_CALL} blocks ({len(sources)})"
            )

        if offset == (0, 0, 0):
            return {
                "type": "copy_paste_region",
                "label": "Copy skipped (zero offset)",
                "placed": 0,
                "deleted": 0,
                "changed": 0,
                "skipped": len(sources),
            }

        batch_indices: set[int] = set()
        placed = 0
        deleted = 0
        skipped = 0
        for src in sources:
            new_pos = (
                src["position"][0] + offset[0],
                src["position"][1] + offset[1],
                src["position"][2] + offset[2],
            )
            item = self.catalog.get(src["guid"]) if src["guid"] else None
            n_idx, dp, dd, ds = self._try_place(
                occ,
                item=item,
                guid=src["guid"],
                block_id=src["block_id"],
                pos=new_pos,
                blr=src["rotation_index"],
                bci=src["color_index"],
                overwrite=overwrite,
                initial_count=initial_count,
                protected_indices=batch_indices,
                state=src.get("state", "0"),
                block_data=src.get("block_data"),
                string_data=src.get("string_data_entries"),
                has_string_data="string_data_entries" in src,
            )
            placed += dp
            deleted += dd
            skipped += ds
            if n_idx is not None:
                if "bp1" in src:
                    occ.blocks[n_idx]["bp1"] = src["bp1"]
                if "bp2" in src:
                    occ.blocks[n_idx]["bp2"] = src["bp2"]
                batch_indices.add(n_idx)

        label = f"Copied {placed} block{'s' if placed != 1 else ''}"
        if placed > 0 or deleted > 0:
            self._commit_construct(construct_index=c_idx, occ=occ, prev_raw=prev_raw, label=label)
        return {
            "type": "copy_paste_region",
            "label": label,
            "placed": placed,
            "deleted": deleted,
            "changed": 0,
            "skipped": skipped,
        }

    def _op_mirror_region(self, c_idx: int, op: dict[str, Any]) -> dict[str, Any]:
        lo, hi = _normalize_box(
            _require_pos(op.get("min_pos"), "min_pos"),
            _require_pos(op.get("max_pos"), "max_pos"),
        )
        axis = _require_axis(op.get("axis", "x"), "axis")
        plane = _require_half_int_plane(op.get("plane", 0.0), "plane")
        overwrite = bool(op.get("overwrite", False))
        mirror = MirrorConfig(enabled=True, axis=axis, plane=plane)

        prev_raw = self.current_raw
        working = _extract_construct_blocks(self.current_raw, c_idx)
        initial_count = len(working)
        occ = _ConstructOccupancy(self.catalog, working)

        sources: list[tuple[int, dict[str, Any]]] = []
        for idx, blk in enumerate(working):
            item = self.catalog.get(blk["guid"]) if blk["guid"] else None
            if _block_intersects_box(item, blk["position"], blk["rotation_index"], lo, hi):
                sources.append((idx, copy.deepcopy(blk)))

        if len(sources) > MAX_OPS_BLOCKS_PER_CALL:
            raise ValueError(
                f"mirror_region exceeds maximum of {MAX_OPS_BLOCKS_PER_CALL} blocks ({len(sources)})"
            )

        batch_indices: set[int] = set()
        placed = 0
        deleted = 0
        skipped = 0
        for src_idx, src in sources:
            m_guid_str, m_pos, m_blr = compute_mirrored_placement(
                self.catalog,
                src["guid"] or "",
                src["position"],
                src["rotation_index"],
                mirror,
            )
            m_guid: str | None = m_guid_str if src["guid"] is not None else None
            if m_guid == src["guid"] and m_pos == src["position"] and m_blr == src["rotation_index"]:
                continue
            m_item = self.catalog.get(m_guid) if m_guid else None
            m_is_deco, m_voxels = occ.voxels_for(m_item, m_pos, m_blr)
            if m_is_deco == occ.block_is_deco[src_idx] and set(m_voxels) & set(occ.block_voxels[src_idx]):
                continue
            n_idx, dp, dd, ds = self._try_place(
                occ,
                item=m_item,
                guid=m_guid,
                block_id=src["block_id"],
                pos=m_pos,
                blr=m_blr,
                bci=src["color_index"],
                overwrite=overwrite,
                initial_count=initial_count,
                protected_indices=batch_indices | {src_idx},
                state=src.get("state", "0"),
                block_data=src.get("block_data"),
                string_data=src.get("string_data_entries"),
                has_string_data="string_data_entries" in src,
            )
            placed += dp
            deleted += dd
            skipped += ds
            if n_idx is not None:
                if "bp1" in src:
                    occ.blocks[n_idx]["bp1"] = src["bp1"]
                if "bp2" in src:
                    occ.blocks[n_idx]["bp2"] = src["bp2"]
                batch_indices.add(n_idx)

        label = f"Mirrored {placed} block{'s' if placed != 1 else ''}"
        if placed > 0 or deleted > 0:
            self._commit_construct(construct_index=c_idx, occ=occ, prev_raw=prev_raw, label=label)
        return {
            "type": "mirror_region",
            "label": label,
            "placed": placed,
            "deleted": deleted,
            "changed": 0,
            "skipped": skipped,
        }

    def undo(self) -> dict[str, Any]:
        """Undo the most recent mutating operation."""
        with self._lock:
            if not self.undo_stack:
                return {
                    "type": "undo",
                    "label": "Nothing to undo",
                    "placed": 0,
                    "deleted": 0,
                    "changed": 0,
                    "skipped": 0,
                }
            label, prev_raw = self.undo_stack.pop()
            self.redo_stack.append((label, self.current_raw))
            self.current_raw = prev_raw
            prev_bp = prev_raw.get("Blueprint")
            if isinstance(prev_raw.get("Name"), str) and prev_raw["Name"].strip():
                self.name = prev_raw["Name"].strip()
            elif isinstance(prev_bp, dict) and isinstance(prev_bp.get("blueprintName"), str) and prev_bp["blueprintName"].strip():
                self.name = prev_bp["blueprintName"].strip()
            else:
                self.name = self._initial_name
            self.revision += 1
            self._rebuild_current_loaded()
            return {
                "type": "undo",
                "label": f"Undid: {label}",
                "placed": 0,
                "deleted": 0,
                "changed": 0,
                "skipped": 0,
            }

    def redo(self) -> dict[str, Any]:
        """Redo the most recently undone operation."""
        with self._lock:
            if not self.redo_stack:
                return {
                    "type": "redo",
                    "label": "Nothing to redo",
                    "placed": 0,
                    "deleted": 0,
                    "changed": 0,
                    "skipped": 0,
                }
            label, next_raw = self.redo_stack.pop()
            self.undo_stack.append((label, self.current_raw))
            self.current_raw = next_raw
            next_bp = next_raw.get("Blueprint")
            if isinstance(next_raw.get("Name"), str) and next_raw["Name"].strip():
                self.name = next_raw["Name"].strip()
            elif isinstance(next_bp, dict) and isinstance(next_bp.get("blueprintName"), str) and next_bp["blueprintName"].strip():
                self.name = next_bp["blueprintName"].strip()
            else:
                self.name = self._initial_name
            self.revision += 1
            self._rebuild_current_loaded()
            return {
                "type": "redo",
                "label": f"Redid: {label}",
                "placed": 0,
                "deleted": 0,
                "changed": 0,
                "skipped": 0,
            }

    def to_response(
        self,
        *,
        include_instances: bool = True,
        last_op: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Serialize workspace state into the Tier 4 `EditorWorkspaceResponse` dict."""
        with self._lock:
            scene = self.current_loaded.scene if include_instances else strip_scene_instances(self.current_loaded.scene)
            return {
                "workspace_id": self.workspace_id,
                "name": self.name,
                "source_path": self.source_path,
                "revision": self.revision,
                "dirty": self._history_truncated or (self.current_raw is not self.original_raw),
                "can_undo": len(self.undo_stack) > 0,
                "can_redo": len(self.redo_stack) > 0,
                "undo_depth": len(self.undo_stack),
                "redo_depth": len(self.redo_stack),
                "last_op": last_op,
                "scene": scene,
            }

    def diff_against_original(self, *, align_origin: bool = False) -> LoadedDiff:
        """Compute a Tier 2 diff from the original snapshot to the current workspace state."""
        with self._lock:
            orig = self.original_loaded
            cur = self.current_loaded
            cat = self.catalog
        return diff_blueprints(orig, cur, cat, align_origin=align_origin)

    def lint_current(self, options: LintOptions | None = None) -> LoadedLint:
        """Run the Tier 3 vulnerability linter against the current workspace state."""
        with self._lock:
            cur = self.current_loaded
            cat = self.catalog
        return lint_blueprint(cur, cat, options)

    def export_bytes(self) -> bytes:
        """Serialize the current blueprint JSON into UTF-8 bytes."""
        with self._lock:
            snapshot = copy.deepcopy(self.current_raw)
        return serialize_blueprint_json(snapshot)
