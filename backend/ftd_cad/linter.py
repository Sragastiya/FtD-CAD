"""Tier 3 vulnerability linter engine for From The Depths blueprints."""

from __future__ import annotations

import hashlib
import json
import math
import threading
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from .blueprint import BlockRecord, LoadedBlueprint
from .catalog import Catalog
from .geometry import analyze_item_geometry, project_geometry_at_blr, solve_block_rotation
from .voxel_graph import (
    ArmorGrid,
    CARDINAL_AXES,
    ConstructGraph,
    analyze_structure,
    block_world_voxels,
    build_armor_grid,
    build_construct_graph,
    cast_cardinal_armor_rays,
    get_construct_world_transforms,
)

SEVERITY_OK = 0
SEVERITY_INFO = 1
SEVERITY_WARNING = 2
SEVERITY_CRITICAL = 3

SEVERITY_NAMES: dict[int, str] = {
    SEVERITY_OK: "ok",
    SEVERITY_INFO: "info",
    SEVERITY_WARNING: "warning",
    SEVERITY_CRITICAL: "critical",
}

SEVERITY_COLORS: dict[int, tuple[float, float, float]] = {
    SEVERITY_OK: (0.36, 0.42, 0.50),
    SEVERITY_INFO: (0.22, 0.78, 0.96),
    SEVERITY_WARNING: (0.98, 0.72, 0.16),
    SEVERITY_CRITICAL: (0.95, 0.28, 0.30),
}

ALLOWED_ARMOR_TARGETS: tuple[str, ...] = ("heart", "volatile", "weapons", "engines")
ARMOR_TARGET_TO_ROLE: dict[str, str] = {
    "heart": "heart",
    "volatile": "volatile",
    "weapons": "weapon",
    "engines": "engine",
}

HORIZONTAL_AXES: tuple[str, ...] = ("pos_x", "neg_x", "pos_z", "neg_z")
HORIZONTAL_AND_TOP_AXES: tuple[str, ...] = ("pos_x", "neg_x", "pos_z", "neg_z", "pos_y")

AXIS_LABELS: dict[str, str] = {axis_key: label for axis_key, label, _ in CARDINAL_AXES}

MAX_RETURNED_FINDINGS = 500
MAX_RELATED_INDICES = 512
CROSS_CONSTRUCT_HEART_DIST_M = 1.5

APS_CAVEAT_CLASS_NAMES: frozenset[str] = frozenset({
    "AdvCannonAmmoClip",
    "AdvCannonAutoloader",
    "AdvCannonBeltFeedAutoloader",
})
APS_CAVEAT = (
    "APS shell composition (kinetic vs. HE/GP) is stored in binary BlockData; "
    "clips/loaders are flagged conservatively."
)
TURRET_REST_CAVEAT = (
    "Evaluated with surrounding hull/sub-construct armor at saved rest orientation; "
    "turret rotation changes facing arcs."
)
FLOATING_CAVEAT = (
    "Sloped-face attachment uses catalog AttachDirections "
    "(exact Unity mesh-collider faces are approximated)."
)


def _round4(value: float) -> float:
    return round(float(value), 4) if math.isfinite(value) else 0.0


def _clamp_int(value: int, low: int, high: int) -> int:
    return max(low, min(high, int(value)))


def _clamp_finite_float(value: float, default: float, low: float, high: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        parsed = default
    if not math.isfinite(parsed):
        parsed = default
    return max(low, min(high, parsed))


def _vec3_dist(a: list[float] | tuple[float, float, float], b: list[float] | tuple[float, float, float]) -> float:
    dx = a[0] - b[0]
    dy = a[1] - b[1]
    dz = a[2] - b[2]
    return math.sqrt(dx * dx + dy * dy + dz * dz)


def _join_caveats(*parts: str | None) -> str | None:
    cleaned = [p for p in parts if p]
    return " ".join(cleaned) if cleaned else None


@dataclass(slots=True)
class LintOptions:
    """User-configurable options for Tier 3 vulnerability linting."""

    include_surrounding_armor: bool = True
    armor_targets: tuple[str, ...] = ("heart", "volatile")
    enable_armor_rules: bool = True
    enable_volatility_rules: bool = True
    enable_structural_rules: bool = True
    enable_geometry_rules: bool = True
    min_armor_m: int = 2
    min_armor_ac: float = 30.0
    min_chokepoint_blocks: int = 25
    min_chokepoint_pct: float = 5.0

    def normalized(self) -> LintOptions:
        raw_targets = set(self.armor_targets) if self.armor_targets is not None else set()
        targets = tuple(t for t in ALLOWED_ARMOR_TARGETS if t in raw_targets)
        return LintOptions(
            include_surrounding_armor=bool(self.include_surrounding_armor),
            armor_targets=targets,
            enable_armor_rules=bool(self.enable_armor_rules),
            enable_volatility_rules=bool(self.enable_volatility_rules),
            enable_structural_rules=bool(self.enable_structural_rules),
            enable_geometry_rules=bool(self.enable_geometry_rules),
            min_armor_m=_clamp_int(self.min_armor_m, 1, 10),
            min_armor_ac=_round4(_clamp_finite_float(self.min_armor_ac, 30.0, 1.0, 100.0)),
            min_chokepoint_blocks=_clamp_int(self.min_chokepoint_blocks, 2, 10000),
            min_chokepoint_pct=_round4(_clamp_finite_float(self.min_chokepoint_pct, 5.0, 0.1, 50.0)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "include_surrounding_armor": self.include_surrounding_armor,
            "armor_targets": list(self.armor_targets),
            "enable_armor_rules": self.enable_armor_rules,
            "enable_volatility_rules": self.enable_volatility_rules,
            "enable_structural_rules": self.enable_structural_rules,
            "enable_geometry_rules": self.enable_geometry_rules,
            "min_armor_m": self.min_armor_m,
            "min_armor_ac": self.min_armor_ac,
            "min_chokepoint_blocks": self.min_chokepoint_blocks,
            "min_chokepoint_pct": self.min_chokepoint_pct,
        }


@dataclass(slots=True)
class LoadedLint:
    """Cached lint report paired with fast per-instance detail and armor-profile lookup."""

    lint_id: str
    loaded_blueprint: LoadedBlueprint
    scene: dict[str, Any]
    lint_severities: list[int]
    findings_by_instance: dict[int, list[dict[str, Any]]]
    instance_to_cb: list[tuple[int, int]]
    include_surrounding_armor: bool
    global_armor_grid: ArmorGrid | None = None
    local_armor_grids: dict[int, ArmorGrid] = field(default_factory=dict)
    armor_profile_cache: dict[int, dict[str, dict[str, Any]]] = field(default_factory=dict)
    construct_world_transforms: list[tuple[Any, Any]] | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def get_armor_profile(self, instance_index: int) -> dict[str, dict[str, Any]] | None:
        if instance_index < 0 or instance_index >= len(self.instance_to_cb):
            return None
        with self._lock:
            cached = self.armor_profile_cache.get(instance_index)
            if cached is not None:
                return cached
            c_idx, b_idx = self.instance_to_cb[instance_index]
            if self.include_surrounding_armor:
                if self.global_armor_grid is None:
                    self.global_armor_grid = build_armor_grid(
                        self.loaded_blueprint,
                        include_surrounding_armor=True,
                    )
                if self.construct_world_transforms is None:
                    self.construct_world_transforms = get_construct_world_transforms(self.loaded_blueprint)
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
            block = self.loaded_blueprint.construct_blocks[c_idx][b_idx]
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

    def get_block(self, instance_index: int) -> dict[str, Any] | None:
        if instance_index < 0 or instance_index >= len(self.instance_to_cb):
            return None
        c_idx, b_idx = self.instance_to_cb[instance_index]
        block = self.loaded_blueprint.construct_blocks[c_idx][b_idx]
        sev_code = self.lint_severities[instance_index]
        armor_profile = self.get_armor_profile(instance_index)
        return {
            "lint_id": self.lint_id,
            "instance_index": instance_index,
            "severity": SEVERITY_NAMES[sev_code],
            "severity_code": sev_code,
            "block": block.to_dict(),
            "findings": list(self.findings_by_instance.get(instance_index, ())),
            "armor_profile": armor_profile,
        }


def _make_finding(
    *,
    rule_id: str,
    rule_group: str,
    severity_code: int,
    title: str,
    message: str,
    caveat: str | None,
    instance_index: int,
    block: BlockRecord,
    related_instance_indices: list[int] | None = None,
    armor_profile: dict[str, dict[str, Any]] | None = None,
    detached_count: int | None = None,
    detached_pct: float | None = None,
    suggested_blr: int | None = None,
    suggested_guid: str | None = None,
) -> dict[str, Any]:
    return {
        "finding_id": "",
        "rule_id": rule_id,
        "rule_group": rule_group,
        "severity": SEVERITY_NAMES[severity_code],
        "severity_code": severity_code,
        "title": title,
        "message": message,
        "caveat": caveat,
        "instance_index": instance_index,
        "construct_index": block.construct_index,
        "construct_name": block.construct_name,
        "block_index": block.block_index,
        "block_name": block.display_name,
        "category_label": block.category_label,
        "local_position": list(block.local_position),
        "world_center": list(block.world_center),
        "related_instance_indices": list(related_instance_indices or ())[:MAX_RELATED_INDICES],
        "armor_profile": armor_profile,
        "detached_count": detached_count,
        "detached_pct": _round4(detached_pct) if detached_pct is not None else None,
        "suggested_blr": suggested_blr,
        "suggested_guid": suggested_guid,
    }


_GEOM_FACES: dict[str, tuple[tuple[int, int, int], str]] = {
    "+X": ((1, 0, 0), "-X"), "-X": ((-1, 0, 0), "+X"),
    "+Y": ((0, 1, 0), "-Y"), "-Y": ((0, -1, 0), "+Y"),
    "+Z": ((0, 0, 1), "-Z"), "-Z": ((0, 0, -1), "+Z"),
}

_GEOM_CARDINAL_DELTAS: tuple[tuple[int, int, int], ...] = (
    (1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1),
)


def _is_geom_eligible_item(item: Any) -> bool:
    return (
        item is not None
        and not item.is_full_opaque_box
        and (item.category == "Core_Structural" or bool(item.flags.get("structural_component")))
    )


def _get_projected_geom_and_cov(
    item: Any,
    blr: int,
    catalog: Catalog,
    proj_cache: dict[tuple[str, int], tuple[dict[str, Any], dict[tuple[tuple[int, int, int], str], float]]],
) -> tuple[dict[str, Any], dict[tuple[tuple[int, int, int], str], float]]:
    """Memoize `(guid, blr)` projected geometry and `(local_voxel, face) -> coverage` table."""
    safe_blr = blr if 0 <= blr <= 23 else 0
    key = (item.guid, safe_blr)
    cached = proj_cache.get(key)
    if cached is not None:
        return cached
    geo = project_geometry_at_blr(analyze_item_geometry(item, catalog), safe_blr)
    cov_map: dict[tuple[tuple[int, int, int], str], float] = {}
    for entry in geo.get("voxel_faces", ()):
        v = entry["voxel"]
        cov_map[((int(v[0]), int(v[1]), int(v[2])), str(entry["face"]))] = float(entry["coverage"])
    pair = (geo, cov_map)
    proj_cache[key] = pair
    return pair


def _compute_voxel_bbox(
    voxel_map: dict[tuple[int, int, int], int],
) -> tuple[int, int, int, int, int, int] | None:
    if not voxel_map:
        return None
    it = iter(voxel_map)
    x0, y0, z0 = next(it)
    min_x = max_x = x0
    min_y = max_y = y0
    min_z = max_z = z0
    for vx, vy, vz in it:
        if vx < min_x:
            min_x = vx
        elif vx > max_x:
            max_x = vx
        if vy < min_y:
            min_y = vy
        elif vy > max_y:
            max_y = vy
        if vz < min_z:
            min_z = vz
        elif vz > max_z:
            max_z = vz
    return (min_x, max_x, min_y, max_y, min_z, max_z)


def _is_exterior_air_voxel(
    start: tuple[int, int, int],
    voxel_map: dict[tuple[int, int, int], int],
    bbox: tuple[int, int, int, int, int, int] | None,
    cache: dict[tuple[int, int, int], bool],
    max_visit: int = 2048,
) -> bool:
    """Return True if empty voxel `start` reaches outside the construct bbox (not an enclosed air-gap cavity)."""
    if start in voxel_map:
        return False
    cached = cache.get(start)
    if cached is not None:
        return cached
    if bbox is None:
        cache[start] = True
        return True
    min_x, max_x, min_y, max_y, min_z, max_z = bbox
    sx, sy, sz = start
    if sx < min_x or sx > max_x or sy < min_y or sy > max_y or sz < min_z or sz > max_z:
        cache[start] = True
        return True

    # Fast 6-ray escape check: resolves >99% of exterior air voxels in microseconds.
    for dx, dy, dz in _GEOM_CARDINAL_DELTAS:
        cx, cy, cz = sx + dx, sy + dy, sz + dz
        blocked = False
        while min_x <= cx <= max_x and min_y <= cy <= max_y and min_z <= cz <= max_z:
            if (cx, cy, cz) in voxel_map:
                blocked = True
                break
            cx += dx
            cy += dy
            cz += dz
        if not blocked:
            cache[start] = True
            return True

    # Bounded BFS to distinguish enclosed internal HESH/HEAT air-gap cavities from overhangs.
    from collections import deque

    visited: set[tuple[int, int, int]] = {start}
    queue: deque[tuple[int, int, int]] = deque([start])
    escaped = False
    while queue:
        vx, vy, vz = queue.popleft()
        for dx, dy, dz in _GEOM_CARDINAL_DELTAS:
            nx, ny, nz = vx + dx, vy + dy, vz + dz
            nb = (nx, ny, nz)
            if nb in visited or nb in voxel_map:
                continue
            nb_cached = cache.get(nb)
            if nb_cached is not None:
                escaped = nb_cached
                queue.clear()
                break
            if nx < min_x or nx > max_x or ny < min_y or ny > max_y or nz < min_z or nz > max_z:
                escaped = True
                queue.clear()
                break
            visited.add(nb)
            if len(visited) >= max_visit:
                escaped = True
                queue.clear()
                break
            queue.append(nb)

    for v in visited:
        cache[v] = escaped
    return escaped


def _evaluate_geometry_block_raw(
    block: BlockRecord,
    voxel_map: dict[tuple[int, int, int], int],
    blocks_by_slot: dict[int, BlockRecord],
    geometry_by_slot: dict[int, dict[str, Any]],
    get_voxel_face_cov: Any,
    catalog: Catalog,
    *,
    slot_index: int,
    voxel_bbox: tuple[int, int, int, int, int, int] | None = None,
    exterior_air_cache: dict[tuple[int, int, int], bool] | None = None,
    solve_cache: dict[tuple[Any, ...], dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Evaluate geometry orientation and seam rules for one slot, returning slot-keyed templates."""
    item = catalog.get(block.guid) if block.guid else None
    if (
        not _is_geom_eligible_item(item)
        or "decoration" in block.roles
        or "subconstruct_mount" in block.roles
    ):
        return []
    geo = geometry_by_slot.get(slot_index)
    if geo is None or geo.get("geometry_source") != "obj_mesh" or not geo.get("sloped_normals"):
        return []

    from .voxel_graph import block_local_voxels

    occupied = block_local_voxels(block)
    bbox = voxel_bbox if voxel_bbox is not None else _compute_voxel_bbox(voxel_map)
    air_cache = exterior_air_cache if exterior_air_cache is not None else {}

    outer: list[tuple[tuple[int, int, int], str, float, int | None, tuple[int, int, int]]] = []
    has_exterior_air = False
    for voxel in occupied:
        local_voxel = (
            voxel[0] - block.local_position[0],
            voxel[1] - block.local_position[1],
            voxel[2] - block.local_position[2],
        )
        for face, (delta, _opposite) in _GEOM_FACES.items():
            neighbor_pos = (voxel[0] + delta[0], voxel[1] + delta[1], voxel[2] + delta[2])
            neighbor_slot = voxel_map.get(neighbor_pos)
            if neighbor_slot == slot_index:
                continue
            cov = get_voxel_face_cov(slot_index, local_voxel, face)
            if cov is None:
                cov = 0.0
            if neighbor_slot is None and not has_exterior_air:
                if _is_exterior_air_voxel(neighbor_pos, voxel_map, bbox, air_cache):
                    has_exterior_air = True
            outer.append((voxel, face, float(cov), neighbor_slot, neighbor_pos))

    if not has_exterior_air:
        return []

    solid_open: list[tuple[str, tuple[int, int, int]]] = []
    air_full: list[str] = []
    for voxel, face, cov, neighbor_slot, neighbor_pos in outer:
        if neighbor_slot is None:
            if cov >= 0.90 and _is_exterior_air_voxel(neighbor_pos, voxel_map, bbox, air_cache):
                air_full.append(face)
            continue
        neighbor = blocks_by_slot.get(neighbor_slot)
        if neighbor is None:
            continue
        delta, opp = _GEOM_FACES[face]
        n_local = (
            neighbor_pos[0] - neighbor.local_position[0],
            neighbor_pos[1] - neighbor.local_position[1],
            neighbor_pos[2] - neighbor.local_position[2],
        )
        n_cov = get_voxel_face_cov(neighbor_slot, n_local, opp)
        n_item = catalog.get(neighbor.guid) if neighbor.guid else None
        if (n_item is not None and n_item.is_full_opaque_box) or (n_cov is not None and n_cov >= 0.90):
            if cov < 0.05:
                solid_open.append((face, delta))

    templates: list[dict[str, Any]] = []
    primary = geo["sloped_normals"][0]["normal"]
    reversed_slope = bool(
        air_full
        and solid_open
        and any(sum(primary[i] * d[i] for i in range(3)) > 0.15 for _, d in solid_open)
    )
    if reversed_slope:
        solid_set = {f for f, _ in solid_open}
        air_set = set(air_full)
        conflict = solid_set & air_set
        full_faces_arg = sorted(solid_set - conflict)
        open_faces_arg = sorted(air_set - conflict)
        extents = geo.get("extents") or [1.0, 1.0, 1.0]
        max_ext = max(extents)
        max_axes = [i for i, e in enumerate(extents) if abs(e - max_ext) <= 1e-6]
        long_axis_arg = "xyz"[max_axes[0]] if len(max_axes) == 1 else None
        solve_key = (item.guid, tuple(full_faces_arg), tuple(open_faces_arg), long_axis_arg)
        suggestion = solve_cache.get(solve_key) if solve_cache is not None else None
        if suggestion is None:
            suggestion = solve_block_rotation(
                item,
                catalog,
                full_faces=full_faces_arg or None,
                open_faces=open_faces_arg or None,
                long_axis=long_axis_arg,
                check_mirror_twin=True,
            )
            if solve_cache is not None:
                solve_cache[solve_key] = suggestion
        templates.append({
            "rule_id": "SLOPE_REVERSED_EXTERIOR",
            "rule_group": "geometry",
            "severity_code": SEVERITY_WARNING,
            "title": f"Reversed exterior slope on {block.display_name}",
            "message": "The sloped face points toward solid neighboring armor while a full face is exposed to air.",
            "caveat": None,
            "related_slots": [],
            "suggested_blr": suggestion.get("recommended_blr"),
            "suggested_guid": suggestion.get("recommended_guid") if suggestion.get("used_mirror_twin") else None,
        })

    mismatch_slots: list[int] = []
    for voxel, face, cov_a, neighbor_slot, neighbor_pos in outer:
        if neighbor_slot is None or neighbor_slot == slot_index:
            continue
        neighbor = blocks_by_slot.get(neighbor_slot)
        other_geo = geometry_by_slot.get(neighbor_slot)
        other_item = catalog.get(neighbor.guid) if neighbor and neighbor.guid else None
        if neighbor is None or other_item is None or other_item.is_full_opaque_box or not other_geo or other_geo.get("geometry_source") != "obj_mesh":
            continue
        _, opp = _GEOM_FACES[face]
        local_neighbor = (
            neighbor_pos[0] - neighbor.local_position[0],
            neighbor_pos[1] - neighbor.local_position[1],
            neighbor_pos[2] - neighbor.local_position[2],
        )
        cov_b = get_voxel_face_cov(neighbor_slot, local_neighbor, opp)
        if cov_b is None:
            continue
        if 0.05 <= cov_a < 0.90 and cov_b < 0.90 and (cov_b < 0.05 or abs(cov_a - cov_b) > 0.25):
            mismatch_slots.append(neighbor_slot)
    if mismatch_slots and not reversed_slope:
        templates.append({
            "rule_id": "SLOPE_SEAM_MISMATCH",
            "rule_group": "geometry",
            "severity_code": SEVERITY_INFO,
            "title": f"Slope seam mismatch on {block.display_name}",
            "message": "Adjacent sloped faces have partial or empty coverage that does not align.",
            "caveat": None,
            "related_slots": sorted(set(mismatch_slots)),
            "suggested_blr": None,
            "suggested_guid": None,
        })
    return templates


def evaluate_geometry_block(
    block: BlockRecord,
    instance_index: int,
    voxel_map: dict[tuple[int, int, int], int],
    blocks_by_slot: dict[int, BlockRecord],
    instance_by_slot: dict[int, int],
    geometry_by_slot: dict[int, dict[str, Any]],
    get_voxel_face_cov: Any,
    catalog: Catalog,
    slot_index: int | None = None,
    voxel_bbox: tuple[int, int, int, int, int, int] | None = None,
    exterior_air_cache: dict[tuple[int, int, int], bool] | None = None,
    solve_cache: dict[tuple[Any, ...], dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Evaluate geometry orientation and seam rules for one eligible block."""
    slot = block.block_index if slot_index is None else slot_index
    templates = _evaluate_geometry_block_raw(
        block,
        voxel_map,
        blocks_by_slot,
        geometry_by_slot,
        get_voxel_face_cov,
        catalog,
        slot_index=slot,
        voxel_bbox=voxel_bbox,
        exterior_air_cache=exterior_air_cache,
        solve_cache=solve_cache,
    )
    findings: list[dict[str, Any]] = []
    for tmpl in templates:
        related_insts = [
            instance_by_slot[rel_slot]
            for rel_slot in tmpl["related_slots"]
            if rel_slot in instance_by_slot
        ]
        findings.append(
            _make_finding(
                rule_id=tmpl["rule_id"],
                rule_group=tmpl["rule_group"],
                severity_code=tmpl["severity_code"],
                title=tmpl["title"],
                message=tmpl["message"],
                caveat=tmpl["caveat"],
                instance_index=instance_index,
                block=block,
                related_instance_indices=sorted(set(related_insts)) if related_insts else None,
                suggested_blr=tmpl["suggested_blr"],
                suggested_guid=tmpl["suggested_guid"],
            )
        )
    return findings


def _format_axes(axis_keys: list[str]) -> str:
    return ", ".join(AXIS_LABELS.get(k, k) for k in axis_keys)


def lint_blueprint(
    loaded: LoadedBlueprint,
    catalog: Catalog,  # noqa: ARG001 - kept in signature for contract consistency
    options: LintOptions | None = None,
) -> LoadedLint:
    """Run Tier 3 vulnerability lint rules against a loaded blueprint."""
    opts = (options or LintOptions()).normalized()
    canonical_opts = opts.to_dict()
    opts_json = json.dumps(canonical_opts, sort_keys=True, separators=(",", ":"))
    lint_id = hashlib.sha1(f"{loaded.blueprint_id}:{opts_json}".encode("utf-8")).hexdigest()[:12]

    bp_instances = loaded.scene["instances"]
    c_indices: list[int] = bp_instances["construct_indices"]
    b_indices: list[int] = bp_instances["block_indices"]
    instance_count = len(c_indices)
    instance_to_cb: list[tuple[int, int]] = [(c_indices[i], b_indices[i]) for i in range(instance_count)]
    cb_to_instance: dict[tuple[int, int], int] = {
        (c_indices[i], b_indices[i]): i for i in range(instance_count)
    }

    global_armor_grid: ArmorGrid | None = None
    local_armor_grids: dict[int, ArmorGrid] = {}
    armor_profile_cache: dict[int, dict[str, dict[str, Any]]] = {}
    world_transforms = get_construct_world_transforms(loaded) if opts.include_surrounding_armor else None

    def get_armor_profile(inst_idx: int, block: BlockRecord) -> dict[str, dict[str, Any]]:
        nonlocal global_armor_grid
        cached = armor_profile_cache.get(inst_idx)
        if cached is not None:
            return cached
        if opts.include_surrounding_armor:
            if global_armor_grid is None:
                global_armor_grid = build_armor_grid(loaded, include_surrounding_armor=True)
            grid = global_armor_grid
        else:
            grid = local_armor_grids.get(block.construct_index)
            if grid is None:
                grid = build_armor_grid(
                    loaded,
                    include_surrounding_armor=False,
                    construct_index=block.construct_index,
                )
                local_armor_grids[block.construct_index] = grid
        profile = cast_cardinal_armor_rays(
            loaded,
            block,
            inst_idx,
            grid,
            include_surrounding_armor=opts.include_surrounding_armor,
            transforms=world_transforms,
        )
        armor_profile_cache[inst_idx] = profile
        return profile

    construct_graphs: dict[int, ConstructGraph] = {}

    def get_graph(c_idx: int) -> ConstructGraph:
        graph = construct_graphs.get(c_idx)
        if graph is None:
            graph = build_construct_graph(loaded, c_idx)
            construct_graphs[c_idx] = graph
        return graph

    audited_counts = {
        "heart": 0,
        "volatile": 0,
        "weapons": 0,
        "engines": 0,
    }
    heart_blocks_world: list[tuple[int, int, int, BlockRecord]] = []
    construct_has_volatile: set[int] = set()

    for c_idx, blocks in enumerate(loaded.construct_blocks):
        for b_idx, block in enumerate(blocks):
            roles = set(block.roles)
            if "decoration" in roles:
                continue
            inst_idx = cb_to_instance.get((c_idx, b_idx))
            if inst_idx is None:
                continue
            if "heart" in roles:
                audited_counts["heart"] += 1
                heart_blocks_world.append((c_idx, b_idx, inst_idx, block))
            if "volatile" in roles:
                audited_counts["volatile"] += 1
                construct_has_volatile.add(c_idx)
            if "weapon" in roles:
                audited_counts["weapons"] += 1
            if "engine" in roles:
                audited_counts["engines"] += 1

    all_findings: list[dict[str, Any]] = []
    armor_exposed_instances: set[int] = set()
    floating_island_finding_members: list[tuple[dict[str, Any], list[int]]] = []

    # 1. Rule Group: "armor"
    if opts.enable_armor_rules and opts.armor_targets:
        enabled_roles = {ARMOR_TARGET_TO_ROLE[t] for t in opts.armor_targets}
        for c_idx, blocks in enumerate(loaded.construct_blocks):
            for b_idx, block in enumerate(blocks):
                roles = set(block.roles)
                if "decoration" in roles or not (roles & enabled_roles):
                    continue
                inst_idx = cb_to_instance.get((c_idx, b_idx))
                if inst_idx is None:
                    continue

                profile = get_armor_profile(inst_idx, block)
                exposed_axes = [
                    axis_key for axis_key, _, _ in CARDINAL_AXES
                    if axis_key in profile and profile[axis_key].get("exposed")
                ]
                is_heart = "heart" in roles
                is_vol_exp = "volatile_explosive" in roles
                caveat = _join_caveats(
                    TURRET_REST_CAVEAT if (c_idx > 0 and opts.include_surrounding_armor) else None,
                    APS_CAVEAT if block.class_name in APS_CAVEAT_CLASS_NAMES else None,
                )

                if exposed_axes:
                    sev = SEVERITY_CRITICAL if (is_heart or is_vol_exp) else SEVERITY_WARNING
                    armor_exposed_instances.add(inst_idx)
                    all_findings.append(
                        _make_finding(
                            rule_id="ARMOR_EXPOSED",
                            rule_group="armor",
                            severity_code=sev,
                            title=f"Exposed {block.display_name}",
                            message=f"0m solid armor on: {_format_axes(exposed_axes)}.",
                            caveat=caveat,
                            instance_index=inst_idx,
                            block=block,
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
                            title=f"Thin armor on {block.display_name}",
                            message=(
                                f"Below {opts.min_armor_m}m / AC {opts.min_armor_ac:.0f} "
                                f"threshold on: {details}."
                            ),
                            caveat=caveat,
                            instance_index=inst_idx,
                            block=block,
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
                        axis_key for axis_key in HORIZONTAL_AXES
                        if axis_key in profile and int(profile[axis_key].get("air_gap_m", 0)) == 0
                    ]
                    if all_meet_m and no_gap_axes:
                        all_findings.append(
                            _make_finding(
                                rule_id="ARMOR_NO_AIRGAP",
                                rule_group="armor",
                                severity_code=SEVERITY_INFO,
                                title=f"No internal air gap on {block.display_name}",
                                message=(
                                    f"Solid armor meets {opts.min_armor_m}m threshold, but has 0m "
                                    f"internal air gap on: {_format_axes(no_gap_axes)} (HEAT/HESH spall risk)."
                                ),
                                caveat=caveat,
                                instance_index=inst_idx,
                                block=block,
                                armor_profile=profile,
                            )
                        )

    # 2. Rule Group: "volatility"
    if opts.enable_volatility_rules and construct_has_volatile:
        # Precompute world voxels of every heart block for O(voxels) multi-voxel cross-construct proximity.
        heart_world_voxels: dict[tuple[int, int, int], list[tuple[int, int, BlockRecord]]] = {}
        if opts.include_surrounding_armor and world_transforms is not None and heart_blocks_world:
            for hc_idx, _hb_idx, h_inst, h_block in heart_blocks_world:
                if 0 <= hc_idx < len(world_transforms):
                    hw_pos, hw_rot = world_transforms[hc_idx]
                    for hv in block_world_voxels(h_block, hw_pos, hw_rot):
                        heart_world_voxels.setdefault(hv, []).append((hc_idx, h_inst, h_block))

        # Offsets with Euclidean distance <= 1.5m (dx^2 + dy^2 + dz^2 <= 2: face + edge neighbors + coincide).
        cross_offsets = tuple(
            (dx, dy, dz)
            for dx in (-1, 0, 1)
            for dy in (-1, 0, 1)
            for dz in (-1, 0, 1)
            if dx * dx + dy * dy + dz * dz <= 2
        )

        for c_idx in sorted(construct_has_volatile):
            blocks = loaded.construct_blocks[c_idx]
            graph = get_graph(c_idx)
            c_world_tf = (
                world_transforms[c_idx]
                if (opts.include_surrounding_armor and world_transforms is not None and 0 <= c_idx < len(world_transforms))
                else None
            )
            for b_idx, block in enumerate(blocks):
                roles = set(block.roles)
                if "decoration" in roles or "volatile" not in roles:
                    continue
                inst_idx = cb_to_instance.get((c_idx, b_idx))
                if inst_idx is None:
                    continue

                is_vol_exp = "volatile_explosive" in roles
                aps_caveat = APS_CAVEAT if block.class_name in APS_CAVEAT_CLASS_NAMES else None
                neighbors = graph.adjacency.get(b_idx, ())

                # VOLATILE_NEXT_TO_HEART
                heart_rel: list[int] = []
                heart_rel_seen: set[int] = set()
                heart_names: set[str] = set()
                cross_construct_hit = False

                for nb_idx in neighbors:
                    nb_block = blocks[nb_idx]
                    if "heart" in nb_block.roles:
                        nb_inst = graph.global_index_map.get(nb_idx)
                        if nb_inst is not None and nb_inst not in heart_rel_seen:
                            heart_rel_seen.add(nb_inst)
                            heart_rel.append(nb_inst)
                            heart_names.add(nb_block.display_name)

                if opts.include_surrounding_armor and heart_world_voxels and c_world_tf is not None:
                    vw_pos, vw_rot = c_world_tf
                    for vx, vy, vz in block_world_voxels(block, vw_pos, vw_rot):
                        for ox, oy, oz in cross_offsets:
                            hits = heart_world_voxels.get((vx + ox, vy + oy, vz + oz))
                            if not hits:
                                continue
                            for hc_idx, h_inst, h_block in hits:
                                if hc_idx == c_idx or h_inst in heart_rel_seen:
                                    continue
                                heart_rel_seen.add(h_inst)
                                heart_rel.append(h_inst)
                                heart_names.add(f"{h_block.display_name} ({h_block.construct_name})")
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
                        TURRET_REST_CAVEAT if (cross_construct_hit and (c_idx > 0 or any(
                            instance_to_cb[ri][0] > 0 for ri in heart_rel
                        ))) else None,
                    )
                    all_findings.append(
                        _make_finding(
                            rule_id="VOLATILE_NEXT_TO_HEART",
                            rule_group="volatility",
                            severity_code=SEVERITY_CRITICAL,
                            title=f"{block.display_name} adjacent to heart",
                            message=f"Volatile block is {proximity_note} heart block(s): {names_str}.",
                            caveat=caveat,
                            instance_index=inst_idx,
                            block=block,
                            related_instance_indices=heart_rel,
                        )
                    )

                # VOLATILE_NEXT_TO_ENGINE
                if is_vol_exp:
                    eng_rel: list[int] = []
                    eng_names: set[str] = set()
                    for nb_idx in neighbors:
                        nb_block = blocks[nb_idx]
                        if "engine" in nb_block.roles or (nb_block.class_name == "FuelTank" and "volatile" in nb_block.roles):
                            nb_inst = graph.global_index_map.get(nb_idx)
                            if nb_inst is not None:
                                eng_rel.append(nb_inst)
                                eng_names.add(nb_block.display_name)
                    if eng_rel:
                        eng_rel.sort()
                        names_str = ", ".join(sorted(eng_names)[:4])
                        all_findings.append(
                            _make_finding(
                                rule_id="VOLATILE_NEXT_TO_ENGINE",
                                rule_group="volatility",
                                severity_code=SEVERITY_WARNING,
                                title=f"{block.display_name} adjacent to engine/fuel",
                                message=f"Explosive volatile block is adjacent (1m) to: {names_str}.",
                                caveat=aps_caveat,
                                instance_index=inst_idx,
                                block=block,
                                related_instance_indices=eng_rel,
                            )
                        )

                # VOLATILE_EXPOSED (deduplicated against ARMOR_EXPOSED)
                if inst_idx not in armor_exposed_instances:
                    profile = get_armor_profile(inst_idx, block)
                    exposed_axes = [
                        axis_key for axis_key, _, _ in CARDINAL_AXES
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
                                title=f"Exposed volatile block: {block.display_name}",
                                message=f"Volatile block has 0m solid armor on: {_format_axes(exposed_axes)}.",
                                caveat=caveat,
                                instance_index=inst_idx,
                                block=block,
                                armor_profile=profile,
                            )
                        )

    # 3. Rule Group: "structure" (main hull construct_index == 0)
    main_component_blocks = 0
    floating_island_count = 0
    chokepoint_count = 0

    if opts.enable_structural_rules and loaded.construct_blocks and loaded.construct_blocks[0]:
        hull_blocks = loaded.construct_blocks[0]
        hull_graph = get_graph(0)
        analysis = analyze_structure(hull_graph, hull_blocks)
        main_component_blocks = len(analysis.main_component)
        floating_island_count = len(analysis.floating_islands)

        for b_idx in sorted(analysis.articulation_impacts):
            inst_idx = hull_graph.global_index_map.get(b_idx)
            if inst_idx is None:
                continue
            block = hull_blocks[b_idx]
            roles = set(block.roles)
            if "decoration" in roles or "subconstruct_mount" in roles:
                continue

            impact = analysis.articulation_impacts[b_idx]
            detached_count = int(impact.get("detached_count", 0))
            detached_pct = float(impact.get("detached_pct", 0.0))
            detached_inst = [
                hull_graph.global_index_map[db]
                for db in impact.get("detached_blocks", ())
                if db in hull_graph.global_index_map
            ][:MAX_RELATED_INDICES]
            severs_heart = bool(impact.get("severs_heart", False))

            if severs_heart:
                chokepoint_count += 1
                severed_names = sorted({
                    hull_blocks[hb].display_name
                    for hb in impact.get("severed_heart_blocks", ())
                    if 0 <= hb < len(hull_blocks)
                })
                heart_note = f" ({', '.join(severed_names[:4])})" if severed_names else ""
                all_findings.append(
                    _make_finding(
                        rule_id="CHOKEPOINT_HEART",
                        rule_group="structure",
                        severity_code=SEVERITY_CRITICAL,
                        title=f"Heart chokepoint at {block.display_name}",
                        message=(
                            f"Removing this single block disconnects heart block(s){heart_note} "
                            f"and severs {detached_count} block(s) ({detached_pct:.1f}% of main hull)."
                        ),
                        caveat=None,
                        instance_index=inst_idx,
                        block=block,
                        related_instance_indices=detached_inst,
                        detached_count=detached_count,
                        detached_pct=detached_pct,
                    )
                )
            elif detached_count >= opts.min_chokepoint_blocks and detached_pct >= opts.min_chokepoint_pct:
                chokepoint_count += 1
                all_findings.append(
                    _make_finding(
                        rule_id="CHOKEPOINT_MAJOR",
                        rule_group="structure",
                        severity_code=SEVERITY_WARNING,
                        title=f"Structural chokepoint at {block.display_name}",
                        message=(
                            f"Removing this single block severs {detached_count} block(s) "
                            f"({detached_pct:.1f}% of main hull)."
                        ),
                        caveat=None,
                        instance_index=inst_idx,
                        block=block,
                        related_instance_indices=detached_inst,
                        detached_count=detached_count,
                        detached_pct=detached_pct,
                    )
                )

        for island in analysis.floating_islands:
            island_insts = [
                hull_graph.global_index_map[b_idx]
                for b_idx in island
                if b_idx in hull_graph.global_index_map
            ]
            if not island_insts:
                continue
            anchor_b_idx = next(b for b in island if b in hull_graph.global_index_map)
            anchor_inst_idx = island_insts[0]
            anchor_block = hull_blocks[anchor_b_idx]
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
                block=anchor_block,
                related_instance_indices=island_insts[:MAX_RELATED_INDICES],
                detached_count=island_size,
                detached_pct=island_pct,
            )
            all_findings.append(island_finding)
            floating_island_finding_members.append((island_finding, island_insts))

    geometry_rules_available = False
    if opts.enable_geometry_rules:
        from .voxel_graph import block_local_voxels

        proj_cache: dict[tuple[str, int], tuple[dict[str, Any], dict[tuple[tuple[int, int, int], str], float]]] = {}
        solve_cache: dict[tuple[Any, ...], dict[str, Any]] = {}
        for c_idx, blocks in enumerate(loaded.construct_blocks):
            voxel_map: dict[tuple[int, int, int], int] = {}
            blocks_by_slot: dict[int, BlockRecord] = {}
            instance_by_slot: dict[int, int] = {}
            geometries: dict[int, dict[str, Any]] = {}
            cov_by_slot: dict[int, dict[tuple[tuple[int, int, int], str], float]] = {}
            sloped_indices: list[int] = []
            for b_idx, block in enumerate(blocks):
                if "decoration" in block.roles:
                    continue
                blocks_by_slot[b_idx] = block
                inst_i = cb_to_instance.get((c_idx, b_idx))
                if inst_i is not None:
                    instance_by_slot[b_idx] = inst_i
                for voxel in block_local_voxels(block):
                    voxel_map[voxel] = b_idx
                item = catalog.get(block.guid) if block.guid else None
                if _is_geom_eligible_item(item) and "subconstruct_mount" not in block.roles:
                    geo, cov_map = _get_projected_geom_and_cov(item, block.rotation_index, catalog, proj_cache)
                    geometries[b_idx] = geo
                    cov_by_slot[b_idx] = cov_map
                    if geo.get("geometry_source") == "obj_mesh" and geo.get("sloped_normals"):
                        geometry_rules_available = True
                        sloped_indices.append(b_idx)

            if not sloped_indices:
                continue

            voxel_bbox = _compute_voxel_bbox(voxel_map)
            exterior_air_cache: dict[tuple[int, int, int], bool] = {}

            def get_cov(b_idx: int, local_voxel: tuple[int, int, int], face_name: str) -> float | None:
                slot_cov = cov_by_slot.get(b_idx)
                return slot_cov.get((local_voxel, face_name)) if slot_cov is not None else None

            for b_idx in sloped_indices:
                inst_idx = instance_by_slot.get(b_idx)
                if inst_idx is not None:
                    all_findings.extend(
                        evaluate_geometry_block(
                            blocks_by_slot[b_idx],
                            inst_idx,
                            voxel_map,
                            blocks_by_slot,
                            instance_by_slot,
                            geometries,
                            get_cov,
                            catalog,
                            slot_index=b_idx,
                            voxel_bbox=voxel_bbox,
                            exterior_air_cache=exterior_air_cache,
                            solve_cache=solve_cache,
                        )
                    )

    # Sort deterministically and assign stable finding IDs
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
        rgb = SEVERITY_COLORS[sev]
        lint_colors.extend(rgb)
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

    bp_summary = loaded.scene["summary"]
    lint_instances = dict(bp_instances)
    lint_instances["lint_severities"] = lint_severities
    lint_instances["lint_colors"] = lint_colors

    scene: dict[str, Any] = {
        "lint_id": lint_id,
        "blueprint_id": loaded.blueprint_id,
        "name": loaded.scene["name"],
        "source_path": loaded.scene.get("source_path"),
        "game_version": loaded.scene.get("game_version"),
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
            "audited_counts": audited_counts,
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
        "constructs": list(loaded.scene["constructs"]),
        "instances": lint_instances,
    }

    return LoadedLint(
        lint_id=lint_id,
        loaded_blueprint=loaded,
        scene=scene,
        lint_severities=lint_severities,
        findings_by_instance=dict(findings_by_instance),
        instance_to_cb=instance_to_cb,
        include_surrounding_armor=opts.include_surrounding_armor,
        global_armor_grid=global_armor_grid,
        local_armor_grids=local_armor_grids,
        armor_profile_cache=armor_profile_cache,
        construct_world_transforms=world_transforms,
    )
