"""D19 Part 1: Real `.obj` mesh rasterizer for 3D views & 2D cross-section slices."""

from __future__ import annotations

import math
import os
import stat
import threading
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from PIL import Image, ImageDraw

from .blueprint import BlockRecord, ConstructBlockList, IDENTITY_POS, IDENTITY_ROT, LoadedBlueprint
from .diff import (
    LoadedDiff,
    STATUS_ADDED,
    STATUS_MODIFIED,
    STATUS_REMOVED,
)
from .linter import LoadedLint
from .meshes import MeshTooLargeError, load_mesh_geometry
from .rotations import BLR_MATRICES, Quat, Vec3, parse_quat, parse_vec3, quat_rotate
from .voxel_graph import block_local_voxels, get_construct_world_transforms

VALID_VIEW_MODES: tuple[str, ...] = (
    "4view",
    "top",
    "bottom",
    "side",
    "left",
    "front",
    "back",
    "iso",
    "iso_all",
)
VALID_ISO_CORNERS: tuple[str, ...] = ("bow_stbd", "bow_port", "stern_stbd", "stern_port")
VALID_RENDER_MODES: tuple[str, ...] = ("auto", "mesh", "voxel")

_RENDER_CACHE_LOCK = threading.RLock()
_RENDER_CACHE: OrderedDict[tuple[Any, ...], _MeshRenderAsset | None] = OrderedDict()
_BOX_ASSET_CACHE: dict[tuple[int, int, int, int, int, int], _MeshRenderAsset] = {}
_RENDER_CACHE_LIMIT = 512
_RENDER_CACHE_GENERATION = 0

_SUBDIV_MAX_EDGE = 1.25
_SUBDIV_MAX_DEPTH = 3
_CREASE_DOT_THRESHOLD = 0.92
_LOD_FULL_CRAFT_BLOCK_LIMIT = 3000
_LOD_MEGASHIP_COARSE_BLOCK_LIMIT = 12000
_LOD_FULL_CRAFT_TRI_LIMIT = 160
_LOD_CLOSEUP_TRI_LIMIT = 2000


@dataclass(slots=True)
class _MeshRenderAsset:
    """Cached FtD-local triangles with per-edge crease bitmasks."""

    # Each triangle: (v0, v1, v2, normal_ftd, crease_mask)
    # crease_mask bits: 1=(v0-v1), 2=(v1-v2), 4=(v2-v0)
    triangles: tuple[tuple[Vec3, Vec3, Vec3, Vec3, int], ...]
    is_closed_manifold: bool
    triangle_count: int
    coarse_triangles: tuple[tuple[Vec3, Vec3, Vec3, Vec3, int], ...] = ()


@dataclass(slots=True)
class _MeshBlockInstance:
    """Transformed block entry ready for 3D view or 2D slice rasterization."""

    construct_index: int
    local_pos: Vec3
    blr: int
    world_pos: Vec3
    world_rot: Quat
    is_identity_construct: bool
    color: tuple[int, int, int]
    prio: int
    is_full_opaque_box: bool
    is_structural: bool
    size_neg: tuple[int, int, int]
    size_pos: tuple[int, int, int]
    mesh: Any | None
    guid: str | None


def clear_render_mesh_cache() -> None:
    """Clear derived mesh render assets and invalidate in-flight loads."""
    global _RENDER_CACHE_GENERATION
    with _RENDER_CACHE_LOCK:
        _RENDER_CACHE.clear()
        _RENDER_CACHE_GENERATION += 1


def _quant_pt(p: Vec3) -> tuple[int, int, int]:
    return (int(round(p[0] * 10000.0)), int(round(p[1] * 10000.0)), int(round(p[2] * 10000.0)))


def _edge_len_sq(a: Vec3, b: Vec3) -> float:
    dx = a[0] - b[0]
    dy = a[1] - b[1]
    dz = a[2] - b[2]
    return dx * dx + dy * dy + dz * dz


def _subdivide_triangle(
    v0: Vec3,
    v1: Vec3,
    v2: Vec3,
    normal: Vec3,
    crease_mask: int,
    *,
    max_edge_sq: float,
    depth: int,
    out: list[tuple[Vec3, Vec3, Vec3, Vec3, int]],
) -> None:
    """Recursively midpoint-split triangles whose longest edge exceeds `_SUBDIV_MAX_EDGE`."""
    l01 = _edge_len_sq(v0, v1)
    l12 = _edge_len_sq(v1, v2)
    l20 = _edge_len_sq(v2, v0)
    if depth >= _SUBDIV_MAX_DEPTH or (l01 <= max_edge_sq and l12 <= max_edge_sq and l20 <= max_edge_sq):
        out.append((v0, v1, v2, normal, crease_mask))
        return

    b01 = crease_mask & 1
    b12 = crease_mask & 2
    b20 = crease_mask & 4

    if l01 >= l12 and l01 >= l20:
        m: Vec3 = ((v0[0] + v1[0]) * 0.5, (v0[1] + v1[1]) * 0.5, (v0[2] + v1[2]) * 0.5)
        # Child 1: (v0, m, v2) -> edges (v0-m)=b01, (m-v2)=0, (v2-v0)=b20
        # Child 2: (m, v1, v2) -> edges (m-v1)=b01, (v1-v2)=b12, (v2-m)=0
        _subdivide_triangle(v0, m, v2, normal, (1 if b01 else 0) | (4 if b20 else 0), max_edge_sq=max_edge_sq, depth=depth + 1, out=out)
        _subdivide_triangle(m, v1, v2, normal, (1 if b01 else 0) | (2 if b12 else 0), max_edge_sq=max_edge_sq, depth=depth + 1, out=out)
    elif l12 >= l20:
        m = ((v1[0] + v2[0]) * 0.5, (v1[1] + v2[1]) * 0.5, (v1[2] + v2[2]) * 0.5)
        # Child 1: (v0, v1, m) -> (v0-v1)=b01, (v1-m)=b12, (m-v0)=0
        # Child 2: (v0, m, v2) -> (v0-m)=0, (m-v2)=b12, (v2-v0)=b20
        _subdivide_triangle(v0, v1, m, normal, (1 if b01 else 0) | (2 if b12 else 0), max_edge_sq=max_edge_sq, depth=depth + 1, out=out)
        _subdivide_triangle(v0, m, v2, normal, (2 if b12 else 0) | (4 if b20 else 0), max_edge_sq=max_edge_sq, depth=depth + 1, out=out)
    else:
        m = ((v2[0] + v0[0]) * 0.5, (v2[1] + v0[1]) * 0.5, (v2[2] + v0[2]) * 0.5)
        # Child 1: (v0, v1, m) -> (v0-v1)=b01, (v1-m)=0, (m-v0)=b20
        # Child 2: (m, v1, v2) -> (m-v1)=0, (v1-v2)=b12, (v2-m)=b20
        _subdivide_triangle(v0, v1, m, normal, (1 if b01 else 0) | (4 if b20 else 0), max_edge_sq=max_edge_sq, depth=depth + 1, out=out)
        _subdivide_triangle(m, v1, v2, normal, (2 if b12 else 0) | (4 if b20 else 0), max_edge_sq=max_edge_sq, depth=depth + 1, out=out)


def _get_box_asset(size_neg: tuple[int, int, int], size_pos: tuple[int, int, int]) -> _MeshRenderAsset:
    """Build a 1m-subdivided box asset with creases strictly on outer silhouette edges."""
    key = (size_neg[0], size_neg[1], size_neg[2], size_pos[0], size_pos[1], size_pos[2])
    with _RENDER_CACHE_LOCK:
        cached = _BOX_ASSET_CACHE.get(key)
    if cached is not None:
        return cached

    nx0, ny0, nz0 = -size_neg[0], -size_neg[1], -size_neg[2]
    nx1, ny1, nz1 = size_pos[0], size_pos[1], size_pos[2]
    x_min, x_max = nx0 - 0.5, nx1 + 0.5
    y_min, y_max = ny0 - 0.5, ny1 + 0.5
    z_min, z_max = nz0 - 0.5, nz1 + 0.5

    tris: list[tuple[Vec3, Vec3, Vec3, Vec3, int]] = []

    def add_quad(
        a: Vec3,
        b: Vec3,
        c: Vec3,
        d: Vec3,
        n: Vec3,
        e_ab: bool,
        e_bc: bool,
        e_cd: bool,
        e_da: bool,
    ) -> None:
        # Tri 1: (a, b, c) -> edges (a-b)=e_ab, (b-c)=e_bc, (c-a)=False (diagonal)
        # Tri 2: (a, c, d) -> edges (a-c)=False, (c-d)=e_cd, (d-a)=e_da
        tris.append((a, b, c, n, (1 if e_ab else 0) | (2 if e_bc else 0)))
        tris.append((a, c, d, n, (2 if e_cd else 0) | (4 if e_da else 0)))

    # +X and -X faces (grid over y, z)
    for y in range(ny0, ny1 + 1):
        ya, yb = y - 0.5, y + 0.5
        for z in range(nz0, nz1 + 1):
            za, zb = z - 0.5, z + 0.5
            at_y0, at_y1 = (y == ny0), (y == ny1)
            at_z0, at_z1 = (z == nz0), (z == nz1)
            add_quad((x_max, ya, za), (x_max, yb, za), (x_max, yb, zb), (x_max, ya, zb), (1.0, 0.0, 0.0), at_z0, at_y1, at_z1, at_y0)
            add_quad((x_min, ya, zb), (x_min, yb, zb), (x_min, yb, za), (x_min, ya, za), (-1.0, 0.0, 0.0), at_z1, at_y1, at_z0, at_y0)

    # +Y and -Y faces (grid over x, z)
    for x in range(nx0, nx1 + 1):
        xa, xb = x - 0.5, x + 0.5
        for z in range(nz0, nz1 + 1):
            za, zb = z - 0.5, z + 0.5
            at_x0, at_x1 = (x == nx0), (x == nx1)
            at_z0, at_z1 = (z == nz0), (z == nz1)
            add_quad((xa, y_max, za), (xa, y_max, zb), (xb, y_max, zb), (xb, y_max, za), (0.0, 1.0, 0.0), at_x0, at_z1, at_x1, at_z0)
            add_quad((xa, y_min, zb), (xa, y_min, za), (xb, y_min, za), (xb, y_min, zb), (0.0, -1.0, 0.0), at_x0, at_z0, at_x1, at_z1)

    # +Z and -Z faces (grid over x, y)
    for x in range(nx0, nx1 + 1):
        xa, xb = x - 0.5, x + 0.5
        for y in range(ny0, ny1 + 1):
            ya, yb = y - 0.5, y + 0.5
            at_x0, at_x1 = (x == nx0), (x == nx1)
            at_y0, at_y1 = (y == ny0), (y == ny1)
            add_quad((xa, ya, z_max), (xb, ya, z_max), (xb, yb, z_max), (xa, yb, z_max), (0.0, 0.0, 1.0), at_y0, at_x1, at_y1, at_x0)
            add_quad((xb, ya, z_min), (xa, ya, z_min), (xa, yb, z_min), (xb, yb, z_min), (0.0, 0.0, -1.0), at_y0, at_x0, at_y1, at_x1)

    coarse_tris: list[tuple[Vec3, Vec3, Vec3, Vec3, int]] = []
    # 12-triangle unsubdivided outer box for megaship full-craft overviews
    def add_coarse_quad(a: Vec3, b: Vec3, c: Vec3, d: Vec3, n: Vec3) -> None:
        coarse_tris.append((a, b, c, n, 3))
        coarse_tris.append((a, c, d, n, 6))

    add_coarse_quad((x_max, y_min, z_min), (x_max, y_max, z_min), (x_max, y_max, z_max), (x_max, y_min, z_max), (1.0, 0.0, 0.0))
    add_coarse_quad((x_min, y_min, z_max), (x_min, y_max, z_max), (x_min, y_max, z_min), (x_min, y_min, z_min), (-1.0, 0.0, 0.0))
    add_coarse_quad((x_min, y_max, z_min), (x_min, y_max, z_max), (x_max, y_max, z_max), (x_max, y_max, z_min), (0.0, 1.0, 0.0))
    add_coarse_quad((x_min, y_min, z_max), (x_min, y_min, z_min), (x_max, y_min, z_min), (x_max, y_min, z_max), (0.0, -1.0, 0.0))
    add_coarse_quad((x_min, y_min, z_max), (x_max, y_min, z_max), (x_max, y_max, z_max), (x_min, y_max, z_max), (0.0, 0.0, 1.0))
    add_coarse_quad((x_max, y_min, z_min), (x_min, y_min, z_min), (x_min, y_max, z_min), (x_max, y_max, z_min), (0.0, 0.0, -1.0))

    asset = _MeshRenderAsset(
        triangles=tuple(tris),
        is_closed_manifold=True,
        triangle_count=len(tris),
        coarse_triangles=tuple(coarse_tris),
    )
    with _RENDER_CACHE_LOCK:
        if len(_BOX_ASSET_CACHE) < 128:
            _BOX_ASSET_CACHE[key] = asset
    return asset


def _load_render_asset(mesh: Any) -> _MeshRenderAsset | None:
    """Load and cache FtD-local triangles with crease masks and 1.25m subdivision."""
    if mesh is None or not getattr(mesh, "obj_path", None):
        return None
    norm_path = os.path.normcase(os.path.abspath(str(mesh.obj_path)))
    try:
        st = os.stat(norm_path)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode):
        return None
    scale = [float(mesh.scale[i]) if i < len(mesh.scale) else 1.0 for i in range(3)]
    offset = [float(mesh.offset[i]) if i < len(mesh.offset) else 0.0 for i in range(3)]
    key = (
        mesh.guid,
        norm_path,
        st.st_mtime_ns,
        st.st_size,
        scale[0],
        scale[1],
        scale[2],
        offset[0],
        offset[1],
        offset[2],
    )
    with _RENDER_CACHE_LOCK:
        if key in _RENDER_CACHE:
            _RENDER_CACHE.move_to_end(key)
            return _RENDER_CACHE[key]
        generation = _RENDER_CACHE_GENERATION

    asset: _MeshRenderAsset | None = None
    try:
        geo = load_mesh_geometry(mesh)
        pos = geo["positions"]
        inds = geo["indices"]
        raw_tris: list[tuple[Vec3, Vec3, Vec3, Vec3]] = []
        edge_normals: dict[tuple[tuple[int, int, int], tuple[int, int, int]], list[Vec3]] = {}

        for i in range(0, len(inds) - 2, 3):
            o0, o1, o2 = inds[i] * 3, inds[i + 1] * 3, inds[i + 2] * 3
            p0 = (float(pos[o0]), float(pos[o0 + 1]), float(pos[o0 + 2]))
            p1 = (float(pos[o1]), float(pos[o1 + 1]), float(pos[o1 + 2]))
            p2 = (float(pos[o2]), float(pos[o2 + 1]), float(pos[o2 + 2]))
            e1 = (p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
            e2 = (p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2])
            cross = (
                e1[1] * e2[2] - e1[2] * e2[1],
                e1[2] * e2[0] - e1[0] * e2[2],
                e1[0] * e2[1] - e1[1] * e2[0],
            )
            mag = math.sqrt(cross[0] * cross[0] + cross[1] * cross[1] + cross[2] * cross[2])
            if mag <= 1e-9:
                continue
            # Reflect pre-computed Three.js outward normal and vertices by S = diag(-1, 1, 1).
            n_ftd: Vec3 = (-cross[0] / mag, cross[1] / mag, cross[2] / mag)
            v0: Vec3 = (-p0[0], p0[1], p0[2])
            v1: Vec3 = (-p2[0], p2[1], p2[2])
            v2: Vec3 = (-p1[0], p1[1], p1[2])
            raw_tris.append((v0, v1, v2, n_ftd))

            q0, q1, q2 = _quant_pt(v0), _quant_pt(v1), _quant_pt(v2)
            for qa, qb in ((q0, q1), (q1, q2), (q2, q0)):
                ek = (qa, qb) if qa <= qb else (qb, qa)
                edge_normals.setdefault(ek, []).append(n_ftd)

        crease_edges: set[tuple[tuple[int, int, int], tuple[int, int, int]]] = set()
        for ek, nlist in edge_normals.items():
            if len(nlist) == 1:
                crease_edges.add(ek)
            elif len(nlist) >= 2:
                is_crease = False
                n_a = nlist[0]
                for n_b in nlist[1:]:
                    if n_a[0] * n_b[0] + n_a[1] * n_b[1] + n_a[2] * n_b[2] < _CREASE_DOT_THRESHOLD:
                        is_crease = True
                        break
                if is_crease:
                    crease_edges.add(ek)

        coarse: list[tuple[Vec3, Vec3, Vec3, Vec3, int]] = []
        subdivided: list[tuple[Vec3, Vec3, Vec3, Vec3, int]] = []
        max_edge_sq = _SUBDIV_MAX_EDGE * _SUBDIV_MAX_EDGE
        for v0, v1, v2, n_ftd in raw_tris:
            q0, q1, q2 = _quant_pt(v0), _quant_pt(v1), _quant_pt(v2)
            mask = 0
            e01 = (q0, q1) if q0 <= q1 else (q1, q0)
            e12 = (q1, q2) if q1 <= q2 else (q2, q1)
            e20 = (q2, q0) if q2 <= q0 else (q0, q2)
            if e01 in crease_edges:
                mask |= 1
            if e12 in crease_edges:
                mask |= 2
            if e20 in crease_edges:
                mask |= 4
            coarse.append((v0, v1, v2, n_ftd, mask))
            _subdivide_triangle(v0, v1, v2, n_ftd, mask, max_edge_sq=max_edge_sq, depth=0, out=subdivided)

        asset = _MeshRenderAsset(
            triangles=tuple(subdivided),
            is_closed_manifold=bool(geo.get("is_closed_manifold")),
            triangle_count=len(raw_tris),
            coarse_triangles=tuple(coarse),
        )
    except (FileNotFoundError, OSError, MeshTooLargeError, ValueError):
        asset = None

    with _RENDER_CACHE_LOCK:
        if generation == _RENDER_CACHE_GENERATION:
            _RENDER_CACHE[key] = asset
            _RENDER_CACHE.move_to_end(key)
            while len(_RENDER_CACHE) > _RENDER_CACHE_LIMIT:
                _RENDER_CACHE.popitem(last=False)
    return asset


def validate_region_args(
    min_pos: Any,
    max_pos: Any,
    max_abs_coord: int,
) -> tuple[Vec3 | None, Vec3 | None, dict[str, list[float]] | None]:
    """Validate optional 3D region crop bounds, normalizing so min <= max."""
    if min_pos is None and max_pos is None:
        return None, None, None
    if min_pos is None or max_pos is None:
        raise ValueError("min_pos and max_pos must be provided together")

    def parse_vec(val: Any, name: str) -> Vec3:
        if not isinstance(val, Sequence) or isinstance(val, (str, bytes, bytearray)) or len(val) != 3:
            raise ValueError(f"{name} must be a 3-element numeric sequence")
        out: list[float] = []
        for comp in val:
            if isinstance(comp, bool) or not isinstance(comp, (int, float)):
                raise ValueError(f"{name} must contain finite numbers")
            num = float(comp)
            if not math.isfinite(num) or abs(num) > max_abs_coord:
                raise ValueError(f"{name} coordinates must be finite and within [-{max_abs_coord}, {max_abs_coord}]")
            out.append(num)
        return (out[0], out[1], out[2])

    a = parse_vec(min_pos, "min_pos")
    b = parse_vec(max_pos, "max_pos")
    lo: Vec3 = (min(a[0], b[0]), min(a[1], b[1]), min(a[2], b[2]))
    hi: Vec3 = (max(a[0], b[0]), max(a[1], b[1]), max(a[2], b[2]))
    return lo, hi, {"min_pos": [lo[0], lo[1], lo[2]], "max_pos": [hi[0], hi[1], hi[2]]}


def _is_identity_transform(wp: Vec3, wr: Quat) -> bool:
    """Return True if construct transform is axis-aligned with integer world translation."""
    # Identity quaternion is (0, 0, 0, ±1)
    is_id_rot = abs(wr[0]) < 1e-5 and abs(wr[1]) < 1e-5 and abs(wr[2]) < 1e-5 and abs(abs(wr[3]) - 1.0) < 1e-5
    if not is_id_rot:
        return False
    return (
        abs(wp[0] - round(wp[0])) < 1e-5
        and abs(wp[1] - round(wp[1])) < 1e-5
        and abs(wp[2] - round(wp[2])) < 1e-5
    )


def _block_occupied_voxels(
    local_pos: Vec3,
    blr: int,
    size_neg: tuple[int, int, int],
    size_pos: tuple[int, int, int],
    wp: Vec3,
) -> list[tuple[int, int, int]]:
    """Compute world integer voxels for an axis-aligned construct block."""
    ox = int(round(wp[0])) + int(round(local_pos[0]))
    oy = int(round(wp[1])) + int(round(local_pos[1]))
    oz = int(round(wp[2])) + int(round(local_pos[2]))
    if size_neg == (0, 0, 0) and size_pos == (0, 0, 0):
        return [(ox, oy, oz)]
    m = BLR_MATRICES[blr if 0 <= blr < 24 else 0]
    voxels: list[tuple[int, int, int]] = []
    for dx in range(-size_neg[0], size_pos[0] + 1):
        for dy in range(-size_neg[1], size_pos[1] + 1):
            for dz in range(-size_neg[2], size_pos[2] + 1):
                rx = m[0][0] * dx + m[0][1] * dy + m[0][2] * dz
                ry = m[1][0] * dx + m[1][1] * dy + m[1][2] * dz
                rz = m[2][0] * dx + m[2][1] * dy + m[2][2] * dz
                voxels.append((ox + rx, oy + ry, oz + rz))
    return voxels


def _extract_mesh_blocks(
    loaded: LoadedBlueprint,
    catalog: Any,
    *,
    overlay: str,
    loaded_diff: LoadedDiff | None,
    loaded_lint: LoadedLint | None,
    construct_index: int | None,
    include_decorations: bool,
    region: tuple[Vec3, Vec3] | None,
    diff_u8: dict[int, tuple[int, int, int]],
    lint_u8: dict[int, tuple[int, int, int]],
    ghost_rgb: tuple[int, int, int],
    is_record_decoration: Any,
    allowed_diff_constructs: set[int] | None = None,
) -> tuple[list[_MeshBlockInstance], bool]:
    """Extract construct-local blocks with O(N) index lookup and priority-aware opaque culling."""
    if catalog is None:
        return [], False

    raw_blocks: list[_MeshBlockInstance] = []
    has_resolvable_obj = False
    obj_exists_by_guid: dict[str, bool] = {}

    def _check_mesh_exists(mesh_obj: Any) -> bool:
        if mesh_obj is None or not mesh_obj.obj_path:
            return False
        m_guid = getattr(mesh_obj, "guid", None) or mesh_obj.obj_path
        cached = obj_exists_by_guid.get(m_guid)
        if cached is not None:
            return cached
        exists = os.path.isfile(mesh_obj.obj_path)
        obj_exists_by_guid[m_guid] = exists
        return exists

    if overlay == "diff" and loaded_diff is not None:
        c_transforms: dict[int, tuple[Vec3, Quat]] = {}
        for c_info in loaded_diff.scene.get("constructs") or []:
            dc_idx = int(c_info.get("diff_construct_index", 0))
            wp_raw = c_info.get("world_position")
            wr_raw = c_info.get("world_rotation")
            wp = parse_vec3(wp_raw) if isinstance(wp_raw, str) else (
                (float(wp_raw[0]), float(wp_raw[1]), float(wp_raw[2])) if isinstance(wp_raw, (list, tuple)) and len(wp_raw) == 3 else IDENTITY_POS
            )
            wr = parse_quat(wr_raw) if isinstance(wr_raw, str) else (
                (float(wr_raw[0]), float(wr_raw[1]), float(wr_raw[2]), float(wr_raw[3])) if isinstance(wr_raw, (list, tuple)) and len(wr_raw) == 4 else IDENTITY_ROT
            )
            c_transforms[dc_idx] = (wp, wr)

        diff_inst = loaded_diff.scene.get("instances") or {}
        statuses = diff_inst.get("diff_statuses") or []
        dc_indices = diff_inst.get("construct_indices") or []
        for idx, detail in enumerate(loaded_diff.block_details):
            dc_idx = int(dc_indices[idx]) if idx < len(dc_indices) else 0
            if allowed_diff_constructs is not None:
                if dc_idx not in allowed_diff_constructs:
                    continue
            elif construct_index is not None and dc_idx != construct_index:
                continue
            ref = detail.target_block or detail.base_block
            if not ref:
                continue
            roles = ref.get("roles") or []
            is_dec = "decoration" in roles or str(ref.get("category") or "") in ("Core_Decorations", "Core_ACDeco", "Core_Candle")
            if is_dec and not include_decorations:
                continue
            guid = ref.get("guid")
            item = catalog.get(guid) if guid else None
            wp, wr = c_transforms.get(dc_idx, (IDENTITY_POS, IDENTITY_ROT))
            pos_raw = detail.aligned_position
            local_pos: Vec3 = (float(pos_raw[0]), float(pos_raw[1]), float(pos_raw[2]))
            blr = int(ref.get("rotation_index", 0))
            st = statuses[idx] if idx < len(statuses) else 0
            color = diff_u8.get(st, ghost_rgb)
            prio = 3 if st == STATUS_ADDED else (2 if st == STATUS_MODIFIED else (1 if st == STATUS_REMOVED else 0))
            sn = tuple(int(v) for v in (item.size_neg if item else ref.get("size_neg") or (0, 0, 0)))
            sp = tuple(int(v) for v in (item.size_pos if item else ref.get("size_pos") or (0, 0, 0)))
            mesh = catalog.get_mesh(item.mesh_guid) if (item and item.mesh_guid) else None
            if not has_resolvable_obj and _check_mesh_exists(mesh):
                has_resolvable_obj = True
            is_struct = bool(item and (item.category == "Core_Structural" or item.flags.get("structural_component")))
            raw_blocks.append(
                _MeshBlockInstance(
                    construct_index=dc_idx,
                    local_pos=local_pos,
                    blr=blr,
                    world_pos=wp,
                    world_rot=wr,
                    is_identity_construct=_is_identity_transform(wp, wr),
                    color=color,
                    prio=prio,
                    is_full_opaque_box=bool(item.is_full_opaque_box) if item else False,
                    is_structural=is_struct,
                    size_neg=(sn[0], sn[1], sn[2]),
                    size_pos=(sp[0], sp[1], sp[2]),
                    mesh=mesh,
                    guid=guid,
                )
            )
    else:
        transforms = loaded.construct_world_transforms or get_construct_world_transforms(loaded)
        inst = loaded.scene.get("instances") or {}
        c_indices = inst.get("construct_indices") or []
        b_indices = inst.get("block_indices") or []
        cb_to_inst: dict[tuple[int, int], int] = {
            (int(c_indices[k]), int(b_indices[k])): k for k in range(min(len(c_indices), len(b_indices)))
        }
        color_key = {"armour": "armour_colors", "category": "category_colors"}.get(overlay, "paint_colors")
        color_arr = inst.get(color_key) or []
        lint_sevs = loaded_lint.lint_severities if (overlay == "lint" and loaded_lint is not None) else None

        for ci, cblocks in enumerate(loaded.construct_blocks):
            if construct_index is not None and ci != construct_index:
                continue
            wp, wr = transforms[ci] if ci < len(transforms) else (IDENTITY_POS, IDENTITY_ROT)
            is_id_tf = _is_identity_transform(wp, wr)
            is_soa = isinstance(cblocks, ConstructBlockList)

            for bi in range(len(cblocks)):
                if is_soa:
                    desc = cblocks.item_palette[cblocks.item_palette_indices[bi]]
                    if desc.is_decoration and not include_decorations:
                        continue
                    guid = desc.guid
                    local_pos = (float(cblocks.local_px[bi]), float(cblocks.local_py[bi]), float(cblocks.local_pz[bi]))
                    blr = int(cblocks.rotation_indices[bi])
                    sn = desc.size_neg_t
                    sp = desc.size_pos_t
                    is_opaque = desc.is_full_opaque_box
                    is_struct = desc.category == "Core_Structural" or bool(desc.flags.get("structural_component"))
                    mesh_guid = desc.mesh_guid
                else:
                    rec = cblocks[bi]
                    if is_record_decoration(rec) and not include_decorations:
                        continue
                    guid = rec.guid
                    local_pos = (float(rec.local_position[0]), float(rec.local_position[1]), float(rec.local_position[2]))
                    blr = int(rec.rotation_index)
                    sn = (int(rec.size_neg[0]), int(rec.size_neg[1]), int(rec.size_neg[2]))
                    sp = (int(rec.size_pos[0]), int(rec.size_pos[1]), int(rec.size_pos[2]))
                    item_rec = catalog.get(guid) if guid else None
                    is_opaque = bool(item_rec.is_full_opaque_box) if item_rec else False
                    is_struct = rec.category == "Core_Structural" or bool(rec.flags.get("structural_component"))
                    mesh_guid = rec.mesh_guid

                mesh = catalog.get_mesh(mesh_guid) if mesh_guid else None
                if not has_resolvable_obj and _check_mesh_exists(mesh):
                    has_resolvable_obj = True

                inst_i = cb_to_inst.get((ci, bi), -1)
                if lint_sevs is not None and 0 <= inst_i < len(lint_sevs):
                    sev = int(lint_sevs[inst_i])
                    color = lint_u8.get(sev, ghost_rgb)
                    prio = sev
                else:
                    j = inst_i * 3
                    if inst_i >= 0 and j + 2 < len(color_arr):
                        color = (
                            max(0, min(255, int(float(color_arr[j]) * 255.0 + 0.5))),
                            max(0, min(255, int(float(color_arr[j + 1]) * 255.0 + 0.5))),
                            max(0, min(255, int(float(color_arr[j + 2]) * 255.0 + 0.5))),
                        )
                    else:
                        color = (128, 128, 128)
                    prio = 0

                raw_blocks.append(
                    _MeshBlockInstance(
                        construct_index=ci,
                        local_pos=local_pos,
                        blr=blr,
                        world_pos=wp,
                        world_rot=wr,
                        is_identity_construct=is_id_tf,
                        color=color,
                        prio=prio,
                        is_full_opaque_box=is_opaque,
                        is_structural=is_struct,
                        size_neg=sn,
                        size_pos=sp,
                        mesh=mesh,
                        guid=guid,
                    )
                )

    if not raw_blocks:
        return [], has_resolvable_obj

    # Region crop filtering (construct-local if construct_index is set, else world space)
    if region is not None:
        r_lo, r_hi = region
        cropped: list[_MeshBlockInstance] = []
        for blk in raw_blocks:
            radius = max(blk.size_neg[0] + blk.size_pos[0], blk.size_neg[1] + blk.size_pos[1], blk.size_neg[2] + blk.size_pos[2]) + 1.0
            if construct_index is not None:
                ref_pt = blk.local_pos
            else:
                q = quat_rotate(blk.world_rot, blk.local_pos)
                ref_pt = (blk.world_pos[0] + q[0], blk.world_pos[1] + q[1], blk.world_pos[2] + q[2])
            if (
                ref_pt[0] + radius >= r_lo[0]
                and ref_pt[0] - radius <= r_hi[0]
                and ref_pt[1] + radius >= r_lo[1]
                and ref_pt[1] - radius <= r_hi[1]
                and ref_pt[2] + radius >= r_lo[2]
                and ref_pt[2] - radius <= r_hi[2]
            ):
                cropped.append(blk)
        raw_blocks = cropped

    # Priority-aware conservative opaque-box 6-neighbor culling on axis-aligned constructs
    opaque_occ: dict[tuple[int, int, int], int] = {}
    occ_get = opaque_occ.get
    cached_voxels: list[list[tuple[int, int, int]] | None] = [None] * len(raw_blocks)
    for b_idx, blk in enumerate(raw_blocks):
        if not blk.is_identity_construct:
            continue
        if blk.size_neg == (0, 0, 0) and blk.size_pos == (0, 0, 0):
            vox_list = [(
                int(round(blk.world_pos[0] + blk.local_pos[0])),
                int(round(blk.world_pos[1] + blk.local_pos[1])),
                int(round(blk.world_pos[2] + blk.local_pos[2])),
            )]
        else:
            vox_list = _block_occupied_voxels(blk.local_pos, blk.blr, blk.size_neg, blk.size_pos, blk.world_pos)
        cached_voxels[b_idx] = vox_list
        if not blk.is_full_opaque_box:
            continue
        for vox in vox_list:
            prev = occ_get(vox)
            if prev is None or blk.prio > prev:
                opaque_occ[vox] = blk.prio

    if not opaque_occ:
        return raw_blocks, has_resolvable_obj

    visible: list[_MeshBlockInstance] = []
    for b_idx, blk in enumerate(raw_blocks):
        voxels = cached_voxels[b_idx]
        if voxels is None:
            visible.append(blk)
            continue
        buried = True
        for vx, vy, vz in voxels:
            p = blk.prio
            n1 = occ_get((vx + 1, vy, vz))
            if n1 is None or n1 < p:
                buried = False
                break
            n2 = occ_get((vx - 1, vy, vz))
            if n2 is None or n2 < p:
                buried = False
                break
            n3 = occ_get((vx, vy + 1, vz))
            if n3 is None or n3 < p:
                buried = False
                break
            n4 = occ_get((vx, vy - 1, vz))
            if n4 is None or n4 < p:
                buried = False
                break
            n5 = occ_get((vx, vy, vz + 1))
            if n5 is None or n5 < p:
                buried = False
                break
            n6 = occ_get((vx, vy, vz - 1))
            if n6 is None or n6 < p:
                buried = False
                break
        if not buried:
            visible.append(blk)

    return visible, has_resolvable_obj


def _camera_basis(mode: str, iso_corner: str = "bow_stbd") -> tuple[Vec3, Vec3, Vec3]:
    """Return exact FtD-space orthonormal camera basis `(U, V, D)` with `D` toward viewer."""
    bases: dict[str, tuple[Vec3, Vec3, Vec3]] = {
        "top": ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, 1.0, 0.0)),
        "bottom": ((1.0, 0.0, 0.0), (0.0, 0.0, -1.0), (0.0, -1.0, 0.0)),
        "front": ((-1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
        "back": ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, -1.0)),
        "side": ((0.0, 0.0, 1.0), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0)),
        "left": ((0.0, 0.0, -1.0), (0.0, 1.0, 0.0), (-1.0, 0.0, 0.0)),
    }
    if mode in bases:
        return bases[mode]
    sx, sz = {
        "bow_stbd": (1.0, 1.0),
        "bow_port": (-1.0, 1.0),
        "stern_stbd": (1.0, -1.0),
        "stern_port": (-1.0, -1.0),
    }[iso_corner]
    inv_sqrt3 = 1.0 / math.sqrt(3.0)
    d: Vec3 = (sx * inv_sqrt3, inv_sqrt3, sz * inv_sqrt3)
    # U = norm(D x (0, 1, 0)) = norm(-dz, 0, dx)
    ux, uz = -d[2], d[0]
    um = math.sqrt(ux * ux + uz * uz)
    u: Vec3 = (ux / um, 0.0, uz / um)
    # V = norm(U x D)
    vx = u[1] * d[2] - u[2] * d[1]
    vy = u[2] * d[0] - u[0] * d[2]
    vz = u[0] * d[1] - u[1] * d[0]
    vm = math.sqrt(vx * vx + vy * vy + vz * vz)
    v: Vec3 = (vx / vm, vy / vm, vz / vm)
    return u, v, d


def _camera_lights(u: Vec3, v: Vec3, d: Vec3) -> tuple[Vec3, Vec3]:
    """Compute normalized key and fill light vectors in camera basis."""
    kx = 0.35 * u[0] + 0.55 * v[0] + 0.75 * d[0]
    ky = 0.35 * u[1] + 0.55 * v[1] + 0.75 * d[1]
    kz = 0.35 * u[2] + 0.55 * v[2] + 0.75 * d[2]
    km = math.sqrt(kx * kx + ky * ky + kz * kz)
    fx = -0.55 * u[0] - 0.25 * v[0] + 0.50 * d[0]
    fy = -0.55 * u[1] - 0.25 * v[1] + 0.50 * d[1]
    fz = -0.55 * u[2] - 0.25 * v[2] + 0.50 * d[2]
    fm = math.sqrt(fx * fx + fy * fy + fz * fz)
    return (kx / km, ky / km, kz / km), (fx / fm, fy / fm, fz / fm)


def _transform_block_asset(
    blk: _MeshBlockInstance,
    asset: _MeshRenderAsset,
    *,
    construct_index: int | None,
    region: tuple[Vec3, Vec3] | None,
    use_coarse: bool = False,
) -> list[tuple[Vec3, Vec3, Vec3, Vec3, int]]:
    """Transform cached FtD-local triangles into render world space."""
    m = BLR_MATRICES[blk.blr if 0 <= blk.blr < 24 else 0]
    lx, ly, lz = blk.local_pos
    wp = blk.world_pos
    wr = blk.world_rot
    use_world = construct_index is None
    id_rot = blk.is_identity_construct

    m00, m01, m02 = m[0]
    m10, m11, m12 = m[1]
    m20, m21, m22 = m[2]

    out: list[tuple[Vec3, Vec3, Vec3, Vec3, int]] = []
    r_lo, r_hi = region if region is not None else (None, None)
    src_tris = asset.coarse_triangles if (use_coarse and asset.coarse_triangles) else asset.triangles

    for v0, v1, v2, n, cmask in src_tris:
        p0: Vec3 = (m00 * v0[0] + m01 * v0[1] + m02 * v0[2] + lx, m10 * v0[0] + m11 * v0[1] + m12 * v0[2] + ly, m20 * v0[0] + m21 * v0[1] + m22 * v0[2] + lz)
        p1: Vec3 = (m00 * v1[0] + m01 * v1[1] + m02 * v1[2] + lx, m10 * v1[0] + m11 * v1[1] + m12 * v1[2] + ly, m20 * v1[0] + m21 * v1[1] + m22 * v1[2] + lz)
        p2: Vec3 = (m00 * v2[0] + m01 * v2[1] + m02 * v2[2] + lx, m10 * v2[0] + m11 * v2[1] + m12 * v2[2] + ly, m20 * v2[0] + m21 * v2[1] + m22 * v2[2] + lz)
        rn: Vec3 = (m00 * n[0] + m01 * n[1] + m02 * n[2], m10 * n[0] + m11 * n[1] + m12 * n[2], m20 * n[0] + m21 * n[1] + m22 * n[2])

        if use_world:
            if id_rot:
                p0 = (wp[0] + p0[0], wp[1] + p0[1], wp[2] + p0[2])
                p1 = (wp[0] + p1[0], wp[1] + p1[1], wp[2] + p1[2])
                p2 = (wp[0] + p2[0], wp[1] + p2[1], wp[2] + p2[2])
            else:
                q0 = quat_rotate(wr, p0)
                q1 = quat_rotate(wr, p1)
                q2 = quat_rotate(wr, p2)
                p0 = (wp[0] + q0[0], wp[1] + q0[1], wp[2] + q0[2])
                p1 = (wp[0] + q1[0], wp[1] + q1[1], wp[2] + q1[2])
                p2 = (wp[0] + q2[0], wp[1] + q2[1], wp[2] + q2[2])
                rn = quat_rotate(wr, rn)

        if r_lo is not None and r_hi is not None:
            if (
                max(p0[0], p1[0], p2[0]) < r_lo[0] - 0.5
                or min(p0[0], p1[0], p2[0]) > r_hi[0] + 0.5
                or max(p0[1], p1[1], p2[1]) < r_lo[1] - 0.5
                or min(p0[1], p1[1], p2[1]) > r_hi[1] + 0.5
                or max(p0[2], p1[2], p2[2]) < r_lo[2] - 0.5
                or min(p0[2], p1[2], p2[2]) > r_hi[2] + 0.5
            ):
                continue
        out.append((p0, p1, p2, rn, cmask))
    return out


def _resolve_block_geometries(
    blocks: list[_MeshBlockInstance],
    *,
    construct_index: int | None,
    region: tuple[Vec3, Vec3] | None,
    is_closeup_or_slice: bool,
) -> tuple[list[tuple[_MeshBlockInstance, bool, list[tuple[Vec3, Vec3, Vec3, Vec3, int]]]], int, int]:
    """Resolve `.obj` or subdivided box assets for all visible blocks with high-poly LOD."""
    resolved: list[tuple[_MeshBlockInstance, bool, list[tuple[Vec3, Vec3, Vec3, Vec3, int]]]] = []
    mesh_rendered = 0
    box_fallbacks = 0
    heavy_scene = (not is_closeup_or_slice) and len(blocks) > _LOD_FULL_CRAFT_BLOCK_LIMIT
    megaship_coarse = (not is_closeup_or_slice) and len(blocks) > _LOD_MEGASHIP_COARSE_BLOCK_LIMIT
    tri_limit = _LOD_CLOSEUP_TRI_LIMIT if is_closeup_or_slice else _LOD_FULL_CRAFT_TRI_LIMIT

    for blk in blocks:
        if blk.is_full_opaque_box:
            asset = _get_box_asset(blk.size_neg, blk.size_pos)
            tris = _transform_block_asset(
                blk,
                asset,
                construct_index=construct_index,
                region=region,
                use_coarse=megaship_coarse,
            )
            if tris:
                resolved.append((blk, True, tris))
            continue

        mesh_asset = _load_render_asset(blk.mesh)
        allow_mesh = mesh_asset is not None and (
            (mesh_asset.triangle_count <= tri_limit)
            or (not heavy_scene)
            or (blk.is_structural and not megaship_coarse)
        )
        if allow_mesh and mesh_asset is not None:
            tris = _transform_block_asset(
                blk,
                mesh_asset,
                construct_index=construct_index,
                region=region,
                use_coarse=megaship_coarse,
            )
            if tris:
                resolved.append((blk, mesh_asset.is_closed_manifold, tris))
                mesh_rendered += 1
        else:
            box_asset = _get_box_asset(blk.size_neg, blk.size_pos)
            tris = _transform_block_asset(
                blk,
                box_asset,
                construct_index=construct_index,
                region=region,
                use_coarse=megaship_coarse,
            )
            if tris:
                resolved.append((blk, True, tris))
                box_fallbacks += 1

    return resolved, mesh_rendered, box_fallbacks


def draw_mesh_panel(
    draw: ImageDraw.ImageDraw,
    rect: tuple[int, int, int, int],
    resolved_blocks: list[tuple[_MeshBlockInstance, bool, list[tuple[Vec3, Vec3, Vec3, Vec3, int]]]],
    *,
    mode: str,
    iso_corner: str,
    panel_title: str,
    panel_bg: tuple[int, int, int],
    border_color: tuple[int, int, int],
    text_accent: tuple[int, int, int],
    font_label: Any,
    draw_empty_panel: Any,
) -> None:
    """Painter-sort and rasterize 3D triangles with camera-space Lambert shading and crease lines."""
    x0, y0, x1, y1 = rect
    draw.rectangle(rect, fill=panel_bg, outline=border_color)

    if not resolved_blocks:
        draw_empty_panel(draw, rect, panel_title, "No blocks in region", font_label, font_label)
        return

    u, v, d = _camera_basis(mode, iso_corner)
    l_key, l_fill = _camera_lights(u, v, d)

    u_min = math.inf
    u_max = -math.inf
    v_min = math.inf
    v_max = -math.inf
    u0, u1, u2 = u
    v0, v1, v2 = v
    d0, d1, d2 = d

    # Project visible triangles first to compute tight camera framing
    draw_list: list[tuple[tuple[int, float, float], float, float, float, float, float, float, tuple[int, int, int], tuple[int, int, int], int]] = []
    for blk, is_closed, tris in resolved_blocks:
        br, bg, bb = blk.color
        prio = blk.prio
        for p0, p1, p2, n, cmask in tris:
            dot_d = n[0] * d0 + n[1] * d1 + n[2] * d2
            if is_closed and dot_d <= 1e-4:
                continue

            pu0 = p0[0] * u0 + p0[1] * u1 + p0[2] * u2
            pv0 = p0[0] * v0 + p0[1] * v1 + p0[2] * v2
            pd0 = p0[0] * d0 + p0[1] * d1 + p0[2] * d2
            pu1 = p1[0] * u0 + p1[1] * u1 + p1[2] * u2
            pv1 = p1[0] * v0 + p1[1] * v1 + p1[2] * v2
            pd1 = p1[0] * d0 + p1[1] * d1 + p1[2] * d2
            pu2 = p2[0] * u0 + p2[1] * u1 + p2[2] * u2
            pv2 = p2[0] * v0 + p2[1] * v1 + p2[2] * v2
            pd2 = p2[0] * d0 + p2[1] * d1 + p2[2] * d2

            u_min = min(u_min, pu0, pu1, pu2)
            u_max = max(u_max, pu0, pu1, pu2)
            v_min = min(v_min, pv0, pv1, pv2)
            v_max = max(v_max, pv0, pv1, pv2)

            k_dot = n[0] * l_key[0] + n[1] * l_key[1] + n[2] * l_key[2]
            f_dot = n[0] * l_fill[0] + n[1] * l_fill[1] + n[2] * l_fill[2]
            if is_closed:
                shade = 0.42 + 0.45 * max(0.0, k_dot) + 0.18 * max(0.0, f_dot)
            else:
                shade = 0.42 + 0.45 * abs(k_dot) + 0.18 * abs(f_dot)
            shade = max(0.80, min(1.02, shade)) if prio > 0 else max(0.30, min(1.05, shade))
            fill_rgb = (
                max(0, min(255, int(br * shade))),
                max(0, min(255, int(bg * shade))),
                max(0, min(255, int(bb * shade))),
            )
            crease_rgb = (
                max(0, int(fill_rgb[0] * 0.42)),
                max(0, int(fill_rgb[1] * 0.42)),
                max(0, int(fill_rgb[2] * 0.42)),
            )
            draw_list.append(
                (
                    (prio, (pd0 + pd1 + pd2) / 3.0, max(pd0, pd1, pd2)),
                    pu0,
                    pv0,
                    pu1,
                    pv1,
                    pu2,
                    pv2,
                    fill_rgb,
                    crease_rgb,
                    cmask,
                )
            )

    if not draw_list:
        draw_empty_panel(draw, rect, panel_title, "No blocks in region", font_label, font_label)
        return

    top_margin = 22
    side_margin = 16
    avail_w = max(8, (x1 - x0) - 2 * side_margin)
    avail_h = max(8, (y1 - y0) - top_margin - side_margin)
    span_u = max(1e-5, u_max - u_min)
    span_v = max(1e-5, v_max - v_min)
    scale = min(avail_w / span_u, avail_h / span_v)
    ox = (x0 + x1) * 0.5 - (u_min + u_max) * 0.5 * scale
    oy = (y0 + top_margin + y1 - side_margin) * 0.5 + (v_min + v_max) * 0.5 * scale
    draw_creases = scale >= 5.0

    draw_list.sort(key=lambda item: item[0])
    polygon = draw.polygon
    line = draw.line
    for _key, pu0, pv0, pu1, pv1, pu2, pv2, fill_rgb, crease_rgb, cmask in draw_list:
        s0 = (ox + pu0 * scale, oy - pv0 * scale)
        s1 = (ox + pu1 * scale, oy - pv1 * scale)
        s2 = (ox + pu2 * scale, oy - pv2 * scale)
        polygon((s0, s1, s2), fill=fill_rgb)
        if draw_creases and cmask:
            if cmask & 1:
                line((s0, s1), fill=crease_rgb, width=1)
            if cmask & 2:
                line((s1, s2), fill=crease_rgb, width=1)
            if cmask & 4:
                line((s2, s0), fill=crease_rgb, width=1)

    draw.text((x0 + 8, y0 + 5), panel_title, fill=text_accent, font=font_label)


def _clip_poly_plane(
    pts: list[tuple[Vec3, bool]],
    axis: int,
    bound: float,
    keep_greater: bool,
) -> list[tuple[Vec3, bool]]:
    """Sutherland-Hodgman clip of a 3D polygon with per-edge crease flags against one plane."""
    if not pts:
        return []
    out: list[tuple[Vec3, bool]] = []
    n = len(pts)
    for i in range(n):
        a, edge_a = pts[i]
        b, _ = pts[(i + 1) % n]
        va = a[axis] - bound
        vb = b[axis] - bound
        in_a = va >= -1e-9 if keep_greater else va <= 1e-9
        in_b = vb >= -1e-9 if keep_greater else vb <= 1e-9
        if in_a and in_b:
            out.append((a, edge_a))
        elif in_a and not in_b:
            out.append((a, edge_a))
            denom = va - vb
            if abs(denom) > 1e-12:
                t = va / denom
                inter: Vec3 = (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]), a[2] + t * (b[2] - a[2]))
                out.append((inter, False))
        elif not in_a and in_b:
            denom = va - vb
            if abs(denom) > 1e-12:
                t = va / denom
                inter = (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]), a[2] + t * (b[2] - a[2]))
                out.append((inter, edge_a))
    return out


def _clip_poly_2d_rect(
    pts: list[tuple[float, float]],
    edges: list[bool],
    u_lo: float,
    u_hi: float,
    v_lo: float,
    v_hi: float,
) -> tuple[list[tuple[float, float]], list[bool]]:
    """Sutherland-Hodgman clip a 2D polygon with per-edge flags against [u_lo, u_hi] x [v_lo, v_hi]."""
    cur = list(zip(pts, edges))
    for axis, bound, keep_ge in (
        (0, u_lo, True),
        (0, u_hi, False),
        (1, v_lo, True),
        (1, v_hi, False),
    ):
        if not cur:
            return [], []
        nxt: list[tuple[tuple[float, float], bool]] = []
        n = len(cur)
        for i in range(n):
            a, ea = cur[i]
            b, _ = cur[(i + 1) % n]
            va = a[axis] - bound
            vb = b[axis] - bound
            in_a = va >= -1e-9 if keep_ge else va <= 1e-9
            in_b = vb >= -1e-9 if keep_ge else vb <= 1e-9
            if in_a and in_b:
                nxt.append((a, ea))
            elif in_a and not in_b:
                nxt.append((a, ea))
                denom = va - vb
                if abs(denom) > 1e-12:
                    t = va / denom
                    nxt.append(((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])), False))
            elif not in_a and in_b:
                denom = va - vb
                if abs(denom) > 1e-12:
                    t = va / denom
                    nxt.append(((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])), ea))
        cur = nxt
    if len(cur) < 3:
        return [], []
    return [p for p, _ in cur], [e for _, e in cur]


def _chain_cut_segments(
    segments: list[tuple[tuple[float, float], tuple[float, float]]],
) -> list[list[tuple[float, float]]]:
    """Chain 2D cut-plane segments into closed polygon loops, deduplicating undirected edges."""
    if len(segments) < 3:
        return []

    def q2(pt: tuple[float, float]) -> tuple[int, int]:
        return (int(round(pt[0] * 10000.0)), int(round(pt[1] * 10000.0)))

    dedup_segs: list[tuple[tuple[float, float], tuple[float, float], tuple[int, int], tuple[int, int]]] = []
    seen_edges: set[tuple[tuple[int, int], tuple[int, int]]] = set()
    for a, b in segments:
        qa, qb = q2(a), q2(b)
        if qa == qb:
            continue
        ekey = (qa, qb) if qa < qb else (qb, qa)
        if ekey in seen_edges:
            continue
        seen_edges.add(ekey)
        dedup_segs.append((a, b, qa, qb))

    if len(dedup_segs) < 3:
        return []

    adj: dict[tuple[int, int], list[tuple[tuple[int, int], tuple[float, float], int]]] = {}
    used: set[int] = set()
    for seg_i, (a, b, qa, qb) in enumerate(dedup_segs):
        adj.setdefault(qa, []).append((qb, b, seg_i))
        adj.setdefault(qb, []).append((qa, a, seg_i))

    loops: list[list[tuple[float, float]]] = []
    for seg_i, (a, b, qa, qb) in enumerate(dedup_segs):
        if seg_i in used:
            continue
        used.add(seg_i)
        loop = [a, b]
        cur = qb
        while cur != qa:
            nxt = None
            for nb_q, nb_pt, edge_id in adj.get(cur, ()):
                if edge_id not in used:
                    nxt = (nb_q, nb_pt, edge_id)
                    break
            if nxt is None:
                break
            used.add(nxt[2])
            cur = nxt[0]
            if cur != qa:
                loop.append(nxt[1])
        if cur == qa and len(loop) >= 3:
            loops.append(loop)
    return loops


def render_mesh_slice_canvas(
    img: Image.Image,
    draw: ImageDraw.ImageDraw,
    rect: tuple[int, int, int, int],
    blocks: list[_MeshBlockInstance],
    *,
    axis: str,
    coord: int,
    construct_index: int | None,
    region: tuple[Vec3, Vec3] | None,
    show_grid: bool,
    com: Sequence[float] | None,
    panel_bg: tuple[int, int, int],
    border_color: tuple[int, int, int],
    grid_minor: tuple[int, int, int],
    grid_major: tuple[int, int, int],
    text_accent: tuple[int, int, int],
    com_color: tuple[int, int, int],
    font_label: Any,
    font_small: Any,
    draw_empty_panel: Any,
) -> tuple[int, int]:
    """Render lower-half slab + cut-plane cross-section polygons for a 2D mesh slice."""
    # Axis mapping matching legacy render_slice_png
    slice_idx, u_idx, v_idx, cam_mode = {
        "x": (0, 2, 1, "side"),
        "y": (1, 0, 2, "top"),
        "z": (2, 0, 1, "back"),
    }[axis]
    # For z-slice, legacy puts u = +X right, v = +Y up, looking from +Z -> -Z.
    if axis == "z":
        u_vec: Vec3 = (1.0, 0.0, 0.0)
        v_vec: Vec3 = (0.0, 1.0, 0.0)
        d_vec: Vec3 = (0.0, 0.0, 1.0)
    else:
        u_vec, v_vec, d_vec = _camera_basis(cam_mode)
    l_key, l_fill = _camera_lights(u_vec, v_vec, d_vec)

    w_lo = float(coord) - 0.5
    w_cut = float(coord) + 0.001

    # Filter blocks intersecting the 1m slice slab
    slab_blocks: list[_MeshBlockInstance] = []
    for blk in blocks:
        if blk.is_identity_construct:
            wx = (blk.world_pos[0] if construct_index is None else 0.0) + blk.local_pos[0]
            wy = (blk.world_pos[1] if construct_index is None else 0.0) + blk.local_pos[1]
            wz = (blk.world_pos[2] if construct_index is None else 0.0) + blk.local_pos[2]
            c_w = (wx, wy, wz)[slice_idx]
            radius = max(
                blk.size_neg[0] + blk.size_pos[0],
                blk.size_neg[1] + blk.size_pos[1],
                blk.size_neg[2] + blk.size_pos[2],
            ) + 0.6
            if c_w + radius < w_lo or c_w - radius > coord + 0.5:
                continue
        slab_blocks.append(blk)

    # Keep full block triangles so cut-plane loops close cleanly on blocks straddling `region`,
    # then clip resulting 2D polygons and opaque-box voxels against `region` bounds below.
    resolved, mesh_rendered, box_fallbacks = _resolve_block_geometries(
        slab_blocks,
        construct_index=construct_index,
        region=None,
        is_closeup_or_slice=True,
    )
    crop_uv = (
        (region[0][u_idx] - 0.5, region[1][u_idx] + 0.5, region[0][v_idx] - 0.5, region[1][v_idx] + 0.5)
        if region is not None
        else None
    )

    # Items: (sort_key, poly_uv, fill_rgb, edge_flags, outline_rgb)
    draw_items: list[tuple[tuple[int, float], list[tuple[float, float]], tuple[int, int, int], list[bool] | None, tuple[int, int, int]]] = []
    u_min = math.inf
    u_max = -math.inf
    v_min = math.inf
    v_max = -math.inf

    for blk, is_closed, tris in resolved:
        br, bg, bb = blk.color
        prio = blk.prio
        # Fast path for axis-aligned opaque full boxes intersecting coord
        if blk.is_full_opaque_box and blk.is_identity_construct:
            voxels = _block_occupied_voxels(
                blk.local_pos,
                blk.blr,
                blk.size_neg,
                blk.size_pos,
                blk.world_pos if construct_index is None else IDENTITY_POS,
            )
            box_fill = (
                max(0, min(255, int(br * 0.96))),
                max(0, min(255, int(bg * 0.96))),
                max(0, min(255, int(bb * 0.96))),
            )
            box_edge = (max(0, int(br * 0.45)), max(0, int(bg * 0.45)), max(0, int(bb * 0.45)))
            for vox in voxels:
                if vox[slice_idx] != coord:
                    continue
                cu = float(vox[u_idx])
                cv = float(vox[v_idx])
                poly = [(cu - 0.5, cv - 0.5), (cu + 0.5, cv - 0.5), (cu + 0.5, cv + 0.5), (cu - 0.5, cv + 0.5)]
                edges_box = [True, True, True, True]
                if crop_uv is not None:
                    if cu + 0.5 < crop_uv[0] or cu - 0.5 > crop_uv[1] or cv + 0.5 < crop_uv[2] or cv - 0.5 > crop_uv[3]:
                        continue
                    poly, edges_box = _clip_poly_2d_rect(poly, edges_box, *crop_uv)
                    if not poly:
                        continue
                for pu, pv in poly:
                    u_min = min(u_min, pu)
                    u_max = max(u_max, pu)
                    v_min = min(v_min, pv)
                    v_max = max(v_max, pv)
                draw_items.append(((prio, w_cut), poly, box_fill, edges_box, box_edge))
            continue

        cut_segments: list[tuple[tuple[float, float], tuple[float, float]]] = []
        for p0, p1, p2, n, cmask in tris:
            # Collect intersection segments with w = w_cut across ALL triangles of this block
            pts3 = (p0, p1, p2)
            uniq_hits: list[tuple[float, float]] = []
            seen_q: set[tuple[int, int]] = set()
            for a, b in ((pts3[0], pts3[1]), (pts3[1], pts3[2]), (pts3[2], pts3[0])):
                da = a[slice_idx] - w_cut
                db = b[slice_idx] - w_cut
                pt_hit: tuple[float, float] | None = None
                if abs(da) <= 1e-9:
                    pt_hit = (a[u_idx], a[v_idx])
                elif da * db < 0.0:
                    t = da / (da - db)
                    pt_hit = (a[u_idx] + t * (b[u_idx] - a[u_idx]), a[v_idx] + t * (b[v_idx] - a[v_idx]))
                if pt_hit is not None:
                    qh = (int(round(pt_hit[0] * 10000.0)), int(round(pt_hit[1] * 10000.0)))
                    if qh not in seen_q:
                        seen_q.add(qh)
                        uniq_hits.append(pt_hit)
            if len(uniq_hits) == 2:
                cut_segments.append((uniq_hits[0], uniq_hits[1]))
            elif len(uniq_hits) >= 3:
                for hi in range(len(uniq_hits)):
                    cut_segments.append((uniq_hits[hi], uniq_hits[(hi + 1) % len(uniq_hits)]))

            # Lower half-slab visible projection (backface cull on closed meshes)
            dot_d = n[slice_idx]
            if is_closed and dot_d <= 1e-4:
                continue
            clipped = _clip_poly_plane(
                [(p0, bool(cmask & 1)), (p1, bool(cmask & 2)), (p2, bool(cmask & 4))],
                slice_idx,
                w_lo,
                keep_greater=True,
            )
            clipped = _clip_poly_plane(clipped, slice_idx, w_cut, keep_greater=False)
            if len(clipped) < 3:
                continue

            poly_uv = [(pt[u_idx], pt[v_idx]) for pt, _ in clipped]
            edges = [flag for _, flag in clipped]
            avg_w = sum(pt[slice_idx] for pt, _ in clipped) / float(len(clipped))
            if crop_uv is not None:
                poly_uv, edges = _clip_poly_2d_rect(poly_uv, edges, *crop_uv)
                if not poly_uv:
                    continue
            for pu, pv in poly_uv:
                u_min = min(u_min, pu)
                u_max = max(u_max, pu)
                v_min = min(v_min, pv)
                v_max = max(v_max, pv)

            k_dot = n[0] * l_key[0] + n[1] * l_key[1] + n[2] * l_key[2]
            f_dot = n[0] * l_fill[0] + n[1] * l_fill[1] + n[2] * l_fill[2]
            shade = (0.38 + 0.48 * max(0.0, k_dot) + 0.16 * max(0.0, f_dot)) if is_closed else (0.38 + 0.48 * abs(k_dot) + 0.16 * abs(f_dot))
            shade = max(0.80, min(1.02, shade)) if prio > 0 else max(0.28, min(0.92, shade))
            tri_fill = (
                max(0, min(255, int(br * shade))),
                max(0, min(255, int(bg * shade))),
                max(0, min(255, int(bb * shade))),
            )
            tri_edge = (max(0, int(tri_fill[0] * 0.40)), max(0, int(tri_fill[1] * 0.40)), max(0, int(tri_fill[2] * 0.40)))
            draw_items.append(((prio, avg_w), poly_uv, tri_fill, edges, tri_edge))

        # Overlay closed cut-plane cross-section cap polygons cleanly on top
        cap_loops = _chain_cut_segments(cut_segments)
        cap_fill = (
            max(0, min(255, int(br * 1.02))),
            max(0, min(255, int(bg * 1.02))),
            max(0, min(255, int(bb * 1.02))),
        )
        cap_outline = (
            max(0, min(255, int(br * 0.35))),
            max(0, min(255, int(bg * 0.35))),
            max(0, min(255, int(bb * 0.35))),
        )
        for loop in cap_loops:
            cap_edges = [True] * len(loop)
            if crop_uv is not None:
                loop, cap_edges = _clip_poly_2d_rect(loop, cap_edges, *crop_uv)
                if not loop:
                    continue
            for pu, pv in loop:
                u_min = min(u_min, pu)
                u_max = max(u_max, pu)
                v_min = min(v_min, pv)
                v_max = max(v_max, pv)
            draw_items.append(((prio, w_cut + 0.002), loop, cap_fill, cap_edges, cap_outline))

    x0, y0, x1, y1 = rect
    if not draw_items:
        msg = "No blocks in region" if region is not None else f"No blocks intersect {axis.upper()} = {coord}m"
        draw_empty_panel(draw, rect, f"{axis.upper()} = {coord}m", msg, font_label, font_label)
        return mesh_rendered, box_fallbacks

    draw.rectangle(rect, fill=panel_bg, outline=border_color)
    u_min -= 0.5
    u_max += 0.5
    v_min -= 0.5
    v_max += 0.5
    pad_l, pad_r, pad_t, pad_b = 24, 16, 24, 20
    avail_w = max(8, (x1 - x0) - pad_l - pad_r)
    avail_h = max(8, (y1 - y0) - pad_t - pad_b)
    scale = min(avail_w / max(1e-5, u_max - u_min), avail_h / max(1e-5, v_max - v_min))
    ox = (x0 + pad_l + x1 - pad_r) * 0.5 - (u_min + u_max) * 0.5 * scale
    oy = (y0 + pad_t + y1 - pad_b) * 0.5 + (v_min + v_max) * 0.5 * scale

    if show_grid and scale >= 6.0:
        for gu in range(int(math.floor(u_min)), int(math.ceil(u_max)) + 1):
            px = ox + (gu - 0.5) * scale
            if x0 + 2 <= px <= x1 - 2:
                draw.line(((px, y0 + pad_t), (px, y1 - pad_b)), fill=grid_major if gu % 5 == 0 else grid_minor, width=1)
        for gv in range(int(math.floor(v_min)), int(math.ceil(v_max)) + 1):
            py = oy - (gv - 0.5) * scale
            if y0 + pad_t <= py <= y1 - pad_b:
                draw.line(((x0 + pad_l, py), (x1 - pad_r, py)), fill=grid_major if gv % 5 == 0 else grid_minor, width=1)

    draw_items.sort(key=lambda item: item[0])
    for _key, poly_uv, fill_rgb, edges, edge_rgb in draw_items:
        screen = [(ox + pu * scale, oy - pv * scale) for pu, pv in poly_uv]
        draw.polygon(screen, fill=fill_rgb)
        if edges and scale >= 5.0:
            n_pts = len(screen)
            for idx in range(n_pts):
                if edges[idx]:
                    draw.line((screen[idx], screen[(idx + 1) % n_pts]), fill=edge_rgb, width=1)

    if com is not None and len(com) == 3:
        cu, cv = float(com[u_idx]), float(com[v_idx])
        if u_min <= cu <= u_max and v_min <= cv <= v_max:
            px = int(round(ox + cu * scale))
            py = int(round(oy - cv * scale))
            rad = 6
            draw.ellipse((px - rad, py - rad, px + rad, py + rad), outline=com_color, width=2)
            draw.line((px - rad - 3, py, px + rad + 3, py), fill=com_color, width=2)
            draw.line((px, py - rad - 3, px, py + rad + 3), fill=com_color, width=2)

    draw.text((x0 + 8, y0 + 5), f"{axis.upper()} = {coord}m  (MESH SLICE)", fill=text_accent, font=font_label)
    return mesh_rendered, box_fallbacks
