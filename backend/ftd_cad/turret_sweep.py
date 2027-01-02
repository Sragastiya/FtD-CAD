"""D22: turret / spinblock sweep-collision checker engine.

Sweeps a sub-construct (and optionally its descendants) about an axis and
reports where its world voxels would collide with static obstacle voxels
(hull superstructure, ancestors, and optionally sibling sub-constructs).

Angles are in degrees, axis is expressed in the target construct's local
frame (the frame ``local_rotation`` composes into), and rotation uses native
FtD left-handed quaternion math from ``rotations.py``.
"""

from __future__ import annotations

import math
from typing import Any

from .blueprint import IDENTITY_POS, IDENTITY_ROT
from .rotations import Quat, Vec3, combine_transform, parse_quat, parse_vec3, quat_mul, quat_rotate
from .voxel_graph import block_local_voxels, block_world_voxels, get_construct_world_transforms

MAX_SWEEP_SAMPLES = 720
MAX_COLLISION_RECORDS = 500


class TurretSweepError(ValueError):
    """Raised when turret-sweep inputs are invalid."""


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _finite_float(value: Any, name: str) -> float:
    if not _is_number(value):
        raise TurretSweepError(f"{name} must be a finite number, got {value!r}")
    result = float(value)
    if not math.isfinite(result):
        raise TurretSweepError(f"{name} must be a finite number, got {value!r}")
    return result


def _is_decoration(block: Any) -> bool:
    roles = getattr(block, "roles", None) or []
    try:
        return "decoration" in roles
    except TypeError:
        return False


def _axis_angle_quat(axis: Vec3, angle_deg: float) -> Quat:
    half = math.radians(angle_deg) * 0.5
    s = math.sin(half)
    return (axis[0] * s, axis[1] * s, axis[2] * s, math.cos(half))


def _world_voxels_from_local(
    local_voxels: list[tuple[int, int, int]], world_pos: Vec3, world_rot: Quat
) -> list[tuple[int, int, int]]:
    """Rotate local voxels into world voxel coords (same rounding/dedupe as
    ``voxel_graph.block_world_voxels``) from precomputed local voxels."""
    wx0, wy0, wz0 = world_pos
    result: list[tuple[int, int, int]] = []
    seen: set[tuple[int, int, int]] = set()
    for lx, ly, lz in local_voxels:
        rx, ry, rz = quat_rotate(world_rot, (float(lx), float(ly), float(lz)))
        wx, wy, wz = wx0 + rx, wy0 + ry, wz0 + rz
        if not (math.isfinite(wx) and math.isfinite(wy) and math.isfinite(wz)):
            continue
        coord = (math.floor(wx + 0.5), math.floor(wy + 0.5), math.floor(wz + 0.5))
        if coord not in seen:
            seen.add(coord)
            result.append(coord)
    return result


def _build_hierarchy(loaded: Any) -> tuple[dict[int, int | None], dict[int, list[int]], dict[int, dict[str, Any]]]:
    constructs = []
    scene = getattr(loaded, "scene", None)
    if isinstance(scene, dict):
        raw = scene.get("constructs")
        if isinstance(raw, (list, tuple)):
            constructs = raw
    entries: dict[int, dict[str, Any]] = {}
    for entry in constructs:
        if not isinstance(entry, dict) or "index" not in entry:
            continue
        try:
            idx = int(entry["index"])  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
        entries[idx] = entry
    parent: dict[int, int | None] = {}
    children: dict[int, list[int]] = {}
    n = len(loaded.construct_blocks)
    for idx in range(n):
        entry = entries.get(idx)
        p: int | None = None
        if entry is not None and idx != 0:
            raw_parent = entry.get("parent_index")
            if raw_parent is not None and not isinstance(raw_parent, bool):
                try:
                    p = int(raw_parent)  # type: ignore[arg-type]
                except (TypeError, ValueError):
                    p = None
                if p is not None and not (0 <= p < n):
                    p = None
        parent[idx] = p
        if p is not None:
            children.setdefault(p, []).append(idx)
    for key in children:
        children[key].sort()
    return parent, children, entries


def _ancestors(parent: dict[int, int | None], target: int) -> list[int]:
    out: list[int] = []
    seen: set[int] = set()
    curr = parent.get(target)
    while curr is not None and curr not in seen:
        seen.add(curr)
        out.append(curr)
        curr = parent.get(curr)
    return out


def _descendants(children: dict[int, list[int]], target: int) -> list[int]:
    """All recursive descendants in deterministic BFS order."""
    out: list[int] = []
    seen: set[int] = {target}
    queue: list[int] = list(children.get(target, []))
    while queue:
        curr = queue.pop(0)
        if curr in seen:
            continue
        seen.add(curr)
        out.append(curr)
        queue.extend(children.get(curr, []))
    return out


def _estimate_sample_count(min_angle: float, max_angle: float, step: float, is_full_circle: bool) -> int:
    """Compute exact sweep sample count in O(1) before allocating the angle list."""
    span = max_angle - min_angle
    if span <= 0.0:
        return 1
    if is_full_circle:
        return max(1, int(math.ceil((span - 1e-9) / step)))
    n_steps = int(math.floor((span + 1e-9) / step))
    last = min_angle + n_steps * step
    count = n_steps + 1
    if last < max_angle - 1e-9:
        count += 1
    return max(1, count)


def _generate_angles(
    min_angle: float,
    max_angle: float,
    step: float,
    is_full_circle: bool,
    *,
    max_samples: int = MAX_SWEEP_SAMPLES,
) -> list[float]:
    span = max_angle - min_angle
    if span <= 0.0:
        return [min_angle]
    angles: list[float] = []
    if is_full_circle:
        # Exclude the duplicate endpoint (min+360 == min orientation).
        i = 0
        while True:
            angle = min_angle + i * step
            if angle >= max_angle - 1e-9:
                break
            if len(angles) >= max_samples:
                raise TurretSweepError(
                    f"sweep exceeds MAX_SWEEP_SAMPLES={MAX_SWEEP_SAMPLES}"
                )
            angles.append(angle)
            i += 1
        if not angles:
            angles = [min_angle]
        return angles
    i = 0
    while True:
        angle = min_angle + i * step
        if angle > max_angle + 1e-9:
            break
        if len(angles) >= max_samples:
            raise TurretSweepError(
                f"sweep exceeds MAX_SWEEP_SAMPLES={MAX_SWEEP_SAMPLES}"
            )
        # Clamp tiny float overshoot on the final aligned sample.
        angles.append(max_angle if abs(angle - max_angle) <= 1e-9 else angle)
        i += 1
    if angles and angles[-1] < max_angle - 1e-9:
        if len(angles) >= max_samples:
            raise TurretSweepError(
                f"sweep exceeds MAX_SWEEP_SAMPLES={MAX_SWEEP_SAMPLES}"
            )
        angles.append(max_angle)
    if not angles:
        angles = [min_angle]
    return angles


def _merge_arcs(
    flags: list[bool],
    angles: list[float],
    peaks: list[int],
    *,
    is_full_circle: bool,
    min_angle: float,
    max_angle: float,
) -> list[dict[str, Any]]:
    """Merge contiguous True samples into arcs.

    ``span_deg`` is ``end_deg - start_deg`` (wrapped for a 0/360-crossing arc
    on a full-circle sweep, whose ``end_deg`` is the small wrapped angle).
    A full-circle all-True sweep yields one arc ``min -> max`` spanning 360.
    """
    n = len(angles)
    if n == 0:
        return []
    if all(flags):
        return [{
            "start_deg": float(min_angle),
            "end_deg": float(max_angle),
            "span_deg": float(max_angle - min_angle),
            "peak_collision_voxels": int(max(peaks) if peaks else 0),
            "sample_count": n,
        }]
    runs: list[tuple[int, int]] = []  # inclusive index ranges, linear
    i = 0
    while i < n:
        if flags[i]:
            j = i
            while j + 1 < n and flags[j + 1]:
                j += 1
            runs.append((i, j))
            i = j + 1
        else:
            i += 1
    if is_full_circle and len(runs) >= 2 and flags[0] and flags[-1]:
        first = runs[0]
        last = runs[-1]
        # Wrapped arc: starts in the tail run, ends in the head run.
        start_idx, end_idx = last[0], first[1]
        start_deg = float(angles[start_idx])
        end_deg = float(angles[end_idx])
        span = (end_deg - start_deg) % 360.0
        peak = 0
        count = 0
        for idx in range(last[0], n):
            peak = max(peak, peaks[idx])
            count += 1
        for idx in range(0, first[1] + 1):
            peak = max(peak, peaks[idx])
            count += 1
        wrap_arc = {
            "start_deg": start_deg,
            "end_deg": end_deg,
            "span_deg": float(span),
            "peak_collision_voxels": int(peak),
            "sample_count": count,
        }
        middle = runs[1:-1]
        arcs: list[dict[str, Any]] = []
        for s, e in middle:
            arcs.append({
                "start_deg": float(angles[s]),
                "end_deg": float(angles[e]),
                "span_deg": float(angles[e] - angles[s]),
                "peak_collision_voxels": int(max(peaks[s:e + 1]) if e >= s else 0),
                "sample_count": e - s + 1,
            })
        arcs.append(wrap_arc)
        arcs.sort(key=lambda a: a["start_deg"])
        return arcs
    arcs = []
    for s, e in runs:
        arcs.append({
            "start_deg": float(angles[s]),
            "end_deg": float(angles[e]),
            "span_deg": float(angles[e] - angles[s]),
            "peak_collision_voxels": int(max(peaks[s:e + 1]) if e >= s else 0),
            "sample_count": e - s + 1,
        })
    return arcs


def check_turret_sweep(
    loaded: Any,
    *,
    construct_index: int,
    min_angle_deg: float = 0.0,
    max_angle_deg: float = 360.0,
    step_deg: float = 5.0,
    axis: tuple[float, float, float] = (0.0, 1.0, 0.0),
    include_descendants: bool = True,
    include_siblings: bool = True,
    mount_clearance_radius_m: float = 1.0,
    include_decorations: bool = False,
) -> dict[str, Any]:
    """Check a turret/spinblock construct sweeping about ``axis`` for collisions.

    Returns a bounded summary dict (see module docstring / spec): blocked and
    clear arcs, per-angle blocked flags, worst angle, and up to
    ``MAX_COLLISION_RECORDS`` collision records.
    """
    # --- validation -----------------------------------------------------
    if loaded is None:
        raise TurretSweepError("loaded blueprint is required")
    construct_blocks = getattr(loaded, "construct_blocks", None)
    if construct_blocks is None:
        raise TurretSweepError("loaded blueprint has no construct_blocks")
    try:
        n_constructs = len(construct_blocks)
    except TypeError as exc:
        raise TurretSweepError("loaded construct_blocks must be a sequence") from exc

    if isinstance(construct_index, bool) or not isinstance(construct_index, int):
        raise TurretSweepError(f"construct_index must be an integer, got {construct_index!r}")
    if not (1 <= construct_index < n_constructs):
        raise TurretSweepError(
            f"construct_index must satisfy 1 <= construct_index < {n_constructs}, got {construct_index}"
        )

    for name, flag in (
        ("include_descendants", include_descendants),
        ("include_siblings", include_siblings),
        ("include_decorations", include_decorations),
    ):
        if not isinstance(flag, bool):
            raise TurretSweepError(f"{name} must be a boolean, got {flag!r}")

    min_angle = _finite_float(min_angle_deg, "min_angle_deg")
    max_angle = _finite_float(max_angle_deg, "max_angle_deg")
    step = _finite_float(step_deg, "step_deg")
    clearance = _finite_float(mount_clearance_radius_m, "mount_clearance_radius_m")

    if step < 0.5 or step > 90.0:
        raise TurretSweepError(f"step_deg must satisfy 0.5 <= step_deg <= 90.0, got {step}")
    if max_angle < min_angle:
        raise TurretSweepError(
            f"max_angle_deg ({max_angle}) must be >= min_angle_deg ({min_angle})"
        )
    if clearance < 0.0:
        raise TurretSweepError(f"mount_clearance_radius_m must be >= 0.0, got {clearance}")

    # axis: non-zero finite 3-vector, normalized internally
    if isinstance(axis, (str, bytes)) or not isinstance(axis, (list, tuple)) or len(axis) != 3:
        raise TurretSweepError(f"axis must be a 3-element vector, got {axis!r}")
    ax = [_finite_float(axis[i], f"axis[{i}]") for i in range(3)]
    norm = math.sqrt(ax[0] ** 2 + ax[1] ** 2 + ax[2] ** 2)
    if not math.isfinite(norm) or norm <= 1e-12:
        raise TurretSweepError("axis must be a non-zero vector")
    axis_n: Vec3 = (ax[0] / norm, ax[1] / norm, ax[2] / norm)

    span = max_angle - min_angle
    is_full_circle = math.isclose(span, 360.0, rel_tol=0.0, abs_tol=1e-9)
    estimated_samples = _estimate_sample_count(min_angle, max_angle, step, is_full_circle)
    if estimated_samples > MAX_SWEEP_SAMPLES:
        raise TurretSweepError(
            f"sweep would require {estimated_samples} samples, exceeding MAX_SWEEP_SAMPLES={MAX_SWEEP_SAMPLES}"
        )
    angles = _generate_angles(
        min_angle,
        max_angle,
        step,
        is_full_circle,
        max_samples=MAX_SWEEP_SAMPLES,
    )
    if not angles:
        raise TurretSweepError("sweep produces no samples")

    # --- hierarchy --------------------------------------------------------
    parent, children, entries = _build_hierarchy(loaded)
    world_transforms = get_construct_world_transforms(loaded)
    # Pad defensively if transforms are short.
    while len(world_transforms) < n_constructs:
        world_transforms.append((IDENTITY_POS, IDENTITY_ROT))

    descendants_all = _descendants(children, construct_index)
    moving_set: set[int] = {construct_index}
    if include_descendants:
        moving_set.update(descendants_all)
    moving_sorted = sorted(moving_set)

    ancestor_list = _ancestors(parent, construct_index)
    if include_siblings:
        obstacle_set = set(range(n_constructs)) - moving_set - set(descendants_all)
        obstacle_set.update(ancestor_list)
    else:
        obstacle_set = (set(ancestor_list) | {0}) - moving_set
    obstacle_sorted = sorted(obstacle_set)

    def local_transform(idx: int) -> tuple[Vec3, Quat]:
        entry = entries.get(idx)
        if entry is None or idx == 0:
            return IDENTITY_POS, IDENTITY_ROT
        return (
            parse_vec3(entry.get("local_position"), default=IDENTITY_POS),
            parse_quat(entry.get("local_rotation"), default=IDENTITY_ROT),
        )

    target_local_pos, target_local_rot = local_transform(construct_index)
    target_parent_idx = parent.get(construct_index)
    if target_parent_idx is not None:
        parent_world_pos, parent_world_rot = world_transforms[target_parent_idx]
    else:
        parent_world_pos, parent_world_rot = IDENTITY_POS, IDENTITY_ROT
    pivot_pos: Vec3 = world_transforms[construct_index][0]

    # --- static obstacle occupancy ---------------------------------------
    obstacle_map: dict[tuple[int, int, int], tuple[int, int]] = {}
    clearance_sq = clearance * clearance
    px, py, pz = float(pivot_pos[0]), float(pivot_pos[1]), float(pivot_pos[2])
    for obs_c in obstacle_sorted:
        w_pos, w_rot = world_transforms[obs_c]
        blocks = construct_blocks[obs_c]
        for obs_b, block in enumerate(blocks):
            if _is_decoration(block) and not include_decorations:
                continue
            for voxel in block_world_voxels(block, w_pos, w_rot):
                if clearance > 0.0:
                    dx = voxel[0] - px
                    dy = voxel[1] - py
                    dz = voxel[2] - pz
                    if dx * dx + dy * dy + dz * dz <= clearance_sq:
                        continue
                if voxel not in obstacle_map:
                    obstacle_map[voxel] = (obs_c, obs_b)

    # --- moving blocks (precomputed records + local voxels) ---------------
    moving_blocks: list[tuple[int, int, Any, list[tuple[int, int, int]]]] = []
    for mov_c in moving_sorted:
        for mov_b, block in enumerate(construct_blocks[mov_c]):
            if _is_decoration(block) and not include_decorations:
                continue
            moving_blocks.append((mov_c, mov_b, block, block_local_voxels(block)))

    # BFS order over the moving subtree so parents are resolved first.
    moving_order: list[int] = [construct_index]
    queue = list(children.get(construct_index, [])) if include_descendants else []
    seen_order = {construct_index}
    while queue:
        curr = queue.pop(0)
        if curr in seen_order or curr not in moving_set:
            continue
        seen_order.add(curr)
        moving_order.append(curr)
        queue.extend(children.get(curr, []))

    # --- sweep --------------------------------------------------------------
    collisions: list[dict[str, Any]] = []
    total_collisions = 0
    per_angle_counts: list[int] = []
    per_angle_blocked: list[bool] = []

    for theta in angles:
        q_delta = _axis_angle_quat(axis_n, theta)
        swept_rot_target = quat_mul(target_local_rot, q_delta)
        target_world = combine_transform(
            parent_world_pos, parent_world_rot, target_local_pos, swept_rot_target
        )
        swept: dict[int, tuple[Vec3, Quat]] = {construct_index: target_world}
        for mov_c in moving_order[1:]:
            mov_parent = parent.get(mov_c)
            # Parent is within the moving subtree by construction; fall back safely.
            if mov_parent is not None and mov_parent in swept:
                base_pos, base_rot = swept[mov_parent]
            elif mov_parent is not None:
                base_pos, base_rot = world_transforms[mov_parent]
            else:
                base_pos, base_rot = IDENTITY_POS, IDENTITY_ROT
            l_pos, l_rot = local_transform(mov_c)
            swept[mov_c] = combine_transform(base_pos, base_rot, l_pos, l_rot)

        angle_count = 0
        for mov_c, mov_b, _block, local_voxels in moving_blocks:
            w_pos, w_rot = swept.get(mov_c, world_transforms[mov_c])
            for voxel in _world_voxels_from_local(local_voxels, w_pos, w_rot):
                hit = obstacle_map.get(voxel)
                if hit is None:
                    continue
                angle_count += 1
                total_collisions += 1
                if len(collisions) < MAX_COLLISION_RECORDS:
                    collisions.append({
                        "angle_deg": float(theta),
                        "moving_construct_index": int(mov_c),
                        "moving_block_index": int(mov_b),
                        "obstacle_construct_index": int(hit[0]),
                        "obstacle_block_index": int(hit[1]),
                        "world_voxel": [int(voxel[0]), int(voxel[1]), int(voxel[2])],
                    })
        per_angle_counts.append(angle_count)
        per_angle_blocked.append(angle_count > 0)

    blocked_count = sum(1 for b in per_angle_blocked if b)
    clear_count = len(angles) - blocked_count
    sample_count = len(angles)

    blocked_arcs = _merge_arcs(
        per_angle_blocked, angles, per_angle_counts,
        is_full_circle=is_full_circle, min_angle=min_angle, max_angle=max_angle,
    )
    clear_flags = [not b for b in per_angle_blocked]
    clear_peaks = [0] * sample_count
    clear_arcs = _merge_arcs(
        clear_flags, angles, clear_peaks,
        is_full_circle=is_full_circle, min_angle=min_angle, max_angle=max_angle,
    )

    # In clear arcs the _merge_arcs peak is 0 by construction; keep explicit.
    max_clear_span = max((a["span_deg"] for a in clear_arcs), default=0.0)
    if blocked_count == 0 and clear_arcs:
        # Full-circle all-clear arc already spans 360 via the all-True case.
        max_clear_span = float(clear_arcs[0]["span_deg"]) if len(clear_arcs) == 1 else max_clear_span

    worst_angle: float | None = None
    worst_count = 0
    for angle, count in zip(angles, per_angle_counts):
        if count > worst_count:
            worst_count = count
            worst_angle = float(angle)

    return {
        "construct_index": int(construct_index),
        "moving_construct_indices": moving_sorted,
        "obstacle_construct_indices": obstacle_sorted,
        "min_angle_deg": float(min_angle),
        "max_angle_deg": float(max_angle),
        "step_deg": float(step),
        "axis": [float(axis_n[0]), float(axis_n[1]), float(axis_n[2])],
        "include_descendants": bool(include_descendants),
        "include_siblings": bool(include_siblings),
        "include_decorations": bool(include_decorations),
        "mount_clearance_radius_m": float(clearance),
        "sample_count": int(sample_count),
        "blocked_sample_count": int(blocked_count),
        "clear_sample_count": int(clear_count),
        "blocked_arcs": blocked_arcs,
        "clear_arcs": clear_arcs,
        "angle_samples": [
            {
                "angle_deg": float(a),
                "blocked": bool(b),
                "collision_count": int(c),
            }
            for a, b, c in zip(angles, per_angle_blocked, per_angle_counts)
        ],
        "unobstructed_pct": float(100.0 * clear_count / sample_count) if sample_count else 100.0,
        "max_continuous_clear_arc_deg": float(max_clear_span),
        "is_full_360_clear": bool(blocked_count == 0 and span >= 360.0 - 1e-9),
        "worst_angle_deg": worst_angle,
        "worst_collision_voxels": int(worst_count),
        "collisions": collisions,
        "total_collisions": int(total_collisions),
        "truncated": bool(total_collisions > MAX_COLLISION_RECORDS),
    }
