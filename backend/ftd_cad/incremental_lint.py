"""Persistent incremental Tier 3 vulnerability linter for `BlueprintWorkspace`.

Maintains persistent global/local `ArmorGrid`s with sparse voxel collision stacks and
per-lane bounds, lane-indexed armor profile invalidation, incremental `ConstructGraph`s,
incremental volatility proximity checks, and selective main-hull structural re-analysis
without ever invoking `BlueprintWorkspace._materialize_raw_locked()` or `parse_blueprint_data()`.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, overload

from .blueprint import (
    UNMAPPED_CATEGORY,
    UNMAPPED_CATEGORY_COLOR,
    UNMAPPED_LOD_COLOR,
    BlockRecord,
    armour_color_for,
)
from .catalog import DEFAULT_ATTACH, DEFAULT_FLAGS
from .linter import (
    APS_CAVEAT,
    APS_CAVEAT_CLASS_NAMES,
    ARMOR_TARGET_TO_ROLE,
    AXIS_LABELS,
    CROSS_CONSTRUCT_HEART_DIST_M,
    FLOATING_CAVEAT,
    HORIZONTAL_AND_TOP_AXES,
    HORIZONTAL_AXES,
    MAX_RELATED_INDICES,
    MAX_RETURNED_FINDINGS,
    SEVERITY_COLORS,
    SEVERITY_CRITICAL,
    SEVERITY_INFO,
    SEVERITY_OK,
    SEVERITY_WARNING,
    TURRET_REST_CAVEAT,
    LintOptions,
    LoadedLint,
    _compute_voxel_bbox,
    _evaluate_geometry_block_raw,
    _format_axes,
    _get_projected_geom_and_cov,
    _is_geom_eligible_item,
    _join_caveats,
    _make_finding,
    _GEOM_CARDINAL_DELTAS,
)
from .rotations import BLR_MATRICES, BLR_QUATERNIONS, Quat, Vec3, quat_mul, quat_normalize, quat_rotate
from .voxel_graph import (
    CARDINAL_AXES,
    ArmorGrid,
    ArmorVoxel,
    ConstructGraph,
    StructuralAnalysis,
    _attach_mask,
    _finite_float,
    analyze_structure,
    block_local_voxels,
    block_world_voxels,
    build_armor_grid,
    cast_cardinal_armor_rays,
)

if TYPE_CHECKING:
    from .editor import BlueprintWorkspace, _ConstructState, _ItemCacheEntry

# (slot_idx, block_id, guid, position, rotation_index, color_index, orig_index)
BlockSnap = tuple[int, int, str | None, tuple[int, int, int], int, int, int | None]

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

# 6 cardinal neighbor offsets paired with (self_attach_bit, other_attach_bit)
_CARDINAL_6_DIRS: tuple[tuple[int, int, int, int, int], ...] = (
    (1, 0, 0, 1, 2),
    (-1, 0, 0, 2, 1),
    (0, 1, 0, 4, 8),
    (0, -1, 0, 8, 4),
    (0, 0, 1, 16, 32),
    (0, 0, -1, 32, 16),
)

# Offsets with Euclidean distance <= 1.5m (dx^2 + dy^2 + dz^2 <= 2)
_CROSS_OFFSETS: tuple[tuple[int, int, int], ...] = tuple(
    (dx, dy, dz)
    for dx in (-1, 0, 1)
    for dy in (-1, 0, 1)
    for dz in (-1, 0, 1)
    if dx * dx + dy * dy + dz * dz <= 2
)


def _stable_id(c_idx: int, slot_idx: int) -> int:
    return (c_idx << 28) | slot_idx


def _armor_priority(entry: ArmorVoxel) -> tuple[bool, float, int, int]:
    """Exact tie-break matching `build_armor_grid`: higher (is_armor, AC), then earliest (c_idx, slot_idx)."""
    return (entry.is_armor, entry.armour_class, -entry.construct_index, -entry.block_index)


def _is_paint_only_mutation(old_snap: BlockSnap, new_snap: BlockSnap) -> bool:
    return (
        old_snap[2] == new_snap[2]  # guid
        and old_snap[3] == new_snap[3]  # position
        and old_snap[4] == new_snap[4]  # rotation_index
        and old_snap[1] == new_snap[1]  # block_id
    )


def _clone_block_record(
    rec: BlockRecord,
    *,
    block_index: int | None = None,
    block_id: int | None = None,
    color_index: int | None = None,
) -> BlockRecord:
    return BlockRecord(
        construct_index=rec.construct_index,
        construct_name=rec.construct_name,
        block_index=rec.block_index if block_index is None else block_index,
        block_id=rec.block_id if block_id is None else block_id,
        guid=rec.guid,
        mesh_guid=rec.mesh_guid,
        display_name=rec.display_name,
        raw_name=rec.raw_name,
        category=rec.category,
        category_label=rec.category_label,
        material_group=rec.material_group,
        local_position=list(rec.local_position),
        world_center=list(rec.world_center),
        rotation_index=rec.rotation_index,
        color_index=rec.color_index if color_index is None else color_index,
        size_neg=list(rec.size_neg),
        size_pos=list(rec.size_pos),
        voxel_count=rec.voxel_count,
        cost=rec.cost,
        weight=rec.weight,
        health=rec.health,
        armour_class=rec.armour_class,
        flags=rec.flags,
        attach_directions=rec.attach_directions,
        mapped=rec.mapped,
        class_name=rec.class_name,
        roles=list(rec.roles),
        mirror_lateral_guid=rec.mirror_lateral_guid,
        mirror_vertical_guid=rec.mirror_vertical_guid,
    )


def _block_world_center_and_geom(
    cs: _ConstructState,
    info: _ItemCacheEntry | None,
    pos: tuple[int, int, int],
    blr: int,
) -> tuple[float, float, float, float, float, float, Quat]:
    """Return `(wx, wy, wz, anchor_x, anchor_y, anchor_z, w_quat)` matching `blueprint.py`."""
    blr_mod = blr if 0 <= blr < 24 else 0
    ax_l = float(pos[0])
    ay_l = float(pos[1])
    az_l = float(pos[2])
    if info is None:
        cx_l, cy_l, cz_l = ax_l, ay_l, az_l
    else:
        lc0, lc1, lc2 = info.local_center
        if lc0 == 0.0 and lc1 == 0.0 and lc2 == 0.0:
            cx_l, cy_l, cz_l = ax_l, ay_l, az_l
        else:
            rm = BLR_MATRICES[blr_mod]
            cx_l = ax_l + rm[0][0] * lc0 + rm[0][1] * lc1 + rm[0][2] * lc2
            cy_l = ay_l + rm[1][0] * lc0 + rm[1][1] * lc1 + rm[1][2] * lc2
            cz_l = az_l + rm[2][0] * lc0 + rm[2][1] * lc1 + rm[2][2] * lc2

    if cs.is_root:
        return cx_l, cy_l, cz_l, ax_l, ay_l, az_l, BLR_QUATERNIONS[blr_mod]

    wrot = cs.world_rot
    wpos = cs.world_pos
    ra = quat_rotate(wrot, (ax_l, ay_l, az_l))
    rc = quat_rotate(wrot, (cx_l, cy_l, cz_l))
    w_quat = quat_mul(wrot, BLR_QUATERNIONS[blr_mod])
    return (
        wpos[0] + rc[0],
        wpos[1] + rc[1],
        wpos[2] + rc[2],
        wpos[0] + ra[0],
        wpos[1] + ra[1],
        wpos[2] + ra[2],
        w_quat,
    )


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


class _CompactedConstructBlocks(Sequence[BlockRecord]):
    """Read-only compacted snapshot of one construct's live `BlockRecord`s."""

    __slots__ = ("construct_index", "_records", "_block_id_overrides")

    def __init__(
        self,
        construct_index: int,
        records: list[BlockRecord],
        block_id_overrides: dict[int, int] | None = None,
    ) -> None:
        self.construct_index = construct_index
        self._records = records
        self._block_id_overrides = block_id_overrides

    def __len__(self) -> int:
        return len(self._records)

    def _at(self, idx: int) -> BlockRecord:
        rec = self._records[idx]
        bid_override = self._block_id_overrides.get(idx) if self._block_id_overrides else None
        if rec.block_index == idx and (bid_override is None or rec.block_id == bid_override):
            return rec
        return _clone_block_record(rec, block_index=idx, block_id=bid_override)

    @overload
    def __getitem__(self, idx: int) -> BlockRecord: ...

    @overload
    def __getitem__(self, idx: slice) -> list[BlockRecord]: ...

    def __getitem__(self, idx: int | slice) -> BlockRecord | list[BlockRecord]:
        n = len(self._records)
        if isinstance(idx, slice):
            return [self._at(i) for i in range(*idx.indices(n))]
        if idx < 0:
            idx += n
        if idx < 0 or idx >= n:
            raise IndexError(f"Block index out of range: {idx}")
        return self._at(idx)

    def __iter__(self) -> Iterator[BlockRecord]:
        for i in range(len(self._records)):
            yield self._at(i)


@dataclass(slots=True)
class _WorkspaceBlueprintProxy:
    """Lightweight read-only facade compatible with `LoadedBlueprint` for `LoadedLint`."""

    blueprint_id: str
    scene: dict[str, Any]
    construct_blocks: list[_CompactedConstructBlocks]
    construct_world_transforms: list[tuple[Vec3, Quat]]
    raw_data: None = None


@dataclass(slots=True)
class _IncrementalLoadedLint(LoadedLint):
    """`LoadedLint` subclass backed by persistent incremental `ArmorGrid`s for on-demand lookups."""

    _engine: IncrementalWorkspaceLint | None = field(default=None, repr=False)
    _grid_revision: int = field(default=-1, repr=False)
    _instance_to_stable_id: list[int] = field(default_factory=list, repr=False)

    def get_armor_profile(self, instance_index: int) -> dict[str, dict[str, Any]] | None:
        if instance_index < 0 or instance_index >= len(self.instance_to_cb):
            return None

        # Lock hierarchy: strictly `workspace._lock` -> `self._lock` (never reverse).
        with self._lock:
            cached = self.armor_profile_cache.get(instance_index)
            if cached is not None:
                return cached
            c_idx, b_idx = self.instance_to_cb[instance_index]
            block = self.loaded_blueprint.construct_blocks[c_idx][b_idx]
            engine = self._engine

        profile: dict[str, dict[str, Any]] | None = None
        if engine is not None:
            with engine.workspace._lock:
                if engine._initialized and engine._synced_revision == self._grid_revision:
                    # Active revision: cast directly against the persistent incremental ArmorGrid.
                    if self.include_surrounding_armor:
                        grid = engine._ensure_global_armor().grid
                    else:
                        grid = engine._ensure_local_armor(c_idx).grid
                    stable_id = self._instance_to_stable_id[instance_index]
                    profile = cast_cardinal_armor_rays(
                        self.loaded_blueprint,
                        block,
                        stable_id,
                        grid,
                        include_surrounding_armor=self.include_surrounding_armor,
                        transforms=self.construct_world_transforms,
                    )

        with self._lock:
            cached = self.armor_profile_cache.get(instance_index)
            if cached is not None:
                return cached
            if profile is not None:
                self.armor_profile_cache[instance_index] = profile
                return profile

            # Stale LoadedLint queried after newer edits mutated the persistent grid:
            # build a snapshot ArmorGrid from our immutable `_WorkspaceBlueprintProxy`.
            if self.include_surrounding_armor:
                if self.global_armor_grid is None:
                    self.global_armor_grid = build_armor_grid(
                        self.loaded_blueprint,
                        include_surrounding_armor=True,
                    )
                grid = self.global_armor_grid
            else:
                grid = self.local_armor_grids.get(c_idx)
                if grid is None:
                    grid = build_armor_grid(
                        self.loaded_blueprint,
                        include_surrounding_armor=False,
                        construct_index=c_idx,
                    )
                    self.local_armor_grids[c_idx] = grid
            profile = cast_cardinal_armor_rays(
                self.loaded_blueprint,
                block,
                instance_index,
                grid,
                include_surrounding_armor=self.include_surrounding_armor,
                transforms=self.construct_world_transforms,
            )
            self.armor_profile_cache[instance_index] = profile
            return profile


class _PersistentArmorGrid:
    """Sparse incremental `ArmorGrid` with collision stacks, per-lane bounds, and lane-indexed profile cache."""

    __slots__ = (
        "grid",
        "_collisions",
        "_lane_xs",
        "_lane_ys",
        "_lane_zs",
        "profiles",
        "_profile_voxels",
        "_cached_by_yz",
        "_cached_by_xz",
        "_cached_by_xy",
    )

    def __init__(self) -> None:
        self.grid = ArmorGrid(
            voxels={},
            bounds_min=(0, 0, 0),
            bounds_max=(0, 0, 0),
            x_bounds_by_yz={},
            y_bounds_by_xz={},
            z_bounds_by_xy={},
        )
        self._collisions: dict[tuple[int, int, int], list[ArmorVoxel]] = {}
        self._lane_xs: dict[tuple[int, int], set[int]] = {}
        self._lane_ys: dict[tuple[int, int], set[int]] = {}
        self._lane_zs: dict[tuple[int, int], set[int]] = {}

        # Audited armor profile cache keyed by (c_idx, slot_idx)
        self.profiles: dict[tuple[int, int], dict[str, dict[str, Any]]] = {}
        self._profile_voxels: dict[tuple[int, int], list[tuple[int, int, int]]] = {}
        self._cached_by_yz: dict[tuple[int, int], set[tuple[int, int]]] = {}
        self._cached_by_xz: dict[tuple[int, int], set[tuple[int, int]]] = {}
        self._cached_by_xy: dict[tuple[int, int], set[tuple[int, int]]] = {}

    def _lane_add(self, cx: int, cy: int, cz: int) -> None:
        yz = (cy, cz)
        xs = self._lane_xs.get(yz)
        if xs is None:
            self._lane_xs[yz] = {cx}
            self.grid.x_bounds_by_yz[yz] = (cx, cx)
        else:
            xs.add(cx)
            lo, hi = self.grid.x_bounds_by_yz[yz]
            if cx < lo:
                self.grid.x_bounds_by_yz[yz] = (cx, hi)
            elif cx > hi:
                self.grid.x_bounds_by_yz[yz] = (lo, cx)

        xz = (cx, cz)
        ys = self._lane_ys.get(xz)
        if ys is None:
            self._lane_ys[xz] = {cy}
            self.grid.y_bounds_by_xz[xz] = (cy, cy)
        else:
            ys.add(cy)
            lo, hi = self.grid.y_bounds_by_xz[xz]
            if cy < lo:
                self.grid.y_bounds_by_xz[xz] = (cy, hi)
            elif cy > hi:
                self.grid.y_bounds_by_xz[xz] = (lo, cy)

        xy = (cx, cy)
        zs = self._lane_zs.get(xy)
        if zs is None:
            self._lane_zs[xy] = {cz}
            self.grid.z_bounds_by_xy[xy] = (cz, cz)
        else:
            zs.add(cz)
            lo, hi = self.grid.z_bounds_by_xy[xy]
            if cz < lo:
                self.grid.z_bounds_by_xy[xy] = (cz, hi)
            elif cz > hi:
                self.grid.z_bounds_by_xy[xy] = (lo, cz)

    def _lane_remove(self, cx: int, cy: int, cz: int) -> None:
        yz = (cy, cz)
        xs = self._lane_xs.get(yz)
        if xs is not None:
            xs.discard(cx)
            if not xs:
                del self._lane_xs[yz]
                self.grid.x_bounds_by_yz.pop(yz, None)
            else:
                lo, hi = self.grid.x_bounds_by_yz[yz]
                if cx == lo or cx == hi:
                    self.grid.x_bounds_by_yz[yz] = (min(xs), max(xs))

        xz = (cx, cz)
        ys = self._lane_ys.get(xz)
        if ys is not None:
            ys.discard(cy)
            if not ys:
                del self._lane_ys[xz]
                self.grid.y_bounds_by_xz.pop(xz, None)
            else:
                lo, hi = self.grid.y_bounds_by_xz[xz]
                if cy == lo or cy == hi:
                    self.grid.y_bounds_by_xz[xz] = (min(ys), max(ys))

        xy = (cx, cy)
        zs = self._lane_zs.get(xy)
        if zs is not None:
            zs.discard(cz)
            if not zs:
                del self._lane_zs[xy]
                self.grid.z_bounds_by_xy.pop(xy, None)
            else:
                lo, hi = self.grid.z_bounds_by_xy[xy]
                if cz == lo or cz == hi:
                    self.grid.z_bounds_by_xy[xy] = (min(zs), max(zs))

    def add_voxel(self, coord: tuple[int, int, int], entry: ArmorVoxel) -> None:
        voxels = self.grid.voxels
        prev = voxels.get(coord)
        if prev is None:
            voxels[coord] = entry
            self._lane_add(coord[0], coord[1], coord[2])
            return
        stack = self._collisions.get(coord)
        if stack is None:
            self._collisions[coord] = [prev, entry]
        else:
            stack.append(entry)
        if _armor_priority(entry) > _armor_priority(prev):
            voxels[coord] = entry

    def remove_voxel(self, coord: tuple[int, int, int], c_idx: int, slot_idx: int) -> None:
        voxels = self.grid.voxels
        stack = self._collisions.get(coord)
        if stack is None:
            cur = voxels.get(coord)
            if cur is not None and cur.construct_index == c_idx and cur.block_index == slot_idx:
                del voxels[coord]
                self._lane_remove(coord[0], coord[1], coord[2])
            return

        for idx, item in enumerate(stack):
            if item.construct_index == c_idx and item.block_index == slot_idx:
                stack.pop(idx)
                break
        if not stack:
            del self._collisions[coord]
            if coord in voxels:
                del voxels[coord]
                self._lane_remove(coord[0], coord[1], coord[2])
        elif len(stack) == 1:
            remaining = stack[0]
            del self._collisions[coord]
            voxels[coord] = remaining
        else:
            voxels[coord] = max(stack, key=_armor_priority)

    def store_profile(
        self,
        key: tuple[int, int],
        source_voxels: list[tuple[int, int, int]],
        profile: dict[str, dict[str, Any]],
    ) -> None:
        if key in self.profiles:
            self.evict_profile(key)
        self.profiles[key] = profile
        self._profile_voxels[key] = source_voxels
        by_yz = self._cached_by_yz
        by_xz = self._cached_by_xz
        by_xy = self._cached_by_xy
        for vx, vy, vz in source_voxels:
            yz = (vy, vz)
            s = by_yz.get(yz)
            if s is None:
                by_yz[yz] = {key}
            else:
                s.add(key)
            xz = (vx, vz)
            s = by_xz.get(xz)
            if s is None:
                by_xz[xz] = {key}
            else:
                s.add(key)
            xy = (vx, vy)
            s = by_xy.get(xy)
            if s is None:
                by_xy[xy] = {key}
            else:
                s.add(key)

    def evict_profile(self, key: tuple[int, int]) -> bool:
        if self.profiles.pop(key, None) is None:
            return False
        voxels = self._profile_voxels.pop(key, ())
        by_yz = self._cached_by_yz
        by_xz = self._cached_by_xz
        by_xy = self._cached_by_xy
        for vx, vy, vz in voxels:
            yz = (vy, vz)
            s = by_yz.get(yz)
            if s is not None:
                s.discard(key)
                if not s:
                    del by_yz[yz]
            xz = (vx, vz)
            s = by_xz.get(xz)
            if s is not None:
                s.discard(key)
                if not s:
                    del by_xz[xz]
            xy = (vx, vy)
            s = by_xy.get(xy)
            if s is not None:
                s.discard(key)
                if not s:
                    del by_xy[xy]
        return True

    def invalidate_dirty_voxels(self, dirty_voxels: set[tuple[int, int, int]]) -> set[tuple[int, int]]:
        if not dirty_voxels or not self.profiles:
            return set()
        to_evict: set[tuple[int, int]] = set()
        by_yz = self._cached_by_yz
        by_xz = self._cached_by_xz
        by_xy = self._cached_by_xy
        seen_yz: set[tuple[int, int]] = set()
        seen_xz: set[tuple[int, int]] = set()
        seen_xy: set[tuple[int, int]] = set()
        for vx, vy, vz in dirty_voxels:
            yz = (vy, vz)
            if yz not in seen_yz:
                seen_yz.add(yz)
                hits = by_yz.get(yz)
                if hits:
                    to_evict.update(hits)
            xz = (vx, vz)
            if xz not in seen_xz:
                seen_xz.add(xz)
                hits = by_xz.get(xz)
                if hits:
                    to_evict.update(hits)
            xy = (vx, vy)
            if xy not in seen_xy:
                seen_xy.add(xy)
                hits = by_xy.get(xy)
                if hits:
                    to_evict.update(hits)
        for key in to_evict:
            self.evict_profile(key)
        return to_evict


class _PersistentConstructGraph:
    """Incrementally maintained `ConstructGraph` keyed by stable `slot_idx`."""

    __slots__ = (
        "construct_index",
        "graph",
        "voxel_to_slots",
        "attach_masks",
    )

    def __init__(self, construct_index: int) -> None:
        self.construct_index = construct_index
        self.graph = ConstructGraph(
            construct_index=construct_index,
            voxel_to_block={},
            block_voxels={},
            adjacency={},
            attach_adjacency={},
            global_index_map={},
        )
        self.voxel_to_slots: dict[tuple[int, int, int], int | list[int]] = {}
        self.attach_masks: dict[int, int] = {}

    def _add_voxel_slot(self, coord: tuple[int, int, int], slot_idx: int) -> tuple[int | None, int]:
        """Insert `slot_idx` at `coord` with first-slot-wins priority; return `(prev_owner, new_owner)`."""
        v2s = self.voxel_to_slots
        v2b = self.graph.voxel_to_block
        cur = v2s.get(coord)
        if cur is None:
            v2s[coord] = slot_idx
            v2b[coord] = slot_idx
            return None, slot_idx
        if isinstance(cur, int):
            if cur == slot_idx:
                return cur, cur
            if slot_idx < cur:
                v2s[coord] = [slot_idx, cur]
                v2b[coord] = slot_idx
                return cur, slot_idx
            v2s[coord] = [cur, slot_idx]
            return cur, cur
        prev_owner = cur[0]
        if slot_idx not in cur:
            cur.append(slot_idx)
            cur.sort()
        new_owner = cur[0]
        v2b[coord] = new_owner
        return prev_owner, new_owner

    def _remove_voxel_slot(self, coord: tuple[int, int, int], slot_idx: int) -> tuple[int | None, int | None]:
        """Remove `slot_idx` from `coord`; return `(prev_owner, new_owner)`."""
        v2s = self.voxel_to_slots
        v2b = self.graph.voxel_to_block
        cur = v2s.get(coord)
        if cur is None:
            return None, None
        if isinstance(cur, int):
            if cur == slot_idx:
                del v2s[coord]
                v2b.pop(coord, None)
                return cur, None
            return cur, cur
        prev_owner = cur[0]
        try:
            cur.remove(slot_idx)
        except ValueError:
            return prev_owner, prev_owner
        if not cur:
            del v2s[coord]
            v2b.pop(coord, None)
            return prev_owner, None
        if len(cur) == 1:
            rem = cur[0]
            v2s[coord] = rem
            v2b[coord] = rem
            return prev_owner, rem
        new_owner = cur[0]
        v2b[coord] = new_owner
        return prev_owner, new_owner

    def init_from_records(self, slot_records: list[BlockRecord | None]) -> None:
        v2b = self.graph.voxel_to_block
        b_vox = self.graph.block_voxels
        adj = self.graph.adjacency
        att = self.graph.attach_adjacency
        masks = self.attach_masks

        for slot_idx, rec in enumerate(slot_records):
            if rec is None or "decoration" in rec.roles:
                continue
            voxels = block_local_voxels(rec)
            b_vox[slot_idx] = voxels
            adj[slot_idx] = set()
            att[slot_idx] = set()
            masks[slot_idx] = _attach_mask(rec.attach_directions, rec.rotation_index)
            for coord in voxels:
                self._add_voxel_slot(coord, slot_idx)

        for (vx, vy, vz), s_idx in v2b.items():
            mask_b = masks[s_idx]
            adj_b = adj[s_idx]
            att_b = att[s_idx]

            nx_idx = v2b.get((vx + 1, vy, vz))
            if nx_idx is not None and nx_idx != s_idx:
                adj_b.add(nx_idx)
                adj[nx_idx].add(s_idx)
                if (mask_b & 1) and (masks[nx_idx] & 2):
                    att_b.add(nx_idx)
                    att[nx_idx].add(s_idx)

            ny_idx = v2b.get((vx, vy + 1, vz))
            if ny_idx is not None and ny_idx != s_idx:
                adj_b.add(ny_idx)
                adj[ny_idx].add(s_idx)
                if (mask_b & 4) and (masks[ny_idx] & 8):
                    att_b.add(ny_idx)
                    att[ny_idx].add(s_idx)

            nz_idx = v2b.get((vx, vy, vz + 1))
            if nz_idx is not None and nz_idx != s_idx:
                adj_b.add(nz_idx)
                adj[nz_idx].add(s_idx)
                if (mask_b & 16) and (masks[nz_idx] & 32):
                    att_b.add(nz_idx)
                    att[nz_idx].add(s_idx)

    def patch(
        self,
        removed_slots: set[int],
        added_or_mutated: dict[int, BlockRecord],
    ) -> tuple[set[int], set[tuple[int, int, int]]]:
        """Incrementally patch only changed slots and their 6-neighbors."""
        v2b = self.graph.voxel_to_block
        b_vox = self.graph.block_voxels
        adj = self.graph.adjacency
        att = self.graph.attach_adjacency
        masks = self.attach_masks

        affected_voxels: set[tuple[int, int, int]] = set()
        recompute_slots: set[int] = set()

        # 1. Remove old state for all removed and mutated slots.
        to_remove = removed_slots | set(added_or_mutated.keys())
        for s_idx in to_remove:
            old_voxels = b_vox.pop(s_idx, None)
            if old_voxels is None:
                continue
            masks.pop(s_idx, None)
            old_adj = adj.pop(s_idx, None)
            if old_adj:
                for nb in old_adj:
                    nb_adj = adj.get(nb)
                    if nb_adj is not None:
                        nb_adj.discard(s_idx)
                    recompute_slots.add(nb)
            old_att = att.pop(s_idx, None)
            if old_att:
                for nb in old_att:
                    nb_att = att.get(nb)
                    if nb_att is not None:
                        nb_att.discard(s_idx)
            for coord in old_voxels:
                affected_voxels.add(coord)
                prev_owner, new_owner = self._remove_voxel_slot(coord, s_idx)
                if prev_owner is not None and prev_owner != s_idx:
                    recompute_slots.add(prev_owner)
                if new_owner is not None:
                    recompute_slots.add(new_owner)

        # 2. Insert new state for all added and mutated non-deco slots.
        for s_idx, rec in added_or_mutated.items():
            if "decoration" in rec.roles:
                continue
            voxels = block_local_voxels(rec)
            b_vox[s_idx] = voxels
            adj[s_idx] = set()
            att[s_idx] = set()
            masks[s_idx] = _attach_mask(rec.attach_directions, rec.rotation_index)
            recompute_slots.add(s_idx)
            for coord in voxels:
                affected_voxels.add(coord)
                prev_owner, new_owner = self._add_voxel_slot(coord, s_idx)
                if prev_owner is not None:
                    recompute_slots.add(prev_owner)
                recompute_slots.add(new_owner)

        # 3. Collect all 6-neighbors of affected voxels.
        for vx, vy, vz in affected_voxels:
            owner = v2b.get((vx, vy, vz))
            if owner is not None:
                recompute_slots.add(owner)
            for dx, dy, dz, _, _ in _CARDINAL_6_DIRS:
                nb = v2b.get((vx + dx, vy + dy, vz + dz))
                if nb is not None:
                    recompute_slots.add(nb)

        # 4. Keep only live graph nodes and recompute their incident edges cleanly.
        live_recompute = {s for s in recompute_slots if s in b_vox}
        for s_idx in live_recompute:
            cur_adj = adj[s_idx]
            for nb in cur_adj:
                nb_adj = adj.get(nb)
                if nb_adj is not None:
                    nb_adj.discard(s_idx)
            cur_adj.clear()
            cur_att = att[s_idx]
            for nb in cur_att:
                nb_att = att.get(nb)
                if nb_att is not None:
                    nb_att.discard(s_idx)
            cur_att.clear()

        for s_idx in live_recompute:
            mask_s = masks[s_idx]
            adj_s = adj[s_idx]
            att_s = att[s_idx]
            for vx, vy, vz in b_vox[s_idx]:
                if v2b.get((vx, vy, vz)) != s_idx:
                    continue
                for dx, dy, dz, bit_self, bit_other in _CARDINAL_6_DIRS:
                    nb = v2b.get((vx + dx, vy + dy, vz + dz))
                    if nb is not None and nb != s_idx:
                        adj_s.add(nb)
                        adj[nb].add(s_idx)
                        if (mask_s & bit_self) and (masks[nb] & bit_other):
                            att_s.add(nb)
                            att[nb].add(s_idx)

        return live_recompute, affected_voxels


class IncrementalWorkspaceLint:
    """Persistent incremental vulnerability linter attached to a `BlueprintWorkspace`."""

    def __init__(self, workspace: BlueprintWorkspace) -> None:
        self.workspace = workspace
        self._initialized = False
        self._synced_revision = -1

        # Read baseline ItemDictionary once (no raw materialization / deep copy).
        self._orig_guid_to_id: dict[str, int] = {}
        max_item_id = 0
        raw_item_dict = workspace.original_raw.get("ItemDictionary")
        if isinstance(raw_item_dict, dict):
            for k, v in raw_item_dict.items():
                try:
                    int_k = int(k)
                except (TypeError, ValueError):
                    continue
                if int_k > max_item_id:
                    max_item_id = int_k
                guid_str = str(v)
                prev_k = self._orig_guid_to_id.get(guid_str)
                if prev_k is None or int_k < prev_k:
                    self._orig_guid_to_id[guid_str] = int_k
        self._orig_max_item_id = max_item_id

        self._world_transforms: list[tuple[Vec3, Quat]] = []
        self._slot_records: list[list[BlockRecord | None]] = []
        self._audited_counts: dict[str, int] = {
            "heart": 0,
            "volatile": 0,
            "weapons": 0,
            "engines": 0,
        }
        self._role_slots: dict[str, set[tuple[int, int]]] = {
            "heart": set(),
            "volatile": set(),
            "weapon": set(),
            "engine": set(),
        }
        self._slot_world_voxels: dict[tuple[int, int], list[tuple[int, int, int]]] = {}
        self._heart_world_voxels: dict[tuple[int, int, int], set[tuple[int, int]]] = {}
        self._volatile_world_voxels: dict[tuple[int, int, int], set[tuple[int, int]]] = {}

        self._global_armor: _PersistentArmorGrid | None = None
        self._local_armors: dict[int, _PersistentArmorGrid] = {}
        self._graphs: dict[int, _PersistentConstructGraph] = {}

        # Per-volatile cached proximity: (same_construct_hearts, cross_construct_hearts, same_construct_engines)
        self._vol_prox_cache: dict[
            tuple[int, int],
            tuple[list[tuple[int, int]], list[tuple[int, int]], list[tuple[int, int]]],
        ] = {}
        self._dirty_vol_slots: set[tuple[int, int]] = set()
        self._dirty_world_voxels: set[tuple[int, int, int]] = set()
        self._dirty_local_voxels: dict[int, set[tuple[int, int, int]]] = {}

        self._structure_dirty: bool = True
        self._cached_structure: StructuralAnalysis | None = None

        self._geom_or_logic_dirty: bool = False
        self._paint_changed_slots: dict[int, set[int]] = {}
        self._name_changed: bool = False
        self._pending_armor_voxels_patched: int = 0
        self._pending_graph_blocks_patched: int = 0

        self._last_revision: int = -1
        self._last_opts_json: str | None = None
        self._last_lint: _IncrementalLoadedLint | None = None
        self._last_bp_instances: dict[str, Any] | None = None
        self._last_slot_to_inst: dict[tuple[int, int], int] = {}

        self.last_lint_stats: dict[str, Any] = {}
        self._geom_initialized: bool = False
        self._geom_voxel_map: list[dict[tuple[int, int, int], int]] = []
        self._geom_slot_voxels: dict[tuple[int, int], list[tuple[int, int, int]]] = {}
        self._geom_blocks_by_slot: list[dict[int, BlockRecord]] = []
        self._geom_proj_cache: dict[
            tuple[str, int],
            tuple[dict[str, Any], dict[tuple[tuple[int, int, int], str], float]],
        ] = {}
        self._geom_slot_proj: list[dict[int, dict[str, Any]]] = []
        self._geom_slot_cov: list[dict[int, dict[tuple[tuple[int, int, int], str], float]]] = []
        self._geom_sloped_slots: list[set[int]] = []
        self._geom_rules_available_slots: set[tuple[int, int]] = set()
        self._geom_findings_cache: dict[tuple[int, int], list[dict[str, Any]]] = {}
        self._geom_dirty_slots: set[tuple[int, int]] = set()
        self._geom_bbox: dict[int, tuple[int, int, int, int, int, int] | None] = {}
        self._geom_bbox_dirty: set[int] = set()
        self._geom_solve_cache: dict[tuple[Any, ...], dict[str, Any]] = {}

    def _make_record_from_fields(
        self,
        cs: _ConstructState,
        slot_idx: int,
        block_id: int,
        guid: str | None,
        pos: tuple[int, int, int],
        rot: int,
        color: int,
    ) -> BlockRecord:
        info = self.workspace._get_item_info(guid)
        wx, wy, wz, _, _, _, _ = _block_world_center_and_geom(cs, info, pos, rot)
        safe_blr = rot if 0 <= rot < 24 else 0
        safe_color = color if -2147483648 <= color <= 2147483647 else 0
        if info is not None:
            item = info.item
            return BlockRecord(
                construct_index=cs.index,
                construct_name=cs.name,
                block_index=slot_idx,
                block_id=block_id,
                guid=guid,
                mesh_guid=item.mesh_guid,
                display_name=item.display_name,
                raw_name=item.raw_name,
                category=item.category,
                category_label=item.category_label,
                material_group=item.material_group,
                local_position=[int(pos[0]), int(pos[1]), int(pos[2])],
                world_center=[round(wx, 4), round(wy, 4), round(wz, 4)],
                rotation_index=safe_blr,
                color_index=safe_color,
                size_neg=[int(item.size_neg[0]), int(item.size_neg[1]), int(item.size_neg[2])],
                size_pos=[int(item.size_pos[0]), int(item.size_pos[1]), int(item.size_pos[2])],
                voxel_count=int(item.voxel_count),
                cost=round(float(item.cost), 4),
                weight=round(float(item.weight), 4),
                health=round(float(item.health), 4),
                armour_class=round(float(item.armour_class), 4),
                flags=item.flags,
                attach_directions=item.attach_directions,
                mapped=True,
                class_name=item.class_name,
                roles=list(item.roles),
                mirror_lateral_guid=item.mirror_lateral_guid,
                mirror_vertical_guid=item.mirror_vertical_guid,
            )
        return BlockRecord(
            construct_index=cs.index,
            construct_name=cs.name,
            block_index=slot_idx,
            block_id=block_id,
            guid=guid,
            mesh_guid=None,
            display_name=f"Unmapped ({guid[:8]})" if guid else f"Unmapped (ID {block_id})",
            raw_name=guid or f"id_{block_id}",
            category=UNMAPPED_CATEGORY,
            category_label=UNMAPPED_CATEGORY,
            material_group=UNMAPPED_CATEGORY,
            local_position=[int(pos[0]), int(pos[1]), int(pos[2])],
            world_center=[round(wx, 4), round(wy, 4), round(wz, 4)],
            rotation_index=safe_blr,
            color_index=safe_color,
            size_neg=[0, 0, 0],
            size_pos=[0, 0, 0],
            voxel_count=1,
            cost=0.0,
            weight=0.0,
            health=0.0,
            armour_class=0.0,
            flags=dict(DEFAULT_FLAGS),
            attach_directions=dict(DEFAULT_ATTACH),
            mapped=False,
            class_name="",
            roles=[],
            mirror_lateral_guid=None,
            mirror_vertical_guid=None,
        )

    def _register_role_record(self, c_idx: int, slot_idx: int, rec: BlockRecord) -> None:
        roles = rec.roles
        if not roles or "decoration" in roles:
            return
        key = (c_idx, slot_idx)
        if "heart" in roles:
            self._audited_counts["heart"] += 1
            self._role_slots["heart"].add(key)
        if "volatile" in roles:
            self._audited_counts["volatile"] += 1
            self._role_slots["volatile"].add(key)
        if "weapon" in roles:
            self._audited_counts["weapons"] += 1
            self._role_slots["weapon"].add(key)
        if "engine" in roles:
            self._audited_counts["engines"] += 1
            self._role_slots["engine"].add(key)

    def _unregister_role_record(self, c_idx: int, slot_idx: int, rec: BlockRecord) -> None:
        roles = rec.roles
        if not roles or "decoration" in roles:
            return
        key = (c_idx, slot_idx)
        if "heart" in roles:
            self._audited_counts["heart"] -= 1
            self._role_slots["heart"].discard(key)
        if "volatile" in roles:
            self._audited_counts["volatile"] -= 1
            self._role_slots["volatile"].discard(key)
        if "weapon" in roles:
            self._audited_counts["weapons"] -= 1
            self._role_slots["weapon"].discard(key)
        if "engine" in roles:
            self._audited_counts["engines"] -= 1
            self._role_slots["engine"].discard(key)

    def _index_world_voxels(self, c_idx: int, slot_idx: int, rec: BlockRecord) -> list[tuple[int, int, int]]:
        w_pos, w_rot = self._world_transforms[c_idx]
        w_voxels = block_world_voxels(rec, w_pos, w_rot)
        key = (c_idx, slot_idx)
        self._slot_world_voxels[key] = w_voxels
        roles = rec.roles
        if "heart" in roles:
            hw = self._heart_world_voxels
            for wv in w_voxels:
                s = hw.get(wv)
                if s is None:
                    hw[wv] = {key}
                else:
                    s.add(key)
        if "volatile" in roles:
            vw = self._volatile_world_voxels
            for wv in w_voxels:
                s = vw.get(wv)
                if s is None:
                    vw[wv] = {key}
                else:
                    s.add(key)
        return w_voxels

    def _unindex_world_voxels(self, c_idx: int, slot_idx: int, rec: BlockRecord) -> list[tuple[int, int, int]]:
        key = (c_idx, slot_idx)
        w_voxels = self._slot_world_voxels.pop(key, None)
        if w_voxels is None:
            w_pos, w_rot = self._world_transforms[c_idx]
            w_voxels = block_world_voxels(rec, w_pos, w_rot)
        roles = rec.roles
        if "heart" in roles:
            hw = self._heart_world_voxels
            for wv in w_voxels:
                s = hw.get(wv)
                if s is not None:
                    s.discard(key)
                    if not s:
                        del hw[wv]
        if "volatile" in roles:
            vw = self._volatile_world_voxels
            for wv in w_voxels:
                s = vw.get(wv)
                if s is not None:
                    s.discard(key)
                    if not s:
                        del vw[wv]
        return w_voxels

    def _make_armor_voxel(self, c_idx: int, slot_idx: int, rec: BlockRecord) -> ArmorVoxel:
        return ArmorVoxel(
            global_index=_stable_id(c_idx, slot_idx),
            construct_index=c_idx,
            block_index=slot_idx,
            is_armor="armor" in rec.roles,
            armour_class=_finite_float(rec.armour_class, 0.0),
            material_group=rec.material_group or "",
            display_name=rec.display_name or "",
        )

    def _init_from_workspace(self) -> None:
        ws = self.workspace
        self._world_transforms = [
            (
                (float(cs.world_pos[0]), float(cs.world_pos[1]), float(cs.world_pos[2])),
                quat_normalize(cs.world_rot),
            )
            for cs in ws._constructs
        ]
        self._slot_records = []
        self._audited_counts = {"heart": 0, "volatile": 0, "weapons": 0, "engines": 0}
        self._role_slots = {"heart": set(), "volatile": set(), "weapon": set(), "engine": set()}
        self._slot_world_voxels.clear()
        self._heart_world_voxels.clear()
        self._volatile_world_voxels.clear()
        self._global_armor = None
        self._local_armors.clear()
        self._graphs.clear()
        self._vol_prox_cache.clear()
        self._dirty_vol_slots.clear()
        self._dirty_world_voxels.clear()
        self._dirty_local_voxels.clear()
        self._structure_dirty = True
        self._cached_structure = None
        self._geom_or_logic_dirty = False
        self._paint_changed_slots.clear()
        self._name_changed = False
        self._pending_armor_voxels_patched = 0
        self._pending_graph_blocks_patched = 0
        self._geom_initialized = False
        self._geom_voxel_map.clear()
        self._geom_slot_voxels.clear()
        self._geom_blocks_by_slot.clear()
        self._geom_proj_cache.clear()
        self._geom_slot_proj.clear()
        self._geom_slot_cov.clear()
        self._geom_sloped_slots.clear()
        self._geom_rules_available_slots.clear()
        self._geom_findings_cache.clear()
        self._geom_dirty_slots.clear()
        self._geom_bbox.clear()
        self._geom_bbox_dirty.clear()
        self._geom_solve_cache.clear()

        for c_idx, cs in enumerate(ws._constructs):
            recs: list[BlockRecord | None] = [None] * len(cs.slots)
            for slot_idx, blk in enumerate(cs.slots):
                if blk is None:
                    continue
                rec = self._make_record_from_fields(
                    cs,
                    slot_idx,
                    blk.block_id,
                    blk.guid,
                    blk.position,
                    blk.rotation_index,
                    blk.color_index,
                )
                recs[slot_idx] = rec
                if "decoration" not in rec.roles:
                    self._register_role_record(c_idx, slot_idx, rec)
                    self._index_world_voxels(c_idx, slot_idx, rec)
            self._slot_records.append(recs)

        self._dirty_vol_slots.update(self._role_slots["volatile"])
        self._initialized = True
        self._synced_revision = ws.revision

    def _ensure_global_armor(self) -> _PersistentArmorGrid:
        if self._global_armor is not None:
            return self._global_armor
        pa = _PersistentArmorGrid()
        for c_idx, recs in enumerate(self._slot_records):
            for slot_idx, rec in enumerate(recs):
                if rec is None or "decoration" in rec.roles:
                    continue
                av = self._make_armor_voxel(c_idx, slot_idx, rec)
                w_voxels = self._slot_world_voxels.get((c_idx, slot_idx))
                if w_voxels is None:
                    w_pos, w_rot = self._world_transforms[c_idx]
                    w_voxels = block_world_voxels(rec, w_pos, w_rot)
                    self._slot_world_voxels[(c_idx, slot_idx)] = w_voxels
                for wv in w_voxels:
                    pa.add_voxel(wv, av)
        self._global_armor = pa
        return pa

    def _ensure_local_armor(self, c_idx: int) -> _PersistentArmorGrid:
        pa = self._local_armors.get(c_idx)
        if pa is not None:
            return pa
        pa = _PersistentArmorGrid()
        if 0 <= c_idx < len(self._slot_records):
            for slot_idx, rec in enumerate(self._slot_records[c_idx]):
                if rec is None or "decoration" in rec.roles:
                    continue
                av = self._make_armor_voxel(c_idx, slot_idx, rec)
                for lv in block_local_voxels(rec):
                    pa.add_voxel(lv, av)
        self._local_armors[c_idx] = pa
        return pa

    def _ensure_graph(self, c_idx: int) -> _PersistentConstructGraph:
        pg = self._graphs.get(c_idx)
        if pg is not None:
            return pg
        pg = _PersistentConstructGraph(c_idx)
        if 0 <= c_idx < len(self._slot_records):
            pg.init_from_records(self._slot_records[c_idx])
        self._graphs[c_idx] = pg
        return pg

    def _ensure_geom_initialized(self) -> None:
        if self._geom_initialized:
            return
        catalog = self.workspace.catalog
        n_c = len(self._slot_records)
        self._geom_voxel_map = [{} for _ in range(n_c)]
        self._geom_slot_voxels.clear()
        self._geom_blocks_by_slot = [{} for _ in range(n_c)]
        self._geom_slot_proj = [{} for _ in range(n_c)]
        self._geom_slot_cov = [{} for _ in range(n_c)]
        self._geom_sloped_slots = [set() for _ in range(n_c)]
        self._geom_rules_available_slots.clear()
        self._geom_findings_cache.clear()
        self._geom_dirty_slots.clear()
        self._geom_bbox.clear()
        self._geom_bbox_dirty.clear()
        self._geom_solve_cache.clear()

        for c_idx, recs in enumerate(self._slot_records):
            vmap = self._geom_voxel_map[c_idx]
            bmap = self._geom_blocks_by_slot[c_idx]
            pmap = self._geom_slot_proj[c_idx]
            cmap = self._geom_slot_cov[c_idx]
            sloped = self._geom_sloped_slots[c_idx]
            for slot_idx, rec in enumerate(recs):
                if rec is None or "decoration" in rec.roles:
                    continue
                bmap[slot_idx] = rec
                l_voxels = block_local_voxels(rec)
                self._geom_slot_voxels[(c_idx, slot_idx)] = l_voxels
                for lv in l_voxels:
                    vmap[lv] = slot_idx
                item = catalog.get(rec.guid) if rec.guid else None
                if _is_geom_eligible_item(item) and "subconstruct_mount" not in rec.roles:
                    geo, cov_map = _get_projected_geom_and_cov(item, rec.rotation_index, catalog, self._geom_proj_cache)
                    pmap[slot_idx] = geo
                    cmap[slot_idx] = cov_map
                    if geo.get("geometry_source") == "obj_mesh" and geo.get("sloped_normals"):
                        sloped.add(slot_idx)
                        self._geom_rules_available_slots.add((c_idx, slot_idx))
                        self._geom_dirty_slots.add((c_idx, slot_idx))
            self._geom_bbox[c_idx] = _compute_voxel_bbox(vmap)

        self._geom_initialized = True

    def _geom_mark_neighbors_dirty(self, c_idx: int, affected_voxels: set[tuple[int, int, int]]) -> None:
        if not affected_voxels or c_idx >= len(self._geom_voxel_map):
            return
        vmap = self._geom_voxel_map[c_idx]
        sloped = self._geom_sloped_slots[c_idx]
        if not sloped:
            return
        dirty = self._geom_dirty_slots
        for vx, vy, vz in affected_voxels:
            owner = vmap.get((vx, vy, vz))
            if owner is not None and owner in sloped:
                dirty.add((c_idx, owner))
            for dx, dy, dz in _GEOM_CARDINAL_DELTAS:
                nx, ny, nz = vx + dx, vy + dy, vz + dz
                nb = vmap.get((nx, ny, nz))
                if nb is not None:
                    if nb in sloped:
                        dirty.add((c_idx, nb))
                else:
                    # 1-air-step lookahead so sealing/opening a 1m HESH/HEAT air gap updates adjacent slopes.
                    for dx2, dy2, dz2 in _GEOM_CARDINAL_DELTAS:
                        nb2 = vmap.get((nx + dx2, ny + dy2, nz + dz2))
                        if nb2 is not None and nb2 in sloped:
                            dirty.add((c_idx, nb2))

    def on_construct_tree_changed(self) -> None:
        """Reset all persistent lint state when the workspace `SCs` tree topology changes.

        The next `compute_lint()` call will cleanly re-initialize from live `ws._constructs`,
        and any previously returned `_IncrementalLoadedLint` snapshots will fall back safely
        to their immutable `_WorkspaceBlueprintProxy` grids.
        """
        self._initialized = False
        self._last_lint = None
        self._last_revision = -1
        self._last_opts_json = None
        self._last_bp_instances = None
        self._last_slot_to_inst.clear()
        self._synced_revision = -1
        self._global_armor = None
        self._local_armors.clear()
        self._graphs.clear()
        self._cached_structure = None
        self._structure_dirty = True
        self._geom_initialized = False

    def on_workspace_change(
        self,
        construct_index: int | None,
        removed_slots: list[tuple[int, BlockSnap]],
        added_slots: list[tuple[int, BlockSnap]],
        mutated_slots: list[tuple[int, BlockSnap, BlockSnap]],
        name_changed: bool = False,
    ) -> None:
        """Incrementally patch persistent grids, graphs, and invalidation sets for a workspace change."""
        if not self._initialized:
            return

        if construct_index is None:
            self._name_changed = True
            self._synced_revision = self.workspace.revision
            return

        if not removed_slots and not added_slots:
            if not mutated_slots or all(_is_paint_only_mutation(o, n) for _, o, n in mutated_slots):
                recs = self._slot_records[construct_index]
                painted = self._paint_changed_slots.setdefault(construct_index, set())
                for slot_idx, _old_snap, new_snap in mutated_slots:
                    if 0 <= slot_idx < len(recs):
                        rec = recs[slot_idx]
                        if rec is not None:
                            new_color = new_snap[5]
                            safe_color = new_color if -2147483648 <= new_color <= 2147483647 else 0
                            recs[slot_idx] = _clone_block_record(rec, color_index=safe_color)
                            painted.add(slot_idx)
                if name_changed:
                    self._name_changed = True
                self._synced_revision = self.workspace.revision
                return

        self._geom_or_logic_dirty = True
        if name_changed:
            self._name_changed = True

        c_idx = construct_index
        cs = self.workspace._constructs[c_idx]
        recs = self._slot_records[c_idx]

        paint_mutated: list[tuple[int, BlockSnap, BlockSnap]] = []
        geom_mutated: list[tuple[int, BlockSnap, BlockSnap]] = []
        for item in mutated_slots:
            if _is_paint_only_mutation(item[1], item[2]):
                paint_mutated.append(item)
            else:
                geom_mutated.append(item)

        global_armor = self._global_armor
        local_armor = self._local_armors.get(c_idx)
        dirty_local = self._dirty_local_voxels.setdefault(c_idx, set())
        changed_world_voxels_this_call: set[tuple[int, int, int]] = set()
        graph_removed: set[int] = set()
        graph_added: dict[int, BlockRecord] = {}
        geom_affected_voxels: set[tuple[int, int, int]] = set()
        geom_active = self._geom_initialized and c_idx < len(self._geom_voxel_map)
        geom_vmap = self._geom_voxel_map[c_idx] if geom_active else None
        geom_bmap = self._geom_blocks_by_slot[c_idx] if geom_active else None
        geom_pmap = self._geom_slot_proj[c_idx] if geom_active else None
        geom_cmap = self._geom_slot_cov[c_idx] if geom_active else None
        geom_sloped = self._geom_sloped_slots[c_idx] if geom_active else None

        # Phase 1: Remove old state for all removed slots and geometry-mutated slots.
        slots_to_remove: list[int] = [s for s, _ in removed_slots] + [s for s, _, _ in geom_mutated]
        removed_only_set = {s for s, _ in removed_slots}
        for slot_idx in slots_to_remove:
            if slot_idx < 0 or slot_idx >= len(recs):
                continue
            old_rec = recs[slot_idx]
            if old_rec is None:
                continue
            key = (c_idx, slot_idx)
            old_is_deco = "decoration" in old_rec.roles
            if not old_is_deco:
                self._unregister_role_record(c_idx, slot_idx, old_rec)
                old_w_voxels = self._unindex_world_voxels(c_idx, slot_idx, old_rec)
                self._vol_prox_cache.pop(key, None)
                self._dirty_vol_slots.discard(key)

                if global_armor is not None:
                    global_armor.evict_profile(key)
                    for wv in old_w_voxels:
                        global_armor.remove_voxel(wv, c_idx, slot_idx)
                        self._pending_armor_voxels_patched += 1
                self._dirty_world_voxels.update(old_w_voxels)
                changed_world_voxels_this_call.update(old_w_voxels)

                old_l_voxels = self._geom_slot_voxels.pop(key, None) if geom_active else None
                if old_l_voxels is None:
                    old_l_voxels = block_local_voxels(old_rec)
                if local_armor is not None:
                    local_armor.evict_profile(key)
                    for lv in old_l_voxels:
                        local_armor.remove_voxel(lv, c_idx, slot_idx)
                        self._pending_armor_voxels_patched += 1
                dirty_local.update(old_l_voxels)

                if geom_active:
                    assert geom_vmap is not None and geom_bmap is not None
                    assert geom_pmap is not None and geom_cmap is not None and geom_sloped is not None
                    bbox = self._geom_bbox.get(c_idx)
                    for lv in old_l_voxels:
                        if geom_vmap.get(lv) == slot_idx:
                            del geom_vmap[lv]
                        if bbox is not None and (
                            lv[0] <= bbox[0] or lv[0] >= bbox[1]
                            or lv[1] <= bbox[2] or lv[1] >= bbox[3]
                            or lv[2] <= bbox[4] or lv[2] >= bbox[5]
                        ):
                            self._geom_bbox_dirty.add(c_idx)
                    geom_bmap.pop(slot_idx, None)
                    geom_pmap.pop(slot_idx, None)
                    geom_cmap.pop(slot_idx, None)
                    geom_sloped.discard(slot_idx)
                    self._geom_rules_available_slots.discard(key)
                    self._geom_findings_cache.pop(key, None)
                    self._geom_dirty_slots.discard(key)
                    geom_affected_voxels.update(old_l_voxels)

                graph_removed.add(slot_idx)
                if c_idx == 0:
                    self._structure_dirty = True
            if slot_idx in removed_only_set:
                recs[slot_idx] = None

        # Phase 2: Insert new state for all added slots and geometry-mutated slots.
        to_insert: list[tuple[int, BlockSnap]] = list(added_slots) + [
            (s, new_snap) for s, _, new_snap in geom_mutated
        ]
        catalog = self.workspace.catalog
        for slot_idx, new_snap in to_insert:
            if slot_idx >= len(recs):
                recs.extend([None] * (slot_idx + 1 - len(recs)))
            _, bid, guid, pos, rot, color, _ = new_snap
            new_rec = self._make_record_from_fields(cs, slot_idx, bid, guid, pos, rot, color)
            recs[slot_idx] = new_rec
            key = (c_idx, slot_idx)
            new_is_deco = "decoration" in new_rec.roles
            if not new_is_deco:
                self._register_role_record(c_idx, slot_idx, new_rec)
                new_w_voxels = self._index_world_voxels(c_idx, slot_idx, new_rec)
                if "volatile" in new_rec.roles:
                    self._dirty_vol_slots.add(key)

                av = self._make_armor_voxel(c_idx, slot_idx, new_rec)
                if global_armor is not None:
                    for wv in new_w_voxels:
                        global_armor.add_voxel(wv, av)
                        self._pending_armor_voxels_patched += 1
                self._dirty_world_voxels.update(new_w_voxels)
                changed_world_voxels_this_call.update(new_w_voxels)

                new_l_voxels = block_local_voxels(new_rec)
                if local_armor is not None:
                    for lv in new_l_voxels:
                        local_armor.add_voxel(lv, av)
                        self._pending_armor_voxels_patched += 1
                dirty_local.update(new_l_voxels)

                if geom_active:
                    assert geom_vmap is not None and geom_bmap is not None
                    assert geom_pmap is not None and geom_cmap is not None and geom_sloped is not None
                    geom_bmap[slot_idx] = new_rec
                    self._geom_slot_voxels[key] = new_l_voxels
                    bbox = self._geom_bbox.get(c_idx)
                    for lv in new_l_voxels:
                        geom_vmap[lv] = slot_idx
                        if bbox is None:
                            bbox = (lv[0], lv[0], lv[1], lv[1], lv[2], lv[2])
                        else:
                            bbox = (
                                min(bbox[0], lv[0]), max(bbox[1], lv[0]),
                                min(bbox[2], lv[1]), max(bbox[3], lv[1]),
                                min(bbox[4], lv[2]), max(bbox[5], lv[2]),
                            )
                    self._geom_bbox[c_idx] = bbox
                    item = catalog.get(new_rec.guid) if new_rec.guid else None
                    if _is_geom_eligible_item(item) and "subconstruct_mount" not in new_rec.roles:
                        geo, cov_map = _get_projected_geom_and_cov(
                            item, new_rec.rotation_index, catalog, self._geom_proj_cache
                        )
                        geom_pmap[slot_idx] = geo
                        geom_cmap[slot_idx] = cov_map
                        if geo.get("geometry_source") == "obj_mesh" and geo.get("sloped_normals"):
                            geom_sloped.add(slot_idx)
                            self._geom_rules_available_slots.add(key)
                            self._geom_dirty_slots.add(key)
                    geom_affected_voxels.update(new_l_voxels)

                graph_added[slot_idx] = new_rec
                if c_idx == 0:
                    self._structure_dirty = True

        if geom_active and geom_affected_voxels:
            self._geom_mark_neighbors_dirty(c_idx, geom_affected_voxels)

        # Phase 3: Patch persistent ConstructGraph for `c_idx` (if initialized) and flag adjacent volatiles.
        if graph_removed or graph_added:
            pgraph = self._graphs.get(c_idx)
            if pgraph is not None:
                recomputed_slots, _ = pgraph.patch(graph_removed, graph_added)
                self._pending_graph_blocks_patched += len(recomputed_slots)
                vol_slots = self._role_slots["volatile"]
                for s_idx in recomputed_slots:
                    key = (c_idx, s_idx)
                    if key in vol_slots:
                        self._dirty_vol_slots.add(key)

        # Flag any volatile block (same-construct or cross-construct) within <= 1.5m world distance of changed voxels.
        if changed_world_voxels_this_call and self._volatile_world_voxels:
            vw = self._volatile_world_voxels
            dirty_vols = self._dirty_vol_slots
            for wx, wy, wz in changed_world_voxels_this_call:
                for ox, oy, oz in _CROSS_OFFSETS:
                    hits = vw.get((wx + ox, wy + oy, wz + oz))
                    if hits:
                        dirty_vols.update(hits)

        # Phase 4: Apply any paint-only mutations that accompanied geometry mutations.
        for slot_idx, _old_snap, new_snap in paint_mutated:
            if 0 <= slot_idx < len(recs):
                rec = recs[slot_idx]
                if rec is not None:
                    new_color = new_snap[5]
                    safe_color = new_color if -2147483648 <= new_color <= 2147483647 else 0
                    recs[slot_idx] = _clone_block_record(rec, color_index=safe_color)

        self._synced_revision = self.workspace.revision

    def _compute_effective_block_id_overrides(self) -> list[dict[int, int] | None]:
        """Match `apply_construct_mutations_to_raw` BlockId allocation without materializing raw JSON."""
        ws = self.workspace
        num_constructs = len(ws._constructs)
        if not any(cs.edit_count > 0 or getattr(cs, "is_attached", False) for cs in ws._constructs):
            return [None] * num_constructs

        guid_to_id = dict(self._orig_guid_to_id)
        next_id = self._orig_max_item_id + 1
        overrides_per_c: list[dict[int, int] | None] = [None] * num_constructs

        for c_idx, cs in enumerate(ws._constructs):
            is_attached = getattr(cs, "is_attached", False)
            if cs.edit_count <= 0 and not is_attached:
                continue
            if is_attached and cs.item_guid and cs.item_guid not in guid_to_id:
                guid_to_id[cs.item_guid] = next_id
                next_id += 1
            recs = self._slot_records[c_idx]
            dense_idx = 0
            c_over: dict[int, int] = {}
            for rec in recs:
                if rec is None:
                    continue
                if rec.guid is not None:
                    eff_id = guid_to_id.get(rec.guid)
                    if eff_id is None:
                        eff_id = next_id
                        next_id += 1
                        guid_to_id[rec.guid] = eff_id
                    if eff_id != rec.block_id:
                        c_over[dense_idx] = eff_id
                dense_idx += 1
            if c_over:
                overrides_per_c[c_idx] = c_over
        return overrides_per_c

    def _build_compacted_instances_and_maps(
        self,
    ) -> tuple[
        dict[str, Any],
        list[tuple[int, int]],
        list[int],
        dict[tuple[int, int], int],
        dict[tuple[int, int], int],
        list[_CompactedConstructBlocks],
    ]:
        ws = self.workspace
        get_info = ws._get_item_info
        bid_overrides = self._compute_effective_block_id_overrides()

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
        occluded_flags: list[int] = []

        instance_to_cb: list[tuple[int, int]] = []
        instance_to_stable_id: list[int] = []
        slot_to_inst: dict[tuple[int, int], int] = {}
        slot_to_dense_b: dict[tuple[int, int], int] = {}
        compacted_constructs: list[_CompactedConstructBlocks] = []

        inst_idx = 0
        for c_idx, cs in enumerate(ws._constructs):
            palette = cs.palette
            recs = self._slot_records[c_idx]
            slots = cs.slots
            live_recs: list[BlockRecord] = []
            dense_b = 0
            for slot_idx, blk in enumerate(slots):
                if blk is None:
                    continue
                rec = recs[slot_idx]
                if rec is None:
                    continue
                live_recs.append(rec)
                info = get_info(blk.guid)
                wx, wy, wz, ax_w, ay_w, az_w, w_quat = _block_world_center_and_geom(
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
                block_indices.append(dense_b)
                occluded_flags.append(blk.occluded)

                key = (c_idx, slot_idx)
                instance_to_cb.append((c_idx, dense_b))
                instance_to_stable_id.append(_stable_id(c_idx, slot_idx))
                slot_to_inst[key] = inst_idx
                slot_to_dense_b[key] = dense_b
                inst_idx += 1
                dense_b += 1

            compacted_constructs.append(
                _CompactedConstructBlocks(c_idx, live_recs, bid_overrides[c_idx])
            )

        bp_instances: dict[str, Any] = {
            "count": inst_idx,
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
            "occluded_flags": occluded_flags,
        }
        return (
            bp_instances,
            instance_to_cb,
            instance_to_stable_id,
            slot_to_inst,
            slot_to_dense_b,
            compacted_constructs,
        )

    def _fastpath_paint_or_rename(
        self,
        *,
        lint_id: str,
        opts: LintOptions,
        opts_json: str,
    ) -> _IncrementalLoadedLint:
        ws = self.workspace
        prev = self._last_lint
        assert prev is not None and self._last_bp_instances is not None

        bp_instances = dict(self._last_bp_instances)
        if self._paint_changed_slots:
            new_paint = list(bp_instances["paint_colors"])
            get_info = ws._get_item_info
            for c_idx, slot_set in self._paint_changed_slots.items():
                cs = ws._constructs[c_idx]
                palette = cs.palette
                for slot_idx in slot_set:
                    inst_idx = self._last_slot_to_inst.get((c_idx, slot_idx))
                    if inst_idx is None:
                        continue
                    blk = cs.slots[slot_idx]
                    if blk is None:
                        continue
                    info = get_info(blk.guid)
                    lod_rgb = info.lod_rgb if info is not None else _UNMAPPED_LOD_TUPLE
                    p_rgb = _paint_rgb_for(palette, blk.color_index, lod_rgb)
                    off = inst_idx * 3
                    new_paint[off] = p_rgb[0]
                    new_paint[off + 1] = p_rgb[1]
                    new_paint[off + 2] = p_rgb[2]
            bp_instances["paint_colors"] = new_paint
            self._last_bp_instances = bp_instances

        lint_instances = dict(bp_instances)
        lint_instances["lint_severities"] = prev.scene["instances"]["lint_severities"]
        lint_instances["lint_colors"] = prev.scene["instances"]["lint_colors"]

        # Rebuild compacted construct block lists only for painted constructs (or reuse untouched ones).
        prev_blocks = prev.loaded_blueprint.construct_blocks
        if self._paint_changed_slots:
            bid_overrides = self._compute_effective_block_id_overrides()
            new_construct_blocks: list[_CompactedConstructBlocks] = []
            for c_idx, recs in enumerate(self._slot_records):
                if c_idx in self._paint_changed_slots:
                    live_recs = [r for r in recs if r is not None]
                    new_construct_blocks.append(
                        _CompactedConstructBlocks(c_idx, live_recs, bid_overrides[c_idx])
                    )
                else:
                    new_construct_blocks.append(prev_blocks[c_idx])  # type: ignore[arg-type]
        else:
            new_construct_blocks = list(prev_blocks)  # type: ignore[arg-type]

        clean_name = str(ws.name).strip()
        new_scene = dict(prev.scene)
        new_scene["lint_id"] = lint_id
        new_scene["blueprint_id"] = ws.current_blueprint_id
        new_scene["name"] = clean_name
        new_scene["instances"] = lint_instances

        bp_proxy = _WorkspaceBlueprintProxy(
            blueprint_id=ws.current_blueprint_id,
            scene={
                "blueprint_id": ws.current_blueprint_id,
                "name": clean_name,
                "source_path": ws.source_path,
                "game_version": ws._game_version,
                "constructs": new_scene["constructs"],
                "instances": bp_instances,
            },
            construct_blocks=new_construct_blocks,
            construct_world_transforms=self._world_transforms,
        )

        # Acquire `prev._lock` while holding `workspace._lock` (matches strict lock order).
        with prev._lock:
            copied_armor_cache = dict(prev.armor_profile_cache)

        loaded_lint = _IncrementalLoadedLint(
            lint_id=lint_id,
            loaded_blueprint=bp_proxy,  # type: ignore[arg-type]
            scene=new_scene,
            lint_severities=prev.lint_severities,
            findings_by_instance=prev.findings_by_instance,
            instance_to_cb=prev.instance_to_cb,
            include_surrounding_armor=opts.include_surrounding_armor,
            global_armor_grid=None,
            local_armor_grids={},
            armor_profile_cache=copied_armor_cache,
            construct_world_transforms=self._world_transforms if opts.include_surrounding_armor else None,
            _engine=self,
            _grid_revision=ws.revision,
            _instance_to_stable_id=prev._instance_to_stable_id,
        )

        self._paint_changed_slots.clear()
        self._name_changed = False
        self._synced_revision = ws.revision
        self._last_revision = ws.revision
        self._last_opts_json = opts_json
        self._last_lint = loaded_lint
        self.last_lint_stats = {
            "mode": "paint_or_rename_fastpath",
            "rays_recast": 0,
            "volatility_rechecked": 0,
            "structure_recomputed": False,
            "armor_voxels_patched": 0,
            "graph_blocks_patched": 0,
            "revision": ws.revision,
        }
        return loaded_lint

    def compute_lint(self, options: LintOptions | None = None) -> LoadedLint:
        """Compute or incrementally update the exact Tier 3 `LoadedLint` for the live workspace."""
        ws = self.workspace
        opts = (options or LintOptions()).normalized()
        canonical_opts = opts.to_dict()
        opts_json = json.dumps(canonical_opts, sort_keys=True, separators=(",", ":"))
        lint_id = hashlib.sha1(f"{ws.current_blueprint_id}:{opts_json}".encode("utf-8")).hexdigest()[:12]

        # 0. Exact cache hit on (revision, canonical_options)
        if (
            self._initialized
            and self._last_lint is not None
            and self._last_revision == ws.revision
            and self._last_opts_json == opts_json
            and not self._geom_or_logic_dirty
            and not self._paint_changed_slots
            and not self._name_changed
        ):
            self.last_lint_stats = {
                "mode": "cached",
                "rays_recast": 0,
                "volatility_rechecked": 0,
                "structure_recomputed": False,
                "armor_voxels_patched": 0,
                "graph_blocks_patched": 0,
                "revision": ws.revision,
            }
            return self._last_lint

        # 1. Lazy first-time initialization directly from live workspace slots (no raw materialization)
        is_initial = not self._initialized
        if is_initial:
            self._init_from_workspace()

        # 2. Paint-only / rename-only fast path (0 raycasts, 0 graph, 0 Tarjan, 0 rule re-eval)
        if (
            not is_initial
            and self._last_lint is not None
            and self._last_opts_json == opts_json
            and not self._geom_or_logic_dirty
            and (self._paint_changed_slots or self._name_changed)
        ):
            return self._fastpath_paint_or_rename(lint_id=lint_id, opts=opts, opts_json=opts_json)

        armor_voxels_patched = self._pending_armor_voxels_patched
        graph_blocks_patched = self._pending_graph_blocks_patched
        self._pending_armor_voxels_patched = 0
        self._pending_graph_blocks_patched = 0
        self._paint_changed_slots.clear()
        self._name_changed = False
        self._geom_or_logic_dirty = False
        self._synced_revision = ws.revision

        # 3. Flush dirty voxels into lane-indexed armor profile caches across ALL initialized grids
        #    so neither global nor local caches ever go stale across option toggles.
        evicted_global: set[tuple[int, int]] = set()
        if self._dirty_world_voxels:
            if self._global_armor is not None:
                evicted_global = self._global_armor.invalidate_dirty_voxels(self._dirty_world_voxels)
            self._dirty_world_voxels.clear()

        evicted_local: set[tuple[int, int]] = set()
        if self._dirty_local_voxels:
            for c_idx, dirty_lvs in self._dirty_local_voxels.items():
                if not dirty_lvs:
                    continue
                local_pa = self._local_armors.get(c_idx)
                if local_pa is not None:
                    evicted_local.update(local_pa.invalidate_dirty_voxels(dirty_lvs))
            self._dirty_local_voxels.clear()

        # 4. Build compacted dense instances & index maps directly from live workspace slots.
        (
            bp_instances,
            instance_to_cb,
            instance_to_stable_id,
            slot_to_inst,
            slot_to_dense_b,
            compacted_constructs,
        ) = self._build_compacted_instances_and_maps()
        instance_count = len(instance_to_cb)
        bp_summary = ws._get_summary_locked()
        constructs_summary = ws._get_constructs_summary_locked()

        bp_proxy = _WorkspaceBlueprintProxy(
            blueprint_id=ws.current_blueprint_id,
            scene={
                "blueprint_id": ws.current_blueprint_id,
                "name": ws.name,
                "source_path": ws.source_path,
                "game_version": ws._game_version,
                "constructs": constructs_summary,
                "instances": bp_instances,
            },
            construct_blocks=compacted_constructs,
            construct_world_transforms=self._world_transforms,
        )

        # Helper to return a BlockRecord with exact compacted `block_index` for findings.
        def _finding_block(c_idx: int, slot_idx: int) -> BlockRecord:
            dense_b = slot_to_dense_b[(c_idx, slot_idx)]
            return compacted_constructs[c_idx][dense_b]

        rays_recast = 0
        loaded_armor_profile_cache: dict[int, dict[str, dict[str, Any]]] = {}
        world_transforms = self._world_transforms if opts.include_surrounding_armor else None

        def get_armor_profile(c_idx: int, slot_idx: int, rec: BlockRecord) -> dict[str, dict[str, Any]]:
            nonlocal rays_recast
            key = (c_idx, slot_idx)
            inst_idx = slot_to_inst[key]
            pa = self._ensure_global_armor() if opts.include_surrounding_armor else self._ensure_local_armor(c_idx)
            cached = pa.profiles.get(key)
            if cached is not None:
                loaded_armor_profile_cache[inst_idx] = cached
                return cached
            source_voxels = (
                self._slot_world_voxels.get(key)
                if opts.include_surrounding_armor
                else block_local_voxels(rec)
            )
            if source_voxels is None:
                w_pos, w_rot = self._world_transforms[c_idx]
                source_voxels = block_world_voxels(rec, w_pos, w_rot)
                self._slot_world_voxels[key] = source_voxels
            profile = cast_cardinal_armor_rays(
                bp_proxy,  # type: ignore[arg-type]
                rec,
                _stable_id(c_idx, slot_idx),
                pa.grid,
                include_surrounding_armor=opts.include_surrounding_armor,
                transforms=world_transforms,
            )
            pa.store_profile(key, source_voxels, profile)
            loaded_armor_profile_cache[inst_idx] = profile
            rays_recast += 1
            return profile

        all_findings: list[dict[str, Any]] = []
        armor_exposed_slots: set[tuple[int, int]] = set()
        floating_island_finding_members: list[tuple[dict[str, Any], list[int]]] = []
        geometry_rules_available = False
        geom_dirty_evaluated = 0
        if opts.enable_geometry_rules:
            self._ensure_geom_initialized()
            catalog = ws.catalog
            geometry_rules_available = bool(self._geom_rules_available_slots)

            if self._geom_bbox_dirty:
                for dirty_c in self._geom_bbox_dirty:
                    if 0 <= dirty_c < len(self._geom_voxel_map):
                        self._geom_bbox[dirty_c] = _compute_voxel_bbox(self._geom_voxel_map[dirty_c])
                self._geom_bbox_dirty.clear()

            if self._geom_dirty_slots:
                dirty_by_c: dict[int, list[int]] = defaultdict(list)
                for c_idx, slot_idx in self._geom_dirty_slots:
                    dirty_by_c[c_idx].append(slot_idx)
                self._geom_dirty_slots.clear()

                for c_idx, slot_list in dirty_by_c.items():
                    if c_idx >= len(self._geom_voxel_map):
                        continue
                    vmap = self._geom_voxel_map[c_idx]
                    bmap = self._geom_blocks_by_slot[c_idx]
                    pmap = self._geom_slot_proj[c_idx]
                    cmap = self._geom_slot_cov[c_idx]
                    sloped = self._geom_sloped_slots[c_idx]
                    bbox = self._geom_bbox.get(c_idx)
                    air_cache: dict[tuple[int, int, int], bool] = {}

                    def get_cov(s_idx: int, voxel: tuple[int, int, int], face: str, _cmap=cmap) -> float | None:
                        sc = _cmap.get(s_idx)
                        return sc.get((voxel, face)) if sc is not None else None

                    for slot_idx in slot_list:
                        key = (c_idx, slot_idx)
                        rec = bmap.get(slot_idx)
                        if rec is None or slot_idx not in sloped:
                            self._geom_findings_cache.pop(key, None)
                            continue
                        geom_dirty_evaluated += 1
                        templates = _evaluate_geometry_block_raw(
                            rec,
                            vmap,
                            bmap,
                            pmap,
                            get_cov,
                            catalog,
                            slot_index=slot_idx,
                            voxel_bbox=bbox,
                            exterior_air_cache=air_cache,
                            solve_cache=self._geom_solve_cache,
                        )
                        if templates:
                            self._geom_findings_cache[key] = templates
                        else:
                            self._geom_findings_cache.pop(key, None)

            for (c_idx, slot_idx), templates in self._geom_findings_cache.items():
                inst_idx = slot_to_inst.get((c_idx, slot_idx))
                if inst_idx is None:
                    continue
                dense_rec = _finding_block(c_idx, slot_idx)
                for tmpl in templates:
                    rel_insts = [
                        slot_to_inst[(c_idx, rel_slot)]
                        for rel_slot in tmpl["related_slots"]
                        if (c_idx, rel_slot) in slot_to_inst
                    ]
                    all_findings.append(
                        _make_finding(
                            rule_id=tmpl["rule_id"],
                            rule_group=tmpl["rule_group"],
                            severity_code=tmpl["severity_code"],
                            title=tmpl["title"],
                            message=tmpl["message"],
                            caveat=tmpl["caveat"],
                            instance_index=inst_idx,
                            block=dense_rec,
                            related_instance_indices=sorted(set(rel_insts)) if rel_insts else None,
                            suggested_blr=tmpl["suggested_blr"],
                            suggested_guid=tmpl["suggested_guid"],
                        )
                    )

        # 5. Rule Group: "armor"
        if opts.enable_armor_rules and opts.armor_targets:
            enabled_roles = {ARMOR_TARGET_TO_ROLE[t] for t in opts.armor_targets}
            target_keys: set[tuple[int, int]] = set()
            for role in enabled_roles:
                target_keys.update(self._role_slots[role])

            for c_idx, slot_idx in sorted(target_keys):
                rec = self._slot_records[c_idx][slot_idx]
                if rec is None:
                    continue
                inst_idx = slot_to_inst.get((c_idx, slot_idx))
                if inst_idx is None:
                    continue
                roles = set(rec.roles)
                profile = get_armor_profile(c_idx, slot_idx, rec)
                exposed_axes = [
                    axis_key
                    for axis_key, _, _ in CARDINAL_AXES
                    if axis_key in profile and profile[axis_key].get("exposed")
                ]
                is_heart = "heart" in roles
                is_vol_exp = "volatile_explosive" in roles
                caveat = _join_caveats(
                    TURRET_REST_CAVEAT if (c_idx > 0 and opts.include_surrounding_armor) else None,
                    APS_CAVEAT if rec.class_name in APS_CAVEAT_CLASS_NAMES else None,
                )

                if exposed_axes:
                    sev = SEVERITY_CRITICAL if (is_heart or is_vol_exp) else SEVERITY_WARNING
                    armor_exposed_slots.add((c_idx, slot_idx))
                    all_findings.append(
                        _make_finding(
                            rule_id="ARMOR_EXPOSED",
                            rule_group="armor",
                            severity_code=sev,
                            title=f"Exposed {rec.display_name}",
                            message=f"0m solid armor on: {_format_axes(exposed_axes)}.",
                            caveat=caveat,
                            instance_index=inst_idx,
                            block=_finding_block(c_idx, slot_idx),
                            armor_profile=profile,
                        )
                    )
                    continue

                thin_axes: list[tuple[str, int, float]] = []
                for axis_key in HORIZONTAL_AND_TOP_AXES:
                    axis_data = profile.get(axis_key)
                    if axis_data is None:
                        continue
                    solid_m = int(axis_data.get("solid_armor_m", 0))
                    max_ac = float(axis_data.get("max_ac", 0.0))
                    if solid_m < opts.min_armor_m or max_ac < opts.min_armor_ac:
                        thin_axes.append((axis_key, solid_m, max_ac))

                if thin_axes:
                    details = ", ".join(
                        f"{AXIS_LABELS.get(a, a)} ({m}m, max AC {ac:.0f})"
                        for a, m, ac in thin_axes
                    )
                    all_findings.append(
                        _make_finding(
                            rule_id="ARMOR_THIN",
                            rule_group="armor",
                            severity_code=SEVERITY_WARNING,
                            title=f"Thin armor on {rec.display_name}",
                            message=(
                                f"Below {opts.min_armor_m}m / AC {opts.min_armor_ac:.0f} "
                                f"threshold on: {details}."
                            ),
                            caveat=caveat,
                            instance_index=inst_idx,
                            block=_finding_block(c_idx, slot_idx),
                            armor_profile=profile,
                        )
                    )
                elif is_heart:
                    all_meet_m = all(
                        profile[a].get("solid_armor_m", 0) >= opts.min_armor_m
                        for a in HORIZONTAL_AND_TOP_AXES
                        if a in profile
                    )
                    no_gap_axes = [
                        axis_key
                        for axis_key in HORIZONTAL_AXES
                        if axis_key in profile and int(profile[axis_key].get("air_gap_m", 0)) == 0
                    ]
                    if all_meet_m and no_gap_axes:
                        all_findings.append(
                            _make_finding(
                                rule_id="ARMOR_NO_AIRGAP",
                                rule_group="armor",
                                severity_code=SEVERITY_INFO,
                                title=f"No internal air gap on {rec.display_name}",
                                message=(
                                    f"Solid armor meets {opts.min_armor_m}m threshold, but has 0m "
                                    f"internal air gap on: {_format_axes(no_gap_axes)} (HEAT/HESH spall risk)."
                                ),
                                caveat=caveat,
                                instance_index=inst_idx,
                                block=_finding_block(c_idx, slot_idx),
                                armor_profile=profile,
                            )
                        )

        # 6. Rule Group: "volatility" (incremental proximity + deduplicated VOLATILE_EXPOSED)
        volatility_rechecked_set: set[tuple[int, int]] = set()
        if opts.enable_volatility_rules and self._role_slots["volatile"]:
            live_vol_slots = self._role_slots["volatile"]
            # Re-evaluate proximity ONLY for dirty or not-yet-cached live volatile slots.
            to_recheck_prox = (self._dirty_vol_slots & live_vol_slots) | (
                live_vol_slots - self._vol_prox_cache.keys()
            )
            self._dirty_vol_slots.clear()

            hw = self._heart_world_voxels
            for c_idx, slot_idx in to_recheck_prox:
                rec = self._slot_records[c_idx][slot_idx]
                if rec is None:
                    continue
                key = (c_idx, slot_idx)
                volatility_rechecked_set.add(key)

                pgraph = self._ensure_graph(c_idx)
                neighbors = pgraph.graph.adjacency.get(slot_idx, ())
                c_recs = self._slot_records[c_idx]
                is_vol_exp = "volatile_explosive" in rec.roles

                same_hearts: list[tuple[int, int]] = []
                same_engines: list[tuple[int, int]] = []
                for nb_slot in neighbors:
                    nb_rec = c_recs[nb_slot]
                    if nb_rec is None:
                        continue
                    nb_roles = nb_rec.roles
                    if "heart" in nb_roles:
                        same_hearts.append((c_idx, nb_slot))
                    if is_vol_exp and (
                        "engine" in nb_roles
                        or (nb_rec.class_name == "FuelTank" and "volatile" in nb_roles)
                    ):
                        same_engines.append((c_idx, nb_slot))

                cross_hearts: list[tuple[int, int]] = []
                if hw:
                    cross_seen: set[tuple[int, int]] = set()
                    w_voxels = self._slot_world_voxels.get(key)
                    if w_voxels is None:
                        w_pos, w_rot = self._world_transforms[c_idx]
                        w_voxels = block_world_voxels(rec, w_pos, w_rot)
                        self._slot_world_voxels[key] = w_voxels
                    for vx, vy, vz in w_voxels:
                        for ox, oy, oz in _CROSS_OFFSETS:
                            hits = hw.get((vx + ox, vy + oy, vz + oz))
                            if not hits:
                                continue
                            for h_key in hits:
                                if h_key[0] == c_idx or h_key in cross_seen:
                                    continue
                                cross_seen.add(h_key)
                                cross_hearts.append(h_key)

                self._vol_prox_cache[key] = (same_hearts, cross_hearts, same_engines)

            # Also count volatiles whose armor profile was invalidated in the active grid mode.
            active_evicted = evicted_global if opts.include_surrounding_armor else evicted_local
            volatility_rechecked_set.update(active_evicted & live_vol_slots)

            for c_idx, slot_idx in sorted(live_vol_slots):
                rec = self._slot_records[c_idx][slot_idx]
                if rec is None:
                    continue
                key = (c_idx, slot_idx)
                inst_idx = slot_to_inst.get(key)
                if inst_idx is None:
                    continue
                aps_caveat = APS_CAVEAT if rec.class_name in APS_CAVEAT_CLASS_NAMES else None
                same_hearts, cross_hearts, same_engines = self._vol_prox_cache.get(
                    key, ([], [], [])
                )

                # VOLATILE_NEXT_TO_HEART
                heart_rel: list[int] = []
                heart_names: set[str] = set()
                cross_construct_hit = False
                for hc, hs in same_hearts:
                    h_inst = slot_to_inst.get((hc, hs))
                    h_rec = self._slot_records[hc][hs]
                    if h_inst is not None and h_rec is not None:
                        heart_rel.append(h_inst)
                        heart_names.add(h_rec.display_name)
                if opts.include_surrounding_armor and cross_hearts:
                    for hc, hs in cross_hearts:
                        h_inst = slot_to_inst.get((hc, hs))
                        h_rec = self._slot_records[hc][hs]
                        if h_inst is not None and h_rec is not None:
                            heart_rel.append(h_inst)
                            heart_names.add(f"{h_rec.display_name} ({h_rec.construct_name})")
                            cross_construct_hit = True

                if heart_rel:
                    heart_rel.sort()
                    names_str = ", ".join(sorted(heart_names)[:4])
                    proximity_note = (
                        f"within {CROSS_CONSTRUCT_HEART_DIST_M:.1f}m of"
                        if cross_construct_hit
                        else "adjacent (1m) to"
                    )
                    caveat = _join_caveats(
                        aps_caveat,
                        TURRET_REST_CAVEAT
                        if (
                            cross_construct_hit
                            and (c_idx > 0 or any(instance_to_cb[ri][0] > 0 for ri in heart_rel))
                        )
                        else None,
                    )
                    all_findings.append(
                        _make_finding(
                            rule_id="VOLATILE_NEXT_TO_HEART",
                            rule_group="volatility",
                            severity_code=SEVERITY_CRITICAL,
                            title=f"{rec.display_name} adjacent to heart",
                            message=f"Volatile block is {proximity_note} heart block(s): {names_str}.",
                            caveat=caveat,
                            instance_index=inst_idx,
                            block=_finding_block(c_idx, slot_idx),
                            related_instance_indices=heart_rel,
                        )
                    )

                # VOLATILE_NEXT_TO_ENGINE
                if same_engines:
                    eng_rel: list[int] = []
                    eng_names: set[str] = set()
                    for ec, es in same_engines:
                        e_inst = slot_to_inst.get((ec, es))
                        e_rec = self._slot_records[ec][es]
                        if e_inst is not None and e_rec is not None:
                            eng_rel.append(e_inst)
                            eng_names.add(e_rec.display_name)
                    if eng_rel:
                        eng_rel.sort()
                        names_str = ", ".join(sorted(eng_names)[:4])
                        all_findings.append(
                            _make_finding(
                                rule_id="VOLATILE_NEXT_TO_ENGINE",
                                rule_group="volatility",
                                severity_code=SEVERITY_WARNING,
                                title=f"{rec.display_name} adjacent to engine/fuel",
                                message=f"Explosive volatile block is adjacent (1m) to: {names_str}.",
                                caveat=aps_caveat,
                                instance_index=inst_idx,
                                block=_finding_block(c_idx, slot_idx),
                                related_instance_indices=eng_rel,
                            )
                        )

                # VOLATILE_EXPOSED (deduplicated against ARMOR_EXPOSED)
                if key not in armor_exposed_slots:
                    pa = (
                        self._ensure_global_armor()
                        if opts.include_surrounding_armor
                        else self._ensure_local_armor(c_idx)
                    )
                    was_cached = key in pa.profiles
                    profile = get_armor_profile(c_idx, slot_idx, rec)
                    if not was_cached:
                        volatility_rechecked_set.add(key)
                    exposed_axes = [
                        axis_key
                        for axis_key, _, _ in CARDINAL_AXES
                        if axis_key in profile and profile[axis_key].get("exposed")
                    ]
                    if exposed_axes:
                        caveat = _join_caveats(
                            TURRET_REST_CAVEAT if (c_idx > 0 and opts.include_surrounding_armor) else None,
                            aps_caveat,
                        )
                        all_findings.append(
                            _make_finding(
                                rule_id="VOLATILE_EXPOSED",
                                rule_group="volatility",
                                severity_code=SEVERITY_WARNING,
                                title=f"Exposed volatile block: {rec.display_name}",
                                message=f"Volatile block has 0m solid armor on: {_format_axes(exposed_axes)}.",
                                caveat=caveat,
                                instance_index=inst_idx,
                                block=_finding_block(c_idx, slot_idx),
                                armor_profile=profile,
                            )
                        )

        # 7. Rule Group: "structure" (main hull construct_index == 0 only, selective recompute)
        main_component_blocks = 0
        floating_island_count = 0
        chokepoint_count = 0
        structure_recomputed = False

        if opts.enable_structural_rules and ws._constructs and ws._constructs[0].live_count > 0:
            hull_recs = self._slot_records[0]
            if self._structure_dirty or self._cached_structure is None:
                hull_pgraph = self._ensure_graph(0)
                self._cached_structure = analyze_structure(
                    hull_pgraph.graph,
                    hull_recs,  # type: ignore[arg-type]
                )
                self._structure_dirty = False
                structure_recomputed = True

            analysis = self._cached_structure
            main_component_blocks = len(analysis.main_component)
            floating_island_count = len(analysis.floating_islands)

            for slot_idx in sorted(analysis.articulation_impacts):
                inst_idx = slot_to_inst.get((0, slot_idx))
                if inst_idx is None:
                    continue
                rec = hull_recs[slot_idx]
                if rec is None:
                    continue
                roles = set(rec.roles)
                if "decoration" in roles or "subconstruct_mount" in roles:
                    continue

                impact = analysis.articulation_impacts[slot_idx]
                detached_count = int(impact.get("detached_count", 0))
                detached_pct = float(impact.get("detached_pct", 0.0))
                detached_inst = [
                    slot_to_inst[(0, db_slot)]
                    for db_slot in impact.get("detached_blocks", ())
                    if (0, db_slot) in slot_to_inst
                ][:MAX_RELATED_INDICES]
                severs_heart = bool(impact.get("severs_heart", False))

                if severs_heart:
                    chokepoint_count += 1
                    severed_names = sorted(
                        {
                            hull_recs[hb_slot].display_name  # type: ignore[union-attr]
                            for hb_slot in impact.get("severed_heart_blocks", ())
                            if 0 <= hb_slot < len(hull_recs) and hull_recs[hb_slot] is not None
                        }
                    )
                    heart_note = f" ({', '.join(severed_names[:4])})" if severed_names else ""
                    all_findings.append(
                        _make_finding(
                            rule_id="CHOKEPOINT_HEART",
                            rule_group="structure",
                            severity_code=SEVERITY_CRITICAL,
                            title=f"Heart chokepoint at {rec.display_name}",
                            message=(
                                f"Removing this single block disconnects heart block(s){heart_note} "
                                f"and severs {detached_count} block(s) ({detached_pct:.1f}% of main hull)."
                            ),
                            caveat=None,
                            instance_index=inst_idx,
                            block=_finding_block(0, slot_idx),
                            related_instance_indices=detached_inst,
                            detached_count=detached_count,
                            detached_pct=detached_pct,
                        )
                    )
                elif (
                    detached_count >= opts.min_chokepoint_blocks
                    and detached_pct >= opts.min_chokepoint_pct
                ):
                    chokepoint_count += 1
                    all_findings.append(
                        _make_finding(
                            rule_id="CHOKEPOINT_MAJOR",
                            rule_group="structure",
                            severity_code=SEVERITY_WARNING,
                            title=f"Structural chokepoint at {rec.display_name}",
                            message=(
                                f"Removing this single block severs {detached_count} block(s) "
                                f"({detached_pct:.1f}% of main hull)."
                            ),
                            caveat=None,
                            instance_index=inst_idx,
                            block=_finding_block(0, slot_idx),
                            related_instance_indices=detached_inst,
                            detached_count=detached_count,
                            detached_pct=detached_pct,
                        )
                    )

            for island in analysis.floating_islands:
                island_insts = [
                    slot_to_inst[(0, s_idx)]
                    for s_idx in island
                    if (0, s_idx) in slot_to_inst
                ]
                if not island_insts:
                    continue
                anchor_slot = next(s for s in island if (0, s) in slot_to_inst)
                anchor_inst_idx = island_insts[0]
                island_size = len(island_insts)
                island_pct = (island_size / max(1, main_component_blocks)) * 100.0
                island_finding = _make_finding(
                    rule_id="FLOATING_ISLAND",
                    rule_group="structure",
                    severity_code=SEVERITY_WARNING,
                    title=f"Floating island ({island_size} block{'s' if island_size != 1 else ''})",
                    message=(
                        f"{island_size} block(s) on the main hull are disconnected from the "
                        f"main attached component ({main_component_blocks} blocks)."
                    ),
                    caveat=FLOATING_CAVEAT,
                    instance_index=anchor_inst_idx,
                    block=_finding_block(0, anchor_slot),
                    related_instance_indices=island_insts[:MAX_RELATED_INDICES],
                    detached_count=island_size,
                    detached_pct=island_pct,
                )
                all_findings.append(island_finding)
                floating_island_finding_members.append((island_finding, island_insts))

        # 8. Deterministic sort, finding_id assignment, severities, and summary assembly
        all_findings.sort(
            key=lambda f: (
                -f["severity_code"],
                f["rule_group"],
                f["rule_id"],
                f["construct_index"],
                f["block_index"],
            )
        )
        findings_by_instance: dict[int, list[dict[str, Any]]] = defaultdict(list)
        lint_severities = [SEVERITY_OK] * instance_count
        critical_count = 0
        warning_count = 0
        info_count = 0
        rule_counts: dict[tuple[str, str, str, int], int] = defaultdict(int)

        for idx, finding in enumerate(all_findings):
            finding["finding_id"] = f"f{idx:04d}-{finding['rule_id'].lower()}-{finding['instance_index']}"
            sev = finding["severity_code"]
            if sev == SEVERITY_CRITICAL:
                critical_count += 1
            elif sev == SEVERITY_WARNING:
                warning_count += 1
            elif sev == SEVERITY_INFO:
                info_count += 1
            rule_counts[(finding["rule_id"], finding["rule_group"], finding["severity"], sev)] += 1

            inst_idx = finding["instance_index"]
            if 0 <= inst_idx < instance_count:
                findings_by_instance[inst_idx].append(finding)
                if sev > lint_severities[inst_idx]:
                    lint_severities[inst_idx] = sev

        for island_finding, island_insts in floating_island_finding_members:
            anchor_inst = island_finding["instance_index"]
            for inst_idx in island_insts:
                if 0 <= inst_idx < instance_count:
                    if inst_idx != anchor_inst:
                        findings_by_instance[inst_idx].append(island_finding)
                    if SEVERITY_WARNING > lint_severities[inst_idx]:
                        lint_severities[inst_idx] = SEVERITY_WARNING

        lint_colors: list[float] = []
        flagged_blocks = 0
        for sev in lint_severities:
            if sev > SEVERITY_OK:
                flagged_blocks += 1
            lint_colors.extend(SEVERITY_COLORS[sev])
        healthy_blocks = instance_count - flagged_blocks

        returned_findings = all_findings[:MAX_RETURNED_FINDINGS]
        total_findings = len(all_findings)
        truncated_findings_count = total_findings - len(returned_findings)

        by_rule = [
            {
                "rule_id": rule_id,
                "rule_group": rule_group,
                "severity": severity,
                "count": count,
            }
            for (rule_id, rule_group, severity, _sev_code), count in sorted(
                rule_counts.items(),
                key=lambda item: (-item[0][3], item[0][1], item[0][0]),
            )
        ]

        lint_instances = dict(bp_instances)
        lint_instances["lint_severities"] = lint_severities
        lint_instances["lint_colors"] = lint_colors

        scene: dict[str, Any] = {
            "lint_id": lint_id,
            "blueprint_id": ws.current_blueprint_id,
            "name": str(ws.name).strip(),
            "source_path": ws.source_path,
            "game_version": ws._game_version,
            "options": canonical_opts,
            "summary": {
                "total_blocks": instance_count,
                "total_findings": total_findings,
                "returned_findings": len(returned_findings),
                "truncated_findings_count": truncated_findings_count,
                "critical_count": critical_count,
                "warning_count": warning_count,
                "info_count": info_count,
                "healthy_blocks": healthy_blocks,
                "flagged_blocks": flagged_blocks,
                "by_rule": by_rule,
                "audited_counts": dict(self._audited_counts),
                "main_component_blocks": main_component_blocks,
                "floating_island_count": floating_island_count,
                "chokepoint_count": chokepoint_count,
                "bounds_min": list(bp_summary["bounds_min"]),
                "bounds_max": list(bp_summary["bounds_max"]),
                "center_of_mass": list(bp_summary["center_of_mass"]),
                "dimensions": list(bp_summary["dimensions"]),
                "geometry_rules_available": geometry_rules_available,
            },
            "findings": returned_findings,
            "constructs": list(constructs_summary),
            "instances": lint_instances,
        }

        loaded_lint = _IncrementalLoadedLint(
            lint_id=lint_id,
            loaded_blueprint=bp_proxy,  # type: ignore[arg-type]
            scene=scene,
            lint_severities=lint_severities,
            findings_by_instance=dict(findings_by_instance),
            instance_to_cb=instance_to_cb,
            include_surrounding_armor=opts.include_surrounding_armor,
            global_armor_grid=None,
            local_armor_grids={},
            armor_profile_cache=loaded_armor_profile_cache,
            construct_world_transforms=world_transforms,
            _engine=self,
            _grid_revision=ws.revision,
            _instance_to_stable_id=instance_to_stable_id,
        )

        self._last_revision = ws.revision
        self._last_opts_json = opts_json
        self._last_lint = loaded_lint
        self._last_bp_instances = bp_instances
        self._last_slot_to_inst = slot_to_inst
        self.last_lint_stats = {
            "mode": "initial" if is_initial else "incremental",
            "rays_recast": rays_recast,
            "volatility_rechecked": len(volatility_rechecked_set),
            "structure_recomputed": structure_recomputed,
            "armor_voxels_patched": armor_voxels_patched,
            "graph_blocks_patched": graph_blocks_patched,
            "geometry_dirty_evaluated": geom_dirty_evaluated,
            "revision": ws.revision,
        }
        return loaded_lint
