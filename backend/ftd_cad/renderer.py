"""Headless Pillow PNG renderer for FtD CAD 2D slices and multi-view orthographic/isometric blueprints."""

from __future__ import annotations

import io
import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from .blueprint import BlockRecord, ConstructBlockList, IDENTITY_POS, IDENTITY_ROT, LoadedBlueprint
from .diff import (
    DIFF_COLORS,
    LoadedDiff,
    STATUS_ADDED,
    STATUS_MODIFIED,
    STATUS_REMOVED,
    STATUS_UNCHANGED,
)
from .linter import (
    LoadedLint,
    SEVERITY_COLORS,
    SEVERITY_CRITICAL,
    SEVERITY_INFO,
    SEVERITY_OK,
    SEVERITY_WARNING,
)
from .rotations import BLR_MATRICES, Quat, Vec3, quat_rotate
from .voxel_graph import block_local_voxels, get_construct_world_transforms

MIN_IMAGE_DIM = 128
MAX_IMAGE_DIM = 2048
DEFAULT_SLICE_WIDTH = 960
DEFAULT_SLICE_HEIGHT = 720
DEFAULT_VIEWS_WIDTH = 1280
DEFAULT_VIEWS_HEIGHT = 960

VALID_OVERLAYS: tuple[str, ...] = ("paint", "armour", "category", "diff", "lint")
VALID_VIEW_MODES: tuple[str, ...] = ("4view", "top", "side", "front", "iso")
VALID_AXES: tuple[str, ...] = ("x", "y", "z")

# Theme palette (dark CAD aesthetic)
_BG_COLOR = (13, 17, 23)        # #0d1117
_HEADER_BG = (22, 27, 34)       # #161b22
_PANEL_BG = (15, 20, 28)        # #0f141c
_BORDER_COLOR = (48, 54, 61)    # #30363d
_GRID_MINOR = (26, 34, 46)
_GRID_MAJOR = (40, 52, 68)
_TEXT_PRIMARY = (230, 237, 243)
_TEXT_SECONDARY = (139, 148, 158)
_TEXT_ACCENT = (88, 166, 255)
_COM_COLOR = (56, 232, 255)

# Muted ghosted background color for unchanged diff / healthy lint blocks
_GHOST_RGB = (52, 62, 76)

# Isometric projection constants (3/4 Bow-Starboard-Above vantage)
_ISO_COS30 = 0.8660254037844386
_ISO_SIN30 = 0.5
_ISO_TOP_SHADE = 1.0
_ISO_RIGHT_SHADE = 0.82
_ISO_LEFT_SHADE = 0.65
_ISO_MAX_SURFACE_CELLS = 10_000

# Legend swatches matching blueprint.armour_color_for bands
_ARMOUR_LEGEND: tuple[tuple[tuple[int, int, int], str], ...] = (
    ((71, 82, 97), "0 Non-Armour"),
    ((194, 148, 92), "1-8 Wood"),
    ((214, 184, 87), "9-24 Stone"),
    ((112, 199, 219), "25-36 Alloy"),
    ((71, 138, 224), "37-48 Metal"),
    ((219, 66, 112), "49-60 Heavy"),
    ((179, 77, 245), "60+ Ultra"),
)


def _rgb_float_to_u8(r: float, g: float, b: float) -> tuple[int, int, int]:
    return (
        max(0, min(255, int(round(r * 255.0)))),
        max(0, min(255, int(round(g * 255.0)))),
        max(0, min(255, int(round(b * 255.0)))),
    )


def _pack_rgb(rgb: tuple[int, int, int]) -> int:
    return (rgb[0] << 16) | (rgb[1] << 8) | rgb[2]


_DIFF_U8: dict[int, tuple[int, int, int]] = {
    STATUS_UNCHANGED: _GHOST_RGB,
    STATUS_ADDED: _rgb_float_to_u8(*DIFF_COLORS[STATUS_ADDED]),
    STATUS_REMOVED: _rgb_float_to_u8(*DIFF_COLORS[STATUS_REMOVED]),
    STATUS_MODIFIED: _rgb_float_to_u8(*DIFF_COLORS[STATUS_MODIFIED]),
}
_DIFF_PACKED: tuple[int, int, int, int] = (
    _pack_rgb(_DIFF_U8[STATUS_UNCHANGED]),
    _pack_rgb(_DIFF_U8[STATUS_ADDED]),
    _pack_rgb(_DIFF_U8[STATUS_REMOVED]),
    _pack_rgb(_DIFF_U8[STATUS_MODIFIED]),
)

_LINT_U8: dict[int, tuple[int, int, int]] = {
    SEVERITY_OK: _GHOST_RGB,
    SEVERITY_INFO: _rgb_float_to_u8(*SEVERITY_COLORS[SEVERITY_INFO]),
    SEVERITY_WARNING: _rgb_float_to_u8(*SEVERITY_COLORS[SEVERITY_WARNING]),
    SEVERITY_CRITICAL: _rgb_float_to_u8(*SEVERITY_COLORS[SEVERITY_CRITICAL]),
}
_LINT_PACKED: tuple[int, int, int, int] = (
    _pack_rgb(_LINT_U8[SEVERITY_OK]),
    _pack_rgb(_LINT_U8[SEVERITY_INFO]),
    _pack_rgb(_LINT_U8[SEVERITY_WARNING]),
    _pack_rgb(_LINT_U8[SEVERITY_CRITICAL]),
)


@lru_cache(maxsize=32)
def _get_font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    clamped = max(8, min(36, int(size)))
    try:
        return ImageFont.load_default(size=clamped)
    except TypeError:
        return ImageFont.load_default()


def _text_size(draw: ImageDraw.ImageDraw, text: str, font: Any) -> tuple[int, int]:
    bbox = draw.textbbox((0, 0), text, font=font)
    return int(bbox[2] - bbox[0]), int(bbox[3] - bbox[1])


def _validate_dims(width: int, height: int) -> tuple[int, int]:
    if isinstance(width, bool) or not isinstance(width, int):
        raise ValueError(f"width must be an integer between {MIN_IMAGE_DIM} and {MAX_IMAGE_DIM}")
    if isinstance(height, bool) or not isinstance(height, int):
        raise ValueError(f"height must be an integer between {MIN_IMAGE_DIM} and {MAX_IMAGE_DIM}")
    if not (MIN_IMAGE_DIM <= width <= MAX_IMAGE_DIM):
        raise ValueError(f"width must be in [{MIN_IMAGE_DIM}, {MAX_IMAGE_DIM}], got {width}")
    if not (MIN_IMAGE_DIM <= height <= MAX_IMAGE_DIM):
        raise ValueError(f"height must be in [{MIN_IMAGE_DIM}, {MAX_IMAGE_DIM}], got {height}")
    return width, height


_AABB_EPS = 1e-6
MAX_ABS_COORD = 10_000_000


def _validate_overlay(
    overlay: str,
    loaded: LoadedBlueprint,
    loaded_diff: LoadedDiff | None,
    loaded_lint: LoadedLint | None,
) -> str:
    norm = str(overlay).strip().lower() if isinstance(overlay, str) else ""
    if norm not in VALID_OVERLAYS:
        raise ValueError(f"Invalid overlay {overlay!r}; expected one of {VALID_OVERLAYS}")
    if norm == "diff":
        if loaded_diff is None:
            raise ValueError("overlay='diff' requires loaded_diff")
        diff_base_id = (loaded_diff.scene.get("base") or {}).get("blueprint_id")
        diff_target_id = (loaded_diff.scene.get("target") or {}).get("blueprint_id")
        if loaded.blueprint_id not in (diff_base_id, diff_target_id):
            raise ValueError(
                f"loaded_diff ({loaded_diff.diff_id}) does not match blueprint {loaded.blueprint_id}; "
                "recompute diff for the current blueprint revision."
            )
    if norm == "lint":
        if loaded_lint is None:
            raise ValueError("overlay='lint' requires loaded_lint")
        lint_bp_id = loaded_lint.scene.get("blueprint_id")
        if lint_bp_id != loaded.blueprint_id:
            raise ValueError(
                f"loaded_lint ({loaded_lint.lint_id}) belongs to blueprint {lint_bp_id}, not {loaded.blueprint_id}; "
                "recompute lint for the current blueprint revision."
            )
        bp_count = int((loaded.scene.get("instances") or {}).get("count", 0))
        if len(loaded_lint.lint_severities) != bp_count:
            raise ValueError(
                f"loaded_lint instance count ({len(loaded_lint.lint_severities)}) "
                f"does not match loaded blueprint ({bp_count})"
            )
    return norm


def _validate_construct_index(
    construct_index: int | None,
    loaded: LoadedBlueprint,
    overlay: str,
    loaded_diff: LoadedDiff | None,
) -> int | None:
    if construct_index is None:
        return None
    if isinstance(construct_index, bool) or not isinstance(construct_index, int):
        raise ValueError("construct_index must be an integer or None")
    num_constructs = len(loaded.construct_blocks)
    if construct_index < 0 or construct_index >= num_constructs:
        raise IndexError(f"construct_index {construct_index} out of range (0..{max(0, num_constructs - 1)})")
    return construct_index


def _resolve_allowed_diff_constructs(
    loaded: LoadedBlueprint,
    loaded_diff: LoadedDiff,
    construct_index: int | None,
) -> set[int] | None:
    if construct_index is None:
        return None
    diff_scene = loaded_diff.scene
    base_id = (diff_scene.get("base") or {}).get("blueprint_id")
    target_id = (diff_scene.get("target") or {}).get("blueprint_id")
    match_base = loaded.blueprint_id == base_id and loaded.blueprint_id != target_id
    allowed: set[int] = set()
    for cd in (diff_scene.get("summary") or {}).get("construct_diffs") or []:
        key = "construct_index_a" if match_base else "construct_index_b"
        if cd.get(key) == construct_index:
            allowed.add(int(cd["diff_construct_index"]))
    return allowed


def _encode_png(image: Image.Image) -> bytes:
    buf = io.BytesIO()
    image.save(buf, format="PNG", compress_level=1)
    return buf.getvalue()


def _is_dict_decoration(block_dict: dict[str, Any] | None) -> bool:
    if not block_dict:
        return False
    roles = block_dict.get("roles") or ()
    if "decoration" in roles:
        return True
    dname = str(block_dict.get("display_name") or "").lower()
    rname = str(block_dict.get("raw_name") or "").lower()
    return "mimic" in dname or "mimic" in rname


def _is_record_decoration(block: BlockRecord) -> bool:
    if "decoration" in block.roles:
        return True
    return "mimic" in block.display_name.lower() or "mimic" in block.raw_name.lower()


def _nice_tick_step(span: float, max_ticks: int) -> int:
    if span <= 0 or max_ticks <= 1:
        return 1
    raw = span / float(max_ticks)
    if raw <= 1.0:
        return 1
    exp = 10 ** int(math.floor(math.log10(raw)))
    for mult in (1, 2, 5, 10):
        step = int(mult * exp)
        if step >= raw:
            return max(1, step)
    return max(1, int(math.ceil(raw)))


def _quat_half_extents(
    ex: float,
    ey: float,
    ez: float,
    qx: float,
    qy: float,
    qz: float,
    qw: float,
) -> tuple[float, float, float]:
    if ex == 1.0 and ey == 1.0 and ez == 1.0:
        return (0.5, 0.5, 0.5)
    hx, hy, hz = ex * 0.5, ey * 0.5, ez * 0.5
    xx, yy, zz = qx * qx, qy * qy, qz * qz
    xy, xz, yz = qx * qy, qx * qz, qy * qz
    xw, yw, zw = qx * qw, qy * qw, qz * qw
    ax = abs(1.0 - 2.0 * (yy + zz)) * hx + abs(2.0 * (xy - zw)) * hy + abs(2.0 * (xz + yw)) * hz
    ay = abs(2.0 * (xy + zw)) * hx + abs(1.0 - 2.0 * (xx + zz)) * hy + abs(2.0 * (yz - xw)) * hz
    az = abs(2.0 * (xz - yw)) * hx + abs(2.0 * (yz + xw)) * hy + abs(1.0 - 2.0 * (xx + yy)) * hz
    return (ax, ay, az)


@dataclass(slots=True)
class _ViewSceneData:
    """Compact Structure-of-Arrays block table with precomputed integer voxel AABBs."""

    count: int
    total_considered: int
    ix0: list[int]
    ix1: list[int]
    iy0: list[int]
    iy1: list[int]
    iz0: list[int]
    iz1: list[int]
    rgb: list[int]        # packed 0xRRGGBB
    prio: list[int]       # 0 = normal/ghosted, 1+ = highlighted
    hkind: list[int]      # 0 = none, 1 = added/info, 2 = warning/modified, 3 = critical/removed
    min_x: int
    max_x: int
    min_y: int
    max_y: int
    min_z: int
    max_z: int
    est_voxels: int
    has_highlight: bool


def _extract_view_scene(
    loaded: LoadedBlueprint,
    *,
    overlay: str,
    loaded_diff: LoadedDiff | None,
    loaded_lint: LoadedLint | None,
    construct_index: int | None,
    include_decorations: bool,
) -> _ViewSceneData:
    """Extract visible surface (plus all flagged/changed) blocks into fast SoA integer AABBs."""
    ix0_arr: list[int] = []
    ix1_arr: list[int] = []
    iy0_arr: list[int] = []
    iy1_arr: list[int] = []
    iz0_arr: list[int] = []
    iz1_arr: list[int] = []
    rgb_arr: list[int] = []
    prio_arr: list[int] = []
    hkind_arr: list[int] = []

    a_ix0 = ix0_arr.append
    a_ix1 = ix1_arr.append
    a_iy0 = iy0_arr.append
    a_iy1 = iy1_arr.append
    a_iz0 = iz0_arr.append
    a_iz1 = iz1_arr.append
    a_rgb = rgb_arr.append
    a_prio = prio_arr.append
    a_hkind = hkind_arr.append

    min_x = 10**9
    max_x = -(10**9)
    min_y = 10**9
    max_y = -(10**9)
    min_z = 10**9
    max_z = -(10**9)
    est_voxels = 0
    has_highlight = False
    total_considered = 0
    floor = math.floor
    ceil = math.ceil
    isfinite = math.isfinite

    if overlay == "diff":
        assert loaded_diff is not None
        inst = loaded_diff.scene.get("instances") or {}
        count = int(inst.get("count", 0))
        if count == 0:
            return _ViewSceneData(0, 0, ix0_arr, ix1_arr, iy0_arr, iy1_arr, iz0_arr, iz1_arr, rgb_arr, prio_arr, hkind_arr, 0, 0, 0, 0, 0, 0, 0, False)

        centers = inst["centers"]
        extents = inst["extents"]
        quats = inst["quaternions"]
        statuses = inst["diff_statuses"]
        c_indices = inst["construct_indices"]
        details = loaded_diff.block_details

        target_occ_map: dict[tuple[int, int], int] | None = None
        if count > 20_000 and loaded.blueprint_id == loaded_diff.scene.get("target", {}).get("blueprint_id"):
            bp_inst = loaded.scene.get("instances") or {}
            bp_occ = bp_inst.get("occluded_flags") or []
            bp_c = bp_inst.get("construct_indices") or []
            bp_b = bp_inst.get("block_indices") or []
            if len(bp_occ) == len(bp_c) == len(bp_b):
                target_occ_map = {(bp_c[k], bp_b[k]): 1 for k in range(len(bp_occ)) if bp_occ[k] == 1}

        allowed_diff_c = _resolve_allowed_diff_constructs(loaded, loaded_diff, construct_index)
        diff_packed = _DIFF_PACKED
        for i in range(count):
            if allowed_diff_c is not None and c_indices[i] not in allowed_diff_c:
                continue
            detail = details[i]
            if not include_decorations:
                ref_block = detail.target_block if detail.target_block is not None else detail.base_block
                if _is_dict_decoration(ref_block):
                    continue
            total_considered += 1
            st = statuses[i]
            if st == STATUS_UNCHANGED and target_occ_map is not None and detail.target_block is not None:
                tb = detail.target_block
                if (tb["construct_index"], tb["block_index"]) in target_occ_map:
                    continue

            i3 = i * 3
            cx = centers[i3]
            cy = centers[i3 + 1]
            cz = centers[i3 + 2]
            if not (isfinite(cx) and isfinite(cy) and isfinite(cz)):
                continue
            ex = extents[i3]
            ey = extents[i3 + 1]
            ez = extents[i3 + 2]
            if ex == 1.0 and ey == 1.0 and ez == 1.0:
                x0 = x1 = floor(cx + 0.5)
                y0 = y1 = floor(cy + 0.5)
                z0 = z1 = floor(cz + 0.5)
                est_voxels += 1
            else:
                i4 = i * 4
                hx, hy, hz = _quat_half_extents(ex, ey, ez, quats[i4], quats[i4 + 1], quats[i4 + 2], quats[i4 + 3])
                x0 = floor(cx - hx + 0.5 + _AABB_EPS)
                x1 = ceil(cx + hx - 0.5 - _AABB_EPS)
                y0 = floor(cy - hy + 0.5 + _AABB_EPS)
                y1 = ceil(cy + hy - 0.5 - _AABB_EPS)
                z0 = floor(cz - hz + 0.5 + _AABB_EPS)
                z1 = ceil(cz + hz - 0.5 - _AABB_EPS)
                if x1 < x0:
                    x1 = x0
                if y1 < y0:
                    y1 = y0
                if z1 < z0:
                    z1 = z0
                est_voxels += (x1 - x0 + 1) * (y1 - y0 + 1) * (z1 - z0 + 1)

            if x0 < min_x:
                min_x = x0
            if x1 > max_x:
                max_x = x1
            if y0 < min_y:
                min_y = y0
            if y1 > max_y:
                max_y = y1
            if z0 < min_z:
                min_z = z0
            if z1 > max_z:
                max_z = z1

            a_ix0(x0)
            a_ix1(x1)
            a_iy0(y0)
            a_iy1(y1)
            a_iz0(z0)
            a_iz1(z1)
            a_rgb(diff_packed[st] if 0 <= st < 4 else diff_packed[0])
            if st == STATUS_UNCHANGED:
                a_prio(0)
                a_hkind(0)
            elif st == STATUS_ADDED:
                a_prio(3)
                a_hkind(1)
                has_highlight = True
            elif st == STATUS_MODIFIED:
                a_prio(2)
                a_hkind(2)
                has_highlight = True
            else:  # STATUS_REMOVED
                a_prio(1)
                a_hkind(3)
                has_highlight = True

        n_out = len(ix0_arr)
        if n_out == 0:
            min_x = max_x = min_y = max_y = min_z = max_z = 0
        return _ViewSceneData(
            n_out, total_considered, ix0_arr, ix1_arr, iy0_arr, iy1_arr, iz0_arr, iz1_arr,
            rgb_arr, prio_arr, hkind_arr, min_x, max_x, min_y, max_y, min_z, max_z, est_voxels, has_highlight,
        )

    # Blueprint-based overlays: paint, armour, category, lint
    inst = loaded.scene.get("instances") or {}
    count = int(inst.get("count", 0))
    if count == 0:
        return _ViewSceneData(0, 0, ix0_arr, ix1_arr, iy0_arr, iy1_arr, iz0_arr, iz1_arr, rgb_arr, prio_arr, hkind_arr, 0, 0, 0, 0, 0, 0, 0, False)

    centers = inst["centers"]
    extents = inst["extents"]
    quats = inst["quaternions"]
    c_indices = inst["construct_indices"]
    b_indices = inst["block_indices"]
    occluded = inst.get("occluded_flags") or []
    has_occ = len(occluded) == count

    if overlay == "paint":
        color_arr = inst["paint_colors"]
    elif overlay == "armour":
        color_arr = inst["armour_colors"]
    elif overlay == "category":
        color_arr = inst["category_colors"]
    else:
        color_arr = None

    lint_sevs = loaded_lint.lint_severities if (overlay == "lint" and loaded_lint is not None) else None
    lint_packed = _LINT_PACKED
    construct_blocks = loaded.construct_blocks
    check_c = construct_index is not None
    check_dec = not include_decorations

    for i in range(count):
        if check_c and c_indices[i] != construct_index:
            continue
        if check_dec:
            c_idx = c_indices[i]
            b_idx = b_indices[i]
            if 0 <= c_idx < len(construct_blocks):
                c_blocks = construct_blocks[c_idx]
                if isinstance(c_blocks, ConstructBlockList):
                    if c_blocks.item_palette[c_blocks.item_palette_indices[b_idx]].is_decoration:
                        continue
                elif 0 <= b_idx < len(c_blocks) and _is_record_decoration(c_blocks[b_idx]):
                    continue
        total_considered += 1

        if lint_sevs is not None:
            sev = lint_sevs[i]
            if has_occ and occluded[i] == 1 and sev == 0:
                continue
            packed = lint_packed[sev] if 0 <= sev < 4 else lint_packed[0]
            prio = sev
            hkind = sev
            if sev > 0:
                has_highlight = True
        else:
            if has_occ and occluded[i] == 1:
                continue
            i3 = i * 3
            assert color_arr is not None
            cr = color_arr[i3]
            cg = color_arr[i3 + 1]
            cb = color_arr[i3 + 2]
            r = int(cr * 255.0 + 0.5) if isfinite(cr) else 128
            g = int(cg * 255.0 + 0.5) if isfinite(cg) else 128
            b = int(cb * 255.0 + 0.5) if isfinite(cb) else 128
            if r < 0:
                r = 0
            elif r > 255:
                r = 255
            if g < 0:
                g = 0
            elif g > 255:
                g = 255
            if b < 0:
                b = 0
            elif b > 255:
                b = 255
            packed = (r << 16) | (g << 8) | b
            prio = 0
            hkind = 0

        i3 = i * 3
        cx = centers[i3]
        cy = centers[i3 + 1]
        cz = centers[i3 + 2]
        if not (isfinite(cx) and isfinite(cy) and isfinite(cz)):
            continue
        ex = extents[i3]
        ey = extents[i3 + 1]
        ez = extents[i3 + 2]
        if ex == 1.0 and ey == 1.0 and ez == 1.0:
            x0 = x1 = floor(cx + 0.5)
            y0 = y1 = floor(cy + 0.5)
            z0 = z1 = floor(cz + 0.5)
            est_voxels += 1
        else:
            i4 = i * 4
            qx = quats[i4]
            qy = quats[i4 + 1]
            qz = quats[i4 + 2]
            qw = quats[i4 + 3]
            hx = ex * 0.5
            hy = ey * 0.5
            hz = ez * 0.5
            xx = qx * qx
            yy = qy * qy
            zz = qz * qz
            xy = qx * qy
            xz = qx * qz
            yz = qy * qz
            xw = qx * qw
            yw = qy * qw
            zw = qz * qw
            ax = abs(1.0 - 2.0 * (yy + zz)) * hx + abs(2.0 * (xy - zw)) * hy + abs(2.0 * (xz + yw)) * hz
            ay = abs(2.0 * (xy + zw)) * hx + abs(1.0 - 2.0 * (xx + zz)) * hy + abs(2.0 * (yz - xw)) * hz
            az = abs(2.0 * (xz - yw)) * hx + abs(2.0 * (yz + xw)) * hy + abs(1.0 - 2.0 * (xx + yy)) * hz
            x0 = floor(cx - ax + 0.5 + _AABB_EPS)
            x1 = ceil(cx + ax - 0.5 - _AABB_EPS)
            y0 = floor(cy - ay + 0.5 + _AABB_EPS)
            y1 = ceil(cy + ay - 0.5 - _AABB_EPS)
            z0 = floor(cz - az + 0.5 + _AABB_EPS)
            z1 = ceil(cz + az - 0.5 - _AABB_EPS)
            if x1 < x0:
                x1 = x0
            if y1 < y0:
                y1 = y0
            if z1 < z0:
                z1 = z0
            est_voxels += (x1 - x0 + 1) * (y1 - y0 + 1) * (z1 - z0 + 1)

        if x0 < min_x:
            min_x = x0
        if x1 > max_x:
            max_x = x1
        if y0 < min_y:
            min_y = y0
        if y1 > max_y:
            max_y = y1
        if z0 < min_z:
            min_z = z0
        if z1 > max_z:
            max_z = z1

        a_ix0(x0)
        a_ix1(x1)
        a_iy0(y0)
        a_iy1(y1)
        a_iz0(z0)
        a_iz1(z1)
        a_rgb(packed)
        a_prio(prio)
        a_hkind(hkind)

    n_out = len(ix0_arr)
    if n_out == 0:
        min_x = max_x = min_y = max_y = min_z = max_z = 0
    return _ViewSceneData(
        n_out, total_considered, ix0_arr, ix1_arr, iy0_arr, iy1_arr, iz0_arr, iz1_arr,
        rgb_arr, prio_arr, hkind_arr, min_x, max_x, min_y, max_y, min_z, max_z, est_voxels, has_highlight,
    )


def _block_voxels_from_soa(
    c_blocks: ConstructBlockList,
    b_idx: int,
    world_pos: Vec3,
    world_rot: Quat,
    is_identity: bool,
) -> list[tuple[int, int, int]]:
    """Fast integer world voxel expansion directly from `ConstructBlockList` SoA arrays."""
    bx = int(c_blocks.local_px[b_idx])
    by = int(c_blocks.local_py[b_idx])
    bz = int(c_blocks.local_pz[b_idx])
    desc = c_blocks.item_palette[c_blocks.item_palette_indices[b_idx]]

    if desc.is_unit_cube:
        if is_identity:
            return [(bx, by, bz)]
        rx, ry, rz = quat_rotate(world_rot, (float(bx), float(by), float(bz)))
        wx, wy, wz = world_pos[0] + rx, world_pos[1] + ry, world_pos[2] + rz
        if not (math.isfinite(wx) and math.isfinite(wy) and math.isfinite(wz)):
            return []
        return [(math.floor(wx + 0.5), math.floor(wy + 0.5), math.floor(wz + 0.5))]

    snx, sny, snz = desc.size_neg_t
    spx, spy, spz = desc.size_pos_t
    r_idx = int(c_blocks.rotation_indices[b_idx])
    m = BLR_MATRICES[r_idx if 0 <= r_idx < 24 else 0]
    m00, m01, m02 = m[0]
    m10, m11, m12 = m[1]
    m20, m21, m22 = m[2]

    if is_identity:
        out: list[tuple[int, int, int]] = []
        for ox in range(-snx, spx + 1):
            mx0 = bx + m00 * ox
            my0 = by + m10 * ox
            mz0 = bz + m20 * ox
            for oy in range(-sny, spy + 1):
                mx1 = mx0 + m01 * oy
                my1 = my0 + m11 * oy
                mz1 = mz0 + m21 * oy
                for oz in range(-snz, spz + 1):
                    out.append((mx1 + m02 * oz, my1 + m12 * oz, mz1 + m22 * oz))
        return out

    wx0, wy0, wz0 = world_pos
    out_rot: list[tuple[int, int, int]] = []
    seen: set[tuple[int, int, int]] = set()
    for ox in range(-snx, spx + 1):
        mx0 = bx + m00 * ox
        my0 = by + m10 * ox
        mz0 = bz + m20 * ox
        for oy in range(-sny, spy + 1):
            mx1 = mx0 + m01 * oy
            my1 = my0 + m11 * oy
            mz1 = mz0 + m21 * oy
            for oz in range(-snz, spz + 1):
                lx = mx1 + m02 * oz
                ly = my1 + m12 * oz
                lz = mz1 + m22 * oz
                rx, ry, rz = quat_rotate(world_rot, (float(lx), float(ly), float(lz)))
                wx, wy, wz = wx0 + rx, wy0 + ry, wz0 + rz
                if not (math.isfinite(wx) and math.isfinite(wy) and math.isfinite(wz)):
                    continue
                vc = (math.floor(wx + 0.5), math.floor(wy + 0.5), math.floor(wz + 0.5))
                if vc not in seen:
                    seen.add(vc)
                    out_rot.append(vc)
    return out_rot


def _block_voxels_from_dict(
    block_dict: dict[str, Any] | None,
    aligned_pos: list[int],
    world_pos: Vec3,
    world_rot: Quat,
    is_identity: bool,
    fallback_center: tuple[float, float, float],
) -> list[tuple[int, int, int]]:
    """Expand integer world voxels for a `DiffBlockDetail` block dictionary."""
    if not block_dict:
        return [
            (
                math.floor(fallback_center[0] + 0.5),
                math.floor(fallback_center[1] + 0.5),
                math.floor(fallback_center[2] + 0.5),
            )
        ]

    bx, by, bz = int(aligned_pos[0]), int(aligned_pos[1]), int(aligned_pos[2])
    sn = block_dict.get("size_neg") or [0, 0, 0]
    sp = block_dict.get("size_pos") or [0, 0, 0]
    snx, sny, snz = max(0, int(sn[0])), max(0, int(sn[1])), max(0, int(sn[2]))
    spx, spy, spz = max(0, int(sp[0])), max(0, int(sp[1])), max(0, int(sp[2]))

    if snx == 0 and sny == 0 and snz == 0 and spx == 0 and spy == 0 and spz == 0:
        if is_identity:
            return [(bx, by, bz)]
        rx, ry, rz = quat_rotate(world_rot, (float(bx), float(by), float(bz)))
        wx, wy, wz = world_pos[0] + rx, world_pos[1] + ry, world_pos[2] + rz
        if not (math.isfinite(wx) and math.isfinite(wy) and math.isfinite(wz)):
            return []
        return [(math.floor(wx + 0.5), math.floor(wy + 0.5), math.floor(wz + 0.5))]

    r_idx = int(block_dict.get("rotation_index", 0))
    m = BLR_MATRICES[r_idx if 0 <= r_idx < 24 else 0]
    m00, m01, m02 = m[0]
    m10, m11, m12 = m[1]
    m20, m21, m22 = m[2]

    if is_identity:
        out: list[tuple[int, int, int]] = []
        for ox in range(-snx, spx + 1):
            mx0 = bx + m00 * ox
            my0 = by + m10 * ox
            mz0 = bz + m20 * ox
            for oy in range(-sny, spy + 1):
                mx1 = mx0 + m01 * oy
                my1 = my0 + m11 * oy
                mz1 = mz0 + m21 * oy
                for oz in range(-snz, spz + 1):
                    out.append((mx1 + m02 * oz, my1 + m12 * oz, mz1 + m22 * oz))
        return out

    wx0, wy0, wz0 = world_pos
    out_rot: list[tuple[int, int, int]] = []
    seen: set[tuple[int, int, int]] = set()
    for ox in range(-snx, spx + 1):
        mx0 = bx + m00 * ox
        my0 = by + m10 * ox
        mz0 = bz + m20 * ox
        for oy in range(-sny, spy + 1):
            mx1 = mx0 + m01 * oy
            my1 = my0 + m11 * oy
            mz1 = mz0 + m21 * oy
            for oz in range(-snz, spz + 1):
                lx = mx1 + m02 * oz
                ly = my1 + m12 * oz
                lz = mz1 + m22 * oz
                rx, ry, rz = quat_rotate(world_rot, (float(lx), float(ly), float(lz)))
                wx, wy, wz = wx0 + rx, wy0 + ry, wz0 + rz
                if not (math.isfinite(wx) and math.isfinite(wy) and math.isfinite(wz)):
                    continue
                vc = (math.floor(wx + 0.5), math.floor(wy + 0.5), math.floor(wz + 0.5))
                if vc not in seen:
                    seen.add(vc)
                    out_rot.append(vc)
    return out_rot


def _build_legend_items(
    loaded: LoadedBlueprint,
    overlay: str,
    loaded_diff: LoadedDiff | None,
    loaded_lint: LoadedLint | None,
) -> list[tuple[tuple[int, int, int], str]]:
    if overlay == "armour":
        return list(_ARMOUR_LEGEND)

    if overlay == "diff" and loaded_diff is not None:
        s = loaded_diff.scene.get("summary") or {}
        return [
            (_DIFF_U8[STATUS_ADDED], f"Added (+{int(s.get('added_blocks', 0))})"),
            (_DIFF_U8[STATUS_REMOVED], f"Removed (-{int(s.get('removed_blocks', 0))})"),
            (_DIFF_U8[STATUS_MODIFIED], f"Modified (~{int(s.get('modified_blocks', 0))})"),
            (_DIFF_U8[STATUS_UNCHANGED], f"Unchanged ({int(s.get('unchanged_blocks', 0))})"),
        ]

    if overlay == "lint" and loaded_lint is not None:
        s = loaded_lint.scene.get("summary") or {}
        return [
            (_LINT_U8[SEVERITY_CRITICAL], f"Critical ({int(s.get('critical_count', 0))})"),
            (_LINT_U8[SEVERITY_WARNING], f"Warning ({int(s.get('warning_count', 0))})"),
            (_LINT_U8[SEVERITY_INFO], f"Info ({int(s.get('info_count', 0))})"),
            (_LINT_U8[SEVERITY_OK], f"Healthy ({int(s.get('healthy_blocks', 0))})"),
        ]

    if overlay == "category":
        by_cat = (loaded.scene.get("summary") or {}).get("by_category") or []
        cat_rgb_map: dict[str, tuple[int, int, int]] = {}
        for c_blocks in loaded.construct_blocks:
            if isinstance(c_blocks, ConstructBlockList):
                for desc in c_blocks.item_palette:
                    if desc.category not in cat_rgb_map:
                        cat_rgb_map[desc.category] = _rgb_float_to_u8(*desc.cat_rgb)
            else:
                break
        if not cat_rgb_map:
            inst = loaded.scene.get("instances") or {}
            cat_cols = inst.get("category_colors") or []
            c_idx_arr = inst.get("construct_indices") or []
            b_idx_arr = inst.get("block_indices") or []
            for i in range(min(len(c_idx_arr), len(b_idx_arr))):
                cb = loaded.construct_blocks[c_idx_arr[i]]
                rec = cb[b_idx_arr[i]]
                if rec.category not in cat_rgb_map:
                    i3 = i * 3
                    cat_rgb_map[rec.category] = _rgb_float_to_u8(
                        cat_cols[i3], cat_cols[i3 + 1], cat_cols[i3 + 2]
                    )
                    if len(cat_rgb_map) >= 8:
                        break
        items: list[tuple[tuple[int, int, int], str]] = []
        for row in by_cat[:6]:
            cname = str(row.get("name", ""))
            label = str(row.get("label") or cname)
            cnt = int(row.get("block_count", 0))
            swatch = cat_rgb_map.get(cname, (140, 155, 175))
            items.append((swatch, f"{label} ({cnt})"))
        return items or [((140, 155, 175), "No Categories")]

    summary = loaded.scene.get("summary") or {}
    dims = summary.get("dimensions") or [0.0, 0.0, 0.0]
    com = summary.get("center_of_mass") or [0.0, 0.0, 0.0]
    cost = float(summary.get("calculated_block_cost", 0.0))
    weight = float(summary.get("total_weight", 0.0))
    return [
        (_TEXT_ACCENT, f"Dim {dims[0]:.0f}x{dims[1]:.0f}x{dims[2]:.0f}m"),
        (_COM_COLOR, f"CoM ({com[0]:.1f},{com[1]:.1f},{com[2]:.1f})"),
        ((150, 196, 130), f"Cost {cost:,.0f}"),
        ((180, 165, 140), f"Mass {weight:,.0f}"),
    ]


def _draw_header(
    draw: ImageDraw.ImageDraw,
    width: int,
    header_h: int,
    left_title: str,
    right_meta: str,
    font_title: Any,
    font_meta: Any,
) -> None:
    draw.rectangle((0, 0, width - 1, header_h - 1), fill=_HEADER_BG)
    draw.line((0, header_h - 1, width - 1, header_h - 1), fill=_BORDER_COLOR, width=1)

    pad_x = max(6, min(14, width // 60))
    rw, rh = _text_size(draw, right_meta, font_meta)
    lw, lh = _text_size(draw, left_title, font_title)

    avail_left = max(20, width - pad_x * 3 - rw)
    title_str = left_title
    if lw > avail_left and len(title_str) > 8:
        ratio = avail_left / max(1, lw)
        cut = max(4, int(len(title_str) * ratio) - 2)
        title_str = title_str[:cut] + ".."
        lw, lh = _text_size(draw, title_str, font_title)

    ty_left = max(1, (header_h - lh) // 2 - 1)
    draw.text((pad_x, ty_left), title_str, fill=_TEXT_PRIMARY, font=font_title)

    if width >= pad_x * 2 + rw + 40:
        ty_right = max(1, (header_h - rh) // 2 - 1)
        draw.text((width - pad_x - rw, ty_right), right_meta, fill=_TEXT_SECONDARY, font=font_meta)


def _draw_legend(
    draw: ImageDraw.ImageDraw,
    width: int,
    y_top: int,
    legend_h: int,
    items: list[tuple[tuple[int, int, int], str]],
    font: Any,
) -> None:
    draw.rectangle((0, y_top, width - 1, y_top + legend_h - 1), fill=_HEADER_BG)
    draw.line((0, y_top, width - 1, y_top), fill=_BORDER_COLOR, width=1)
    if not items:
        return

    pad_x = max(6, min(14, width // 60))
    swatch_sz = max(7, min(12, legend_h - 10))
    gap_item = max(8, min(18, width // 60))
    x = pad_x
    for color, label in items:
        tw, th = _text_size(draw, label, font)
        needed = swatch_sz + 5 + tw
        if x + needed > width - pad_x and x > pad_x:
            break
        sy = y_top + (legend_h - swatch_sz) // 2
        draw.rectangle((x, sy, x + swatch_sz, sy + swatch_sz), fill=color, outline=_BORDER_COLOR)
        ty = y_top + (legend_h - th) // 2 - 1
        draw.text((x + swatch_sz + 5, ty), label, fill=_TEXT_PRIMARY, font=font)
        x += needed + gap_item


def _draw_empty_panel(
    draw: ImageDraw.ImageDraw,
    rect: tuple[int, int, int, int],
    panel_title: str,
    message: str,
    font_label: Any,
    font_msg: Any,
) -> None:
    x0, y0, x1, y1 = rect
    draw.rectangle((x0, y0, x1, y1), fill=_PANEL_BG, outline=_BORDER_COLOR)
    if panel_title and (y1 - y0) > 24:
        draw.text((x0 + 8, y0 + 5), panel_title, fill=_TEXT_ACCENT, font=font_label)
    tw, th = _text_size(draw, message, font_msg)
    cx = (x0 + x1 - tw) // 2
    cy = (y0 + y1 - th) // 2
    draw.text((max(x0 + 4, cx), max(y0 + 4, cy)), message, fill=_TEXT_SECONDARY, font=font_msg)


def _draw_axis_badge(
    draw: ImageDraw.ImageDraw,
    rect: tuple[int, int, int, int],
    u_label: str,
    v_label: str,
    font: Any,
) -> None:
    x0, y0, x1, y1 = rect
    pw, ph = x1 - x0, y1 - y0
    if pw < 110 or ph < 70:
        return
    # Top-right corner: always clear of top-left title, left Y-ticks, and bottom X-ticks
    arm = max(12, min(22, min(pw, ph) // 12))
    uw, uh = _text_size(draw, u_label, font)
    vw, vh = _text_size(draw, v_label, font)
    ox = x1 - max(arm + uw + 14, vw + 12)
    oy = y0 + arm + vh + 10
    draw.line((ox, oy, ox + arm, oy), fill=(235, 110, 110), width=2)
    draw.text((ox + arm + 3, oy - uh // 2 - 1), u_label, fill=(235, 150, 150), font=font)
    draw.line((ox, oy, ox, oy - arm), fill=(110, 215, 145), width=2)
    draw.text((ox - 2, oy - arm - vh - 2), v_label, fill=(145, 230, 170), font=font)


def _draw_iso_triad(
    draw: ImageDraw.ImageDraw,
    rect: tuple[int, int, int, int],
    font: Any,
) -> None:
    x0, y0, x1, y1 = rect
    pw, ph = x1 - x0, y1 - y0
    if pw < 110 or ph < 70:
        return
    arm = max(14, min(22, min(pw, ph) // 11))
    xw, _ = _text_size(draw, "+X Stbd", font)
    ox = x0 + int(arm * _ISO_COS30) + xw + 12
    oy = y1 - int(arm * 0.6) - 14
    draw.line((ox, oy, ox, oy - arm), fill=(105, 220, 130), width=2)
    _, th = _text_size(draw, "+Y Up", font)
    draw.text((ox - 6, oy - arm - th - 2), "+Y Up", fill=(135, 235, 155), font=font)
    # FtD left-handed 3/4 Bow-Starboard-Above (+1,+1,+1): +Z Bow is down-right, +X Stbd is down-left
    zx = int(round(ox + arm * _ISO_COS30))
    zy = int(round(oy + arm * _ISO_SIN30))
    draw.line((ox, oy, zx, zy), fill=(100, 175, 250), width=2)
    draw.text((zx + 3, zy - 4), "+Z Bow", fill=(135, 195, 255), font=font)
    xx = int(round(ox - arm * _ISO_COS30))
    xy = int(round(oy + arm * _ISO_SIN30))
    draw.line((ox, oy, xx, xy), fill=(235, 110, 110), width=2)
    draw.text((max(x0 + 6, xx - xw - 4), xy - 4), "+X Stbd", fill=(240, 145, 145), font=font)


def _render_ortho_panel(
    img: Image.Image,
    draw: ImageDraw.ImageDraw,
    rect: tuple[int, int, int, int],
    scene_data: _ViewSceneData,
    *,
    mode: str,  # "top" | "side" | "front"
    overlay: str,
    panel_title: str,
    u_label: str,
    v_label: str,
    font_label: Any,
    font_small: Any,
) -> None:
    x0, y0, x1, y1 = rect
    draw.rectangle((x0, y0, x1, y1), fill=_PANEL_BG, outline=_BORDER_COLOR)
    if scene_data.count == 0:
        _draw_empty_panel(draw, rect, panel_title, "Empty (0 blocks)", font_label, font_label)
        return

    top_pad = 22 if (y1 - y0) >= 120 else 14
    bot_pad = 24 if (y1 - y0) >= 120 else 10
    left_pad = 34 if (x1 - x0) >= 180 else 10
    right_pad = 12 if (x1 - x0) >= 180 else 6

    plot_x0 = x0 + left_pad
    plot_y0 = y0 + top_pad
    plot_x1 = max(plot_x0 + 8, x1 - right_pad)
    plot_y1 = max(plot_y0 + 8, y1 - bot_pad)
    plot_w = plot_x1 - plot_x0
    plot_h = plot_y1 - plot_y0

    if mode == "top":
        u0_arr, u1_arr = scene_data.ix0, scene_data.ix1
        v0_arr, v1_arr = scene_data.iz0, scene_data.iz1
        d1_arr = scene_data.iy1
        iu_min, iu_max = scene_data.min_x, scene_data.max_x
        iv_min, iv_max = scene_data.min_z, scene_data.max_z
        d_min, d_max = scene_data.min_y, scene_data.max_y
    elif mode == "side":
        u0_arr, u1_arr = scene_data.iz0, scene_data.iz1
        v0_arr, v1_arr = scene_data.iy0, scene_data.iy1
        d1_arr = scene_data.ix1
        iu_min, iu_max = scene_data.min_z, scene_data.max_z
        iv_min, iv_max = scene_data.min_y, scene_data.max_y
        d_min, d_max = scene_data.min_x, scene_data.max_x
    else:  # front
        u0_arr, u1_arr = scene_data.ix0, scene_data.ix1
        v0_arr, v1_arr = scene_data.iy0, scene_data.iy1
        d1_arr = scene_data.iz1
        iu_min, iu_max = scene_data.min_x, scene_data.max_x
        iv_min, iv_max = scene_data.min_y, scene_data.max_y
        d_min, d_max = scene_data.min_z, scene_data.max_z

    span_u = max(1, iu_max - iu_min + 1)
    span_v = max(1, iv_max - iv_min + 1)

    scale_px = min(plot_w / float(span_u), plot_h / float(span_v))
    exact_grid = span_u <= plot_w and span_v <= plot_h
    if exact_grid:
        grid_w = span_u
        grid_h = span_v
        draw_w = max(1, int(round(span_u * scale_px)))
        draw_h = max(1, int(round(span_v * scale_px)))
    else:
        draw_w = max(1, int(round(span_u * scale_px)))
        draw_h = max(1, int(round(span_v * scale_px)))
        grid_w = draw_w
        grid_h = draw_h

    off_x = plot_x0 + (plot_w - draw_w) // 2
    off_y = plot_y0 + (plot_h - draw_h) // 2

    flip_u = mode == "front"
    total_cells = grid_w * grid_h
    # Dynamic bit-width z-key so arbitrary depth spans never overflow into prio bits
    depth_bits = max(24, (d_max - d_min + 2).bit_length())
    z_key = [0] * total_cells
    win_idx = [-1] * total_cells

    prio_arr = scene_data.prio
    n_blocks = scene_data.count
    d_base = 1 - d_min

    if exact_grid:
        gw_max = grid_w - 1
        gh_max = grid_h - 1
        for i in range(n_blocks):
            u0 = u0_arr[i] - iu_min
            u1 = u1_arr[i] - iu_min
            v0 = v0_arr[i] - iv_min
            v1 = v1_arr[i] - iv_min
            if flip_u:
                u0, u1 = gw_max - u1, gw_max - u0
            key = (prio_arr[i] << depth_bits) + d1_arr[i] + d_base
            if u0 == u1 and v0 == v1:
                cell = (gh_max - v0) * grid_w + u0
                if key >= z_key[cell]:
                    z_key[cell] = key
                    win_idx[cell] = i
            else:
                if u0 < 0:
                    u0 = 0
                if u1 > gw_max:
                    u1 = gw_max
                if v0 < 0:
                    v0 = 0
                if v1 > gh_max:
                    v1 = gh_max
                for gv in range(v0, v1 + 1):
                    row_off = (gh_max - gv) * grid_w
                    for gu in range(u0, u1 + 1):
                        cell = row_off + gu
                        if key >= z_key[cell]:
                            z_key[cell] = key
                            win_idx[cell] = i
    else:
        inv_u = grid_w / float(span_u)
        inv_v = grid_h / float(span_v)
        gw_max = grid_w - 1
        gh_max = grid_h - 1
        for i in range(n_blocks):
            u0 = int((u0_arr[i] - iu_min) * inv_u)
            u1 = int((u1_arr[i] - iu_min) * inv_u)
            v0 = int((v0_arr[i] - iv_min) * inv_v)
            v1 = int((v1_arr[i] - iv_min) * inv_v)
            if u0 < 0:
                u0 = 0
            elif u0 > gw_max:
                u0 = gw_max
            if u1 < 0:
                u1 = 0
            elif u1 > gw_max:
                u1 = gw_max
            if v0 < 0:
                v0 = 0
            elif v0 > gh_max:
                v0 = gh_max
            if v1 < 0:
                v1 = 0
            elif v1 > gh_max:
                v1 = gh_max
            if flip_u:
                u0, u1 = gw_max - u1, gw_max - u0
            key = (prio_arr[i] << depth_bits) + d1_arr[i] + d_base
            if u0 == u1 and v0 == v1:
                cell = (gh_max - v0) * grid_w + u0
                if key >= z_key[cell]:
                    z_key[cell] = key
                    win_idx[cell] = i
            else:
                for gv in range(v0, v1 + 1):
                    row_off = (gh_max - gv) * grid_w
                    for gu in range(u0, u1 + 1):
                        cell = row_off + gu
                        if key >= z_key[cell]:
                            z_key[cell] = key
                            win_idx[cell] = i

    # Deferred shading: compute RGB only for final winning pixels!
    bg_r, bg_g, bg_b = _PANEL_BG
    rgb_buf = bytearray(total_cells * 3)
    row_bg = bytes((bg_r, bg_g, bg_b)) * grid_w
    for r_i in range(grid_h):
        start = r_i * grid_w * 3
        rgb_buf[start : start + grid_w * 3] = row_bg

    rgb_arr = scene_data.rgb
    hkind_arr = scene_data.hkind
    d_span = float(max(1, d_max - d_min))
    is_semantic = overlay in ("diff", "lint")
    shade_min = 0.92 if overlay == "armour" else (0.78 if not is_semantic else 0.72)
    shade_amp = 1.0 - shade_min
    record_hl = is_semantic and scene_data.has_highlight and scale_px >= 4.0 and exact_grid
    hl_cells: list[tuple[int, int]] = []

    for cell in range(total_cells):
        idx = win_idx[cell]
        if idx < 0:
            continue
        packed = rgb_arr[idx]
        r = (packed >> 16) & 255
        g = (packed >> 8) & 255
        b = packed & 255
        if not (is_semantic and prio_arr[idx] > 0):
            sf = shade_min + shade_amp * ((d1_arr[idx] - d_min) / d_span)
            r = int(r * sf)
            g = int(g * sf)
            b = int(b * sf)
        c3 = cell * 3
        rgb_buf[c3] = r
        rgb_buf[c3 + 1] = g
        rgb_buf[c3 + 2] = b
        if record_hl:
            hk = hkind_arr[idx]
            if hk >= 2 or (overlay == "diff" and hk == 1):
                hl_cells.append((cell, hk))

    grid_img = Image.frombytes("RGB", (grid_w, grid_h), bytes(rgb_buf))
    if grid_w != draw_w or grid_h != draw_h:
        grid_img = grid_img.resize((draw_w, draw_h), Image.Resampling.NEAREST)
    img.paste(grid_img, (off_x, off_y))

    if scale_px >= 6.0 and exact_grid:
        for gu in range(span_u + 1):
            px = off_x + int(round(gu * scale_px))
            draw.line((px, off_y, px, off_y + draw_h), fill=_GRID_MINOR, width=1)
        for gv in range(span_v + 1):
            py = off_y + int(round(gv * scale_px))
            draw.line((off_x, py, off_x + draw_w, py), fill=_GRID_MINOR, width=1)

    if hl_cells:
        for cell, hkind in hl_cells:
            gy = cell // grid_w
            gx = cell - gy * grid_w
            rx0 = off_x + int(round(gx * scale_px))
            ry0 = off_y + int(round(gy * scale_px))
            rx1 = off_x + int(round((gx + 1) * scale_px)) - 1
            ry1 = off_y + int(round((gy + 1) * scale_px)) - 1
            if hkind == 3:
                outline_col = (255, 225, 225)
            elif hkind == 2:
                outline_col = (255, 240, 180)
            else:
                outline_col = (200, 255, 220)
            if rx1 > rx0 and ry1 > ry0:
                draw.rectangle((rx0, ry0, rx1, ry1), outline=outline_col, width=1)

    if (x1 - x0) >= 200 and (y1 - y0) >= 140:
        u_step = _nice_tick_step(span_u, max(2, draw_w // 64))
        first_u = int(math.ceil(iu_min / u_step) * u_step)
        for u_val in range(first_u, iu_max + 1, u_step):
            u_frac = (iu_max - u_val + 0.5) if flip_u else (u_val - iu_min + 0.5)
            tx = off_x + int(round(u_frac * (draw_w / float(span_u))))
            draw.line((tx, off_y + draw_h, tx, off_y + draw_h + 4), fill=_TEXT_SECONDARY, width=1)
            lbl = str(u_val)
            lw, _ = _text_size(draw, lbl, font_small)
            draw.text((tx - lw // 2, min(y1 - 12, off_y + draw_h + 4)), lbl, fill=_TEXT_SECONDARY, font=font_small)

        v_step = _nice_tick_step(span_v, max(2, draw_h // 44))
        first_v = int(math.ceil(iv_min / v_step) * v_step)
        for v_val in range(first_v, iv_max + 1, v_step):
            ty = off_y + draw_h - int(round((v_val - iv_min + 0.5) * (draw_h / float(span_v))))
            draw.line((off_x - 4, ty, off_x, ty), fill=_TEXT_SECONDARY, width=1)
            lbl = str(v_val)
            lw, lh = _text_size(draw, lbl, font_small)
            draw.text((max(x0 + 2, off_x - 6 - lw), ty - lh // 2), lbl, fill=_TEXT_SECONDARY, font=font_small)

    if (y1 - y0) >= 40:
        draw.text((x0 + 8, y0 + 4), panel_title, fill=_TEXT_ACCENT, font=font_label)
    _draw_axis_badge(draw, rect, u_label, v_label, font_small)


def _render_iso_panel(
    draw: ImageDraw.ImageDraw,
    rect: tuple[int, int, int, int],
    scene_data: _ViewSceneData,
    *,
    overlay: str,
    panel_title: str,
    font_label: Any,
    font_small: Any,
) -> None:
    x0, y0, x1, y1 = rect
    draw.rectangle((x0, y0, x1, y1), fill=_PANEL_BG, outline=_BORDER_COLOR)
    if scene_data.count == 0:
        _draw_empty_panel(draw, rect, panel_title, "Empty (0 blocks)", font_label, font_label)
        return

    # 1. Choose adaptive decimation step from precomputed est_voxels
    step = 1
    if scene_data.est_voxels > _ISO_MAX_SURFACE_CELLS * 2:
        step = max(2, int(math.ceil(math.sqrt(scene_data.est_voxels / float(_ISO_MAX_SURFACE_CELLS)))))

    # 2. Populate quantized voxel map: (gx, gy, gz) -> (prio, packed_rgb, hkind)
    cell_map: dict[tuple[int, int, int], tuple[int, int, int]] = {}
    ix0_arr = scene_data.ix0
    ix1_arr = scene_data.ix1
    iy0_arr = scene_data.iy0
    iy1_arr = scene_data.iy1
    iz0_arr = scene_data.iz0
    iz1_arr = scene_data.iz1
    rgb_arr = scene_data.rgb
    prio_arr = scene_data.prio
    hkind_arr = scene_data.hkind
    cm_get = cell_map.get

    if step == 1:
        for i in range(scene_data.count):
            x_a, x_b = ix0_arr[i], ix1_arr[i]
            y_a, y_b = iy0_arr[i], iy1_arr[i]
            z_a, z_b = iz0_arr[i], iz1_arr[i]
            p = prio_arr[i]
            rgb = rgb_arr[i]
            hk = hkind_arr[i]
            if x_a == x_b and y_a == y_b and z_a == z_b:
                key = (x_a, y_a, z_a)
                prev = cm_get(key)
                if prev is None or p > prev[0] or (p == prev[0] and hk > prev[2]):
                    cell_map[key] = (p, rgb, hk)
            else:
                val = (p, rgb, hk)
                for gx in range(x_a, x_b + 1):
                    for gy in range(y_a, y_b + 1):
                        for gz in range(z_a, z_b + 1):
                            key = (gx, gy, gz)
                            prev = cm_get(key)
                            if prev is None or p > prev[0] or (p == prev[0] and hk > prev[2]):
                                cell_map[key] = val
    else:
        for i in range(scene_data.count):
            gx0 = ix0_arr[i] // step
            gx1 = ix1_arr[i] // step
            gy0 = iy0_arr[i] // step
            gy1 = iy1_arr[i] // step
            gz0 = iz0_arr[i] // step
            gz1 = iz1_arr[i] // step
            p = prio_arr[i]
            rgb = rgb_arr[i]
            hk = hkind_arr[i]
            if gx0 == gx1 and gy0 == gy1 and gz0 == gz1:
                key = (gx0, gy0, gz0)
                prev = cm_get(key)
                if prev is None or p > prev[0] or (p == prev[0] and hk > prev[2]):
                    cell_map[key] = (p, rgb, hk)
            else:
                val = (p, rgb, hk)
                for gx in range(gx0, gx1 + 1):
                    for gy in range(gy0, gy1 + 1):
                        for gz in range(gz0, gz1 + 1):
                            key = (gx, gy, gz)
                            prev = cm_get(key)
                            if prev is None or p > prev[0] or (p == prev[0] and hk > prev[2]):
                                cell_map[key] = val

    if len(cell_map) > _ISO_MAX_SURFACE_CELLS:
        extra = max(2, int(math.ceil(math.sqrt(len(cell_map) / float(_ISO_MAX_SURFACE_CELLS * 0.85)))))
        coarsened: dict[tuple[int, int, int], tuple[int, int, int]] = {}
        c_get = coarsened.get
        for (gx, gy, gz), val in cell_map.items():
            ckey = (gx // extra, gy // extra, gz // extra)
            prev = c_get(ckey)
            if prev is None or val[0] > prev[0] or (val[0] == prev[0] and val[2] > prev[2]):
                coarsened[ckey] = val
        cell_map = coarsened

    # 3. Front-3-neighbor visibility culling from (+1, +1, +1) vantage
    visible_cells: list[tuple[int, int, int, int, int, int]] = []
    vc_append = visible_cells.append
    cm_get = cell_map.get
    for (gx, gy, gz), (prio, packed_rgb, _hk) in cell_map.items():
        n1 = cm_get((gx + 1, gy, gz))
        if n1 is not None and n1[0] >= prio:
            n2 = cm_get((gx, gy + 1, gz))
            if n2 is not None and n2[0] >= prio:
                n3 = cm_get((gx, gy, gz + 1))
                if n3 is not None and n3[0] >= prio:
                    continue
        vc_append((prio, gx + gy + gz, gy, gx, gz, packed_rgb))

    if not visible_cells:
        _draw_empty_panel(draw, rect, panel_title, "Empty (0 blocks)", font_label, font_label)
        return

    # 4. Compute projected isometric bounds
    sx_min = math.inf
    sx_max = -math.inf
    sy_min = math.inf
    sy_max = -math.inf
    cos30 = _ISO_COS30
    sin30 = _ISO_SIN30

    for _prio, _depth, gy, gx, gz, _rgb in visible_cells:
        sx = (gz - gx) * cos30
        sy = gy - (gx + gz) * sin30
        if sx - cos30 < sx_min:
            sx_min = sx - cos30
        if sx + cos30 > sx_max:
            sx_max = sx + cos30
        if sy - 1.0 < sy_min:
            sy_min = sy - 1.0
        if sy + 1.0 > sy_max:
            sy_max = sy + 1.0

    top_pad = 24 if (y1 - y0) >= 120 else 12
    bot_pad = 16 if (y1 - y0) >= 120 else 8
    side_pad = 16 if (x1 - x0) >= 160 else 8
    plot_w = max(8, (x1 - x0) - side_pad * 2)
    plot_h = max(8, (y1 - y0) - top_pad - bot_pad)

    span_sx = max(1e-3, sx_max - sx_min)
    span_sy = max(1e-3, sy_max - sy_min)
    scale = min(plot_w / span_sx, plot_h / span_sy)

    cx_mid = (sx_min + sx_max) * 0.5
    cy_mid = (sy_min + sy_max) * 0.5
    origin_x = x0 + side_pad + plot_w * 0.5
    origin_y = y0 + top_pad + plot_h * 0.5

    # 5. Painter's algorithm sort: back-to-front (ghosted tier before highlighted tier)
    visible_cells.sort()

    dx_p = cos30 * scale + 0.35
    dy_h = sin30 * scale + 0.35
    dy_f = scale + 0.35
    poly = draw.polygon
    draw_edge = scale >= 5.0
    is_semantic = overlay in ("diff", "lint")
    r_shade = _ISO_RIGHT_SHADE
    l_shade = _ISO_LEFT_SHADE

    for prio, _depth, gy, gx, gz, packed_rgb in visible_cells:
        r = (packed_rgb >> 16) & 255
        g = (packed_rgb >> 8) & 255
        b = packed_rgb & 255

        sx = (gz - gx) * cos30
        sy = gy - (gx + gz) * sin30
        px = origin_x + (sx - cx_mid) * scale
        py = origin_y - (sy - cy_mid) * scale

        c_top = (r, g, b)
        c_right = (int(r * r_shade), int(g * r_shade), int(b * r_shade))
        c_left = (int(r * l_shade), int(g * l_shade), int(b * l_shade))

        p_center = (px, py)
        p_top = (px, py - dy_f)
        p_tr = (px + dx_p, py - dy_h)
        p_tl = (px - dx_p, py - dy_h)
        p_br = (px + dx_p, py + dy_h)
        p_bl = (px - dx_p, py + dy_h)
        p_bot = (px, py + dy_f)

        if draw_edge:
            outline = (255, 245, 225) if (is_semantic and prio > 0) else (r // 3, g // 3, b // 3)
            poly((p_top, p_tr, p_center, p_tl), fill=c_top, outline=outline)
            poly((p_center, p_tr, p_br, p_bot), fill=c_right, outline=outline)
            poly((p_center, p_tl, p_bl, p_bot), fill=c_left, outline=outline)
        else:
            poly((p_top, p_tr, p_center, p_tl), fill=c_top)
            poly((p_center, p_tr, p_br, p_bot), fill=c_right)
            poly((p_center, p_tl, p_bl, p_bot), fill=c_left)

    if (y1 - y0) >= 40:
        draw.text((x0 + 8, y0 + 4), panel_title, fill=_TEXT_ACCENT, font=font_label)
    _draw_iso_triad(draw, rect, font_small)


def _legacy_render_slice_png(
    loaded: LoadedBlueprint,
    *,
    axis: str = "y",
    coord: int = 0,
    overlay: str = "paint",
    loaded_diff: LoadedDiff | None = None,
    loaded_lint: LoadedLint | None = None,
    construct_index: int | None = None,
    width: int = DEFAULT_SLICE_WIDTH,
    height: int = DEFAULT_SLICE_HEIGHT,
    show_grid: bool = True,
    show_legend: bool = True,
    include_decorations: bool = True,
) -> bytes:
    """Render a labeled 2D orthographic cross-section slice as PNG bytes."""
    width, height = _validate_dims(width, height)
    norm_axis = str(axis).strip().lower() if isinstance(axis, str) else ""
    if norm_axis not in VALID_AXES:
        raise ValueError(f"Invalid axis {axis!r}; expected one of {VALID_AXES}")
    if isinstance(coord, bool) or not isinstance(coord, int):
        raise ValueError(f"coord must be an integer, got {coord!r}")
    if abs(coord) > MAX_ABS_COORD:
        raise ValueError(f"coord exceeds maximum coordinate magnitude ({MAX_ABS_COORD}): {coord}")
    norm_overlay = _validate_overlay(overlay, loaded, loaded_diff, loaded_lint)
    construct_index = _validate_construct_index(construct_index, loaded, norm_overlay, loaded_diff)

    if norm_axis == "y":
        slice_idx, u_idx, v_idx = 1, 0, 2
        u_label, v_label = "+X Stbd", "+Z Bow"
        plane_name = f"DECK SLICE Y = {coord}m"
    elif norm_axis == "x":
        slice_idx, u_idx, v_idx = 0, 2, 1
        u_label, v_label = "+Z Bow", "+Y Up"
        plane_name = f"SIDE SLICE X = {coord}m"
    else:
        slice_idx, u_idx, v_idx = 2, 0, 1
        u_label, v_label = "+X Stbd", "+Y Up"
        plane_name = f"FRONT SLICE Z = {coord}m"

    slice_cells: dict[tuple[int, int], tuple[int, int, int, int, int, int]] = {}
    total_blocks_in_scope = 0
    floor = math.floor
    ceil = math.ceil
    isfinite = math.isfinite

    if norm_overlay == "diff":
        assert loaded_diff is not None
        inst = loaded_diff.scene.get("instances") or {}
        count = int(inst.get("count", 0))
        centers = inst.get("centers") or []
        extents = inst.get("extents") or []
        quats = inst.get("quaternions") or []
        statuses = inst.get("diff_statuses") or []
        c_indices = inst.get("construct_indices") or []
        details = loaded_diff.block_details
        diff_constructs = loaded_diff.scene.get("constructs") or []

        allowed_diff_c = _resolve_allowed_diff_constructs(loaded, loaded_diff, construct_index)
        c_transforms: dict[int, tuple[Vec3, Quat, bool]] = {}
        for dc in diff_constructs:
            dc_id = int(dc.get("index", 0))
            wp_raw = dc.get("world_position") or [0.0, 0.0, 0.0]
            wr_raw = dc.get("world_rotation") or [0.0, 0.0, 0.0, 1.0]
            wp: Vec3 = (float(wp_raw[0]), float(wp_raw[1]), float(wp_raw[2]))
            wr_len = math.sqrt(
                float(wr_raw[0]) ** 2 + float(wr_raw[1]) ** 2 + float(wr_raw[2]) ** 2 + float(wr_raw[3]) ** 2
            )
            if wr_len > 1e-12:
                wr: Quat = (
                    float(wr_raw[0]) / wr_len,
                    float(wr_raw[1]) / wr_len,
                    float(wr_raw[2]) / wr_len,
                    float(wr_raw[3]) / wr_len,
                )
            else:
                wr = IDENTITY_ROT
            is_id = dc_id == 0 or (wp == IDENTITY_POS and wr == IDENTITY_ROT)
            c_transforms[dc_id] = (wp, wr, is_id)

        for i in range(count):
            dc_idx = c_indices[i]
            if allowed_diff_c is not None and dc_idx not in allowed_diff_c:
                continue
            detail = details[i]
            ref_block = detail.target_block if detail.target_block is not None else detail.base_block
            is_dec = _is_dict_decoration(ref_block)
            if not include_decorations and is_dec:
                continue
            total_blocks_in_scope += 1

            i3 = i * 3
            cx, cy, cz = centers[i3], centers[i3 + 1], centers[i3 + 2]
            if not (isfinite(cx) and isfinite(cy) and isfinite(cz)):
                continue
            i4 = i * 4
            hx, hy, hz = _quat_half_extents(
                extents[i3], extents[i3 + 1], extents[i3 + 2],
                quats[i4], quats[i4 + 1], quats[i4 + 2], quats[i4 + 3],
            )
            c_slice = (cx, cy, cz)[slice_idx]
            h_slice = (hx, hy, hz)[slice_idx]
            if coord < floor(c_slice - h_slice - 0.5) or coord > ceil(c_slice + h_slice + 0.5):
                continue

            wp, wr, is_id = c_transforms.get(dc_idx, (IDENTITY_POS, IDENTITY_ROT, True))
            voxels = _block_voxels_from_dict(ref_block, detail.aligned_position, wp, wr, is_id, (cx, cy, cz))
            st = statuses[i]
            r, g, b = _DIFF_U8.get(st, _GHOST_RGB)
            if st == STATUS_ADDED:
                prio, hkind = 3, 1
            elif st == STATUS_MODIFIED:
                prio, hkind = 2, 2
            elif st == STATUS_REMOVED:
                prio, hkind = 1, 3
            else:
                prio, hkind = 0, 0
            non_dec = 0 if is_dec else 1

            for vx, vy, vz in voxels:
                if (vx, vy, vz)[slice_idx] != coord:
                    continue
                key = ((vx, vy, vz)[u_idx], (vx, vy, vz)[v_idx])
                prev = slice_cells.get(key)
                if prev is None or (non_dec, prio) > (prev[1], prev[0]):
                    slice_cells[key] = (prio, non_dec, r, g, b, hkind)
    else:
        inst = loaded.scene.get("instances") or {}
        count = int(inst.get("count", 0))
        centers = inst.get("centers") or []
        extents = inst.get("extents") or []
        quats = inst.get("quaternions") or []
        c_indices = inst.get("construct_indices") or []
        b_indices = inst.get("block_indices") or []
        transforms = get_construct_world_transforms(loaded)
        c_id_flags = [
            (ci == 0 or (transforms[ci][0] == IDENTITY_POS and transforms[ci][1] == IDENTITY_ROT))
            for ci in range(len(transforms))
        ]
        if norm_overlay == "paint":
            color_arr = inst.get("paint_colors") or []
        elif norm_overlay == "armour":
            color_arr = inst.get("armour_colors") or []
        elif norm_overlay == "category":
            color_arr = inst.get("category_colors") or []
        else:
            color_arr = None
        lint_sevs = loaded_lint.lint_severities if (norm_overlay == "lint" and loaded_lint is not None) else None
        construct_blocks = loaded.construct_blocks
        check_c = construct_index is not None
        check_dec = not include_decorations

        for i in range(count):
            c_idx = c_indices[i]
            if check_c and c_idx != construct_index:
                continue
            b_idx = b_indices[i]
            c_blocks = construct_blocks[c_idx]
            is_soa = isinstance(c_blocks, ConstructBlockList)
            if check_dec:
                if is_soa:
                    if c_blocks.item_palette[c_blocks.item_palette_indices[b_idx]].is_decoration:
                        continue
                elif _is_record_decoration(c_blocks[b_idx]):
                    continue
            total_blocks_in_scope += 1

            i3 = i * 3
            cx, cy, cz = centers[i3], centers[i3 + 1], centers[i3 + 2]
            if not (isfinite(cx) and isfinite(cy) and isfinite(cz)):
                continue
            c_slice = cx if slice_idx == 0 else (cy if slice_idx == 1 else cz)
            ex = extents[i3]
            ey = extents[i3 + 1]
            ez = extents[i3 + 2]
            if ex == 1.0 and ey == 1.0 and ez == 1.0:
                if coord < floor(c_slice - 0.5) or coord > ceil(c_slice + 0.5):
                    continue
            else:
                i4 = i * 4
                hx, hy, hz = _quat_half_extents(
                    ex, ey, ez, quats[i4], quats[i4 + 1], quats[i4 + 2], quats[i4 + 3]
                )
                h_slice = hx if slice_idx == 0 else (hy if slice_idx == 1 else hz)
                if coord < floor(c_slice - h_slice - 0.5) or coord > ceil(c_slice + h_slice + 0.5):
                    continue

            if is_soa:
                is_dec = c_blocks.item_palette[c_blocks.item_palette_indices[b_idx]].is_decoration
                wp, wr = transforms[c_idx]
                voxels = _block_voxels_from_soa(c_blocks, b_idx, wp, wr, c_id_flags[c_idx])
            else:
                rec = c_blocks[b_idx]
                is_dec = _is_record_decoration(rec)
                local_vox = block_local_voxels(rec)
                if c_id_flags[c_idx]:
                    voxels = local_vox
                else:
                    wp, wr = transforms[c_idx]
                    voxels = []
                    seen_v: set[tuple[int, int, int]] = set()
                    for lx, ly, lz in local_vox:
                        rx, ry, rz = quat_rotate(wr, (float(lx), float(ly), float(lz)))
                        vc = (
                            floor(wp[0] + rx + 0.5),
                            floor(wp[1] + ry + 0.5),
                            floor(wp[2] + rz + 0.5),
                        )
                        if vc not in seen_v:
                            seen_v.add(vc)
                            voxels.append(vc)

            if lint_sevs is not None:
                sev = lint_sevs[i]
                r, g, b = _LINT_U8.get(sev, _GHOST_RGB)
                prio = sev
                hkind = sev
            else:
                assert color_arr is not None
                cr, cg, cb = color_arr[i3], color_arr[i3 + 1], color_arr[i3 + 2]
                r = max(0, min(255, int(cr * 255.0 + 0.5))) if isfinite(cr) else 128
                g = max(0, min(255, int(cg * 255.0 + 0.5))) if isfinite(cg) else 128
                b = max(0, min(255, int(cb * 255.0 + 0.5))) if isfinite(cb) else 128
                prio = 0
                hkind = 0
            non_dec = 0 if is_dec else 1

            for vx, vy, vz in voxels:
                if (vx, vy, vz)[slice_idx] != coord:
                    continue
                key = ((vx, vy, vz)[u_idx], (vx, vy, vz)[v_idx])
                prev = slice_cells.get(key)
                if prev is None or (non_dec, prio) > (prev[1], prev[0]):
                    slice_cells[key] = (prio, non_dec, r, g, b, hkind)

    img = Image.new("RGB", (width, height), _BG_COLOR)
    draw = ImageDraw.Draw(img)

    compact = width < 320 or height < 240
    header_h = max(20, min(38, height // 14)) if not compact else 18
    legend_h = (max(20, min(32, height // 18)) if not compact else 16) if show_legend else 0
    font_title = _get_font(14 if not compact else 10)
    font_meta = _get_font(12 if not compact else 9)
    font_small = _get_font(11 if not compact else 9)

    craft_name = str(loaded.scene.get("name") or "Blueprint")
    c_suffix = f" [C{construct_index}]" if construct_index is not None else ""
    left_title = f"{craft_name}{c_suffix}  |  {plane_name}  |  {norm_overlay.upper()}"
    right_meta = f"Cells: {len(slice_cells):,}  |  Blocks: {total_blocks_in_scope:,}"
    _draw_header(draw, width, header_h, left_title, right_meta, font_title, font_meta)

    if show_legend and legend_h > 0:
        legend_items = _build_legend_items(loaded, norm_overlay, loaded_diff, loaded_lint)
        _draw_legend(draw, width, height - legend_h, legend_h, legend_items, font_small)

    pad = 8 if not compact else 4
    panel_rect = (pad, header_h + pad, width - 1 - pad, height - 1 - legend_h - pad)

    if total_blocks_in_scope == 0:
        _draw_empty_panel(
            draw,
            panel_rect,
            f"{plane_name} ({u_label} / {v_label})",
            "Empty Blueprint (0 blocks)",
            font_meta,
            font_title,
        )
        return _encode_png(img)

    if not slice_cells:
        _draw_empty_panel(
            draw,
            panel_rect,
            f"{plane_name} ({u_label} / {v_label})",
            f"No blocks intersect {norm_axis.upper()} = {coord}m",
            font_meta,
            font_title,
        )
        return _encode_png(img)

    x0, y0, x1, y1 = panel_rect
    draw.rectangle((x0, y0, x1, y1), fill=_PANEL_BG, outline=_BORDER_COLOR)

    top_pad = 24 if not compact else 12
    bot_pad = 28 if not compact else 12
    left_pad = 40 if not compact else 14
    right_pad = 16 if not compact else 8

    plot_x0 = x0 + left_pad
    plot_y0 = y0 + top_pad
    plot_x1 = max(plot_x0 + 8, x1 - right_pad)
    plot_y1 = max(plot_y0 + 8, y1 - bot_pad)
    plot_w = plot_x1 - plot_x0
    plot_h = plot_y1 - plot_y0

    u_vals = [k[0] for k in slice_cells]
    v_vals = [k[1] for k in slice_cells]
    u_min, u_max = min(u_vals) - 1, max(u_vals) + 1
    v_min, v_max = min(v_vals) - 1, max(v_vals) + 1
    span_u = max(1, u_max - u_min + 1)
    span_v = max(1, v_max - v_min + 1)

    cell_px = min(plot_w / float(span_u), plot_h / float(span_v))
    if span_u <= plot_w and span_v <= plot_h:
        grid_w, grid_h = span_u, span_v
        draw_w = max(1, int(round(span_u * cell_px)))
        draw_h = max(1, int(round(span_v * cell_px)))
        exact_grid = True
    else:
        draw_w = max(1, int(round(span_u * cell_px)))
        draw_h = max(1, int(round(span_v * cell_px)))
        grid_w, grid_h = draw_w, draw_h
        exact_grid = False

    off_x = plot_x0 + (plot_w - draw_w) // 2
    off_y = plot_y0 + (plot_h - draw_h) // 2

    bg_r, bg_g, bg_b = _PANEL_BG
    rgb_buf = bytearray(grid_w * grid_h * 3)
    row_bg = bytes((bg_r, bg_g, bg_b)) * grid_w
    for r_i in range(grid_h):
        start = r_i * grid_w * 3
        rgb_buf[start : start + grid_w * 3] = row_bg

    if exact_grid:
        for (u, v), (_prio, _nd, r, g, b, _hk) in slice_cells.items():
            gu = u - u_min
            gv = v_max - v
            c3 = (gv * grid_w + gu) * 3
            rgb_buf[c3] = r
            rgb_buf[c3 + 1] = g
            rgb_buf[c3 + 2] = b
    else:
        prio_buf = [-1] * (grid_w * grid_h)
        sx = grid_w / float(span_u)
        sy = grid_h / float(span_v)
        for (u, v), (prio, _nd, r, g, b, _hk) in slice_cells.items():
            gu = max(0, min(grid_w - 1, int((u - u_min) * sx)))
            gv = max(0, min(grid_h - 1, int((v_max - v) * sy)))
            idx = gv * grid_w + gu
            if prio >= prio_buf[idx]:
                prio_buf[idx] = prio
                c3 = idx * 3
                rgb_buf[c3] = r
                rgb_buf[c3 + 1] = g
                rgb_buf[c3 + 2] = b

    grid_img = Image.frombytes("RGB", (grid_w, grid_h), bytes(rgb_buf))
    if grid_w != draw_w or grid_h != draw_h:
        grid_img = grid_img.resize((draw_w, draw_h), Image.Resampling.NEAREST)
    img.paste(grid_img, (off_x, off_y))

    if show_grid and exact_grid and cell_px >= 4.0:
        for gu in range(span_u + 1):
            world_u = u_min + gu
            px = off_x + int(round(gu * cell_px))
            col = _GRID_MAJOR if (world_u % 5 == 0) else _GRID_MINOR
            draw.line((px, off_y, px, off_y + draw_h), fill=col, width=1)
        for gv in range(span_v + 1):
            world_v = v_max - gv + 1
            py = off_y + int(round(gv * cell_px))
            col = _GRID_MAJOR if (world_v % 5 == 0) else _GRID_MINOR
            draw.line((off_x, py, off_x + draw_w, py), fill=col, width=1)

    if norm_overlay in ("diff", "lint") and exact_grid and cell_px >= 3.0:
        for (u, v), (_prio, _nd, _r, _g, _b, hkind) in slice_cells.items():
            if hkind <= 0:
                continue
            if norm_overlay == "lint" and hkind < SEVERITY_WARNING:
                continue
            gu = u - u_min
            gv = v_max - v
            rx0 = off_x + int(round(gu * cell_px))
            ry0 = off_y + int(round(gv * cell_px))
            rx1 = off_x + int(round((gu + 1) * cell_px)) - 1
            ry1 = off_y + int(round((gv + 1) * cell_px)) - 1
            if rx1 <= rx0 or ry1 <= ry0:
                continue
            if hkind == 3:
                w_out = 2 if cell_px >= 8.0 else 1
                draw.rectangle((rx0, ry0, rx1, ry1), outline=(255, 230, 230), width=w_out)
                if norm_overlay == "diff" and cell_px >= 6.0:
                    draw.line((rx0 + 1, ry0 + 1, rx1 - 1, ry1 - 1), fill=(255, 190, 190), width=1)
            elif hkind == 2:
                w_out = 2 if cell_px >= 8.0 else 1
                draw.rectangle((rx0, ry0, rx1, ry1), outline=(255, 245, 190), width=w_out)
            elif norm_overlay == "diff" and hkind == 1:
                draw.rectangle((rx0, ry0, rx1, ry1), outline=(200, 255, 220), width=1)

    if not compact:
        u_step = _nice_tick_step(span_u, max(2, draw_w // 64))
        first_u = int(math.ceil(u_min / u_step) * u_step)
        for u_val in range(first_u, u_max + 1, u_step):
            tx = off_x + int(round((u_val - u_min + 0.5) * (draw_w / float(span_u))))
            draw.line((tx, off_y + draw_h, tx, off_y + draw_h + 5), fill=_TEXT_SECONDARY, width=1)
            lbl = str(u_val)
            lw, _ = _text_size(draw, lbl, font_small)
            draw.text((tx - lw // 2, min(y1 - 13, off_y + draw_h + 6)), lbl, fill=_TEXT_SECONDARY, font=font_small)

        v_step = _nice_tick_step(span_v, max(2, draw_h // 44))
        first_v = int(math.ceil(v_min / v_step) * v_step)
        for v_val in range(first_v, v_max + 1, v_step):
            ty = off_y + draw_h - int(round((v_val - v_min + 0.5) * (draw_h / float(span_v))))
            draw.line((off_x - 5, ty, off_x, ty), fill=_TEXT_SECONDARY, width=1)
            lbl = str(v_val)
            lw, lh = _text_size(draw, lbl, font_small)
            draw.text((max(x0 + 3, off_x - 7 - lw), ty - lh // 2), lbl, fill=_TEXT_SECONDARY, font=font_small)

    if norm_overlay == "diff" and loaded_diff is not None:
        com = (loaded_diff.scene.get("summary") or {}).get("center_of_mass_b")
    else:
        com = (loaded.scene.get("summary") or {}).get("center_of_mass")

    if com and len(com) == 3 and all(math.isfinite(float(c)) for c in com):
        com_f = (float(com[0]), float(com[1]), float(com[2]))
        if abs(com_f[slice_idx] - float(coord)) <= 1.0:
            com_u = com_f[u_idx]
            com_v = com_f[v_idx]
            if (u_min - 0.5) <= com_u <= (u_max + 0.5) and (v_min - 0.5) <= com_v <= (v_max + 0.5):
                px = off_x + int(round((com_u - u_min + 0.5) * (draw_w / float(span_u))))
                py = off_y + draw_h - int(round((com_v - v_min + 0.5) * (draw_h / float(span_v))))
                rad = max(5, min(11, int(cell_px * 0.65)))
                draw.ellipse((px - rad, py - rad, px + rad, py + rad), outline=_COM_COLOR, width=2)
                draw.line((px - rad - 4, py, px + rad + 4, py), fill=_COM_COLOR, width=2)
                draw.line((px, py - rad - 4, px, py + rad + 4), fill=_COM_COLOR, width=2)
                if not compact:
                    draw.text((px + rad + 4, py - 6), "CoM", fill=_COM_COLOR, font=font_small)

    draw.text((x0 + 10, y0 + 5), f"{plane_name}  ({u_label}, {v_label})", fill=_TEXT_ACCENT, font=font_meta)
    _draw_axis_badge(draw, panel_rect, u_label, v_label, font_small)

    return _encode_png(img)


def _legacy_render_views_png(
    loaded: LoadedBlueprint,
    *,
    views: str = "4view",
    overlay: str = "paint",
    loaded_diff: LoadedDiff | None = None,
    loaded_lint: LoadedLint | None = None,
    construct_index: int | None = None,
    width: int = DEFAULT_VIEWS_WIDTH,
    height: int = DEFAULT_VIEWS_HEIGHT,
    show_legend: bool = True,
    include_decorations: bool = True,
) -> bytes:
    """Render 4-view orthographic+isometric sheet or single view as PNG bytes."""
    width, height = _validate_dims(width, height)
    norm_views = str(views).strip().lower() if isinstance(views, str) else ""
    if norm_views not in VALID_VIEW_MODES:
        raise ValueError(f"Invalid views mode {views!r}; expected one of {VALID_VIEW_MODES}")
    norm_overlay = _validate_overlay(overlay, loaded, loaded_diff, loaded_lint)
    construct_index = _validate_construct_index(construct_index, loaded, norm_overlay, loaded_diff)

    scene_data = _extract_view_scene(
        loaded,
        overlay=norm_overlay,
        loaded_diff=loaded_diff,
        loaded_lint=loaded_lint,
        construct_index=construct_index,
        include_decorations=include_decorations,
    )

    img = Image.new("RGB", (width, height), _BG_COLOR)
    draw = ImageDraw.Draw(img)

    compact = width < 360 or height < 260
    header_h = max(20, min(38, height // 16)) if not compact else 18
    legend_h = (max(20, min(32, height // 20)) if not compact else 16) if show_legend else 0
    font_title = _get_font(14 if not compact else 10)
    font_label = _get_font(12 if not compact else 9)
    font_small = _get_font(10 if not compact else 8)

    craft_name = str(loaded.scene.get("name") or "Blueprint")
    c_suffix = f" [C{construct_index}]" if construct_index is not None else ""
    left_title = f"{craft_name}{c_suffix}  |  {norm_views.upper()}  |  {norm_overlay.upper()}"

    if norm_overlay == "diff" and loaded_diff is not None:
        ds = loaded_diff.scene.get("summary") or {}
        right_meta = (
            f"+{int(ds.get('added_blocks', 0))} "
            f"-{int(ds.get('removed_blocks', 0))} "
            f"~{int(ds.get('modified_blocks', 0))}  |  Total: {scene_data.total_considered:,}"
        )
    elif norm_overlay == "lint" and loaded_lint is not None:
        ls = loaded_lint.scene.get("summary") or {}
        right_meta = (
            f"Crit: {int(ls.get('critical_count', 0))} "
            f"Warn: {int(ls.get('warning_count', 0))} "
            f"Info: {int(ls.get('info_count', 0))}  |  Blocks: {scene_data.total_considered:,}"
        )
    else:
        right_meta = f"Blocks: {scene_data.total_considered:,}  |  Visible: {scene_data.count:,}"

    _draw_header(draw, width, header_h, left_title, right_meta, font_title, font_label)

    if show_legend and legend_h > 0:
        legend_items = _build_legend_items(loaded, norm_overlay, loaded_diff, loaded_lint)
        _draw_legend(draw, width, height - legend_h, legend_h, legend_items, font_small)

    pad = 6 if not compact else 3
    body_x0 = pad
    body_y0 = header_h + pad
    body_x1 = width - 1 - pad
    body_y1 = height - 1 - legend_h - pad

    if norm_views == "4view":
        mid_x = (body_x0 + body_x1) // 2
        mid_y = (body_y0 + body_y1) // 2
        gap = max(2, pad // 2)
        rect_tl = (body_x0, body_y0, max(body_x0 + 10, mid_x - gap), max(body_y0 + 10, mid_y - gap))
        rect_tr = (min(body_x1 - 10, mid_x + gap), body_y0, body_x1, max(body_y0 + 10, mid_y - gap))
        rect_bl = (body_x0, min(body_y1 - 10, mid_y + gap), max(body_x0 + 10, mid_x - gap), body_y1)
        rect_br = (min(body_x1 - 10, mid_x + gap), min(body_y1 - 10, mid_y + gap), body_x1, body_y1)

        _render_ortho_panel(
            img,
            draw,
            rect_tl,
            scene_data,
            mode="top",
            overlay=norm_overlay,
            panel_title="TOP (+Y -> -Y)",
            u_label="+X Stbd",
            v_label="+Z Bow",
            font_label=font_label,
            font_small=font_small,
        )
        _render_ortho_panel(
            img,
            draw,
            rect_tr,
            scene_data,
            mode="front",
            overlay=norm_overlay,
            panel_title="FRONT (Bow +Z -> -Z)",
            u_label="-X Port",
            v_label="+Y Up",
            font_label=font_label,
            font_small=font_small,
        )
        _render_ortho_panel(
            img,
            draw,
            rect_bl,
            scene_data,
            mode="side",
            overlay=norm_overlay,
            panel_title="SIDE (Stbd +X -> -X)",
            u_label="+Z Bow",
            v_label="+Y Up",
            font_label=font_label,
            font_small=font_small,
        )
        _render_iso_panel(
            draw,
            rect_br,
            scene_data,
            overlay=norm_overlay,
            panel_title="ISO (3/4 Bow-Stbd-Above)",
            font_label=font_label,
            font_small=font_small,
        )
    elif norm_views == "top":
        _render_ortho_panel(
            img,
            draw,
            (body_x0, body_y0, body_x1, body_y1),
            scene_data,
            mode="top",
            overlay=norm_overlay,
            panel_title="TOP (+Y -> -Y)",
            u_label="+X Stbd",
            v_label="+Z Bow",
            font_label=font_label,
            font_small=font_small,
        )
    elif norm_views == "side":
        _render_ortho_panel(
            img,
            draw,
            (body_x0, body_y0, body_x1, body_y1),
            scene_data,
            mode="side",
            overlay=norm_overlay,
            panel_title="SIDE (Stbd +X -> -X)",
            u_label="+Z Bow",
            v_label="+Y Up",
            font_label=font_label,
            font_small=font_small,
        )
    elif norm_views == "front":
        _render_ortho_panel(
            img,
            draw,
            (body_x0, body_y0, body_x1, body_y1),
            scene_data,
            mode="front",
            overlay=norm_overlay,
            panel_title="FRONT (Bow +Z -> -Z)",
            u_label="-X Port",
            v_label="+Y Up",
            font_label=font_label,
            font_small=font_small,
        )
    else:  # iso
        _render_iso_panel(
            draw,
            (body_x0, body_y0, body_x1, body_y1),
            scene_data,
            overlay=norm_overlay,
            panel_title="ISO (3/4 Bow-Stbd-Above)",
            font_label=font_label,
            font_small=font_small,
        )

    return _encode_png(img)

# D19 mesh renderer entrypoints ----------------------------------------------

from .renderer_mesh import (
    VALID_ISO_CORNERS,
    VALID_RENDER_MODES,
    VALID_VIEW_MODES,
    _MeshBlockInstance,
    _extract_mesh_blocks,
    _get_box_asset,
    _resolve_block_geometries,
    clear_render_mesh_cache,
    draw_mesh_panel,
    render_mesh_slice_canvas,
    validate_region_args,
)


def _legacy_compatible_views(views: str) -> bool:
    return views in ("4view", "top", "side", "front", "iso")


def _voxel_scene_to_resolved_boxes(
    loaded: LoadedBlueprint,
    *,
    overlay: str,
    loaded_diff: LoadedDiff | None,
    loaded_lint: LoadedLint | None,
    construct_index: int | None,
    include_decorations: bool,
    region: tuple[Vec3, Vec3] | None,
) -> list[tuple[_MeshBlockInstance, bool, list[tuple[Vec3, Vec3, Vec3, Vec3, int]]]]:
    """Build box triangle payloads from `_extract_view_scene` for voxel mode on new view modes/crops."""
    scene = _extract_view_scene(
        loaded,
        overlay=overlay,
        loaded_diff=loaded_diff,
        loaded_lint=loaded_lint,
        construct_index=construct_index,
        include_decorations=include_decorations,
    )
    unit_asset = _get_box_asset((0, 0, 0), (0, 0, 0))
    resolved: list[tuple[_MeshBlockInstance, bool, list[tuple[Vec3, Vec3, Vec3, Vec3, int]]]] = []
    r_lo, r_hi = region if region is not None else (None, None)

    for i in range(scene.count):
        x0, x1 = scene.ix0[i], scene.ix1[i]
        y0, y1 = scene.iy0[i], scene.iy1[i]
        z0, z1 = scene.iz0[i], scene.iz1[i]
        if r_lo is not None and r_hi is not None:
            if x1 < r_lo[0] or x0 > r_hi[0] or y1 < r_lo[1] or y0 > r_hi[1] or z1 < r_lo[2] or z0 > r_hi[2]:
                continue
        cx, cy, cz = (x0 + x1) * 0.5, (y0 + y1) * 0.5, (z0 + z1) * 0.5
        sx, sy, sz = float(max(1, x1 - x0 + 1)), float(max(1, y1 - y0 + 1)), float(max(1, z1 - z0 + 1))
        packed = scene.rgb[i]
        color = ((packed >> 16) & 255, (packed >> 8) & 255, packed & 255)
        blk = _MeshBlockInstance(
            construct_index=0,
            local_pos=(cx, cy, cz),
            blr=0,
            world_pos=IDENTITY_POS,
            world_rot=IDENTITY_ROT,
            is_identity_construct=True,
            color=color,
            prio=scene.prio[i],
            is_full_opaque_box=True,
            is_structural=True,
            size_neg=(0, 0, 0),
            size_pos=(0, 0, 0),
            mesh=None,
            guid=None,
        )
        tris = [
            (
                (cx + v0[0] * sx, cy + v0[1] * sy, cz + v0[2] * sz),
                (cx + v1[0] * sx, cy + v1[1] * sy, cz + v1[2] * sz),
                (cx + v2[0] * sx, cy + v2[1] * sy, cz + v2[2] * sz),
                n,
                cmask,
            )
            for v0, v1, v2, n, cmask in unit_asset.triangles
        ]
        resolved.append((blk, True, tris))
    return resolved


def render_views_png_with_meta(
    loaded: LoadedBlueprint,
    *,
    views: str = "4view",
    overlay: str = "paint",
    loaded_diff: LoadedDiff | None = None,
    loaded_lint: LoadedLint | None = None,
    construct_index: int | None = None,
    width: int = DEFAULT_VIEWS_WIDTH,
    height: int = DEFAULT_VIEWS_HEIGHT,
    show_legend: bool = True,
    include_decorations: bool = True,
    catalog: Any = None,
    render_mode: str = "auto",
    iso_corner: str = "bow_stbd",
    min_pos: Any = None,
    max_pos: Any = None,
) -> tuple[bytes, dict[str, Any]]:
    """Render orthographic/isometric blueprint views as PNG bytes plus render telemetry."""
    width, height = _validate_dims(width, height)
    norm_views = str(views).strip().lower() if isinstance(views, str) else ""
    norm_mode = str(render_mode).strip().lower() if isinstance(render_mode, str) else ""
    norm_corner = str(iso_corner).strip().lower() if isinstance(iso_corner, str) else ""
    if norm_views not in VALID_VIEW_MODES:
        raise ValueError(f"Invalid views mode {views!r}; expected one of {VALID_VIEW_MODES}")
    if norm_mode not in VALID_RENDER_MODES:
        raise ValueError(f"Invalid render_mode {render_mode!r}; expected one of {VALID_RENDER_MODES}")
    if norm_corner not in VALID_ISO_CORNERS:
        raise ValueError(f"Invalid iso_corner {iso_corner!r}; expected one of {VALID_ISO_CORNERS}")
    if norm_mode == "mesh" and catalog is None:
        raise ValueError("render_mode='mesh' requires catalog")

    r_lo, r_hi, region_meta = validate_region_args(min_pos, max_pos, MAX_ABS_COORD)
    region = (r_lo, r_hi) if (r_lo is not None and r_hi is not None) else None
    norm_overlay = _validate_overlay(overlay, loaded, loaded_diff, loaded_lint)
    construct_index = _validate_construct_index(construct_index, loaded, norm_overlay, loaded_diff)

    allowed_diff_c = (
        _resolve_allowed_diff_constructs(loaded, loaded_diff, construct_index)
        if (norm_overlay == "diff" and loaded_diff is not None)
        else None
    )
    blocks: list[_MeshBlockInstance] = []
    has_obj = False
    if catalog is not None and norm_mode in ("auto", "mesh"):
        blocks, has_obj = _extract_mesh_blocks(
            loaded,
            catalog,
            overlay=norm_overlay,
            loaded_diff=loaded_diff,
            loaded_lint=loaded_lint,
            construct_index=construct_index,
            include_decorations=include_decorations,
            region=region,
            diff_u8=_DIFF_U8,
            lint_u8=_LINT_U8,
            ghost_rgb=_GHOST_RGB,
            is_record_decoration=_is_record_decoration,
            allowed_diff_constructs=allowed_diff_c,
        )

    used_mode = "mesh" if (norm_mode == "mesh" or (norm_mode == "auto" and has_obj)) else "voxel"
    mesh_rendered = 0
    box_fallbacks = 0

    if used_mode == "voxel" and region is None and _legacy_compatible_views(norm_views) and norm_corner == "bow_stbd":
        png = _legacy_render_views_png(
            loaded,
            views=norm_views,
            overlay=norm_overlay,
            loaded_diff=loaded_diff,
            loaded_lint=loaded_lint,
            construct_index=construct_index,
            width=width,
            height=height,
            show_legend=show_legend,
            include_decorations=include_decorations,
        )
    else:
        if used_mode == "mesh":
            resolved, mesh_rendered, box_fallbacks = _resolve_block_geometries(
                blocks,
                construct_index=construct_index,
                region=region,
                is_closeup_or_slice=(region is not None),
            )
            block_count_label = len(blocks)
        else:
            resolved = _voxel_scene_to_resolved_boxes(
                loaded,
                overlay=norm_overlay,
                loaded_diff=loaded_diff,
                loaded_lint=loaded_lint,
                construct_index=construct_index,
                include_decorations=include_decorations,
                region=region,
            )
            block_count_label = len(resolved)

        img = Image.new("RGB", (width, height), _BG_COLOR)
        draw = ImageDraw.Draw(img)
        compact = width < 360 or height < 260
        header_h = max(20, min(38, height // 16)) if not compact else 18
        legend_h = (max(20, min(32, height // 20)) if not compact else 16) if show_legend else 0
        font_title = _get_font(14 if not compact else 10)
        font_label = _get_font(12 if not compact else 9)
        font_small = _get_font(10 if not compact else 8)

        craft_name = str(loaded.scene.get("name") or "Blueprint")
        c_suffix = f" [C{construct_index}]" if construct_index is not None else ""
        badge = used_mode.upper() + (" CROP" if region is not None else "")
        left_title = f"{craft_name}{c_suffix}  |  {norm_views.upper()}  |  {norm_overlay.upper()}  |  {badge}"
        right_meta = f"Visible: {block_count_label:,}"
        _draw_header(draw, width, header_h, left_title, right_meta, font_title, font_label)

        if show_legend and legend_h > 0:
            legend_items = _build_legend_items(loaded, norm_overlay, loaded_diff, loaded_lint)
            _draw_legend(draw, width, height - legend_h, legend_h, legend_items, font_small)

        pad = 6 if not compact else 3
        body = (pad, header_h + pad, width - 1 - pad, height - 1 - legend_h - pad)

        if norm_views == "4view":
            panel_specs = [
                ("top", norm_corner, "TOP (+Y -> -Y)"),
                ("front", norm_corner, "FRONT (Bow +Z -> -Z)"),
                ("side", norm_corner, "SIDE (Stbd +X -> -X)"),
                ("iso", norm_corner, f"ISO ({norm_corner.replace('_', '-').title()})"),
            ]
        elif norm_views == "iso_all":
            panel_specs = [
                ("iso", "bow_stbd", "ISO Bow-Stbd"),
                ("iso", "bow_port", "ISO Bow-Port"),
                ("iso", "stern_stbd", "ISO Stern-Stbd"),
                ("iso", "stern_port", "ISO Stern-Port"),
            ]
        else:
            title_map = {
                "top": "TOP (+Y -> -Y)",
                "bottom": "BOTTOM (-Y -> +Y)",
                "front": "FRONT (Bow +Z -> -Z)",
                "back": "BACK (Stern -Z -> +Z)",
                "side": "SIDE (Stbd +X -> -X)",
                "left": "LEFT (Port -X -> +X)",
                "iso": f"ISO ({norm_corner.replace('_', '-').title()})",
            }
            panel_specs = [(norm_views, norm_corner, title_map[norm_views])]

        if len(panel_specs) == 1:
            mode_0, corner_0, title_0 = panel_specs[0]
            draw_mesh_panel(
                draw,
                body,
                resolved,
                mode=mode_0,
                iso_corner=corner_0,
                panel_title=title_0,
                panel_bg=_PANEL_BG,
                border_color=_BORDER_COLOR,
                text_accent=_TEXT_ACCENT,
                font_label=font_label,
                draw_empty_panel=_draw_empty_panel,
            )
        else:
            mid_x = (body[0] + body[2]) // 2
            mid_y = (body[1] + body[3]) // 2
            gap = max(2, pad // 2)
            rects = [
                (body[0], body[1], max(body[0] + 10, mid_x - gap), max(body[1] + 10, mid_y - gap)),
                (min(body[2] - 10, mid_x + gap), body[1], body[2], max(body[1] + 10, mid_y - gap)),
                (body[0], min(body[3] - 10, mid_y + gap), max(body[0] + 10, mid_x - gap), body[3]),
                (min(body[2] - 10, mid_x + gap), min(body[3] - 10, mid_y + gap), body[2], body[3]),
            ]
            for rect_i, (p_mode, p_corner, p_title) in zip(rects, panel_specs):
                draw_mesh_panel(
                    draw,
                    rect_i,
                    resolved,
                    mode=p_mode,
                    iso_corner=p_corner,
                    panel_title=p_title,
                    panel_bg=_PANEL_BG,
                    border_color=_BORDER_COLOR,
                    text_accent=_TEXT_ACCENT,
                    font_label=font_label,
                    draw_empty_panel=_draw_empty_panel,
                )

        png = _encode_png(img)

    meta = {
        "render_mode_used": used_mode,
        "mesh_blocks_rendered": mesh_rendered if used_mode == "mesh" else 0,
        "box_fallback_blocks": box_fallbacks if used_mode == "mesh" else 0,
        "region": region_meta,
    }
    return png, meta


def render_views_png(
    loaded: LoadedBlueprint,
    *,
    views: str = "4view",
    overlay: str = "paint",
    loaded_diff: LoadedDiff | None = None,
    loaded_lint: LoadedLint | None = None,
    construct_index: int | None = None,
    width: int = DEFAULT_VIEWS_WIDTH,
    height: int = DEFAULT_VIEWS_HEIGHT,
    show_legend: bool = True,
    include_decorations: bool = True,
    catalog: Any = None,
    render_mode: str = "auto",
    iso_corner: str = "bow_stbd",
    min_pos: Any = None,
    max_pos: Any = None,
) -> bytes:
    """Render blueprint orthographic/isometric views as PNG bytes."""
    png, _meta = render_views_png_with_meta(
        loaded,
        views=views,
        overlay=overlay,
        loaded_diff=loaded_diff,
        loaded_lint=loaded_lint,
        construct_index=construct_index,
        width=width,
        height=height,
        show_legend=show_legend,
        include_decorations=include_decorations,
        catalog=catalog,
        render_mode=render_mode,
        iso_corner=iso_corner,
        min_pos=min_pos,
        max_pos=max_pos,
    )
    return png


def render_slice_png_with_meta(
    loaded: LoadedBlueprint,
    *,
    axis: str = "y",
    coord: int = 0,
    overlay: str = "paint",
    loaded_diff: LoadedDiff | None = None,
    loaded_lint: LoadedLint | None = None,
    construct_index: int | None = None,
    width: int = DEFAULT_SLICE_WIDTH,
    height: int = DEFAULT_SLICE_HEIGHT,
    show_grid: bool = True,
    show_legend: bool = True,
    include_decorations: bool = True,
    catalog: Any = None,
    render_mode: str = "auto",
    min_pos: Any = None,
    max_pos: Any = None,
) -> tuple[bytes, dict[str, Any]]:
    """Render a 2D blueprint slice as PNG bytes plus render telemetry."""
    width, height = _validate_dims(width, height)
    norm_axis = str(axis).strip().lower() if isinstance(axis, str) else ""
    norm_mode = str(render_mode).strip().lower() if isinstance(render_mode, str) else ""
    if norm_axis not in VALID_AXES:
        raise ValueError(f"Invalid axis {axis!r}; expected one of {VALID_AXES}")
    if norm_mode not in VALID_RENDER_MODES:
        raise ValueError(f"Invalid render_mode {render_mode!r}; expected one of {VALID_RENDER_MODES}")
    if norm_mode == "mesh" and catalog is None:
        raise ValueError("render_mode='mesh' requires catalog")
    if isinstance(coord, bool) or not isinstance(coord, int) or abs(coord) > MAX_ABS_COORD:
        raise ValueError(f"Invalid slice coordinate {coord!r}")

    r_lo, r_hi, region_meta = validate_region_args(min_pos, max_pos, MAX_ABS_COORD)
    region = (r_lo, r_hi) if (r_lo is not None and r_hi is not None) else None
    norm_overlay = _validate_overlay(overlay, loaded, loaded_diff, loaded_lint)
    construct_index = _validate_construct_index(construct_index, loaded, norm_overlay, loaded_diff)

    allowed_diff_c = (
        _resolve_allowed_diff_constructs(loaded, loaded_diff, construct_index)
        if (norm_overlay == "diff" and loaded_diff is not None)
        else None
    )
    blocks: list[_MeshBlockInstance] = []
    has_obj = False
    if catalog is not None and norm_mode in ("auto", "mesh"):
        blocks, has_obj = _extract_mesh_blocks(
            loaded,
            catalog,
            overlay=norm_overlay,
            loaded_diff=loaded_diff,
            loaded_lint=loaded_lint,
            construct_index=construct_index,
            include_decorations=include_decorations,
            region=region,
            diff_u8=_DIFF_U8,
            lint_u8=_LINT_U8,
            ghost_rgb=_GHOST_RGB,
            is_record_decoration=_is_record_decoration,
            allowed_diff_constructs=allowed_diff_c,
        )

    used_mode = "mesh" if (norm_mode == "mesh" or (norm_mode == "auto" and has_obj)) else "voxel"
    mesh_rendered = 0
    box_fallbacks = 0

    if used_mode == "voxel" and region is None:
        png = _legacy_render_slice_png(
            loaded,
            axis=norm_axis,
            coord=coord,
            overlay=norm_overlay,
            loaded_diff=loaded_diff,
            loaded_lint=loaded_lint,
            construct_index=construct_index,
            width=width,
            height=height,
            show_grid=show_grid,
            show_legend=show_legend,
            include_decorations=include_decorations,
        )
    else:
        if used_mode == "voxel":
            # Build box-only blocks for cropped voxel slice
            scene = _extract_view_scene(
                loaded,
                overlay=norm_overlay,
                loaded_diff=loaded_diff,
                loaded_lint=loaded_lint,
                construct_index=construct_index,
                include_decorations=include_decorations,
            )
            blocks = []
            for i in range(scene.count):
                x0, x1 = scene.ix0[i], scene.ix1[i]
                y0, y1 = scene.iy0[i], scene.iy1[i]
                z0, z1 = scene.iz0[i], scene.iz1[i]
                if region is not None:
                    r0, r1 = region
                    if x1 < r0[0] or x0 > r1[0] or y1 < r0[1] or y0 > r1[1] or z1 < r0[2] or z0 > r1[2]:
                        continue
                packed = scene.rgb[i]
                blocks.append(
                    _MeshBlockInstance(
                        construct_index=0,
                        local_pos=(float(x0), float(y0), float(z0)),
                        blr=0,
                        world_pos=IDENTITY_POS,
                        world_rot=IDENTITY_ROT,
                        is_identity_construct=True,
                        color=((packed >> 16) & 255, (packed >> 8) & 255, packed & 255),
                        prio=scene.prio[i],
                        is_full_opaque_box=True,
                        is_structural=True,
                        size_neg=(0, 0, 0),
                        size_pos=(max(0, x1 - x0), max(0, y1 - y0), max(0, z1 - z0)),
                        mesh=None,
                        guid=None,
                    )
                )

        img = Image.new("RGB", (width, height), _BG_COLOR)
        draw = ImageDraw.Draw(img)
        compact = width < 320 or height < 240
        header_h = max(20, min(38, height // 14)) if not compact else 18
        legend_h = (max(20, min(32, height // 18)) if not compact else 16) if show_legend else 0
        font_title = _get_font(14 if not compact else 10)
        font_meta = _get_font(12 if not compact else 9)
        font_small = _get_font(11 if not compact else 9)

        craft_name = str(loaded.scene.get("name") or "Blueprint")
        c_suffix = f" [C{construct_index}]" if construct_index is not None else ""
        badge = used_mode.upper() + (" CROP" if region is not None else "")
        left_title = f"{craft_name}{c_suffix}  |  {norm_axis.upper()}={coord}m  |  {norm_overlay.upper()}  |  {badge}"
        count_label = f"Boxes: {len(blocks):,}" if used_mode == "voxel" else f"Blocks: {len(blocks):,}"
        _draw_header(draw, width, header_h, left_title, count_label, font_title, font_meta)

        if show_legend and legend_h > 0:
            legend_items = _build_legend_items(loaded, norm_overlay, loaded_diff, loaded_lint)
            _draw_legend(draw, width, height - legend_h, legend_h, legend_items, font_small)

        pad = 8 if not compact else 4
        panel_rect = (pad, header_h + pad, width - 1 - pad, height - 1 - legend_h - pad)
        com = (loaded.scene.get("summary") or {}).get("center_of_mass") if construct_index is None else None
        mesh_rendered, box_fallbacks = render_mesh_slice_canvas(
            img,
            draw,
            panel_rect,
            blocks,
            axis=norm_axis,
            coord=coord,
            construct_index=construct_index,
            region=region,
            show_grid=show_grid,
            com=com,
            panel_bg=_PANEL_BG,
            border_color=_BORDER_COLOR,
            grid_minor=_GRID_MINOR,
            grid_major=_GRID_MAJOR,
            text_accent=_TEXT_ACCENT,
            com_color=_COM_COLOR,
            font_label=font_meta,
            font_small=font_small,
            draw_empty_panel=_draw_empty_panel,
        )
        png = _encode_png(img)

    meta = {
        "render_mode_used": used_mode,
        "mesh_blocks_rendered": mesh_rendered if used_mode == "mesh" else 0,
        "box_fallback_blocks": box_fallbacks if used_mode == "mesh" else 0,
        "region": region_meta,
    }
    return png, meta


def render_slice_png(
    loaded: LoadedBlueprint,
    *,
    axis: str = "y",
    coord: int = 0,
    overlay: str = "paint",
    loaded_diff: LoadedDiff | None = None,
    loaded_lint: LoadedLint | None = None,
    construct_index: int | None = None,
    width: int = DEFAULT_SLICE_WIDTH,
    height: int = DEFAULT_SLICE_HEIGHT,
    show_grid: bool = True,
    show_legend: bool = True,
    include_decorations: bool = True,
    catalog: Any = None,
    render_mode: str = "auto",
    min_pos: Any = None,
    max_pos: Any = None,
) -> bytes:
    """Render a 2D blueprint cross-section slice as PNG bytes."""
    png, _meta = render_slice_png_with_meta(
        loaded,
        axis=axis,
        coord=coord,
        overlay=overlay,
        loaded_diff=loaded_diff,
        loaded_lint=loaded_lint,
        construct_index=construct_index,
        width=width,
        height=height,
        show_grid=show_grid,
        show_legend=show_legend,
        include_decorations=include_decorations,
        catalog=catalog,
        render_mode=render_mode,
        min_pos=min_pos,
        max_pos=max_pos,
    )
    return png
