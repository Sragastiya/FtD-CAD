"""D23: oblique broadside and HEAT/HESH air-gap armor raytracer engine.

Performs exact 3D Amanatides-Woo DDA voxel ray marching in native From The Depths
left-handed coordinates (+X Starboard, +Y Up, +Z Bow) to produce clearly labeled
catalog-based engineering estimates of stacked kinetic armor and internal air-gap
interruption for HEAT/HESH protection.
"""

from __future__ import annotations

import math
from statistics import median
from typing import Any

from .blueprint import BlockRecord, LoadedBlueprint
from .voxel_graph import block_world_voxels, get_construct_world_transforms

MAX_RAYS = 512
MAX_RAY_DISTANCE = 2000.0
MAX_SEGMENTS_PER_RAY = 512
_CAVEAT = (
    "Catalog-based engineering estimate; in-game armor stacking, oblique ricochet, "
    "HEAT jet attenuation, HESH spall, and sub-construct collision behavior may differ."
)

Vec3 = tuple[float, float, float]
VoxelCoord = tuple[int, int, int]


class ArmorRaytraceError(ValueError):
    """Raised when armor raytrace parameters are invalid or exceed safety caps."""


def _require_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise ArmorRaytraceError(f"{name} must be a finite number, not boolean")
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ArmorRaytraceError(f"{name} must be a finite number") from exc
    if not math.isfinite(parsed):
        raise ArmorRaytraceError(f"{name} must be a finite number")
    return parsed


def _require_bool(value: Any, name: str) -> bool:
    if isinstance(value, bool):
        return value
    raise ArmorRaytraceError(f"{name} must be a boolean")


def _require_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ArmorRaytraceError(f"{name} must be an integer")
    return value


def _require_vec3(value: Any, name: str) -> Vec3:
    if isinstance(value, (str, bytes)) or not isinstance(value, (tuple, list)) or len(value) != 3:
        raise ArmorRaytraceError(f"{name} must contain three finite numbers")
    return (
        _require_finite_float(value[0], f"{name}[0]"),
        _require_finite_float(value[1], f"{name}[1]"),
        _require_finite_float(value[2], f"{name}[2]"),
    )


def _normalize_vec3(vec: Vec3, name: str = "direction") -> Vec3:
    length = math.sqrt(vec[0] * vec[0] + vec[1] * vec[1] + vec[2] * vec[2])
    if not math.isfinite(length) or length <= 1e-12:
        raise ArmorRaytraceError(f"{name} must be a non-zero vector")
    return (vec[0] / length, vec[1] / length, vec[2] / length)


def _is_armor(block: BlockRecord) -> bool:
    return "armor" in (block.roles or ())


def _is_decoration(block: BlockRecord) -> bool:
    return "decoration" in (block.roles or ())


def _build_grid(
    loaded: LoadedBlueprint,
    *,
    include_subconstructs: bool,
    include_decorations: bool,
) -> tuple[dict[VoxelCoord, BlockRecord], tuple[Vec3, Vec3] | None]:
    """Build world-space voxel lookup and half-voxel-padded AABB bounds once."""
    if loaded is None or getattr(loaded, "construct_blocks", None) is None:
        raise ArmorRaytraceError("loaded blueprint is required")
    transforms = get_construct_world_transforms(loaded)
    voxels: dict[VoxelCoord, BlockRecord] = {}
    min_x = min_y = min_z = math.inf
    max_x = max_y = max_z = -math.inf

    for ci, blocks in enumerate(loaded.construct_blocks):
        if ci > 0 and not include_subconstructs:
            continue
        if ci >= len(transforms):
            continue
        pos, rot = transforms[ci]
        for block in blocks:
            if not include_decorations and _is_decoration(block):
                continue
            for coord in block_world_voxels(block, pos, rot):
                if coord not in voxels:
                    voxels[coord] = block
                    cx, cy, cz = coord
                    if cx < min_x:
                        min_x = cx
                    if cy < min_y:
                        min_y = cy
                    if cz < min_z:
                        min_z = cz
                    if cx > max_x:
                        max_x = cx
                    if cy > max_y:
                        max_y = cy
                    if cz > max_z:
                        max_z = cz

    if not voxels:
        return voxels, None
    bounds = (
        (float(min_x) - 0.5, float(min_y) - 0.5, float(min_z) - 0.5),
        (float(max_x) + 0.5, float(max_y) + 0.5, float(max_z) + 0.5),
    )
    return voxels, bounds


def _unit_normal_or_fallback(raw_normal: tuple[float, float, float], ray_dir: Vec3) -> Vec3:
    nx, ny, nz = raw_normal
    mag = math.sqrt(nx * nx + ny * ny + nz * nz)
    if mag > 1e-12:
        return (nx / mag, ny / mag, nz / mag)
    # Ray started inside the occupied AABB without crossing an entry face.
    return (-ray_dir[0], -ray_dir[1], -ray_dir[2])


def _march_dda(
    voxels: dict[VoxelCoord, BlockRecord],
    bounds: tuple[Vec3, Vec3] | None,
    origin: Vec3,
    direction: Vec3,
    max_distance: float,
):
    """Yield `(voxel, block_or_none, unit_entry_normal, path_len_m)` via 3D DDA."""
    if not voxels or bounds is None:
        return
    mins, maxs = bounds
    enter = 0.0
    leave = max_distance
    for axis in range(3):
        d = direction[axis]
        if abs(d) < 1e-15:
            if origin[axis] < mins[axis] or origin[axis] > maxs[axis]:
                return
            continue
        t0 = (mins[axis] - origin[axis]) / d
        t1 = (maxs[axis] - origin[axis]) / d
        if t0 > t1:
            t0, t1 = t1, t0
        if t0 > enter:
            enter = t0
        if t1 < leave:
            leave = t1
        if leave <= enter:
            return

    t = max(0.0, enter)
    eps = 1e-10
    probe_t = min(leave, t + eps)
    cell = [
        math.floor(origin[0] + direction[0] * probe_t + 0.5),
        math.floor(origin[1] + direction[1] * probe_t + 0.5),
        math.floor(origin[2] + direction[2] * probe_t + 0.5),
    ]
    step = [
        1 if direction[i] > 0.0 else (-1 if direction[i] < 0.0 else 0)
        for i in range(3)
    ]
    tmax: list[float] = []
    tdelta: list[float] = []
    for i in range(3):
        if step[i] == 0:
            tmax.append(math.inf)
            tdelta.append(math.inf)
        else:
            boundary = cell[i] + (0.5 if step[i] > 0 else -0.5)
            tmax.append((boundary - origin[i]) / direction[i])
            tdelta.append(1.0 / abs(direction[i]))

    entry_raw = [0.0, 0.0, 0.0]
    if enter > 0.0:
        for i in range(3):
            if step[i] == 0:
                continue
            near_face = mins[i] if step[i] > 0 else maxs[i]
            near_t = (near_face - origin[i]) / direction[i]
            if abs(near_t - enter) <= 1e-9:
                entry_raw[i] = float(-step[i])
    normal = _unit_normal_or_fallback((entry_raw[0], entry_raw[1], entry_raw[2]), direction)

    while t < leave - eps:
        nxt = min(leave, tmax[0], tmax[1], tmax[2])
        if nxt > t + 1e-12:
            key = (cell[0], cell[1], cell[2])
            yield key, voxels.get(key), normal, nxt - t
        if nxt >= leave - eps:
            break
        tied = [i for i in range(3) if abs(tmax[i] - nxt) <= eps]
        normal_raw = [0.0, 0.0, 0.0]
        for i in tied:
            cell[i] += step[i]
            normal_raw[i] = float(-step[i])
            tmax[i] += tdelta[i]
        normal = _unit_normal_or_fallback(
            (normal_raw[0], normal_raw[1], normal_raw[2]), direction
        )
        t = nxt


def _raytrace_with_grid(
    voxels: dict[VoxelCoord, BlockRecord],
    bounds: tuple[Vec3, Vec3] | None,
    *,
    origin: Vec3,
    direction: Vec3,
    max_distance: float,
) -> dict[str, Any]:
    runs: list[dict[str, Any]] = []
    for coord, block, normal, length in _march_dda(voxels, bounds, origin, direction, max_distance):
        key = None if block is None else (block.construct_index, block.block_index)
        if runs and runs[-1]["key"] == key:
            runs[-1]["length"] += length
        else:
            runs.append(
                {
                    "key": key,
                    "block": block,
                    "coord": coord,
                    "normal": normal,
                    "length": length,
                }
            )

    first_hit = next((i for i, run in enumerate(runs) if run["block"] is not None), None)
    last_hit = next(
        (i for i in range(len(runs) - 1, -1, -1) if runs[i]["block"] is not None),
        None,
    )

    all_segments: list[dict[str, Any]] = []
    for i, run in enumerate(runs):
        block: BlockRecord | None = run["block"]
        if block is None:
            if first_hit is None or last_hit is None or not (first_hit < i < last_hit):
                continue
            if all_segments and all_segments[-1]["kind"] == "air_gap":
                all_segments[-1]["path_length_m"] += run["length"]
            else:
                all_segments.append(
                    {
                        "kind": "air_gap",
                        "path_length_m": float(run["length"]),
                    }
                )
            continue

        armor = _is_armor(block)
        # Immediately backing block along the ray with no intervening air gap.
        next_run = runs[i + 1] if i + 1 < len(runs) else None
        next_block: BlockRecord | None = next_run["block"] if next_run is not None else None
        backing_bonus = 0.0
        if (
            armor
            and next_block is not None
            and (next_block.construct_index, next_block.block_index)
            != (block.construct_index, block.block_index)
            and _is_armor(next_block)
        ):
            backing_bonus = 0.2 * float(next_block.armour_class)

        base_ac = float(block.armour_class)
        stacked_ac = base_ac + backing_bonus
        nx, ny, nz = run["normal"]
        dot = max(-1.0, min(1.0, -(direction[0] * nx + direction[1] * ny + direction[2] * nz)))
        incidence_deg = math.degrees(math.acos(dot))

        all_segments.append(
            {
                "kind": "block",
                "construct_index": int(block.construct_index),
                "block_index": int(block.block_index),
                "guid": block.guid,
                "display_name": block.display_name,
                "material_group": block.material_group,
                "is_armor": armor,
                "armour_for_heat_and_hesh": bool(
                    (block.flags or {}).get("armour_for_heat_and_hesh", False)
                ),
                "health": float(block.health),
                "base_ac": base_ac,
                "stacked_ac": stacked_ac,
                "path_length_m": float(run["length"]),
                "entry_voxel": [int(run["coord"][0]), int(run["coord"][1]), int(run["coord"][2])],
                "entry_normal": [round(nx, 6), round(ny, 6), round(nz, 6)],
                "incidence_angle_deg": incidence_deg,
            }
        )

    # Deduplicate multi-voxel blocks when summing total HP and kinetic EHP.
    unique_blocks: dict[tuple[int, int], dict[str, Any]] = {}
    for seg in all_segments:
        if seg["kind"] != "block":
            continue
        ident = (seg["construct_index"], seg["block_index"])
        if ident not in unique_blocks:
            unique_blocks[ident] = seg

    raw_hp = sum(s["health"] for s in unique_blocks.values())
    stacked_kinetic_ehp = sum(
        s["health"] * (s["stacked_ac"] / 40.0) for s in unique_blocks.values()
    )

    gaps = [s for s in all_segments if s["kind"] == "air_gap"]
    first_armor_i = next(
        (i for i, s in enumerate(all_segments) if s["kind"] == "block" and s["is_armor"]),
        None,
    )
    first_gap_after_armor_i = (
        next(
            (i for i in range(first_armor_i + 1, len(all_segments)) if all_segments[i]["kind"] == "air_gap"),
            None,
        )
        if first_armor_i is not None
        else None
    )

    if first_armor_i is not None and first_gap_after_armor_i is not None:
        first_air_gap_depth_m: float | None = sum(
            s["path_length_m"]
            for s in all_segments[first_armor_i:first_gap_after_armor_i]
            if s["kind"] == "block"
        )
        inner_after_gap = any(
            s["kind"] == "block" for s in all_segments[first_gap_after_armor_i + 1 :]
        )
        before_gap_armor = [
            s
            for s in all_segments[first_armor_i:first_gap_after_armor_i]
            if s["kind"] == "block" and s["is_armor"]
        ]
        heat_stopped = bool(inner_after_gap and before_gap_armor)
        hesh_spall_ac: float | None = (
            float(before_gap_armor[-1]["base_ac"]) if before_gap_armor else None
        )
    else:
        first_air_gap_depth_m = None
        heat_stopped = False
        all_armor = [s for s in all_segments if s["kind"] == "block" and s["is_armor"]]
        hesh_spall_ac = float(all_armor[-1]["base_ac"]) if all_armor else None

    total_segments = len(all_segments)
    truncated = total_segments > MAX_SEGMENTS_PER_RAY
    returned_segments = all_segments[:MAX_SEGMENTS_PER_RAY] if truncated else all_segments

    return {
        "is_engineering_estimate": True,
        "caveat": _CAVEAT,
        "origin": [float(origin[0]), float(origin[1]), float(origin[2])],
        "direction": [float(direction[0]), float(direction[1]), float(direction[2])],
        "segments": returned_segments,
        "total_segments": total_segments,
        "truncated": truncated,
        "total_raw_hp": float(raw_hp),
        "stacked_kinetic_ehp": float(stacked_kinetic_ehp),
        "air_gap_count": len(gaps),
        "max_air_gap_m": max((float(g["path_length_m"]) for g in gaps), default=0.0),
        "first_air_gap_depth_m": first_air_gap_depth_m,
        "heat_stopped_by_airgap": heat_stopped,
        "hesh_spall_ac": hesh_spall_ac,
    }


def raytrace_armor(
    loaded: LoadedBlueprint,
    *,
    origin: Any,
    direction: Any,
    max_distance: float = 500.0,
    include_subconstructs: bool = True,
    include_decorations: bool = False,
) -> dict[str, Any]:
    """Cast a single 3D DDA armor ray through a blueprint."""
    start = _require_vec3(origin, "origin")
    vec = _normalize_vec3(_require_vec3(direction, "direction"), "direction")
    limit = _require_finite_float(max_distance, "max_distance")
    if not (0.0 < limit <= MAX_RAY_DISTANCE):
        raise ArmorRaytraceError(
            f"max_distance must satisfy 0 < max_distance <= {MAX_RAY_DISTANCE}"
        )
    inc_sc = _require_bool(include_subconstructs, "include_subconstructs")
    inc_deco = _require_bool(include_decorations, "include_decorations")
    voxels, bounds = _build_grid(
        loaded,
        include_subconstructs=inc_sc,
        include_decorations=inc_deco,
    )
    return _raytrace_with_grid(
        voxels,
        bounds,
        origin=start,
        direction=vec,
        max_distance=limit,
    )


def _broadside_direction(azimuth_deg: float, elevation_deg: float) -> Vec3:
    """Compute incoming ray travel direction in FtD left-handed coordinates.

    Convention:
    - `azimuth_deg = 0` fires from Bow (+Z) toward -Z -> `(0, 0, -1)`.
    - `azimuth_deg = 90` fires from Starboard (+X) toward -X -> `(-1, 0, 0)`.
    - `elevation_deg > 0` fires downward from above the XZ horizon -> `dy < 0`.
    """
    az = math.radians(azimuth_deg)
    el = math.radians(elevation_deg)
    cos_el = math.cos(el)
    return _normalize_vec3(
        (-math.sin(az) * cos_el, -math.sin(el), -math.cos(az) * cos_el),
        "direction",
    )


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def sweep_broadside_armor(
    loaded: LoadedBlueprint,
    *,
    azimuth_deg: float = 90.0,
    elevation_deg: float = 0.0,
    target_roles: Any = ("heart", "volatile"),
    grid_step: int = 1,
    max_rays: int = 128,
    include_subconstructs: bool = True,
    include_decorations: bool = False,
) -> dict[str, Any]:
    """Cast a bounded broadside sweep of oblique armor rays, building the voxel grid once."""
    az = _require_finite_float(azimuth_deg, "azimuth_deg")
    el = _require_finite_float(elevation_deg, "elevation_deg")
    if not (-89.0 <= el <= 89.0):
        raise ArmorRaytraceError("elevation_deg must satisfy -89.0 <= elevation_deg <= 89.0")
    step = _require_int(grid_step, "grid_step")
    if step < 1:
        raise ArmorRaytraceError("grid_step must be >= 1")
    ray_cap = _require_int(max_rays, "max_rays")
    if not (1 <= ray_cap <= MAX_RAYS):
        raise ArmorRaytraceError(f"max_rays must satisfy 1 <= max_rays <= {MAX_RAYS}")
    inc_sc = _require_bool(include_subconstructs, "include_subconstructs")
    inc_deco = _require_bool(include_decorations, "include_decorations")

    if not isinstance(target_roles, (tuple, list)) or any(
        not isinstance(role, str) for role in target_roles
    ):
        raise ArmorRaytraceError("target_roles must be a sequence of strings")

    direction = _broadside_direction(az, el)
    voxels, bounds = _build_grid(
        loaded,
        include_subconstructs=inc_sc,
        include_decorations=inc_deco,
    )

    rays: list[dict[str, Any]] = []
    if voxels and bounds is not None:
        mins, maxs = bounds
        corners = [
            (x, y, z)
            for x in (mins[0], maxs[0])
            for y in (mins[1], maxs[1])
            for z in (mins[2], maxs[2])
        ]
        proj_d = [_dot(c, direction) for c in corners]
        d_min = min(proj_d)
        d_max = max(proj_d)
        standoff = (d_max - d_min) + 4.0
        ray_dist = min(MAX_RAY_DISTANCE, max(20.0, standoff + (d_max - d_min) + 8.0))

        roles_set = {r.strip() for r in target_roles if r.strip()}
        target_points: list[Vec3] = []
        if roles_set:
            seen_blocks: set[tuple[int, int]] = set()
            for coord in sorted(voxels.keys()):
                blk = voxels[coord]
                ident = (blk.construct_index, blk.block_index)
                if ident in seen_blocks:
                    continue
                if roles_set.intersection(blk.roles or ()):
                    seen_blocks.add(ident)
                    wc = blk.world_center
                    if (
                        isinstance(wc, (list, tuple))
                        and len(wc) == 3
                        and all(math.isfinite(float(v)) for v in wc)
                    ):
                        target_points.append((float(wc[0]), float(wc[1]), float(wc[2])))
                    else:
                        target_points.append((float(coord[0]), float(coord[1]), float(coord[2])))

        if target_points:
            # Uniformly stride if there are more vital targets than ray_cap.
            if len(target_points) > ray_cap:
                stride = len(target_points) / float(ray_cap)
                selected_targets = [
                    target_points[min(len(target_points) - 1, int(i * stride))]
                    for i in range(ray_cap)
                ]
            else:
                selected_targets = target_points
            for target in selected_targets:
                shift = (_dot(target, direction) - d_min) + 2.0
                origin: Vec3 = (
                    target[0] - direction[0] * shift,
                    target[1] - direction[1] * shift,
                    target[2] - direction[2] * shift,
                )
                rays.append(
                    _raytrace_with_grid(
                        voxels,
                        bounds,
                        origin=origin,
                        direction=direction,
                        max_distance=ray_dist,
                    )
                )
        else:
            # Regular broadside projection grid using an orthonormal basis perpendicular to direction.
            up_ref: Vec3 = (0.0, 1.0, 0.0) if abs(direction[1]) < 0.99 else (0.0, 0.0, 1.0)
            right = _normalize_vec3(_cross(up_ref, direction), "basis_right")
            up = _normalize_vec3(_cross(direction, right), "basis_up")
            proj_u = [_dot(c, right) for c in corners]
            proj_v = [_dot(c, up) for c in corners]
            u_lo, u_hi = math.ceil(min(proj_u)), math.floor(max(proj_u))
            v_lo, v_hi = math.ceil(min(proj_v)), math.floor(max(proj_v))
            if u_lo > u_hi:
                u_mid = round(0.5 * (min(proj_u) + max(proj_u)))
                u_lo = u_hi = int(u_mid)
            if v_lo > v_hi:
                v_mid = round(0.5 * (min(proj_v) + max(proj_v)))
                v_lo = v_hi = int(v_mid)

            start_d = d_min - 2.0
            for v_val in range(v_lo, v_hi + 1, step):
                for u_val in range(u_lo, u_hi + 1, step):
                    if len(rays) >= ray_cap:
                        break
                    origin = (
                        right[0] * u_val + up[0] * v_val + direction[0] * start_d,
                        right[1] * u_val + up[1] * v_val + direction[1] * start_d,
                        right[2] * u_val + up[2] * v_val + direction[2] * start_d,
                    )
                    rays.append(
                        _raytrace_with_grid(
                            voxels,
                            bounds,
                            origin=origin,
                            direction=direction,
                            max_distance=ray_dist,
                        )
                    )
                if len(rays) >= ray_cap:
                    break

    hit_rays = [r for r in rays if r["segments"]]
    ehp_values = [r["stacked_kinetic_ehp"] for r in hit_rays]
    weakest_ray = min(hit_rays, key=lambda r: r["stacked_kinetic_ehp"], default=None)

    return {
        "is_engineering_estimate": True,
        "caveat": _CAVEAT,
        "azimuth_deg": az,
        "elevation_deg": el,
        "direction": [float(direction[0]), float(direction[1]), float(direction[2])],
        "ray_count": len(rays),
        "hit_count": len(hit_rays),
        "min_stacked_kinetic_ehp": min(ehp_values) if ehp_values else None,
        "median_stacked_kinetic_ehp": float(median(ehp_values)) if ehp_values else None,
        "max_stacked_kinetic_ehp": max(ehp_values) if ehp_values else None,
        "air_gap_protected_pct": (
            100.0 * sum(1 for r in hit_rays if r["heat_stopped_by_airgap"]) / len(hit_rays)
            if hit_rays
            else 0.0
        ),
        "weakest_ray": weakest_ray,
        "rays": rays,
    }
