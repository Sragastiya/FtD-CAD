"""Tier 5 bounded 3D spatial region and 2D cross-section slice queries."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from .blueprint import BlockRecord, ConstructBlockList, IDENTITY_POS, IDENTITY_ROT, LoadedBlueprint
from .diff import (
    LoadedDiff,
    STATUS_ADDED,
    STATUS_MODIFIED,
    STATUS_REMOVED,
    STATUS_UNCHANGED,
)
from .linter import (
    LoadedLint,
    SEVERITY_CRITICAL,
    SEVERITY_INFO,
    SEVERITY_OK,
    SEVERITY_WARNING,
)
from .rotations import Quat, Vec3, parse_quat, parse_vec3, quat_normalize, quat_rotate
from .voxel_graph import (
    block_local_voxels,
    block_world_voxels,
    get_construct_world_transforms,
)

MAX_REGION_SPAN = 200
MAX_REGION_VOLUME = 125_000
MAX_REGION_RETURNED_BLOCKS = 2000
MAX_SLICE_GRID_DIM = 256

VALID_SPACES: tuple[str, ...] = ("world", "local")
VALID_AXES: tuple[str, ...] = ("x", "y", "z")
VALID_LEGEND_MODES: tuple[str, ...] = ("material", "armour", "category", "role", "diff", "lint")

_AXIS_CONFIG: dict[str, tuple[int, int, int, str, str, Vec3]] = {
    # axis: (slice_idx, u_idx, v_idx, u_axis_name, v_axis_name, world_normal)
    "y": (1, 0, 2, "x", "z", (0.0, 1.0, 0.0)),
    "x": (0, 2, 1, "z", "y", (1.0, 0.0, 0.0)),
    "z": (2, 0, 1, "x", "y", (0.0, 0.0, 1.0)),
}

_MATERIAL_SYMBOLS: dict[str, str] = {
    "Heavy Armour": "H",
    "Metal": "M",
    "Alloy": "A",
    "Wood": "W",
    "Stone": "S",
    "Lead": "L",
    "Rubber": "R",
    "Glass": "G",
    "ERA": "E",
    "AI": "@",
    "APS": "P",
    "CRAM": "C",
    "Missile": "I",
    "Laser": "Z",
    "Plasma": "X",
    "Flamer": "F",
    "Fuel Engine": "N",
    "Steam Engine": "T",
    "Nuclear Engine": "K",
    "Resource": "$",
    "Sub-Objects": "O",
    "Water": "U",
    "Air & Hull": "V",
    "Decorations": "d",
    "Unmapped": "?",
}

_CATEGORY_SYMBOLS: dict[str, str] = {
    "Core_Structural": "S",
    "Core_AI": "@",
    "Core_APS": "A",
    "Core_CRAM": "C",
    "Core_Missile": "M",
    "Core_Laser": "L",
    "Core_Plasma": "P",
    "Core_Flamer": "F",
    "Core_SimpleWeapon": "W",
    "Core_Drill": "D",
    "Core_FuelEngine": "E",
    "Core_SteamEngine": "T",
    "Core_NuclearEngine": "N",
    "Core_Resource": "$",
    "Core_Constructs": "O",
    "Core_Air": "V",
    "Core_Water": "U",
    "Core_Land": "K",
    "Core_ControlSurfaces": "R",
    "Core_RingShields": "B",
    "Core_WarpDrive": "J",
    "Core_Decorations": "d",
    "Core_Candle": "i",
    "Core_Misc": "x",
    "Core_ACDeco": "h",
    "Core_Struts": "|",
    "Core_Surface": "_",
    "Unmapped": "?",
}

_FALLBACK_SYMBOLS = (
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    "abcdefghijklmnopqrstuvwxyz@#$%&*+=~?^/|"
)


@dataclass(slots=True)
class _VoxelBlockProxy:
    """Lightweight block view implementing the 4 attributes required by `voxel_graph`."""

    local_position: list[int]
    size_neg: list[int]
    size_pos: list[int]
    rotation_index: int


def _round4(value: float) -> float:
    return round(float(value), 4) if math.isfinite(value) else 0.0


def _finite_float(value: Any, default: float = 0.0) -> float:
    if isinstance(value, bool) or value is None:
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if math.isfinite(parsed) else default


MAX_ABS_COORD = 10_000_000


def _validate_int(value: Any, name: str, *, max_abs: int | None = MAX_ABS_COORD) -> int:
    """Validate that `value` is a finite integer within safe bounds, rejecting booleans and NaN/Inf."""
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite integer, got bool")
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise ValueError(f"{name} must be a finite integer, got {value!r}")
        parsed = int(value)
    else:
        raise ValueError(f"{name} must be a finite integer, got {type(value).__name__}")
    if max_abs is not None and abs(parsed) > max_abs:
        raise ValueError(f"{name} exceeds maximum coordinate magnitude ({max_abs}): {parsed}")
    return parsed


def _validate_optional_int(value: Any, name: str) -> int | None:
    if value is None:
        return None
    return _validate_int(value, name)


def _validate_int_vec3(value: Any, name: str) -> tuple[int, int, int]:
    if isinstance(value, (str, bytes)) or not isinstance(value, (tuple, list)) or len(value) != 3:
        raise ValueError(f"{name} must be a 3-tuple of finite integers")
    return (
        _validate_int(value[0], f"{name}[0]"),
        _validate_int(value[1], f"{name}[1]"),
        _validate_int(value[2], f"{name}[2]"),
    )


def _validate_construct_index(loaded: LoadedBlueprint, construct_index: int | None) -> int | None:
    if construct_index is None:
        return None
    c_idx = _validate_int(construct_index, "construct_index")
    if c_idx < 0 or c_idx >= len(loaded.construct_blocks):
        raise IndexError(f"Construct index out of range: {c_idx}")
    return c_idx


def _is_identity_transform(world_pos: Vec3, world_rot: Quat) -> bool:
    return (
        world_pos[0] == 0.0
        and world_pos[1] == 0.0
        and world_pos[2] == 0.0
        and abs(world_rot[0]) <= 1e-12
        and abs(world_rot[1]) <= 1e-12
        and abs(world_rot[2]) <= 1e-12
        and abs(abs(world_rot[3]) - 1.0) <= 1e-12
    )


def _inverse_transform_aabb(
    lo: tuple[int, int, int],
    hi: tuple[int, int, int],
    world_pos: Vec3,
    world_rot: Quat,
) -> tuple[float, float, float, float, float, float]:
    """Conservatively map a world-space integer AABB into construct-local coordinates."""
    if _is_identity_transform(world_pos, world_rot):
        return (
            float(lo[0]),
            float(lo[1]),
            float(lo[2]),
            float(hi[0]),
            float(hi[1]),
            float(hi[2]),
        )

    wx0, wy0, wz0 = world_pos
    inv_rot: Quat = (-world_rot[0], -world_rot[1], -world_rot[2], world_rot[3])
    xs = (lo[0] - 0.6, hi[0] + 0.6)
    ys = (lo[1] - 0.6, hi[1] + 0.6)
    zs = (lo[2] - 0.6, hi[2] + 0.6)

    min_lx = math.inf
    min_ly = math.inf
    min_lz = math.inf
    max_lx = -math.inf
    max_ly = -math.inf
    max_lz = -math.inf

    for cx in xs:
        dx = cx - wx0
        for cy in ys:
            dy = cy - wy0
            for cz in zs:
                lx, ly, lz = quat_rotate(inv_rot, (dx, dy, cz - wz0))
                if lx < min_lx:
                    min_lx = lx
                if lx > max_lx:
                    max_lx = lx
                if ly < min_ly:
                    min_ly = ly
                if ly > max_ly:
                    max_ly = ly
                if lz < min_lz:
                    min_lz = lz
                if lz > max_lz:
                    max_lz = lz

    return (min_lx, min_ly, min_lz, max_lx, max_ly, max_lz)


def _plane_local_params(
    world_normal: Vec3,
    world_pos: Vec3,
    world_rot: Quat,
) -> tuple[float, float, float, float, float]:
    """Return `(nx, ny, nz, d0, l1_norm)` for local-space distance to a world slice plane."""
    inv_rot: Quat = (-world_rot[0], -world_rot[1], -world_rot[2], world_rot[3])
    nx, ny, nz = quat_rotate(inv_rot, world_normal)
    d0 = world_normal[0] * world_pos[0] + world_normal[1] * world_pos[1] + world_normal[2] * world_pos[2]
    l1_norm = abs(nx) + abs(ny) + abs(nz)
    return (nx, ny, nz, d0, l1_norm)


def _block_extents(block: BlockRecord) -> list[float]:
    return [
        float(max(0, int(block.size_neg[0])) + max(0, int(block.size_pos[0])) + 1),
        float(max(0, int(block.size_neg[1])) + max(0, int(block.size_pos[1])) + 1),
        float(max(0, int(block.size_neg[2])) + max(0, int(block.size_pos[2])) + 1),
    ]


def _block_max_reach(size_neg: list[int] | tuple[int, int, int], size_pos: list[int] | tuple[int, int, int]) -> int:
    return max(
        0,
        int(size_neg[0]),
        int(size_neg[1]),
        int(size_neg[2]),
        int(size_pos[0]),
        int(size_pos[1]),
        int(size_pos[2]),
    )


def _passes_region_filters(
    *,
    category_val: str,
    category_label_val: str,
    material_val: str,
    roles_val: tuple[str, ...] | list[str],
    cat_f: str,
    mat_f: str,
    role_f: str,
    include_decorations: bool,
) -> bool:
    if not include_decorations and "decoration" in roles_val:
        return False
    if cat_f and category_val.lower() != cat_f and category_label_val.lower() != cat_f:
        return False
    if mat_f and material_val.lower() != mat_f:
        return False
    if role_f and not any(r.lower() == role_f for r in roles_val):
        return False
    return True


def query_region(
    loaded: LoadedBlueprint,
    *,
    min_pos: tuple[int, int, int],
    max_pos: tuple[int, int, int],
    construct_index: int | None = None,
    space: str = "world",
    category: str = "",
    material: str = "",
    role: str = "",
    include_decorations: bool = True,
    limit: int = 500,
) -> dict[str, Any]:
    """Query blocks whose occupied voxels intersect a bounded 3D integer box."""
    if not isinstance(space, str):
        raise ValueError(f"Invalid space: {space!r}; expected one of {VALID_SPACES}")
    space_norm = space.strip().lower()
    if space_norm not in VALID_SPACES:
        raise ValueError(f"Invalid space: {space!r}; expected one of {VALID_SPACES}")

    c_idx_filter = _validate_construct_index(loaded, construct_index)
    if space_norm == "local" and c_idx_filter is None:
        raise ValueError("space='local' requires a valid construct_index")

    p0 = _validate_int_vec3(min_pos, "min_pos")
    p1 = _validate_int_vec3(max_pos, "max_pos")
    lo_x, hi_x = (p0[0], p1[0]) if p0[0] <= p1[0] else (p1[0], p0[0])
    lo_y, hi_y = (p0[1], p1[1]) if p0[1] <= p1[1] else (p1[1], p0[1])
    lo_z, hi_z = (p0[2], p1[2]) if p0[2] <= p1[2] else (p1[2], p0[2])

    dx = hi_x - lo_x + 1
    dy = hi_y - lo_y + 1
    dz = hi_z - lo_z + 1
    if dx > MAX_REGION_SPAN or dy > MAX_REGION_SPAN or dz > MAX_REGION_SPAN:
        raise ValueError(
            f"Region span ({dx}, {dy}, {dz}) exceeds MAX_REGION_SPAN={MAX_REGION_SPAN}"
        )
    volume = dx * dy * dz
    if volume > MAX_REGION_VOLUME:
        raise ValueError(
            f"Region volume {volume} exceeds MAX_REGION_VOLUME={MAX_REGION_VOLUME}"
        )

    eff_limit = max(1, min(MAX_REGION_RETURNED_BLOCKS, _validate_int(limit, "limit")))
    cat_f = category.strip().lower() if isinstance(category, str) else ""
    mat_f = material.strip().lower() if isinstance(material, str) else ""
    role_f = role.strip().lower() if isinstance(role, str) else ""
    inc_deco = bool(include_decorations)

    lo = (lo_x, lo_y, lo_z)
    hi = (hi_x, hi_y, hi_z)
    transforms = get_construct_world_transforms(loaded) if space_norm == "world" else None

    target_constructs = (
        [c_idx_filter]
        if c_idx_filter is not None
        else list(range(len(loaded.construct_blocks)))
    )

    matched_blocks: list[BlockRecord] = []

    for c_idx in target_constructs:
        blocks = loaded.construct_blocks[c_idx]
        if not blocks:
            continue

        if space_norm == "local":
            world_pos, world_rot = IDENTITY_POS, IDENTITY_ROT
            is_id = True
            q_min_x, q_min_y, q_min_z = float(lo_x), float(lo_y), float(lo_z)
            q_max_x, q_max_y, q_max_z = float(hi_x), float(hi_y), float(hi_z)
        else:
            assert transforms is not None
            world_pos, world_rot = transforms[c_idx]
            is_id = _is_identity_transform(world_pos, world_rot)
            q_min_x, q_min_y, q_min_z, q_max_x, q_max_y, q_max_z = _inverse_transform_aabb(
                lo, hi, world_pos, world_rot
            )

        if isinstance(blocks, ConstructBlockList):
            palette = blocks.item_palette
            pal_allowed = [
                _passes_region_filters(
                    category_val=desc.category,
                    category_label_val=desc.category_label,
                    material_val=desc.material_group,
                    roles_val=desc.roles_t,
                    cat_f=cat_f,
                    mat_f=mat_f,
                    role_f=role_f,
                    include_decorations=inc_deco,
                )
                for desc in palette
            ]
            if not any(pal_allowed):
                continue

            pal_reach = [_block_max_reach(desc.size_neg_t, desc.size_pos_t) for desc in palette]
            pal_unit = [desc.is_unit_cube for desc in palette]

            soa_pi = blocks.item_palette_indices
            soa_px = blocks.local_px
            soa_py = blocks.local_py
            soa_pz = blocks.local_pz
            n = len(blocks)
            fast_exact_unit = space_norm == "local" or is_id

            for b_idx in range(n):
                p_idx = soa_pi[b_idx]
                if not pal_allowed[p_idx]:
                    continue
                reach = pal_reach[p_idx]
                lx = soa_px[b_idx]
                if lx + reach < q_min_x or lx - reach > q_max_x:
                    continue
                ly = soa_py[b_idx]
                if ly + reach < q_min_y or ly - reach > q_max_y:
                    continue
                lz = soa_pz[b_idx]
                if lz + reach < q_min_z or lz - reach > q_max_z:
                    continue

                if fast_exact_unit and pal_unit[p_idx]:
                    matched_blocks.append(blocks[b_idx])
                    continue

                block = blocks[b_idx]
                voxels = (
                    block_local_voxels(block)
                    if space_norm == "local"
                    else block_world_voxels(block, world_pos, world_rot)
                )
                for vx, vy, vz in voxels:
                    if lo_x <= vx <= hi_x and lo_y <= vy <= hi_y and lo_z <= vz <= hi_z:
                        matched_blocks.append(block)
                        break
        else:
            for block in blocks:
                if not _passes_region_filters(
                    category_val=block.category,
                    category_label_val=block.category_label,
                    material_val=block.material_group,
                    roles_val=block.roles,
                    cat_f=cat_f,
                    mat_f=mat_f,
                    role_f=role_f,
                    include_decorations=inc_deco,
                ):
                    continue
                reach = _block_max_reach(block.size_neg, block.size_pos)
                lx = int(block.local_position[0])
                if lx + reach < q_min_x or lx - reach > q_max_x:
                    continue
                ly = int(block.local_position[1])
                if ly + reach < q_min_y or ly - reach > q_max_y:
                    continue
                lz = int(block.local_position[2])
                if lz + reach < q_min_z or lz - reach > q_max_z:
                    continue

                voxels = (
                    block_local_voxels(block)
                    if space_norm == "local"
                    else block_world_voxels(block, world_pos, world_rot)
                )
                for vx, vy, vz in voxels:
                    if lo_x <= vx <= hi_x and lo_y <= vy <= hi_y and lo_z <= vz <= hi_z:
                        matched_blocks.append(block)
                        break

    matched_blocks.sort(
        key=lambda b: (
            b.construct_index,
            _finite_float(b.world_center[1]),
            _finite_float(b.world_center[2]),
            _finite_float(b.world_center[0]),
            b.block_index,
        )
    )

    total_matched = len(matched_blocks)
    total_cost = 0.0
    total_weight = 0.0
    total_volume_voxels = 0
    by_material: dict[str, dict[str, Any]] = {}
    by_category: dict[str, dict[str, Any]] = {}

    for block in matched_blocks:
        cost = _finite_float(block.cost)
        weight = _finite_float(block.weight)
        total_cost += cost
        total_weight += weight
        total_volume_voxels += int(block.voxel_count)

        mat_name = block.material_group
        mat_entry = by_material.get(mat_name)
        if mat_entry is None:
            by_material[mat_name] = {
                "name": mat_name,
                "block_count": 1,
                "cost": cost,
                "weight": weight,
            }
        else:
            mat_entry["block_count"] += 1
            mat_entry["cost"] += cost
            mat_entry["weight"] += weight

        cat_name = block.category
        cat_entry = by_category.get(cat_name)
        if cat_entry is None:
            by_category[cat_name] = {
                "name": cat_name,
                "label": block.category_label,
                "block_count": 1,
                "cost": cost,
                "weight": weight,
            }
        else:
            cat_entry["block_count"] += 1
            cat_entry["cost"] += cost
            cat_entry["weight"] += weight

    material_rows = [
        {
            "name": row["name"],
            "block_count": row["block_count"],
            "cost": _round4(row["cost"]),
            "weight": _round4(row["weight"]),
        }
        for row in sorted(by_material.values(), key=lambda r: (-r["cost"], -r["block_count"], r["name"]))
    ]
    category_rows = [
        {
            "name": row["name"],
            "label": row["label"],
            "block_count": row["block_count"],
            "cost": _round4(row["cost"]),
            "weight": _round4(row["weight"]),
        }
        for row in sorted(by_category.values(), key=lambda r: (-r["cost"], -r["block_count"], r["name"]))
    ]

    returned = matched_blocks[:eff_limit]
    bd_maps: dict[int, dict[int, bytes]] = {}
    for block in returned:
        ci = block.construct_index
        if ci not in bd_maps:
            bd_maps[ci] = loaded.get_block_data_map(ci)

    returned_dicts = [
        {
            "construct_index": block.construct_index,
            "construct_name": block.construct_name,
            "block_index": block.block_index,
            "guid": block.guid,
            "display_name": block.display_name,
            "category": block.category,
            "material_group": block.material_group,
            "local_position": [
                int(block.local_position[0]),
                int(block.local_position[1]),
                int(block.local_position[2]),
            ],
            "world_center": [
                _round4(block.world_center[0]),
                _round4(block.world_center[1]),
                _round4(block.world_center[2]),
            ],
            "rotation_index": int(block.rotation_index),
            "color_index": int(block.color_index),
            "extents": _block_extents(block),
            "armour_class": _round4(block.armour_class),
            "health": _round4(block.health),
            "cost": _round4(block.cost),
            "roles": list(block.roles),
            "has_block_data": block.block_index in bd_maps[block.construct_index],
        }
        for block in returned
    ]

    return {
        "blueprint_id": loaded.blueprint_id,
        "name": str(loaded.scene.get("name") or ""),
        "space": space_norm,
        "construct_index": c_idx_filter,
        "bounds": {"min": [lo_x, lo_y, lo_z], "max": [hi_x, hi_y, hi_z]},
        "total_matched": total_matched,
        "returned_count": len(returned_dicts),
        "truncated": total_matched > len(returned_dicts),
        "summary": {
            "total_cost": _round4(total_cost),
            "total_weight": _round4(total_weight),
            "total_volume_voxels": total_volume_voxels,
            "by_material": material_rows,
            "by_category": category_rows,
        },
        "blocks": returned_dicts,
    }


def _armour_symbol_and_label(armour_class: float) -> tuple[str, str, float]:
    ac = _finite_float(armour_class, 0.0)
    if ac <= 0.0:
        return ("0", "AC 0 (Non-armour)", 0.0)
    if ac <= 8.0:
        return ("1", "AC 1-8 (Wood/Light)", ac)
    if ac <= 24.0:
        return ("2", "AC 9-24 (Stone/Glass)", ac)
    if ac <= 36.0:
        return ("3", "AC 25-36 (Alloy)", ac)
    if ac <= 48.0:
        return ("4", "AC 37-48 (Metal)", ac)
    if ac <= 60.0:
        return ("5", "AC 49-60 (Heavy Armour)", ac)
    return ("6", "AC 61+ (Ultra-Heavy)", ac)


def _role_symbol_and_label(roles: tuple[str, ...] | list[str]) -> tuple[str, str, int]:
    if "heart" in roles:
        return ("@", "Heart", 6)
    if "volatile" in roles or "volatile_explosive" in roles:
        return ("!", "Volatile", 5)
    if "weapon" in roles:
        return ("W", "Weapon", 4)
    if "engine" in roles:
        return ("E", "Engine", 3)
    if "armor" in roles:
        return ("#", "Armor", 2)
    return ("o", "Other", 1)


def _lint_symbol_and_label(severity_code: int) -> tuple[str, str, int]:
    if severity_code >= SEVERITY_CRITICAL:
        return ("X", "Critical", 4)
    if severity_code == SEVERITY_WARNING:
        return ("!", "Warning", 3)
    if severity_code == SEVERITY_INFO:
        return ("i", "Info", 2)
    return ("o", "Healthy", 1)


def _diff_symbol_and_label(status_code: int) -> tuple[str, str, int]:
    if status_code == STATUS_ADDED:
        return ("+", "Added", 4)
    if status_code == STATUS_MODIFIED:
        return ("~", "Modified", 3)
    if status_code == STATUS_REMOVED:
        return ("-", "Removed", 2)
    return ("=", "Unchanged", 1)


def _assign_dynamic_symbols(
    entries: dict[str, str | None],
    preferred_map: dict[str, str],
) -> dict[str, str]:
    """Assign collision-free single-character symbols for labels (`label -> preferred_key`)."""
    used: set[str] = {"."}
    assigned: dict[str, str] = {}

    sorted_labels = sorted(entries.keys())
    # Pass 1: preferred static symbols
    for label in sorted_labels:
        pref_key = entries[label]
        sym = preferred_map.get(pref_key) if pref_key is not None else None
        if sym is None:
            sym = preferred_map.get(label)
        if sym is not None and sym not in used:
            assigned[label] = sym
            used.add(sym)

    # Pass 2: deterministic fallback for remaining labels
    for label in sorted_labels:
        if label in assigned:
            continue
        chosen: str | None = None
        for ch in label.upper():
            if "A" <= ch <= "Z" and ch not in used:
                chosen = ch
                break
        if chosen is None:
            for ch in label.lower():
                if "a" <= ch <= "z" and ch not in used:
                    chosen = ch
                    break
        if chosen is None:
            for ch in _FALLBACK_SYMBOLS:
                if ch not in used:
                    chosen = ch
                    break
        if chosen is None:
            chosen = "?"
        assigned[label] = chosen
        used.add(chosen)

    return assigned


def _build_lint_severity_lookup(loaded_lint: LoadedLint) -> dict[tuple[int, int], int]:
    lint_inst = loaded_lint.scene.get("instances") or {}
    lint_sevs = lint_inst.get("lint_severities")
    if lint_sevs is None:
        lint_sevs = loaded_lint.lint_severities
    lint_c = lint_inst.get("construct_indices")
    lint_b = lint_inst.get("block_indices")
    sev_by_cb: dict[tuple[int, int], int] = {}
    if lint_c is not None and lint_b is not None and len(lint_c) == len(lint_b) == len(lint_sevs):
        for i in range(len(lint_sevs)):
            sev_by_cb[(int(lint_c[i]), int(lint_b[i]))] = int(lint_sevs[i])
    else:
        for i, (ci, bi) in enumerate(loaded_lint.instance_to_cb):
            if i < len(lint_sevs):
                sev_by_cb[(int(ci), int(bi))] = int(lint_sevs[i])
    return sev_by_cb


def _slice_bounds_3d(
    axis_norm: str,
    coord_int: int,
    lo_u: int,
    hi_u: int,
    lo_v: int,
    hi_v: int,
) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    if axis_norm == "y":
        return ((lo_u, coord_int, lo_v), (hi_u, coord_int, hi_v))
    if axis_norm == "x":
        return ((coord_int, lo_v, lo_u), (coord_int, hi_v, hi_u))
    return ((lo_u, lo_v, coord_int), (hi_u, hi_v, coord_int))


def query_slice(
    loaded: LoadedBlueprint,
    *,
    axis: str = "y",
    coord: int = 0,
    construct_index: int | None = None,
    min_u: int | None = None,
    max_u: int | None = None,
    min_v: int | None = None,
    max_v: int | None = None,
    legend_mode: str = "material",
    loaded_diff: LoadedDiff | None = None,
    loaded_lint: LoadedLint | None = None,
    include_decorations: bool = False,
) -> dict[str, Any]:
    """Extract a 2D ASCII cross-section grid + legend on a world coordinate plane."""
    if not isinstance(axis, str):
        raise ValueError(f"Invalid axis: {axis!r}; expected one of {VALID_AXES}")
    axis_norm = axis.strip().lower()
    if axis_norm not in VALID_AXES:
        raise ValueError(f"Invalid axis: {axis!r}; expected one of {VALID_AXES}")

    coord_int = _validate_int(coord, "coord")
    c_idx_filter = _validate_construct_index(loaded, construct_index)

    lo_u = _validate_optional_int(min_u, "min_u")
    hi_u = _validate_optional_int(max_u, "max_u")
    lo_v = _validate_optional_int(min_v, "min_v")
    hi_v = _validate_optional_int(max_v, "max_v")

    if lo_u is not None and hi_u is not None and lo_u > hi_u:
        lo_u, hi_u = hi_u, lo_u
    if lo_v is not None and hi_v is not None and lo_v > hi_v:
        lo_v, hi_v = hi_v, lo_v

    if lo_u is not None and hi_u is not None and (hi_u - lo_u + 1) > MAX_SLICE_GRID_DIM:
        raise ValueError(
            f"Slice width {hi_u - lo_u + 1} exceeds MAX_SLICE_GRID_DIM={MAX_SLICE_GRID_DIM}; "
            "specify a narrower crop window using min_u and max_u"
        )
    if lo_v is not None and hi_v is not None and (hi_v - lo_v + 1) > MAX_SLICE_GRID_DIM:
        raise ValueError(
            f"Slice height {hi_v - lo_v + 1} exceeds MAX_SLICE_GRID_DIM={MAX_SLICE_GRID_DIM}; "
            "specify a narrower crop window using min_v and max_v"
        )

    if not isinstance(legend_mode, str):
        raise ValueError(f"Invalid legend_mode: {legend_mode!r}; expected one of {VALID_LEGEND_MODES}")
    mode_norm = legend_mode.strip().lower()
    if mode_norm not in VALID_LEGEND_MODES:
        raise ValueError(f"Invalid legend_mode: {legend_mode!r}; expected one of {VALID_LEGEND_MODES}")

    if mode_norm == "diff":
        if loaded_diff is None:
            raise ValueError("legend_mode='diff' requires loaded_diff")
        diff_base_id = (loaded_diff.scene.get("base") or {}).get("blueprint_id")
        diff_target_id = (loaded_diff.scene.get("target") or {}).get("blueprint_id")
        if loaded.blueprint_id not in (diff_base_id, diff_target_id):
            raise ValueError(
                f"loaded_diff ({loaded_diff.diff_id}) does not match blueprint {loaded.blueprint_id}; "
                "recompute diff for the current blueprint revision."
            )
    if mode_norm == "lint":
        if loaded_lint is None:
            raise ValueError("legend_mode='lint' requires loaded_lint")
        lint_bp_id = loaded_lint.scene.get("blueprint_id")
        if lint_bp_id != loaded.blueprint_id:
            raise ValueError(
                f"loaded_lint ({loaded_lint.lint_id}) belongs to blueprint {lint_bp_id}, not {loaded.blueprint_id}; "
                "recompute lint for the current blueprint revision."
            )

    slice_idx, u_idx, v_idx, u_axis_name, v_axis_name, world_normal = _AXIS_CONFIG[axis_norm]
    inc_deco = bool(include_decorations)
    has_full_crop = lo_u is not None and hi_u is not None and lo_v is not None and hi_v is not None
    crop_box: tuple[tuple[int, int, int], tuple[int, int, int]] | None = None
    if has_full_crop:
        assert lo_u is not None and hi_u is not None and lo_v is not None and hi_v is not None
        crop_box = _slice_bounds_3d(axis_norm, coord_int, lo_u, hi_u, lo_v, hi_v)

    # Cell payload: (priority_tuple, static_symbol_or_None, label, preferred_key_or_None)
    cells: dict[tuple[int, int], tuple[tuple[Any, ...], str | None, str, str | None]] = {}

    def _put_cell(
        u: int,
        v: int,
        priority: tuple[Any, ...],
        symbol: str | None,
        label: str,
        pref_key: str | None,
    ) -> None:
        if lo_u is not None and u < lo_u:
            return
        if hi_u is not None and u > hi_u:
            return
        if lo_v is not None and v < lo_v:
            return
        if hi_v is not None and v > hi_v:
            return
        prev = cells.get((u, v))
        if prev is None or priority > prev[0]:
            cells[(u, v)] = (priority, symbol, label, pref_key)

    if mode_norm == "diff":
        assert loaded_diff is not None
        diff_scene = loaded_diff.scene
        diff_inst = diff_scene.get("instances") or {}
        diff_statuses: list[int] = diff_inst.get("diff_statuses") or []
        diff_c_indices: list[int] = diff_inst.get("construct_indices") or []
        diff_constructs: list[dict[str, Any]] = diff_scene.get("constructs") or []
        diff_details = loaded_diff.block_details

        allowed_diff_c: set[int] | None = None
        if c_idx_filter is not None:
            base_id = (diff_scene.get("base") or {}).get("blueprint_id")
            target_id = (diff_scene.get("target") or {}).get("blueprint_id")
            match_base = loaded.blueprint_id == base_id and loaded.blueprint_id != target_id
            allowed_diff_c = set()
            for cd in (diff_scene.get("summary") or {}).get("construct_diffs") or []:
                key = "construct_index_a" if match_base else "construct_index_b"
                if cd.get(key) == c_idx_filter:
                    allowed_diff_c.add(int(cd["diff_construct_index"]))

        diff_transforms: dict[int, tuple[Vec3, Quat]] = {}
        diff_plane_params: dict[int, tuple[float, float, float, float, float]] = {}
        diff_crop_aabbs: dict[int, tuple[float, float, float, float, float, float]] = {}
        for dc in diff_constructs:
            dc_idx = int(dc["index"])
            w_pos = parse_vec3(dc.get("world_position"), default=IDENTITY_POS)
            w_rot = quat_normalize(parse_quat(dc.get("world_rotation"), default=IDENTITY_ROT))
            diff_transforms[dc_idx] = (w_pos, w_rot)
            diff_plane_params[dc_idx] = _plane_local_params(world_normal, w_pos, w_rot)
            if crop_box is not None:
                diff_crop_aabbs[dc_idx] = _inverse_transform_aabb(crop_box[0], crop_box[1], w_pos, w_rot)

        n_diff = min(len(diff_details), len(diff_statuses), len(diff_c_indices))
        for i in range(n_diff):
            dc_idx = int(diff_c_indices[i])
            if allowed_diff_c is not None and dc_idx not in allowed_diff_c:
                continue

            detail = diff_details[i]
            blk = detail.target_block if detail.target_block is not None else detail.base_block
            if blk is None:
                continue
            roles = blk.get("roles") or ()
            is_deco = "decoration" in roles
            if not inc_deco and is_deco:
                continue

            ap = detail.aligned_position
            lx, ly, lz = int(ap[0]), int(ap[1]), int(ap[2])
            sn = blk.get("size_neg") or [0, 0, 0]
            sp = blk.get("size_pos") or [0, 0, 0]
            reach = _block_max_reach(sn, sp)

            w_pos, w_rot = diff_transforms.get(dc_idx, (IDENTITY_POS, IDENTITY_ROT))
            if crop_box is not None and dc_idx in diff_crop_aabbs:
                q_min_x, q_min_y, q_min_z, q_max_x, q_max_y, q_max_z = diff_crop_aabbs[dc_idx]
                if (
                    lx + reach < q_min_x
                    or lx - reach > q_max_x
                    or ly + reach < q_min_y
                    or ly - reach > q_max_y
                    or lz + reach < q_min_z
                    or lz - reach > q_max_z
                ):
                    continue
            else:
                nx, ny, nz, d0, l1_norm = diff_plane_params.get(
                    dc_idx, (world_normal[0], world_normal[1], world_normal[2], 0.0, 1.0)
                )
                proj = d0 + nx * lx + ny * ly + nz * lz
                if abs(proj - coord_int) > l1_norm * reach + 0.6:
                    continue

            status_code = int(diff_statuses[i])
            sym, label, prio_val = _diff_symbol_and_label(status_code)
            priority = (0 if is_deco else 1, prio_val, _finite_float(blk.get("armour_class"), 0.0))

            proxy = _VoxelBlockProxy(
                local_position=[lx, ly, lz],
                size_neg=[int(sn[0]), int(sn[1]), int(sn[2])],
                size_pos=[int(sp[0]), int(sp[1]), int(sp[2])],
                rotation_index=int(blk.get("rotation_index", 0)),
            )
            for vx, vy, vz in block_world_voxels(proxy, w_pos, w_rot):  # type: ignore[arg-type]
                voxel = (vx, vy, vz)
                if voxel[slice_idx] == coord_int:
                    _put_cell(voxel[u_idx], voxel[v_idx], priority, sym, label, None)
    else:
        transforms = get_construct_world_transforms(loaded)
        sev_by_cb: dict[tuple[int, int], int] = (
            _build_lint_severity_lookup(loaded_lint)
            if mode_norm == "lint" and loaded_lint is not None
            else {}
        )
        target_constructs = (
            [c_idx_filter]
            if c_idx_filter is not None
            else list(range(len(loaded.construct_blocks)))
        )

        def _classify_block(
            c_idx: int,
            b_idx: int,
            *,
            material_group: str,
            category_val: str,
            category_label: str,
            armour_class: float,
            roles: tuple[str, ...] | list[str],
            is_deco: bool,
        ) -> tuple[tuple[Any, ...], str | None, str, str | None]:
            non_deco = 0 if is_deco else 1
            ac = _finite_float(armour_class, 0.0)
            if mode_norm == "material":
                lbl = material_group or "Unknown"
                is_armor_flag = 1 if "armor" in roles else 0
                return ((non_deco, ac, is_armor_flag), None, lbl, lbl)
            if mode_norm == "armour":
                sym, lbl, ac_val = _armour_symbol_and_label(ac)
                return ((non_deco, ac_val), sym, lbl, None)
            if mode_norm == "category":
                lbl = category_label or category_val or "Unknown"
                return ((non_deco, ac), None, lbl, category_val)
            if mode_norm == "role":
                sym, lbl, prio = _role_symbol_and_label(roles)
                return ((non_deco, prio, ac), sym, lbl, None)
            # lint
            sev = sev_by_cb.get((c_idx, b_idx), SEVERITY_OK)
            sym, lbl, prio = _lint_symbol_and_label(sev)
            return ((non_deco, prio, ac), sym, lbl, None)

        for c_idx in target_constructs:
            blocks = loaded.construct_blocks[c_idx]
            if not blocks:
                continue

            world_pos, world_rot = transforms[c_idx]
            is_id = _is_identity_transform(world_pos, world_rot)
            nx, ny, nz, d0, l1_norm = _plane_local_params(world_normal, world_pos, world_rot)
            local_aabb = (
                _inverse_transform_aabb(crop_box[0], crop_box[1], world_pos, world_rot)
                if crop_box is not None
                else None
            )

            if isinstance(blocks, ConstructBlockList):
                palette = blocks.item_palette
                pal_is_deco = ["decoration" in desc.roles_t for desc in palette]
                pal_allowed = [True if inc_deco else (not d) for d in pal_is_deco]
                if not any(pal_allowed):
                    continue
                pal_reach = [_block_max_reach(desc.size_neg_t, desc.size_pos_t) for desc in palette]
                pal_unit = [desc.is_unit_cube for desc in palette]

                soa_pi = blocks.item_palette_indices
                soa_px = blocks.local_px
                soa_py = blocks.local_py
                soa_pz = blocks.local_pz
                n = len(blocks)

                for b_idx in range(n):
                    p_idx = soa_pi[b_idx]
                    if not pal_allowed[p_idx]:
                        continue
                    reach = pal_reach[p_idx]
                    lx = soa_px[b_idx]
                    ly = soa_py[b_idx]
                    lz = soa_pz[b_idx]

                    if local_aabb is not None:
                        q_min_x, q_min_y, q_min_z, q_max_x, q_max_y, q_max_z = local_aabb
                        if (
                            lx + reach < q_min_x
                            or lx - reach > q_max_x
                            or ly + reach < q_min_y
                            or ly - reach > q_max_y
                            or lz + reach < q_min_z
                            or lz - reach > q_max_z
                        ):
                            continue
                    elif is_id:
                        l_coord = lx if slice_idx == 0 else (ly if slice_idx == 1 else lz)
                        if abs(l_coord - coord_int) > reach:
                            continue
                    else:
                        proj = d0 + nx * lx + ny * ly + nz * lz
                        if abs(proj - coord_int) > l1_norm * reach + 0.6:
                            continue

                    desc = palette[p_idx]
                    prio, sym, lbl, pref_key = _classify_block(
                        c_idx,
                        b_idx,
                        material_group=desc.material_group,
                        category_val=desc.category,
                        category_label=desc.category_label,
                        armour_class=desc.armour_class,
                        roles=desc.roles_t,
                        is_deco=pal_is_deco[p_idx],
                    )

                    if is_id and pal_unit[p_idx]:
                        voxel = (int(lx), int(ly), int(lz))
                        if voxel[slice_idx] == coord_int:
                            _put_cell(voxel[u_idx], voxel[v_idx], prio, sym, lbl, pref_key)
                    else:
                        block = blocks[b_idx]
                        for vx, vy, vz in block_world_voxels(block, world_pos, world_rot):
                            voxel = (vx, vy, vz)
                            if voxel[slice_idx] == coord_int:
                                _put_cell(voxel[u_idx], voxel[v_idx], prio, sym, lbl, pref_key)
            else:
                for b_idx, block in enumerate(blocks):
                    is_deco = "decoration" in block.roles
                    if not inc_deco and is_deco:
                        continue
                    reach = _block_max_reach(block.size_neg, block.size_pos)
                    lx = int(block.local_position[0])
                    ly = int(block.local_position[1])
                    lz = int(block.local_position[2])

                    if local_aabb is not None:
                        q_min_x, q_min_y, q_min_z, q_max_x, q_max_y, q_max_z = local_aabb
                        if (
                            lx + reach < q_min_x
                            or lx - reach > q_max_x
                            or ly + reach < q_min_y
                            or ly - reach > q_max_y
                            or lz + reach < q_min_z
                            or lz - reach > q_max_z
                        ):
                            continue
                    elif is_id:
                        l_coord = lx if slice_idx == 0 else (ly if slice_idx == 1 else lz)
                        if abs(l_coord - coord_int) > reach:
                            continue
                    else:
                        proj = d0 + nx * lx + ny * ly + nz * lz
                        if abs(proj - coord_int) > l1_norm * reach + 0.6:
                            continue

                    prio, sym, lbl, pref_key = _classify_block(
                        c_idx,
                        b_idx,
                        material_group=block.material_group,
                        category_val=block.category,
                        category_label=block.category_label,
                        armour_class=block.armour_class,
                        roles=block.roles,
                        is_deco=is_deco,
                    )
                    for vx, vy, vz in block_world_voxels(block, world_pos, world_rot):
                        voxel = (vx, vy, vz)
                        if voxel[slice_idx] == coord_int:
                            _put_cell(voxel[u_idx], voxel[v_idx], prio, sym, lbl, pref_key)

    # Resolve final grid bounds
    if not cells:
        if lo_u is None and hi_u is None and lo_v is None and hi_v is None:
            return {
                "blueprint_id": loaded.blueprint_id,
                "name": str(loaded.scene.get("name") or ""),
                "axis": axis_norm,
                "coord": coord_int,
                "construct_index": c_idx_filter,
                "legend_mode": mode_norm,
                "u_axis": u_axis_name,
                "v_axis": v_axis_name,
                "u_range": [0, 0],
                "v_range": [0, 0],
                "width": 0,
                "height": 0,
                "occupied_cells": 0,
                "legend": {".": "Air / Empty"},
                "rows": [],
                "ascii_grid": "",
                "counts": {},
            }
        eff_min_u = lo_u if lo_u is not None else (hi_u if hi_u is not None else 0)
        eff_max_u = hi_u if hi_u is not None else eff_min_u
        eff_min_v = lo_v if lo_v is not None else (hi_v if hi_v is not None else 0)
        eff_max_v = hi_v if hi_v is not None else eff_min_v
    else:
        auto_min_u = min(u for u, _ in cells)
        auto_max_u = max(u for u, _ in cells)
        auto_min_v = min(v for _, v in cells)
        auto_max_v = max(v for _, v in cells)

        eff_min_u = lo_u if lo_u is not None else auto_min_u
        eff_max_u = hi_u if hi_u is not None else auto_max_u
        eff_min_v = lo_v if lo_v is not None else auto_min_v
        eff_max_v = hi_v if hi_v is not None else auto_max_v

        if eff_min_u > eff_max_u:
            eff_min_u, eff_max_u = eff_max_u, eff_min_u
        if eff_min_v > eff_max_v:
            eff_min_v, eff_max_v = eff_max_v, eff_min_v

    width = eff_max_u - eff_min_u + 1
    height = eff_max_v - eff_min_v + 1
    if width > MAX_SLICE_GRID_DIM or height > MAX_SLICE_GRID_DIM:
        raise ValueError(
            f"Slice grid dimensions ({width}x{height}) exceed MAX_SLICE_GRID_DIM={MAX_SLICE_GRID_DIM}; "
            "specify a crop window using min_u, max_u, min_v, max_v"
        )

    # Resolve symbols for dynamic modes (material, category)
    dynamic_sym_map: dict[str, str] = {}
    if mode_norm in ("material", "category"):
        label_prefs: dict[str, str | None] = {}
        for _, sym, lbl, pref_key in cells.values():
            if sym is None and lbl not in label_prefs:
                label_prefs[lbl] = pref_key
        preferred_table = _MATERIAL_SYMBOLS if mode_norm == "material" else _CATEGORY_SYMBOLS
        dynamic_sym_map = _assign_dynamic_symbols(label_prefs, preferred_table)

    # Build grid rows (max_v down to min_v -> Top-Up / Bow-Up orientation)
    rows: list[dict[str, Any]] = []
    counts_raw: dict[str, int] = {}
    sym_to_label: dict[str, str] = {}
    occupied_cells = 0

    for v in range(eff_max_v, eff_min_v - 1, -1):
        chars: list[str] = []
        for u in range(eff_min_u, eff_max_u + 1):
            cell = cells.get((u, v))
            if cell is None:
                chars.append(".")
                continue
            _, static_sym, lbl, _ = cell
            ch = static_sym if static_sym is not None else dynamic_sym_map[lbl]
            chars.append(ch)
            occupied_cells += 1
            counts_raw[lbl] = counts_raw.get(lbl, 0) + 1
            sym_to_label[ch] = lbl
        rows.append({"v": v, "line": "".join(chars)})

    legend: dict[str, str] = {".": "Air / Empty"}
    for ch, lbl in sorted(sym_to_label.items(), key=lambda kv: (-counts_raw.get(kv[1], 0), kv[0])):
        legend[ch] = lbl

    counts = {
        lbl: cnt
        for lbl, cnt in sorted(counts_raw.items(), key=lambda kv: (-kv[1], kv[0]))
    }

    return {
        "blueprint_id": loaded.blueprint_id,
        "name": str(loaded.scene.get("name") or ""),
        "axis": axis_norm,
        "coord": coord_int,
        "construct_index": c_idx_filter,
        "legend_mode": mode_norm,
        "u_axis": u_axis_name,
        "v_axis": v_axis_name,
        "u_range": [eff_min_u, eff_max_u],
        "v_range": [eff_min_v, eff_max_v],
        "width": width,
        "height": height,
        "occupied_cells": occupied_cells,
        "legend": legend,
        "rows": rows,
        "ascii_grid": "\n".join(row["line"] for row in rows),
        "counts": counts,
    }
