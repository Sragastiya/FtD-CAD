"""Pure-Python Wavefront `.obj` mesh parser with thread-safe LRU caching."""

from __future__ import annotations

import math
import os
import stat
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Sequence

from .catalog import MeshRecord

MAX_CACHED_MESHES = 512
MAX_OBJ_BYTES = 16 * 1024 * 1024  # 16 MB safety cap per .obj file


class MeshTooLargeError(OSError):
    """Raised when a `.obj` file exceeds `MAX_OBJ_BYTES`."""


_cache_lock = threading.Lock()
_mesh_cache: OrderedDict[
    tuple[str, str, int, int, float, float, float, float, float, float],
    dict[str, Any],
] = OrderedDict()


def clear_mesh_cache() -> None:
    """Clear the parsed `.obj` geometry cache."""
    with _cache_lock:
        _mesh_cache.clear()
    from .geometry import clear_geometry_cache
    from .renderer import clear_render_mesh_cache

    clear_geometry_cache()
    clear_render_mesh_cache()


def _round4(value: float) -> float:
    rounded = round(value, 4)
    return 0.0 if rounded == 0.0 else rounded


def _parse_vec3_tokens(tokens: list[str]) -> tuple[float, float, float] | None:
    if len(tokens) < 4:
        return None
    try:
        x = float(tokens[1])
        y = float(tokens[2])
        z = float(tokens[3])
    except ValueError:
        return None
    if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
        return None
    return (x, y, z)


def _resolve_obj_index(raw: str, count: int) -> int | None:
    if not raw:
        return None
    try:
        idx = int(raw)
    except ValueError:
        return None
    if idx > 0:
        zero_based = idx - 1
    elif idx < 0:
        zero_based = count + idx
    else:
        return None
    if 0 <= zero_based < count:
        return zero_based
    return None


def _normalize(x: float, y: float, z: float) -> tuple[float, float, float] | None:
    mag_sq = x * x + y * y + z * z
    if not math.isfinite(mag_sq) or mag_sq < 1e-24:
        return None
    inv_mag = 1.0 / math.sqrt(mag_sq)
    nx, ny, nz = x * inv_mag, y * inv_mag, z * inv_mag
    if not (math.isfinite(nx) and math.isfinite(ny) and math.isfinite(nz)):
        return None
    return (nx, ny, nz)


def _scale_normal(
    normal: tuple[float, float, float],
    inv_sx: float,
    inv_sy: float,
    inv_sz: float,
) -> tuple[float, float, float] | None:
    return _normalize(normal[0] * inv_sx, normal[1] * inv_sy, normal[2] * inv_sz)


def _face_normal(
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
) -> tuple[float, float, float] | None:
    e1x, e1y, e1z = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
    e2x, e2y, e2z = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
    cx = e1y * e2z - e1z * e2y
    cy = e1z * e2x - e1x * e2z
    cz = e1x * e2y - e1y * e2x
    return _normalize(cx, cy, cz)


def _newell_normal(pts: list[tuple[float, float, float]]) -> tuple[float, float, float] | None:
    nx = ny = nz = 0.0
    n = len(pts)
    for i in range(n):
        x0, y0, z0 = pts[i]
        x1, y1, z1 = pts[(i + 1) % n]
        nx += (y0 - y1) * (z0 + z1)
        ny += (z0 - z1) * (x0 + x1)
        nz += (x0 - x1) * (y0 + y1)
    return _normalize(nx, ny, nz)


def _triangulate_polygon(
    corners: list[tuple[int, int | None]],
    raw_verts: list[tuple[float, float, float] | None],
) -> list[tuple[tuple[int, int | None], tuple[int, int | None], tuple[int, int | None]]]:
    """Triangulate a 3+ vertex face via 2D Newell-plane ear clipping (fan fallback if degenerate)."""
    n = len(corners)
    if n == 3:
        return [(corners[0], corners[1], corners[2])]

    pts = [raw_verts[v] for v, _ in corners]
    if any(p is None for p in pts):
        return []
    pts3: list[tuple[float, float, float]] = [p for p in pts if p is not None]

    normal = _newell_normal(pts3)
    if normal is None:
        return [(corners[0], corners[i], corners[i + 1]) for i in range(1, n - 1)]

    # Build orthonormal basis (u, v) on the polygon plane so 2D signed area matches normal direction.
    nx, ny, nz = normal
    ref = (1.0, 0.0, 0.0) if abs(nx) < 0.9 else (0.0, 1.0, 0.0)
    ux = ref[1] * nz - ref[2] * ny
    uy = ref[2] * nx - ref[0] * nz
    uz = ref[0] * ny - ref[1] * nx
    u_vec = _normalize(ux, uy, uz)
    if u_vec is None:
        return [(corners[0], corners[i], corners[i + 1]) for i in range(1, n - 1)]
    ux, uy, uz = u_vec
    vx = ny * uz - nz * uy
    vy = nz * ux - nx * uz
    vz = nx * uy - ny * ux

    pts2 = [(p[0] * ux + p[1] * uy + p[2] * uz, p[0] * vx + p[1] * vy + p[2] * vz) for p in pts3]

    # Ensure CCW orientation in 2D (signed area > 0) for convex/ear sign tests.
    signed_area = 0.0
    for i in range(n):
        x0, y0 = pts2[i]
        x1, y1 = pts2[(i + 1) % n]
        signed_area += x0 * y1 - x1 * y0
    orient = 1.0 if signed_area >= 0.0 else -1.0

    def cross2(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> float:
        return ((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) * orient

    def point_in_tri(
        p: tuple[float, float],
        a: tuple[float, float],
        b: tuple[float, float],
        c: tuple[float, float],
    ) -> bool:
        eps = -1e-9
        return cross2(a, b, p) >= eps and cross2(b, c, p) >= eps and cross2(c, a, p) >= eps

    remaining = list(range(n))
    tris: list[tuple[tuple[int, int | None], tuple[int, int | None], tuple[int, int | None]]] = []
    guard = n * n
    while len(remaining) > 3 and guard > 0:
        guard -= 1
        ear_found = False
        m = len(remaining)
        for idx in range(m):
            i_prev = remaining[(idx - 1) % m]
            i_curr = remaining[idx]
            i_next = remaining[(idx + 1) % m]
            a, b, c = pts2[i_prev], pts2[i_curr], pts2[i_next]
            if cross2(a, b, c) <= 1e-10:
                continue
            has_inside = False
            for j in remaining:
                if j == i_prev or j == i_curr or j == i_next:
                    continue
                if point_in_tri(pts2[j], a, b, c):
                    has_inside = True
                    break
            if not has_inside:
                tris.append((corners[i_prev], corners[i_curr], corners[i_next]))
                remaining.pop(idx)
                ear_found = True
                break
        if not ear_found:
            # Degenerate or self-intersecting polygon: finish remaining ring with fan fallback.
            c0 = corners[remaining[0]]
            for k in range(1, len(remaining) - 1):
                tris.append((c0, corners[remaining[k]], corners[remaining[k + 1]]))
            return tris

    if len(remaining) == 3:
        tris.append((corners[remaining[0]], corners[remaining[1]], corners[remaining[2]]))
    return tris


def parse_obj_text(
    obj_text: str,
    *,
    mesh_guid: str,
    name: str,
    scale: tuple[float, float, float] = (1.0, 1.0, 1.0),
    offset: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> dict[str, Any]:
    """Parse Wavefront `.obj` text into compact, triangulated Three.js-ready arrays.

    Keeps `.obj` right-handed coordinates directly, scaling by `(sx, sy, sz)` and applying
    FtD `.mesh` offsets `(-ox, +oy, +oz)` in Three.js local space (`x_three = -x_ftd`).
    When `sx * sy * sz < 0`, triangle winding is flipped so front faces stay outward-facing.
    Negative `.obj` indices are resolved against running vertex/normal counts per the spec,
    and faces with 4+ vertices use 2D Newell-plane ear clipping to preserve concave polygons.
    """
    sx, sy, sz = (float(scale[0]), float(scale[1]), float(scale[2]))
    if not (math.isfinite(sx) and math.isfinite(sy) and math.isfinite(sz)):
        sx, sy, sz = 1.0, 1.0, 1.0
    ox, oy, oz = (float(offset[0]), float(offset[1]), float(offset[2]))
    if not (math.isfinite(ox) and math.isfinite(oy) and math.isfinite(oz)):
        ox, oy, oz = 0.0, 0.0, 0.0

    inv_sx = 1.0 / sx if abs(sx) > 1e-12 else 0.0
    inv_sy = 1.0 / sy if abs(sy) > 1e-12 else 0.0
    inv_sz = 1.0 / sz if abs(sz) > 1e-12 else 0.0
    flip_winding = (sx * sy * sz) < 0.0

    raw_verts: list[tuple[float, float, float] | None] = []
    raw_norms: list[tuple[float, float, float] | None] = []
    resolved_faces: list[list[tuple[int, int | None]]] = []

    for line in obj_text.splitlines():
        cleaned = line.split("#", 1)[0].strip()
        if not cleaned:
            continue
        if cleaned.startswith("v ") or cleaned.startswith("v\t"):
            vec = _parse_vec3_tokens(cleaned.split())
            if vec is None:
                raw_verts.append(None)
            else:
                # Apply scale then FtD mesh offset converted to Three.js right-handed space (-ox, +oy, +oz).
                raw_verts.append((vec[0] * sx - ox, vec[1] * sy + oy, vec[2] * sz + oz))
        elif cleaned.startswith("vn ") or cleaned.startswith("vn\t"):
            vec = _parse_vec3_tokens(cleaned.split())
            raw_norms.append(None if vec is None else _scale_normal(vec, inv_sx, inv_sy, inv_sz))
        elif cleaned.startswith("f ") or cleaned.startswith("f\t"):
            tokens = cleaned.split()[1:]
            if len(tokens) < 3:
                continue
            cur_v_count = len(raw_verts)
            cur_vn_count = len(raw_norms)
            resolved: list[tuple[int, int | None]] = []
            valid_face = True
            for tok in tokens:
                parts = tok.split("/")
                v_raw = parts[0]
                vn_raw = parts[2] if len(parts) >= 3 else ""
                v_idx = _resolve_obj_index(v_raw, cur_v_count)
                if v_idx is None or raw_verts[v_idx] is None:
                    valid_face = False
                    break
                vn_idx: int | None = None
                if vn_raw:
                    candidate_vn = _resolve_obj_index(vn_raw, cur_vn_count)
                    if candidate_vn is not None and raw_norms[candidate_vn] is not None:
                        vn_idx = candidate_vn
                resolved.append((v_idx, vn_idx))
            if valid_face and len(resolved) >= 3:
                resolved_faces.append(resolved)

    positions: list[float] = []
    normals: list[float] = []
    indices: list[int] = []
    unique_map: dict[tuple[int, int], int] = {}

    def get_or_add_smooth(v_idx: int, vn_idx: int) -> int:
        key = (v_idx, vn_idx)
        existing = unique_map.get(key)
        if existing is not None:
            return existing
        pos = raw_verts[v_idx]
        nrm = raw_norms[vn_idx]
        assert pos is not None and nrm is not None
        out_idx = len(positions) // 3
        positions.extend((_round4(pos[0]), _round4(pos[1]), _round4(pos[2])))
        normals.extend((_round4(nrm[0]), _round4(nrm[1]), _round4(nrm[2])))
        unique_map[key] = out_idx
        return out_idx

    def add_flat_vertex(pos: tuple[float, float, float], nrm: tuple[float, float, float]) -> int:
        out_idx = len(positions) // 3
        positions.extend((_round4(pos[0]), _round4(pos[1]), _round4(pos[2])))
        normals.extend((_round4(nrm[0]), _round4(nrm[1]), _round4(nrm[2])))
        return out_idx

    for resolved in resolved_faces:
        for tri_raw in _triangulate_polygon(resolved, raw_verts):
            tri = (tri_raw[0], tri_raw[2], tri_raw[1]) if flip_winding else tri_raw
            (v0, vn0), (v1, vn1), (v2, vn2) = tri

            if vn0 is not None and vn1 is not None and vn2 is not None:
                i0 = get_or_add_smooth(v0, vn0)
                i1 = get_or_add_smooth(v1, vn1)
                i2 = get_or_add_smooth(v2, vn2)
                indices.extend((i0, i1, i2))
            else:
                p0 = raw_verts[v0]
                p1 = raw_verts[v1]
                p2 = raw_verts[v2]
                assert p0 is not None and p1 is not None and p2 is not None
                fn = _face_normal(p0, p1, p2)
                if fn is None:
                    continue
                i0 = add_flat_vertex(p0, fn)
                i1 = add_flat_vertex(p1, fn)
                i2 = add_flat_vertex(p2, fn)
                indices.extend((i0, i1, i2))

    is_closed_manifold = False
    if len(indices) >= 12:
        half_edges: dict[tuple[tuple[int, int, int], tuple[int, int, int]], int] = {}
        signed_vol_6 = 0.0
        dup_edge = False
        for t in range(0, len(indices), 3):
            o0 = indices[t] * 3
            o1 = indices[t + 1] * 3
            o2 = indices[t + 2] * 3
            x0, y0, z0 = positions[o0], positions[o0 + 1], positions[o0 + 2]
            x1, y1, z1 = positions[o1], positions[o1 + 1], positions[o1 + 2]
            x2, y2, z2 = positions[o2], positions[o2 + 1], positions[o2 + 2]
            signed_vol_6 += (
                x0 * (y1 * z2 - z1 * y2)
                + y0 * (z1 * x2 - x1 * z2)
                + z0 * (x1 * y2 - y1 * x2)
            )
            q0 = (round(x0 * 10000), round(y0 * 10000), round(z0 * 10000))
            q1 = (round(x1 * 10000), round(y1 * 10000), round(z1 * 10000))
            q2 = (round(x2 * 10000), round(y2 * 10000), round(z2 * 10000))
            if q0 == q1 or q1 == q2 or q2 == q0:
                continue
            for edge in ((q0, q1), (q1, q2), (q2, q0)):
                if edge in half_edges:
                    dup_edge = True
                    break
                half_edges[edge] = 1
            if dup_edge:
                break
        if not dup_edge and half_edges and signed_vol_6 > 1e-5:
            is_closed_manifold = all(
                half_edges.get((b, a)) == 1 for (a, b) in half_edges
            )

    return {
        "mesh_guid": mesh_guid,
        "name": name,
        "positions": positions,
        "normals": normals,
        "indices": indices,
        "vertex_count": len(positions) // 3,
        "triangle_count": len(indices) // 3,
        "is_closed_manifold": is_closed_manifold,
    }


def check_mesh_full_opaque_box(
    mesh: MeshRecord,
    size_neg: Sequence[int],
    size_pos: Sequence[int],
) -> bool:
    """Return True iff the mesh covers >= 98% of all 6 outer faces of its Three.js local AABB.

    Accounts for the Three.js X-reflection (`x_three = -x_ftd`):
      x in [-size_pos[0] - 0.5, size_neg[0] + 0.5]
      y in [-size_neg[1] - 0.5, size_pos[1] + 0.5]
      z in [-size_neg[2] - 0.5, size_pos[2] + 0.5]
    """
    try:
        geometry = load_mesh_geometry(mesh)
    except (FileNotFoundError, OSError, MeshTooLargeError, ValueError):
        return False

    positions = geometry.get("positions")
    indices = geometry.get("indices")
    if not positions or not indices or len(indices) < 12:
        return False

    x_min = -float(size_pos[0]) - 0.5
    x_max = float(size_neg[0]) + 0.5
    y_min = -float(size_neg[1]) - 0.5
    y_max = float(size_pos[1]) + 0.5
    z_min = -float(size_neg[2]) - 0.5
    z_max = float(size_pos[2]) + 0.5

    if not (
        math.isfinite(x_min)
        and math.isfinite(x_max)
        and math.isfinite(y_min)
        and math.isfinite(y_max)
        and math.isfinite(z_min)
        and math.isfinite(z_max)
    ):
        return False

    dx = x_max - x_min
    dy = y_max - y_min
    dz = z_max - z_min
    if dx <= 0.0 or dy <= 0.0 or dz <= 0.0:
        return False

    bound_tol = 0.05
    b_xmin, b_xmax = x_min - bound_tol, x_max + bound_tol
    b_ymin, b_ymax = y_min - bound_tol, y_max + bound_tol
    b_zmin, b_zmax = z_min - bound_tol, z_max + bound_tol
    for vi in range(0, len(positions), 3):
        vx = positions[vi]
        vy = positions[vi + 1]
        vz = positions[vi + 2]
        if (
            vx < b_xmin
            or vx > b_xmax
            or vy < b_ymin
            or vy > b_ymax
            or vz < b_zmin
            or vz > b_zmax
        ):
            return False

    plane_tol = 0.03
    area_neg_x = 0.0
    area_pos_x = 0.0
    area_neg_y = 0.0
    area_pos_y = 0.0
    area_neg_z = 0.0
    area_pos_z = 0.0

    for t in range(0, len(indices), 3):
        o0 = indices[t] * 3
        o1 = indices[t + 1] * 3
        o2 = indices[t + 2] * 3
        x0, y0, z0 = positions[o0], positions[o0 + 1], positions[o0 + 2]
        x1, y1, z1 = positions[o1], positions[o1 + 1], positions[o1 + 2]
        x2, y2, z2 = positions[o2], positions[o2 + 1], positions[o2 + 2]

        e1x, e1y, e1z = x1 - x0, y1 - y0, z1 - z0
        e2x, e2y, e2z = x2 - x0, y2 - y0, z2 - z0
        cx = e1y * e2z - e1z * e2y
        cy = e1z * e2x - e1x * e2z
        cz = e1x * e2y - e1y * e2x
        double_area = math.sqrt(cx * cx + cy * cy + cz * cz)
        if double_area <= 1e-9:
            continue
        area = 0.5 * double_area
        inv_da = 1.0 / double_area
        nx = cx * inv_da
        ny = cy * inv_da
        nz = cz * inv_da

        if (
            abs(x0 - x_min) <= plane_tol
            and abs(x1 - x_min) <= plane_tol
            and abs(x2 - x_min) <= plane_tol
            and nx < -0.9
        ):
            area_neg_x += area
        elif (
            abs(x0 - x_max) <= plane_tol
            and abs(x1 - x_max) <= plane_tol
            and abs(x2 - x_max) <= plane_tol
            and nx > 0.9
        ):
            area_pos_x += area
        elif (
            abs(y0 - y_min) <= plane_tol
            and abs(y1 - y_min) <= plane_tol
            and abs(y2 - y_min) <= plane_tol
            and ny < -0.9
        ):
            area_neg_y += area
        elif (
            abs(y0 - y_max) <= plane_tol
            and abs(y1 - y_max) <= plane_tol
            and abs(y2 - y_max) <= plane_tol
            and ny > 0.9
        ):
            area_pos_y += area
        elif (
            abs(z0 - z_min) <= plane_tol
            and abs(z1 - z_min) <= plane_tol
            and abs(z2 - z_min) <= plane_tol
            and nz < -0.9
        ):
            area_neg_z += area
        elif (
            abs(z0 - z_max) <= plane_tol
            and abs(z1 - z_max) <= plane_tol
            and abs(z2 - z_max) <= plane_tol
            and nz > 0.9
        ):
            area_pos_z += area

    min_area_x = 0.98 * (dy * dz)
    min_area_y = 0.98 * (dx * dz)
    min_area_z = 0.98 * (dx * dy)
    return (
        area_neg_x >= min_area_x
        and area_pos_x >= min_area_x
        and area_neg_y >= min_area_y
        and area_pos_y >= min_area_y
        and area_neg_z >= min_area_z
        and area_pos_z >= min_area_z
    )


def load_mesh_geometry(mesh: MeshRecord) -> dict[str, Any]:
    """Load, parse, and cache triangulated geometry for a `MeshRecord`."""
    if not mesh.obj_path:
        raise FileNotFoundError(f"Mesh has no resolved .obj path: {mesh.guid}")

    obj_path = Path(mesh.obj_path)
    st = os.stat(obj_path)
    if not stat.S_ISREG(st.st_mode):
        raise FileNotFoundError(f"Mesh .obj path is not a regular file: {mesh.guid}")
    if st.st_size > MAX_OBJ_BYTES:
        raise MeshTooLargeError(
            f"Mesh .obj exceeds maximum allowed size ({MAX_OBJ_BYTES // (1024 * 1024)} MB): {mesh.guid}"
        )

    sx, sy, sz = (
        float(mesh.scale[0]) if len(mesh.scale) > 0 else 1.0,
        float(mesh.scale[1]) if len(mesh.scale) > 1 else 1.0,
        float(mesh.scale[2]) if len(mesh.scale) > 2 else 1.0,
    )
    ox, oy, oz = (
        float(mesh.offset[0]) if len(mesh.offset) > 0 else 0.0,
        float(mesh.offset[1]) if len(mesh.offset) > 1 else 0.0,
        float(mesh.offset[2]) if len(mesh.offset) > 2 else 0.0,
    )
    cache_key = (mesh.guid, str(obj_path), st.st_mtime_ns, st.st_size, sx, sy, sz, ox, oy, oz)

    with _cache_lock:
        cached = _mesh_cache.get(cache_key)
        if cached is not None:
            _mesh_cache.move_to_end(cache_key)
            return cached

    obj_text = obj_path.read_text(encoding="utf-8-sig", errors="replace")
    geometry = parse_obj_text(
        obj_text,
        mesh_guid=mesh.guid,
        name=mesh.name,
        scale=(sx, sy, sz),
        offset=(ox, oy, oz),
    )

    with _cache_lock:
        _mesh_cache[cache_key] = geometry
        _mesh_cache.move_to_end(cache_key)
        while len(_mesh_cache) > MAX_CACHED_MESHES:
            _mesh_cache.popitem(last=False)

    return geometry
