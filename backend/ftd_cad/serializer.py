"""Lossless From The Depths `.blueprint` serializer and construct mutation helper."""

from __future__ import annotations

import base64
import binascii
import copy
import json
import math
import re
import struct
from typing import Any

from .catalog import Catalog
from .rotations import blr_matrix

_MAX_BLOCK_INDEX = (1 << 24) - 1

# Default 32-slot FtD paint palette: slot 0 is unpainted (alpha 0); slots 1..31 are CAD swatches.
_DEFAULT_COL_PALETTE: tuple[str, ...] = (
    "0,0,0,0",
    "0.55,0.58,0.62,1",
    "0.32,0.35,0.39,1",
    "0.18,0.20,0.23,1",
    "0.86,0.88,0.90,1",
    "0.42,0.47,0.52,1",
    "0.25,0.30,0.36,1",
    "0.68,0.72,0.76,1",
    "0.72,0.20,0.20,1",
    "0.85,0.36,0.22,1",
    "0.88,0.62,0.18,1",
    "0.86,0.80,0.28,1",
    "0.32,0.58,0.32,1",
    "0.22,0.48,0.42,1",
    "0.22,0.46,0.72,1",
    "0.16,0.28,0.52,1",
    "0.46,0.30,0.62,1",
    "0.66,0.30,0.52,1",
    "0.58,0.44,0.30,1",
    "0.42,0.32,0.22,1",
    "0.72,0.62,0.46,1",
    "0.48,0.52,0.40,1",
    "0.30,0.34,0.26,1",
    "0.56,0.24,0.24,1",
    "0.20,0.62,0.74,1",
    "0.36,0.74,0.84,1",
    "0.92,0.52,0.20,1",
    "0.95,0.76,0.20,1",
    "0.30,0.76,0.46,1",
    "0.62,0.38,0.88,1",
    "0.94,0.30,0.58,1",
    "0.10,0.11,0.13,1",
)


def decode_block_data_records(b64_str: str | None) -> dict[int, bytes]:
    """Decode an FtD Base64 `BlockData` stream into `{block_index: raw_body_bytes}`.

    Verified record framing:
    - `bytes[0:3]`: uint24 little-endian `block_index`
    - `bytes[3:7]`: uint32 little-endian `len_a`
    - `bytes[7:9]`: uint16 little-endian `len_b`
    - `bytes[9 : 9 + len_a + len_b]`: opaque payload bytes

    `raw_body_bytes` stores `bytes[3 : 9 + len_a + len_b]`, preserving `len_a`,
    `len_b`, and the payload bit-for-bit across encode/decode round-trips.
    """
    if not b64_str:
        return {}
    cleaned = b64_str.strip()
    if not cleaned:
        return {}
    try:
        data = base64.b64decode(cleaned, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"Invalid Base64 in BlockData: {exc}") from exc

    records: dict[int, bytes] = {}
    pos = 0
    total = len(data)
    while pos < total:
        if pos + 9 > total:
            raise ValueError(
                f"Truncated BlockData record header at offset {pos} (remaining {total - pos} bytes)"
            )
        block_index = data[pos] | (data[pos + 1] << 8) | (data[pos + 2] << 16)
        len_a = int.from_bytes(data[pos + 3 : pos + 7], "little")
        len_b = int.from_bytes(data[pos + 7 : pos + 9], "little")
        end = pos + 9 + len_a + len_b
        if end > total:
            raise ValueError(
                f"Truncated BlockData record payload for block {block_index} at offset {pos} "
                f"(expected end {end}, stream length {total})"
            )
        records[block_index] = data[pos + 3 : end]
        pos = end
    return records


def encode_block_data_records(records: dict[int, bytes]) -> str:
    """Encode `{block_index: raw_body_bytes}` into an FtD Base64 `BlockData` stream."""
    if not records:
        return ""
    out = bytearray()
    for block_index in sorted(records.keys()):
        if isinstance(block_index, bool) or not isinstance(block_index, int):
            raise ValueError(f"BlockData block_index must be an integer, got {type(block_index).__name__}")
        if block_index < 0 or block_index > _MAX_BLOCK_INDEX:
            raise ValueError(f"BlockData block_index {block_index} out of uint24 range [0, {_MAX_BLOCK_INDEX}]")
        body = records[block_index]
        if not isinstance(body, (bytes, bytearray, memoryview)):
            raise ValueError(f"BlockData body for block {block_index} must be bytes-like")
        out.append(block_index & 0xFF)
        out.append((block_index >> 8) & 0xFF)
        out.append((block_index >> 16) & 0xFF)
        out.extend(body)
    return base64.b64encode(out).decode("ascii")


_ASCII_RUN_RE = re.compile(rb"[\x20-\x7e]{3,}")
_TLV_FALLBACK_HEX_BYTES = 1024
_TLV_ASCII_PREVIEW_CAP = 120


def _extract_ascii_preview(val: bytes) -> str | None:
    """Return a neutral printable UTF-8/ASCII preview (>= 3 chars, capped at 120 chars) if present."""
    if len(val) < 3:
        return None
    try:
        decoded = val.decode("utf-8")
        if len(decoded) >= 3 and all((ord(ch) >= 0x20 and ord(ch) != 0x7F and not (0x80 <= ord(ch) <= 0x9F)) or ch in "\t\n\r" for ch in decoded):
            return decoded[:_TLV_ASCII_PREVIEW_CAP]
    except UnicodeDecodeError:
        pass
    matches = _ASCII_RUN_RE.findall(val)
    if not matches:
        return None
    longest = max(matches, key=len)
    if len(longest) < 3:
        return None
    return longest.decode("ascii")[:_TLV_ASCII_PREVIEW_CAP]


def _tlv_fallback(raw: bytes, note: str) -> dict[str, Any]:
    total = len(raw)
    return {
        "format": "raw_hex_fallback",
        "total_bytes": total,
        "raw_hex": raw[:_TLV_FALLBACK_HEX_BYTES].hex(),
        "truncated": total > _TLV_FALLBACK_HEX_BYTES,
        "note": note,
    }


def parse_block_data_tlv(
    body: bytes,
    *,
    max_sections: int = 64,
    max_fields_per_section: int = 128,
    max_total_payload_bytes: int = 8192,
) -> dict[str, Any]:
    """Losslessly inspect an FtD `BlockData` record body as `ftd_tlv_v1` sections and fields.

    Accepts the record body returned by `decode_block_data_records` (with the outer 3-byte
    `block_index` already stripped). Never mutates input bytes and never raises on unknown or
    malformed framing; returns a `raw_hex_fallback` dict instead. Full framing is always
    validated across the entire record before applying output size caps.
    """
    if not isinstance(body, (bytes, bytearray, memoryview)):
        raise ValueError(f"BlockData body must be bytes-like, got {type(body).__name__}")
    raw = bytes(body)
    total = len(raw)
    if total < 6:
        return _tlv_fallback(raw, f"Body shorter than 6-byte header ({total} bytes)")

    len_a = int.from_bytes(raw[0:4], "little")
    len_b = int.from_bytes(raw[4:6], "little")
    if 6 + len_a + len_b != total:
        return _tlv_fallback(
            raw,
            f"Header length mismatch (6 + {len_a} + {len_b} != {total})",
        )
    if len_a % 7 != 0:
        return _tlv_fallback(
            raw,
            f"Section directory length {len_a} is not a multiple of 7 bytes",
        )

    sec_count = len_a // 7
    if sec_count == 0 and len_b > 0:
        return _tlv_fallback(
            raw,
            f"Payload has {len_b} bytes with zero directory sections",
        )

    pb_start = 6 + len_a
    pb = raw[pb_start : pb_start + len_b]

    dir_entries: list[tuple[int, int, int]] = []
    prev_off = 0
    for i in range(sec_count):
        off = 6 + i * 7
        tag_id = raw[off] | (raw[off + 1] << 8) | (raw[off + 2] << 16)
        reserved = int.from_bytes(raw[off + 3 : off + 5], "little")
        pb_offset = int.from_bytes(raw[off + 5 : off + 7], "little")
        if i == 0 and pb_offset != 0:
            return _tlv_fallback(raw, f"First section pb_offset must be 0 (got {pb_offset})")
        if pb_offset < prev_off or pb_offset > len_b:
            return _tlv_fallback(
                raw,
                f"Non-monotonic or out-of-range pb_offset {pb_offset} at section {i} (prev={prev_off}, len_b={len_b})",
            )
        dir_entries.append((tag_id, reserved, pb_offset))
        prev_off = pb_offset

    sections: list[dict[str, Any]] = []
    rendered_payload_bytes = 0
    truncated = False
    byte_cap_reached = False
    for i, (tag_id, reserved, s_off) in enumerate(dir_entries):
        e_off = dir_entries[i + 1][2] if i + 1 < sec_count else len_b
        append_section = not byte_cap_reached and len(sections) < max_sections
        if not append_section:
            truncated = True
        append_fields = append_section
        fields: list[dict[str, Any]] = []
        pos = s_off
        while pos < e_off:
            if pos + 3 > e_off:
                return _tlv_fallback(
                    raw,
                    f"Truncated TLV field header in section {i} (tag {tag_id}) at offset {pos}/{e_off}",
                )
            field_id, flen = struct.unpack_from("<HB", pb, pos)
            val_start = pos + 3
            val_end = val_start + flen
            if val_end > e_off:
                return _tlv_fallback(
                    raw,
                    f"Truncated TLV field value in section {i} (tag {tag_id}, field {field_id}) "
                    f"at offset {pos} (len={flen}, end={val_end}, section_end={e_off})",
                )
            if append_fields:
                if len(fields) >= max_fields_per_section:
                    append_fields = False
                    truncated = True
                elif rendered_payload_bytes + flen > max_total_payload_bytes:
                    append_fields = False
                    byte_cap_reached = True
                    truncated = True
                else:
                    val = pb[val_start:val_end]
                    field_entry: dict[str, Any] = {
                        "field_id": field_id,
                        "length": flen,
                        "hex": val.hex(),
                    }
                    if flen == 4:
                        field_entry["int32_le"] = struct.unpack_from("<i", val, 0)[0]
                        f32 = struct.unpack_from("<f", val, 0)[0]
                        if math.isfinite(f32):
                            field_entry["float32_le"] = f32
                    elif flen == 8:
                        field_entry["int64_le"] = struct.unpack_from("<q", val, 0)[0]
                        f64 = struct.unpack_from("<d", val, 0)[0]
                        if math.isfinite(f64):
                            field_entry["float64_le"] = f64
                    elif flen == 12:
                        field_entry["vec3_i32"] = list(struct.unpack_from("<3i", val, 0))
                        vx, vy, vz = struct.unpack_from("<3f", val, 0)
                        if math.isfinite(vx) and math.isfinite(vy) and math.isfinite(vz):
                            field_entry["vec3_f32"] = [vx, vy, vz]
                    preview = _extract_ascii_preview(val)
                    if preview is not None:
                        field_entry["ascii_preview"] = preview
                    fields.append(field_entry)
                    rendered_payload_bytes += flen
            pos = val_end
        if pos != e_off:
            return _tlv_fallback(
                raw,
                f"Section {i} (tag {tag_id}) did not consume exact slice ({pos} != {e_off})",
            )
        if append_section:
            sections.append(
                {
                    "tag_id": tag_id,
                    "reserved": reserved,
                    "fields": fields,
                }
            )

    return {
        "format": "ftd_tlv_v1",
        "total_bytes": total,
        "len_a": len_a,
        "len_b": len_b,
        "section_count": sec_count,
        "truncated": truncated,
        "sections": sections,
    }


def decode_block_states(raw_state: str | None, count: int) -> list[str]:
    """Decode FtD `BlockState` (RLE `'=0,154'` or plain string `'000...'`) into length-`count` chars."""
    if count <= 0:
        return []
    if not raw_state:
        return ["0"] * count
    if raw_state.startswith("="):
        parts = raw_state[1:].split(",", 1)
        if len(parts) != 2:
            raise ValueError(f"Malformed RLE BlockState: {raw_state!r}")
        state_char = parts[0][0] if parts[0] else "0"
        try:
            repeat = int(parts[1].strip())
        except ValueError as exc:
            raise ValueError(f"Malformed RLE count in BlockState: {raw_state!r}") from exc
        if repeat < 0:
            raise ValueError(f"Negative RLE count in BlockState: {raw_state!r}")
        if repeat >= count:
            return [state_char] * count
        return [state_char] * repeat + ["0"] * (count - repeat)

    chars = list(raw_state[:count])
    if len(chars) < count:
        chars.extend(["0"] * (count - len(chars)))
    return chars


def encode_block_states(states: list[str]) -> str:
    """Encode per-block state characters using FtD RLE when uniform, otherwise verbatim."""
    if not states:
        return ""
    normalized = [s[0] if s else "0" for s in states]
    first = normalized[0]
    if all(ch == first for ch in normalized):
        return f"={first},{len(normalized)}"
    return "".join(normalized)


# Canonical From The Depths root Vehicle construct GUID (`Vehicle_e63040c.item`).
DEFAULT_VEHICLE_CONSTRUCT_GUID = "e63040c9-0027-4fd3-be30-67fe3e950140"


def make_blank_blueprint_raw(name: str = "New Blueprint") -> dict[str, Any]:
    """Create a minimal valid FtD `.blueprint` root dictionary with a 32-slot `COL` palette."""
    bp_name = str(name).strip() or "New Blueprint"
    return {
        "Name": bp_name,
        "Version": 1,
        "FileModelVersion": {"Major": 1, "Minor": 0},
        "ItemDictionary": {"0": DEFAULT_VEHICLE_CONSTRUCT_GUID},
        "SavedTotalBlockCount": 0,
        "SavedMaterialCost": 0.0,
        "ContainedMaterialCost": 0.0,
        "Blueprint": {
            "ItemNumber": 0,
            "BlockIds": [],
            "BLP": [],
            "BLR": [],
            "BCI": [],
            "BlockData": "",
            "BlockState": "",
            "BlockStringData": [],
            "BlockStringDataIds": [],
            "BlockCount": 0,
            "AliveCount": 0,
            "TotalBlockCount": 0,
            "ContainedMaterialCost": 0.0,
            "MinCords": "0,0,0",
            "MaxCords": "0,0,0",
            "COL": list(_DEFAULT_COL_PALETTE),
            "SCs": [],
            "GameVersion": "FtD-CAD-T4",
            "blueprintName": bp_name,
            "blueprintVersion": 1,
            "designChanged": False,
            "PersistentBlockIndex": 0,
            "PersistentSubObjectIndex": 0,
            "SerialisedInfo": {"JsonDictionary": {}, "IsEmpty": True},
            "LocalPosition": "0,0,0",
            "LocalRotation": "0,0,0,1",
        },
    }


def get_construct_node(raw: dict[str, Any], construct_index: int) -> dict[str, Any]:
    """Return the construct dict at pre-order DFS `construct_index` matching `blueprint.py`."""
    if not isinstance(raw, dict) or not isinstance(raw.get("Blueprint"), dict):
        raise ValueError("Invalid blueprint JSON: missing top-level 'Blueprint' object")
    if isinstance(construct_index, bool) or not isinstance(construct_index, int) or construct_index < 0:
        raise IndexError(f"Construct index out of range: {construct_index}")

    cursor = 0

    def walk(node: dict[str, Any]) -> dict[str, Any] | None:
        nonlocal cursor
        if cursor == construct_index:
            return node
        cursor += 1
        for sc in node.get("SCs") or []:
            if not isinstance(sc, dict):
                continue
            found = walk(sc)
            if found is not None:
                return found
        return None

    result = walk(raw["Blueprint"])
    if result is None:
        raise IndexError(f"Construct index {construct_index} out of range (construct count: {cursor})")
    return result


def _as_finite_int(value: Any, label: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a finite number, got bool")
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a finite number, got {value!r}") from exc
    if not math.isfinite(num):
        raise ValueError(f"{label} must be finite, got {value!r}")
    return int(round(num))


def _recalculate_totals_and_cost(
    root_bp: dict[str, Any],
    item_dict: dict[str, Any],
    catalog: Catalog,
    cloned_node_ids: set[int] | None = None,
) -> tuple[int, float]:
    """Recursively update `TotalBlockCount` on cloned nodes and sum total block material cost."""
    total_cost = 0.0

    def walk(node: dict[str, Any]) -> int:
        nonlocal total_cost
        block_ids = node.get("BlockIds") or []
        own_count = len(block_ids)
        for raw_bid in block_ids:
            if raw_bid is None:
                continue
            guid = item_dict.get(str(raw_bid))
            if guid is not None:
                item = catalog.get(str(guid))
                if item is not None and math.isfinite(item.cost):
                    total_cost += item.cost

        subtree_total = own_count
        for sc in node.get("SCs") or []:
            if not isinstance(sc, dict):
                continue
            subtree_total += walk(sc)

        if cloned_node_ids is None or id(node) in cloned_node_ids:
            node["TotalBlockCount"] = subtree_total
        return subtree_total

    total_blocks = walk(root_bp)
    return total_blocks, round(total_cost, 4)


def _clone_raw_for_construct_mutation(
    raw: dict[str, Any],
    construct_index: int,
) -> tuple[dict[str, Any], dict[str, Any], set[int]]:
    """Shallow-copy root, ItemDictionary, and ONLY the ancestor/target path for `construct_index`."""
    if not isinstance(raw, dict) or not isinstance(raw.get("Blueprint"), dict):
        raise ValueError("Invalid blueprint JSON: missing top-level 'Blueprint' object")
    if isinstance(construct_index, bool) or not isinstance(construct_index, int) or construct_index < 0:
        raise IndexError(f"Construct index out of range: {construct_index}")

    updated = dict(raw)
    orig_item_dict = raw.get("ItemDictionary")
    if orig_item_dict is None:
        updated["ItemDictionary"] = {}
    elif isinstance(orig_item_dict, dict):
        updated["ItemDictionary"] = dict(orig_item_dict)
    else:
        raise ValueError("Invalid blueprint JSON: 'ItemDictionary' must be an object")

    cursor = 0
    target_node: dict[str, Any] | None = None
    cloned_node_ids: set[int] = set()

    def clone_path(node: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        nonlocal cursor, target_node
        if cursor == construct_index:
            cursor += 1
            cloned = dict(node)
            cloned_node_ids.add(id(cloned))
            target_node = cloned
            return cloned, True
        cursor += 1
        scs = node.get("SCs")
        if not isinstance(scs, list) or not scs:
            return node, False
        new_scs: list[Any] | None = None
        found_here = False
        for i, sc in enumerate(scs):
            if not isinstance(sc, dict):
                continue
            if found_here:
                break
            cloned_sc, found = clone_path(sc)
            if found:
                new_scs = list(scs)
                new_scs[i] = cloned_sc
                found_here = True
        if found_here:
            cloned = dict(node)
            cloned["SCs"] = new_scs
            cloned_node_ids.add(id(cloned))
            return cloned, True
        return node, False

    cloned_bp, found = clone_path(raw["Blueprint"])
    if not found or target_node is None:
        raise IndexError(f"Construct index {construct_index} out of range (construct count: {cursor})")
    updated["Blueprint"] = cloned_bp
    return updated, target_node, cloned_node_ids


def _remap_bei_stream(old_bei: list[Any], old_to_new_index: dict[int, int], new_count: int) -> list[Any]:
    """Remap legacy `BEI` packed stream `[block_index, count, f_0, ..., f_{count-1}, ...]`."""
    remapped: list[Any] = []
    pos = 0
    total = len(old_bei)
    while pos + 2 <= total:
        try:
            old_idx = int(round(float(old_bei[pos])))
            val_count = int(round(float(old_bei[pos + 1])))
        except (TypeError, ValueError):
            break
        if val_count < 0 or pos + 2 + val_count > total:
            break
        mapped = old_to_new_index.get(old_idx)
        if mapped is not None and 0 <= mapped < new_count:
            remapped.append(float(mapped))
            remapped.append(old_bei[pos + 1])
            remapped.extend(old_bei[pos + 2 : pos + 2 + val_count])
        pos += 2 + val_count
    return remapped


def apply_construct_mutations_to_raw(
    raw: dict[str, Any],
    construct_index: int,
    *,
    catalog: Catalog,
    new_blocks: list[dict[str, Any]],
    old_to_new_index: dict[int, int],
) -> dict[str, Any]:
    """Apply block mutations to one construct without mutating `raw`, preserving untouched data."""
    updated, node, cloned_node_ids = _clone_raw_for_construct_mutation(raw, construct_index)
    item_dict: dict[str, Any] = updated["ItemDictionary"]

    guid_to_id: dict[str, int] = {}
    max_existing_id = 0
    for key, val in item_dict.items():
        try:
            int_key = int(key)
        except (TypeError, ValueError):
            continue
        if int_key > max_existing_id:
            max_existing_id = int_key
        guid_str = str(val)
        prev = guid_to_id.get(guid_str)
        if prev is None or int_key < prev:
            guid_to_id[guid_str] = int_key
    next_id = max_existing_id + 1

    old_block_ids = node.get("BlockIds") or []
    old_count = len(old_block_ids)
    old_records = decode_block_data_records(node.get("BlockData"))
    old_states = decode_block_states(node.get("BlockState"), old_count)

    new_count = len(new_blocks)
    block_ids: list[int] = []
    blp: list[str] = []
    blr: list[int] = []
    bci: list[int] = []
    new_states: list[str] = []

    new_to_old: dict[int, int] = {}
    for old_idx, new_idx in old_to_new_index.items():
        if 0 <= new_idx < new_count:
            new_to_old[new_idx] = old_idx

    new_records: dict[int, bytes] = {}
    for old_idx, body in old_records.items():
        mapped_idx = old_to_new_index.get(old_idx)
        if mapped_idx is not None and 0 <= mapped_idx < new_count:
            new_records[mapped_idx] = body

    min_x = min_y = min_z = 0
    max_x = max_y = max_z = 0
    has_bounds = False

    for new_idx, entry in enumerate(new_blocks):
        guid_raw = entry.get("guid")
        if guid_raw:
            guid_str = str(guid_raw)
            block_id = guid_to_id.get(guid_str)
            if block_id is None:
                block_id = next_id
                next_id += 1
                item_dict[str(block_id)] = guid_str
                guid_to_id[guid_str] = block_id
        elif entry.get("block_id") is not None:
            block_id = int(entry["block_id"])
            guid_str = str(item_dict.get(str(block_id)) or "")
        else:
            raise ValueError(f"Block entry at index {new_idx} must specify 'guid' or 'block_id'")

        pos = entry.get("position")
        if not isinstance(pos, (list, tuple)) or len(pos) != 3:
            raise ValueError(f"Block entry at index {new_idx} must have a 3-element 'position'")
        px = _as_finite_int(pos[0], "position[0]")
        py = _as_finite_int(pos[1], "position[1]")
        pz = _as_finite_int(pos[2], "position[2]")

        rot_idx = _as_finite_int(entry.get("rotation_index", 0), "rotation_index") % 24
        color_idx = _as_finite_int(entry.get("color_index", 0), "color_index")

        block_ids.append(block_id)
        blp.append(f"{px},{py},{pz}")
        blr.append(rot_idx)
        bci.append(color_idx)

        # Compute exact occupied multi-voxel bounds for MinCords / MaxCords.
        item = catalog.get(guid_str) if guid_str else None
        if item is not None and (
            item.size_neg[0] or item.size_neg[1] or item.size_neg[2]
            or item.size_pos[0] or item.size_pos[1] or item.size_pos[2]
        ):
            rm = blr_matrix(rot_idx)
            snx, sny, snz = -item.size_neg[0], -item.size_neg[1], -item.size_neg[2]
            spx, spy, spz = item.size_pos[0], item.size_pos[1], item.size_pos[2]
            bx0 = px + min(rm[0][0] * snx, rm[0][0] * spx) + min(rm[0][1] * sny, rm[0][1] * spy) + min(rm[0][2] * snz, rm[0][2] * spz)
            bx1 = px + max(rm[0][0] * snx, rm[0][0] * spx) + max(rm[0][1] * sny, rm[0][1] * spy) + max(rm[0][2] * snz, rm[0][2] * spz)
            by0 = py + min(rm[1][0] * snx, rm[1][0] * spx) + min(rm[1][1] * sny, rm[1][1] * spy) + min(rm[1][2] * snz, rm[1][2] * spz)
            by1 = py + max(rm[1][0] * snx, rm[1][0] * spx) + max(rm[1][1] * sny, rm[1][1] * spy) + max(rm[1][2] * snz, rm[1][2] * spz)
            bz0 = pz + min(rm[2][0] * snx, rm[2][0] * spx) + min(rm[2][1] * sny, rm[2][1] * spy) + min(rm[2][2] * snz, rm[2][2] * spz)
            bz1 = pz + max(rm[2][0] * snx, rm[2][0] * spx) + max(rm[2][1] * sny, rm[2][1] * spy) + max(rm[2][2] * snz, rm[2][2] * spz)
        else:
            bx0 = bx1 = px
            by0 = by1 = py
            bz0 = bz1 = pz

        if not has_bounds:
            min_x, max_x = bx0, bx1
            min_y, max_y = by0, by1
            min_z, max_z = bz0, bz1
            has_bounds = True
        else:
            if bx0 < min_x:
                min_x = bx0
            if bx1 > max_x:
                max_x = bx1
            if by0 < min_y:
                min_y = by0
            if by1 > max_y:
                max_y = by1
            if bz0 < min_z:
                min_z = bz0
            if bz1 > max_z:
                max_z = bz1

        explicit_body = entry.get("block_data_body")
        if explicit_body is not None:
            new_records[new_idx] = bytes(explicit_body)

        explicit_state = entry.get("block_state")
        if explicit_state is not None:
            state_str = str(explicit_state)
            new_states.append(state_str[0] if state_str else "0")
        elif new_idx in new_to_old and 0 <= new_to_old[new_idx] < len(old_states):
            new_states.append(old_states[new_to_old[new_idx]])
        else:
            new_states.append("0")

    node["BlockIds"] = block_ids
    node["BLP"] = blp
    node["BLR"] = blr
    node["BCI"] = bci
    node["BlockData"] = encode_block_data_records(new_records)
    node["BlockState"] = encode_block_states(new_states)

    # Remap BlockStringDataIds / BlockStringData preserving multiple entries per block.
    old_str_ids = node.get("BlockStringDataIds")
    old_str_data = node.get("BlockStringData")
    string_pairs: list[tuple[int, Any]] = []
    had_strings = isinstance(old_str_ids, list) and isinstance(old_str_data, list) and bool(old_str_ids or old_str_data)
    if had_strings:
        for raw_old_idx, str_val in zip(old_str_ids, old_str_data):
            try:
                old_idx_int = int(raw_old_idx)
            except (TypeError, ValueError):
                continue
            mapped_idx = old_to_new_index.get(old_idx_int)
            if mapped_idx is not None and 0 <= mapped_idx < new_count:
                string_pairs.append((mapped_idx, str_val))

    has_extra_strings = False
    for new_idx, entry in enumerate(new_blocks):
        extra_list = entry.get("string_data_entries")
        if extra_list:
            has_extra_strings = True
            for s_val in extra_list:
                string_pairs.append((new_idx, s_val))

    if had_strings or has_extra_strings:
        string_pairs.sort(key=lambda kv: kv[0])
        node["BlockStringDataIds"] = [k for k, _ in string_pairs]
        node["BlockStringData"] = [v for _, v in string_pairs]

    # Remap legacy BP1 / BP2 parallel per-block parameter arrays if non-empty.
    for bp_key, entry_key in (("BP1", "bp1"), ("BP2", "bp2")):
        old_bp_arr = node.get(bp_key)
        if isinstance(old_bp_arr, list) and old_bp_arr:
            remapped_bp: list[Any] = []
            for new_idx, entry in enumerate(new_blocks):
                if entry_key in entry and entry[entry_key] is not None:
                    remapped_bp.append(entry[entry_key])
                elif new_idx in new_to_old and 0 <= new_to_old[new_idx] < len(old_bp_arr):
                    remapped_bp.append(old_bp_arr[new_to_old[new_idx]])
                else:
                    remapped_bp.append("0,0,0,0")
            node[bp_key] = remapped_bp

    # Remap legacy BEI packed float stream if non-empty.
    old_bei = node.get("BEI")
    if isinstance(old_bei, list) and old_bei:
        node["BEI"] = _remap_bei_stream(old_bei, old_to_new_index, new_count)

    node["BlockCount"] = new_count
    node["AliveCount"] = sum(1 for ch in new_states if ch == "0")
    if has_bounds:
        node["MinCords"] = f"{min_x},{min_y},{min_z}"
        node["MaxCords"] = f"{max_x},{max_y},{max_z}"
    else:
        node["MinCords"] = "0,0,0"
        node["MaxCords"] = "0,0,0"

    total_blocks, total_cost = _recalculate_totals_and_cost(
        updated["Blueprint"],
        item_dict,
        catalog,
        cloned_node_ids=cloned_node_ids,
    )
    updated["SavedTotalBlockCount"] = total_blocks
    updated["SavedMaterialCost"] = total_cost
    return updated


def serialize_blueprint_json(raw: dict[str, Any]) -> bytes:
    """Serialize a `.blueprint` dictionary into compact UTF-8 JSON bytes."""
    return json.dumps(raw, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
