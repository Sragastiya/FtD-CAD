"""D20 Part 2: Prefab & subobject validation, transform, and stamping planner."""

from __future__ import annotations

import copy
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .catalog import Catalog, CatalogItem
from .rotations import (
    BLR_MATRICES,
    Quat,
    Vec3,
    blr_matrix,
    blr_quaternion,
    mat_apply,
    mirror_blr,
    quat_mul,
    quat_normalize,
)
from .serializer import (
    decode_block_data_records,
    decode_block_states,
    format_sc_local_position,
    format_sc_local_rotation,
    normalize_sc_local_rotation,
)

if TYPE_CHECKING:
    from .editor import _ConstructOccupancy

VALID_PLACE_MODES: tuple[str, ...] = ("auto", "stamp_blocks", "attach_subconstruct")
VALID_COLLISION_MODES: tuple[str, ...] = ("error", "skip", "overwrite")
MAX_PREFAB_STAMP_BLOCKS: int = 20000
MAX_PREFAB_CONSTRUCTS: int = 512
MAX_PREFAB_DEPTH: int = 64

_UNIT_QUATERNION_TOLERANCE = 1e-3
_MAX_ABS_BLOCK_INT = (1 << 31) - 1

_BLR_MAT_TO_IDX: dict[tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]], int] = {
    m: idx for idx, m in enumerate(BLR_MATRICES)
}


class PrefabStampError(ValueError):
    """Raised when prefab placement parameters, payloads, or collisions are invalid."""


@dataclass(slots=True)
class PlannedStampBlock:
    """One root block prepared for atomic stamping into the target construct."""

    guid: str | None
    raw_block_id: int
    position: tuple[int, int, int]
    rotation_index: int
    color_index: int
    state: str
    block_data: bytes | None
    string_data_entries: list[str] | None
    bp1: str | None
    bp2: str | None
    had_block_data: bool


@dataclass(slots=True)
class PlannedAttachedSC:
    """One SC construct node prepared for atomic attachment into `ws._constructs`."""

    node: dict[str, Any]
    source_item_dict: dict[str, str]
    parent_offset: int | None  # None -> direct child of target construct; else index < i in attached_scs
    name: str
    item_guid: str | None
    persistent_index: int
    local_position: Vec3
    local_rotation: Quat
    block_count: int
    block_data_count: int


@dataclass(slots=True)
class PrefabPlacementPlan:
    """Complete, pre-validated placement plan ready for atomic workspace execution."""

    resolved_mode: str
    resolved_name: str
    rot_index: int
    mirror_x: bool
    position: tuple[int, int, int]
    collision_mode: str
    preserve_block_data: bool
    total_prefab_blocks: int
    stamp_blocks: list[PlannedStampBlock]
    attached_scs: list[PlannedAttachedSC]
    overwrite_delete_slots: list[int]
    skipped_count: int
    block_data_preserved_count: int
    block_data_warning_count: int
    warning: str | None


def _require_strict_int(value: Any, label: str) -> int:
    if isinstance(value, bool):
        raise PrefabStampError(f"{label} must be an integer, not boolean")
    if isinstance(value, int):
        if value < -_MAX_ABS_BLOCK_INT - 1 or value > _MAX_ABS_BLOCK_INT:
            raise PrefabStampError(f"{label} out of 32-bit integer range: {value!r}")
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise PrefabStampError(f"{label} must be finite, got {value!r}")
        if value.is_integer():
            try:
                ival = int(value)
            except OverflowError as exc:
                raise PrefabStampError(f"{label} integer overflow: {value!r}") from exc
            if ival < -_MAX_ABS_BLOCK_INT - 1 or ival > _MAX_ABS_BLOCK_INT:
                raise PrefabStampError(f"{label} out of 32-bit integer range: {value!r}")
            return ival
    raise PrefabStampError(f"{label} must be an integer, got {value!r}")


def _require_strict_block_int(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise PrefabStampError(f"{label} must be an integer, got {value!r}")
    if value < -_MAX_ABS_BLOCK_INT - 1 or value > _MAX_ABS_BLOCK_INT:
        raise PrefabStampError(f"{label} out of 32-bit integer range: {value!r}")
    return value


def _require_strict_bool(value: Any, label: str) -> bool:
    if isinstance(value, bool):
        return value
    raise PrefabStampError(f"{label} must be a boolean, got {type(value).__name__}")


def _require_position(raw: Any, label: str = "position") -> tuple[int, int, int]:
    if not isinstance(raw, (list, tuple)) or len(raw) != 3:
        raise PrefabStampError(f"{label} must be a 3-element integer coordinate")
    return (
        _require_strict_int(raw[0], f"{label}[0]"),
        _require_strict_int(raw[1], f"{label}[1]"),
        _require_strict_int(raw[2], f"{label}[2]"),
    )


def _require_choice(value: Any, choices: tuple[str, ...], label: str) -> str:
    if not isinstance(value, str):
        raise PrefabStampError(f"{label} must be a string, got {type(value).__name__}")
    normalized = value.strip().lower()
    if normalized not in choices:
        raise PrefabStampError(f"{label} must be one of {choices}, got {value!r}")
    return normalized


def _resolve_rotation_index(yaw: Any, rotation_index: Any) -> int:
    resolved_yaw: int | None = None
    resolved_rot: int | None = None

    if yaw is not None:
        resolved_yaw = _require_strict_int(yaw, "yaw")
        if resolved_yaw < 0 or resolved_yaw > 3:
            raise PrefabStampError(f"yaw must be in 0..3, got {resolved_yaw}")

    if rotation_index is not None:
        resolved_rot = _require_strict_int(rotation_index, "rotation_index")
        if resolved_rot < 0 or resolved_rot > 23:
            raise PrefabStampError(f"rotation_index must be in 0..23, got {resolved_rot}")

    if resolved_yaw is not None and resolved_rot is not None:
        if resolved_rot != resolved_yaw:
            raise PrefabStampError(
                f"Incompatible yaw ({resolved_yaw}) and rotation_index ({resolved_rot}); "
                "specify only one or ensure rotation_index == yaw."
            )
        return resolved_rot
    if resolved_rot is not None:
        return resolved_rot
    if resolved_yaw is not None:
        return resolved_yaw
    return 0


def _parse_finite_vec(raw: Any, count: int, default: list[float], label: str) -> list[float]:
    if raw is None:
        return list(default)
    if isinstance(raw, str):
        parts = raw.split(",")
        if len(parts) != count:
            raise PrefabStampError(f"Malformed {label}: expected {count} comma-separated values")
        try:
            vals = [float(p) for p in parts]
        except ValueError as exc:
            raise PrefabStampError(f"Malformed {label}: {exc}") from exc
    elif isinstance(raw, (list, tuple)):
        if len(raw) != count:
            raise PrefabStampError(f"Malformed {label}: expected {count} values")
        vals = []
        for item in raw:
            if isinstance(item, bool):
                raise PrefabStampError(f"Malformed {label}: boolean values are not allowed")
            try:
                vals.append(float(item))
            except (TypeError, ValueError) as exc:
                raise PrefabStampError(f"Malformed {label}: {exc}") from exc
    elif isinstance(raw, dict):
        keys = ("x", "y", "z") if count == 3 else ("x", "y", "z", "w")
        vals = []
        for i, k in enumerate(keys):
            item = raw.get(k, default[i])
            if isinstance(item, bool):
                raise PrefabStampError(f"Malformed {label}: boolean values are not allowed")
            try:
                vals.append(float(item))
            except (TypeError, ValueError) as exc:
                raise PrefabStampError(f"Malformed {label}: {exc}") from exc
    else:
        raise PrefabStampError(f"Malformed {label} of type {type(raw).__name__}")

    if not all(math.isfinite(v) for v in vals):
        raise PrefabStampError(f"{label} contains non-finite values")
    return vals


def _parse_int_block_pos(raw: Any, idx: int) -> tuple[int, int, int]:
    if isinstance(raw, str):
        parts = raw.split(",")
        if len(parts) == 3:
            try:
                coords = (int(parts[0]), int(parts[1]), int(parts[2]))
            except ValueError:
                coords = None
            if coords is not None:
                for axis_i, c in enumerate(coords):
                    if c < -_MAX_ABS_BLOCK_INT - 1 or c > _MAX_ABS_BLOCK_INT:
                        raise PrefabStampError(f"BLP[{idx}][{axis_i}] out of 32-bit integer range: {c!r}")
                return coords
    vals = _parse_finite_vec(raw, 3, [0.0, 0.0, 0.0], f"BLP[{idx}]")
    try:
        coords_out = (int(round(vals[0])), int(round(vals[1])), int(round(vals[2])))
    except OverflowError as exc:
        raise PrefabStampError(f"BLP[{idx}] coordinate overflow") from exc
    for axis_i, c in enumerate(coords_out):
        if c < -_MAX_ABS_BLOCK_INT - 1 or c > _MAX_ABS_BLOCK_INT:
            raise PrefabStampError(f"BLP[{idx}][{axis_i}] out of 32-bit integer range: {c!r}")
    return coords_out


def _parse_persistent_index(raw: Any) -> int:
    if raw is None:
        return -1
    if isinstance(raw, bool):
        raise PrefabStampError("PersistentSubObjectIndex must be an integer, not boolean")
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        try:
            return int(raw.strip())
        except ValueError as exc:
            raise PrefabStampError(f"Malformed PersistentSubObjectIndex: {exc}") from exc
    raise PrefabStampError(f"PersistentSubObjectIndex must be an integer, got {type(raw).__name__}")


def _is_unit_quat_vec(q: Sequence[float]) -> bool:
    return abs(sum(float(c) * float(c) for c in q) - 1.0) <= _UNIT_QUATERNION_TOLERANCE


def compose_blr(outer_blr: int, inner_blr: int) -> int:
    """Return the exact BLR index (`0..23`) of `R(outer_blr) @ R(inner_blr)`."""
    a = blr_matrix(outer_blr)
    b = blr_matrix(inner_blr)
    prod = (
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
    return _BLR_MAT_TO_IDX[prod]


def _rotated_offset_bounds(
    item: CatalogItem | None,
    blr: int,
) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    if item is None:
        return (0, 0, 0), (0, 0, 0)
    snx, sny, snz = -int(item.size_neg[0]), -int(item.size_neg[1]), -int(item.size_neg[2])
    spx, spy, spz = int(item.size_pos[0]), int(item.size_pos[1]), int(item.size_pos[2])
    if snx == 0 and sny == 0 and snz == 0 and spx == 0 and spy == 0 and spz == 0:
        return (0, 0, 0), (0, 0, 0)
    rm = blr_matrix(blr)
    min_o = (
        min(rm[0][0] * snx, rm[0][0] * spx) + min(rm[0][1] * sny, rm[0][1] * spy) + min(rm[0][2] * snz, rm[0][2] * spz),
        min(rm[1][0] * snx, rm[1][0] * spx) + min(rm[1][1] * sny, rm[1][1] * spy) + min(rm[1][2] * snz, rm[1][2] * spz),
        min(rm[2][0] * snx, rm[2][0] * spx) + min(rm[2][1] * sny, rm[2][1] * spy) + min(rm[2][2] * snz, rm[2][2] * spz),
    )
    max_o = (
        max(rm[0][0] * snx, rm[0][0] * spx) + max(rm[0][1] * sny, rm[0][1] * spy) + max(rm[0][2] * snz, rm[0][2] * spz),
        max(rm[1][0] * snx, rm[1][0] * spx) + max(rm[1][1] * sny, rm[1][1] * spy) + max(rm[1][2] * snz, rm[1][2] * spz),
        max(rm[2][0] * snx, rm[2][0] * spx) + max(rm[2][1] * sny, rm[2][1] * spy) + max(rm[2][2] * snz, rm[2][2] * spz),
    )
    return min_o, max_o


def mirror_block_local_x(
    catalog: Catalog,
    guid: str | None,
    pos: tuple[int, int, int],
    blr: int,
) -> tuple[str | None, tuple[int, int, int], int]:
    """Mirror a block across local `X = 0` with chiral GUID swap and exact integer multi-voxel anchor shift."""
    safe_blr = blr if 0 <= blr < 24 else 0
    item = catalog.get(guid) if guid else None
    new_blr = mirror_blr(safe_blr, "x", "x")

    if item is not None and item.mirror_lateral_guid and catalog.get(item.mirror_lateral_guid) is not None:
        new_guid: str | None = item.mirror_lateral_guid
        new_item: CatalogItem | None = catalog.get(new_guid)
    else:
        new_guid = guid
        new_item = item

    src_min_o, src_max_o = _rotated_offset_bounds(item, safe_blr)
    src_min = (pos[0] + src_min_o[0], pos[1] + src_min_o[1], pos[2] + src_min_o[2])
    src_max = (pos[0] + src_max_o[0], pos[1] + src_max_o[1], pos[2] + src_max_o[2])

    # Reflect occupied bounding box across X = 0: (x, y, z) -> (-x, y, z).
    mir_min = (-src_max[0], src_min[1], src_min[2])

    new_min_o, _ = _rotated_offset_bounds(new_item, new_blr)
    new_pos = (
        mir_min[0] - new_min_o[0],
        mir_min[1] - new_min_o[1],
        mir_min[2] - new_min_o[2],
    )
    return new_guid, new_pos, new_blr


def transform_block_for_stamp(
    catalog: Catalog,
    guid: str | None,
    pos: tuple[int, int, int],
    blr: int,
    *,
    position: tuple[int, int, int],
    rot_index: int,
    mirror_x: bool,
) -> tuple[str | None, tuple[int, int, int], int]:
    """Transform a prefab block by optional local X-mirror, rigid BLR rotation, and integer offset."""
    cur_guid = guid
    cur_pos = pos
    cur_blr = blr if 0 <= blr < 24 else 0

    if mirror_x:
        cur_guid, cur_pos, cur_blr = mirror_block_local_x(catalog, cur_guid, cur_pos, cur_blr)

    rm = blr_matrix(rot_index)
    rx = rm[0][0] * cur_pos[0] + rm[0][1] * cur_pos[1] + rm[0][2] * cur_pos[2]
    ry = rm[1][0] * cur_pos[0] + rm[1][1] * cur_pos[1] + rm[1][2] * cur_pos[2]
    rz = rm[2][0] * cur_pos[0] + rm[2][1] * cur_pos[1] + rm[2][2] * cur_pos[2]

    final_pos = (position[0] + rx, position[1] + ry, position[2] + rz)
    final_blr = compose_blr(rot_index, cur_blr)
    return cur_guid, final_pos, final_blr


def _mirror_quat_x(q: Quat) -> Quat:
    """Conjugate rotation quaternion `q` by X-reflection: `M_x @ R(q) @ M_x`."""
    return quat_normalize((q[0], -q[1], -q[2], q[3]))


def resolve_place_mode(
    prefab_raw: dict[str, Any],
    *,
    mode: str = "auto",
    source_kind: str = "prefab",
) -> str:
    """Resolve `mode='auto'` using `inspect_prefab_bytes` / `recommended_place_mode` semantics."""
    resolved = _require_choice(mode, VALID_PLACE_MODES, "mode")
    if resolved in ("stamp_blocks", "attach_subconstruct"):
        return resolved

    bp = prefab_raw.get("Blueprint")
    if not isinstance(bp, dict):
        raise PrefabStampError("Prefab JSON must contain a 'Blueprint' object")
    norm_kind = source_kind.strip().lower() if isinstance(source_kind, str) else "prefab"
    pid = _parse_persistent_index(bp.get("PersistentSubObjectIndex"))
    lrot = _parse_finite_vec(bp.get("LocalRotation"), 4, [0.0, 0.0, 0.0, 0.0], "LocalRotation")

    if norm_kind == "subobject" or (pid > 0 and _is_unit_quat_vec(lrot)):
        return "attach_subconstruct"
    return "stamp_blocks"


def _validate_node_block_arrays(node: dict[str, Any], label: str) -> int:
    block_ids = node.get("BlockIds")
    if block_ids is not None and not isinstance(block_ids, list):
        raise PrefabStampError(f"{label} 'BlockIds' must be a list")
    count = len(block_ids) if isinstance(block_ids, list) else 0

    blp_raw = node.get("BLP")
    if blp_raw is not None and not isinstance(blp_raw, list):
        raise PrefabStampError(f"{label} 'BLP' must be a list")
    blp_list = blp_raw if isinstance(blp_raw, list) else []

    blr_raw = node.get("BLR")
    if blr_raw is not None and not isinstance(blr_raw, list):
        raise PrefabStampError(f"{label} 'BLR' must be a list")
    blr_list = blr_raw if isinstance(blr_raw, list) else []

    bci_raw = node.get("BCI")
    if bci_raw is not None and not isinstance(bci_raw, list):
        raise PrefabStampError(f"{label} 'BCI' must be a list")
    bci_list = bci_raw if isinstance(bci_raw, list) else []

    for idx in range(count):
        _require_strict_block_int(block_ids[idx], f"{label}.BlockIds[{idx}]")
        if idx < len(blp_list):
            _parse_int_block_pos(blp_list[idx], idx)
        if idx < len(blr_list):
            _require_strict_block_int(blr_list[idx], f"{label}.BLR[{idx}]")
        if idx < len(bci_list):
            _require_strict_block_int(bci_list[idx], f"{label}.BCI[{idx}]")

    raw_state = node.get("BlockState")
    if raw_state is not None and not isinstance(raw_state, str):
        raise PrefabStampError(f"{label} 'BlockState' must be a string or null")
    try:
        decode_block_states(raw_state, max(count, 1))
    except ValueError as exc:
        raise PrefabStampError(f"Malformed BlockState in {label}: {exc}") from exc

    raw_bd = node.get("BlockData")
    if raw_bd is not None and not isinstance(raw_bd, str):
        raise PrefabStampError(f"{label} 'BlockData' must be a string or null")
    if isinstance(raw_bd, str) and raw_bd.strip():
        try:
            decode_block_data_records(raw_bd)
        except ValueError as exc:
            raise PrefabStampError(f"Malformed BlockData in {label}: {exc}") from exc

    return count


def _validate_and_count_subtree(
    node: dict[str, Any],
    *,
    depth: int = 0,
    construct_count_ref: list[int] | None = None,
    label: str = "Blueprint",
) -> int:
    if depth > MAX_PREFAB_DEPTH:
        raise PrefabStampError(
            f"Prefab sub-construct nesting depth exceeds maximum of {MAX_PREFAB_DEPTH}."
        )
    if construct_count_ref is None:
        construct_count_ref = [0]
    construct_count_ref[0] += 1
    if construct_count_ref[0] > MAX_PREFAB_CONSTRUCTS:
        raise PrefabStampError(
            f"Prefab construct count exceeds maximum of {MAX_PREFAB_CONSTRUCTS}."
        )
    if not isinstance(node, dict):
        raise PrefabStampError(f"{label} node must be a JSON object")

    # Validate finite transform vectors and block arrays early so malformed prefabs fail before mutation.
    _parse_finite_vec(node.get("LocalPosition"), 3, [0.0, 0.0, 0.0], f"{label}.LocalPosition")
    _parse_finite_vec(node.get("LocalRotation"), 4, [0.0, 0.0, 0.0, 0.0], f"{label}.LocalRotation")
    _parse_persistent_index(node.get("PersistentSubObjectIndex"))
    count = _validate_node_block_arrays(node, label)

    scs = node.get("SCs")
    if scs is not None:
        if not isinstance(scs, list):
            raise PrefabStampError(f"{label} 'SCs' must be a list")
        for sc_idx, sc in enumerate(scs):
            count += _validate_and_count_subtree(
                sc,
                depth=depth + 1,
                construct_count_ref=construct_count_ref,
                label=f"{label}.SCs[{sc_idx}]",
            )
    return count


def _mirror_sc_blocks_in_place(
    node: dict[str, Any],
    source_item_dict: dict[str, str],
    guid_to_src_id: dict[str, int],
    next_src_id_ref: list[int],
    catalog: Catalog,
) -> None:
    """Mirror all blocks inside a cloned SC node across its local `X = 0` plane."""
    block_ids = node.get("BlockIds") or []
    blp_list = node.get("BLP") if isinstance(node.get("BLP"), list) else []
    blr_list = node.get("BLR") if isinstance(node.get("BLR"), list) else []
    count = len(block_ids)
    if count == 0:
        return

    new_bids: list[int] = []
    new_blp: list[str] = []
    new_blr: list[int] = []

    min_x = min_y = min_z = 0
    max_x = max_y = max_z = 0
    has_bounds = False

    for idx in range(count):
        int_bid = _require_strict_block_int(block_ids[idx], f"SC.BlockIds[{idx}]")
        orig_guid = source_item_dict.get(str(int_bid))
        pos = _parse_int_block_pos(blp_list[idx] if idx < len(blp_list) else None, idx)
        blr = _require_strict_block_int(blr_list[idx], f"SC.BLR[{idx}]") if idx < len(blr_list) else 0

        m_guid, m_pos, m_blr = mirror_block_local_x(catalog, orig_guid, pos, blr)
        if m_guid is not None and m_guid != orig_guid:
            mapped_id = guid_to_src_id.get(m_guid)
            if mapped_id is None:
                mapped_id = next_src_id_ref[0]
                next_src_id_ref[0] += 1
                source_item_dict[str(mapped_id)] = m_guid
                guid_to_src_id[m_guid] = mapped_id
            new_bids.append(mapped_id)
        else:
            new_bids.append(int_bid)

        new_blp.append(f"{m_pos[0]},{m_pos[1]},{m_pos[2]}")
        new_blr.append(m_blr)

        m_item = catalog.get(m_guid) if m_guid else None
        min_o, max_o = _rotated_offset_bounds(m_item, m_blr)
        bx0, bx1 = m_pos[0] + min_o[0], m_pos[0] + max_o[0]
        by0, by1 = m_pos[1] + min_o[1], m_pos[1] + max_o[1]
        bz0, bz1 = m_pos[2] + min_o[2], m_pos[2] + max_o[2]
        if not has_bounds:
            min_x, max_x, min_y, max_y, min_z, max_z = bx0, bx1, by0, by1, bz0, bz1
            has_bounds = True
        else:
            min_x = min(min_x, bx0)
            max_x = max(max_x, bx1)
            min_y = min(min_y, by0)
            max_y = max(max_y, by1)
            min_z = min(min_z, bz0)
            max_z = max(max_z, bz1)

    node["BlockIds"] = new_bids
    node["BLP"] = new_blp
    node["BLR"] = new_blr
    if has_bounds:
        node["MinCords"] = f"{min_x},{min_y},{min_z}"
        node["MaxCords"] = f"{max_x},{max_y},{max_z}"


def _prepare_attached_sc_subtree(
    src_node: dict[str, Any],
    *,
    source_item_dict: dict[str, str],
    guid_to_src_id: dict[str, int],
    next_src_id_ref: list[int],
    catalog: Catalog,
    mount_local_pos: Vec3,
    mount_local_rot: Quat,
    mirror_x: bool,
    preserve_block_data: bool,
    used_pids: set[int],
    next_pid_ref: list[int],
    host_root_col: list[str] | None,
    fallback_name: str | None,
    out_list: list[PlannedAttachedSC],
) -> None:
    """Recursively clone, transform, and append an SC subtree in DFS pre-order into `out_list`."""

    def alloc_pid(raw_pid: Any) -> int:
        parsed = _parse_persistent_index(raw_pid)
        if parsed > 0 and parsed not in used_pids:
            used_pids.add(parsed)
            return parsed
        while next_pid_ref[0] in used_pids:
            next_pid_ref[0] += 1
        pid = next_pid_ref[0]
        next_pid_ref[0] += 1
        used_pids.add(pid)
        return pid

    def walk(
        cur_src: dict[str, Any],
        *,
        parent_offset: int | None,
        local_pos: Vec3,
        local_rot: Quat,
        name_hint: str | None,
        depth: int = 0,
    ) -> None:
        if depth > MAX_PREFAB_DEPTH:
            raise PrefabStampError(
                f"Prefab sub-construct nesting depth exceeds maximum of {MAX_PREFAB_DEPTH}."
            )
        if len(out_list) >= MAX_PREFAB_CONSTRUCTS:
            raise PrefabStampError(
                f"Prefab construct count exceeds maximum of {MAX_PREFAB_CONSTRUCTS}."
            )
        cloned = copy.deepcopy(cur_src)
        raw_children = [sc for sc in (cloned.get("SCs") or []) if isinstance(sc, dict)]
        cloned["SCs"] = []

        _validate_node_block_arrays(cloned, f"AttachedSC(depth={depth})")

        if mirror_x:
            _mirror_sc_blocks_in_place(
                cloned,
                source_item_dict,
                guid_to_src_id,
                next_src_id_ref,
                catalog,
            )

        pid = alloc_pid(cloned.get("PersistentSubObjectIndex"))
        norm_rot = normalize_sc_local_rotation(local_rot)
        cloned["LocalPosition"] = format_sc_local_position(local_pos)
        cloned["LocalRotation"] = format_sc_local_rotation(norm_rot)
        cloned["PersistentSubObjectIndex"] = pid

        if cloned.get("COL") is None and host_root_col is not None:
            cloned["COL"] = list(host_root_col)

        raw_bd = cloned.get("BlockData")
        bd_count = 0
        if isinstance(raw_bd, str) and raw_bd.strip():
            try:
                bd_records = decode_block_data_records(raw_bd)
            except ValueError as exc:
                raise PrefabStampError(f"Malformed BlockData in prefab SC: {exc}") from exc
            bd_count = len(bd_records)
        if not preserve_block_data:
            cloned["BlockData"] = ""
            bd_count = 0

        item_num = cloned.get("ItemNumber")
        item_guid: str | None = None
        if item_num is not None and not isinstance(item_num, bool):
            try:
                item_guid = source_item_dict.get(str(int(item_num)))
            except (TypeError, ValueError):
                item_guid = None

        raw_c_name = cloned.get("blueprintName") or cloned.get("CustomName") or cloned.get("Name")
        if raw_c_name and str(raw_c_name).strip():
            sc_name = str(raw_c_name).strip()
        elif name_hint:
            sc_name = name_hint
        elif item_guid and catalog.get(item_guid) is not None:
            sc_name = catalog.get(item_guid).display_name  # type: ignore[union-attr]
        else:
            sc_name = f"Sub-Construct {pid}"

        my_offset = len(out_list)
        block_count = len(cloned.get("BlockIds") or [])
        out_list.append(
            PlannedAttachedSC(
                node=cloned,
                source_item_dict=source_item_dict,
                parent_offset=parent_offset,
                name=sc_name,
                item_guid=item_guid,
                persistent_index=pid,
                local_position=local_pos,
                local_rotation=norm_rot,
                block_count=block_count,
                block_data_count=bd_count,
            )
        )

        for child in raw_children:
            c_pos_raw = _parse_finite_vec(child.get("LocalPosition"), 3, [0.0, 0.0, 0.0], "SC.LocalPosition")
            c_rot_norm = normalize_sc_local_rotation(child.get("LocalRotation"))
            if mirror_x:
                c_pos: Vec3 = (-c_pos_raw[0], c_pos_raw[1], c_pos_raw[2])
                c_rot: Quat = _mirror_quat_x(c_rot_norm)
            else:
                c_pos = (c_pos_raw[0], c_pos_raw[1], c_pos_raw[2])
                c_rot = c_rot_norm
            walk(
                child,
                parent_offset=my_offset,
                local_pos=c_pos,
                local_rot=c_rot,
                name_hint=None,
                depth=depth + 1,
            )

    walk(
        src_node,
        parent_offset=None,
        local_pos=mount_local_pos,
        local_rot=mount_local_rot,
        name_hint=fallback_name,
    )


def prepare_prefab_placement(
    prefab_raw: dict[str, Any],
    *,
    catalog: Catalog,
    existing_persistent_indices: Iterable[int] = (),
    host_root_col: list[str] | None = None,
    position: tuple[int, int, int] | list[int] = (0, 0, 0),
    yaw: int | None = None,
    rotation_index: int | None = None,
    mirror_x: bool = False,
    mode: str = "auto",
    collision_mode: str = "error",
    preserve_block_data: bool = True,
    prefab_name: str | None = None,
    source_kind: str = "prefab",
    max_blocks: int = MAX_PREFAB_STAMP_BLOCKS,
    target_occ: _ConstructOccupancy | None = None,
    get_item_info: Any = None,
) -> PrefabPlacementPlan:
    """Validate and prepare a complete prefab placement plan without mutating inputs or workspace."""
    if not isinstance(prefab_raw, dict) or not isinstance(prefab_raw.get("Blueprint"), dict):
        raise PrefabStampError("Prefab JSON must be an object containing a 'Blueprint' object")
    raw_item_dict = prefab_raw.get("ItemDictionary")
    if raw_item_dict is None:
        source_item_dict: dict[str, str] = {}
    elif isinstance(raw_item_dict, dict):
        source_item_dict = {str(k): str(v) for k, v in raw_item_dict.items() if v is not None}
    else:
        raise PrefabStampError("Prefab 'ItemDictionary' must be an object")

    pos = _require_position(position, "position")
    rot_index = _resolve_rotation_index(yaw, rotation_index)
    m_x = _require_strict_bool(mirror_x, "mirror_x")
    keep_bd = _require_strict_bool(preserve_block_data, "preserve_block_data")
    c_mode = _require_choice(collision_mode, VALID_COLLISION_MODES, "collision_mode")
    if not isinstance(source_kind, str):
        raise PrefabStampError(f"source_kind must be a string, got {type(source_kind).__name__}")
    resolved_mode = resolve_place_mode(prefab_raw, mode=mode, source_kind=source_kind)

    bp: dict[str, Any] = prefab_raw["Blueprint"]
    total_prefab_blocks = _validate_and_count_subtree(bp)
    if total_prefab_blocks > max_blocks:
        raise PrefabStampError(
            f"Prefab contains {total_prefab_blocks} blocks, exceeding maximum of {max_blocks} blocks per call."
        )

    if prefab_name is not None and isinstance(prefab_name, str) and prefab_name.strip():
        resolved_name = prefab_name.strip()
    elif isinstance(prefab_raw.get("Name"), str) and prefab_raw["Name"].strip():
        resolved_name = prefab_raw["Name"].strip()
    elif isinstance(bp.get("blueprintName"), str) and bp["blueprintName"].strip():
        resolved_name = bp["blueprintName"].strip()
    else:
        resolved_name = "Prefab"

    used_pids: set[int] = {int(p) for p in existing_persistent_indices if isinstance(p, int) and not isinstance(p, bool) and p > 0}
    next_pid_ref = [max(used_pids, default=0) + 1]

    # Mutable clone of source_item_dict for any chiral GUIDs introduced when mirroring attached SCs.
    sc_item_dict = dict(source_item_dict)
    guid_to_src_id: dict[str, int] = {}
    max_src_id = 0
    for k, v in sc_item_dict.items():
        try:
            ik = int(k)
        except (TypeError, ValueError):
            continue
        if ik > max_src_id:
            max_src_id = ik
        prev = guid_to_src_id.get(v)
        if prev is None or ik < prev:
            guid_to_src_id[v] = ik
    next_src_id_ref = [max_src_id + 1]

    q_place = blr_quaternion(rot_index)
    attached_scs: list[PlannedAttachedSC] = []
    stamp_blocks: list[PlannedStampBlock] = []
    overwrite_delete_set: set[int] = set()
    skipped_count = 0
    bd_preserved = 0
    bd_warning = 0

    if resolved_mode == "attach_subconstruct":
        orig_rot = normalize_sc_local_rotation(bp.get("LocalRotation"))
        base_rot = _mirror_quat_x(orig_rot) if m_x else orig_rot
        mount_rot = quat_mul(q_place, base_rot)
        mount_pos: Vec3 = (float(pos[0]), float(pos[1]), float(pos[2]))

        _prepare_attached_sc_subtree(
            bp,
            source_item_dict=sc_item_dict,
            guid_to_src_id=guid_to_src_id,
            next_src_id_ref=next_src_id_ref,
            catalog=catalog,
            mount_local_pos=mount_pos,
            mount_local_rot=mount_rot,
            mirror_x=m_x,
            preserve_block_data=keep_bd,
            used_pids=used_pids,
            next_pid_ref=next_pid_ref,
            host_root_col=host_root_col,
            fallback_name=resolved_name,
            out_list=attached_scs,
        )
        for sc in attached_scs:
            bd_preserved += sc.block_data_count
            if m_x:
                bd_warning += sc.block_data_count
    else:
        # stamp_blocks: stamp root blocks into target construct AND attach any child SCs!
        block_ids = bp.get("BlockIds") or []
        blp_list = bp.get("BLP") if isinstance(bp.get("BLP"), list) else []
        blr_list = bp.get("BLR") if isinstance(bp.get("BLR"), list) else []
        bci_list = bp.get("BCI") if isinstance(bp.get("BCI"), list) else []
        root_count = len(block_ids)

        try:
            bd_records = decode_block_data_records(bp.get("BlockData"))
            states = decode_block_states(bp.get("BlockState"), root_count)
        except ValueError as exc:
            raise PrefabStampError(f"Malformed prefab block metadata: {exc}") from exc

        string_map: dict[int, list[str]] = {}
        str_ids = bp.get("BlockStringDataIds")
        str_vals = bp.get("BlockStringData")
        if isinstance(str_ids, list) and isinstance(str_vals, list):
            for raw_si, s_val in zip(str_ids, str_vals):
                try:
                    string_map.setdefault(int(raw_si), []).append(str(s_val))
                except (TypeError, ValueError):
                    continue

        bp1_raw = bp.get("BP1")
        bp1_list = bp1_raw if isinstance(bp1_raw, list) and bp1_raw else None
        bp2_raw = bp.get("BP2")
        bp2_list = bp2_raw if isinstance(bp2_raw, list) and bp2_raw else None

        transformed_root = (pos != (0, 0, 0)) or (rot_index != 0) or m_x
        planned_solid_voxels: set[tuple[int, int, int]] = set()
        planned_deco_voxels: set[tuple[int, int, int]] = set()

        for idx in range(root_count):
            int_bid = _require_strict_block_int(block_ids[idx], f"Prefab.BlockIds[{idx}]")
            orig_guid = source_item_dict.get(str(int_bid))
            b_pos = _parse_int_block_pos(blp_list[idx] if idx < len(blp_list) else None, idx)
            b_blr = _require_strict_block_int(blr_list[idx], f"Prefab.BLR[{idx}]") if idx < len(blr_list) else 0
            b_bci = _require_strict_block_int(bci_list[idx], f"Prefab.BCI[{idx}]") if idx < len(bci_list) else 0

            t_guid, t_pos, t_blr = transform_block_for_stamp(
                catalog,
                orig_guid,
                b_pos,
                b_blr,
                position=pos,
                rot_index=rot_index,
                mirror_x=m_x,
            )

            # Check occupancy collisions against target construct and already-planned blocks.
            if target_occ is not None:
                info = get_item_info(t_guid) if get_item_info is not None else None
                is_deco, voxels = target_occ.voxels_for(info, t_pos, t_blr)
                host_hits = target_occ.collisions(info, t_pos, t_blr)
                batch_set = planned_deco_voxels if is_deco else planned_solid_voxels
                batch_collision_vx: tuple[int, int, int] | None = None
                for vx in voxels:
                    if vx in batch_set:
                        batch_collision_vx = vx
                        break

                if host_hits or batch_collision_vx is not None:
                    if c_mode == "error":
                        conflict_coord: tuple[int, int, int] | None = batch_collision_vx
                        if conflict_coord is None:
                            occ_tbl = target_occ.deco_occ if is_deco else target_occ.solid_occ
                            for vx in voxels:
                                if vx in occ_tbl:
                                    conflict_coord = vx
                                    break
                        coord_list = list(conflict_coord) if conflict_coord is not None else list(t_pos)
                        raise PrefabStampError(
                            f"Prefab block at {list(t_pos)} collides with existing block(s) at {coord_list}; "
                            "use collision_mode='skip' or 'overwrite'."
                        )
                    if c_mode == "skip":
                        skipped_count += 1
                        continue
                    # collision_mode == "overwrite"
                    if batch_collision_vx is not None:
                        skipped_count += 1
                        continue
                    overwrite_delete_set.update(host_hits)

                batch_set.update(voxels)

            raw_body = bd_records.get(idx)
            had_bd = raw_body is not None
            kept_body = raw_body if (keep_bd and raw_body is not None) else None
            if kept_body is not None:
                bd_preserved += 1
                if transformed_root:
                    bd_warning += 1

            stamp_blocks.append(
                PlannedStampBlock(
                    guid=t_guid,
                    raw_block_id=int_bid,
                    position=t_pos,
                    rotation_index=t_blr,
                    color_index=b_bci,
                    state=states[idx] if idx < len(states) else "0",
                    block_data=kept_body,
                    string_data_entries=list(string_map[idx]) if idx in string_map else None,
                    bp1=bp1_list[idx] if (bp1_list is not None and idx < len(bp1_list)) else None,
                    bp2=bp2_list[idx] if (bp2_list is not None and idx < len(bp2_list)) else None,
                    had_block_data=had_bd,
                )
            )

        # Attach any child SCs carried by a region prefab, transformed by placement offset/rot/mirror.
        rm = blr_matrix(rot_index)
        for child_sc in bp.get("SCs") or []:
            if not isinstance(child_sc, dict):
                continue
            c_pos_raw = _parse_finite_vec(child_sc.get("LocalPosition"), 3, [0.0, 0.0, 0.0], "SC.LocalPosition")
            c_rot_norm = normalize_sc_local_rotation(child_sc.get("LocalRotation"))
            if m_x:
                c_pos_m: Vec3 = (-c_pos_raw[0], c_pos_raw[1], c_pos_raw[2])
                c_rot_m: Quat = _mirror_quat_x(c_rot_norm)
            else:
                c_pos_m = (c_pos_raw[0], c_pos_raw[1], c_pos_raw[2])
                c_rot_m = c_rot_norm
            rot_pos = mat_apply(rm, c_pos_m)
            final_c_pos: Vec3 = (pos[0] + rot_pos[0], pos[1] + rot_pos[1], pos[2] + rot_pos[2])
            final_c_rot: Quat = quat_mul(q_place, c_rot_m)

            _prepare_attached_sc_subtree(
                child_sc,
                source_item_dict=sc_item_dict,
                guid_to_src_id=guid_to_src_id,
                next_src_id_ref=next_src_id_ref,
                catalog=catalog,
                mount_local_pos=final_c_pos,
                mount_local_rot=final_c_rot,
                mirror_x=m_x,
                preserve_block_data=keep_bd,
                used_pids=used_pids,
                next_pid_ref=next_pid_ref,
                host_root_col=host_root_col,
                fallback_name=None,
                out_list=attached_scs,
            )

        for sc in attached_scs:
            bd_preserved += sc.block_data_count
            if m_x:
                bd_warning += sc.block_data_count

    warning: str | None = None
    if bd_warning > 0:
        transforms: list[str] = []
        if m_x:
            transforms.append("mirrored")
        if rot_index != 0:
            transforms.append("rotated")
        if pos != (0, 0, 0):
            transforms.append("translated")
        t_desc = "/".join(transforms) if transforms else "transformed"
        warning = (
            f"Preserved binary BlockData verbatim on {bd_warning} {t_desc} block(s); "
            "embedded local coordinate references (e.g. ammo intakes or AI links) may require re-linking in-game."
        )

    return PrefabPlacementPlan(
        resolved_mode=resolved_mode,
        resolved_name=resolved_name,
        rot_index=rot_index,
        mirror_x=m_x,
        position=pos,
        collision_mode=c_mode,
        preserve_block_data=keep_bd,
        total_prefab_blocks=total_prefab_blocks,
        stamp_blocks=stamp_blocks,
        attached_scs=attached_scs,
        overwrite_delete_slots=sorted(overwrite_delete_set),
        skipped_count=skipped_count,
        block_data_preserved_count=bd_preserved,
        block_data_warning_count=bd_warning,
        warning=warning,
    )
