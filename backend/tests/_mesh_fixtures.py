"""Shared pure-Python FtD-space -> Three.js .obj synthetic mesh fixtures for D19 tests."""

from __future__ import annotations

from typing import Sequence


def build_obj_from_ftd_tris(
    ftd_tris: Sequence[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]],
) -> str:
    """Serialize FtD-local triangles (with FtD outward normal = (p1-p0)x(p2-p0)) to Three.js .obj."""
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
    """Build a closed FtD slope of length `length_z` (z in [-0.5, length_z-0.5]), height `height_y`."""
    x0, x1 = -0.5, 0.5
    y0, y1 = -0.5, -0.5 + height_y
    z0, z1 = -0.5, length_z - 0.5
    return [
        ((x0, y0, z1), (x0, y0, z0), (x1, y0, z0)),
        ((x0, y0, z1), (x1, y0, z0), (x1, y0, z1)),
        ((x1, y0, z0), (x0, y0, z0), (x0, y1, z0)),
        ((x1, y0, z0), (x0, y1, z0), (x1, y1, z0)),
        ((x1, y0, z0), (x1, y1, z0), (x1, y0, z1)),
        ((x0, y0, z1), (x0, y1, z0), (x0, y0, z0)),
        ((x0, y1, z0), (x0, y0, z1), (x1, y0, z1)),
        ((x0, y1, z0), (x1, y0, z1), (x1, y1, z0)),
    ]


def make_triangle_corner_tris() -> list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]]:
    """Closed 1m FtD tetrahedron corner with sloped face outward normal norm(+1, +1, +1)."""
    o = (-0.5, -0.5, -0.5)
    px = (0.5, -0.5, -0.5)
    py = (-0.5, 0.5, -0.5)
    pz = (-0.5, -0.5, 0.5)
    return [
        (o, px, pz),
        (o, pz, py),
        (o, py, px),
        (px, py, pz),
    ]


def make_strict_chiral_tris(handedness: str) -> list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]]:
    """Closed chiral polyhedron whose left and right forms cannot map onto each other via BLR 0..23."""
    a = (-0.5, -0.5, -0.5)
    b = (0.5, -0.5, -0.5)
    c_top = (0.0, 0.5, -0.5)
    d = (-0.5, 0.5, -0.5)
    e = (-0.5, -0.5, 0.5)
    f = (0.5, -0.5, 0.5)
    left_tris = [
        (e, a, b), (e, b, f),
        (b, a, d), (b, d, c_top),
        (e, d, a),
        (b, c_top, f),
        (d, e, f), (d, f, c_top),
    ]
    if handedness == "left":
        return left_tris
    if handedness == "right":
        return [
            ((-p0[0], p0[1], p0[2]), (-p2[0], p2[1], p2[2]), (-p1[0], p1[1], p1[2]))
            for p0, p1, p2 in left_tris
        ]
    raise ValueError(handedness)
