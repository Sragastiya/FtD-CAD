"""Incremental Tier 2 workspace diff engine with exact `diff_blueprints` parity."""

from __future__ import annotations

import hashlib
import math
from array import array
from collections import defaultdict, deque
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, overload

from .blueprint import (
    BlockRecord,
    ConstructBlockList,
    IDENTITY_POS,
    IDENTITY_ROT,
    UNMAPPED_CATEGORY,
    UNMAPPED_CATEGORY_COLOR,
    UNMAPPED_LOD_COLOR,
    armour_color_for,
)
from .catalog import DEFAULT_ATTACH, DEFAULT_FLAGS
from .diff import (
    DIFF_COLORS,
    MAX_ITEM_DELTAS,
    STATUS_ADDED,
    STATUS_MODIFIED,
    STATUS_NAMES,
    STATUS_REMOVED,
    STATUS_UNCHANGED,
    DiffBlockDetail,
    LoadedDiff,
    _compute_world_transforms,
    _round4,
)
from .rotations import BLR_MATRICES, BLR_QUATERNIONS, Quat, Vec3, quat_mul, quat_rotate

if TYPE_CHECKING:
    from .editor import BlueprintWorkspace, _ConstructState, _ItemCacheEntry, _WorkspaceBlock

# (slot_idx, block_id, guid, position, rotation_index, color_index, orig_index)
BlockSnap = tuple[int, int, str | None, tuple[int, int, int], int, int, int | None]

_ADDED_REASONS: tuple[str, ...] = ("added_in_target",)
_REMOVED_REASONS: tuple[str, ...] = ("removed_from_base",)
_MOD_MAT_ONLY: tuple[str, ...] = ("material_or_block_changed",)
_MOD_ROT_ONLY: tuple[str, ...] = ("rotation_changed",)
_MOD_BOTH: tuple[str, ...] = ("material_or_block_changed", "rotation_changed")
_NO_REASONS: tuple[str, ...] = ()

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
            rm = BLR_MATRICES[blr_mod]
            cx_l = ax_l + rm[0][0] * lc0 + rm[0][1] * lc1 + rm[0][2] * lc2
            cy_l = ay_l + rm[1][0] * lc0 + rm[1][1] * lc1 + rm[1][2] * lc2
            cz_l = az_l + rm[2][0] * lc0 + rm[2][1] * lc1 + rm[2][2] * lc2
        hx, hy, hz = info.hx, info.hy, info.hz

    if cs.is_root:
        anchor_x, anchor_y, anchor_z = ax_l, ay_l, az_l
        wx, wy, wz = cx_l, cy_l, cz_l
        w_quat = BLR_QUATERNIONS[blr_mod]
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
        w_quat = quat_mul(wrot, BLR_QUATERNIONS[blr_mod])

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


def _aabb_half_extents(
    ex: float,
    ey: float,
    ez: float,
    qx: float,
    qy: float,
    qz: float,
    qw: float,
) -> tuple[float, float, float]:
    hx, hy, hz = ex * 0.5, ey * 0.5, ez * 0.5
    xx, yy, zz = qx * qx, qy * qy, qz * qz
    xy, xz, yz = qx * qy, qx * qz, qy * qz
    xw, yw, zw = qx * qw, qy * qw, qz * qw
    ax = abs(1.0 - 2.0 * (yy + zz)) * hx + abs(2.0 * (xy - zw)) * hy + abs(2.0 * (xz + yw)) * hz
    ay = abs(2.0 * (xy + zw)) * hx + abs(1.0 - 2.0 * (xx + zz)) * hy + abs(2.0 * (yz - xw)) * hz
    az = abs(2.0 * (xz - yw)) * hx + abs(2.0 * (yz + xw)) * hy + abs(1.0 - 2.0 * (xx + yy)) * hz
    return ax, ay, az


def _safe_blr(blr: int) -> int:
    return blr if 0 <= blr < 24 else 0


def _safe_color_index(ci: int) -> int:
    return ci if -2147483648 <= ci <= 2147483647 else 0


def _block_record_dict_from_orig(
    orig_blocks: ConstructBlockList | list[BlockRecord],
    orig_idx: int,
) -> dict[str, Any]:
    if isinstance(orig_blocks, ConstructBlockList):
        return orig_blocks.to_dict(orig_idx)
    return orig_blocks[orig_idx].to_dict()


def _build_target_block_dict(
    *,
    c_idx: int,
    c_name: str,
    compacted_b_idx: int,
    block_id: int,
    guid: str | None,
    pos: tuple[int, int, int],
    world_center: list[float],
    rotation_index: int,
    color_index: int,
    info: _ItemCacheEntry | None,
) -> dict[str, Any]:
    """Construct a `BlockRecord.to_dict()`-compatible dict matching `blueprint.py`."""
    if info is not None:
        item = info.item
        return {
            "construct_index": c_idx,
            "construct_name": c_name,
            "block_index": compacted_b_idx,
            "block_id": block_id,
            "guid": guid,
            "mesh_guid": item.mesh_guid,
            "display_name": item.display_name,
            "raw_name": item.raw_name,
            "category": item.category,
            "category_label": item.category_label,
            "material_group": item.material_group,
            "local_position": [pos[0], pos[1], pos[2]],
            "world_center": world_center,
            "rotation_index": rotation_index,
            "color_index": color_index,
            "size_neg": [int(item.size_neg[0]), int(item.size_neg[1]), int(item.size_neg[2])],
            "size_pos": [int(item.size_pos[0]), int(item.size_pos[1]), int(item.size_pos[2])],
            "voxel_count": int(item.voxel_count),
            "cost": round(float(item.cost), 4),
            "weight": round(float(item.weight), 4),
            "health": round(float(item.health), 4),
            "armour_class": round(float(item.armour_class), 4),
            "flags": item.flags,
            "attach_directions": item.attach_directions,
            "mapped": True,
            "class_name": item.class_name,
            "roles": list(item.roles),
            "mirror_lateral_guid": item.mirror_lateral_guid,
            "mirror_vertical_guid": item.mirror_vertical_guid,
        }
    return {
        "construct_index": c_idx,
        "construct_name": c_name,
        "block_index": compacted_b_idx,
        "block_id": block_id,
        "guid": guid,
        "mesh_guid": None,
        "display_name": f"Unmapped ({guid[:8]})" if guid else f"Unmapped (ID {block_id})",
        "raw_name": guid or f"id_{block_id}",
        "category": UNMAPPED_CATEGORY,
        "category_label": UNMAPPED_CATEGORY,
        "material_group": UNMAPPED_CATEGORY,
        "local_position": [pos[0], pos[1], pos[2]],
        "world_center": world_center,
        "rotation_index": rotation_index,
        "color_index": color_index,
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
    }


# Snapshot tuple for instances whose target_block differs from orig_blocks[orig_idx]
# (eff_block_id, guid, pos, safe_blr, safe_color_index, reasons)
_TargetOverride = tuple[int, str | None, tuple[int, int, int], int, int, tuple[str, ...]]


class _LazyDiffDetails(Sequence[DiffBlockDetail]):
    """Immutable snapshot-safe lazy sequence of `DiffBlockDetail` records.

    Constructs and caches `DiffBlockDetail` objects only on demand so unchanged
    blocks do not eagerly allocate per-block detail dicts during `compute_diff()`.
    """

    __slots__ = (
        "_diff_id",
        "_count",
        "_diff_statuses",
        "_diff_c_indices",
        "_centers",
        "_orig_indices",
        "_target_compacted_indices",
        "_target_overrides",
        "_diff_c_to_orig_c",
        "_diff_c_names",
        "_orig_construct_blocks",
        "_get_item_info",
        "_cache",
    )

    def __init__(
        self,
        *,
        diff_id: str,
        diff_statuses: list[int],
        diff_c_indices: list[int],
        centers: list[float],
        orig_indices: array,
        target_compacted_indices: array,
        target_overrides: dict[int, _TargetOverride],
        diff_c_to_orig_c: list[int],
        diff_c_names: list[str],
        orig_construct_blocks: list[ConstructBlockList | list[BlockRecord]],
        get_item_info: Any,
    ) -> None:
        self._diff_id = diff_id
        self._count = len(diff_statuses)
        self._diff_statuses = diff_statuses
        self._diff_c_indices = diff_c_indices
        self._centers = centers
        self._orig_indices = orig_indices
        self._target_compacted_indices = target_compacted_indices
        self._target_overrides = target_overrides
        self._diff_c_to_orig_c = diff_c_to_orig_c
        self._diff_c_names = diff_c_names
        self._orig_construct_blocks = orig_construct_blocks
        self._get_item_info = get_item_info
        self._cache: dict[int, DiffBlockDetail] = {}

    def __len__(self) -> int:
        return self._count

    def _build_detail(self, idx: int) -> DiffBlockDetail:
        cached = self._cache.get(idx)
        if cached is not None:
            return cached

        status_code = self._diff_statuses[idx]
        diff_c_idx = self._diff_c_indices[idx]
        c_idx = self._diff_c_to_orig_c[diff_c_idx]
        c_name = self._diff_c_names[diff_c_idx]
        orig_idx = self._orig_indices[idx]
        compacted_b_idx = self._target_compacted_indices[idx]
        orig_blocks = self._orig_construct_blocks[c_idx]

        base_block: dict[str, Any] | None = None
        if orig_idx >= 0:
            base_block = _block_record_dict_from_orig(orig_blocks, orig_idx)

        target_block: dict[str, Any] | None = None
        if status_code == STATUS_REMOVED:
            assert base_block is not None
            aligned_pos = list(base_block["local_position"])
            reasons: list[str] = list(_REMOVED_REASONS)
        else:
            ovr = self._target_overrides.get(idx)
            if ovr is None:
                # Target block is identical to base_block except compacted block_index
                assert base_block is not None
                target_block = dict(base_block)
                target_block["block_index"] = compacted_b_idx
                target_block["local_position"] = list(base_block["local_position"])
                target_block["world_center"] = list(base_block["world_center"])
                target_block["size_neg"] = list(base_block["size_neg"])
                target_block["size_pos"] = list(base_block["size_pos"])
                target_block["roles"] = list(base_block["roles"])
                aligned_pos = list(base_block["local_position"])
                reasons = []
            else:
                eff_bid, guid, pos, blr, col_idx, reason_tup = ovr
                i3 = idx * 3
                world_center = [
                    round(self._centers[i3], 4),
                    round(self._centers[i3 + 1], 4),
                    round(self._centers[i3 + 2], 4),
                ]
                info = self._get_item_info(guid)
                target_block = _build_target_block_dict(
                    c_idx=c_idx,
                    c_name=c_name,
                    compacted_b_idx=compacted_b_idx,
                    block_id=eff_bid,
                    guid=guid,
                    pos=pos,
                    world_center=world_center,
                    rotation_index=blr,
                    color_index=col_idx,
                    info=info,
                )
                aligned_pos = [pos[0], pos[1], pos[2]]
                reasons = list(reason_tup)

        detail = DiffBlockDetail(
            diff_id=self._diff_id,
            instance_index=idx,
            status=STATUS_NAMES[status_code],
            construct_name=c_name,
            aligned_position=aligned_pos,
            change_reasons=reasons,
            base_block=base_block,
            target_block=target_block,
        )
        self._cache[idx] = detail
        return detail

    @overload
    def __getitem__(self, idx: int) -> DiffBlockDetail: ...

    @overload
    def __getitem__(self, idx: slice) -> list[DiffBlockDetail]: ...

    def __getitem__(self, idx: int | slice) -> DiffBlockDetail | list[DiffBlockDetail]:
        n = self._count
        if isinstance(idx, slice):
            return [self._build_detail(i) for i in range(*idx.indices(n))]
        if idx < 0:
            idx += n
        if idx < 0 or idx >= n:
            raise IndexError(f"Diff block index out of range: {idx}")
        return self._build_detail(idx)

    def __iter__(self) -> Iterator[DiffBlockDetail]:
        for i in range(self._count):
            yield self._build_detail(i)


@dataclass(slots=True)
class _DiffNodeInfo:
    """Immutable BFS-ordered construct node matching `diff.py`."""

    diff_idx: int
    parent_diff_idx: int | None
    c_idx: int
    name: str
    world_pos: Vec3
    world_rot: Quat


# Cached live slot geometry tuple:
# (cx, cy, cz, ax, ay, az, ex, ey, ez, qx, qy, qz, qw, pr, pg, pb, lr, lg, lb, cr, cg, cb, ar, ag, ab, mesh_guid)
_SlotGeom = tuple[
    float, float, float,
    float, float, float,
    float, float, float,
    float, float, float, float,
    float, float, float,
    float, float, float,
    float, float, float,
    float, float, float,
    str | None,
]


@dataclass(slots=True)
class _ConstructDiffState:
    """Persistent incremental diff state for one construct."""

    c_idx: int
    orig_count: int
    orig_flat_start: int  # >= 0 when contiguous in orig.scene["instances"], else -1
    orig_flat_map: dict[int, int] | None  # fallback when non-contiguous
    orig_guids: list[str | None]
    orig_raw_names: list[str]
    orig_block_ids: list[int]
    orig_rots: list[int]
    orig_colors: list[int]
    orig_positions: list[tuple[int, int, int]]
    orig_by_pos: dict[tuple[int, int, int], list[int]]
    orig_pos_order: dict[tuple[int, int, int], int]
    live_by_pos: dict[tuple[int, int, int], set[int]]
    clean_baseline: bool
    is_pristine: bool
    # Per-position cached status counts: (added, removed, modified, unchanged)
    pos_counts: dict[tuple[int, int, int], tuple[int, int, int, int]] = field(default_factory=dict)
    removed_by_pos: dict[tuple[int, int, int], list[int]] = field(default_factory=dict)
    removed_positions: set[tuple[int, int, int]] = field(default_factory=set)
    # Per-live-slot match result (indexed by slot_idx)
    slot_status: list[int] = field(default_factory=list)
    slot_orig_idx: list[int] = field(default_factory=list)
    slot_reasons: list[tuple[str, ...]] = field(default_factory=list)
    # Slots whose geometry/paint cannot be copied directly from orig_inst
    mutated_live_slots: set[int] = field(default_factory=set)
    slot_geom_cache: dict[int, _SlotGeom] = field(default_factory=dict)
    # Running construct totals
    n_added: int = 0
    n_removed: int = 0
    n_modified: int = 0
    n_unchanged: int = 0

    def ensure_slot_capacity(self, size: int) -> None:
        cur = len(self.slot_status)
        if size > cur:
            grow = size - cur
            self.slot_status.extend([-1] * grow)
            self.slot_orig_idx.extend([-1] * grow)
            self.slot_reasons.extend([_NO_REASONS] * grow)

    def orig_flat_idx(self, orig_idx: int) -> int:
        if self.orig_flat_start >= 0:
            return self.orig_flat_start + orig_idx
        assert self.orig_flat_map is not None
        return self.orig_flat_map[orig_idx]


class IncrementalWorkspaceDiff:
    """Persistent incremental diff engine for `BlueprintWorkspace` (`align_origin=False`)."""

    def __init__(self, workspace: BlueprintWorkspace) -> None:
        self._ws = workspace
        self._orig = workspace.original_loaded
        self._orig_inst: dict[str, Any] = self._orig.scene["instances"]
        self._orig_mesh_palette: list[str | None] = self._orig_inst["mesh_palette"]
        self._orig_mesh_indices: list[int] = self._orig_inst["mesh_indices"]

        self._cached_revision: int = -1
        self._cached_diff: LoadedDiff | None = None
        self._initialized_diff: bool = False
        self._tree_invalidated: bool = False
        self.last_diff_stats: dict[str, Any] = {
            "mode": "initial",
            "dirty_positions": 0,
            "revision": workspace.revision,
        }

        # Baseline ItemDictionary GUID -> min int block_id map matching serializer.py
        self._orig_guid_to_id: dict[str, int] = {}
        max_existing_id = 0
        raw_item_dict = workspace.original_raw.get("ItemDictionary")
        if isinstance(raw_item_dict, dict):
            for key, val in raw_item_dict.items():
                try:
                    int_key = int(key)
                except (TypeError, ValueError):
                    continue
                if int_key > max_existing_id:
                    max_existing_id = int_key
                guid_str = str(val)
                prev = self._orig_guid_to_id.get(guid_str)
                if prev is None or int_key < prev:
                    self._orig_guid_to_id[guid_str] = int_key
        self._orig_next_id = max_existing_id + 1

        # Build exact BFS construct node list matching diff.py
        orig_constructs: list[dict[str, Any]] = self._orig.scene["constructs"]
        world_transforms = _compute_world_transforms(orig_constructs)
        children_by_parent: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for c_meta in orig_constructs:
            p_idx = c_meta["parent_index"]
            if p_idx is not None:
                children_by_parent[p_idx].append(c_meta)

        self._diff_nodes: list[_DiffNodeInfo] = []
        if orig_constructs:
            root_c = orig_constructs[0]
            root_node = _DiffNodeInfo(
                diff_idx=0,
                parent_diff_idx=None,
                c_idx=0,
                name=root_c["name"],
                world_pos=IDENTITY_POS,
                world_rot=IDENTITY_ROT,
            )
            self._diff_nodes.append(root_node)
            queue: deque[_DiffNodeInfo] = deque([root_node])
            while queue:
                parent = queue.popleft()
                for child_c in children_by_parent.get(parent.c_idx, []):
                    child_idx = int(child_c["index"])
                    dw_pos, dw_rot = world_transforms[child_idx]
                    child_node = _DiffNodeInfo(
                        diff_idx=len(self._diff_nodes),
                        parent_diff_idx=parent.diff_idx,
                        c_idx=child_idx,
                        name=child_c["name"],
                        world_pos=dw_pos,
                        world_rot=dw_rot,
                    )
                    self._diff_nodes.append(child_node)
                    queue.append(child_node)

        self._diff_c_to_orig_c: list[int] = [n.c_idx for n in self._diff_nodes]
        self._diff_c_names: list[str] = [n.name for n in self._diff_nodes]

        # Index flat instance offsets in orig.scene["instances"] per construct
        n_constructs = len(workspace._constructs)
        flat_starts: list[int] = [-1] * n_constructs
        flat_contiguous: list[bool] = [True] * n_constructs
        flat_expected: list[int] = [0] * n_constructs
        flat_maps: list[dict[int, int] | None] = [None] * n_constructs

        orig_c_idx_arr: list[int] = self._orig_inst["construct_indices"]
        orig_b_idx_arr: list[int] = self._orig_inst["block_indices"]
        for flat_i in range(len(orig_c_idx_arr)):
            ci = orig_c_idx_arr[flat_i]
            bi = orig_b_idx_arr[flat_i]
            if flat_starts[ci] < 0:
                if bi == 0:
                    flat_starts[ci] = flat_i
                    flat_expected[ci] = 1
                else:
                    flat_contiguous[ci] = False
                    flat_maps[ci] = {bi: flat_i}
            elif flat_contiguous[ci]:
                if flat_i == flat_starts[ci] + bi and bi == flat_expected[ci]:
                    flat_expected[ci] += 1
                else:
                    flat_contiguous[ci] = False
                    fmap = {k: flat_starts[ci] + k for k in range(flat_expected[ci])}
                    fmap[bi] = flat_i
                    flat_maps[ci] = fmap
            else:
                assert flat_maps[ci] is not None
                flat_maps[ci][bi] = flat_i

        # Item/category/material count tables & metadata
        # item_meta[key] = (display_name, category, category_label, material_group, cost_r, weight_r)
        self._item_meta: dict[str, tuple[str, str, str, str, float, float]] = {}
        self._base_item_counts: dict[str, int] = {}
        self._live_item_counts: dict[str, int] = {}

        # Root construct (guid, x, y, z) match counters matching _detect_origin_offset(align_origin=False)
        self._root_a_key_counts: dict[tuple[str, int, int, int], int] = {}
        self._root_b_key_counts: dict[tuple[str, int, int, int], int] = {}
        self._root_match_count: int = 0

        self._dirty_positions: set[tuple[int, tuple[int, int, int]]] = set()
        self._c_states: list[_ConstructDiffState] = []

        for c_idx in range(n_constructs):
            cs = workspace._constructs[c_idx]
            orig_blocks = self._orig.construct_blocks[c_idx]
            orig_count = len(orig_blocks)

            orig_guids: list[str | None] = [None] * orig_count
            orig_raw_names: list[str] = [""] * orig_count
            orig_block_ids: list[int] = [0] * orig_count
            orig_rots: list[int] = [0] * orig_count
            orig_colors: list[int] = [0] * orig_count
            orig_positions: list[tuple[int, int, int]] = [(0, 0, 0)] * orig_count
            orig_by_pos: dict[tuple[int, int, int], list[int]] = {}
            orig_pos_order: dict[tuple[int, int, int], int] = {}
            next_pos_order = 0

            is_root = c_idx == 0
            root_a = self._root_a_key_counts
            base_counts = self._base_item_counts

            if isinstance(orig_blocks, ConstructBlockList):
                pal = orig_blocks.item_palette
                pi_arr = orig_blocks.item_palette_indices
                bid_arr = orig_blocks.block_ids
                px_arr = orig_blocks.local_px
                py_arr = orig_blocks.local_py
                pz_arr = orig_blocks.local_pz
                rot_arr = orig_blocks.rotation_indices
                col_arr = orig_blocks.color_indices
                for i in range(orig_count):
                    desc = pal[pi_arr[i]]
                    guid = desc.guid
                    raw_name = desc.raw_name
                    bid = int(bid_arr[i])
                    pos = (int(px_arr[i]), int(py_arr[i]), int(pz_arr[i]))
                    rot = int(rot_arr[i])
                    col = int(col_arr[i])
                    orig_guids[i] = guid
                    orig_raw_names[i] = raw_name
                    orig_block_ids[i] = bid
                    orig_rots[i] = rot
                    orig_colors[i] = col
                    orig_positions[i] = pos

                    bucket = orig_by_pos.get(pos)
                    if bucket is None:
                        orig_by_pos[pos] = [i]
                        orig_pos_order[pos] = next_pos_order
                        next_pos_order += 1
                    else:
                        bucket.append(i)

                    item_key = guid or raw_name
                    base_counts[item_key] = base_counts.get(item_key, 0) + 1
                    if item_key not in self._item_meta:
                        self._item_meta[item_key] = (
                            desc.display_name,
                            desc.category,
                            desc.category_label,
                            desc.material_group,
                            desc.cost_r,
                            desc.weight_r,
                        )
                    if is_root and guid is not None:
                        rk = (guid, pos[0], pos[1], pos[2])
                        root_a[rk] = root_a.get(rk, 0) + 1
            else:
                for i, rec in enumerate(orig_blocks):
                    guid = rec.guid
                    raw_name = rec.raw_name
                    bid = int(rec.block_id)
                    pos = (int(rec.local_position[0]), int(rec.local_position[1]), int(rec.local_position[2]))
                    rot = _safe_blr(int(rec.rotation_index))
                    col = int(rec.color_index)
                    orig_guids[i] = guid
                    orig_raw_names[i] = raw_name
                    orig_block_ids[i] = bid
                    orig_rots[i] = rot
                    orig_colors[i] = col
                    orig_positions[i] = pos

                    bucket = orig_by_pos.get(pos)
                    if bucket is None:
                        orig_by_pos[pos] = [i]
                        orig_pos_order[pos] = next_pos_order
                        next_pos_order += 1
                    else:
                        bucket.append(i)

                    item_key = guid or raw_name
                    base_counts[item_key] = base_counts.get(item_key, 0) + 1
                    if item_key not in self._item_meta:
                        self._item_meta[item_key] = (
                            rec.display_name,
                            rec.category,
                            rec.category_label,
                            rec.material_group,
                            round(float(rec.cost), 4),
                            round(float(rec.weight), 4),
                        )
                    if is_root and guid is not None:
                        rk = (guid, pos[0], pos[1], pos[2])
                        root_a[rk] = root_a.get(rk, 0) + 1

            # Build live_by_pos and live item/root counts from current live workspace slots
            live_by_pos: dict[tuple[int, int, int], set[int]] = {}
            is_pristine = cs.edit_count == 0
            mutated_live_slots: set[int] = set()
            live_counts = self._live_item_counts
            root_b = self._root_b_key_counts
            slots = cs.slots

            if is_pristine and len(slots) == orig_count:
                # Fast path: untouched construct, slots are 1:1 with orig_blocks
                for pos, orig_list in orig_by_pos.items():
                    live_by_pos[pos] = set(orig_list)
                # Mirror base counts for this construct into live counts
                if isinstance(orig_blocks, ConstructBlockList):
                    pal = orig_blocks.item_palette
                    for p_idx in orig_blocks.item_palette_indices:
                        desc = pal[p_idx]
                        item_key = desc.guid or desc.raw_name
                        live_counts[item_key] = live_counts.get(item_key, 0) + 1
                else:
                    for i in range(orig_count):
                        item_key = orig_guids[i] or orig_raw_names[i]
                        live_counts[item_key] = live_counts.get(item_key, 0) + 1
                if is_root:
                    for rk, cnt in root_a.items():
                        root_b[rk] = cnt
                slot_status = [STATUS_UNCHANGED] * orig_count
                slot_orig_idx = list(range(orig_count))
                slot_reasons: list[tuple[str, ...]] = [_NO_REASONS] * orig_count
                c_state = _ConstructDiffState(
                    c_idx=c_idx,
                    orig_count=orig_count,
                    orig_flat_start=flat_starts[c_idx] if flat_contiguous[c_idx] else -1,
                    orig_flat_map=None if flat_contiguous[c_idx] else flat_maps[c_idx],
                    orig_guids=orig_guids,
                    orig_raw_names=orig_raw_names,
                    orig_block_ids=orig_block_ids,
                    orig_rots=orig_rots,
                    orig_colors=orig_colors,
                    orig_positions=orig_positions,
                    orig_by_pos=orig_by_pos,
                    orig_pos_order=orig_pos_order,
                    live_by_pos=live_by_pos,
                    clean_baseline=True,
                    is_pristine=True,
                    slot_status=slot_status,
                    slot_orig_idx=slot_orig_idx,
                    slot_reasons=slot_reasons,
                    n_unchanged=orig_count,
                )
            else:
                # Construct already has edits at initialization time
                for slot_idx, blk in enumerate(slots):
                    if blk is None:
                        continue
                    pos = blk.position
                    lset = live_by_pos.get(pos)
                    if lset is None:
                        live_by_pos[pos] = {slot_idx}
                    else:
                        lset.add(slot_idx)
                    self._inc_live_item(blk.block_id, blk.guid, 1)
                    if is_root and blk.guid is not None:
                        rk = (blk.guid, pos[0], pos[1], pos[2])
                        root_b[rk] = root_b.get(rk, 0) + 1
                    # Mark slot as needing geometry calculation unless unmodified original
                    if (
                        blk.orig_index is None
                        or blk.orig_index >= orig_count
                        or blk.guid != orig_guids[blk.orig_index]
                        or blk.position != orig_positions[blk.orig_index]
                        or _safe_blr(blk.rotation_index) != orig_rots[blk.orig_index]
                        or _safe_color_index(blk.color_index) != orig_colors[blk.orig_index]
                    ):
                        mutated_live_slots.add(slot_idx)

                c_state = _ConstructDiffState(
                    c_idx=c_idx,
                    orig_count=orig_count,
                    orig_flat_start=flat_starts[c_idx] if flat_contiguous[c_idx] else -1,
                    orig_flat_map=None if flat_contiguous[c_idx] else flat_maps[c_idx],
                    orig_guids=orig_guids,
                    orig_raw_names=orig_raw_names,
                    orig_block_ids=orig_block_ids,
                    orig_rots=orig_rots,
                    orig_colors=orig_colors,
                    orig_positions=orig_positions,
                    orig_by_pos=orig_by_pos,
                    orig_pos_order=orig_pos_order,
                    live_by_pos=live_by_pos,
                    clean_baseline=False,
                    is_pristine=False,
                    mutated_live_slots=mutated_live_slots,
                )
                c_state.ensure_slot_capacity(len(slots))
                for pos in orig_by_pos:
                    self._dirty_positions.add((c_idx, pos))
                for pos in live_by_pos:
                    self._dirty_positions.add((c_idx, pos))

            self._c_states.append(c_state)

        # Compute initial root construct alignment match score (align_origin=False)
        match_total = 0
        for rk, cnt_a in self._root_a_key_counts.items():
            cnt_b = self._root_b_key_counts.get(rk, 0)
            if cnt_b:
                match_total += cnt_a if cnt_a < cnt_b else cnt_b
        self._root_match_count = match_total

    def _item_key_and_meta(self, block_id: int, guid: str | None) -> str:
        item_key = guid if guid else f"id_{block_id}"
        if item_key not in self._item_meta:
            info = self._ws._get_item_info(guid)
            if info is not None:
                self._item_meta[item_key] = (
                    info.item.display_name,
                    info.category,
                    info.category_label,
                    info.material_group,
                    round(float(info.cost), 4),
                    round(float(info.weight), 4),
                )
            else:
                self._item_meta[item_key] = (
                    f"Unmapped ({guid[:8]})" if guid else f"Unmapped (ID {block_id})",
                    UNMAPPED_CATEGORY,
                    UNMAPPED_CATEGORY,
                    UNMAPPED_CATEGORY,
                    0.0,
                    0.0,
                )
        return item_key

    def _inc_live_item(self, block_id: int, guid: str | None, delta: int) -> None:
        item_key = self._item_key_and_meta(block_id, guid)
        new_cnt = self._live_item_counts.get(item_key, 0) + delta
        if new_cnt <= 0:
            self._live_item_counts.pop(item_key, None)
        else:
            self._live_item_counts[item_key] = new_cnt

    def _update_root_key(self, key: tuple[str, int, int, int], delta: int) -> None:
        cnt_a = self._root_a_key_counts.get(key, 0)
        old_b = self._root_b_key_counts.get(key, 0)
        new_b = old_b + delta
        if new_b <= 0:
            self._root_b_key_counts.pop(key, None)
            new_b = 0
        else:
            self._root_b_key_counts[key] = new_b
        if cnt_a > 0:
            old_m = cnt_a if cnt_a < old_b else old_b
            new_m = cnt_a if cnt_a < new_b else new_b
            self._root_match_count += new_m - old_m

    def on_construct_tree_changed(self) -> None:
        """Invalidate incremental diff state when live `SCs` topology diverges from baseline."""
        self._tree_invalidated = True
        self._cached_diff = None
        self._cached_revision = -1
        self._dirty_positions.clear()

    def on_workspace_change(
        self,
        construct_index: int | None,
        removed_slots: list[tuple[int, BlockSnap]],
        added_slots: list[tuple[int, BlockSnap]],
        mutated_slots: list[tuple[int, BlockSnap, BlockSnap]],
        name_changed: bool = False,
    ) -> None:
        """Incrementally update live buckets, dirty positions, item counts, and root alignment."""
        self._cached_diff = None
        self._cached_revision = -1
        if self._tree_invalidated:
            return

        if construct_index is None:
            return
        if construct_index < 0 or construct_index >= len(self._c_states):
            return

        c_state = self._c_states[construct_index]
        c_state.is_pristine = False
        live_by_pos = c_state.live_by_pos
        dirty = self._dirty_positions
        mut_slots = c_state.mutated_live_slots
        geom_cache = c_state.slot_geom_cache
        is_root = construct_index == 0

        # 1. Process removed slots
        for slot_idx, old_snap in removed_slots:
            _, old_bid, old_guid, old_pos, _, _, _ = old_snap
            bucket = live_by_pos.get(old_pos)
            if bucket is not None:
                bucket.discard(slot_idx)
                if not bucket:
                    del live_by_pos[old_pos]
            dirty.add((construct_index, old_pos))
            mut_slots.discard(slot_idx)
            geom_cache.pop(slot_idx, None)
            if 0 <= slot_idx < len(c_state.slot_status):
                c_state.slot_status[slot_idx] = -1
                c_state.slot_orig_idx[slot_idx] = -1
                c_state.slot_reasons[slot_idx] = _NO_REASONS
            self._inc_live_item(old_bid, old_guid, -1)
            if is_root and old_guid is not None:
                self._update_root_key((old_guid, old_pos[0], old_pos[1], old_pos[2]), -1)

        # 2. Process mutated slots: vacate old positions first so overlapping moves never collide
        moved_muts: list[tuple[int, tuple[int, int, int]]] = []
        for slot_idx, old_snap, new_snap in mutated_slots:
            _, old_bid, old_guid, old_pos, _, _, _ = old_snap
            _, new_bid, new_guid, new_pos, _, _, _ = new_snap
            if old_pos != new_pos:
                bucket = live_by_pos.get(old_pos)
                if bucket is not None:
                    bucket.discard(slot_idx)
                    if not bucket:
                        del live_by_pos[old_pos]
                dirty.add((construct_index, old_pos))
                moved_muts.append((slot_idx, new_pos))
            dirty.add((construct_index, new_pos))
            mut_slots.add(slot_idx)
            geom_cache.pop(slot_idx, None)
            if old_guid != new_guid or (old_guid is None and old_bid != new_bid):
                self._inc_live_item(old_bid, old_guid, -1)
                self._inc_live_item(new_bid, new_guid, 1)
            if is_root and (old_guid != new_guid or old_pos != new_pos):
                if old_guid is not None:
                    self._update_root_key((old_guid, old_pos[0], old_pos[1], old_pos[2]), -1)
                if new_guid is not None:
                    self._update_root_key((new_guid, new_pos[0], new_pos[1], new_pos[2]), 1)

        for slot_idx, new_pos in moved_muts:
            bucket = live_by_pos.get(new_pos)
            if bucket is None:
                live_by_pos[new_pos] = {slot_idx}
            else:
                bucket.add(slot_idx)

        # 3. Process added slots
        max_added_slot = -1
        for slot_idx, new_snap in added_slots:
            if slot_idx > max_added_slot:
                max_added_slot = slot_idx
            _, new_bid, new_guid, new_pos, _, _, _ = new_snap
            bucket = live_by_pos.get(new_pos)
            if bucket is None:
                live_by_pos[new_pos] = {slot_idx}
            else:
                bucket.add(slot_idx)
            dirty.add((construct_index, new_pos))
            mut_slots.add(slot_idx)
            geom_cache.pop(slot_idx, None)
            self._inc_live_item(new_bid, new_guid, 1)
            if is_root and new_guid is not None:
                self._update_root_key((new_guid, new_pos[0], new_pos[1], new_pos[2]), 1)

        if max_added_slot >= 0:
            c_state.ensure_slot_capacity(max_added_slot + 1)

    def _diff_reasons_for(
        self,
        c_state: _ConstructDiffState,
        orig_idx: int,
        blk: _WorkspaceBlock,
    ) -> tuple[str, ...]:
        orig_guid = c_state.orig_guids[orig_idx]
        blk_guid = blk.guid
        mat_changed = orig_guid != blk_guid or (
            orig_guid is None and c_state.orig_raw_names[orig_idx] != f"id_{blk.block_id}"
        )
        rot_changed = c_state.orig_rots[orig_idx] != _safe_blr(blk.rotation_index)
        if mat_changed:
            return _MOD_BOTH if rot_changed else _MOD_MAT_ONLY
        if rot_changed:
            return _MOD_ROT_ONLY
        return _NO_REASONS

    def _sync_dirty_positions(self) -> int:
        """Re-match only dirty `(c_idx, pos)` buckets and return count processed."""
        dirty = self._dirty_positions
        n_dirty = len(dirty)
        if n_dirty == 0:
            return 0

        constructs = self._ws._constructs
        c_states = self._c_states

        for c_idx, pos in dirty:
            c_state = c_states[c_idx]
            slots = constructs[c_idx].slots
            c_state.ensure_slot_capacity(len(slots))

            orig_list = c_state.orig_by_pos.get(pos)
            live_set = c_state.live_by_pos.get(pos)

            # Subtract previous counts for this position
            old_counts = c_state.pos_counts.get(pos)
            if old_counts is None:
                if c_state.clean_baseline:
                    old_counts = (0, 0, 0, len(orig_list) if orig_list else 0)
                else:
                    old_counts = (0, 0, 0, 0)
            c_state.n_added -= old_counts[0]
            c_state.n_removed -= old_counts[1]
            c_state.n_modified -= old_counts[2]
            c_state.n_unchanged -= old_counts[3]

            p_added = 0
            p_modified = 0
            p_unchanged = 0
            bucket: deque[int] = deque(orig_list) if orig_list else deque()

            if live_set:
                ordered_slots = sorted(live_set) if len(live_set) > 1 else tuple(live_set)
                slot_status = c_state.slot_status
                slot_orig_idx = c_state.slot_orig_idx
                slot_reasons = c_state.slot_reasons

                for slot_idx in ordered_slots:
                    blk = slots[slot_idx]
                    if blk is None:
                        continue
                    if bucket:
                        if len(bucket) > 1:
                            match_idx = 0
                            for cand_i, cand_orig_idx in enumerate(bucket):
                                if not self._diff_reasons_for(c_state, cand_orig_idx, blk):
                                    match_idx = cand_i
                                    break
                            if match_idx == 0:
                                orig_idx = bucket.popleft()
                            else:
                                orig_idx = bucket[match_idx]
                                del bucket[match_idx]
                        else:
                            orig_idx = bucket.popleft()

                        reasons = self._diff_reasons_for(c_state, orig_idx, blk)
                        if reasons:
                            slot_status[slot_idx] = STATUS_MODIFIED
                            p_modified += 1
                        else:
                            slot_status[slot_idx] = STATUS_UNCHANGED
                            p_unchanged += 1
                        slot_orig_idx[slot_idx] = orig_idx
                        slot_reasons[slot_idx] = reasons
                    else:
                        slot_status[slot_idx] = STATUS_ADDED
                        slot_orig_idx[slot_idx] = -1
                        slot_reasons[slot_idx] = _ADDED_REASONS
                        p_added += 1

            if bucket:
                rem_list = list(bucket)
                p_removed = len(rem_list)
                c_state.removed_by_pos[pos] = rem_list
                c_state.removed_positions.add(pos)
            else:
                p_removed = 0
                c_state.removed_by_pos.pop(pos, None)
                c_state.removed_positions.discard(pos)

            c_state.pos_counts[pos] = (p_added, p_removed, p_modified, p_unchanged)
            c_state.n_added += p_added
            c_state.n_removed += p_removed
            c_state.n_modified += p_modified
            c_state.n_unchanged += p_unchanged

        dirty.clear()
        return n_dirty

    def _build_deltas_incremental(
        self,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        """Compute category, material, and item deltas from exact integer item counts."""
        cat_a: dict[str, list[Any]] = {}
        cat_b: dict[str, list[Any]] = {}
        mat_a: dict[str, list[Any]] = {}
        mat_b: dict[str, list[Any]] = {}
        item_deltas: list[dict[str, Any]] = []

        base_counts = self._base_item_counts
        live_counts = self._live_item_counts
        item_meta = self._item_meta

        for key in set(base_counts) | set(live_counts):
            cnt_a = base_counts.get(key, 0)
            cnt_b = live_counts.get(key, 0)
            if cnt_a == 0 and cnt_b == 0:
                continue
            display_name, cat, cat_label, mat, cost_r, weight_r = item_meta[key]

            if cnt_a:
                ca_cost = cnt_a * cost_r
                ca_weight = cnt_a * weight_r
                crow = cat_a.get(cat)
                if crow is None:
                    cat_a[cat] = [cat_label, cnt_a, ca_cost, ca_weight]
                else:
                    crow[1] += cnt_a
                    crow[2] += ca_cost
                    crow[3] += ca_weight
                mrow = mat_a.get(mat)
                if mrow is None:
                    mat_a[mat] = [cnt_a, ca_cost, ca_weight]
                else:
                    mrow[0] += cnt_a
                    mrow[1] += ca_cost
                    mrow[2] += ca_weight

            if cnt_b:
                cb_cost = cnt_b * cost_r
                cb_weight = cnt_b * weight_r
                crow = cat_b.get(cat)
                if crow is None:
                    cat_b[cat] = [cat_label, cnt_b, cb_cost, cb_weight]
                else:
                    crow[1] += cnt_b
                    crow[2] += cb_cost
                    crow[3] += cb_weight
                mrow = mat_b.get(mat)
                if mrow is None:
                    mat_b[mat] = [cnt_b, cb_cost, cb_weight]
                else:
                    mrow[0] += cnt_b
                    mrow[1] += cb_cost
                    mrow[2] += cb_weight

            cnt_d = cnt_b - cnt_a
            cost_d = cnt_d * cost_r
            weight_d = cnt_d * weight_r
            if cnt_d != 0 or abs(cost_d) > 1e-6 or abs(weight_d) > 1e-6:
                item_deltas.append(
                    {
                        "guid": key,
                        "display_name": display_name,
                        "category_label": cat_label,
                        "count_a": cnt_a,
                        "count_b": cnt_b,
                        "count_delta": cnt_d,
                        "cost_delta": _round4(cost_d),
                        "weight_delta": _round4(weight_d),
                    }
                )

        category_deltas: list[dict[str, Any]] = []
        for cat in set(cat_a) | set(cat_b):
            ra = cat_a.get(cat)
            rb = cat_b.get(cat)
            cnt_a = ra[1] if ra else 0
            cnt_b = rb[1] if rb else 0
            cnt_d = cnt_b - cnt_a
            cost_d = (rb[2] if rb else 0.0) - (ra[2] if ra else 0.0)
            weight_d = (rb[3] if rb else 0.0) - (ra[3] if ra else 0.0)
            if cnt_d == 0 and abs(cost_d) <= 1e-6 and abs(weight_d) <= 1e-6:
                continue
            category_deltas.append(
                {
                    "name": cat,
                    "label": (rb or ra)[0],  # type: ignore[index]
                    "count_a": cnt_a,
                    "count_b": cnt_b,
                    "count_delta": cnt_d,
                    "cost_delta": _round4(cost_d),
                    "weight_delta": _round4(weight_d),
                }
            )
        category_deltas.sort(key=lambda r: (-abs(r["cost_delta"]), -abs(r["count_delta"]), r["name"]))

        material_deltas: list[dict[str, Any]] = []
        for mat in set(mat_a) | set(mat_b):
            ra = mat_a.get(mat)
            rb = mat_b.get(mat)
            cnt_a = ra[0] if ra else 0
            cnt_b = rb[0] if rb else 0
            cnt_d = cnt_b - cnt_a
            cost_d = (rb[1] if rb else 0.0) - (ra[1] if ra else 0.0)
            weight_d = (rb[2] if rb else 0.0) - (ra[2] if ra else 0.0)
            if cnt_d == 0 and abs(cost_d) <= 1e-6 and abs(weight_d) <= 1e-6:
                continue
            material_deltas.append(
                {
                    "name": mat,
                    "count_a": cnt_a,
                    "count_b": cnt_b,
                    "count_delta": cnt_d,
                    "cost_delta": _round4(cost_d),
                    "weight_delta": _round4(weight_d),
                }
            )
        material_deltas.sort(key=lambda r: (-abs(r["cost_delta"]), -abs(r["count_delta"]), r["name"]))

        item_deltas.sort(key=lambda r: (-abs(r["cost_delta"]), -abs(r["count_delta"]), r["display_name"], r["guid"]))
        return category_deltas, material_deltas, item_deltas[:MAX_ITEM_DELTAS]

    def _compute_effective_guid_to_id(self) -> dict[str, int]:
        """Compute exact post-serialization `ItemDictionary` mapping for edited constructs."""
        orig_map = self._orig_guid_to_id
        if self._ws._block_edit_count <= 0:
            return orig_map
        has_new = False
        for key in self._live_item_counts:
            if not key.startswith("id_") and key not in orig_map:
                has_new = True
                break
        if not has_new:
            return orig_map

        eff = dict(orig_map)
        next_id = self._orig_next_id
        # Match _materialize_raw_locked DFS construct order 0..N-1
        for cs in self._ws._constructs:
            if cs.edit_count <= 0:
                continue
            for blk in cs.slots:
                if blk is None or not blk.guid:
                    continue
                if blk.guid not in eff:
                    eff[blk.guid] = next_id
                    next_id += 1
        return eff

    def _get_live_slot_geom(
        self,
        cs: _ConstructState,
        c_state: _ConstructDiffState,
        slot_idx: int,
        blk: _WorkspaceBlock,
    ) -> _SlotGeom:
        cached = c_state.slot_geom_cache.get(slot_idx)
        if cached is not None:
            return cached
        info = self._ws._get_item_info(blk.guid)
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
        p_rgb = _paint_rgb_for(cs.palette, blk.color_index, lod_rgb)
        geom: _SlotGeom = (
            wx, wy, wz,
            ax_w, ay_w, az_w,
            ex, ey, ez,
            w_quat[0], w_quat[1], w_quat[2], w_quat[3],
            p_rgb[0], p_rgb[1], p_rgb[2],
            lod_rgb[0], lod_rgb[1], lod_rgb[2],
            cat_rgb[0], cat_rgb[1], cat_rgb[2],
            arm_rgb[0], arm_rgb[1], arm_rgb[2],
            m_guid,
        )
        c_state.slot_geom_cache[slot_idx] = geom
        return geom

    def compute_diff(self) -> LoadedDiff:
        """Compute (or return cached) `LoadedDiff` matching `diff_blueprints(..., align_origin=False)`.

        Callers must hold `workspace._lock` (or ensure exclusive access to `workspace`).
        """
        ws = self._ws
        rev = ws.revision
        if self._cached_revision == rev and self._cached_diff is not None:
            self.last_diff_stats = {
                "mode": "cached",
                "dirty_positions": 0,
                "revision": rev,
            }
            return self._cached_diff

        mode = "initial" if not self._initialized_diff else "incremental"
        n_dirty = self._sync_dirty_positions()
        self._initialized_diff = True

        orig = self._orig
        cur_bp_id = ws.current_blueprint_id
        seed = f"{orig.blueprint_id}:{cur_bp_id}:0"
        diff_id = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:12]

        orig_inst = self._orig_inst
        orig_centers: list[float] = orig_inst["centers"]
        orig_anchors: list[float] = orig_inst["anchors"]
        orig_extents: list[float] = orig_inst["extents"]
        orig_quats: list[float] = orig_inst["quaternions"]
        orig_paint: list[float] = orig_inst["paint_colors"]
        orig_lod: list[float] = orig_inst["lod_colors"]
        orig_cat: list[float] = orig_inst["category_colors"]
        orig_arm: list[float] = orig_inst["armour_colors"]
        orig_mesh_pal = self._orig_mesh_palette
        orig_mesh_pal_len = len(orig_mesh_pal)
        orig_mesh_idx = self._orig_mesh_indices

        centers: list[float] = []
        anchors: list[float] = []
        extents: list[float] = []
        quaternions: list[float] = []
        paint_colors: list[float] = []
        lod_colors: list[float] = []
        category_colors: list[float] = []
        armour_colors: list[float] = []
        diff_colors: list[float] = []
        diff_statuses: list[int] = []
        mesh_palette: list[str | None] = [None]
        mesh_palette_map: dict[str, int] = {}
        mesh_indices: list[int] = []
        construct_indices: list[int] = []

        lazy_orig_indices = array("i")
        lazy_target_compacted = array("i")
        lazy_target_overrides: dict[int, _TargetOverride] = {}

        eff_guid_to_id = self._compute_effective_guid_to_id()

        # Start diff scene bounds from live construct bounds (exact unrounded)
        sum_b = ws._get_summary_locked()
        min_x = math.inf
        min_y = math.inf
        min_z = math.inf
        max_x = -math.inf
        max_y = -math.inf
        max_z = -math.inf
        for cs in ws._constructs:
            if cs.live_count <= 0:
                continue
            ws._recompute_construct_bounds_if_dirty(cs)
            if not cs.has_bounds:
                continue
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

        total_added = 0
        total_removed = 0
        total_modified = 0
        total_unchanged = 0
        construct_diffs: list[dict[str, Any]] = []
        out_constructs: list[dict[str, Any]] = []

        c_ext = centers.extend
        a_ext = anchors.extend
        e_ext = extents.extend
        q_ext = quaternions.extend
        p_ext = paint_colors.extend
        l_ext = lod_colors.extend
        cat_ext = category_colors.extend
        arm_ext = armour_colors.extend
        dc_ext = diff_colors.extend
        ds_app = diff_statuses.append
        mi_app = mesh_indices.append
        ci_app = construct_indices.append
        lo_app = lazy_orig_indices.append
        lt_app = lazy_target_compacted.append

        unch_rgb = DIFF_COLORS[STATUS_UNCHANGED]
        rem_rgb = DIFF_COLORS[STATUS_REMOVED]
        diff_colors_lut = DIFF_COLORS
        mp_get = mesh_palette_map.get
        mp_app = mesh_palette.append

        out_idx = 0

        for node in self._diff_nodes:
            c_idx = node.c_idx
            diff_c_idx = node.diff_idx
            cs = ws._constructs[c_idx]
            c_state = self._c_states[c_idx]
            c_added = c_state.n_added
            c_removed = c_state.n_removed
            c_modified = c_state.n_modified
            c_unchanged = c_state.n_unchanged

            if c_state.is_pristine and c_state.orig_flat_start >= 0:
                # Ultra-fast C-level slice copy for completely untouched constructs
                n_orig = c_state.orig_count
                if n_orig > 0:
                    s0 = c_state.orig_flat_start
                    s1 = s0 + n_orig
                    s0_3, s1_3 = s0 * 3, s1 * 3
                    s0_4, s1_4 = s0 * 4, s1 * 4
                    c_ext(orig_centers[s0_3:s1_3])
                    a_ext(orig_anchors[s0_3:s1_3])
                    e_ext(orig_extents[s0_3:s1_3])
                    q_ext(orig_quats[s0_4:s1_4])
                    p_ext(orig_paint[s0_3:s1_3])
                    l_ext(orig_lod[s0_3:s1_3])
                    cat_ext(orig_cat[s0_3:s1_3])
                    arm_ext(orig_arm[s0_3:s1_3])
                    dc_ext(unch_rgb * n_orig)
                    diff_statuses.extend([STATUS_UNCHANGED] * n_orig)
                    construct_indices.extend([diff_c_idx] * n_orig)

                    # Remap mesh indices in exact emission order
                    for raw_m in orig_mesh_idx[s0:s1]:
                        if 0 < raw_m < orig_mesh_pal_len:
                            mg = orig_mesh_pal[raw_m]
                            if mg is not None:
                                mapped = mp_get(mg)
                                if mapped is None:
                                    mapped = len(mesh_palette)
                                    mp_app(mg)
                                    mesh_palette_map[mg] = mapped
                                mi_app(mapped)
                                continue
                        mi_app(0)

                    lazy_orig_indices.extend(range(n_orig))
                    lazy_target_compacted.extend(range(n_orig))
                    out_idx += n_orig
            else:
                # Emit live slots in ascending slot order (exact blocks_b order)
                slots = cs.slots
                slot_status = c_state.slot_status
                slot_orig_idx = c_state.slot_orig_idx
                slot_reasons = c_state.slot_reasons
                mut_slots = c_state.mutated_live_slots
                orig_block_ids = c_state.orig_block_ids
                orig_colors = c_state.orig_colors
                cs_edited = cs.edit_count > 0
                compacted_b_idx = 0

                for slot_idx, blk in enumerate(slots):
                    if blk is None:
                        continue
                    st = slot_status[slot_idx]
                    o_idx = slot_orig_idx[slot_idx]
                    reasons = slot_reasons[slot_idx]

                    # Copy unmodified original slot geometry straight from orig_inst when possible
                    if slot_idx not in mut_slots and blk.orig_index is not None:
                        of = c_state.orig_flat_idx(blk.orig_index)
                        i3 = of * 3
                        i4 = of * 4
                        c_ext(orig_centers[i3 : i3 + 3])
                        a_ext(orig_anchors[i3 : i3 + 3])
                        e_ext(orig_extents[i3 : i3 + 3])
                        q_ext(orig_quats[i4 : i4 + 4])
                        p_ext(orig_paint[i3 : i3 + 3])
                        l_ext(orig_lod[i3 : i3 + 3])
                        cat_ext(orig_cat[i3 : i3 + 3])
                        arm_ext(orig_arm[i3 : i3 + 3])
                        raw_m = orig_mesh_idx[of]
                        mg = orig_mesh_pal[raw_m] if 0 < raw_m < orig_mesh_pal_len else None
                    else:
                        g = self._get_live_slot_geom(cs, c_state, slot_idx, blk)
                        c_ext((g[0], g[1], g[2]))
                        a_ext((g[3], g[4], g[5]))
                        e_ext((g[6], g[7], g[8]))
                        q_ext((g[9], g[10], g[11], g[12]))
                        p_ext((g[13], g[14], g[15]))
                        l_ext((g[16], g[17], g[18]))
                        cat_ext((g[19], g[20], g[21]))
                        arm_ext((g[22], g[23], g[24]))
                        mg = g[25]

                    dc_ext(diff_colors_lut[st])
                    ds_app(st)
                    if mg is not None:
                        mapped = mp_get(mg)
                        if mapped is None:
                            mapped = len(mesh_palette)
                            mp_app(mg)
                            mesh_palette_map[mg] = mapped
                        mi_app(mapped)
                    else:
                        mi_app(0)
                    ci_app(diff_c_idx)
                    lo_app(o_idx)
                    lt_app(compacted_b_idx)

                    # Record lightweight override only when target_block differs from orig_blocks[o_idx]
                    eff_bid = (
                        eff_guid_to_id.get(blk.guid, blk.block_id)
                        if (cs_edited and blk.guid is not None)
                        else blk.block_id
                    )
                    col_i = _safe_color_index(blk.color_index)
                    if (
                        st != STATUS_UNCHANGED
                        or o_idx < 0
                        or col_i != orig_colors[o_idx]
                        or eff_bid != orig_block_ids[o_idx]
                    ):
                        lazy_target_overrides[out_idx] = (
                            eff_bid,
                            blk.guid,
                            blk.position,
                            _safe_blr(blk.rotation_index),
                            col_i,
                            reasons,
                        )

                    compacted_b_idx += 1
                    out_idx += 1

                # Emit remaining removed base blocks in exact diff.py map_a.items() order
                if c_state.removed_positions:
                    pos_order = c_state.orig_pos_order
                    ordered_rem_pos = (
                        sorted(c_state.removed_positions, key=pos_order.__getitem__)
                        if len(c_state.removed_positions) > 1
                        else tuple(c_state.removed_positions)
                    )
                    rem_by_pos = c_state.removed_by_pos
                    for pos in ordered_rem_pos:
                        for o_idx in rem_by_pos[pos]:
                            of = c_state.orig_flat_idx(o_idx)
                            i3 = of * 3
                            i4 = of * 4
                            cx = orig_centers[i3]
                            cy = orig_centers[i3 + 1]
                            cz = orig_centers[i3 + 2]
                            ex = orig_extents[i3]
                            ey = orig_extents[i3 + 1]
                            ez = orig_extents[i3 + 2]
                            qx = orig_quats[i4]
                            qy = orig_quats[i4 + 1]
                            qz = orig_quats[i4 + 2]
                            qw = orig_quats[i4 + 3]

                            c_ext((cx, cy, cz))
                            a_ext(orig_anchors[i3 : i3 + 3])
                            e_ext((ex, ey, ez))
                            q_ext((qx, qy, qz, qw))
                            p_ext(orig_paint[i3 : i3 + 3])
                            l_ext(orig_lod[i3 : i3 + 3])
                            cat_ext(orig_cat[i3 : i3 + 3])
                            arm_ext(orig_arm[i3 : i3 + 3])
                            dc_ext(rem_rgb)
                            ds_app(STATUS_REMOVED)

                            raw_m = orig_mesh_idx[of]
                            if 0 < raw_m < orig_mesh_pal_len:
                                mg = orig_mesh_pal[raw_m]
                                if mg is not None:
                                    mapped = mp_get(mg)
                                    if mapped is None:
                                        mapped = len(mesh_palette)
                                        mp_app(mg)
                                        mesh_palette_map[mg] = mapped
                                    mi_app(mapped)
                                else:
                                    mi_app(0)
                            else:
                                mi_app(0)
                            ci_app(diff_c_idx)
                            lo_app(o_idx)
                            lt_app(-1)

                            # Expand diff scene bounds to include removed block AABB
                            ahx, ahy, ahz = _aabb_half_extents(ex, ey, ez, qx, qy, qz, qw)
                            if cx - ahx < min_x:
                                min_x = cx - ahx
                            if cy - ahy < min_y:
                                min_y = cy - ahy
                            if cz - ahz < min_z:
                                min_z = cz - ahz
                            if cx + ahx > max_x:
                                max_x = cx + ahx
                            if cy + ahy > max_y:
                                max_y = cy + ahy
                            if cz + ahz > max_z:
                                max_z = cz + ahz

                            out_idx += 1

            total_added += c_added
            total_removed += c_removed
            total_modified += c_modified
            total_unchanged += c_unchanged

            block_count_a = c_state.orig_count
            block_count_b = cs.live_count
            diff_block_count = c_added + c_removed + c_modified + c_unchanged

            construct_diffs.append(
                {
                    "diff_construct_index": diff_c_idx,
                    "parent_diff_construct_index": node.parent_diff_idx,
                    "status": "matched",
                    "name_a": node.name,
                    "name_b": node.name,
                    "construct_index_a": c_idx,
                    "construct_index_b": c_idx,
                    "block_count_a": block_count_a,
                    "block_count_b": block_count_b,
                    "block_count_delta": block_count_b - block_count_a,
                    "added_blocks": c_added,
                    "removed_blocks": c_removed,
                    "modified_blocks": c_modified,
                    "unchanged_blocks": c_unchanged,
                    "mount_shift": [0.0, 0.0, 0.0],
                }
            )
            out_constructs.append(
                {
                    "index": diff_c_idx,
                    "parent_index": node.parent_diff_idx,
                    "name": node.name,
                    "diff_status": "matched",
                    "block_count": diff_block_count,
                    "world_position": [_round4(v) for v in node.world_pos],
                    "world_rotation": [_round4(v) for v in node.world_rot],
                }
            )

        instance_count = out_idx
        if instance_count == 0:
            bounds_min = [0.0, 0.0, 0.0]
            bounds_max = [0.0, 0.0, 0.0]
        else:
            bounds_min = [_round4(min_x), _round4(min_y), _round4(min_z)]
            bounds_max = [_round4(max_x), _round4(max_y), _round4(max_z)]

        sum_a = orig.scene["summary"]
        com_a = sum_a["center_of_mass"]
        com_b = sum_b["center_of_mass"]
        com_delta = [
            _round4(com_b[0] - com_a[0]),
            _round4(com_b[1] - com_a[1]),
            _round4(com_b[2] - com_a[2]),
        ]
        com_shift = _round4(math.sqrt(com_delta[0] ** 2 + com_delta[1] ** 2 + com_delta[2] ** 2))

        category_deltas, material_deltas, item_deltas = self._build_deltas_incremental()
        score_zero = self._root_match_count

        scene: dict[str, Any] = {
            "diff_id": diff_id,
            "base": {
                "blueprint_id": orig.blueprint_id,
                "name": orig.scene["name"],
                "source_path": orig.scene["source_path"],
                "game_version": orig.scene["game_version"],
            },
            "target": {
                "blueprint_id": cur_bp_id,
                "name": str(ws.name).strip(),
                "source_path": ws.source_path,
                "game_version": ws._game_version,
            },
            "alignment": {
                "enabled": False,
                "applied_offset": [0, 0, 0],
                "match_count_unaligned": score_zero,
                "match_count_aligned": score_zero,
            },
            "summary": {
                "added_blocks": total_added,
                "removed_blocks": total_removed,
                "modified_blocks": total_modified,
                "unchanged_blocks": total_unchanged,
                "total_blocks_a": sum_a["total_blocks"],
                "total_blocks_b": sum_b["total_blocks"],
                "total_blocks_delta": sum_b["total_blocks"] - sum_a["total_blocks"],
                "calculated_cost_a": sum_a["calculated_block_cost"],
                "calculated_cost_b": sum_b["calculated_block_cost"],
                "calculated_cost_delta": _round4(sum_b["calculated_block_cost"] - sum_a["calculated_block_cost"]),
                "saved_cost_a": sum_a["saved_material_cost"],
                "saved_cost_b": sum_b["saved_material_cost"],
                "saved_cost_delta": _round4(sum_b["saved_material_cost"] - sum_a["saved_material_cost"]),
                "contained_cost_a": sum_a["contained_material_cost"],
                "contained_cost_b": sum_b["contained_material_cost"],
                "contained_cost_delta": _round4(sum_b["contained_material_cost"] - sum_a["contained_material_cost"]),
                "weight_a": sum_a["total_weight"],
                "weight_b": sum_b["total_weight"],
                "weight_delta": _round4(sum_b["total_weight"] - sum_a["total_weight"]),
                "volume_voxels_a": sum_a["total_volume_voxels"],
                "volume_voxels_b": sum_b["total_volume_voxels"],
                "volume_voxels_delta": sum_b["total_volume_voxels"] - sum_a["total_volume_voxels"],
                "center_of_mass_a": com_a,
                "center_of_mass_b": com_b,
                "center_of_mass_delta": com_delta,
                "center_of_mass_shift_m": com_shift,
                "dimensions_a": sum_a["dimensions"],
                "dimensions_b": sum_b["dimensions"],
                "bounds_min": bounds_min,
                "bounds_max": bounds_max,
                "category_deltas": category_deltas,
                "material_deltas": material_deltas,
                "item_deltas": item_deltas,
                "construct_diffs": construct_diffs,
            },
            "constructs": out_constructs,
            "instances": {
                "count": instance_count,
                "centers": centers,
                "anchors": anchors,
                "extents": extents,
                "quaternions": quaternions,
                "paint_colors": paint_colors,
                "lod_colors": lod_colors,
                "category_colors": category_colors,
                "armour_colors": armour_colors,
                "diff_colors": diff_colors,
                "diff_statuses": diff_statuses,
                "mesh_palette": mesh_palette,
                "mesh_indices": mesh_indices,
                "construct_indices": construct_indices,
                "block_indices": list(range(instance_count)),
            },
        }

        lazy_details = _LazyDiffDetails(
            diff_id=diff_id,
            diff_statuses=diff_statuses,
            diff_c_indices=construct_indices,
            centers=centers,
            orig_indices=lazy_orig_indices,
            target_compacted_indices=lazy_target_compacted,
            target_overrides=lazy_target_overrides,
            diff_c_to_orig_c=self._diff_c_to_orig_c,
            diff_c_names=self._diff_c_names,
            orig_construct_blocks=orig.construct_blocks,
            get_item_info=ws._get_item_info,
        )

        loaded_diff = LoadedDiff(
            diff_id=diff_id,
            scene=scene,
            block_details=lazy_details,  # type: ignore[arg-type]
        )
        self._cached_revision = rev
        self._cached_diff = loaded_diff
        self.last_diff_stats = {
            "mode": mode,
            "dirty_positions": n_dirty,
            "revision": rev,
        }
        return loaded_diff
