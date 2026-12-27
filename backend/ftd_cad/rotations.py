"""FtD 24-state discrete block rotation (BLR) math and quaternion utilities.

All math stays in native From The Depths (Unity left-handed) coordinates:
  +X = Right (Starboard)
  +Y = Up
  +Z = Forward (Bow)

Each 3x3 integer matrix in `BLR_MATRICES` was empirically verified against real
multi-voxel blueprints (0 overlaps across 154,389 placed blocks across all 24 states).
"""

from __future__ import annotations

import math
from typing import Sequence

Vec3 = tuple[float, float, float]
Quat = tuple[float, float, float, float]  # (qx, qy, qz, qw)
Mat3 = tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]]


def _from_basis(
    right: tuple[int, int, int],
    up: tuple[int, int, int],
    forward: tuple[int, int, int],
) -> Mat3:
    """Build a row-major 3x3 rotation matrix from rotated (+X, +Y, +Z) basis vectors."""
    return (
        (right[0], up[0], forward[0]),
        (right[1], up[1], forward[1]),
        (right[2], up[2], forward[2]),
    )


# Exact FtD BLR 0..23 mapping: (R @ +X, R @ +Y, R @ +Z)
BLR_MATRICES: tuple[Mat3, ...] = (
    # 0..3: Up = +Y, Forward cycles around +Y
    _from_basis((1, 0, 0), (0, 1, 0), (0, 0, 1)),    # 0
    _from_basis((0, 0, -1), (0, 1, 0), (1, 0, 0)),   # 1
    _from_basis((-1, 0, 0), (0, 1, 0), (0, 0, -1)),  # 2
    _from_basis((0, 0, 1), (0, 1, 0), (-1, 0, 0)),   # 3
    # 4..7: Forward = -Y, Up cycles in XZ
    _from_basis((1, 0, 0), (0, 0, 1), (0, -1, 0)),   # 4
    _from_basis((0, 0, -1), (1, 0, 0), (0, -1, 0)),  # 5
    _from_basis((-1, 0, 0), (0, 0, -1), (0, -1, 0)), # 6
    _from_basis((0, 0, 1), (-1, 0, 0), (0, -1, 0)),  # 7
    # 8..11: Forward = +Y, Up cycles in XZ
    _from_basis((-1, 0, 0), (0, 0, 1), (0, 1, 0)),   # 8
    _from_basis((0, 0, 1), (1, 0, 0), (0, 1, 0)),    # 9
    _from_basis((1, 0, 0), (0, 0, -1), (0, 1, 0)),   # 10
    _from_basis((0, 0, -1), (-1, 0, 0), (0, 1, 0)),  # 11
    # 12..15: Up = -Y, Forward cycles in XZ
    _from_basis((-1, 0, 0), (0, -1, 0), (0, 0, 1)),  # 12
    _from_basis((0, 0, 1), (0, -1, 0), (1, 0, 0)),   # 13
    _from_basis((1, 0, 0), (0, -1, 0), (0, 0, -1)),  # 14
    _from_basis((0, 0, -1), (0, -1, 0), (-1, 0, 0)), # 15
    # 16..19: Up in {+X, -X}, Forward in {+Z, -Z}
    _from_basis((0, -1, 0), (1, 0, 0), (0, 0, 1)),   # 16
    _from_basis((0, 1, 0), (1, 0, 0), (0, 0, -1)),   # 17
    _from_basis((0, 1, 0), (-1, 0, 0), (0, 0, 1)),   # 18
    _from_basis((0, -1, 0), (-1, 0, 0), (0, 0, -1)), # 19
    # 20..23: Up in {+Z, -Z}, Forward in {+X, -X}
    _from_basis((0, 1, 0), (0, 0, 1), (1, 0, 0)),    # 20
    _from_basis((0, -1, 0), (0, 0, 1), (-1, 0, 0)),  # 21
    _from_basis((0, -1, 0), (0, 0, -1), (1, 0, 0)),  # 22
    _from_basis((0, 1, 0), (0, 0, -1), (-1, 0, 0)),  # 23
)


def mat_det(m: Sequence[Sequence[float]]) -> float:
    return (
        m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
        - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
        + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0])
    )


def mat_is_orthogonal(m: Sequence[Sequence[float]], tol: float = 1e-6) -> bool:
    for i in range(3):
        for j in range(3):
            dot = m[i][0] * m[j][0] + m[i][1] * m[j][1] + m[i][2] * m[j][2]
            expected = 1.0 if i == j else 0.0
            if abs(dot - expected) > tol:
                return False
    return True


def mat_apply(m: Sequence[Sequence[float]], v: Sequence[float]) -> Vec3:
    return (
        m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
        m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
        m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2],
    )


def quat_normalize(q: Sequence[float]) -> Quat:
    x, y, z, w = float(q[0]), float(q[1]), float(q[2]), float(q[3])
    norm = math.sqrt(x * x + y * y + z * z + w * w)
    if norm <= 1e-12:
        return (0.0, 0.0, 0.0, 1.0)
    inv = 1.0 / norm
    qx, qy, qz, qw = x * inv, y * inv, z * inv, w * inv
    # Canonicalize sign so qw >= 0 (or first non-zero component positive)
    if qw < -1e-12 or (abs(qw) <= 1e-12 and (qx < -1e-12 or (abs(qx) <= 1e-12 and (qy < -1e-12 or (abs(qy) <= 1e-12 and qz < 0.0))))):
        return (-qx, -qy, -qz, -qw)
    return (qx, qy, qz, qw)


def quat_from_matrix(m: Sequence[Sequence[float]]) -> Quat:
    """Convert a proper 3x3 rotation matrix to unit quaternion `(qx, qy, qz, qw)`."""
    m00, m01, m02 = float(m[0][0]), float(m[0][1]), float(m[0][2])
    m10, m11, m12 = float(m[1][0]), float(m[1][1]), float(m[1][2])
    m20, m21, m22 = float(m[2][0]), float(m[2][1]), float(m[2][2])
    trace = m00 + m11 + m22

    if trace > 0.0:
        s = math.sqrt(trace + 1.0) * 2.0
        w = 0.25 * s
        x = (m21 - m12) / s
        y = (m02 - m20) / s
        z = (m10 - m01) / s
    elif m00 > m11 and m00 > m22:
        s = math.sqrt(1.0 + m00 - m11 - m22) * 2.0
        w = (m21 - m12) / s
        x = 0.25 * s
        y = (m01 + m10) / s
        z = (m02 + m20) / s
    elif m11 > m22:
        s = math.sqrt(1.0 + m11 - m00 - m22) * 2.0
        w = (m02 - m20) / s
        x = (m01 + m10) / s
        y = 0.25 * s
        z = (m12 + m21) / s
    else:
        s = math.sqrt(1.0 + m22 - m00 - m11) * 2.0
        w = (m10 - m01) / s
        x = (m02 + m20) / s
        y = (m12 + m21) / s
        z = 0.25 * s
    return quat_normalize((x, y, z, w))


def quat_to_matrix(q: Sequence[float]) -> tuple[Vec3, Vec3, Vec3]:
    """Convert unit quaternion `(qx, qy, qz, qw)` to a 3x3 rotation matrix."""
    x, y, z, w = quat_normalize(q)
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz = x * y, x * z, y * z
    xw, yw, zw = x * w, y * w, z * w
    return (
        (1.0 - 2.0 * (yy + zz), 2.0 * (xy - zw), 2.0 * (xz + yw)),
        (2.0 * (xy + zw), 1.0 - 2.0 * (xx + zz), 2.0 * (yz - xw)),
        (2.0 * (xz - yw), 2.0 * (yz + xw), 1.0 - 2.0 * (xx + yy)),
    )


def quat_mul(a: Sequence[float], b: Sequence[float]) -> Quat:
    """Hamilton product `a * b` for quaternions `(qx, qy, qz, qw)`."""
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return quat_normalize(
        (
            aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
            aw * bw - ax * bx - ay * by - az * bz,
        )
    )


def quat_rotate(q: Sequence[float], v: Sequence[float]) -> Vec3:
    """Rotate 3D vector `v` by unit quaternion `q = (qx, qy, qz, qw)`."""
    qx, qy, qz, qw = q
    vx, vy, vz = v
    # t = 2 * cross(q_xyz, v)
    tx = 2.0 * (qy * vz - qz * vy)
    ty = 2.0 * (qz * vx - qx * vz)
    tz = 2.0 * (qx * vy - qy * vx)
    # v' = v + qw * t + cross(q_xyz, t)
    return (
        vx + qw * tx + (qy * tz - qz * ty),
        vy + qw * ty + (qz * tx - qx * tz),
        vz + qw * tz + (qx * ty - qy * tx),
    )


def combine_transform(
    parent_pos: Sequence[float],
    parent_rot: Sequence[float],
    local_pos: Sequence[float],
    local_rot: Sequence[float],
) -> tuple[Vec3, Quat]:
    """Compose parent world transform with child local transform."""
    rotated = quat_rotate(parent_rot, local_pos)
    world_pos = (
        parent_pos[0] + rotated[0],
        parent_pos[1] + rotated[1],
        parent_pos[2] + rotated[2],
    )
    world_rot = quat_mul(parent_rot, local_rot)
    return world_pos, world_rot


BLR_QUATERNIONS: tuple[Quat, ...] = tuple(quat_from_matrix(m) for m in BLR_MATRICES)
_BLR_MAT_TO_INDEX: dict[Mat3, int] = {m: idx for idx, m in enumerate(BLR_MATRICES)}


def _mat_mul_int(a: Mat3, b: Mat3) -> Mat3:
    return (
        (
            a[0][0] * b[0][0] + a[0][1] * b[1][0] + a[0][2] * b[2][0],
            a[0][0] * b[0][1] + a[0][1] * b[1][1] + a[0][2] * b[2][1],
            a[0][0] * b[0][2] + a[0][1] * b[1][2] + a[0][2] * b[2][2],
        ),
        (
            a[1][0] * b[0][0] + a[1][1] * b[1][0] + a[1][2] * b[2][0],
            a[1][0] * b[0][1] + a[1][1] * b[1][1] + a[1][2] * b[2][1],
            a[1][0] * b[0][2] + a[1][1] * b[1][2] + a[1][2] * b[2][2],
        ),
        (
            a[2][0] * b[0][0] + a[2][1] * b[1][0] + a[2][2] * b[2][0],
            a[2][0] * b[0][1] + a[2][1] * b[1][1] + a[2][2] * b[2][1],
            a[2][0] * b[0][2] + a[2][1] * b[1][2] + a[2][2] * b[2][2],
        ),
    )


_REFLECTION_MATS: dict[str, Mat3] = {
    "x": ((-1, 0, 0), (0, 1, 0), (0, 0, 1)),
    "y": ((1, 0, 0), (0, -1, 0), (0, 0, 1)),
    "z": ((1, 0, 0), (0, 1, 0), (0, 0, -1)),
}

_ROT90_MATS: dict[str, Mat3] = {
    # +90 deg around +X (Y -> Z, Z -> -Y in left-handed Unity space)
    "x": ((1, 0, 0), (0, 0, -1), (0, 1, 0)),
    # +90 deg around +Y (Z -> X, X -> -Z; matches BLR 0 -> 1 -> 2 -> 3)
    "y": ((0, 0, 1), (0, 1, 0), (-1, 0, 0)),
    # +90 deg around +Z (X -> Y, Y -> -X)
    "z": ((0, -1, 0), (1, 0, 0), (0, 0, 1)),
}

_MIRROR_TABLES: dict[tuple[str, str], tuple[int, ...]] = {
    (w_ax, l_ax): tuple(
        _BLR_MAT_TO_INDEX[_mat_mul_int(_REFLECTION_MATS[w_ax], _mat_mul_int(m, _REFLECTION_MATS[l_ax]))]
        for m in BLR_MATRICES
    )
    for w_ax in ("x", "y", "z")
    for l_ax in ("x", "y", "z")
}


def mirror_blr(blr: int, world_axis: str, local_mirror_axis: str = "x") -> int:
    """Return the exact BLR index (`0..23`) of `M_world @ R(blr) @ M_local`."""
    idx = blr if 0 <= blr < 24 else 0
    w_ax = world_axis.lower() if isinstance(world_axis, str) else "x"
    l_ax = local_mirror_axis.lower() if isinstance(local_mirror_axis, str) else "x"
    table = _MIRROR_TABLES.get((w_ax, l_ax))
    if table is None:
        raise ValueError(f"Invalid mirror axes: world={world_axis!r}, local={local_mirror_axis!r}")
    return table[idx]


def rotate_blr_90(blr: int, axis: str, steps: int = 1) -> int:
    """Rotate BLR index (`0..23`) by `steps * 90` degrees around world `axis` (`x`, `y`, `z`)."""
    ax = axis.lower() if isinstance(axis, str) else "y"
    step_mat = _ROT90_MATS.get(ax)
    if step_mat is None:
        raise ValueError(f"Invalid rotation axis: {axis!r}")
    cur = blr_matrix(blr)
    count = int(steps) % 4
    for _ in range(count):
        cur = _mat_mul_int(step_mat, cur)
    return _BLR_MAT_TO_INDEX[cur]


def blr_matrix(blr: int) -> Mat3:
    """Return the 3x3 integer rotation matrix for FtD BLR index `0..23`."""
    if 0 <= blr < 24:
        return BLR_MATRICES[blr]
    return BLR_MATRICES[0]


def blr_quaternion(blr: int) -> Quat:
    """Return the unit quaternion `(qx, qy, qz, qw)` for FtD BLR index `0..23`."""
    if 0 <= blr < 24:
        return BLR_QUATERNIONS[blr]
    return BLR_QUATERNIONS[0]


def _finite_vec3(values: tuple[float, float, float], default: Vec3) -> Vec3:
    x, y, z = values
    if math.isfinite(x) and math.isfinite(y) and math.isfinite(z):
        return values
    return default


def _finite_quat(values: tuple[float, float, float, float], default: Quat) -> Quat:
    x, y, z, w = values
    if math.isfinite(x) and math.isfinite(y) and math.isfinite(z) and math.isfinite(w):
        return quat_normalize(values)
    return default


def parse_vec3(raw: str | Sequence[float] | dict[str, float] | None, default: Vec3 = (0.0, 0.0, 0.0)) -> Vec3:
    """Parse an FtD `"x,y,z"` string, sequence, or `{x, y, z}` dict into a finite float 3-tuple."""
    if raw is None:
        return default
    if isinstance(raw, str):
        parts = raw.split(",")
        if len(parts) != 3:
            return default
        try:
            return _finite_vec3((float(parts[0]), float(parts[1]), float(parts[2])), default)
        except ValueError:
            return default
    if isinstance(raw, dict):
        try:
            return _finite_vec3(
                (float(raw.get("x", 0.0)), float(raw.get("y", 0.0)), float(raw.get("z", 0.0))),
                default,
            )
        except (TypeError, ValueError):
            return default
    if len(raw) >= 3:
        try:
            return _finite_vec3((float(raw[0]), float(raw[1]), float(raw[2])), default)
        except (TypeError, ValueError):
            return default
    return default


def parse_quat(
    raw: str | Sequence[float] | dict[str, float] | None,
    default: Quat = (0.0, 0.0, 0.0, 1.0),
) -> Quat:
    """Parse an FtD `"x,y,z,w"` string, sequence, or `{x, y, z, w}` dict into a finite unit quaternion."""
    if raw is None:
        return default
    if isinstance(raw, str):
        parts = raw.split(",")
        if len(parts) != 4:
            return default
        try:
            return _finite_quat((float(parts[0]), float(parts[1]), float(parts[2]), float(parts[3])), default)
        except ValueError:
            return default
    if isinstance(raw, dict):
        try:
            return _finite_quat(
                (
                    float(raw.get("x", 0.0)),
                    float(raw.get("y", 0.0)),
                    float(raw.get("z", 0.0)),
                    float(raw.get("w", 1.0)),
                ),
                default,
            )
        except (TypeError, ValueError):
            return default
    if len(raw) >= 4:
        try:
            return _finite_quat((float(raw[0]), float(raw[1]), float(raw[2]), float(raw[3])), default)
        except (TypeError, ValueError):
            return default
    return default
