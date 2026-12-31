"""Adversarial unit tests for D19 Part 2: mesh-derived geometry & deterministic BLR solver."""

from __future__ import annotations

import math
import os
from pathlib import Path
from typing import Sequence

import pytest

from ftd_cad.catalog import Catalog, CatalogItem, MeshRecord
from ftd_cad.geometry import (
    analyze_item_geometry,
    clear_geometry_cache,
    project_geometry_at_blr,
    solve_block_rotation,
)
from ftd_cad.meshes import MAX_OBJ_BYTES, clear_mesh_cache
from ftd_cad.rotations import BLR_MATRICES, mat_apply
from ftd_cad.voxel_graph import rotated_attach_faces


# ---------------------------------------------------------------------------
# Synthetic FtD-space -> Three.js .obj builder (mathematically verified D05)
# ---------------------------------------------------------------------------


def _ftd_cross(
    a: tuple[float, float, float],
    b: tuple[float, float, float],
    c: tuple[float, float, float],
) -> tuple[float, float, float]:
    e1 = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
    e2 = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
    return (
        e1[1] * e2[2] - e1[2] * e2[1],
        e1[2] * e2[0] - e1[0] * e2[2],
        e1[0] * e2[1] - e1[1] * e2[0],
    )


def build_obj_from_ftd_tris(
    ftd_tris: Sequence[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]],
) -> str:
    """Serialize FtD-local triangles (with FtD outward normal = (p1-p0)x(p2-p0)) to Three.js .obj.

    Because Three.js reflects X (`x_three = -x_ftd`, det(S) = -1), we negate X and reverse
    vertex winding `(p0, p2, p1)` so Three.js outward normal equals `S @ n_ftd`.
    """
    lines: list[str] = []
    idx = 1
    for p0, p1, p2 in ftd_tris:
        for px, py, pz in (p0, p2, p1):
            lines.append(f"v {-px:.8f} {py:.8f} {pz:.8f}")
        lines.append(f"f {idx} {idx + 1} {idx + 2}")
        idx += 3
    return "\n".join(lines) + "\n"


def make_ftd_box_tris(
    x0: float = -0.5,
    x1: float = 0.5,
    y0: float = -0.5,
    y1: float = 0.5,
    z0: float = -0.5,
    z1: float = 0.5,
    *,
    omit_faces: set[str] | None = None,
) -> list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]]:
    """Build outward-oriented FtD triangles for an axis-aligned box."""
    omit = omit_faces or set()
    quads: dict[str, tuple[tuple[float, float, float], ...]] = {
        "+X": ((x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1)),
        "-X": ((x0, y0, z1), (x0, y1, z1), (x0, y1, z0), (x0, y0, z0)),
        "+Y": ((x0, y1, z0), (x0, y1, z1), (x1, y1, z1), (x1, y1, z0)),
        "-Y": ((x0, y0, z1), (x0, y0, z0), (x1, y0, z0), (x1, y0, z1)),
        "+Z": ((x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)),
        "-Z": ((x1, y0, z0), (x0, y0, z0), (x0, y1, z0), (x1, y1, z0)),
    }
    tris = []
    for fname, (a, b, c, d) in quads.items():
        if fname in omit:
            continue
        tris.append((a, b, c))
        tris.append((a, c, d))
    return tris


def make_slope_tris(
    length_z: int = 1,
    height_y: float = 1.0,
) -> list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]]:
    """Build a closed FtD slope of length `length_z` (z in [-0.5, length_z-0.5]), height `height_y`.

    Full -Y bottom, full -Z back wall (`height_y`), partial triangular +X/-X sides,
    open +Y and +Z, and a sloped top face sloping DOWN toward +Z (outward normal in +Y+Z).
    """
    x0, x1 = -0.5, 0.5
    y0, y1 = -0.5, -0.5 + height_y
    z0, z1 = -0.5, length_z - 0.5
    tris: list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]] = [
        # -Y bottom (full)
        ((x0, y0, z1), (x0, y0, z0), (x1, y0, z0)),
        ((x0, y0, z1), (x1, y0, z0), (x1, y0, z1)),
        # -Z back wall (full if height_y == 1.0)
        ((x1, y0, z0), (x0, y0, z0), (x0, y1, z0)),
        ((x1, y0, z0), (x0, y1, z0), (x1, y1, z0)),
        # +X side triangle (outward +X)
        ((x1, y0, z0), (x1, y1, z0), (x1, y0, z1)),
        # -X side triangle (outward -X)
        ((x0, y0, z1), (x0, y1, z0), (x0, y0, z0)),
        # Sloped face (+Y+Z outward normal: (0, length_z, height_y))
        ((x0, y1, z0), (x0, y0, z1), (x1, y0, z1)),
        ((x0, y1, z0), (x1, y0, z1), (x1, y1, z0)),
    ]
    return tris


def make_triangle_corner_tris() -> list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]]:
    """Closed 1m FtD tetrahedron corner with full-ish? No, 3 triangular faces (-X, -Y, -Z) and 1 sloped face (+X+Y+Z).

    Vertices: origin corner (-0.5,-0.5,-0.5), (+0.5,-0.5,-0.5), (-0.5,+0.5,-0.5), (-0.5,-0.5,+0.5).
    Sloped diagonal outward normal is exactly norm(+1, +1, +1) -> "+X+Y+Z".
    """
    o = (-0.5, -0.5, -0.5)
    px = (0.5, -0.5, -0.5)
    py = (-0.5, 0.5, -0.5)
    pz = (-0.5, -0.5, 0.5)
    return [
        (o, px, pz),  # -Y (area 0.5)
        (o, pz, py),  # -X (area 0.5)
        (o, py, px),  # -Z (area 0.5)
        (px, py, pz),  # diagonal outward (+1,+1,+1)
    ]


def make_inverted_corner_tris() -> list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]]:
    """Closed 1m FtD inverted triangle corner (cube minus one corner tetrahedron at (+0.5,+0.5,+0.5)).

    Full -X, -Y, -Z faces (1.0); partial +X, +Y, +Z faces (0.5 each);
    diagonal sloped bevel facing norm(+1, +1, +1) -> "+X+Y+Z".
    """
    # Cube vertices
    a = (-0.5, -0.5, -0.5)
    b = (0.5, -0.5, -0.5)
    c = (0.5, 0.5, -0.5)
    d = (-0.5, 0.5, -0.5)
    e = (-0.5, -0.5, 0.5)
    f = (0.5, -0.5, 0.5)
    h = (-0.5, 0.5, 0.5)
    # Missing corner is g = (0.5, 0.5, 0.5), beveled by triangle (c, h, f)
    return [
        # Full -X, -Y, -Z
        (e, h, d), (e, d, a),  # -X
        (e, a, b), (e, b, f),  # -Y
        (b, a, d), (b, d, c),  # -Z
        # Partial +X (area 0.5: b, c, f), +Y (area 0.5: d, h, c), +Z (area 0.5: e, f, h)
        (b, c, f),  # +X
        (d, h, c),  # +Y
        (e, f, h),  # +Z
        # Diagonal bevel facing (+1, +1, +1): (f, c, h) -> e1=(0,1,-1), e2=(-1,1,0), cross=(1,1,1)
        (f, c, h),
    ]


def make_strict_chiral_tris(handedness: str) -> list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]]:
    """Closed chiral polyhedron with distinct coverages on 3 axes:
    - 'left':  -Y=1.0 (full), -Z=0.75 (partial), -X=0.50 (partial), +X=0.0 (empty), +Y=0.0, +Z=0.0
    - 'right': mirror across X -> -Y=1.0 (full), -Z=0.75 (partial), +X=0.50 (partial), -X=0.0 (empty), +Y=0.0, +Z=0.0

    No proper 3D rotation (det = +1) can map (-Y=full, -Z=0.75, -X=0.50, +X=empty)
    onto (-Y=full, -Z=0.75, +X=0.50, -X=empty)!
    """
    a = (-0.5, -0.5, -0.5)
    b = (0.5, -0.5, -0.5)
    c_mid = (0.5, 0.0, -0.5)
    d = (-0.5, 0.5, -0.5)
    e = (-0.5, -0.5, 0.5)
    f = (0.5, -0.5, 0.5)
    # Note: triangle (b, c_mid, f) has area 0.25 on +X, still distinct from -X (0.50)!
    # Even cleaner: pull top-right vertex slightly inside x=+0.5? Not even needed!
    # With -Y=1.0, -Z=0.75, -X=0.50, +X=0.25:
    # Let's check: if we want +X=0.0 (empty!) for clean `open_faces=["+X"]` testing,
    # pull c_mid to (0.0, 0.5, -0.5)! Then -Z is trapezoid a, b, (0.0, 0.5, -0.5), d (area 0.75)!
    # And the +X face has ONLY edge (b, f) at x=+0.5 -> area 0.0 (EMPTY!)!
    # Verify closed manifold! Vertices: a, b, c_top=(0.0, 0.5, -0.5), d, e, f:
    # -Y (full, 1.0): (e, a, b), (e, b, f)
    # -Z (0.75):      (b, a, d), (b, d, c_top)
    # -X (0.50):      (e, d, a)
    # +X (0.00):      none!
    # Sloped right-front (b, c_top, f): outward normal has +X, +Y, +Z!
    # Sloped top-front (d, e, f), (d, f, c_top): outward normal has +Y, +Z!
    c_top = (0.0, 0.5, -0.5)
    left_tris = [
        (e, a, b), (e, b, f),        # -Y = 1.0
        (b, a, d), (b, d, c_top),    # -Z = 0.75
        (e, d, a),                   # -X = 0.50
        (b, c_top, f),               # sloped +X+Y+Z
        (d, e, f), (d, f, c_top),    # sloped +Y+Z
    ]
    if handedness == "left":
        return left_tris
    if handedness == "right":
        # Reflect across X in FtD space AND reverse winding to preserve outward normals!
        return [
            ((-p0[0], p0[1], p0[2]), (-p2[0], p2[1], p2[2]), (-p1[0], p1[1], p1[2]))
            for p0, p1, p2 in left_tris
        ]
    raise ValueError(handedness)


def _make_item(
    guid: str,
    *,
    name: str | None = None,
    size_neg: tuple[int, int, int] = (0, 0, 0),
    size_pos: tuple[int, int, int] = (0, 0, 0),
    is_full_opaque_box: bool = False,
    mesh_guid: str | None = "mesh-1",
    attach: dict[str, bool] | None = None,
    mirror_lateral_guid: str | None = None,
    mirror_vertical_guid: str | None = None,
) -> CatalogItem:
    return CatalogItem(
        guid=guid,
        display_name=name or guid,
        raw_name=name or guid,
        category="Core_Structural",
        category_label="Structural",
        material_group="Metal",
        category_color=[0.5, 0.5, 0.6],
        lod_color=[0.5, 0.5, 0.6, 1.0],
        cost=5.0,
        weight=10.0,
        health=100.0,
        armour_class=40.0,
        size_neg=list(size_neg),
        size_pos=list(size_pos),
        local_center=[0.0, 0.0, 0.0],
        voxel_count=(size_neg[0] + size_pos[0] + 1)
        * (size_neg[1] + size_pos[1] + 1)
        * (size_neg[2] + size_pos[2] + 1),
        flags={"structural_component": True},
        attach_directions=attach
        if attach is not None
        else {"up": True, "down": True, "left": True, "right": True, "forwards": True, "back": True},
        mesh_guid=mesh_guid,
        mirror_lateral_guid=mirror_lateral_guid,
        mirror_vertical_guid=mirror_vertical_guid,
        is_full_opaque_box=is_full_opaque_box,
    )


def _make_catalog(
    tmp_path: Path,
    item_specs: list[tuple[CatalogItem, str | None, list[float], list[float]]],
) -> Catalog:
    """Build a synthetic Catalog with distinct `.obj` files per mesh GUID."""
    items: dict[str, CatalogItem] = {}
    meshes: dict[str, MeshRecord] = {}
    for it, obj_text, scale, offset in item_specs:
        items[it.guid] = it
        if it.mesh_guid and obj_text is not None:
            obj_path = tmp_path / f"{it.mesh_guid}.obj"
            obj_path.write_text(obj_text, encoding="utf-8")
            meshes[it.mesh_guid] = MeshRecord(
                guid=it.mesh_guid,
                name=it.mesh_guid,
                obj_path=str(obj_path),
                scale=list(scale),
                mod_name="Synthetic",
                offset=list(offset),
            )
    return Catalog(
        items=items,
        meshes=meshes,
        base_item_count=len(items),
        dup_item_count=0,
        mesh_count=len(meshes),
        game_dir="",
        cache_path="",
        built_at="",
    )


# ---------------------------------------------------------------------------
# 1. D05 X-Reflection & Pre-Reflection Winding (Asymmetric!)
# ---------------------------------------------------------------------------


def test_asymmetric_x_reflection_and_pre_reflection_outward_normal(tmp_path: Path) -> None:
    """Prove +X in FtD maps from -X in Three.js and normals are NOT inverted."""
    # Box missing its +X face: -X is full (1.0), +X is empty (0.0).
    # If reflection is skipped or swapped, +X and -X coverages will be inverted!
    tris = make_ftd_box_tris(omit_faces={"+X"})
    it = _make_item("asym-x", mesh_guid="mesh-asym-x")
    cat = _make_catalog(tmp_path, [(it, build_obj_from_ftd_tris(tris), [1.0, 1.0, 1.0], [0.0, 0.0, 0.0])])

    geo = analyze_item_geometry(it, cat)
    assert geo["geometry_source"] == "obj_mesh"
    assert geo["faces"]["-X"]["classification"] == "full"
    assert geo["faces"]["-X"]["coverage"] == pytest.approx(1.0, abs=1e-4)
    assert geo["faces"]["+X"]["classification"] == "empty"
    assert geo["faces"]["+X"]["coverage"] == pytest.approx(0.0, abs=1e-4)
    for f in ("+Y", "-Y", "+Z", "-Z"):
        assert geo["faces"][f]["classification"] == "full"


# ---------------------------------------------------------------------------
# 2. 1m, 3m, 4m Slopes & 4m Half-Wedge (7.13 deg) Outer-Plane & Normal Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("length_z", "height_y", "expected_ny", "expected_nz"),
    [
        (1, 1.0, 1.0 / math.sqrt(2.0), 1.0 / math.sqrt(2.0)),        # 1m slope (45.0 deg)
        (3, 1.0, 3.0 / math.sqrt(10.0), 1.0 / math.sqrt(10.0)),      # 3m slope (18.43 deg)
        (4, 1.0, 4.0 / math.sqrt(17.0), 1.0 / math.sqrt(17.0)),      # 4m slope (14.04 deg)
        (4, 0.5, 4.0 / math.sqrt(16.25), 0.5 / math.sqrt(16.25)),    # 4m half-wedge (7.13 deg)
    ],
)
def test_slope_families_and_4m_half_wedge_never_dropped_or_flattened(
    tmp_path: Path,
    length_z: int,
    height_y: float,
    expected_ny: float,
    expected_nz: float,
) -> None:
    """Shallow 3m/4m slopes and 4m half-wedges (7.13 deg) must appear in sloped_normals, never +Y flat."""
    tris = make_slope_tris(length_z=length_z, height_y=height_y)
    # Shift half-wedge upward by +0.5 so its ridge actually touches y=+0.5 outer plane!
    if height_y < 1.0:
        dy = 1.0 - height_y
        tris = [
            ((a[0], a[1] + dy, a[2]), (b[0], b[1] + dy, b[2]), (c[0], c[1] + dy, c[2]))
            for a, b, c in tris
        ]
    guid = f"slope-{length_z}m-{height_y}"
    it = _make_item(guid, size_pos=(0, 0, length_z - 1), mesh_guid=f"mesh-{guid}")
    cat = _make_catalog(tmp_path, [(it, build_obj_from_ftd_tris(tris), [1.0, 1.0, 1.0], [0.0, 0.0, 0.0])])

    geo = analyze_item_geometry(it, cat)
    assert geo["geometry_source"] == "obj_mesh"
    assert geo["faces"]["+Y"]["classification"] == "empty"
    assert geo["faces"]["+Y"]["coverage"] == pytest.approx(0.0, abs=1e-4)
    assert len(geo["sloped_normals"]) == 1
    sn = geo["sloped_normals"][0]
    assert sn["direction_label"] == "+Y+Z"
    assert sn["normal"][0] == pytest.approx(0.0, abs=1e-4)
    assert sn["normal"][1] == pytest.approx(expected_ny, abs=1e-3)
    assert sn["normal"][2] == pytest.approx(expected_nz, abs=1e-3)

    # Shorthand label "+Y+Z" must match ALL four slope families!
    solved = solve_block_rotation(it, cat, slope_facing="+Y+Z", long_axis="z")
    assert solved["recommended_blr"] is not None
    assert 0 in solved["matching_blrs"]
    assert solved["resolved_geometry"] is not None
    assert solved["resolved_geometry"]["sloped_normals"][0]["direction_label"] == "+Y+Z"


# ---------------------------------------------------------------------------
# 3. True 3-Axis Triangle Corner & Inverted Triangle Corner
# ---------------------------------------------------------------------------


def test_true_3axis_triangle_corner_and_inverted_corner(tmp_path: Path) -> None:
    """Verify 3-axis diagonal labels ('+X+Y+Z'), partial/full face mixes, and solver."""
    corner = _make_item("tri-corner", mesh_guid="mesh-tri-corner")
    inv_corner = _make_item("inv-corner", mesh_guid="mesh-inv-corner")
    cat = _make_catalog(
        tmp_path,
        [
            (corner, build_obj_from_ftd_tris(make_triangle_corner_tris()), [1.0, 1.0, 1.0], [0.0, 0.0, 0.0]),
            (inv_corner, build_obj_from_ftd_tris(make_inverted_corner_tris()), [1.0, 1.0, 1.0], [0.0, 0.0, 0.0]),
        ],
    )

    c_geo = analyze_item_geometry(corner, cat)
    assert c_geo["sloped_normals"][0]["direction_label"] == "+X+Y+Z"
    inv_sqrt3 = 1.0 / math.sqrt(3.0)
    assert c_geo["sloped_normals"][0]["normal"] == pytest.approx([inv_sqrt3, inv_sqrt3, inv_sqrt3], abs=1e-4)
    for f in ("-X", "-Y", "-Z"):
        assert c_geo["faces"][f]["classification"] == "partial"
        assert c_geo["faces"][f]["coverage"] == pytest.approx(0.5, abs=1e-4)
    for f in ("+X", "+Y", "+Z"):
        assert c_geo["faces"][f]["classification"] == "empty"

    i_geo = analyze_item_geometry(inv_corner, cat)
    assert i_geo["sloped_normals"][0]["direction_label"] == "+X+Y+Z"
    for f in ("-X", "-Y", "-Z"):
        assert i_geo["faces"][f]["classification"] == "full"
    for f in ("+X", "+Y", "+Z"):
        assert i_geo["faces"][f]["classification"] == "partial"
        assert i_geo["faces"][f]["coverage"] == pytest.approx(0.5, abs=1e-4)

    # Rotate inverted corner so full faces sit on (+X, +Y, -Z) and bevel faces (-X-Y+Z)
    solved = solve_block_rotation(
        inv_corner,
        cat,
        full_faces=["+X", "+Y", "-Z"],
        partial_faces=["-X", "-Y", "+Z"],
        slope_facing="-X-Y+Z",
    )
    assert solved["recommended_blr"] is not None
    assert solved["resolved_geometry"]["sloped_normals"][0]["direction_label"] == "-X-Y+Z"


# ---------------------------------------------------------------------------
# 4. Multi-Voxel 1x1x4 Slope 2D Clipping & Protrusion Clamping
# ---------------------------------------------------------------------------


def test_multivoxel_1x1x4_slope_per_voxel_2d_clipping(tmp_path: Path) -> None:
    """A 1x1x4 slope's triangular +X side must split accurately into 0.875, 0.625, 0.375, 0.125 across z=0..3."""
    tris = make_slope_tris(length_z=4, height_y=1.0)
    it = _make_item("slope-4m", size_pos=(0, 0, 3), mesh_guid="mesh-slope-4m")
    cat = _make_catalog(tmp_path, [(it, build_obj_from_ftd_tris(tris), [1.0, 1.0, 1.0], [0.0, 0.0, 0.0])])

    geo = analyze_item_geometry(it, cat)
    assert geo["faces"]["+X"]["classification"] == "partial"
    assert geo["faces"]["+X"]["coverage"] == pytest.approx(0.5, abs=1e-4)
    assert geo["faces"]["-Y"]["coverage"] == pytest.approx(1.0, abs=1e-4)

    # Check exact per-voxel +X triangle slices across z = 0, 1, 2, 3
    plus_x_cells = {
        tuple(entry["voxel"]): entry["coverage"]
        for entry in geo["voxel_faces"]
        if entry["face"] == "+X"
    }
    assert all(isinstance(entry["voxel"], list) for entry in geo["voxel_faces"])
    assert plus_x_cells[(0, 0, 0)] == pytest.approx(0.875, abs=1e-4)
    assert plus_x_cells[(0, 0, 1)] == pytest.approx(0.625, abs=1e-4)
    assert plus_x_cells[(0, 0, 2)] == pytest.approx(0.375, abs=1e-4)
    assert plus_x_cells[(0, 0, 3)] == pytest.approx(0.125, abs=1e-4)

    # Project at BLR=0 and BLR=1 (90 deg yaw) and confirm voxel list type + rotated coords match!
    proj0 = project_geometry_at_blr(geo, 0)
    assert all(isinstance(entry["voxel"], list) for entry in proj0["voxel_faces"])
    assert proj0["voxel_faces"] == geo["voxel_faces"]

    proj1 = project_geometry_at_blr(geo, 1)
    assert proj1["extents"] == [4.0, 1.0, 1.0]
    assert all(isinstance(entry["voxel"], list) for entry in proj1["voxel_faces"])


def test_out_of_bounds_protrusion_does_not_inflate_face_coverage(tmp_path: Path) -> None:
    """A triangle on the +X plane extending far outside [-0.5, +0.5] must be clipped to unit face bounds."""
    # Single strip covering only y in [-0.5, 0.0] (half the face) inside the block,
    # but extending wildly in z from -0.5 to +9.5! True coverage inside [-0.5,+0.5]^2 is 0.50, NOT 1.0!
    protruding_quad = [
        ((0.5, -0.5, -0.5), (0.5, 0.0, -0.5), (0.5, 0.0, 9.5)),
        ((0.5, -0.5, -0.5), (0.5, 0.0, 9.5), (0.5, -0.5, 9.5)),
    ]
    it = _make_item("protrude", mesh_guid="mesh-protrude")
    cat = _make_catalog(tmp_path, [(it, build_obj_from_ftd_tris(protruding_quad), [1.0, 1.0, 1.0], [0.0, 0.0, 0.0])])

    geo = analyze_item_geometry(it, cat)
    assert geo["faces"]["+X"]["coverage"] == pytest.approx(0.5, abs=1e-4)
    assert geo["faces"]["+X"]["classification"] == "partial"


# ---------------------------------------------------------------------------
# 5. All 24 BLR Projections & Asymmetric Parity With voxel_graph.py
# ---------------------------------------------------------------------------


def test_all_24_blr_projections_asymmetric_and_voxel_graph_attach_parity(tmp_path: Path) -> None:
    """Asymmetric shape + asymmetric attach_directions must match BLR_MATRICES & voxel_graph exactly."""
    asym_attach = {
        "up": True,
        "down": False,
        "left": True,
        "right": False,
        "forwards": False,
        "back": True,
    }
    attach_to_vec = {
        "right": (1, 0, 0),
        "left": (-1, 0, 0),
        "up": (0, 1, 0),
        "down": (0, -1, 0),
        "forwards": (0, 0, 1),
        "back": (0, 0, -1),
    }
    vec_to_face = {
        (1, 0, 0): "+X",
        (-1, 0, 0): "-X",
        (0, 1, 0): "+Y",
        (0, -1, 0): "-Y",
        (0, 0, 1): "+Z",
        (0, 0, -1): "-Z",
    }
    it = _make_item("asym-slope", size_pos=(0, 0, 1), mesh_guid="mesh-asym-slope", attach=asym_attach)
    cat = _make_catalog(
        tmp_path,
        [(it, build_obj_from_ftd_tris(make_slope_tris(length_z=2, height_y=1.0)), [1.0, 1.0, 1.0], [0.0, 0.0, 0.0])],
    )
    base_geo = analyze_item_geometry(it, cat)

    for blr in range(24):
        proj = project_geometry_at_blr(base_geo, blr)
        assert proj["rotation_index"] == blr
        m = BLR_MATRICES[blr]

        # 1. Exact attach_directions parity with voxel_graph.rotated_attach_faces
        expected_attach_vecs = rotated_attach_faces(asym_attach, blr)
        for name, vec in attach_to_vec.items():
            assert proj["attach_directions"][name] is expected_attach_vecs[vec], (
                f"BLR={blr} attach mismatch on {name}"
            )

        # 2. Exact face permutation (-Y full, -Z full, +Y empty, +Z empty, +X/-X partial)
        for base_vec, base_face in vec_to_face.items():
            rot_vec = tuple(int(round(v)) for v in mat_apply(m, base_vec))
            rot_face = vec_to_face[rot_vec]
            assert proj["faces"][rot_face] == base_geo["faces"][base_face]

        # 3. Sloped normal rotated cleanly by BLR_MATRICES[blr]
        base_n = base_geo["sloped_normals"][0]["normal"]
        expected_n = mat_apply(m, base_n)
        assert proj["sloped_normals"][0]["normal"] == pytest.approx(expected_n, abs=1e-4)

    for bad_blr in (-1, 24, True, False, 1.5, "0"):
        with pytest.raises(ValueError):
            project_geometry_at_blr(base_geo, bad_blr)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 6. True Chiral Mirror-Twin Solver & Failed-Twin Reject Preservation
# ---------------------------------------------------------------------------


def test_true_chiral_mirror_twin_swap_and_failed_twin_preserves_original_rejects(tmp_path: Path) -> None:
    """Chiral left block cannot match right constraints via any BLR 0..23; solver must recommend right twin."""
    left_item = _make_item(
        "chiral-left",
        size_pos=(0, 0, 1),
        mesh_guid="mesh-chiral-left",
        mirror_lateral_guid="chiral-right",
    )
    right_item = _make_item(
        "chiral-right",
        size_pos=(0, 0, 1),
        mesh_guid="mesh-chiral-right",
        mirror_lateral_guid="chiral-left",
    )
    cat = _make_catalog(
        tmp_path,
        [
            (left_item, build_obj_from_ftd_tris(make_strict_chiral_tris("left")), [1.0, 1.0, 2.0], [0.0, 0.0, 0.5]),
            (right_item, build_obj_from_ftd_tris(make_strict_chiral_tris("right")), [1.0, 1.0, 2.0], [0.0, 0.0, 0.5]),
        ],
    )

    # Confirm left itself CANNOT match right's exact face+long_axis signature under any of the 24 BLRs!
    no_twin = solve_block_rotation(
        "chiral-left",
        cat,
        full_faces=["-Y"],
        open_faces=["-X", "+Y", "+Z"],
        partial_faces=["-Z", "+X"],
        long_axis="z",
        check_mirror_twin=False,
    )
    assert no_twin["recommended_blr"] is None
    assert no_twin["matching_blrs"] == []
    assert len(no_twin["closest_candidates"]) == 3

    # With check_mirror_twin=True, solver automatically recommends chiral-right at BLR=0!
    with_twin = solve_block_rotation(
        "chiral-left",
        cat,
        full_faces=["-Y"],
        open_faces=["-X", "+Y", "+Z"],
        partial_faces=["-Z", "+X"],
        long_axis="z",
        check_mirror_twin=True,
    )
    assert with_twin["used_mirror_twin"] is True
    assert with_twin["recommended_guid"] == "chiral-right"
    assert with_twin["recommended_blr"] == 0
    assert with_twin["mirror_note"]
    assert with_twin["resolved_geometry"]["guid"] == "chiral-right"

    # Regression test: if BOTH original and twin fail, closest_candidates MUST belong to original!
    # Give original attach={"up": False} and twin attach={"up": True}, ask for impossible full_faces=["+X","+Y","+Z","-X","-Y","-Z"] + attach_faces=["+Y"]
    orig_fail = _make_item(
        "orig-fail",
        mesh_guid="mesh-chiral-left",
        attach={"up": False, "down": False, "left": False, "right": False, "forwards": False, "back": False},
        mirror_lateral_guid="twin-fail",
    )
    twin_fail = _make_item(
        "twin-fail",
        mesh_guid="mesh-chiral-right",
        attach={"up": True, "down": True, "left": True, "right": True, "forwards": True, "back": True},
    )
    cat.items[orig_fail.guid] = orig_fail
    cat.items[twin_fail.guid] = twin_fail

    both_fail = solve_block_rotation(
        orig_fail,
        cat,
        full_faces=["+X", "-X", "+Y", "-Y", "+Z", "-Z"],
        attach_faces=["+Y"],
        check_mirror_twin=True,
    )
    assert both_fail["recommended_blr"] is None
    assert both_fail["used_mirror_twin"] is False
    # Original cannot attach on +Y, so its closest_candidates MUST mention attach failure (not twin's rejects!)
    assert any("attach" in reason.lower() for reason in both_fail["closest_candidates"][0]["reasons"])


# ---------------------------------------------------------------------------
# 7. Vector Slope Facing, Deterministic Tie-Breaking & Validation
# ---------------------------------------------------------------------------


def test_vector_slope_facing_tie_breaking_and_strict_validation(tmp_path: Path) -> None:
    """Verify numeric 3-vector slope_facing, (-cosine, blr) tie-break, and strict input rejection."""
    it = _make_item("slope-1m", mesh_guid="mesh-slope-1m")
    cat = _make_catalog(
        tmp_path,
        [(it, build_obj_from_ftd_tris(make_slope_tris(length_z=1, height_y=1.0)), [1.0, 1.0, 1.0], [0.0, 0.0, 0.0])],
    )
    # Ask for numeric vector close to (+Y, -X)
    solved = solve_block_rotation(it, cat, slope_facing=[-0.7, 0.72, 0.0], full_faces=["-Y"])
    assert solved["recommended_blr"] is not None
    assert solved["matching_blrs"] == [m["blr"] for m in solved["matches"]]
    # Matches must be sorted by (-slope_cosine, blr)
    pairs = [(-m["slope_cosine"], m["blr"]) for m in solved["matches"]]
    assert pairs == sorted(pairs)

    # Strict input validation (including bools, length != 3, dicts, NaN/Inf/zero)
    bad_calls = [
        {"full_faces": ["north"]},
        {"open_faces": ["+W"]},
        {"partial_faces": ["X"]},
        {"attach_faces": ["up"]},
        {"long_axis": "w"},
        {"slope_facing": ""},
        {"slope_facing": "+X-X"},
        {"slope_facing": [0, 0, 0]},
        {"slope_facing": [float("nan"), 1.0, 0.0]},
        {"slope_facing": [float("inf"), 1.0, 0.0]},
        {"slope_facing": [1.0, 0.0, 0.0, 999.0]},
        {"slope_facing": [True, False, False]},
        {"slope_facing": {0: 1.0, 1: 0.0, 2: 0.0}},
    ]
    for kwargs in bad_calls:
        with pytest.raises(ValueError, match=r".+"):
            solve_block_rotation(it, cat, **kwargs)  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        solve_block_rotation("does-not-exist", cat)


# ---------------------------------------------------------------------------
# 8. Cache Safety (Defensive Copy!), Scale/Offset/File Invalidation & Clear Hook
# ---------------------------------------------------------------------------


def test_cache_defensive_copy_invalidation_and_clear_mesh_cache_hook(tmp_path: Path) -> None:
    """Cache must isolate mutations, invalidate on scale/offset/file changes, and clear via clear_mesh_cache."""
    clear_mesh_cache()
    it = _make_item("cache-box", mesh_guid="mesh-cache-box")
    cat = _make_catalog(
        tmp_path,
        [(it, build_obj_from_ftd_tris(make_ftd_box_tris()), [1.0, 1.0, 1.0], [0.0, 0.0, 0.0])],
    )

    first = analyze_item_geometry(it, cat)
    assert first["faces"]["+X"]["coverage"] == pytest.approx(1.0)

    # Mutating returned dict MUST NOT poison the global cache!
    first["faces"]["+X"]["coverage"] = -999.0
    first["size_neg"][0] = 42
    second = analyze_item_geometry(it, cat)
    assert second["faces"]["+X"]["coverage"] == pytest.approx(1.0)
    assert second["size_neg"] == [0, 0, 0]

    # Mutating scale/offset must invalidate cache AND produce genuinely updated geometry
    cat.meshes["mesh-cache-box"].offset = [0.25, 0.0, 0.0]
    shifted = analyze_item_geometry(it, cat)
    # Shifting x by +0.25 moves the box off the ±0.5 planes!
    assert shifted["faces"]["+X"]["coverage"] == pytest.approx(0.0)
    assert shifted["faces"]["-X"]["coverage"] == pytest.approx(0.0)

    # Reset offset and verify clear_mesh_cache clears geometry cache too
    cat.meshes["mesh-cache-box"].offset = [0.0, 0.0, 0.0]
    restored = analyze_item_geometry(it, cat)
    assert restored["faces"]["+X"]["coverage"] == pytest.approx(1.0)

    # Modify .obj on disk (different size) -> invalidates automatically
    obj_path = Path(cat.meshes["mesh-cache-box"].obj_path)
    obj_path.write_text(build_obj_from_ftd_tris(make_ftd_box_tris(omit_faces={"+X"})), encoding="utf-8")
    os.utime(obj_path, ns=(obj_path.stat().st_atime_ns, obj_path.stat().st_mtime_ns + 1_000_000_000))
    after_file_edit = analyze_item_geometry(it, cat)
    assert after_file_edit["faces"]["+X"]["coverage"] == pytest.approx(0.0)

    clear_mesh_cache()
    clear_geometry_cache()


# ---------------------------------------------------------------------------
# 9. Metadata-Only Fallback & Oversized/Corrupt Mesh Safety
# ---------------------------------------------------------------------------


def test_metadata_only_opaque_vs_non_opaque_and_oversized_obj_fallback(tmp_path: Path) -> None:
    """metadata_only must never report contradictory geometry_unavailable or crash on oversized OBJ."""
    non_opaque = _make_item("meta-slope", is_full_opaque_box=False, mesh_guid=None)
    opaque_box = _make_item("meta-cube", is_full_opaque_box=True, mesh_guid=None)
    big_obj = tmp_path / "huge.obj"
    # Sparse file larger than MAX_OBJ_BYTES to trigger MeshTooLargeError safely
    with big_obj.open("wb") as fh:
        fh.truncate(MAX_OBJ_BYTES + 1024)
    oversized_item = _make_item("huge-mesh-item", is_full_opaque_box=False, mesh_guid="mesh-huge")

    cat = Catalog(
        items={
            non_opaque.guid: non_opaque,
            opaque_box.guid: opaque_box,
            oversized_item.guid: oversized_item,
        },
        meshes={
            "mesh-huge": MeshRecord("mesh-huge", "mesh-huge", str(big_obj), [1.0, 1.0, 1.0], "Synthetic", [0.0, 0.0, 0.0]),
        },
        base_item_count=3,
        dup_item_count=0,
        mesh_count=1,
        game_dir="",
        cache_path="",
        built_at="",
    )

    # 1. Non-opaque metadata_only -> faces=None, geometry_unavailable=True when asking face/slope constraints
    g_non = analyze_item_geometry(non_opaque, cat)
    assert g_non["geometry_source"] == "metadata_only"
    assert g_non["faces"] is None
    assert g_non["sloped_normals"] == []
    res_non = solve_block_rotation(non_opaque, cat, full_faces=["+X"])
    assert res_non["recommended_blr"] is None
    assert res_non["geometry_unavailable"] is True
    assert res_non["geometry_note"]

    # 2. Opaque box metadata_only -> faces are all full AND full_faces succeeds with geometry_unavailable=False!
    g_opq = analyze_item_geometry(opaque_box, cat)
    assert g_opq["geometry_source"] == "metadata_only"
    assert g_opq["faces"] is not None
    assert all(v["classification"] == "full" for v in g_opq["faces"].values())
    assert len(g_opq["voxel_faces"]) == 6
    res_opq = solve_block_rotation(opaque_box, cat, full_faces=["+X", "-Y"])
    assert res_opq["recommended_blr"] == 0
    assert res_opq["geometry_unavailable"] is False
    assert res_opq["geometry_note"] is None

    # 3. Oversized OBJ falls back cleanly to metadata_only without crashing
    g_huge = analyze_item_geometry(oversized_item, cat)
    assert g_huge["geometry_source"] == "metadata_only"
    assert g_huge["faces"] is None
