"""Tier 4 command-driven persistent incremental CAD workspace engine for From The Depths blueprints."""

from __future__ import annotations

import math
import threading
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from .blueprint import (
    IDENTITY_POS,
    IDENTITY_ROT,
    UNMAPPED_CATEGORY,
    UNMAPPED_CATEGORY_COLOR,
    UNMAPPED_LOD_COLOR,
    LoadedBlueprint,
    _parse_palette,
    armour_color_for,
    parse_blueprint_data,
    summarize_construct_subsystems,
)
from .catalog import Catalog, CatalogItem, DEFAULT_ATTACH, DEFAULT_FLAGS
from .diff import LoadedDiff, diff_blueprints
from .incremental_diff import BlockSnap, IncrementalWorkspaceDiff
from .incremental_lint import IncrementalWorkspaceLint
from .linter import LintOptions, LoadedLint, lint_blueprint
from .prefab_stamp import (
    PlannedAttachedSC,
    PrefabStampError,
    prepare_prefab_placement,
)
from .rotations import (
    Quat,
    Vec3,
    blr_matrix,
    blr_quaternion,
    combine_transform,
    mat_apply,
    mirror_blr,
    parse_quat,
    parse_vec3,
    quat_mul,
    quat_rotate,
)
from .serializer import (
    apply_construct_mutations_to_raw,
    decode_block_data_records,
    decode_block_states,
    make_blank_blueprint_raw,
    materialize_construct_tree_to_raw,
    serialize_blueprint_json,
)

MAX_UNDO_DEPTH = 50
MAX_OPS_BLOCKS_PER_CALL = 20000
MAX_DELTA_PATCH_BLOCKS = 20000
MAX_NAME_LENGTH = 128


class WorkspaceRevisionConflictError(ValueError):
    """Raised when a workspace mutation's expected_revision does not match the live revision."""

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
    "move_region",
    "mirror_region",
    "rename",
})

_BLR_MATS: tuple[tuple[tuple[int, int, int], ...], ...] = tuple(blr_matrix(i) for i in range(24))
_BLR_QUATS: tuple[Quat, ...] = tuple(blr_quaternion(i) for i in range(24))
_SINGLE_OFFSET: tuple[tuple[int, int, int], ...] = ((0, 0, 0),)
_NEIGHBOR_OFFSETS: tuple[tuple[int, int, int], ...] = (
    (1, 0, 0),
    (-1, 0, 0),
    (0, 1, 0),
    (0, -1, 0),
    (0, 0, 1),
    (0, 0, -1),
)
_UNMAPPED_LOD_TUPLE: tuple[float, float, float] = (
    UNMAPPED_LOD_COLOR[0],
    UNMAPPED_LOD_COLOR[1],
    UNMAPPED_LOD_COLOR[2],
)
_UNMAPPED_CAT_TUPLE: tuple[float, float, float] = (
    UNMAPPED_CATEGORY_COLOR[0],
    UNMAPPED_CATEGORY_COLOR[1],
    UNMAPPED_CATEGORY_COLOR[2],
)
_UNMAPPED_ARMOUR_TUPLE: tuple[float, float, float] = armour_color_for(0.0)


@dataclass(slots=True)
class MirrorConfig:
    """Symmetry mirror plane settings in construct-local coordinates."""

    enabled: bool = False
    axis: str = "x"
    plane: float = 0.0


@dataclass(slots=True)
class _ItemCacheEntry:
    item: CatalogItem
    mesh_guid: str | None
    is_deco: bool
    is_no_occlude: bool
    is_opaque: bool
    is_single_voxel: bool
    local_center: tuple[float, float, float]
    extents: tuple[float, float, float]
    hx: float
    hy: float
    hz: float
    lod_rgb: tuple[float, float, float]
    cat_rgb: tuple[float, float, float]
    armour_rgb: tuple[float, float, float]
    voxel_count: int
    cost: float
    weight: float
    category: str
    category_label: str
    material_group: str


@dataclass(slots=True)
class _WorkspaceBlock:
    instance_index: int
    construct_index: int
    block_index: int
    block_id: int
    guid: str | None
    position: tuple[int, int, int]
    rotation_index: int
    color_index: int
    state: str
    block_data: bytes | None
    string_data_entries: list[str] | None
    bp1: str | None
    bp2: str | None
    orig_index: int | None
    occluded: int

    def clone(self) -> _WorkspaceBlock:
        return _WorkspaceBlock(
            instance_index=self.instance_index,
            construct_index=self.construct_index,
            block_index=self.block_index,
            block_id=self.block_id,
            guid=self.guid,
            position=self.position,
            rotation_index=self.rotation_index,
            color_index=self.color_index,
            state=self.state,
            block_data=self.block_data,
            string_data_entries=list(self.string_data_entries) if self.string_data_entries is not None else None,
            bp1=self.bp1,
            bp2=self.bp2,
            orig_index=self.orig_index,
            occluded=self.occluded,
        )

    def mut_state(self) -> _BlockMutState:
        return _BlockMutState(
            guid=self.guid,
            block_id=self.block_id,
            color_index=self.color_index,
            rotation_index=self.rotation_index,
            position=self.position,
        )


@dataclass(slots=True)
class _BlockMutState:
    guid: str | None
    block_id: int
    color_index: int
    rotation_index: int
    position: tuple[int, int, int]


@dataclass(slots=True)
class _UndoDelta:
    label: str
    construct_index: int | None
    prev_name: str | None
    new_name: str | None
    removed: list[_WorkspaceBlock]
    added: list[_WorkspaceBlock]
    mutated: list[tuple[int, _BlockMutState, _BlockMutState]]
    is_block_edit: bool = True
    inserted_constructs: tuple[int, list[_ConstructState]] | None = None
    removed_constructs: tuple[int, list[_ConstructState]] | None = None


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
        "instance_indices": [],
        "occluded_flags": [],
    }


def strip_scene_instances(scene: dict[str, Any]) -> dict[str, Any]:
    """Return a shallow copy of a scene dict with heavy instance arrays cleared."""
    stripped = dict(scene)
    stripped["instances"] = empty_instances_payload()
    return stripped


def _empty_patch(construct_index: int, total_count: int, slot_capacity: int) -> dict[str, Any]:
    return {
        "construct_index": construct_index,
        "total_count": total_count,
        "slot_capacity": slot_capacity,
        "removed_instance_indices": [],
        "added": {
            "instance_indices": [],
            "construct_indices": [],
            "block_indices": [],
            "centers": [],
            "anchors": [],
            "extents": [],
            "quaternions": [],
            "paint_colors": [],
            "lod_colors": [],
            "category_colors": [],
            "armour_colors": [],
            "mesh_guids": [],
            "occluded_flags": [],
        },
        "updated": {
            "instance_indices": [],
            "centers": [],
            "anchors": [],
            "extents": [],
            "quaternions": [],
            "paint_colors": [],
            "lod_colors": [],
            "category_colors": [],
            "armour_colors": [],
            "mesh_guids": [],
            "occluded_flags": [],
        },
        "occlusion_updates": [],
        "new_mesh_guids": [],
    }


def _round_half_up(value: float) -> int:
    return math.floor(value + 0.5)


def _round4(value: float) -> float:
    return round(float(value), 4)


def _parse_int_pos_fast(raw: Any) -> tuple[int, int, int]:
    if isinstance(raw, str):
        parts = raw.split(",")
        if len(parts) == 3:
            s0, s1, s2 = parts
            try:
                return (int(s0), int(s1), int(s2))
            except ValueError:
                try:
                    f0, f1, f2 = float(s0), float(s1), float(s2)
                    if math.isfinite(f0) and math.isfinite(f1) and math.isfinite(f2):
                        return (int(round(f0)), int(round(f1)), int(round(f2)))
                except (ValueError, OverflowError):
                    pass
    fx, fy, fz = parse_vec3(raw)
    return (int(round(fx)), int(round(fy)), int(round(fz)))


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


def _is_no_occlude_item(item: CatalogItem | None) -> bool:
    if item is None:
        return False
    if "decoration" in item.roles:
        return True
    return "mimic" in item.display_name.lower() or "mimic" in item.raw_name.lower()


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
    rot = _BLR_MATS[blr if 0 <= blr < 24 else 0]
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
    rm = _BLR_MATS[blr if 0 <= blr < 24 else 0]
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


def _block_intersects_box(
    item: CatalogItem | None,
    pos: tuple[int, int, int],
    blr: int,
    lo: tuple[int, int, int],
    hi: tuple[int, int, int],
    *,
    voxels: tuple[tuple[int, int, int], ...] | None = None,
    is_deco: bool = False,
) -> bool:
    if _point_in_box(pos, lo, hi):
        return True
    if item is None or is_deco:
        return False
    iter_voxels = voxels if voxels is not None else _block_local_voxels(item, pos, blr)
    for voxel in iter_voxels:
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

    orig_off = mat_apply(_BLR_MATS[blr], orig_center)
    center = [px + orig_off[0], py + orig_off[1], pz + orig_off[2]]
    ax_i = _AXIS_INDEX[axis]
    center[ax_i] = 2.0 * plane - center[ax_i]

    new_off = mat_apply(_BLR_MATS[new_blr], new_center)
    new_pos = (
        _round_half_up(center[0] - new_off[0]),
        _round_half_up(center[1] - new_off[1]),
        _round_half_up(center[2] - new_off[2]),
    )
    return new_guid, new_pos, new_blr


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


def _occ_add(table: dict[tuple[int, int, int], int | set[int]], vx: tuple[int, int, int], slot_idx: int) -> None:
    cur = table.get(vx)
    if cur is None:
        table[vx] = slot_idx
    elif isinstance(cur, set):
        cur.add(slot_idx)
    elif cur != slot_idx:
        table[vx] = {cur, slot_idx}


def _occ_remove(table: dict[tuple[int, int, int], int | set[int]], vx: tuple[int, int, int], slot_idx: int) -> None:
    cur = table.get(vx)
    if cur is None:
        return
    if isinstance(cur, set):
        cur.discard(slot_idx)
        if len(cur) == 1:
            table[vx] = next(iter(cur))
        elif not cur:
            del table[vx]
    elif cur == slot_idx:
        del table[vx]


def _occ_collect(table: dict[tuple[int, int, int], int | set[int]], vx: tuple[int, int, int], out: set[int]) -> None:
    cur = table.get(vx)
    if cur is None:
        return
    if isinstance(cur, set):
        out.update(cur)
    else:
        out.add(cur)


def _walk_construct_nodes(raw: dict[str, Any]) -> list[tuple[dict[str, Any], int | None, Vec3, Quat, Vec3, Quat, bool]]:
    """Pre-order DFS construct list matching `blueprint.py` and `serializer.py`."""
    root_bp = raw.get("Blueprint")
    if not isinstance(root_bp, dict):
        raise ValueError("Invalid blueprint JSON: missing top-level 'Blueprint' object")
    out: list[tuple[dict[str, Any], int | None, Vec3, Quat, Vec3, Quat, bool]] = []

    def walk(
        node: dict[str, Any],
        parent_index: int | None,
        world_pos: Vec3,
        world_rot: Quat,
        local_pos_meta: Vec3,
        local_rot_meta: Quat,
        is_root: bool,
    ) -> None:
        c_idx = len(out)
        out.append((node, parent_index, world_pos, world_rot, local_pos_meta, local_rot_meta, is_root))
        for sc in node.get("SCs") or []:
            if not isinstance(sc, dict):
                continue
            sc_local_pos = parse_vec3(sc.get("LocalPosition"), default=IDENTITY_POS)
            sc_local_rot = parse_quat(sc.get("LocalRotation"), default=IDENTITY_ROT)
            child_world_pos, child_world_rot = combine_transform(
                world_pos, world_rot, sc_local_pos, sc_local_rot
            )
            walk(sc, c_idx, child_world_pos, child_world_rot, sc_local_pos, sc_local_rot, False)

    walk(root_bp, None, IDENTITY_POS, IDENTITY_ROT, IDENTITY_POS, IDENTITY_ROT, True)
    return out


class _ConstructOccupancy:
    """Persistent incremental occupancy & occlusion tracker for one construct."""

    def __init__(self, catalog: Catalog, offset_cache: dict[tuple[str, int], tuple[tuple[int, int, int], ...]]) -> None:
        self.catalog = catalog
        self._offset_cache = offset_cache
        self.solid_occ: dict[tuple[int, int, int], int | set[int]] = {}
        self.deco_occ: dict[tuple[int, int, int], int | set[int]] = {}
        self.opaque_occ: dict[tuple[int, int, int], int | set[int]] = {}
        self.slot_voxels: list[tuple[tuple[int, int, int], ...] | None] = []
        self.slot_is_deco: list[bool] = []
        self.slot_is_opaque: list[bool] = []
        self.slot_is_no_occlude: list[bool] = []

    def _offsets_for(self, info: _ItemCacheEntry | None, blr: int) -> tuple[tuple[int, int, int], ...]:
        if info is None or info.is_deco or info.is_single_voxel:
            return _SINGLE_OFFSET
        blr_mod = blr if 0 <= blr < 24 else 0
        key = (info.item.guid, blr_mod)
        cached = self._offset_cache.get(key)
        if cached is not None:
            return cached
        sn = info.item.size_neg
        sp = info.item.size_pos
        rot = _BLR_MATS[blr_mod]
        offsets: list[tuple[int, int, int]] = []
        for ox in range(-sn[0], sp[0] + 1):
            for oy in range(-sn[1], sp[1] + 1):
                for oz in range(-sn[2], sp[2] + 1):
                    offsets.append((
                        rot[0][0] * ox + rot[0][1] * oy + rot[0][2] * oz,
                        rot[1][0] * ox + rot[1][1] * oy + rot[1][2] * oz,
                        rot[2][0] * ox + rot[2][1] * oy + rot[2][2] * oz,
                    ))
        tup = tuple(offsets)
        self._offset_cache[key] = tup
        return tup

    def voxels_for(
        self,
        info: _ItemCacheEntry | None,
        pos: tuple[int, int, int],
        blr: int,
    ) -> tuple[bool, tuple[tuple[int, int, int], ...]]:
        if info is not None and info.is_deco:
            return True, (pos,)
        offsets = self._offsets_for(info, blr)
        if offsets is _SINGLE_OFFSET:
            return False, (pos,)
        px, py, pz = pos
        return False, tuple((px + ox, py + oy, pz + oz) for ox, oy, oz in offsets)

    def _ensure_slot_capacity(self, slot_idx: int) -> None:
        if slot_idx >= len(self.slot_voxels):
            grow = slot_idx + 1 - len(self.slot_voxels)
            self.slot_voxels.extend([None] * grow)
            self.slot_is_deco.extend([False] * grow)
            self.slot_is_opaque.extend([False] * grow)
            self.slot_is_no_occlude.extend([False] * grow)

    def _collect_neighbor_slots(self, voxels: tuple[tuple[int, int, int], ...], out: set[int]) -> None:
        solid_occ = self.solid_occ
        for vx, vy, vz in voxels:
            for dx, dy, dz in _NEIGHBOR_OFFSETS:
                cur = solid_occ.get((vx + dx, vy + dy, vz + dz))
                if cur is not None:
                    if isinstance(cur, set):
                        out.update(cur)
                    else:
                        out.add(cur)

    def init_add(
        self,
        slot_idx: int,
        pos: tuple[int, int, int],
        blr: int,
        info: _ItemCacheEntry | None,
    ) -> None:
        """Fast initial bulk insertion (caller runs initial occlusion pass once afterward)."""
        self._ensure_slot_capacity(slot_idx)
        is_deco = info.is_deco if info is not None else False
        is_opaque = info.is_opaque if info is not None else False
        is_no_occ = info.is_no_occlude if info is not None else False
        if is_deco:
            voxels: tuple[tuple[int, int, int], ...] = (pos,)
            _occ_add(self.deco_occ, pos, slot_idx)
        else:
            offsets = self._offsets_for(info, blr)
            if offsets is _SINGLE_OFFSET:
                voxels = (pos,)
                _occ_add(self.solid_occ, pos, slot_idx)
                if is_opaque:
                    _occ_add(self.opaque_occ, pos, slot_idx)
            else:
                px, py, pz = pos
                voxels = tuple((px + ox, py + oy, pz + oz) for ox, oy, oz in offsets)
                solid_occ = self.solid_occ
                if is_opaque:
                    opaque_occ = self.opaque_occ
                    for vx in voxels:
                        _occ_add(solid_occ, vx, slot_idx)
                        _occ_add(opaque_occ, vx, slot_idx)
                else:
                    for vx in voxels:
                        _occ_add(solid_occ, vx, slot_idx)
        self.slot_voxels[slot_idx] = voxels
        self.slot_is_deco[slot_idx] = is_deco
        self.slot_is_opaque[slot_idx] = is_opaque
        self.slot_is_no_occlude[slot_idx] = is_no_occ

    def add_block(
        self,
        slot_idx: int,
        pos: tuple[int, int, int],
        blr: int,
        info: _ItemCacheEntry | None,
        *,
        collect_neighbors: set[int] | None = None,
    ) -> None:
        self.init_add(slot_idx, pos, blr, info)
        if collect_neighbors is not None:
            collect_neighbors.add(slot_idx)
            if self.slot_is_opaque[slot_idx]:
                voxels = self.slot_voxels[slot_idx]
                if voxels:
                    self._collect_neighbor_slots(voxels, collect_neighbors)

    def remove_block(
        self,
        slot_idx: int,
        *,
        collect_neighbors: set[int] | None = None,
    ) -> bool:
        if slot_idx < 0 or slot_idx >= len(self.slot_voxels):
            return False
        voxels = self.slot_voxels[slot_idx]
        if voxels is None:
            return False
        is_deco = self.slot_is_deco[slot_idx]
        was_opaque = self.slot_is_opaque[slot_idx]
        occ = self.deco_occ if is_deco else self.solid_occ
        for vx in voxels:
            _occ_remove(occ, vx, slot_idx)
        if was_opaque:
            opaque_occ = self.opaque_occ
            for vx in voxels:
                _occ_remove(opaque_occ, vx, slot_idx)
            if collect_neighbors is not None:
                self._collect_neighbor_slots(voxels, collect_neighbors)
        self.slot_voxels[slot_idx] = None
        self.slot_is_deco[slot_idx] = False
        self.slot_is_opaque[slot_idx] = False
        self.slot_is_no_occlude[slot_idx] = False
        return True

    def update_block(
        self,
        slot_idx: int,
        pos: tuple[int, int, int],
        blr: int,
        info: _ItemCacheEntry | None,
        *,
        collect_neighbors: set[int] | None = None,
    ) -> None:
        self.remove_block(slot_idx, collect_neighbors=collect_neighbors)
        self.add_block(slot_idx, pos, blr, info, collect_neighbors=collect_neighbors)

    def collisions(self, info: _ItemCacheEntry | None, pos: tuple[int, int, int], blr: int) -> set[int]:
        is_deco, voxels = self.voxels_for(info, pos, blr)
        hits: set[int] = set()
        if is_deco:
            _occ_collect(self.deco_occ, pos, hits)
            return hits
        solid_occ = self.solid_occ
        for vx in voxels:
            _occ_collect(solid_occ, vx, hits)
        return hits

    def compute_occluded(self, slot_idx: int) -> int:
        if self.slot_is_no_occlude[slot_idx]:
            return 0
        voxels = self.slot_voxels[slot_idx]
        if not voxels:
            return 0
        opaque_occ = self.opaque_occ
        for vx, vy, vz in voxels:
            if (
                (vx + 1, vy, vz) not in opaque_occ
                or (vx - 1, vy, vz) not in opaque_occ
                or (vx, vy + 1, vz) not in opaque_occ
                or (vx, vy - 1, vz) not in opaque_occ
                or (vx, vy, vz + 1) not in opaque_occ
                or (vx, vy, vz - 1) not in opaque_occ
            ):
                return 0
        return 1

    def recompute_initial_occlusion(self, slots: list[_WorkspaceBlock | None]) -> None:
        opaque_occ = self.opaque_occ
        if not opaque_occ:
            return
        slot_voxels = self.slot_voxels
        slot_is_no_occ = self.slot_is_no_occlude
        for slot_idx, blk in enumerate(slots):
            if blk is None or slot_is_no_occ[slot_idx]:
                continue
            voxels = slot_voxels[slot_idx]
            if not voxels:
                continue
            occ = 1
            for vx, vy, vz in voxels:
                if (
                    (vx + 1, vy, vz) not in opaque_occ
                    or (vx - 1, vy, vz) not in opaque_occ
                    or (vx, vy + 1, vz) not in opaque_occ
                    or (vx, vy - 1, vz) not in opaque_occ
                    or (vx, vy, vz + 1) not in opaque_occ
                    or (vx, vy, vz - 1) not in opaque_occ
                ):
                    occ = 0
                    break
            blk.occluded = occ

    def recompute_occlusion_for_slots(
        self,
        candidates: set[int],
        slots: list[_WorkspaceBlock | None],
    ) -> dict[int, int]:
        """Recompute `occluded` for candidate slot indices; return `{instance_index: new_occ}` for changes."""
        changes: dict[int, int] = {}
        n_slots = len(slots)
        for slot_idx in candidates:
            if slot_idx < 0 or slot_idx >= n_slots:
                continue
            blk = slots[slot_idx]
            if blk is None:
                continue
            new_occ = self.compute_occluded(slot_idx)
            if new_occ != blk.occluded:
                blk.occluded = new_occ
                changes[blk.instance_index] = new_occ
        return changes

    def find_mirror_counterpart(
        self,
        src_idx: int,
        slots: list[_WorkspaceBlock | None],
        mirror: MirrorConfig,
        *,
        limit_idx: int,
    ) -> int | None:
        blk = slots[src_idx]
        if blk is None or blk.guid is None:
            return None
        m_guid, m_pos, m_blr = compute_mirrored_placement(
            self.catalog,
            blk.guid,
            blk.position,
            blk.rotation_index,
            mirror,
        )
        is_deco = self.slot_is_deco[src_idx]
        occ = self.deco_occ if is_deco else self.solid_occ
        candidates: set[int] = set()
        _occ_collect(occ, m_pos, candidates)
        if not candidates:
            return None
        m_item = self.catalog.get(m_guid)
        expected_voxels = (
            {m_pos}
            if is_deco
            else set(_block_local_voxels(m_item, m_pos, m_blr))
        )
        exact_match: int | None = None
        voxel_match: int | None = None
        for cand_idx in candidates:
            if cand_idx == src_idx or cand_idx >= limit_idx:
                continue
            cand = slots[cand_idx]
            if cand is None or cand.guid != m_guid:
                continue
            if cand.position == m_pos and cand.rotation_index == m_blr:
                exact_match = cand_idx
                break
            cand_voxels = self.slot_voxels[cand_idx]
            if voxel_match is None and cand_voxels is not None and set(cand_voxels) == expected_voxels:
                voxel_match = cand_idx
        return exact_match if exact_match is not None else voxel_match


class _ConstructState:
    """Persistent runtime state for one construct inside a `BlueprintWorkspace`."""

    __slots__ = (
        "index",
        "parent_index",
        "name",
        "item_guid",
        "persistent_index",
        "local_position",
        "local_rotation",
        "world_pos",
        "world_rot",
        "is_root",
        "palette",
        "slots",
        "live_count",
        "occ",
        "edit_count",
        "min_x",
        "min_y",
        "min_z",
        "max_x",
        "max_y",
        "max_z",
        "has_bounds",
        "bounds_dirty",
        "subsystems_cache",
        "base_raw_node",
        "source_item_dict",
        "is_attached",
    )

    def __init__(
        self,
        *,
        index: int,
        parent_index: int | None,
        name: str,
        item_guid: str | None,
        persistent_index: int,
        local_position: list[float],
        local_rotation: list[float],
        world_pos: Vec3,
        world_rot: Quat,
        is_root: bool,
        palette: list[list[float]],
        occ: _ConstructOccupancy,
        base_raw_node: dict[str, Any],
        source_item_dict: dict[str, str] | None = None,
        is_attached: bool = False,
    ) -> None:
        self.index = index
        self.parent_index = parent_index
        self.name = name
        self.item_guid = item_guid
        self.persistent_index = persistent_index
        self.local_position = local_position
        self.local_rotation = local_rotation
        self.world_pos = world_pos
        self.world_rot = world_rot
        self.is_root = is_root
        self.palette = palette
        self.slots: list[_WorkspaceBlock | None] = []
        self.live_count = 0
        self.occ = occ
        self.edit_count = 0
        self.min_x = math.inf
        self.min_y = math.inf
        self.min_z = math.inf
        self.max_x = -math.inf
        self.max_y = -math.inf
        self.max_z = -math.inf
        self.has_bounds = False
        self.bounds_dirty = False
        self.subsystems_cache: dict[str, Any] | None = None
        self.base_raw_node = base_raw_node
        self.source_item_dict = source_item_dict
        self.is_attached = is_attached

    def expand_bounds(self, wx: float, wy: float, wz: float, ax: float, ay: float, az: float) -> None:
        bx0 = wx - ax
        bx1 = wx + ax
        by0 = wy - ay
        by1 = wy + ay
        bz0 = wz - az
        bz1 = wz + az
        if not self.has_bounds:
            self.min_x = bx0
            self.max_x = bx1
            self.min_y = by0
            self.max_y = by1
            self.min_z = bz0
            self.max_z = bz1
            self.has_bounds = True
        else:
            if bx0 < self.min_x:
                self.min_x = bx0
            if bx1 > self.max_x:
                self.max_x = bx1
            if by0 < self.min_y:
                self.min_y = by0
            if by1 > self.max_y:
                self.max_y = by1
            if bz0 < self.min_z:
                self.min_z = bz0
            if bz1 > self.max_z:
                self.max_z = bz1

    def check_bounds_touched(self, wx: float, wy: float, wz: float, ax: float, ay: float, az: float) -> None:
        if not self.has_bounds or self.bounds_dirty:
            return
        if (
            wx - ax <= self.min_x + 1e-6
            or wx + ax >= self.max_x - 1e-6
            or wy - ay <= self.min_y + 1e-6
            or wy + ay >= self.max_y - 1e-6
            or wz - az <= self.min_z + 1e-6
            or wz + az >= self.max_z - 1e-6
        ):
            self.bounds_dirty = True

    def to_summary_dict(self, subsystems: dict[str, Any] | None = None) -> dict[str, Any]:
        return {
            "index": self.index,
            "parent_index": self.parent_index,
            "name": self.name,
            "item_guid": self.item_guid,
            "persistent_index": self.persistent_index,
            "block_count": self.live_count,
            "local_position": self.local_position,
            "local_rotation": self.local_rotation,
            "subsystems": subsystems if subsystems is not None else {"counts": {}, "top_components": []},
        }


def _block_world_geom(
    cs: _ConstructState,
    info: _ItemCacheEntry | None,
    pos: tuple[int, int, int],
    blr: int,
) -> tuple[float, float, float, float, float, float, Quat, float, float, float]:
    """Return `(wx, wy, wz, anchor_x, anchor_y, anchor_z, w_quat, ax, ay, az)`."""
    blr_mod = blr if 0 <= blr < 24 else 0
    ax_l = float(pos[0])
    ay_l = float(pos[1])
    az_l = float(pos[2])
    if info is None:
        cx_l, cy_l, cz_l = ax_l, ay_l, az_l
        hx = hy = hz = 0.5
    else:
        lc0, lc1, lc2 = info.local_center
        if lc0 == 0.0 and lc1 == 0.0 and lc2 == 0.0:
            cx_l, cy_l, cz_l = ax_l, ay_l, az_l
        else:
            rm = _BLR_MATS[blr_mod]
            cx_l = ax_l + rm[0][0] * lc0 + rm[0][1] * lc1 + rm[0][2] * lc2
            cy_l = ay_l + rm[1][0] * lc0 + rm[1][1] * lc1 + rm[1][2] * lc2
            cz_l = az_l + rm[2][0] * lc0 + rm[2][1] * lc1 + rm[2][2] * lc2
        hx, hy, hz = info.hx, info.hy, info.hz

    if cs.is_root:
        anchor_x, anchor_y, anchor_z = ax_l, ay_l, az_l
        wx, wy, wz = cx_l, cy_l, cz_l
        w_quat = _BLR_QUATS[blr_mod]
        if hx == 0.5 and hy == 0.5 and hz == 0.5:
            return wx, wy, wz, anchor_x, anchor_y, anchor_z, w_quat, 0.5, 0.5, 0.5
    else:
        wrot = cs.world_rot
        wpos = cs.world_pos
        ra = quat_rotate(wrot, (ax_l, ay_l, az_l))
        anchor_x = wpos[0] + ra[0]
        anchor_y = wpos[1] + ra[1]
        anchor_z = wpos[2] + ra[2]
        rc = quat_rotate(wrot, (cx_l, cy_l, cz_l))
        wx = wpos[0] + rc[0]
        wy = wpos[1] + rc[1]
        wz = wpos[2] + rc[2]
        w_quat = quat_mul(wrot, _BLR_QUATS[blr_mod])

    qx, qy, qz, qw = w_quat
    xx, yy, zz = qx * qx, qy * qy, qz * qz
    xy, xz, yz = qx * qy, qx * qz, qy * qz
    xw, yw, zw = qx * qw, qy * qw, qz * qw
    ax = abs(1.0 - 2.0 * (yy + zz)) * hx + abs(2.0 * (xy - zw)) * hy + abs(2.0 * (xz + yw)) * hz
    ay = abs(2.0 * (xy + zw)) * hx + abs(1.0 - 2.0 * (xx + zz)) * hy + abs(2.0 * (yz - xw)) * hz
    az = abs(2.0 * (xz - yw)) * hx + abs(2.0 * (yz + xw)) * hy + abs(1.0 - 2.0 * (xx + yy)) * hz
    return wx, wy, wz, anchor_x, anchor_y, anchor_z, w_quat, ax, ay, az


def _paint_rgb_for(
    palette: list[list[float]],
    color_idx: int,
    lod_rgb: tuple[float, float, float],
) -> tuple[float, float, float]:
    if 0 <= color_idx < len(palette):
        col = palette[color_idx]
        if col[3] > 0.001:
            alpha = max(0.0, min(1.0, float(col[3])))
            inv = 1.0 - alpha
            return (
                lod_rgb[0] * inv + col[0] * alpha,
                lod_rgb[1] * inv + col[1] * alpha,
                lod_rgb[2] * inv + col[2] * alpha,
            )
    return lod_rgb


class BlueprintWorkspace:
    """Thread-safe, undo-capable persistent incremental CAD workspace."""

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
        # Immutable reference to baseline blueprint raw JSON (never mutated in place).
        self.original_raw: dict[str, Any] = raw_data
        self._game_version: str | None = (
            str(raw_data["Blueprint"].get("GameVersion") or raw_data.get("GameVersion"))
            if isinstance(raw_data.get("Blueprint"), dict)
            and (raw_data["Blueprint"].get("GameVersion") or raw_data.get("GameVersion")) is not None
            else None
        )

        self.revision = 0
        self._history_truncated = False
        self._block_edit_count = 0
        self.undo_stack: list[_UndoDelta] = []
        self.redo_stack: list[_UndoDelta] = []

        self._materialized_revision: int = -1
        self._materialized_raw: dict[str, Any] | None = None
        self._loaded_revision: int = -1
        self._loaded_cache: LoadedBlueprint | None = None
        self._incremental_diff: IncrementalWorkspaceDiff | None = None
        self._incremental_lint: IncrementalWorkspaceLint | None = None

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

        self._item_cache: dict[str, _ItemCacheEntry | None] = {}
        self._offset_cache: dict[tuple[str, int], tuple[tuple[int, int, int], ...]] = {}
        self._known_mesh_guids: set[str] = set()
        self._next_instance_index = 0

        # Live incremental craft aggregates
        self._total_blocks = 0
        self._weighted_block_count = 0
        self._calculated_cost = 0.0
        self._total_weight = 0.0
        self._total_volume_voxels = 0
        self._com_wx = 0.0
        self._com_wy = 0.0
        self._com_wz = 0.0
        self._geom_wx = 0.0
        self._geom_wy = 0.0
        self._geom_wz = 0.0
        self._unmapped_count = 0
        self._unmapped_guids: dict[str, int] = {}
        self._by_category: dict[str, dict[str, Any]] = {}
        self._by_material: dict[str, dict[str, Any]] = {}

        # Stable GUID -> integer block_id map matching serializer.py allocation
        self._guid_to_id: dict[str, int] = {}
        max_item_id = 0
        raw_item_dict = raw_data.get("ItemDictionary")
        if isinstance(raw_item_dict, dict):
            for k, v in raw_item_dict.items():
                try:
                    int_k = int(k)
                except (TypeError, ValueError):
                    continue
                if int_k > max_item_id:
                    max_item_id = int_k
                guid_str = str(v)
                prev_k = self._guid_to_id.get(guid_str)
                if prev_k is None or int_k < prev_k:
                    self._guid_to_id[guid_str] = int_k
        self._next_item_id = max_item_id + 1

        # Saved cost metadata from baseline raw JSON
        self._saved_total_blocks_baseline = int(raw_data.get("SavedTotalBlockCount") or 0)
        self._contained_material_cost = float(raw_data.get("ContainedMaterialCost") or 0.0)
        self._saved_material_cost_baseline = float(raw_data.get("SavedMaterialCost") or 0.0)

        # Build persistent per-construct state once
        self._constructs: list[_ConstructState] = []
        self._init_constructs_from_raw(raw_data, original_loaded)
        self._baseline_construct_ids: list[int] = [id(cs) for cs in self._constructs]
        self._construct_tree_modified: bool = False

        # Track baseline saved block count fallback identically to blueprint.py
        if self._saved_total_blocks_baseline == 0:
            self._saved_total_blocks_baseline = self._total_blocks

        # Last delta patch cache (for optional non-atomic callers using to_response)
        self._last_patch_revision: int = -1
        self._last_patch: dict[str, Any] | None = None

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
        resolved_name = (
            _validate_workspace_name(name)
            if name is not None
            else (loaded.scene.get("name") or "Blueprint")
        )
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

    @property
    def current_blueprint_id(self) -> str:
        return f"{self.workspace_id}_r{self.revision}"

    def owns_current_blueprint_id(self, blueprint_id: str) -> bool:
        if blueprint_id == self.current_blueprint_id:
            return True
        prefix = f"{self.workspace_id}_r"
        if blueprint_id.startswith(prefix):
            suffix = blueprint_id[len(prefix):]
            return suffix.isdigit()
        return False

    @property
    def dirty(self) -> bool:
        return self._history_truncated or len(self.undo_stack) > 0

    @property
    def current_raw(self) -> dict[str, Any]:
        with self._lock:
            return self._materialize_raw_locked()

    @property
    def current_loaded(self) -> LoadedBlueprint:
        with self._lock:
            return self._get_current_loaded_locked()

    def current_loaded_and_slot_map(
        self,
        construct_index: int | None = None,
    ) -> tuple[LoadedBlueprint, list[int] | None]:
        """Return `(current_loaded, compact_to_slot_indices)` atomically under `self._lock`."""
        loaded, slot_map, _rev = self.current_loaded_slot_map_and_revision(construct_index)
        return loaded, slot_map

    def current_loaded_slot_map_and_revision(
        self,
        construct_index: int | None = None,
    ) -> tuple[LoadedBlueprint, list[int] | None, int]:
        """Return `(current_loaded, compact_to_slot_indices, revision)` atomically under `self._lock`."""
        with self._lock:
            loaded = self._get_current_loaded_locked()
            rev = self.revision
            if (
                construct_index is None
                or isinstance(construct_index, bool)
                or not isinstance(construct_index, int)
                or not (0 <= construct_index < len(self._constructs))
            ):
                return loaded, None, rev
            cs = self._constructs[construct_index]
            slot_map = [idx for idx, blk in enumerate(cs.slots) if blk is not None]
            return loaded, slot_map, rev

    def _get_item_info(self, guid: str | None) -> _ItemCacheEntry | None:
        if not guid:
            return None
        cached = self._item_cache.get(guid)
        if cached is not None or guid in self._item_cache:
            return cached
        item = self.catalog.get(guid)
        if item is None:
            self._item_cache[guid] = None
            return None
        resolved_mesh: str | None = None
        if item.mesh_guid:
            mesh_rec = self.catalog.get_mesh(item.mesh_guid)
            if mesh_rec is not None and mesh_rec.obj_path:
                resolved_mesh = item.mesh_guid
        is_deco = "decoration" in item.roles
        is_no_occ = is_deco or ("mimic" in item.display_name.lower()) or ("mimic" in item.raw_name.lower())
        is_opaque = bool(getattr(item, "is_full_opaque_box", False)) and not is_deco
        sn = item.size_neg
        sp = item.size_pos
        is_single = (sn[0] == 0 and sn[1] == 0 and sn[2] == 0 and sp[0] == 0 and sp[1] == 0 and sp[2] == 0)
        ex, ey, ez = float(item.extents[0]), float(item.extents[1]), float(item.extents[2])
        lc = item.local_center
        entry = _ItemCacheEntry(
            item=item,
            mesh_guid=resolved_mesh,
            is_deco=is_deco,
            is_no_occlude=is_no_occ,
            is_opaque=is_opaque,
            is_single_voxel=is_single,
            local_center=(float(lc[0]), float(lc[1]), float(lc[2])),
            extents=(ex, ey, ez),
            hx=ex * 0.5,
            hy=ey * 0.5,
            hz=ez * 0.5,
            lod_rgb=(item.lod_color[0], item.lod_color[1], item.lod_color[2]),
            cat_rgb=(item.category_color[0], item.category_color[1], item.category_color[2]),
            armour_rgb=armour_color_for(item.armour_class),
            voxel_count=item.voxel_count,
            cost=item.cost,
            weight=item.weight,
            category=item.category,
            category_label=item.category_label,
            material_group=item.material_group,
        )
        self._item_cache[guid] = entry
        return entry

    def _agg_add(self, cs: _ConstructState, blk: _WorkspaceBlock, info: _ItemCacheEntry | None) -> None:
        wx, wy, wz, _, _, _, _, ax, ay, az = _block_world_geom(cs, info, blk.position, blk.rotation_index)
        self._total_blocks += 1
        cs.live_count += 1
        cs.expand_bounds(wx, wy, wz, ax, ay, az)
        self._geom_wx += wx
        self._geom_wy += wy
        self._geom_wz += wz
        if info is not None:
            cost = info.cost
            weight = info.weight
            self._calculated_cost += cost
            if weight > 0.0:
                self._weighted_block_count += 1
                self._total_weight += weight
                self._com_wx += wx * weight
                self._com_wy += wy * weight
                self._com_wz += wz * weight
            self._total_volume_voxels += info.voxel_count
            cat = info.category
            cat_row = self._by_category.get(cat)
            if cat_row is None:
                self._by_category[cat] = {
                    "name": cat,
                    "label": info.category_label,
                    "block_count": 1,
                    "cost": cost,
                    "weight": weight,
                }
            else:
                cat_row["block_count"] += 1
                cat_row["cost"] += cost
                cat_row["weight"] += weight
            mat = info.material_group
            mat_row = self._by_material.get(mat)
            if mat_row is None:
                self._by_material[mat] = {
                    "name": mat,
                    "block_count": 1,
                    "cost": cost,
                    "weight": weight,
                }
            else:
                mat_row["block_count"] += 1
                mat_row["cost"] += cost
                mat_row["weight"] += weight
        else:
            self._total_volume_voxels += 1
            self._unmapped_count += 1
            if blk.guid:
                self._unmapped_guids[blk.guid] = self._unmapped_guids.get(blk.guid, 0) + 1
            cat_row = self._by_category.get(UNMAPPED_CATEGORY)
            if cat_row is None:
                self._by_category[UNMAPPED_CATEGORY] = {
                    "name": UNMAPPED_CATEGORY,
                    "label": UNMAPPED_CATEGORY,
                    "block_count": 1,
                    "cost": 0.0,
                    "weight": 0.0,
                }
            else:
                cat_row["block_count"] += 1
            mat_row = self._by_material.get(UNMAPPED_CATEGORY)
            if mat_row is None:
                self._by_material[UNMAPPED_CATEGORY] = {
                    "name": UNMAPPED_CATEGORY,
                    "block_count": 1,
                    "cost": 0.0,
                    "weight": 0.0,
                }
            else:
                mat_row["block_count"] += 1

    def _agg_remove(self, cs: _ConstructState, blk: _WorkspaceBlock, info: _ItemCacheEntry | None) -> None:
        wx, wy, wz, _, _, _, _, ax, ay, az = _block_world_geom(cs, info, blk.position, blk.rotation_index)
        self._total_blocks -= 1
        cs.live_count -= 1
        cs.check_bounds_touched(wx, wy, wz, ax, ay, az)
        self._geom_wx -= wx
        self._geom_wy -= wy
        self._geom_wz -= wz
        if info is not None:
            cost = info.cost
            weight = info.weight
            self._calculated_cost -= cost
            if weight > 0.0:
                self._weighted_block_count = max(0, self._weighted_block_count - 1)
                self._total_weight -= weight
                self._com_wx -= wx * weight
                self._com_wy -= wy * weight
                self._com_wz -= wz * weight
            self._total_volume_voxels -= info.voxel_count
            cat_row = self._by_category.get(info.category)
            if cat_row is not None:
                cat_row["block_count"] -= 1
                cat_row["cost"] -= cost
                cat_row["weight"] -= weight
                if cat_row["block_count"] <= 0:
                    del self._by_category[info.category]
            mat_row = self._by_material.get(info.material_group)
            if mat_row is not None:
                mat_row["block_count"] -= 1
                mat_row["cost"] -= cost
                mat_row["weight"] -= weight
                if mat_row["block_count"] <= 0:
                    del self._by_material[info.material_group]
        else:
            self._total_volume_voxels -= 1
            self._unmapped_count -= 1
            if blk.guid:
                rem = self._unmapped_guids.get(blk.guid, 0) - 1
                if rem <= 0:
                    self._unmapped_guids.pop(blk.guid, None)
                else:
                    self._unmapped_guids[blk.guid] = rem
            cat_row = self._by_category.get(UNMAPPED_CATEGORY)
            if cat_row is not None:
                cat_row["block_count"] -= 1
                if cat_row["block_count"] <= 0:
                    del self._by_category[UNMAPPED_CATEGORY]
            mat_row = self._by_material.get(UNMAPPED_CATEGORY)
            if mat_row is not None:
                mat_row["block_count"] -= 1
                if mat_row["block_count"] <= 0:
                    del self._by_material[UNMAPPED_CATEGORY]
        if self._weighted_block_count <= 0:
            self._total_weight = 0.0
            self._com_wx = 0.0
            self._com_wy = 0.0
            self._com_wz = 0.0
        if self._total_blocks <= 0:
            self._calculated_cost = 0.0
            self._geom_wx = 0.0
            self._geom_wy = 0.0
            self._geom_wz = 0.0

    def _resolve_block_id(self, guid: str | None, fallback_id: int | None = None) -> int:
        if guid:
            existing = self._guid_to_id.get(guid)
            if existing is not None:
                return existing
            new_id = self._next_item_id
            self._next_item_id += 1
            self._guid_to_id[guid] = new_id
            return new_id
        if fallback_id is not None:
            return fallback_id
        return -1

    def _allocate_unmapped_block_id(self) -> int:
        new_id = self._next_item_id
        self._next_item_id += 1
        return new_id

    def _refresh_construct_tree_modified_locked(self) -> None:
        self._construct_tree_modified = (
            [id(cs) for cs in self._constructs] != self._baseline_construct_ids
        )

    def _on_construct_tree_changed_locked(self) -> None:
        self._refresh_construct_tree_modified_locked()
        if self._incremental_diff is not None:
            self._incremental_diff.on_construct_tree_changed()
            self._incremental_diff = None
        if self._incremental_lint is not None:
            self._incremental_lint.on_construct_tree_changed()
        self._last_patch_revision = -1
        self._last_patch = None

    def _subtree_end_index_locked(self, parent_c_idx: int) -> int:
        n = len(self._constructs)
        subtree_indices = {parent_c_idx}
        idx = parent_c_idx + 1
        while idx < n:
            p_idx = self._constructs[idx].parent_index
            if p_idx is not None and p_idx in subtree_indices:
                subtree_indices.add(idx)
                idx += 1
            else:
                break
        return idx

    def _insert_constructs_locked(
        self,
        insert_at: int,
        subtree: list[_ConstructState],
    ) -> None:
        if not subtree:
            return
        shift = len(subtree)
        for existing in self._constructs[insert_at:]:
            existing.index += shift
            if existing.parent_index is not None and existing.parent_index >= insert_at:
                existing.parent_index += shift
            new_c_idx = existing.index
            for blk in existing.slots:
                if blk is not None:
                    blk.construct_index = new_c_idx

        self._constructs[insert_at:insert_at] = subtree

        get_info = self._get_item_info
        known_meshes = self._known_mesh_guids
        for offset, sc in enumerate(subtree):
            sc_idx = insert_at + offset
            sc.index = sc_idx
            sc.subsystems_cache = None
            sc.has_bounds = False
            sc.bounds_dirty = False
            sc.min_x = sc.min_y = sc.min_z = math.inf
            sc.max_x = sc.max_y = sc.max_z = -math.inf
            sc.live_count = 0
            for blk in sc.slots:
                if blk is None:
                    continue
                blk.construct_index = sc_idx
                info = get_info(blk.guid)
                if info is not None and info.mesh_guid:
                    known_meshes.add(info.mesh_guid)
                self._agg_add(sc, blk, info)

    def _remove_constructs_locked(
        self,
        remove_at: int,
        count: int,
    ) -> list[_ConstructState]:
        if count <= 0:
            return []
        removed = self._constructs[remove_at : remove_at + count]
        get_info = self._get_item_info
        for sc in removed:
            for blk in sc.slots:
                if blk is None:
                    continue
                info = get_info(blk.guid)
                self._agg_remove(sc, blk, info)
            sc.live_count = 0
            sc.has_bounds = False
            sc.bounds_dirty = False
            sc.min_x = sc.min_y = sc.min_z = math.inf
            sc.max_x = sc.max_y = sc.max_z = -math.inf
            sc.subsystems_cache = None

        del self._constructs[remove_at : remove_at + count]

        for existing in self._constructs[remove_at:]:
            existing.index -= count
            if existing.parent_index is not None and existing.parent_index >= remove_at + count:
                existing.parent_index -= count
            new_c_idx = existing.index
            for blk in existing.slots:
                if blk is not None:
                    blk.construct_index = new_c_idx
        return removed

    def _build_attached_construct_states_locked(
        self,
        target_cs: _ConstructState,
        insert_at: int,
        planned_scs: list[PlannedAttachedSC],
    ) -> list[_ConstructState]:
        root_palette = self._constructs[0].palette if self._constructs else []
        get_info = self._get_item_info
        known_meshes = self._known_mesh_guids
        built: list[_ConstructState] = []
        unmapped_ids: dict[str, int] = {}

        for offset, planned in enumerate(planned_scs):
            c_idx = insert_at + offset
            if planned.parent_offset is None:
                parent_idx = target_cs.index
                parent_wpos = target_cs.world_pos
                parent_wrot = target_cs.world_rot
            else:
                parent_cs = built[planned.parent_offset]
                parent_idx = insert_at + planned.parent_offset
                parent_wpos = parent_cs.world_pos
                parent_wrot = parent_cs.world_rot

            world_pos, world_rot = combine_transform(
                parent_wpos,
                parent_wrot,
                planned.local_position,
                planned.local_rotation,
            )
            node = planned.node
            node_palette = _parse_palette(node.get("COL")) if node.get("COL") else root_palette
            occ = _ConstructOccupancy(self.catalog, self._offset_cache)
            cs = _ConstructState(
                index=c_idx,
                parent_index=parent_idx,
                name=planned.name,
                item_guid=planned.item_guid,
                persistent_index=planned.persistent_index,
                local_position=[_round4(v) for v in planned.local_position],
                local_rotation=[_round4(v) for v in planned.local_rotation],
                world_pos=world_pos,
                world_rot=world_rot,
                is_root=False,
                palette=node_palette,
                occ=occ,
                base_raw_node=node,
                source_item_dict=planned.source_item_dict,
                is_attached=True,
            )

            block_ids = node.get("BlockIds") or []
            blp_list = node.get("BLP") or []
            blr_list = node.get("BLR") or []
            bci_list = node.get("BCI") or []
            count = len(block_ids)

            try:
                block_data_map = decode_block_data_records(node.get("BlockData"))
                block_states = decode_block_states(node.get("BlockState"), count)
            except ValueError as exc:
                raise PrefabStampError(f"Attached SC has malformed block metadata: {exc}") from exc

            string_data_map: dict[int, list[str]] = {}
            string_ids = node.get("BlockStringDataIds") or []
            string_vals = node.get("BlockStringData") or []
            if isinstance(string_ids, list) and isinstance(string_vals, list):
                for s_idx, s_val in zip(string_ids, string_vals):
                    try:
                        string_data_map.setdefault(int(s_idx), []).append(str(s_val))
                    except (TypeError, ValueError):
                        continue

            bp1_raw = node.get("BP1")
            bp1_list = bp1_raw if isinstance(bp1_raw, list) and bp1_raw else None
            bp2_raw = node.get("BP2")
            bp2_list = bp2_raw if isinstance(bp2_raw, list) and bp2_raw else None

            slots: list[_WorkspaceBlock | None] = [None] * count
            occ.slot_voxels = [None] * count
            occ.slot_is_deco = [False] * count
            occ.slot_is_opaque = [False] * count
            occ.slot_is_no_occlude = [False] * count

            src_map = planned.source_item_dict
            has_bd = bool(block_data_map)
            has_sd = bool(string_data_map)
            for b_idx in range(count):
                raw_bid = block_ids[b_idx]
                if isinstance(raw_bid, bool) or not isinstance(raw_bid, int):
                    raise PrefabStampError(f"Attached SC has invalid BlockId at index {b_idx}")
                raw_bid_int = raw_bid
                guid = src_map.get(str(raw_bid_int))
                if guid is not None:
                    resolved_bid = self._resolve_block_id(guid)
                else:
                    ukey = str(raw_bid_int)
                    resolved_bid = unmapped_ids.get(ukey)
                    if resolved_bid is None:
                        resolved_bid = self._allocate_unmapped_block_id()
                        unmapped_ids[ukey] = resolved_bid

                info = get_info(guid)
                if info is not None and info.mesh_guid:
                    known_meshes.add(info.mesh_guid)

                pos = _parse_int_pos_fast(blp_list[b_idx]) if b_idx < len(blp_list) else (0, 0, 0)
                if b_idx < len(blr_list):
                    raw_blr = blr_list[b_idx]
                    if isinstance(raw_blr, bool) or not isinstance(raw_blr, int):
                        raise PrefabStampError(f"Attached SC has invalid BLR at index {b_idx}")
                    blr = raw_blr
                else:
                    blr = 0
                if b_idx < len(bci_list):
                    raw_bci = bci_list[b_idx]
                    if isinstance(raw_bci, bool) or not isinstance(raw_bci, int):
                        raise PrefabStampError(f"Attached SC has invalid BCI at index {b_idx}")
                    bci = raw_bci
                else:
                    bci = 0

                inst_idx = self._next_instance_index
                self._next_instance_index += 1
                blk = _WorkspaceBlock(
                    instance_index=inst_idx,
                    construct_index=c_idx,
                    block_index=b_idx,
                    block_id=resolved_bid,
                    guid=guid,
                    position=pos,
                    rotation_index=blr,
                    color_index=bci,
                    state=block_states[b_idx] if b_idx < len(block_states) else "0",
                    block_data=block_data_map.get(b_idx) if has_bd else None,
                    string_data_entries=string_data_map.get(b_idx) if has_sd else None,
                    bp1=bp1_list[b_idx] if (bp1_list is not None and b_idx < len(bp1_list)) else None,
                    bp2=bp2_list[b_idx] if (bp2_list is not None and b_idx < len(bp2_list)) else None,
                    orig_index=b_idx,
                    occluded=0,
                )
                slots[b_idx] = blk
                occ.init_add(b_idx, pos, blr, info)

            cs.slots = slots
            occ.recompute_initial_occlusion(slots)
            built.append(cs)

        return built

    def _bump_revision_locked(self) -> None:
        self.revision += 1
        self._materialized_raw = None
        self._materialized_revision = -1
        self._loaded_cache = None
        self._loaded_revision = -1

    def _init_constructs_from_raw(
        self,
        raw: dict[str, Any],
        original_loaded: LoadedBlueprint | None,
    ) -> None:
        item_dict_raw = raw.get("ItemDictionary") or {}
        id_to_guid: dict[int, str] = {}
        for k, v in item_dict_raw.items():
            try:
                id_to_guid[int(k)] = str(v)
            except (TypeError, ValueError):
                continue

        root_bp = raw["Blueprint"]
        loaded_palette = original_loaded.scene.get("palette") if original_loaded is not None else None
        root_palette: list[list[float]] = loaded_palette if isinstance(loaded_palette, list) else _parse_palette(root_bp.get("COL"))
        loaded_constructs = original_loaded.scene.get("constructs") if original_loaded is not None else None
        loaded_transforms = original_loaded.construct_world_transforms if original_loaded is not None else None

        walked = _walk_construct_nodes(raw)
        next_inst = 0
        known_meshes = self._known_mesh_guids
        get_info = self._get_item_info

        for c_idx, (node, parent_index, world_pos, world_rot, local_pos_meta, local_rot_meta, is_root) in enumerate(walked):
            if loaded_transforms is not None and c_idx < len(loaded_transforms):
                world_pos, world_rot = loaded_transforms[c_idx]

            if loaded_constructs is not None and c_idx < len(loaded_constructs):
                lc_meta = loaded_constructs[c_idx]
                c_name = lc_meta["name"]
                item_guid = lc_meta["item_guid"]
                persistent_index = lc_meta["persistent_index"]
                local_pos_list = list(lc_meta["local_position"])
                local_rot_list = list(lc_meta["local_rotation"])
            else:
                item_num = node.get("ItemNumber")
                item_guid = id_to_guid.get(int(item_num)) if item_num is not None else None
                if is_root:
                    c_name = "Main Hull"
                    item_guid = None
                else:
                    raw_c_name = node.get("blueprintName") or node.get("CustomName") or node.get("Name")
                    if raw_c_name:
                        c_name = str(raw_c_name)
                    elif item_guid and self.catalog.get(item_guid) is not None:
                        c_name = self.catalog.get(item_guid).display_name  # type: ignore[union-attr]
                    else:
                        c_name = f"Sub-Construct {c_idx}"
                p_raw = node.get("PersistentSubObjectIndex")
                persistent_index = int(p_raw) if p_raw is not None else 0
                local_pos_list = [_round4(local_pos_meta[0]), _round4(local_pos_meta[1]), _round4(local_pos_meta[2])]
                local_rot_list = [_round4(local_rot_meta[0]), _round4(local_rot_meta[1]), _round4(local_rot_meta[2]), _round4(local_rot_meta[3])]

            node_palette = _parse_palette(node.get("COL")) if (not is_root and node.get("COL")) else root_palette
            occ = _ConstructOccupancy(self.catalog, self._offset_cache)
            cs = _ConstructState(
                index=c_idx,
                parent_index=parent_index,
                name=c_name,
                item_guid=item_guid,
                persistent_index=persistent_index,
                local_position=local_pos_list,
                local_rotation=local_rot_list,
                world_pos=world_pos,
                world_rot=world_rot,
                is_root=is_root,
                palette=node_palette,
                occ=occ,
                base_raw_node=node,
                source_item_dict=None,
                is_attached=False,
            )

            block_ids = node.get("BlockIds") or []
            blp_list = node.get("BLP") or []
            blr_list = node.get("BLR") or []
            bci_list = node.get("BCI") or []
            count = len(block_ids)

            try:
                block_data_map = decode_block_data_records(node.get("BlockData"))
                block_states = decode_block_states(node.get("BlockState"), count)
            except ValueError as exc:
                raise PrefabStampError(f"Attached SC has malformed block metadata: {exc}") from exc

            string_data_map: dict[int, list[str]] = {}
            string_ids = node.get("BlockStringDataIds") or []
            string_vals = node.get("BlockStringData") or []
            if isinstance(string_ids, list) and isinstance(string_vals, list):
                for s_idx, s_val in zip(string_ids, string_vals):
                    try:
                        string_data_map.setdefault(int(s_idx), []).append(s_val)
                    except (TypeError, ValueError):
                        continue

            bp1_raw = node.get("BP1")
            bp1_list = bp1_raw if isinstance(bp1_raw, list) and bp1_raw else None
            bp2_raw = node.get("BP2")
            bp2_list = bp2_raw if isinstance(bp2_raw, list) and bp2_raw else None

            slots: list[_WorkspaceBlock | None] = [None] * count
            # Pre-size occupancy parallel lists once for zero reallocs.
            occ.slot_voxels = [None] * count
            occ.slot_is_deco = [False] * count
            occ.slot_is_opaque = [False] * count
            occ.slot_is_no_occlude = [False] * count

            bid_info_cache: dict[int, tuple[str | None, _ItemCacheEntry | None]] = {}
            has_block_data = bool(block_data_map)
            has_string_data = bool(string_data_map)

            for idx in range(count):
                raw_bid = block_ids[idx]
                if raw_bid is None:
                    raise ValueError(f"Construct {c_idx} has null BlockId at index {idx}")
                bid = int(raw_bid)
                cached_pair = bid_info_cache.get(bid)
                if cached_pair is None:
                    guid = id_to_guid.get(bid)
                    if guid is None and bid + 1 > self._next_item_id:
                        self._next_item_id = bid + 1
                    info = get_info(guid)
                    if info is not None and info.mesh_guid:
                        known_meshes.add(info.mesh_guid)
                    cached_pair = (guid, info)
                    bid_info_cache[bid] = cached_pair
                else:
                    guid, info = cached_pair

                pos = _parse_int_pos_fast(blp_list[idx]) if idx < len(blp_list) else (0, 0, 0)
                raw_blr = blr_list[idx] if idx < len(blr_list) else 0
                raw_bci = bci_list[idx] if idx < len(bci_list) else 0
                blr = int(raw_blr) if raw_blr is not None else 0
                bci = int(raw_bci) if raw_bci is not None else 0

                blk = _WorkspaceBlock(
                    instance_index=next_inst,
                    construct_index=c_idx,
                    block_index=idx,
                    block_id=bid,
                    guid=guid,
                    position=pos,
                    rotation_index=blr,
                    color_index=bci,
                    state=block_states[idx] if idx < len(block_states) else "0",
                    block_data=block_data_map.get(idx) if has_block_data else None,
                    string_data_entries=string_data_map.get(idx) if has_string_data else None,
                    bp1=bp1_list[idx] if (bp1_list is not None and idx < len(bp1_list)) else None,
                    bp2=bp2_list[idx] if (bp2_list is not None and idx < len(bp2_list)) else None,
                    orig_index=idx,
                    occluded=0,
                )
                next_inst += 1
                slots[idx] = blk
                occ.init_add(idx, pos, blr, info)
                self._agg_add(cs, blk, info)

            cs.slots = slots
            occ.recompute_initial_occlusion(slots)
            self._constructs.append(cs)

        self._next_instance_index = next_inst

    def _get_construct(self, raw_index: Any) -> _ConstructState:
        c_idx = _require_int(raw_index, "construct_index")
        if c_idx < 0 or c_idx >= len(self._constructs):
            raise ValueError(f"construct_index out of range: {c_idx}")
        return self._constructs[c_idx]

    def _recompute_construct_bounds_if_dirty(self, cs: _ConstructState) -> None:
        if not cs.bounds_dirty:
            return
        cs.min_x = cs.min_y = cs.min_z = math.inf
        cs.max_x = cs.max_y = cs.max_z = -math.inf
        cs.has_bounds = False
        get_info = self._get_item_info
        for blk in cs.slots:
            if blk is None:
                continue
            info = get_info(blk.guid)
            wx, wy, wz, _, _, _, _, ax, ay, az = _block_world_geom(cs, info, blk.position, blk.rotation_index)
            cs.expand_bounds(wx, wy, wz, ax, ay, az)
        cs.bounds_dirty = False

    def _get_summary_locked(self) -> dict[str, Any]:
        min_x = min_y = min_z = math.inf
        max_x = max_y = max_z = -math.inf
        has_any = False
        for cs in self._constructs:
            if cs.live_count <= 0:
                continue
            self._recompute_construct_bounds_if_dirty(cs)
            if not cs.has_bounds:
                continue
            has_any = True
            if cs.min_x < min_x:
                min_x = cs.min_x
            if cs.min_y < min_y:
                min_y = cs.min_y
            if cs.min_z < min_z:
                min_z = cs.min_z
            if cs.max_x > max_x:
                max_x = cs.max_x
            if cs.max_y > max_y:
                max_y = cs.max_y
            if cs.max_z > max_z:
                max_z = cs.max_z

        total_blocks = self._total_blocks
        if total_blocks == 0 or not has_any:
            bounds_min = [0.0, 0.0, 0.0]
            bounds_max = [0.0, 0.0, 0.0]
            dimensions = [0.0, 0.0, 0.0]
            center_of_mass = [0.0, 0.0, 0.0]
        else:
            bounds_min = [_round4(min_x), _round4(min_y), _round4(min_z)]
            bounds_max = [_round4(max_x), _round4(max_y), _round4(max_z)]
            dimensions = [_round4(max_x - min_x), _round4(max_y - min_y), _round4(max_z - min_z)]
            if self._total_weight > 1e-12:
                inv_w = 1.0 / self._total_weight
                center_of_mass = [
                    _round4(self._com_wx * inv_w),
                    _round4(self._com_wy * inv_w),
                    _round4(self._com_wz * inv_w),
                ]
            else:
                inv_n = 1.0 / total_blocks
                center_of_mass = [
                    _round4(self._geom_wx * inv_n),
                    _round4(self._geom_wy * inv_n),
                    _round4(self._geom_wz * inv_n),
                ]

        calc_cost = _round4(self._calculated_cost)
        if self._block_edit_count > 0:
            saved_total_blocks = total_blocks
            saved_material_cost = calc_cost
            cost_delta = 0.0
        else:
            saved_total_blocks = self._saved_total_blocks_baseline
            saved_material_cost = self._saved_material_cost_baseline
            cost_delta = _round4(self._calculated_cost - saved_material_cost)

        category_rows = [
            {
                "name": row["name"],
                "label": row["label"],
                "block_count": row["block_count"],
                "cost": _round4(row["cost"]),
                "weight": _round4(row["weight"]),
            }
            for row in sorted(self._by_category.values(), key=lambda r: (-r["cost"], -r["block_count"], r["name"]))
        ]
        material_rows = [
            {
                "name": row["name"],
                "block_count": row["block_count"],
                "cost": _round4(row["cost"]),
                "weight": _round4(row["weight"]),
            }
            for row in sorted(self._by_material.values(), key=lambda r: (-r["cost"], -r["block_count"], r["name"]))
        ]
        return {
            "total_blocks": total_blocks,
            "saved_total_block_count": saved_total_blocks,
            "calculated_block_cost": calc_cost,
            "contained_material_cost": _round4(self._contained_material_cost),
            "saved_material_cost": _round4(saved_material_cost),
            "cost_delta": cost_delta,
            "total_weight": _round4(self._total_weight),
            "total_volume_voxels": self._total_volume_voxels,
            "center_of_mass": center_of_mass,
            "bounds_min": bounds_min,
            "bounds_max": bounds_max,
            "dimensions": dimensions,
            "unmapped_guid_count": self._unmapped_count,
            "unmapped_guids": sorted(self._unmapped_guids.keys()),
            "by_category": category_rows,
            "by_material": material_rows,
        }

    def _construct_subsystems_locked(self, cs: _ConstructState) -> dict[str, Any]:
        cached = cs.subsystems_cache
        if cached is not None:
            return cached
        guid_counts: dict[str, int] = {}
        for blk in cs.slots:
            if blk is None or not blk.guid:
                continue
            guid_counts[blk.guid] = guid_counts.get(blk.guid, 0) + 1
        if not guid_counts:
            result: dict[str, Any] = {"counts": {}, "top_components": []}
            cs.subsystems_cache = result
            return result
        get_info = self._get_item_info
        entries: list[tuple[int, str, str, str, tuple[str, ...], bool, bool]] = []
        for guid, cnt in guid_counts.items():
            info = get_info(guid)
            if info is None:
                continue
            item = info.item
            entries.append(
                (
                    cnt,
                    info.category,
                    item.class_name,
                    item.display_name,
                    tuple(item.roles),
                    info.is_deco,
                    True,
                )
            )
        result = summarize_construct_subsystems(entries)
        cs.subsystems_cache = result
        return result

    def _get_constructs_summary_locked(self) -> list[dict[str, Any]]:
        return [cs.to_summary_dict(self._construct_subsystems_locked(cs)) for cs in self._constructs]

    def _build_scene_locked(self, *, include_instances: bool = True) -> dict[str, Any]:
        summary = self._get_summary_locked()
        constructs = self._get_constructs_summary_locked()
        root_palette = self._constructs[0].palette if self._constructs else []

        if not include_instances:
            return {
                "blueprint_id": self.current_blueprint_id,
                "name": self.name,
                "source_path": self.source_path,
                "game_version": self._game_version,
                "summary": summary,
                "palette": root_palette,
                "constructs": constructs,
                "instances": empty_instances_payload(),
            }

        centers: list[float] = []
        anchors: list[float] = []
        extents: list[float] = []
        quaternions: list[float] = []
        paint_colors: list[float] = []
        lod_colors: list[float] = []
        category_colors: list[float] = []
        armour_colors: list[float] = []
        mesh_palette: list[str | None] = [None]
        mesh_palette_map: dict[str, int] = {}
        mesh_indices: list[int] = []
        construct_indices: list[int] = []
        block_indices: list[int] = []
        instance_indices: list[int] = []
        occluded_flags: list[int] = []

        get_info = self._get_item_info
        count = 0
        for cs in self._constructs:
            c_idx = cs.index
            palette = cs.palette
            for blk in cs.slots:
                if blk is None:
                    continue
                info = get_info(blk.guid)
                wx, wy, wz, ax_w, ay_w, az_w, w_quat, _, _, _ = _block_world_geom(
                    cs, info, blk.position, blk.rotation_index
                )
                if info is not None:
                    ex, ey, ez = info.extents
                    lod_rgb = info.lod_rgb
                    cat_rgb = info.cat_rgb
                    arm_rgb = info.armour_rgb
                    m_guid = info.mesh_guid
                else:
                    ex, ey, ez = 1.0, 1.0, 1.0
                    lod_rgb = _UNMAPPED_LOD_TUPLE
                    cat_rgb = _UNMAPPED_CAT_TUPLE
                    arm_rgb = _UNMAPPED_ARMOUR_TUPLE
                    m_guid = None

                p_rgb = _paint_rgb_for(palette, blk.color_index, lod_rgb)
                if m_guid is not None:
                    m_idx = mesh_palette_map.get(m_guid)
                    if m_idx is None:
                        m_idx = len(mesh_palette)
                        mesh_palette.append(m_guid)
                        mesh_palette_map[m_guid] = m_idx
                else:
                    m_idx = 0

                centers.extend((wx, wy, wz))
                anchors.extend((ax_w, ay_w, az_w))
                extents.extend((ex, ey, ez))
                quaternions.extend(w_quat)
                paint_colors.extend(p_rgb)
                lod_colors.extend(lod_rgb)
                category_colors.extend(cat_rgb)
                armour_colors.extend(arm_rgb)
                mesh_indices.append(m_idx)
                construct_indices.append(c_idx)
                block_indices.append(blk.block_index)
                instance_indices.append(blk.instance_index)
                occluded_flags.append(blk.occluded)
                count += 1

        return {
            "blueprint_id": self.current_blueprint_id,
            "name": self.name,
            "source_path": self.source_path,
            "game_version": self._game_version,
            "summary": summary,
            "palette": root_palette,
            "constructs": constructs,
            "instances": {
                "count": count,
                "centers": centers,
                "anchors": anchors,
                "extents": extents,
                "quaternions": quaternions,
                "paint_colors": paint_colors,
                "lod_colors": lod_colors,
                "category_colors": category_colors,
                "armour_colors": armour_colors,
                "mesh_palette": mesh_palette,
                "mesh_indices": mesh_indices,
                "construct_indices": construct_indices,
                "block_indices": block_indices,
                "instance_indices": instance_indices,
                "occluded_flags": occluded_flags,
            },
        }

    def _build_delta_patch_locked(
        self,
        *,
        construct_index: int,
        removed_insts: list[int],
        added_blocks: list[_WorkspaceBlock],
        updated_blocks: list[_WorkspaceBlock],
        occlusion_changes: dict[int, int],
    ) -> dict[str, Any]:
        patch = _empty_patch(construct_index, self._total_blocks, self._next_instance_index)
        patch["removed_instance_indices"] = removed_insts

        if construct_index < 0 or construct_index >= len(self._constructs):
            return patch

        cs = self._constructs[construct_index]
        palette = cs.palette
        get_info = self._get_item_info
        known_meshes = self._known_mesh_guids
        new_mesh_guids: list[str] = []
        new_mesh_seen: set[str] = set()
        touched_insts: set[int] = set(removed_insts)

        added_out = patch["added"]
        for blk in added_blocks:
            touched_insts.add(blk.instance_index)
            info = get_info(blk.guid)
            wx, wy, wz, ax_w, ay_w, az_w, w_quat, _, _, _ = _block_world_geom(
                cs, info, blk.position, blk.rotation_index
            )
            if info is not None:
                ex, ey, ez = info.extents
                lod_rgb = info.lod_rgb
                cat_rgb = info.cat_rgb
                arm_rgb = info.armour_rgb
                m_guid = info.mesh_guid
            else:
                ex, ey, ez = 1.0, 1.0, 1.0
                lod_rgb = _UNMAPPED_LOD_TUPLE
                cat_rgb = _UNMAPPED_CAT_TUPLE
                arm_rgb = _UNMAPPED_ARMOUR_TUPLE
                m_guid = None

            if m_guid is not None and m_guid not in known_meshes and m_guid not in new_mesh_seen:
                new_mesh_seen.add(m_guid)
                new_mesh_guids.append(m_guid)
                known_meshes.add(m_guid)

            p_rgb = _paint_rgb_for(palette, blk.color_index, lod_rgb)
            added_out["instance_indices"].append(blk.instance_index)
            added_out["construct_indices"].append(blk.construct_index)
            added_out["block_indices"].append(blk.block_index)
            added_out["centers"].extend((wx, wy, wz))
            added_out["anchors"].extend((ax_w, ay_w, az_w))
            added_out["extents"].extend((ex, ey, ez))
            added_out["quaternions"].extend(w_quat)
            added_out["paint_colors"].extend(p_rgb)
            added_out["lod_colors"].extend(lod_rgb)
            added_out["category_colors"].extend(cat_rgb)
            added_out["armour_colors"].extend(arm_rgb)
            added_out["mesh_guids"].append(m_guid)
            added_out["occluded_flags"].append(blk.occluded)

        updated_out = patch["updated"]
        for blk in updated_blocks:
            touched_insts.add(blk.instance_index)
            info = get_info(blk.guid)
            wx, wy, wz, ax_w, ay_w, az_w, w_quat, _, _, _ = _block_world_geom(
                cs, info, blk.position, blk.rotation_index
            )
            if info is not None:
                ex, ey, ez = info.extents
                lod_rgb = info.lod_rgb
                cat_rgb = info.cat_rgb
                arm_rgb = info.armour_rgb
                m_guid = info.mesh_guid
            else:
                ex, ey, ez = 1.0, 1.0, 1.0
                lod_rgb = _UNMAPPED_LOD_TUPLE
                cat_rgb = _UNMAPPED_CAT_TUPLE
                arm_rgb = _UNMAPPED_ARMOUR_TUPLE
                m_guid = None

            if m_guid is not None and m_guid not in known_meshes and m_guid not in new_mesh_seen:
                new_mesh_seen.add(m_guid)
                new_mesh_guids.append(m_guid)
                known_meshes.add(m_guid)

            p_rgb = _paint_rgb_for(palette, blk.color_index, lod_rgb)
            updated_out["instance_indices"].append(blk.instance_index)
            updated_out["centers"].extend((wx, wy, wz))
            updated_out["anchors"].extend((ax_w, ay_w, az_w))
            updated_out["extents"].extend((ex, ey, ez))
            updated_out["quaternions"].extend(w_quat)
            updated_out["paint_colors"].extend(p_rgb)
            updated_out["lod_colors"].extend(lod_rgb)
            updated_out["category_colors"].extend(cat_rgb)
            updated_out["armour_colors"].extend(arm_rgb)
            updated_out["mesh_guids"].append(m_guid)
            updated_out["occluded_flags"].append(blk.occluded)

        occ_updates = [
            [inst_idx, flag]
            for inst_idx, flag in occlusion_changes.items()
            if inst_idx not in touched_insts
        ]
        patch["occlusion_updates"] = occ_updates
        patch["new_mesh_guids"] = new_mesh_guids
        return patch

    def _format_response_locked(
        self,
        *,
        include_instances: bool,
        response_mode: str,
        last_op: dict[str, Any] | None,
        patch: dict[str, Any] | None,
        touched_count: int = 0,
    ) -> dict[str, Any]:
        use_delta = (
            response_mode == "delta"
            and patch is not None
            and touched_count <= MAX_DELTA_PATCH_BLOCKS
        )
        base: dict[str, Any] = {
            "workspace_id": self.workspace_id,
            "name": self.name,
            "source_path": self.source_path,
            "revision": self.revision,
            "dirty": self.dirty,
            "can_undo": len(self.undo_stack) > 0,
            "can_redo": len(self.redo_stack) > 0,
            "undo_depth": len(self.undo_stack),
            "redo_depth": len(self.redo_stack),
            "last_op": last_op,
        }
        if use_delta:
            base["response_mode"] = "delta"
            base["scene"] = None
            base["summary"] = self._get_summary_locked()
            base["constructs"] = self._get_constructs_summary_locked()
            base["patch"] = patch
        else:
            base["response_mode"] = "full"
            base["scene"] = self._build_scene_locked(include_instances=include_instances)
            base["summary"] = None
            base["constructs"] = None
            base["patch"] = None
        return base

    def _get_block_locked(
        self, construct_index: int, block_index: int
    ) -> tuple[dict[str, Any] | None, bytes | None]:
        if construct_index < 0 or construct_index >= len(self._constructs):
            return None, None
        cs = self._constructs[construct_index]
        if block_index < 0 or block_index >= len(cs.slots):
            return None, None
        blk = cs.slots[block_index]
        if blk is None:
            return None, None
        info = self._get_item_info(blk.guid)
        wx, wy, wz, _, _, _, _, _, _, _ = _block_world_geom(cs, info, blk.position, blk.rotation_index)
        if info is not None:
            item = info.item
            detail = {
                "construct_index": cs.index,
                "construct_name": cs.name,
                "block_index": blk.block_index,
                "block_id": blk.block_id,
                "guid": blk.guid,
                "mesh_guid": item.mesh_guid,
                "display_name": item.display_name,
                "raw_name": item.raw_name,
                "category": item.category,
                "category_label": item.category_label,
                "material_group": item.material_group,
                "local_position": [blk.position[0], blk.position[1], blk.position[2]],
                "world_center": [_round4(wx), _round4(wy), _round4(wz)],
                "rotation_index": blk.rotation_index,
                "color_index": blk.color_index,
                "size_neg": list(item.size_neg),
                "size_pos": list(item.size_pos),
                "voxel_count": item.voxel_count,
                "cost": _round4(item.cost),
                "weight": _round4(item.weight),
                "health": _round4(item.health),
                "armour_class": _round4(item.armour_class),
                "flags": item.flags,
                "attach_directions": item.attach_directions,
                "mapped": True,
                "class_name": item.class_name,
                "roles": list(item.roles),
                "mirror_lateral_guid": item.mirror_lateral_guid,
                "mirror_vertical_guid": item.mirror_vertical_guid,
                "has_block_data": blk.block_data is not None,
                "block_data_bytes": len(blk.block_data) if blk.block_data is not None else 0,
                "string_data": list(blk.string_data_entries) if blk.string_data_entries is not None else [],
            }
            return detail, blk.block_data
        display_name = f"Unmapped ({blk.guid[:8]})" if blk.guid else f"Unmapped (ID {blk.block_id})"
        detail = {
            "construct_index": cs.index,
            "construct_name": cs.name,
            "block_index": blk.block_index,
            "block_id": blk.block_id,
            "guid": blk.guid,
            "mesh_guid": None,
            "display_name": display_name,
            "raw_name": blk.guid or f"id_{blk.block_id}",
            "category": UNMAPPED_CATEGORY,
            "category_label": UNMAPPED_CATEGORY,
            "material_group": UNMAPPED_CATEGORY,
            "local_position": [blk.position[0], blk.position[1], blk.position[2]],
            "world_center": [_round4(wx), _round4(wy), _round4(wz)],
            "rotation_index": blk.rotation_index,
            "color_index": blk.color_index,
            "size_neg": [0, 0, 0],
            "size_pos": [0, 0, 0],
            "voxel_count": 1,
            "cost": 0.0,
            "weight": 0.0,
            "health": 0.0,
            "armour_class": 0.0,
            "flags": dict(DEFAULT_FLAGS),
            "attach_directions": dict(DEFAULT_ATTACH),
            "mapped": False,
            "class_name": "",
            "roles": [],
            "mirror_lateral_guid": None,
            "mirror_vertical_guid": None,
            "has_block_data": blk.block_data is not None,
            "block_data_bytes": len(blk.block_data) if blk.block_data is not None else 0,
            "string_data": list(blk.string_data_entries) if blk.string_data_entries is not None else [],
        }
        return detail, blk.block_data

    def get_block(self, construct_index: int, block_index: int) -> dict[str, Any] | None:
        """O(1) direct block detail lookup against live workspace slots."""
        with self._lock:
            detail, _ = self._get_block_locked(construct_index, block_index)
            return detail

    def get_block_with_raw_data(
        self, construct_index: int, block_index: int
    ) -> tuple[dict[str, Any] | None, bytes | None]:
        """O(1) atomic lookup returning block detail and raw binary `BlockData` under one lock."""
        with self._lock:
            return self._get_block_locked(construct_index, block_index)

    def get_block_raw_data(self, construct_index: int, block_index: int) -> bytes | None:
        """Return the lossless binary `BlockData` record body for a live workspace block, or None."""
        with self._lock:
            if construct_index < 0 or construct_index >= len(self._constructs):
                return None
            cs = self._constructs[construct_index]
            if block_index < 0 or block_index >= len(cs.slots):
                return None
            blk = cs.slots[block_index]
            if blk is None or blk.block_data is None:
                return None
            return blk.block_data

    def _build_construct_mutation_entries(
        self,
        cs: _ConstructState,
    ) -> tuple[list[dict[str, Any]], dict[int, int]]:
        kept_blocks: list[dict[str, Any]] = []
        old_to_new_index: dict[int, int] = {}
        for blk in cs.slots:
            if blk is None:
                continue
            new_idx = len(kept_blocks)
            entry: dict[str, Any] = {
                "position": list(blk.position),
                "rotation_index": blk.rotation_index,
                "color_index": blk.color_index,
            }
            if blk.guid is not None:
                entry["guid"] = blk.guid
            else:
                entry["block_id"] = blk.block_id
                if blk.orig_index is None or cs.is_attached:
                    entry["unmapped_block"] = True
            if blk.orig_index is not None:
                old_to_new_index[blk.orig_index] = new_idx
            else:
                if blk.block_data is not None:
                    entry["block_data_body"] = blk.block_data
                if blk.string_data_entries is not None:
                    entry["string_data_entries"] = list(blk.string_data_entries)
                if blk.bp1 is not None:
                    entry["bp1"] = blk.bp1
                if blk.bp2 is not None:
                    entry["bp2"] = blk.bp2
                if blk.state != "0":
                    entry["block_state"] = blk.state
            kept_blocks.append(entry)
        return kept_blocks, old_to_new_index

    def _materialize_raw_locked(self) -> dict[str, Any]:
        if self._materialized_revision == self.revision and self._materialized_raw is not None:
            return self._materialized_raw

        if self._construct_tree_modified:
            root_col = self.original_raw.get("Blueprint", {}).get("COL")
            host_root_col = list(root_col) if isinstance(root_col, list) else None
            specs: list[dict[str, Any]] = []
            for cs in self._constructs:
                spec: dict[str, Any] = {
                    "parent_index": cs.parent_index,
                    "base_node": cs.base_raw_node,
                    "source_item_dict": cs.source_item_dict,
                    "mutated": cs.edit_count > 0,
                    "inherit_col": host_root_col if cs.is_attached else None,
                }
                if cs.edit_count > 0:
                    kept_blocks, old_to_new_index = self._build_construct_mutation_entries(cs)
                    spec["new_blocks"] = kept_blocks
                    spec["old_to_new_index"] = old_to_new_index
                specs.append(spec)
            raw = materialize_construct_tree_to_raw(
                self.original_raw,
                specs,
                catalog=self.catalog,
                name=self.name,
            )
            self._materialized_revision = self.revision
            self._materialized_raw = raw
            return raw

        raw = self.original_raw
        for cs in self._constructs:
            if cs.edit_count <= 0:
                continue
            kept_blocks, old_to_new_index = self._build_construct_mutation_entries(cs)
            raw = apply_construct_mutations_to_raw(
                raw,
                cs.index,
                catalog=self.catalog,
                new_blocks=kept_blocks,
                old_to_new_index=old_to_new_index,
            )

        bp_node = raw.get("Blueprint")
        need_name = raw.get("Name") != self.name or (
            isinstance(bp_node, dict) and bp_node.get("blueprintName") != self.name
        )
        if need_name:
            renamed = dict(raw)
            renamed["Name"] = self.name
            if isinstance(bp_node, dict):
                bp_copy = dict(bp_node)
                bp_copy["blueprintName"] = self.name
                renamed["Blueprint"] = bp_copy
            raw = renamed

        self._materialized_revision = self.revision
        self._materialized_raw = raw
        return raw

    def materialize_raw(self) -> dict[str, Any]:
        """Lazily build and cache the lossless `.blueprint` raw JSON dict for the current revision."""
        with self._lock:
            return self._materialize_raw_locked()

    def _get_current_loaded_locked(self) -> LoadedBlueprint:
        if self._loaded_revision == self.revision and self._loaded_cache is not None:
            return self._loaded_cache
        raw = self._materialize_raw_locked()
        loaded = parse_blueprint_data(
            raw,
            self.catalog,
            source_path=self.source_path,
            name=self.name,
            blueprint_id=self.current_blueprint_id,
            keep_raw=True,
            copy_raw=False,
        )
        self._loaded_revision = self.revision
        self._loaded_cache = loaded
        return loaded

    def _push_undo(self, delta: _UndoDelta) -> None:
        self.undo_stack.append(delta)
        if len(self.undo_stack) > MAX_UNDO_DEPTH:
            self.undo_stack = self.undo_stack[-MAX_UNDO_DEPTH:]
            self._history_truncated = True
        self.redo_stack.clear()
        self._bump_revision_locked()

    def _place_one_live(
        self,
        cs: _ConstructState,
        *,
        info: _ItemCacheEntry | None,
        guid: str | None,
        block_id: int | None,
        pos: tuple[int, int, int],
        blr: int,
        bci: int,
        overwrite: bool,
        initial_slot_len: int,
        protected_indices: set[int] | None,
        orig_removed: dict[int, _WorkspaceBlock],
        final_added: dict[int, _WorkspaceBlock],
        affected_slots: set[int],
        state: str = "0",
        block_data: bytes | None = None,
        string_data_entries: list[str] | None = None,
        bp1: str | None = None,
        bp2: str | None = None,
    ) -> tuple[int | None, int, int, int]:
        hits = cs.occ.collisions(info, pos, blr)
        deleted_delta = 0
        placed_delta = 0
        if hits:
            if not overwrite:
                return None, 0, 0, 1
            if protected_indices and (hits & protected_indices):
                return None, 0, 0, 1
            for hit_idx in hits:
                hit_blk = cs.slots[hit_idx]
                if hit_blk is None:
                    continue
                hit_info = self._get_item_info(hit_blk.guid)
                if hit_idx < initial_slot_len:
                    orig_removed[hit_idx] = hit_blk.clone()
                    deleted_delta += 1
                else:
                    final_added.pop(hit_idx, None)
                    placed_delta -= 1
                cs.occ.remove_block(hit_idx, collect_neighbors=affected_slots)
                self._agg_remove(cs, hit_blk, hit_info)
                cs.slots[hit_idx] = None

        slot_idx = len(cs.slots)
        inst_idx = self._next_instance_index
        self._next_instance_index += 1
        resolved_bid = self._resolve_block_id(guid, block_id)
        new_blk = _WorkspaceBlock(
            instance_index=inst_idx,
            construct_index=cs.index,
            block_index=slot_idx,
            block_id=resolved_bid,
            guid=guid,
            position=pos,
            rotation_index=blr,
            color_index=bci,
            state=state,
            block_data=block_data,
            string_data_entries=list(string_data_entries) if string_data_entries is not None else None,
            bp1=bp1,
            bp2=bp2,
            orig_index=None,
            occluded=0,
        )
        cs.slots.append(new_blk)
        cs.occ.add_block(slot_idx, pos, blr, info, collect_neighbors=affected_slots)
        self._agg_add(cs, new_blk, info)
        final_added[slot_idx] = new_blk
        return slot_idx, placed_delta + 1, deleted_delta, 0

    @staticmethod
    def _block_snap(blk: _WorkspaceBlock) -> BlockSnap:
        return (
            blk.block_index,
            blk.block_id,
            blk.guid,
            blk.position,
            blk.rotation_index,
            blk.color_index,
            blk.orig_index,
        )

    @staticmethod
    def _mut_state_snap(slot_idx: int, st: _BlockMutState, orig_index: int | None) -> BlockSnap:
        return (
            slot_idx,
            st.block_id,
            st.guid,
            st.position,
            st.rotation_index,
            st.color_index,
            orig_index,
        )

    def _notify_incremental_trackers_locked(
        self,
        construct_index: int | None,
        removed_slots: list[tuple[int, BlockSnap]],
        added_slots: list[tuple[int, BlockSnap]],
        mutated_slots: list[tuple[int, BlockSnap, BlockSnap]],
        *,
        name_changed: bool = False,
    ) -> None:
        if self._incremental_diff is not None:
            self._incremental_diff.on_workspace_change(
                construct_index,
                removed_slots,
                added_slots,
                mutated_slots,
                name_changed=name_changed,
            )
        if self._incremental_lint is not None:
            self._incremental_lint.on_workspace_change(
                construct_index,
                removed_slots,
                added_slots,
                mutated_slots,
                name_changed=name_changed,
            )

    def _finalize_block_op_locked(
        self,
        cs: _ConstructState,
        *,
        label: str,
        orig_removed: dict[int, _WorkspaceBlock],
        final_added: dict[int, _WorkspaceBlock],
        mutated: list[tuple[int, _BlockMutState, _BlockMutState]],
        affected_slots: set[int],
        want_patch: bool,
    ) -> tuple[dict[str, Any] | None, int]:
        occ_changes = cs.occ.recompute_occlusion_for_slots(affected_slots, cs.slots)
        removed_list = list(orig_removed.values())
        added_list = [blk.clone() for blk in final_added.values()]
        updated_live = [cs.slots[s_idx] for s_idx, _, _ in mutated if cs.slots[s_idx] is not None]
        touched_count = len(removed_list) + len(added_list) + len(updated_live)

        delta = _UndoDelta(
            label=label,
            construct_index=cs.index,
            prev_name=None,
            new_name=None,
            removed=removed_list,
            added=added_list,
            mutated=mutated,
            is_block_edit=True,
        )
        cs.edit_count += 1
        cs.subsystems_cache = None
        self._block_edit_count += 1
        self._push_undo(delta)

        if self._incremental_diff is not None or self._incremental_lint is not None:
            rem_snaps = [(b.block_index, self._block_snap(b)) for b in removed_list]
            add_snaps = [(b.block_index, self._block_snap(b)) for b in added_list]
            mut_snaps: list[tuple[int, BlockSnap, BlockSnap]] = []
            for s_idx, before_st, after_st in mutated:
                live_blk = cs.slots[s_idx]
                orig_idx = live_blk.orig_index if live_blk is not None else None
                mut_snaps.append((
                    s_idx,
                    self._mut_state_snap(s_idx, before_st, orig_idx),
                    self._mut_state_snap(s_idx, after_st, orig_idx),
                ))
            self._notify_incremental_trackers_locked(
                cs.index,
                rem_snaps,
                add_snaps,
                mut_snaps,
                name_changed=False,
            )

        if want_patch and touched_count <= MAX_DELTA_PATCH_BLOCKS:
            patch = self._build_delta_patch_locked(
                construct_index=cs.index,
                removed_insts=[b.instance_index for b in removed_list],
                added_blocks=list(final_added.values()),
                updated_blocks=updated_live,  # type: ignore[arg-type]
                occlusion_changes=occ_changes,
            )
            self._last_patch_revision = self.revision
            self._last_patch = patch
            return patch, touched_count
        self._last_patch_revision = -1
        self._last_patch = None
        return None, touched_count

    def _apply_op_locked(
        self,
        op: dict[str, Any],
        *,
        want_patch: bool,
    ) -> tuple[dict[str, Any], dict[str, Any] | None, int]:
        if not isinstance(op, dict):
            raise ValueError("Operation must be a JSON object")
        op_type = op.get("type")
        if not isinstance(op_type, str) or op_type not in _SUPPORTED_OPS:
            raise ValueError(f"Unsupported operation type: {op_type!r}")

        if op_type == "rename":
            return self._op_rename_locked(op, want_patch=want_patch)

        cs = self._get_construct(op.get("construct_index", 0))
        if op_type == "place_blocks":
            return self._op_place_blocks_locked(cs, op, want_patch=want_patch)
        if op_type == "delete_blocks":
            return self._op_delete_blocks_locked(cs, op, want_patch=want_patch)
        if op_type == "delete_region":
            return self._op_delete_region_locked(cs, op, want_patch=want_patch)
        if op_type == "fill_box":
            return self._op_fill_box_locked(cs, op, want_patch=want_patch)
        if op_type == "refit_material":
            return self._op_refit_material_locked(cs, op, want_patch=want_patch)
        if op_type == "paint_region":
            return self._op_paint_region_locked(cs, op, want_patch=want_patch)
        if op_type == "copy_paste_region":
            return self._op_copy_paste_region_locked(cs, op, want_patch=want_patch)
        if op_type == "move_region":
            return self._op_move_region_locked(cs, op, want_patch=want_patch)
        if op_type == "mirror_region":
            return self._op_mirror_region_locked(cs, op, want_patch=want_patch)
        raise ValueError(f"Unsupported operation type: {op_type!r}")

    def apply_operation(self, op: dict[str, Any]) -> dict[str, Any]:
        """Apply one command dict under lock and return `last_op` summary."""
        with self._lock:
            last_op, _, _ = self._apply_op_locked(op, want_patch=False)
            return last_op

    def apply_operation_response(
        self,
        op: dict[str, Any],
        *,
        include_instances: bool = True,
        response_mode: str = "full",
    ) -> dict[str, Any]:
        """Atomically apply one command dict and serialize the full or delta response under one lock."""
        want_patch = response_mode == "delta"
        with self._lock:
            last_op, patch, touched = self._apply_op_locked(op, want_patch=want_patch)
            return self._format_response_locked(
                include_instances=include_instances,
                response_mode=response_mode,
                last_op=last_op,
                patch=patch,
                touched_count=touched,
            )

    def _op_rename_locked(
        self,
        op: dict[str, Any],
        *,
        want_patch: bool,
    ) -> tuple[dict[str, Any], dict[str, Any] | None, int]:
        new_name = _validate_workspace_name(op.get("name"))
        if new_name == self.name:
            patch = _empty_patch(0, self._total_blocks, self._next_instance_index) if want_patch else None
            return (
                {
                    "type": "rename",
                    "label": f"Name already '{new_name}'",
                    "placed": 0,
                    "deleted": 0,
                    "changed": 0,
                    "skipped": 0,
                },
                patch,
                0,
            )
        prev_name = self.name
        label = f"Rename to {new_name}"
        self.name = new_name
        self._push_undo(
            _UndoDelta(
                label=label,
                construct_index=None,
                prev_name=prev_name,
                new_name=new_name,
                removed=[],
                added=[],
                mutated=[],
                is_block_edit=False,
            )
        )
        if self._incremental_diff is not None or self._incremental_lint is not None:
            self._notify_incremental_trackers_locked(
                None,
                [],
                [],
                [],
                name_changed=True,
            )
        patch = _empty_patch(0, self._total_blocks, self._next_instance_index) if want_patch else None
        self._last_patch_revision = self.revision if patch is not None else -1
        self._last_patch = patch
        return (
            {
                "type": "rename",
                "label": label,
                "placed": 0,
                "deleted": 0,
                "changed": 1,
                "skipped": 0,
            },
            patch,
            0,
        )

    def _op_place_blocks_locked(
        self,
        cs: _ConstructState,
        op: dict[str, Any],
        *,
        want_patch: bool,
    ) -> tuple[dict[str, Any], dict[str, Any] | None, int]:
        raw_blocks = op.get("blocks")
        if not isinstance(raw_blocks, list):
            raise ValueError("place_blocks requires a 'blocks' list")
        if len(raw_blocks) > MAX_OPS_BLOCKS_PER_CALL:
            raise ValueError(f"place_blocks exceeds maximum of {MAX_OPS_BLOCKS_PER_CALL} blocks")
        overwrite = bool(op.get("overwrite", False))
        mirror = _parse_mirror(op.get("mirror"))

        validated: list[tuple[str, _ItemCacheEntry, tuple[int, int, int], int, int]] = []
        for idx, spec in enumerate(raw_blocks):
            if not isinstance(spec, dict):
                raise ValueError(f"blocks[{idx}] must be an object")
            guid = spec.get("guid")
            if not isinstance(guid, str) or not guid.strip():
                raise ValueError(f"blocks[{idx}].guid must be a non-empty string")
            guid = guid.strip()
            info = self._get_item_info(guid)
            if info is None:
                raise ValueError(f"Unknown block guid: {guid}")
            pos = _require_pos(spec.get("position"), f"blocks[{idx}].position")
            blr = _require_blr(spec.get("rotation_index", 0), f"blocks[{idx}].rotation_index")
            bci = _require_color_index(spec.get("color_index", 0), f"blocks[{idx}].color_index")
            validated.append((guid, info, pos, blr, bci))

        initial_slot_len = len(cs.slots)
        orig_removed: dict[int, _WorkspaceBlock] = {}
        final_added: dict[int, _WorkspaceBlock] = {}
        affected_slots: set[int] = set()

        placed = 0
        deleted = 0
        skipped = 0
        for guid, info, pos, blr, bci in validated:
            primary_is_deco, primary_voxels = cs.occ.voxels_for(info, pos, blr)
            primary_idx, dp, dd, ds = self._place_one_live(
                cs,
                info=info,
                guid=guid,
                block_id=None,
                pos=pos,
                blr=blr,
                bci=bci,
                overwrite=overwrite,
                initial_slot_len=initial_slot_len,
                protected_indices=None,
                orig_removed=orig_removed,
                final_added=final_added,
                affected_slots=affected_slots,
            )
            placed += dp
            deleted += dd
            skipped += ds

            if mirror.enabled:
                m_guid, m_pos, m_blr = compute_mirrored_placement(self.catalog, guid, pos, blr, mirror)
                if m_guid == guid and m_pos == pos and m_blr == blr:
                    continue
                m_info = self._get_item_info(m_guid) or info
                m_is_deco, m_voxels = cs.occ.voxels_for(m_info, m_pos, m_blr)
                if m_is_deco == primary_is_deco and (set(m_voxels) & set(primary_voxels)):
                    continue
                _, mp, md, ms = self._place_one_live(
                    cs,
                    info=m_info,
                    guid=m_guid,
                    block_id=None,
                    pos=m_pos,
                    blr=m_blr,
                    bci=bci,
                    overwrite=overwrite,
                    initial_slot_len=initial_slot_len,
                    protected_indices={primary_idx} if primary_idx is not None else None,
                    orig_removed=orig_removed,
                    final_added=final_added,
                    affected_slots=affected_slots,
                )
                placed += mp
                deleted += md
                skipped += ms

        label = f"Placed {placed} block{'s' if placed != 1 else ''}"
        patch: dict[str, Any] | None = None
        touched = 0
        if orig_removed or final_added:
            patch, touched = self._finalize_block_op_locked(
                cs,
                label=label,
                orig_removed=orig_removed,
                final_added=final_added,
                mutated=[],
                affected_slots=affected_slots,
                want_patch=want_patch,
            )
        elif want_patch:
            patch = _empty_patch(cs.index, self._total_blocks, self._next_instance_index)
        return (
            {
                "type": "place_blocks",
                "label": label,
                "placed": placed,
                "deleted": deleted,
                "changed": 0,
                "skipped": skipped,
            },
            patch,
            touched,
        )

    def _op_delete_blocks_locked(
        self,
        cs: _ConstructState,
        op: dict[str, Any],
        *,
        want_patch: bool,
    ) -> tuple[dict[str, Any], dict[str, Any] | None, int]:
        raw_indices = op.get("block_indices")
        if not isinstance(raw_indices, list):
            raise ValueError("delete_blocks requires a 'block_indices' list")
        mirror = _parse_mirror(op.get("mirror"))

        slot_len = len(cs.slots)
        requested: list[int] = []
        seen: set[int] = set()
        for i, raw_idx in enumerate(raw_indices):
            b_idx = _require_int(raw_idx, f"block_indices[{i}]")
            if b_idx < 0 or b_idx >= slot_len:
                raise ValueError(f"block_index out of range: {b_idx}")
            if b_idx not in seen and cs.slots[b_idx] is not None:
                seen.add(b_idx)
                requested.append(b_idx)

        to_delete: set[int] = set(requested)
        if mirror.enabled:
            for b_idx in requested:
                counter = cs.occ.find_mirror_counterpart(b_idx, cs.slots, mirror, limit_idx=slot_len)
                if counter is not None and cs.slots[counter] is not None:
                    to_delete.add(counter)

        orig_removed: dict[int, _WorkspaceBlock] = {}
        affected_slots: set[int] = set()
        deleted = 0
        for b_idx in to_delete:
            blk = cs.slots[b_idx]
            if blk is None:
                continue
            info = self._get_item_info(blk.guid)
            orig_removed[b_idx] = blk.clone()
            cs.occ.remove_block(b_idx, collect_neighbors=affected_slots)
            self._agg_remove(cs, blk, info)
            cs.slots[b_idx] = None
            deleted += 1

        label = f"Deleted {deleted} block{'s' if deleted != 1 else ''}"
        patch: dict[str, Any] | None = None
        touched = 0
        if orig_removed:
            patch, touched = self._finalize_block_op_locked(
                cs,
                label=label,
                orig_removed=orig_removed,
                final_added={},
                mutated=[],
                affected_slots=affected_slots,
                want_patch=want_patch,
            )
        elif want_patch:
            patch = _empty_patch(cs.index, self._total_blocks, self._next_instance_index)
        return (
            {
                "type": "delete_blocks",
                "label": label,
                "placed": 0,
                "deleted": deleted,
                "changed": 0,
                "skipped": 0,
            },
            patch,
            touched,
        )

    def _op_delete_region_locked(
        self,
        cs: _ConstructState,
        op: dict[str, Any],
        *,
        want_patch: bool,
    ) -> tuple[dict[str, Any], dict[str, Any] | None, int]:
        min_pos = _require_pos(op.get("min_pos"), "min_pos")
        max_pos = _require_pos(op.get("max_pos"), "max_pos")
        lo, hi = _normalize_box(min_pos, max_pos)
        mirror = _parse_mirror(op.get("mirror"))
        m_box = _mirror_box(lo, hi, mirror) if mirror.enabled else None

        get_info = self._get_item_info
        slot_voxels = cs.occ.slot_voxels
        slot_is_deco = cs.occ.slot_is_deco
        to_delete: list[int] = []
        for idx, blk in enumerate(cs.slots):
            if blk is None:
                continue
            info = get_info(blk.guid)
            item = info.item if info is not None else None
            hit = _block_intersects_box(
                item,
                blk.position,
                blk.rotation_index,
                lo,
                hi,
                voxels=slot_voxels[idx],
                is_deco=slot_is_deco[idx],
            )
            if not hit and m_box is not None:
                hit = _block_intersects_box(
                    item,
                    blk.position,
                    blk.rotation_index,
                    m_box[0],
                    m_box[1],
                    voxels=slot_voxels[idx],
                    is_deco=slot_is_deco[idx],
                )
            if hit:
                to_delete.append(idx)

        orig_removed: dict[int, _WorkspaceBlock] = {}
        affected_slots: set[int] = set()
        deleted = 0
        for idx in to_delete:
            blk = cs.slots[idx]
            if blk is None:
                continue
            info = get_info(blk.guid)
            orig_removed[idx] = blk.clone()
            cs.occ.remove_block(idx, collect_neighbors=affected_slots)
            self._agg_remove(cs, blk, info)
            cs.slots[idx] = None
            deleted += 1

        label = f"Deleted {deleted} block{'s' if deleted != 1 else ''} in region"
        patch: dict[str, Any] | None = None
        touched = 0
        if orig_removed:
            patch, touched = self._finalize_block_op_locked(
                cs,
                label=label,
                orig_removed=orig_removed,
                final_added={},
                mutated=[],
                affected_slots=affected_slots,
                want_patch=want_patch,
            )
        elif want_patch:
            patch = _empty_patch(cs.index, self._total_blocks, self._next_instance_index)
        return (
            {
                "type": "delete_region",
                "label": label,
                "placed": 0,
                "deleted": deleted,
                "changed": 0,
                "skipped": 0,
            },
            patch,
            touched,
        )

    def _op_fill_box_locked(
        self,
        cs: _ConstructState,
        op: dict[str, Any],
        *,
        want_patch: bool,
    ) -> tuple[dict[str, Any], dict[str, Any] | None, int]:
        min_pos = _require_pos(op.get("min_pos"), "min_pos")
        max_pos = _require_pos(op.get("max_pos"), "max_pos")
        lo, hi = _normalize_box(min_pos, max_pos)

        guid = op.get("guid")
        if not isinstance(guid, str) or not guid.strip():
            raise ValueError("fill_box requires a non-empty 'guid'")
        guid = guid.strip()
        info = self._get_item_info(guid)
        if info is None:
            raise ValueError(f"Unknown block guid: {guid}")
        item = info.item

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
            est_count = (dx // step_x) * (dy // step_y) * (dz // step_z)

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

        # Validate exact attempt count BEFORE mutating workspace state
        est_attempts = len(positions) * (2 if mirror.enabled else 1)
        if est_attempts > MAX_OPS_BLOCKS_PER_CALL:
            raise ValueError(f"fill_box exceeds maximum of {MAX_OPS_BLOCKS_PER_CALL} placements")

        initial_slot_len = len(cs.slots)
        orig_removed: dict[int, _WorkspaceBlock] = {}
        final_added: dict[int, _WorkspaceBlock] = {}
        affected_slots: set[int] = set()
        batch_indices: set[int] = set()

        placed = 0
        deleted = 0
        skipped = 0
        for pos in positions:
            primary_is_deco, primary_voxels = cs.occ.voxels_for(info, pos, blr)
            p_idx, dp, dd, ds = self._place_one_live(
                cs,
                info=info,
                guid=guid,
                block_id=None,
                pos=pos,
                blr=blr,
                bci=bci,
                overwrite=overwrite,
                initial_slot_len=initial_slot_len,
                protected_indices=batch_indices,
                orig_removed=orig_removed,
                final_added=final_added,
                affected_slots=affected_slots,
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
                m_info = self._get_item_info(m_guid) or info
                m_is_deco, m_voxels = cs.occ.voxels_for(m_info, m_pos, m_blr)
                if m_is_deco == primary_is_deco and (set(m_voxels) & set(primary_voxels)):
                    continue
                m_idx, mp, md, ms = self._place_one_live(
                    cs,
                    info=m_info,
                    guid=m_guid,
                    block_id=None,
                    pos=m_pos,
                    blr=m_blr,
                    bci=bci,
                    overwrite=overwrite,
                    initial_slot_len=initial_slot_len,
                    protected_indices=batch_indices,
                    orig_removed=orig_removed,
                    final_added=final_added,
                    affected_slots=affected_slots,
                )
                placed += mp
                deleted += md
                skipped += ms
                if m_idx is not None:
                    batch_indices.add(m_idx)

        verb = "Hollow box" if hollow else "Fill box"
        label = f"{verb} placed {placed} block{'s' if placed != 1 else ''}"
        patch: dict[str, Any] | None = None
        touched = 0
        if orig_removed or final_added:
            patch, touched = self._finalize_block_op_locked(
                cs,
                label=label,
                orig_removed=orig_removed,
                final_added=final_added,
                mutated=[],
                affected_slots=affected_slots,
                want_patch=want_patch,
            )
        elif want_patch:
            patch = _empty_patch(cs.index, self._total_blocks, self._next_instance_index)
        return (
            {
                "type": "fill_box",
                "label": label,
                "placed": placed,
                "deleted": deleted,
                "changed": 0,
                "skipped": skipped,
            },
            patch,
            touched,
        )

    def _op_refit_material_locked(
        self,
        cs: _ConstructState,
        op: dict[str, Any],
        *,
        want_patch: bool,
    ) -> tuple[dict[str, Any], dict[str, Any] | None, int]:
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

        get_info = self._get_item_info
        slot_voxels = cs.occ.slot_voxels
        slot_is_deco = cs.occ.slot_is_deco
        mutated: list[tuple[int, _BlockMutState, _BlockMutState]] = []
        affected_slots: set[int] = set()
        skipped = 0
        changed = 0
        target_cache: dict[str, CatalogItem | None] = {}

        for idx, blk in enumerate(cs.slots):
            if blk is None or not blk.guid:
                continue
            info = get_info(blk.guid)
            if info is None:
                continue
            if box is not None and not _block_intersects_box(
                info.item,
                blk.position,
                blk.rotation_index,
                box[0],
                box[1],
                voxels=slot_voxels[idx],
                is_deco=slot_is_deco[idx],
            ):
                continue
            if info.material_group.strip().lower() != from_low:
                continue
            guid = blk.guid
            if guid in target_cache:
                target = target_cache[guid]
            else:
                target = self.catalog.find_refit_target(guid, to_clean)
                target_cache[guid] = target
            if target is None:
                skipped += 1
                continue
            if target.guid == guid:
                continue

            before = blk.mut_state()
            new_info = get_info(target.guid)
            self._agg_remove(cs, blk, info)
            blk.guid = target.guid
            blk.block_id = self._resolve_block_id(target.guid, blk.block_id)
            cs.occ.update_block(idx, blk.position, blk.rotation_index, new_info, collect_neighbors=affected_slots)
            self._agg_add(cs, blk, new_info)
            after = blk.mut_state()
            mutated.append((idx, before, after))
            changed += 1

        label = f"Refitted {changed} block{'s' if changed != 1 else ''} ({from_mat.strip()} -> {to_clean})"
        patch: dict[str, Any] | None = None
        touched = 0
        if mutated:
            patch, touched = self._finalize_block_op_locked(
                cs,
                label=label,
                orig_removed={},
                final_added={},
                mutated=mutated,
                affected_slots=affected_slots,
                want_patch=want_patch,
            )
        elif want_patch:
            patch = _empty_patch(cs.index, self._total_blocks, self._next_instance_index)
        return (
            {
                "type": "refit_material",
                "label": label,
                "placed": 0,
                "deleted": 0,
                "changed": changed,
                "skipped": skipped,
            },
            patch,
            touched,
        )

    def _op_paint_region_locked(
        self,
        cs: _ConstructState,
        op: dict[str, Any],
        *,
        want_patch: bool,
    ) -> tuple[dict[str, Any], dict[str, Any] | None, int]:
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

        slot_len = len(cs.slots)
        targets: set[int] = set()
        if has_indices:
            if not isinstance(raw_indices, list):
                raise ValueError("block_indices must be a list")
            for i, raw_idx in enumerate(raw_indices):
                b_idx = _require_int(raw_idx, f"block_indices[{i}]")
                if b_idx < 0 or b_idx >= slot_len:
                    raise ValueError(f"block_index out of range: {b_idx}")
                if cs.slots[b_idx] is None:
                    continue
                targets.add(b_idx)
                if mirror.enabled:
                    counter = cs.occ.find_mirror_counterpart(b_idx, cs.slots, mirror, limit_idx=slot_len)
                    if counter is not None and cs.slots[counter] is not None:
                        targets.add(counter)

        if has_box:
            assert raw_min is not None and raw_max is not None
            lo, hi = _normalize_box(_require_pos(raw_min, "min_pos"), _require_pos(raw_max, "max_pos"))
            m_box = _mirror_box(lo, hi, mirror) if mirror.enabled else None
            get_info = self._get_item_info
            slot_voxels = cs.occ.slot_voxels
            slot_is_deco = cs.occ.slot_is_deco
            for idx, blk in enumerate(cs.slots):
                if blk is None:
                    continue
                info = get_info(blk.guid)
                item = info.item if info is not None else None
                hit = _block_intersects_box(
                    item,
                    blk.position,
                    blk.rotation_index,
                    lo,
                    hi,
                    voxels=slot_voxels[idx],
                    is_deco=slot_is_deco[idx],
                )
                if not hit and m_box is not None:
                    hit = _block_intersects_box(
                        item,
                        blk.position,
                        blk.rotation_index,
                        m_box[0],
                        m_box[1],
                        voxels=slot_voxels[idx],
                        is_deco=slot_is_deco[idx],
                    )
                if hit:
                    targets.add(idx)

        mutated: list[tuple[int, _BlockMutState, _BlockMutState]] = []
        changed = 0
        for idx in targets:
            blk = cs.slots[idx]
            if blk is None or blk.color_index == bci:
                continue
            before = blk.mut_state()
            blk.color_index = bci
            after = blk.mut_state()
            mutated.append((idx, before, after))
            changed += 1

        label = f"Painted {changed} block{'s' if changed != 1 else ''}"
        patch: dict[str, Any] | None = None
        touched = 0
        if mutated:
            patch, touched = self._finalize_block_op_locked(
                cs,
                label=label,
                orig_removed={},
                final_added={},
                mutated=mutated,
                affected_slots=set(),
                want_patch=want_patch,
            )
        elif want_patch:
            patch = _empty_patch(cs.index, self._total_blocks, self._next_instance_index)
        return (
            {
                "type": "paint_region",
                "label": label,
                "placed": 0,
                "deleted": 0,
                "changed": changed,
                "skipped": 0,
            },
            patch,
            touched,
        )

    def _op_copy_paste_region_locked(
        self,
        cs: _ConstructState,
        op: dict[str, Any],
        *,
        want_patch: bool,
    ) -> tuple[dict[str, Any], dict[str, Any] | None, int]:
        lo, hi = _normalize_box(
            _require_pos(op.get("min_pos"), "min_pos"),
            _require_pos(op.get("max_pos"), "max_pos"),
        )
        offset = _require_pos(op.get("offset"), "offset")
        overwrite = bool(op.get("overwrite", False))

        get_info = self._get_item_info
        slot_voxels = cs.occ.slot_voxels
        slot_is_deco = cs.occ.slot_is_deco
        sources: list[_WorkspaceBlock] = []
        for idx, blk in enumerate(cs.slots):
            if blk is None:
                continue
            info = get_info(blk.guid)
            item = info.item if info is not None else None
            if _block_intersects_box(
                item,
                blk.position,
                blk.rotation_index,
                lo,
                hi,
                voxels=slot_voxels[idx],
                is_deco=slot_is_deco[idx],
            ):
                sources.append(blk.clone())

        if len(sources) > MAX_OPS_BLOCKS_PER_CALL:
            raise ValueError(
                f"copy_paste_region exceeds maximum of {MAX_OPS_BLOCKS_PER_CALL} blocks ({len(sources)})"
            )

        if offset == (0, 0, 0):
            patch = _empty_patch(cs.index, self._total_blocks, self._next_instance_index) if want_patch else None
            return (
                {
                    "type": "copy_paste_region",
                    "label": "Copy skipped (zero offset)",
                    "placed": 0,
                    "deleted": 0,
                    "changed": 0,
                    "skipped": len(sources),
                    "copied_with_block_data": 0,
                },
                patch,
                0,
            )

        initial_slot_len = len(cs.slots)
        orig_removed: dict[int, _WorkspaceBlock] = {}
        final_added: dict[int, _WorkspaceBlock] = {}
        affected_slots: set[int] = set()
        batch_indices: set[int] = set()
        placed = 0
        deleted = 0
        skipped = 0
        copied_with_block_data = 0
        for src in sources:
            new_pos = (
                src.position[0] + offset[0],
                src.position[1] + offset[1],
                src.position[2] + offset[2],
            )
            info = get_info(src.guid)
            n_idx, dp, dd, ds = self._place_one_live(
                cs,
                info=info,
                guid=src.guid,
                block_id=src.block_id,
                pos=new_pos,
                blr=src.rotation_index,
                bci=src.color_index,
                overwrite=overwrite,
                initial_slot_len=initial_slot_len,
                protected_indices=batch_indices,
                orig_removed=orig_removed,
                final_added=final_added,
                affected_slots=affected_slots,
                state=src.state,
                block_data=src.block_data,
                string_data_entries=src.string_data_entries,
                bp1=src.bp1,
                bp2=src.bp2,
            )
            placed += dp
            deleted += dd
            skipped += ds
            if n_idx is not None:
                batch_indices.add(n_idx)
                if src.block_data is not None:
                    copied_with_block_data += 1

        label = f"Copied {placed} block{'s' if placed != 1 else ''}"
        patch: dict[str, Any] | None = None
        touched = 0
        if orig_removed or final_added:
            patch, touched = self._finalize_block_op_locked(
                cs,
                label=label,
                orig_removed=orig_removed,
                final_added=final_added,
                mutated=[],
                affected_slots=affected_slots,
                want_patch=want_patch,
            )
        elif want_patch:
            patch = _empty_patch(cs.index, self._total_blocks, self._next_instance_index)
        result: dict[str, Any] = {
            "type": "copy_paste_region",
            "label": label,
            "placed": placed,
            "deleted": deleted,
            "changed": 0,
            "skipped": skipped,
            "copied_with_block_data": copied_with_block_data,
        }
        if copied_with_block_data > 0:
            result["warning"] = (
                f"Copied {copied_with_block_data} block(s) with binary BlockData; embedded local "
                "coordinate references (e.g. ammo intakes) are preserved verbatim and may require re-linking in-game."
            )
        return (
            result,
            patch,
            touched,
        )

    def _op_move_region_locked(
        self,
        cs: _ConstructState,
        op: dict[str, Any],
        *,
        want_patch: bool,
    ) -> tuple[dict[str, Any], dict[str, Any] | None, int]:
        lo, hi = _normalize_box(
            _require_pos(op.get("min_pos"), "min_pos"),
            _require_pos(op.get("max_pos"), "max_pos"),
        )
        offset = _require_pos(op.get("offset"), "offset")
        overwrite = bool(op.get("overwrite", False))
        include_decorations = bool(op.get("include_decorations", True))

        get_info = self._get_item_info
        slot_voxels = cs.occ.slot_voxels
        slot_is_deco = cs.occ.slot_is_deco
        source_indices: list[int] = []
        for idx, blk in enumerate(cs.slots):
            if blk is None:
                continue
            if not include_decorations and slot_is_deco[idx]:
                continue
            info = get_info(blk.guid)
            item = info.item if info is not None else None
            if _block_intersects_box(
                item,
                blk.position,
                blk.rotation_index,
                lo,
                hi,
                voxels=slot_voxels[idx],
                is_deco=slot_is_deco[idx],
            ):
                source_indices.append(idx)

        if len(source_indices) > MAX_OPS_BLOCKS_PER_CALL:
            raise ValueError(
                f"move_region exceeds maximum of {MAX_OPS_BLOCKS_PER_CALL} blocks ({len(source_indices)})"
            )

        if offset == (0, 0, 0) or not source_indices:
            patch = _empty_patch(cs.index, self._total_blocks, self._next_instance_index) if want_patch else None
            label = "Move skipped (zero offset)" if offset == (0, 0, 0) else "Move skipped (no blocks in region)"
            return (
                {
                    "type": "move_region",
                    "label": label,
                    "placed": 0,
                    "deleted": 0,
                    "changed": 0,
                    "skipped": len(source_indices),
                    "moved_with_block_data": 0,
                },
                patch,
                0,
            )

        # Phase 1: validate ALL destination voxels before mutating anything.
        dx, dy, dz = offset
        source_set = set(source_indices)
        external_hits: set[int] = set()
        first_conflict_coord: tuple[int, int, int] | None = None
        solid_occ = cs.occ.solid_occ
        deco_occ = cs.occ.deco_occ
        for idx in source_indices:
            occ_table = deco_occ if slot_is_deco[idx] else solid_occ
            voxels = slot_voxels[idx]
            if not voxels:
                blk = cs.slots[idx]
                assert blk is not None
                voxels = (blk.position,)
            for vx, vy, vz in voxels:
                dest_vx = (vx + dx, vy + dy, vz + dz)
                cur = occ_table.get(dest_vx)
                if cur is None:
                    continue
                if isinstance(cur, set):
                    ext = cur - source_set
                    if ext:
                        if first_conflict_coord is None:
                            first_conflict_coord = dest_vx
                        external_hits.update(ext)
                elif cur not in source_set:
                    if first_conflict_coord is None:
                        first_conflict_coord = dest_vx
                    external_hits.add(cur)

        if external_hits and not overwrite:
            raise ValueError(
                f"move_region destination collides with {len(external_hits)} existing block(s) "
                f"(first at {list(first_conflict_coord) if first_conflict_coord is not None else 'unknown'}); "
                "set overwrite=true to replace them."
            )

        # Phase 2: atomic in-place mutation preserving orig_index, BlockData, StringData, BP1/BP2, state.
        orig_removed: dict[int, _WorkspaceBlock] = {}
        affected_slots: set[int] = set()
        if overwrite and external_hits:
            for hit_idx in sorted(external_hits):
                hit_blk = cs.slots[hit_idx]
                if hit_blk is None:
                    continue
                hit_info = get_info(hit_blk.guid)
                orig_removed[hit_idx] = hit_blk.clone()
                cs.occ.remove_block(hit_idx, collect_neighbors=affected_slots)
                self._agg_remove(cs, hit_blk, hit_info)
                cs.slots[hit_idx] = None

        snapshots: list[tuple[int, _BlockMutState, _ItemCacheEntry | None]] = []
        for idx in source_indices:
            blk = cs.slots[idx]
            assert blk is not None
            info = get_info(blk.guid)
            snapshots.append((idx, blk.mut_state(), info))
            cs.occ.remove_block(idx, collect_neighbors=affected_slots)
            self._agg_remove(cs, blk, info)

        mutated: list[tuple[int, _BlockMutState, _BlockMutState]] = []
        moved_with_block_data = 0
        for idx, before, info in snapshots:
            blk = cs.slots[idx]
            assert blk is not None
            blk.position = (before.position[0] + dx, before.position[1] + dy, before.position[2] + dz)
            cs.occ.add_block(idx, blk.position, blk.rotation_index, info, collect_neighbors=affected_slots)
            self._agg_add(cs, blk, info)
            mutated.append((idx, before, blk.mut_state()))
            if blk.block_data is not None:
                moved_with_block_data += 1

        label = f"Moved {len(source_indices)} block{'s' if len(source_indices) != 1 else ''}"
        patch, touched = self._finalize_block_op_locked(
            cs,
            label=label,
            orig_removed=orig_removed,
            final_added={},
            mutated=mutated,
            affected_slots=affected_slots,
            want_patch=want_patch,
        )
        result = {
            "type": "move_region",
            "label": label,
            "placed": 0,
            "deleted": len(orig_removed),
            "changed": len(source_indices),
            "skipped": 0,
            "moved_with_block_data": moved_with_block_data,
        }
        if moved_with_block_data > 0:
            result["warning"] = (
                f"Moved {moved_with_block_data} block(s) with binary BlockData; embedded local "
                "coordinate references (e.g. ammo intakes) are preserved verbatim and may require re-linking in-game."
            )
        return result, patch, touched

    def _op_mirror_region_locked(
        self,
        cs: _ConstructState,
        op: dict[str, Any],
        *,
        want_patch: bool,
    ) -> tuple[dict[str, Any], dict[str, Any] | None, int]:
        lo, hi = _normalize_box(
            _require_pos(op.get("min_pos"), "min_pos"),
            _require_pos(op.get("max_pos"), "max_pos"),
        )
        axis = _require_axis(op.get("axis", "x"), "axis")
        plane = _require_half_int_plane(op.get("plane", 0.0), "plane")
        overwrite = bool(op.get("overwrite", False))
        mirror = MirrorConfig(enabled=True, axis=axis, plane=plane)

        get_info = self._get_item_info
        slot_voxels = cs.occ.slot_voxels
        slot_is_deco = cs.occ.slot_is_deco
        sources: list[tuple[int, _WorkspaceBlock]] = []
        for idx, blk in enumerate(cs.slots):
            if blk is None:
                continue
            info = get_info(blk.guid)
            item = info.item if info is not None else None
            if _block_intersects_box(
                item,
                blk.position,
                blk.rotation_index,
                lo,
                hi,
                voxels=slot_voxels[idx],
                is_deco=slot_is_deco[idx],
            ):
                sources.append((idx, blk.clone()))

        if len(sources) > MAX_OPS_BLOCKS_PER_CALL:
            raise ValueError(
                f"mirror_region exceeds maximum of {MAX_OPS_BLOCKS_PER_CALL} blocks ({len(sources)})"
            )

        initial_slot_len = len(cs.slots)
        orig_removed: dict[int, _WorkspaceBlock] = {}
        final_added: dict[int, _WorkspaceBlock] = {}
        affected_slots: set[int] = set()
        batch_indices: set[int] = set()
        placed = 0
        deleted = 0
        skipped = 0
        for src_idx, src in sources:
            m_guid_str, m_pos, m_blr = compute_mirrored_placement(
                self.catalog,
                src.guid or "",
                src.position,
                src.rotation_index,
                mirror,
            )
            m_guid: str | None = m_guid_str if src.guid is not None else None
            if m_guid == src.guid and m_pos == src.position and m_blr == src.rotation_index:
                continue
            m_info = get_info(m_guid)
            m_is_deco, m_voxels = cs.occ.voxels_for(m_info, m_pos, m_blr)
            src_voxels = slot_voxels[src_idx]
            if m_is_deco == slot_is_deco[src_idx] and src_voxels is not None and (set(m_voxels) & set(src_voxels)):
                continue
            n_idx, dp, dd, ds = self._place_one_live(
                cs,
                info=m_info,
                guid=m_guid,
                block_id=src.block_id if m_guid == src.guid else None,
                pos=m_pos,
                blr=m_blr,
                bci=src.color_index,
                overwrite=overwrite,
                initial_slot_len=initial_slot_len,
                protected_indices=batch_indices | {src_idx},
                orig_removed=orig_removed,
                final_added=final_added,
                affected_slots=affected_slots,
                state=src.state,
                block_data=src.block_data,
                string_data_entries=src.string_data_entries,
                bp1=src.bp1,
                bp2=src.bp2,
            )
            placed += dp
            deleted += dd
            skipped += ds
            if n_idx is not None:
                batch_indices.add(n_idx)

        label = f"Mirrored {placed} block{'s' if placed != 1 else ''}"
        patch: dict[str, Any] | None = None
        touched = 0
        if orig_removed or final_added:
            patch, touched = self._finalize_block_op_locked(
                cs,
                label=label,
                orig_removed=orig_removed,
                final_added=final_added,
                mutated=[],
                affected_slots=affected_slots,
                want_patch=want_patch,
            )
        elif want_patch:
            patch = _empty_patch(cs.index, self._total_blocks, self._next_instance_index)
        return (
            {
                "type": "mirror_region",
                "label": label,
                "placed": placed,
                "deleted": deleted,
                "changed": 0,
                "skipped": skipped,
            },
            patch,
            touched,
        )

    def _apply_delta_locked(
        self,
        delta: _UndoDelta,
        *,
        reverse: bool,
        want_patch: bool,
    ) -> tuple[dict[str, Any] | None, int]:
        has_tree_changes = (
            delta.inserted_constructs is not None or delta.removed_constructs is not None
        )
        if delta.construct_index is None and not has_tree_changes:
            self.name = delta.prev_name if reverse else (delta.new_name or self.name)  # type: ignore[assignment]
            self._bump_revision_locked()
            if self._incremental_diff is not None or self._incremental_lint is not None:
                self._notify_incremental_trackers_locked(
                    None,
                    [],
                    [],
                    [],
                    name_changed=True,
                )
            patch = _empty_patch(0, self._total_blocks, self._next_instance_index) if want_patch else None
            self._last_patch_revision = self.revision if patch is not None else -1
            self._last_patch = patch
            return patch, 0

        # Order construct tree mutations around block mutations so target construct indices stay exact.
        if reverse and delta.inserted_constructs is not None:
            ins_at, ins_sub = delta.inserted_constructs
            self._remove_constructs_locked(ins_at, len(ins_sub))
        elif (not reverse) and delta.removed_constructs is not None:
            rem_at, rem_sub = delta.removed_constructs
            self._remove_constructs_locked(rem_at, len(rem_sub))

        has_block_changes = (
            delta.construct_index is not None
            and bool(delta.removed or delta.added or delta.mutated)
        )
        has_trackers = (
            not has_tree_changes
            and (self._incremental_diff is not None or self._incremental_lint is not None)
        )

        removed_insts: list[int] = []
        removed_snaps: list[tuple[int, BlockSnap]] = []
        restored_blocks: list[_WorkspaceBlock] = []
        updated_blocks: list[_WorkspaceBlock] = []
        mut_snaps: list[tuple[int, BlockSnap, BlockSnap]] = []
        occ_changes: dict[int, int] = {}

        if has_block_changes:
            assert delta.construct_index is not None
            cs = self._constructs[delta.construct_index]
            get_info = self._get_item_info
            affected_slots: set[int] = set()

            to_tombstone = delta.added if reverse else delta.removed
            to_restore = delta.removed if reverse else delta.added

            for blk in to_tombstone:
                slot_idx = blk.block_index
                live_blk = cs.slots[slot_idx]
                if live_blk is None:
                    continue
                if has_trackers:
                    removed_snaps.append((slot_idx, self._block_snap(live_blk)))
                info = get_info(live_blk.guid)
                cs.occ.remove_block(slot_idx, collect_neighbors=affected_slots)
                self._agg_remove(cs, live_blk, info)
                cs.slots[slot_idx] = None
                removed_insts.append(live_blk.instance_index)

            def _apply_mutated() -> list[_WorkspaceBlock]:
                updated_local: list[_WorkspaceBlock] = []
                # Remove all geometry-changing mutated slots first so overlapping moves never collide transiently.
                staged: list[tuple[int, _WorkspaceBlock, _BlockMutState, _ItemCacheEntry | None]] = []
                for slot_idx, before, after in delta.mutated:
                    blk = cs.slots[slot_idx]
                    if blk is None:
                        continue
                    old_snap = self._block_snap(blk) if has_trackers else None
                    target_state = before if reverse else after
                    geom_changed = (
                        blk.guid != target_state.guid
                        or blk.position != target_state.position
                        or blk.rotation_index != target_state.rotation_index
                    )
                    if geom_changed:
                        old_info = get_info(blk.guid)
                        new_info = get_info(target_state.guid)
                        self._agg_remove(cs, blk, old_info)
                        cs.occ.remove_block(slot_idx, collect_neighbors=affected_slots)
                        staged.append((slot_idx, blk, target_state, new_info))
                        if old_snap is not None:
                            mut_snaps.append((
                                slot_idx,
                                old_snap,
                                self._mut_state_snap(slot_idx, target_state, blk.orig_index),
                            ))
                    else:
                        blk.color_index = target_state.color_index
                        updated_local.append(blk)
                        if old_snap is not None:
                            mut_snaps.append((slot_idx, old_snap, self._block_snap(blk)))
                for slot_idx, blk, target_state, new_info in staged:
                    blk.guid = target_state.guid
                    blk.block_id = target_state.block_id
                    blk.position = target_state.position
                    blk.rotation_index = target_state.rotation_index
                    blk.color_index = target_state.color_index
                    cs.occ.add_block(slot_idx, blk.position, blk.rotation_index, new_info, collect_neighbors=affected_slots)
                    self._agg_add(cs, blk, new_info)
                    updated_local.append(blk)
                return updated_local

            def _apply_restore() -> list[_WorkspaceBlock]:
                restored_local: list[_WorkspaceBlock] = []
                for snap in to_restore:
                    slot_idx = snap.block_index
                    if slot_idx >= len(cs.slots):
                        cs.slots.extend([None] * (slot_idx + 1 - len(cs.slots)))
                    restored = snap.clone()
                    restored.construct_index = cs.index
                    info = get_info(restored.guid)
                    cs.slots[slot_idx] = restored
                    cs.occ.add_block(slot_idx, restored.position, restored.rotation_index, info, collect_neighbors=affected_slots)
                    self._agg_add(cs, restored, info)
                    restored_local.append(restored)
                return restored_local

            # On undo (reverse=True), vacate moved slots BEFORE restoring overwritten external blocks
            # so destination voxels never transiently overlap in cs.occ.
            if reverse:
                updated_blocks = _apply_mutated()
                restored_blocks = _apply_restore()
            else:
                restored_blocks = _apply_restore()
                updated_blocks = _apply_mutated()

            occ_changes = cs.occ.recompute_occlusion_for_slots(affected_slots, cs.slots)
            if delta.is_block_edit:
                cs.subsystems_cache = None
                if reverse:
                    cs.edit_count = max(0, cs.edit_count - 1)
                else:
                    cs.edit_count += 1

        if (not reverse) and delta.inserted_constructs is not None:
            ins_at, ins_sub = delta.inserted_constructs
            self._insert_constructs_locked(ins_at, ins_sub)
        elif reverse and delta.removed_constructs is not None:
            rem_at, rem_sub = delta.removed_constructs
            self._insert_constructs_locked(rem_at, rem_sub)

        if delta.is_block_edit:
            if reverse:
                self._block_edit_count = max(0, self._block_edit_count - 1)
            else:
                self._block_edit_count += 1

        self._bump_revision_locked()

        if has_tree_changes:
            self._on_construct_tree_changed_locked()
            return None, 0

        if has_trackers and delta.construct_index is not None:
            added_snaps = [(b.block_index, self._block_snap(b)) for b in restored_blocks]
            self._notify_incremental_trackers_locked(
                delta.construct_index,
                removed_snaps,
                added_snaps,
                mut_snaps,
                name_changed=False,
            )

        touched = len(removed_insts) + len(restored_blocks) + len(updated_blocks)
        if want_patch and delta.construct_index is not None and touched <= MAX_DELTA_PATCH_BLOCKS:
            patch = self._build_delta_patch_locked(
                construct_index=delta.construct_index,
                removed_insts=removed_insts,
                added_blocks=restored_blocks,
                updated_blocks=updated_blocks,
                occlusion_changes=occ_changes,
            )
            self._last_patch_revision = self.revision
            self._last_patch = patch
            return patch, touched
        self._last_patch_revision = -1
        self._last_patch = None
        return None, touched

    def place_prefab(
        self,
        prefab_raw: dict[str, Any],
        *,
        construct_index: int = 0,
        position: tuple[int, int, int] | list[int] = (0, 0, 0),
        yaw: int | None = None,
        rotation_index: int | None = None,
        mirror_x: bool = False,
        mode: str = "auto",
        collision_mode: str = "error",
        preserve_block_data: bool = True,
        prefab_name: str | None = None,
        source_kind: str = "prefab",
        include_instances: bool = True,
        response_mode: str = "delta",
    ) -> dict[str, Any]:
        """Atomically stamp a prefab or attach a subobject subtree in a single undo step."""
        want_patch = response_mode == "delta"
        with self._lock:
            try:
                cs = self._get_construct(construct_index)
            except ValueError as exc:
                raise PrefabStampError(str(exc)) from exc

            existing_pids = [c.persistent_index for c in self._constructs]
            root_col = self.original_raw.get("Blueprint", {}).get("COL")
            host_root_col = list(root_col) if isinstance(root_col, list) else None

            plan = prepare_prefab_placement(
                prefab_raw,
                catalog=self.catalog,
                existing_persistent_indices=existing_pids,
                host_root_col=host_root_col,
                position=position,
                yaw=yaw,
                rotation_index=rotation_index,
                mirror_x=mirror_x,
                mode=mode,
                collision_mode=collision_mode,
                preserve_block_data=preserve_block_data,
                prefab_name=prefab_name,
                source_kind=source_kind,
                max_blocks=MAX_OPS_BLOCKS_PER_CALL,
                target_occ=cs.occ,
                get_item_info=self._get_item_info,
            )

            # Phase 1b: Pre-build and validate all attached SC _ConstructState objects BEFORE
            # Phase 2a/2b mutate cs.slots / cs.occ / aggregates so any failure leaves workspace untouched.
            insert_at = self._subtree_end_index_locked(cs.index)
            attached_constructs: list[_ConstructState] = []
            if plan.attached_scs:
                saved_next_inst = self._next_instance_index
                saved_next_item_id = self._next_item_id
                saved_guid_to_id = dict(self._guid_to_id)
                saved_known_meshes = set(self._known_mesh_guids)
                try:
                    attached_constructs = self._build_attached_construct_states_locked(
                        cs,
                        insert_at,
                        plan.attached_scs,
                    )
                except PrefabStampError:
                    self._next_instance_index = saved_next_inst
                    self._next_item_id = saved_next_item_id
                    self._guid_to_id = saved_guid_to_id
                    self._known_mesh_guids = saved_known_meshes
                    raise
                except (ValueError, TypeError, OverflowError) as exc:
                    self._next_instance_index = saved_next_inst
                    self._next_item_id = saved_next_item_id
                    self._guid_to_id = saved_guid_to_id
                    self._known_mesh_guids = saved_known_meshes
                    raise PrefabStampError(str(exc)) from exc

            orig_removed: dict[int, _WorkspaceBlock] = {}
            final_added: dict[int, _WorkspaceBlock] = {}
            affected_slots: set[int] = set()
            get_info = self._get_item_info
            unmapped_stamp_ids: dict[int, int] = {}

            # Phase 2a: Delete colliding host blocks when collision_mode == "overwrite".
            for del_slot in plan.overwrite_delete_slots:
                hit_blk = cs.slots[del_slot]
                if hit_blk is None:
                    continue
                hit_info = get_info(hit_blk.guid)
                orig_removed[del_slot] = hit_blk.clone()
                cs.occ.remove_block(del_slot, collect_neighbors=affected_slots)
                self._agg_remove(cs, hit_blk, hit_info)
                cs.slots[del_slot] = None

            # Phase 2b: Place all stamped root blocks.
            for pb in plan.stamp_blocks:
                info = get_info(pb.guid)
                if pb.guid is not None:
                    resolved_bid = self._resolve_block_id(pb.guid)
                else:
                    resolved_bid = unmapped_stamp_ids.get(pb.raw_block_id)
                    if resolved_bid is None:
                        resolved_bid = self._allocate_unmapped_block_id()
                        unmapped_stamp_ids[pb.raw_block_id] = resolved_bid

                slot_idx = len(cs.slots)
                inst_idx = self._next_instance_index
                self._next_instance_index += 1
                new_blk = _WorkspaceBlock(
                    instance_index=inst_idx,
                    construct_index=cs.index,
                    block_index=slot_idx,
                    block_id=resolved_bid,
                    guid=pb.guid,
                    position=pb.position,
                    rotation_index=pb.rotation_index,
                    color_index=pb.color_index,
                    state=pb.state,
                    block_data=pb.block_data,
                    string_data_entries=list(pb.string_data_entries) if pb.string_data_entries is not None else None,
                    bp1=pb.bp1,
                    bp2=pb.bp2,
                    orig_index=None,
                    occluded=0,
                )
                cs.slots.append(new_blk)
                cs.occ.add_block(slot_idx, pb.position, pb.rotation_index, info, collect_neighbors=affected_slots)
                self._agg_add(cs, new_blk, info)
                final_added[slot_idx] = new_blk

            occ_changes = (
                cs.occ.recompute_occlusion_for_slots(affected_slots, cs.slots)
                if affected_slots
                else {}
            )

            # Phase 2c: Insert pre-validated attached SC subtrees (if any).
            if attached_constructs:
                self._insert_constructs_locked(insert_at, attached_constructs)

            stamped_count = len(final_added)
            deleted_count = len(orig_removed)
            attached_sc_blocks = sum(sc.live_count for sc in attached_constructs)
            total_placed = stamped_count + attached_sc_blocks

            if attached_constructs and stamped_count:
                label = (
                    f"Placed prefab '{plan.resolved_name}' "
                    f"({stamped_count} blocks + {len(attached_constructs)} sub-constructs)"
                )
            elif attached_constructs:
                label = (
                    f"Attached sub-construct '{plan.resolved_name}' "
                    f"({len(attached_constructs)} SC{'s' if len(attached_constructs) != 1 else ''}, "
                    f"{attached_sc_blocks} block{'s' if attached_sc_blocks != 1 else ''})"
                )
            else:
                label = (
                    f"Stamped prefab '{plan.resolved_name}' "
                    f"({stamped_count} block{'s' if stamped_count != 1 else ''})"
                )

            patch: dict[str, Any] | None = None
            touched = 0
            mutated_anything = bool(orig_removed or final_added or attached_constructs)
            if mutated_anything:
                removed_list = list(orig_removed.values())
                added_list = [blk.clone() for blk in final_added.values()]
                touched = len(removed_list) + len(added_list)

                delta = _UndoDelta(
                    label=label,
                    construct_index=cs.index,
                    prev_name=None,
                    new_name=None,
                    removed=removed_list,
                    added=added_list,
                    mutated=[],
                    is_block_edit=True,
                    inserted_constructs=(insert_at, attached_constructs) if attached_constructs else None,
                    removed_constructs=None,
                )
                if orig_removed or final_added:
                    cs.edit_count += 1
                    cs.subsystems_cache = None
                self._block_edit_count += 1
                self._push_undo(delta)

                if attached_constructs:
                    self._on_construct_tree_changed_locked()
                    patch = None
                else:
                    if self._incremental_diff is not None or self._incremental_lint is not None:
                        rem_snaps = [(b.block_index, self._block_snap(b)) for b in removed_list]
                        add_snaps = [(b.block_index, self._block_snap(b)) for b in added_list]
                        self._notify_incremental_trackers_locked(
                            cs.index,
                            rem_snaps,
                            add_snaps,
                            [],
                            name_changed=False,
                        )
                    if want_patch and touched <= MAX_DELTA_PATCH_BLOCKS:
                        patch = self._build_delta_patch_locked(
                            construct_index=cs.index,
                            removed_insts=[b.instance_index for b in removed_list],
                            added_blocks=list(final_added.values()),
                            updated_blocks=[],
                            occlusion_changes=occ_changes,
                        )
                        self._last_patch_revision = self.revision
                        self._last_patch = patch
                    else:
                        self._last_patch_revision = -1
                        self._last_patch = None
            elif want_patch:
                patch = _empty_patch(cs.index, self._total_blocks, self._next_instance_index)

            last_op: dict[str, Any] = {
                "type": "place_prefab",
                "label": label,
                "mode": plan.resolved_mode,
                "prefab_name": plan.resolved_name,
                "placed": total_placed,
                "stamped_blocks": stamped_count,
                "deleted": deleted_count,
                "changed": 0,
                "skipped": plan.skipped_count,
                "attached_subconstructs": len(attached_constructs),
                "attached_subconstruct_blocks": attached_sc_blocks,
                "attached_construct_indices": [sc.index for sc in attached_constructs],
                "block_data_preserved": plan.block_data_preserved_count,
                "block_data_preserved_count": plan.block_data_preserved_count,
                "block_data_warning_count": plan.block_data_warning_count,
                "warning": plan.warning,
            }
            return self._format_response_locked(
                include_instances=include_instances,
                response_mode=response_mode,
                last_op=last_op,
                patch=patch,
                touched_count=touched,
            )

    def apply_atomic_block_ops(
        self,
        construct_index: int,
        *,
        op_type: str,
        label: str,
        delete_slot_indices: Sequence[int] = (),
        place_blocks: Sequence[dict[str, Any]] = (),
        warning: str | None = None,
        include_instances: bool = True,
        response_mode: str = "delta",
        max_blocks: int | None = MAX_OPS_BLOCKS_PER_CALL,
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        """Validate and apply deletions + placements on one construct in a single atomic undo step."""
        if not isinstance(op_type, str) or not op_type.strip():
            raise ValueError("op_type must be a non-empty string")
        if not isinstance(label, str) or not label.strip():
            raise ValueError("label must be a non-empty string")
        if warning is not None and not isinstance(warning, str):
            raise ValueError("warning must be a string or None")
        if isinstance(delete_slot_indices, (str, bytes)) or not isinstance(delete_slot_indices, Sequence):
            raise ValueError("delete_slot_indices must be a sequence of integers")
        if isinstance(place_blocks, (str, bytes, dict)) or not isinstance(place_blocks, Sequence):
            raise ValueError("place_blocks must be a sequence of block dicts")

        cap: int | None = None
        if max_blocks is not None:
            cap = _require_int(max_blocks, "max_blocks")
            if cap < 0:
                raise ValueError("max_blocks must be non-negative")
            # Enforce size caps BEFORE looping/allocating.
            if len(delete_slot_indices) > cap:
                raise ValueError(
                    f"delete_slot_indices exceeds maximum of {cap} blocks ({len(delete_slot_indices)})"
                )
            if len(place_blocks) > cap:
                raise ValueError(
                    f"place_blocks exceeds maximum of {cap} blocks ({len(place_blocks)})"
                )

        exp_rev: int | None = None
        if expected_revision is not None:
            exp_rev = _require_int(expected_revision, "expected_revision")

        want_patch = response_mode == "delta"
        with self._lock:
            if exp_rev is not None and self.revision != exp_rev:
                raise WorkspaceRevisionConflictError(
                    f"Workspace revision conflict: expected revision {exp_rev}, current revision is {self.revision}"
                )
            cs = self._get_construct(construct_index)
            slot_len = len(cs.slots)

            # Phase 1a: Validate and deduplicate delete_slot_indices (every slot must be live non-None).
            unique_deletes: list[int] = []
            seen_deletes: set[int] = set()
            for idx, raw_slot in enumerate(delete_slot_indices):
                s_idx = _require_int(raw_slot, f"delete_slot_indices[{idx}]")
                if s_idx < 0 or s_idx >= slot_len:
                    raise ValueError(f"delete_slot_indices[{idx}] out of range: {s_idx}")
                if cs.slots[s_idx] is None:
                    raise ValueError(f"delete_slot_indices[{idx}] refers to empty/deleted slot: {s_idx}")
                if s_idx not in seen_deletes:
                    seen_deletes.add(s_idx)
                    unique_deletes.append(s_idx)

            # Phase 1b: Validate all place_blocks and check collisions against surviving blocks & each other.
            get_info = self._get_item_info
            validated_places: list[
                tuple[
                    str,
                    _ItemCacheEntry,
                    tuple[int, int, int],
                    int,
                    int,
                    str,
                    bytes | None,
                    list[str] | None,
                    str | None,
                    str | None,
                ]
            ] = []
            batch_solid_voxels: set[tuple[int, int, int]] = set()
            batch_deco_voxels: set[tuple[int, int, int]] = set()

            for idx, spec in enumerate(place_blocks):
                if not isinstance(spec, dict):
                    raise ValueError(f"place_blocks[{idx}] must be an object")
                guid = spec.get("guid")
                if not isinstance(guid, str) or not guid.strip():
                    raise ValueError(f"place_blocks[{idx}].guid must be a non-empty string")
                guid = guid.strip()
                info = get_info(guid)
                if info is None:
                    raise ValueError(f"Unknown block guid: {guid}")
                pos = _require_pos(spec.get("position"), f"place_blocks[{idx}].position")
                blr = _require_blr(spec.get("rotation_index", 0), f"place_blocks[{idx}].rotation_index")
                bci = _require_color_index(spec.get("color_index", 0), f"place_blocks[{idx}].color_index")

                raw_state = spec.get("state", "0")
                state_str = str(raw_state)[0] if (raw_state is not None and str(raw_state)) else "0"
                raw_bd = spec.get("block_data")
                if raw_bd is not None:
                    if not isinstance(raw_bd, (bytes, bytearray, memoryview)):
                        raise ValueError(
                            f"place_blocks[{idx}].block_data must be bytes-like, got {type(raw_bd).__name__}"
                        )
                    bd_bytes: bytes | None = bytes(raw_bd)
                else:
                    bd_bytes = None
                raw_sd = spec.get("string_data_entries")
                if raw_sd is not None:
                    if isinstance(raw_sd, (str, bytes, bytearray)) or not isinstance(raw_sd, Sequence):
                        raise ValueError(f"place_blocks[{idx}].string_data_entries must be a sequence")
                    sd_list: list[str] | None = [str(s) for s in raw_sd]
                else:
                    sd_list = None
                bp1_val = spec.get("bp1")
                bp2_val = spec.get("bp2")

                is_deco, voxels = cs.occ.voxels_for(info, pos, blr)
                surviving_hits = cs.occ.collisions(info, pos, blr) - seen_deletes
                if surviving_hits:
                    raise ValueError(
                        f"place_blocks[{idx}] at {list(pos)} collides with surviving block(s) {sorted(surviving_hits)[:5]}"
                    )
                batch_set = batch_deco_voxels if is_deco else batch_solid_voxels
                for vx in voxels:
                    if vx in batch_set:
                        raise ValueError(
                            f"place_blocks[{idx}] at {list(pos)} collides with another placed block at {list(vx)}"
                        )
                batch_set.update(voxels)
                validated_places.append((guid, info, pos, blr, bci, state_str, bd_bytes, sd_list, bp1_val, bp2_val))

            # Phase 2: Atomic mutation in one _UndoDelta.
            orig_removed: dict[int, _WorkspaceBlock] = {}
            final_added: dict[int, _WorkspaceBlock] = {}
            affected_slots: set[int] = set()

            for s_idx in unique_deletes:
                blk = cs.slots[s_idx]
                assert blk is not None
                info = get_info(blk.guid)
                orig_removed[s_idx] = blk.clone()
                cs.occ.remove_block(s_idx, collect_neighbors=affected_slots)
                self._agg_remove(cs, blk, info)
                cs.slots[s_idx] = None

            for guid, info, pos, blr, bci, state_str, bd_bytes, sd_list, bp1_val, bp2_val in validated_places:
                slot_idx = len(cs.slots)
                inst_idx = self._next_instance_index
                self._next_instance_index += 1
                resolved_bid = self._resolve_block_id(guid)
                new_blk = _WorkspaceBlock(
                    instance_index=inst_idx,
                    construct_index=cs.index,
                    block_index=slot_idx,
                    block_id=resolved_bid,
                    guid=guid,
                    position=pos,
                    rotation_index=blr,
                    color_index=bci,
                    state=state_str,
                    block_data=bd_bytes,
                    string_data_entries=sd_list,
                    bp1=bp1_val,
                    bp2=bp2_val,
                    orig_index=None,
                    occluded=0,
                )
                cs.slots.append(new_blk)
                cs.occ.add_block(slot_idx, pos, blr, info, collect_neighbors=affected_slots)
                self._agg_add(cs, new_blk, info)
                final_added[slot_idx] = new_blk

            patch: dict[str, Any] | None = None
            touched = 0
            if orig_removed or final_added:
                patch, touched = self._finalize_block_op_locked(
                    cs,
                    label=label.strip(),
                    orig_removed=orig_removed,
                    final_added=final_added,
                    mutated=[],
                    affected_slots=affected_slots,
                    want_patch=want_patch,
                )
            elif want_patch:
                patch = _empty_patch(cs.index, self._total_blocks, self._next_instance_index)

            last_op: dict[str, Any] = {
                "type": op_type.strip(),
                "label": label.strip(),
                "placed": len(final_added),
                "deleted": len(orig_removed),
                "changed": 0,
                "skipped": 0,
            }
            if warning is not None:
                last_op["warning"] = warning
            return self._format_response_locked(
                include_instances=include_instances,
                response_mode=response_mode,
                last_op=last_op,
                patch=patch,
                touched_count=touched,
            )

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
            delta = self.undo_stack.pop()
            self.redo_stack.append(delta)
            self._apply_delta_locked(delta, reverse=True, want_patch=False)
            return {
                "type": "undo",
                "label": f"Undid: {delta.label}",
                "placed": 0,
                "deleted": 0,
                "changed": 0,
                "skipped": 0,
            }

    def undo_response(
        self,
        *,
        include_instances: bool = True,
        response_mode: str = "full",
    ) -> dict[str, Any]:
        """Atomically undo the last operation and build full or delta response under one lock."""
        want_patch = response_mode == "delta"
        with self._lock:
            if not self.undo_stack:
                last_op = {
                    "type": "undo",
                    "label": "Nothing to undo",
                    "placed": 0,
                    "deleted": 0,
                    "changed": 0,
                    "skipped": 0,
                }
                patch = _empty_patch(0, self._total_blocks, self._next_instance_index) if want_patch else None
                return self._format_response_locked(
                    include_instances=include_instances,
                    response_mode=response_mode,
                    last_op=last_op,
                    patch=patch,
                    touched_count=0,
                )
            delta = self.undo_stack.pop()
            self.redo_stack.append(delta)
            patch, touched = self._apply_delta_locked(delta, reverse=True, want_patch=want_patch)
            last_op = {
                "type": "undo",
                "label": f"Undid: {delta.label}",
                "placed": 0,
                "deleted": 0,
                "changed": 0,
                "skipped": 0,
            }
            return self._format_response_locked(
                include_instances=include_instances,
                response_mode=response_mode,
                last_op=last_op,
                patch=patch,
                touched_count=touched,
            )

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
            delta = self.redo_stack.pop()
            self.undo_stack.append(delta)
            self._apply_delta_locked(delta, reverse=False, want_patch=False)
            return {
                "type": "redo",
                "label": f"Redid: {delta.label}",
                "placed": 0,
                "deleted": 0,
                "changed": 0,
                "skipped": 0,
            }

    def redo_response(
        self,
        *,
        include_instances: bool = True,
        response_mode: str = "full",
    ) -> dict[str, Any]:
        """Atomically redo the last undone operation and build full or delta response under one lock."""
        want_patch = response_mode == "delta"
        with self._lock:
            if not self.redo_stack:
                last_op = {
                    "type": "redo",
                    "label": "Nothing to redo",
                    "placed": 0,
                    "deleted": 0,
                    "changed": 0,
                    "skipped": 0,
                }
                patch = _empty_patch(0, self._total_blocks, self._next_instance_index) if want_patch else None
                return self._format_response_locked(
                    include_instances=include_instances,
                    response_mode=response_mode,
                    last_op=last_op,
                    patch=patch,
                    touched_count=0,
                )
            delta = self.redo_stack.pop()
            self.undo_stack.append(delta)
            patch, touched = self._apply_delta_locked(delta, reverse=False, want_patch=want_patch)
            last_op = {
                "type": "redo",
                "label": f"Redid: {delta.label}",
                "placed": 0,
                "deleted": 0,
                "changed": 0,
                "skipped": 0,
            }
            return self._format_response_locked(
                include_instances=include_instances,
                response_mode=response_mode,
                last_op=last_op,
                patch=patch,
                touched_count=touched,
            )

    def build_scene(self, *, include_instances: bool = True) -> dict[str, Any]:
        """Build the current scene dict directly from live workspace slots (no raw re-parse)."""
        with self._lock:
            return self._build_scene_locked(include_instances=include_instances)

    def to_response(
        self,
        *,
        include_instances: bool = True,
        last_op: dict[str, Any] | None = None,
        response_mode: str = "full",
        patch: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Serialize workspace state into the Tier 4 `EditorWorkspaceResponse` dict."""
        with self._lock:
            resolved_patch = patch
            if response_mode == "delta" and resolved_patch is None and self._last_patch_revision == self.revision:
                resolved_patch = self._last_patch
            touched = 0
            if resolved_patch is not None:
                touched = (
                    len(resolved_patch["removed_instance_indices"])
                    + len(resolved_patch["added"]["instance_indices"])
                    + len(resolved_patch["updated"]["instance_indices"])
                )
            return self._format_response_locked(
                include_instances=include_instances,
                response_mode=response_mode,
                last_op=last_op,
                patch=resolved_patch,
                touched_count=touched,
            )

    @property
    def last_diff_stats(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._incremental_diff.last_diff_stats) if self._incremental_diff is not None else {}

    @property
    def last_lint_stats(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._incremental_lint.last_lint_stats) if self._incremental_lint is not None else {}

    def diff_against_original(self, *, align_origin: bool = False) -> LoadedDiff:
        """Compute a Tier 2 diff from the original snapshot to the current workspace state.

        When `align_origin=False` and live `SCs` topology matches baseline, uses the
        persistent incremental diff engine without re-materializing or re-parsing JSON.
        When `SCs` topology diverges from baseline, delegates to `diff_blueprints` for
        exact construct-level parity (`added_in_target` / `removed_from_base` / `mount_shift`).
        """
        with self._lock:
            if not align_origin and not self._construct_tree_modified:
                if self._incremental_diff is None:
                    self._incremental_diff = IncrementalWorkspaceDiff(self)
                return self._incremental_diff.compute_diff()
            orig = self.original_loaded
            cur = self._get_current_loaded_locked()
            cat = self.catalog
        return diff_blueprints(orig, cur, cat, align_origin=align_origin)

    def lint_current(self, options: LintOptions | None = None) -> LoadedLint:
        """Run the Tier 3 vulnerability linter incrementally against the current workspace state."""
        with self._lock:
            if self._incremental_lint is None:
                self._incremental_lint = IncrementalWorkspaceLint(self)
            return self._incremental_lint.compute_lint(options)

    def export_bytes(self) -> bytes:
        """Serialize the current blueprint JSON into UTF-8 bytes."""
        with self._lock:
            raw = self._materialize_raw_locked()
            return serialize_blueprint_json(raw)
