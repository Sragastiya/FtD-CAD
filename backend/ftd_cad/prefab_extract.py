"""D20 Part 3.1: prefab and subobject extraction engine."""

from __future__ import annotations

import copy
import math
from typing import Any

from .catalog import Catalog
from .rotations import blr_matrix, parse_quat, parse_vec3
from .serializer import (
    _remap_bei_stream,
    decode_block_data_records,
    decode_block_states,
    encode_block_data_records,
    encode_block_states,
    get_construct_node,
    serialize_blueprint_json,
)

VALID_COLOR_MODES = ("preserve_bci", "reset_slot_0")
VALID_BOUNDARY_MODES = ("anchor", "contained")


class PrefabExtractError(ValueError):
    """Raised when prefab extraction inputs or selections are invalid."""


def _require_name(name: Any) -> str:
    if not isinstance(name, str):
        raise PrefabExtractError("name must be a string")
    if "\x00" in name:
        raise PrefabExtractError("name must not contain NUL bytes")
    stripped = name.strip()
    if not stripped:
        raise PrefabExtractError("name must be non-empty after stripping")
    if len(stripped) > 128:
        raise PrefabExtractError("name must be at most 128 characters")
    return stripped


def _require_mode(value: Any, valid: tuple[str, ...], label: str) -> str:
    if not isinstance(value, str):
        raise PrefabExtractError(f"{label} must be a string")
    normalized = value.strip().lower()
    if normalized not in valid:
        raise PrefabExtractError(f"{label} must be one of {valid}, got {value!r}")
    return normalized


def _require_bounds_pos(value: Any, label: str) -> tuple[int, int, int]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise PrefabExtractError(f"{label} must be a 3-element integer coordinate")
    coords: list[int] = []
    for idx, item in enumerate(value):
        if isinstance(item, bool) or not isinstance(item, int):
            raise PrefabExtractError(f"{label}[{idx}] must be a finite integer, got {item!r}")
        coords.append(item)
    return (coords[0], coords[1], coords[2])


def _is_positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _safe_blr(raw: Any) -> int:
    if isinstance(raw, bool):
        return 0
    if isinstance(raw, int):
        return raw if 0 <= raw < 24 else 0
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return 0
    return val if 0 <= val < 24 else 0


def _parse_block_pos(raw_pos: Any) -> tuple[int, int, int]:
    if isinstance(raw_pos, str):
        parts = raw_pos.split(",")
        if len(parts) == 3:
            try:
                return (int(parts[0]), int(parts[1]), int(parts[2]))
            except ValueError:
                pass
    fx, fy, fz = parse_vec3(raw_pos)
    return (int(round(fx)), int(round(fy)), int(round(fz)))


def _fmt_num(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:g}"


def _fmt_vec3(values: tuple[float, float, float]) -> str:
    return ",".join(_fmt_num(v) for v in values)


def _quat_components(raw_quat: Any) -> tuple[float, float, float, float] | None:
    if raw_quat is None:
        return None
    if isinstance(raw_quat, str):
        parts = raw_quat.split(",")
        if len(parts) != 4:
            return None
        vals: list[Any] = list(parts)
    elif isinstance(raw_quat, dict):
        vals = [raw_quat.get("x", 0.0), raw_quat.get("y", 0.0), raw_quat.get("z", 0.0), raw_quat.get("w", 1.0)]
    elif isinstance(raw_quat, (list, tuple)) and len(raw_quat) >= 4:
        vals = list(raw_quat[:4])
    else:
        return None
    if any(isinstance(v, bool) for v in vals):
        return None
    try:
        nums = (float(vals[0]), float(vals[1]), float(vals[2]), float(vals[3]))
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in nums):
        return None
    return nums


def _preserved_local_rotation(raw_quat: Any) -> str:
    """Keep a valid unit quaternion string, else normalize to `"0,0,0,1"`."""
    nums = _quat_components(raw_quat)
    if nums is not None and abs(sum(v * v for v in nums) - 1.0) <= 1e-3:
        if isinstance(raw_quat, str):
            return raw_quat.strip()
        q = parse_quat(raw_quat)
        return _fmt_vec3((q[0], q[1], q[2])) + "," + _fmt_num(q[3])
    return "0,0,0,1"


def _gather_sc_nodes(node: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for sc in node.get("SCs") or []:
        if isinstance(sc, dict):
            out.append(sc)
            out.extend(_gather_sc_nodes(sc))
    return out


def _pair_nodes(src_node: dict[str, Any], out_node: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    pairs = [(src_node, out_node)]
    src_children = [sc for sc in (src_node.get("SCs") or []) if isinstance(sc, dict)]
    out_children = [sc for sc in (out_node.get("SCs") or []) if isinstance(sc, dict)]
    for sc_src, sc_out in zip(src_children, out_children):
        pairs.extend(_pair_nodes(sc_src, sc_out))
    return pairs


def _occupied_voxels(item: Any, pos: tuple[int, int, int], blr: int) -> list[tuple[int, int, int]]:
    sn = item.size_neg
    sp = item.size_pos
    rm = blr_matrix(_safe_blr(blr))
    px, py, pz = pos
    voxels: list[tuple[int, int, int]] = []
    for ox in range(-int(sn[0]), int(sp[0]) + 1):
        for oy in range(-int(sn[1]), int(sp[1]) + 1):
            for oz in range(-int(sn[2]), int(sp[2]) + 1):
                rx = rm[0][0] * ox + rm[0][1] * oy + rm[0][2] * oz
                ry = rm[1][0] * ox + rm[1][1] * oy + rm[1][2] * oz
                rz = rm[2][0] * ox + rm[2][1] * oy + rm[2][2] * oz
                voxels.append((px + rx, py + ry, pz + rz))
    return voxels


def _compact_item_dictionary(
    specs: list[tuple[dict[str, Any], dict[str, Any], list[int], tuple[int, int, int]]],
    source_item_dict: dict[str, str],
    *,
    skip_item_number_node: dict[str, Any] | None = None,
) -> tuple[dict[str, str], dict[str, int]]:
    guids: set[str] = set()
    for src_node, out_node, kept_indices, _shift in specs:
        src_block_ids = src_node.get("BlockIds") or []
        for old_idx in kept_indices:
            if 0 <= old_idx < len(src_block_ids):
                raw_bid = src_block_ids[old_idx]
                if raw_bid is None:
                    continue
                guid = source_item_dict.get(str(raw_bid))
                if guid is not None:
                    guids.add(guid)
        if out_node is skip_item_number_node:
            continue
        if "ItemNumber" in out_node and out_node.get("ItemNumber") is not None:
            guid = source_item_dict.get(str(out_node.get("ItemNumber")))
            if guid is not None:
                guids.add(guid)
    sorted_guids = sorted(guids)
    out_dict = {str(i + 1): guid for i, guid in enumerate(sorted_guids)}
    guid_to_id = {guid: i + 1 for i, guid in enumerate(sorted_guids)}
    return out_dict, guid_to_id


def _remap_block_id(
    raw_bid: Any,
    source_item_dict: dict[str, str],
    guid_to_id: dict[str, int],
    state: dict[str, Any],
) -> int:
    if raw_bid is None:
        raise PrefabExtractError("Construct contains a null BlockId")
    guid = source_item_dict.get(str(raw_bid))
    if guid is not None:
        new_id = guid_to_id.get(guid)
        if new_id is not None:
            return new_id
    key = str(raw_bid)
    unmapped: dict[str, int] = state["unmapped"]
    if key not in unmapped:
        unmapped[key] = state["next_unmapped"]
        state["next_unmapped"] += 1
    return unmapped[key]


def _remap_item_number(
    out_node: dict[str, Any],
    source_item_dict: dict[str, str],
    guid_to_id: dict[str, int],
    out_item_dict: dict[str, str],
    state: dict[str, Any],
) -> None:
    if "ItemNumber" not in out_node:
        return
    raw_num = out_node.get("ItemNumber")
    if raw_num is None or isinstance(raw_num, bool):
        return
    guid = source_item_dict.get(str(raw_num))
    if guid is not None and guid in guid_to_id:
        out_node["ItemNumber"] = guid_to_id[guid]
        return
    key = str(raw_num)
    unmapped: dict[str, int] = state["unmapped"]
    if key in unmapped:
        out_node["ItemNumber"] = unmapped[key]
        return
    if key in out_item_dict:
        unmapped[key] = state["next_unmapped"]
        state["next_unmapped"] += 1
        out_node["ItemNumber"] = unmapped[key]


def _rebuild_construct(
    src: dict[str, Any],
    out: dict[str, Any],
    kept_old_indices: list[int],
    *,
    shift: tuple[int, int, int],
    color_mode: str,
    source_item_dict: dict[str, str],
    guid_to_id: dict[str, int],
    state: dict[str, Any],
    stats: dict[str, bool],
) -> None:
    block_ids = src.get("BlockIds") or []
    blp_list = src.get("BLP") if isinstance(src.get("BLP"), list) else []
    blr_list = src.get("BLR") if isinstance(src.get("BLR"), list) else []
    bci_list = src.get("BCI") if isinstance(src.get("BCI"), list) else []
    old_count = len(block_ids)

    kept = [i for i in kept_old_indices if 0 <= i < old_count]
    old_to_new = {old: new for new, old in enumerate(kept)}
    dx, dy, dz = shift

    new_ids: list[int] = []
    new_blp: list[str] = []
    new_blr: list[Any] = []
    new_bci: list[int] = []
    for old in kept:
        pos = _parse_block_pos(blp_list[old] if old < len(blp_list) else None)
        new_blp.append(f"{pos[0] + dx},{pos[1] + dy},{pos[2] + dz}")
        new_blr.append(blr_list[old] if old < len(blr_list) else 0)
        if color_mode == "reset_slot_0":
            new_bci.append(0)
        else:
            color = bci_list[old] if old < len(bci_list) else 0
            new_bci.append(color)
            if color != 0:
                stats["has_non_zero_bci"] = True
        new_ids.append(_remap_block_id(block_ids[old], source_item_dict, guid_to_id, state))

    try:
        old_records = decode_block_data_records(src.get("BlockData"))
    except ValueError as exc:
        raise PrefabExtractError(f"Malformed BlockData: {exc}") from exc
    new_records: dict[int, bytes] = {}
    for old, new in old_to_new.items():
        body = old_records.get(old)
        if body is not None:
            new_records[new] = body
    if new_records:
        stats["has_block_data"] = True

    raw_state = src.get("BlockState")
    try:
        old_states = decode_block_states(raw_state, old_count)
    except ValueError as exc:
        raise PrefabExtractError(f"Malformed BlockState: {exc}") from exc
    new_states = [old_states[old] if old < len(old_states) else "0" for old in kept]

    new_count = len(kept)
    out["BlockIds"] = new_ids
    out["BLP"] = new_blp
    out["BLR"] = new_blr
    out["BCI"] = new_bci
    out["BlockData"] = encode_block_data_records(new_records)
    if raw_state:
        out["BlockState"] = encode_block_states(new_states)

    old_bei = src.get("BEI")
    if isinstance(old_bei, list) and old_bei:
        out["BEI"] = _remap_bei_stream(copy.deepcopy(old_bei), old_to_new, new_count)

    for bp_key in ("BP1", "BP2"):
        old_bp = src.get(bp_key)
        if isinstance(old_bp, list) and old_bp:
            out[bp_key] = [old_bp[old] if old < len(old_bp) else "0,0,0,0" for old in kept]

    old_str_ids = src.get("BlockStringDataIds")
    old_str_data = src.get("BlockStringData")
    if (
        isinstance(old_str_ids, list)
        and isinstance(old_str_data, list)
        and (old_str_ids or old_str_data)
    ):
        pairs: list[tuple[int, Any]] = []
        for raw_old_idx, str_val in zip(old_str_ids, old_str_data):
            try:
                old_idx = int(raw_old_idx)
            except (TypeError, ValueError):
                continue
            mapped = old_to_new.get(old_idx)
            if mapped is not None:
                pairs.append((mapped, str_val))
        pairs.sort(key=lambda kv: kv[0])
        out["BlockStringDataIds"] = [k for k, _ in pairs]
        out["BlockStringData"] = [copy.deepcopy(v) for _, v in pairs]

    out["BlockCount"] = new_count
    out["AliveCount"] = sum(1 for ch in new_states if ch == "0")


def _dedupe_persistent_indices(out_root: dict[str, Any], root_pid: int) -> None:
    desc_nodes = _gather_sc_nodes(out_root)
    max_seen = root_pid
    for node in desc_nodes:
        raw_pid = node.get("PersistentSubObjectIndex")
        if _is_positive_int(raw_pid) and raw_pid > max_seen:
            max_seen = raw_pid
    used = {root_pid}
    next_id = max_seen + 1
    for node in desc_nodes:
        raw_pid = node.get("PersistentSubObjectIndex")
        if _is_positive_int(raw_pid) and raw_pid not in used:
            pid = raw_pid
        else:
            while next_id in used:
                next_id += 1
            pid = next_id
            next_id += 1
        node["PersistentSubObjectIndex"] = pid
        used.add(pid)


def _recalc_total_blocks(node: dict[str, Any]) -> int:
    own = len(node.get("BlockIds") or [])
    for sc in node.get("SCs") or []:
        if isinstance(sc, dict):
            own += _recalc_total_blocks(sc)
    node["TotalBlockCount"] = own
    return own


def _compute_material_cost(
    out_root: dict[str, Any],
    out_item_dict: dict[str, str],
    catalog: Catalog | None,
) -> float:
    if catalog is None:
        return 0.0
    total = 0.0
    for node in [out_root, *_gather_sc_nodes(out_root)]:
        for raw_bid in node.get("BlockIds") or []:
            if raw_bid is None:
                continue
            guid = out_item_dict.get(str(raw_bid))
            if not guid:
                continue
            item = catalog.get(guid)
            if item is None:
                continue
            cost = float(item.cost)
            if math.isfinite(cost):
                total += cost
    return round(total, 4)


def _source_cords(src_root: dict[str, Any]) -> tuple[str, str]:
    min_raw = src_root.get("MinCords")
    max_raw = src_root.get("MaxCords")
    if min_raw is not None and max_raw is not None:
        return str(min_raw), str(max_raw)
    block_ids = src_root.get("BlockIds") or []
    blp_list = src_root.get("BLP") if isinstance(src_root.get("BLP"), list) else []
    coords = [_parse_block_pos(blp_list[i] if i < len(blp_list) else None) for i in range(len(block_ids))]
    if coords:
        min_c = f"{min(c[0] for c in coords)},{min(c[1] for c in coords)},{min(c[2] for c in coords)}"
        max_c = f"{max(c[0] for c in coords)},{max(c[1] for c in coords)},{max(c[2] for c in coords)}"
        return (str(min_raw) if min_raw is not None else min_c, str(max_raw) if max_raw is not None else max_c)
    return (
        str(min_raw) if min_raw is not None else "0,0,0",
        str(max_raw) if max_raw is not None else "0,0,0",
    )


def extract_prefab_from_raw(
    raw: dict[str, Any],
    *,
    name: str,
    construct_index: int = 0,
    min_pos: tuple[int, int, int] | list[int] | None = None,
    max_pos: tuple[int, int, int] | list[int] | None = None,
    boundary_mode: str = "anchor",
    include_child_subconstructs: bool = True,
    color_mode: str = "preserve_bci",
    catalog: Catalog | None = None,
) -> tuple[bytes, dict[str, Any]]:
    """Extract a prefab/subobject JSON payload and metadata from raw blueprint data.

    Region mode normalizes bounds component-wise (`lo = min`, `hi = max`). Region
    output is X-centered (`offset_x = -(min_x + W // 2)`) and grounded at `Y=0, Z=0`.
    Sub-construct mode requires `construct_index > 0` and anchors the subtree at its
    mount origin `(0, 0, 0)` without recentering its blocks.
    """
    clean_name = _require_name(name)
    if not isinstance(raw, dict) or not isinstance(raw.get("Blueprint"), dict):
        raise PrefabExtractError("Invalid blueprint JSON: missing top-level 'Blueprint' object")
    raw_item_dict = raw.get("ItemDictionary")
    if raw_item_dict is None:
        raw_item_dict = {}
    elif not isinstance(raw_item_dict, dict):
        raise PrefabExtractError("Invalid blueprint JSON: 'ItemDictionary' must be an object")
    source_item_dict = {str(k): str(v) for k, v in raw_item_dict.items() if v is not None}

    if isinstance(construct_index, bool) or not isinstance(construct_index, int) or construct_index < 0:
        raise PrefabExtractError(f"construct_index must be a non-negative integer, got {construct_index!r}")
    b_mode = _require_mode(boundary_mode, VALID_BOUNDARY_MODES, "boundary_mode")
    c_mode = _require_mode(color_mode, VALID_COLOR_MODES, "color_mode")
    if not isinstance(include_child_subconstructs, bool):
        raise PrefabExtractError("include_child_subconstructs must be a boolean")
    if (min_pos is None) != (max_pos is None):
        raise PrefabExtractError("Provide both min_pos and max_pos, or neither")

    region_mode = min_pos is not None
    lo = hi = (0, 0, 0)
    if region_mode:
        pmin = _require_bounds_pos(min_pos, "min_pos")
        pmax = _require_bounds_pos(max_pos, "max_pos")
        lo = (min(pmin[0], pmax[0]), min(pmin[1], pmax[1]), min(pmin[2], pmax[2]))
        hi = (max(pmin[0], pmax[0]), max(pmin[1], pmax[1]), max(pmin[2], pmax[2]))

    try:
        src_root = get_construct_node(raw, construct_index)
    except (IndexError, ValueError) as exc:
        raise PrefabExtractError(str(exc)) from exc

    if not region_mode and construct_index == 0:
        raise PrefabExtractError(
            "Sub-construct export mode requires construct_index > 0; "
            "construct_index 0 requires both min_pos and max_pos"
        )

    fallback_anchor_count = 0
    captured: list[tuple[dict[str, Any], dict[str, Any]]] = []
    root_kept: list[int] = []
    offset = (0, 0, 0)

    if region_mode:
        src_block_ids = src_root.get("BlockIds") or []
        blp_list = src_root.get("BLP") if isinstance(src_root.get("BLP"), list) else []
        blr_list = src_root.get("BLR") if isinstance(src_root.get("BLR"), list) else []

        for old_idx, raw_bid in enumerate(src_block_ids):
            pos = _parse_block_pos(blp_list[old_idx] if old_idx < len(blp_list) else None)
            anchor_inside = (
                lo[0] <= pos[0] <= hi[0]
                and lo[1] <= pos[1] <= hi[1]
                and lo[2] <= pos[2] <= hi[2]
            )
            if b_mode == "anchor":
                include = anchor_inside
            else:
                guid = source_item_dict.get(str(raw_bid)) if raw_bid is not None else None
                item = catalog.get(guid) if (catalog is not None and guid) else None
                if item is None or not hasattr(item, "size_neg") or not hasattr(item, "size_pos"):
                    fallback_anchor_count += 1
                    include = anchor_inside
                else:
                    blr = blr_list[old_idx] if old_idx < len(blr_list) else 0
                    include = all(
                        lo[0] <= vx <= hi[0] and lo[1] <= vy <= hi[1] and lo[2] <= vz <= hi[2]
                        for vx, vy, vz in _occupied_voxels(item, pos, blr)
                    )
            if include:
                root_kept.append(old_idx)

        if include_child_subconstructs:
            for sc in src_root.get("SCs") or []:
                if not isinstance(sc, dict):
                    continue
                p = parse_vec3(sc.get("LocalPosition"))
                if all(lo[i] - 0.5 <= p[i] <= hi[i] + 0.5 for i in range(3)):
                    captured.append((sc, copy.deepcopy(sc)))

        if not root_kept and not captured:
            raise PrefabExtractError("Selection contains no blocks or sub-constructs.")

        if root_kept:
            coords = [
                _parse_block_pos(blp_list[idx] if idx < len(blp_list) else None)
                for idx in root_kept
            ]
            min_x = min(c[0] for c in coords)
            max_x = max(c[0] for c in coords)
            min_y = min(c[1] for c in coords)
            max_y = max(c[1] for c in coords)
            min_z = min(c[2] for c in coords)
            max_z = max(c[2] for c in coords)
        else:
            positions = [parse_vec3(src_sc.get("LocalPosition")) for src_sc, _ in captured]
            min_x = math.floor(min(p[0] for p in positions))
            max_x = math.ceil(max(p[0] for p in positions))
            min_y = math.floor(min(p[1] for p in positions))
            max_y = math.ceil(max(p[1] for p in positions))
            min_z = math.floor(min(p[2] for p in positions))
            max_z = math.ceil(max(p[2] for p in positions))

        width = max_x - min_x
        height = max_y - min_y
        depth = max_z - min_z
        offset = (-(min_x + (width // 2)), -min_y, -min_z)

        out_root = copy.deepcopy(src_root)
        if captured:
            out_root["SCs"] = [out_sc for _, out_sc in captured]
            specs: list[tuple[dict[str, Any], dict[str, Any], list[int], tuple[int, int, int]]] = [
                (src_root, out_root, root_kept, offset)
            ]
            for src_sc, out_sc in captured:
                p = parse_vec3(src_sc.get("LocalPosition"))
                out_sc["LocalPosition"] = _fmt_vec3(
                    (p[0] + offset[0], p[1] + offset[1], p[2] + offset[2])
                )
                for s_node, o_node in _pair_nodes(src_sc, out_sc):
                    all_indices = list(range(len(s_node.get("BlockIds") or [])))
                    specs.append((s_node, o_node, all_indices, (0, 0, 0)))
            out_root["LocalRotation"] = "0,0,0,1"
            raw_pid = src_root.get("PersistentSubObjectIndex")
            root_pid = raw_pid if _is_positive_int(raw_pid) else 1
            out_root["PersistentSubObjectIndex"] = root_pid
            _dedupe_persistent_indices(out_root, root_pid)
        else:
            out_root["SCs"] = []
            specs = [(src_root, out_root, root_kept, offset)]
            out_root["LocalRotation"] = "0,0,0,0"
            out_root["PersistentSubObjectIndex"] = -1
            root_pid = -1

        min_cords = "0,0,0"
        max_cords = f"{width},{height},{depth}"
        out_root["LocalPosition"] = "0,0,0"
        out_root["MinCords"] = min_cords
        out_root["MaxCords"] = max_cords
        out_root["COL"] = None
        if "blueprintName" in out_root:
            out_root["blueprintName"] = clean_name
        mode = "region"
    else:
        min_cords, max_cords = _source_cords(src_root)
        out_root = copy.deepcopy(src_root)
        specs = []
        for s_node, o_node in _pair_nodes(src_root, out_root):
            all_indices = list(range(len(s_node.get("BlockIds") or [])))
            specs.append((s_node, o_node, all_indices, (0, 0, 0)))
        raw_pid = src_root.get("PersistentSubObjectIndex")
        root_pid = raw_pid if _is_positive_int(raw_pid) else 1
        out_root["LocalPosition"] = "0,0,0"
        out_root["LocalRotation"] = _preserved_local_rotation(src_root.get("LocalRotation"))
        out_root["PersistentSubObjectIndex"] = root_pid
        _dedupe_persistent_indices(out_root, root_pid)
        out_root["COL"] = None
        out_root["MinCords"] = min_cords
        out_root["MaxCords"] = max_cords
        if "blueprintName" in out_root:
            out_root["blueprintName"] = clean_name
        mode = "subconstruct"

    for _, out_node, _, _ in specs[1:]:
        if "COL" in out_node:
            out_node["COL"] = None

    out_nodes = [out_node for _, out_node, _, _ in specs]
    keep_zero_root_item = (
        region_mode
        and construct_index == 0
        and src_root.get("ItemNumber") == 0
        and not isinstance(src_root.get("ItemNumber"), bool)
    )
    out_item_dict, guid_to_id = _compact_item_dictionary(
        specs,
        source_item_dict,
        skip_item_number_node=out_root if keep_zero_root_item else None,
    )
    if keep_zero_root_item:
        out_root["ItemNumber"] = 0
    remap_state: dict[str, Any] = {
        "next_unmapped": len(out_item_dict) + 1,
        "unmapped": {},
    }
    stats: dict[str, bool] = {"has_block_data": False, "has_non_zero_bci": False}
    for src_node, out_node, kept_indices, shift in specs:
        _rebuild_construct(
            src_node,
            out_node,
            kept_indices,
            shift=shift,
            color_mode=c_mode,
            source_item_dict=source_item_dict,
            guid_to_id=guid_to_id,
            state=remap_state,
            stats=stats,
        )
    for out_node in out_nodes:
        if keep_zero_root_item and out_node is out_root:
            continue
        _remap_item_number(out_node, source_item_dict, guid_to_id, out_item_dict, remap_state)

    total_blocks = _recalc_total_blocks(out_root)
    total_cost = _compute_material_cost(out_root, out_item_dict, catalog)
    out_root["ContainedMaterialCost"] = total_cost

    version = raw.get("Version")
    file_model_version = raw.get("FileModelVersion")
    out_raw: dict[str, Any] = {
        "Name": clean_name,
        "Version": copy.deepcopy(version) if version is not None else 1,
        "FileModelVersion": (
            copy.deepcopy(file_model_version)
            if file_model_version is not None
            else {"Major": 1, "Minor": 0}
        ),
        "ItemDictionary": out_item_dict,
        "SavedTotalBlockCount": total_blocks,
        "SavedMaterialCost": total_cost,
        "ContainedMaterialCost": total_cost,
        "Blueprint": out_root,
    }
    json_bytes = serialize_blueprint_json(out_raw)

    subconstruct_count = len(_gather_sc_nodes(out_root))
    source_kind = "subobject" if (mode == "subconstruct" or subconstruct_count > 0) else "prefab"
    meta: dict[str, Any] = {
        "name": clean_name,
        "mode": mode,
        "source_kind": source_kind,
        "size_bytes": len(json_bytes),
        "root_block_count": len(out_root.get("BlockIds") or []),
        "total_block_count": total_blocks,
        "subconstruct_count": subconstruct_count,
        "is_multi_construct": subconstruct_count > 0,
        "has_block_data": bool(stats["has_block_data"]),
        "has_non_zero_bci": bool(stats["has_non_zero_bci"]),
        "col_is_null": out_root.get("COL") is None,
        "color_mode": c_mode,
        "boundary_mode": b_mode,
        "offset": [offset[0], offset[1], offset[2]],
        "min_cords": min_cords,
        "max_cords": max_cords,
        "persistent_sub_object_index": int(out_root.get("PersistentSubObjectIndex")),
        "item_dictionary_count": len(out_item_dict),
        "fallback_anchor_count": fallback_anchor_count,
        "recommended_place_mode": "attach_subconstruct" if source_kind == "subobject" else "stamp_blocks",
    }
    return json_bytes, meta
