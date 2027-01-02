"""D21: automatic beam consolidator engine.

Plans replacement of contiguous runs of 1m structural blocks with single
2m/3m/4m beam blocks.  The returned ``ops`` use the exact
``BlueprintWorkspace.apply_operation`` schemas from ``editor.py``:

* ``delete_blocks``: ``{"type", "construct_index", "block_indices"}``
* ``place_blocks``: ``{"type", "construct_index", "blocks": [{"guid",
  "position", "rotation_index", "color_index"}, ...]}``
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from .rotations import blr_matrix, parse_vec3

BEAM_LENGTHS: tuple[int, ...] = (4, 3, 2)
MAX_PLACE_BLOCKS_PER_OP: int = 20_000

_AXIS_ORDER: dict[str, int] = {"z": 0, "x": 1, "y": 2}
_AXIS_INDEX: dict[str, int] = {"x": 0, "y": 1, "z": 2}
_AXIS_NAME_BY_INDEX: tuple[str, str, str] = ("x", "y", "z")

_BAD_NAME_TOKENS: frozenset[str] = frozenset({
    "slope", "wedge", "corner", "triangle", "pole", "duct", "strut",
    "plate", "prism", "pyramid", "offset", "transition", "window",
    "porthole", "mimic", "hologram", "cage", "morph", "variant",
    "mirrored", "inverted",
})
_FUNCTIONAL_ROLES: frozenset[str] = frozenset({
    "decoration",
    "subconstruct_mount",
    "weapon",
    "engine",
    "heart",
    "volatile",
    "volatile_explosive",
})

_UNIT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^(.+?)\s+1m\s+block$"),
    re.compile(r"^(.+?)\s+1m$"),
    re.compile(r"^(.+?)\s+block$"),
    re.compile(r"^(.+?)\s+cube$"),
)

_BEAM_PATTERNS: tuple[tuple[re.Pattern[str], bool], ...] = (
    # (pattern, length group is 2 when the length prefixes the name)
    (re.compile(r"^(.+?)\s+beam\s*\((\d+)m\)$"), False),
    (re.compile(r"^(.+?)\s+\((\d+)m\)\s+beam$"), False),
    (re.compile(r"^(.+?)\s+(\d+)m\s+beam$"), False),
    (re.compile(r"^(.+?)\s+beam\s+(\d+)m$"), False),
    (re.compile(r"^(\d+)m\s+(.+?)\s+beam$"), True),
    (re.compile(r"^(.+?)\s+(\d+)m$"), False),
)


class BeamOptimizeError(ValueError):
    """Raised when beam consolidation inputs are invalid."""


def _normalize_name(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip().lower().replace("_", " ").replace("-", " ")
    return re.sub(r"\s+", " ", text).strip()


def _name_tokens(value: Any) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", _normalize_name(value)))


def _has_bad_token(item: Any) -> bool:
    tokens = _name_tokens(getattr(item, "display_name", "")) | _name_tokens(
        getattr(item, "raw_name", "")
    )
    return bool(tokens & _BAD_NAME_TOKENS)


def _item_names(item: Any) -> list[str]:
    names: list[str] = []
    for attr in ("display_name", "raw_name"):
        name = _normalize_name(getattr(item, attr, ""))
        if name and name not in names:
            names.append(name)
    return names


def _dims(item: Any) -> list[int] | None:
    try:
        sn = getattr(item, "size_neg")
        sp = getattr(item, "size_pos")
        if len(sn) != 3 or len(sp) != 3:
            return None
        dims: list[int] = []
        for idx in range(3):
            if (
                isinstance(sn[idx], bool)
                or not isinstance(sn[idx], int)
                or isinstance(sp[idx], bool)
                or not isinstance(sp[idx], int)
            ):
                return None
            dims.append(sn[idx] + sp[idx] + 1)
        return dims
    except (TypeError, ValueError, AttributeError):
        return None


def _is_beam_shape(item: Any, length: int) -> bool:
    dims = _dims(item)
    if dims is None or sorted(dims) != [1, 1, int(length)]:
        return False
    try:
        voxel_count = getattr(item, "voxel_count")
        return (
            isinstance(voxel_count, int)
            and not isinstance(voxel_count, bool)
            and voxel_count == length
        )
    except (TypeError, ValueError, AttributeError):
        return False


def _is_unit_cube_item(item: Any) -> bool:
    sn = getattr(item, "size_neg", None)
    sp = getattr(item, "size_pos", None)
    if not isinstance(sn, (list, tuple)) or not isinstance(sp, (list, tuple)):
        return False
    return (
        list(sn) == [0, 0, 0]
        and list(sp) == [0, 0, 0]
        and _dims(item) == [1, 1, 1]
        and _safe_int(getattr(item, "voxel_count", None)) == 1
    )


def _safe_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return None


def _catalog_items(catalog: Any) -> list[Any]:
    items = getattr(catalog, "items", None)
    if isinstance(items, dict):
        return list(items.values())
    if isinstance(items, (list, tuple)):
        return list(items)
    raise BeamOptimizeError("catalog must expose an items mapping")


def _catalog_get(catalog: Any, guid: Any) -> Any | None:
    if not isinstance(guid, str) or not guid:
        return None
    getter = getattr(catalog, "get", None)
    if callable(getter):
        try:
            item = getter(guid)
        except Exception:
            item = None
        if item is not None:
            return item
    items = getattr(catalog, "items", None)
    if isinstance(items, dict):
        return items.get(guid)
    return None


def _is_structural_category(category: Any) -> bool:
    return isinstance(category, str) and "structural" in category.strip().lower()


def _unit_stems(item: Any) -> set[str]:
    stems: set[str] = set()
    material = _normalize_name(getattr(item, "material_group", ""))
    for name in _item_names(item):
        matched = False
        for pattern in _UNIT_PATTERNS:
            match = pattern.match(name)
            if match:
                stem = match.group(1).strip()
                stems.add(stem)
                if material and (stem == material or stem.endswith(f" {material}")):
                    stems.add(material)
                matched = True
                break
        if not matched and material and name == material:
            stems.add(material)
    return stems


def _beam_stems(item: Any) -> list[tuple[str, int]]:
    found: list[tuple[str, int]] = []
    for name in _item_names(item):
        for pattern, length_first in _BEAM_PATTERNS:
            match = pattern.match(name)
            if not match:
                continue
            if length_first:
                length = int(match.group(1))
                stem = match.group(2).strip()
            else:
                stem = match.group(1).strip()
                length = int(match.group(2))
            if (stem, length) not in found:
                found.append((stem, length))
            break
    return found


def _normalize_beam_families(raw: Any) -> dict[str, dict[int, str]]:
    if not isinstance(raw, dict):
        raise BeamOptimizeError("beam_families must be a dict mapping unit guid to {length: beam guid}")
    out: dict[str, dict[int, str]] = {}
    for unit_guid, mapping in raw.items():
        if not isinstance(unit_guid, str) or not unit_guid.strip():
            raise BeamOptimizeError("beam_families keys must be non-empty strings")
        if not isinstance(mapping, dict):
            raise BeamOptimizeError(f"beam_families[{unit_guid!r}] must be a dict")
        inner: dict[int, str] = {}
        for length, beam_guid in mapping.items():
            if isinstance(length, bool) or not isinstance(length, int):
                raise BeamOptimizeError("beam_families lengths must be integers")
            if length not in BEAM_LENGTHS:
                raise BeamOptimizeError(f"beam_families length must be one of {BEAM_LENGTHS}, got {length!r}")
            if not isinstance(beam_guid, str) or not beam_guid.strip():
                raise BeamOptimizeError("beam_families beam guids must be non-empty strings")
            inner[length] = beam_guid.strip()
        out[unit_guid.strip()] = inner
    return out


def discover_beam_families(
    catalog: Any,
    beam_families: dict[str, dict[int, str]] | None = None,
) -> dict[str, dict[int, str]]:
    """Discover ``{unit_guid: {2: guid, 3: guid, 4: guid}}`` beam families.

    A unit is a pure 1x1x1 structural block whose name is a ``<stem> Block``
    (or ``<stem> 1m [Block]``); a beam is a same-category, same-material item
    named ``<stem> <L>m Beam`` whose voxel shape is exactly 1x1xL.  Slopes,
    wedges, corners, triangles, poles, ducts and other bad-token names are
    never matched.  An explicit ``beam_families`` override, when given, is
    validated and returned normalized instead of discovering.
    """
    if beam_families is not None:
        return _normalize_beam_families(beam_families)
    if catalog is None:
        raise BeamOptimizeError("catalog is required")
    items = _catalog_items(catalog)

    units: list[tuple[Any, set[str]]] = []
    for item in items:
        if not _is_structural_category(getattr(item, "category", "")):
            continue
        if not _is_unit_cube_item(item):
            continue
        roles = set(getattr(item, "roles", None) or [])
        if roles & _FUNCTIONAL_ROLES:
            continue
        if _has_bad_token(item):
            continue
        if any("beam" in _name_tokens(name) for name in _item_names(item)):
            continue
        stems = _unit_stems(item)
        if stems:
            units.append((item, stems))

    families: dict[str, dict[int, str]] = {}
    for unit, stems in sorted(units, key=lambda pair: str(getattr(pair[0], "guid", ""))):
        unit_guid = getattr(unit, "guid", None)
        if not isinstance(unit_guid, str) or not unit_guid:
            continue
        unit_category = str(getattr(unit, "category", "")).strip().lower()
        unit_material = _normalize_name(getattr(unit, "material_group", ""))
        if not unit_material:
            continue
        mapping: dict[int, str] = {}
        for length in (2, 3, 4):
            candidates: list[Any] = []
            for item in items:
                if getattr(item, "guid", None) == unit_guid:
                    continue
                if str(getattr(item, "category", "")).strip().lower() != unit_category:
                    continue
                material = _normalize_name(getattr(item, "material_group", ""))
                if material != unit_material:
                    continue
                roles = set(getattr(item, "roles", None) or [])
                if roles & _FUNCTIONAL_ROLES:
                    continue
                if _has_bad_token(item):
                    continue
                if not _is_beam_shape(item, length):
                    continue
                if any(stem in stems and beam_length == length for stem, beam_length in _beam_stems(item)):
                    candidates.append(item)
            if candidates:
                candidates.sort(key=lambda it: (
                    bool(getattr(it, "is_dup", False)),
                    len(str(getattr(it, "display_name", "") or "")),
                    str(getattr(it, "guid", "")),
                ))
                mapping[length] = str(candidates[0].guid)
        if mapping:
            families[unit_guid] = mapping
    return {guid: families[guid] for guid in sorted(families)}


# Singular alias for convenience.
discover_beam_family = discover_beam_families


def _rotated_offsets(item: Any, blr: int) -> list[tuple[int, int, int]]:
    sn = item.size_neg
    sp = item.size_pos
    rot = blr_matrix(blr)
    offsets: list[tuple[int, int, int]] = []
    for ox in range(-int(sn[0]), int(sp[0]) + 1):
        for oy in range(-int(sn[1]), int(sp[1]) + 1):
            for oz in range(-int(sn[2]), int(sp[2]) + 1):
                offsets.append((
                    rot[0][0] * ox + rot[0][1] * oy + rot[0][2] * oz,
                    rot[1][0] * ox + rot[1][1] * oy + rot[1][2] * oz,
                    rot[2][0] * ox + rot[2][1] * oy + rot[2][2] * oz,
                ))
    return offsets


def beam_voxels(item: Any, position: Any, blr: int) -> list[tuple[int, int, int]]:
    """Return world/local voxels occupied by ``item`` at ``position``/``blr``."""
    px, py, pz = (int(position[0]), int(position[1]), int(position[2]))
    return [(px + ox, py + oy, pz + oz) for ox, oy, oz in _rotated_offsets(item, blr)]


def _validate_anchor(anchor: Any) -> tuple[int, int, int]:
    if not isinstance(anchor, (list, tuple)) or len(anchor) != 3:
        raise BeamOptimizeError("anchor must be a 3-element integer coordinate")
    coords: list[int] = []
    for idx, value in enumerate(anchor):
        if isinstance(value, bool) or not isinstance(value, int):
            raise BeamOptimizeError(f"anchor[{idx}] must be an integer, got {value!r}")
        coords.append(value)
    return (coords[0], coords[1], coords[2])


def find_beam_blr(
    item: Any,
    axis: str,
    length: int | None = None,
    anchor: tuple[int, int, int] = (0, 0, 0),
) -> int | None:
    """Smallest BLR whose rotated footprint is exactly ``anchor + k*axis_dir``.

    The placement anchor is the run start cell itself (zero overhang/shift).
    Returns ``None`` when no BLR in ``0..23`` matches exactly.
    """
    if not isinstance(axis, str) or axis.strip().lower() not in _AXIS_INDEX:
        raise BeamOptimizeError(f"axis must be one of 'x', 'y', 'z', got {axis!r}")
    axis_key = axis.strip().lower()
    ax_idx = _AXIS_INDEX[axis_key]
    if length is None:
        length = _safe_int(getattr(item, "voxel_count", None))
        if length is None:
            return None
    elif isinstance(length, bool) or not isinstance(length, int) or length <= 0:
        raise BeamOptimizeError(f"length must be a positive integer, got {length!r}")
    if item is None:
        return None
    start = _validate_anchor(anchor)
    target: set[tuple[int, int, int]] = set()
    for k in range(length):
        cell = list(start)
        cell[ax_idx] += k
        target.add((cell[0], cell[1], cell[2]))
    try:
        for blr in range(24):
            offsets = _rotated_offsets(item, blr)
            if len(offsets) != length:
                continue
            footprint = {(start[0] + ox, start[1] + oy, start[2] + oz) for ox, oy, oz in offsets}
            if footprint == target:
                return blr
    except (AttributeError, TypeError, ValueError, IndexError):
        return None
    return None


# Aliases with the same semantics.
beam_blr_for_axis = find_beam_blr
find_beam_rotation = find_beam_blr


def _beam_orientation_template(
    item: Any, axis: str, length: int
) -> tuple[int, tuple[int, int, int]] | None:
    """Return the smallest exact-footprint ``(blr, zero_delta)`` match."""
    blr = find_beam_blr(item, axis, length, (0, 0, 0))
    if blr is not None:
        return blr, (0, 0, 0)
    return None


def _require_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BeamOptimizeError(f"{name} must be an integer, got {value!r}")
    return value


def _validate_region_bound(value: Any, name: str) -> tuple[int, int, int]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise BeamOptimizeError(f"{name} must be a 3-element integer coordinate")
    return (
        _require_int(value[0], f"{name}[0]"),
        _require_int(value[1], f"{name}[1]"),
        _require_int(value[2], f"{name}[2]"),
    )


def _mount_positions(loaded: Any, construct_index: int) -> set[tuple[int, int, int]]:
    mounts: set[tuple[int, int, int]] = set()
    scene = getattr(loaded, "scene", None)
    if not isinstance(scene, dict):
        return mounts
    constructs = scene.get("constructs")
    if not isinstance(constructs, (list, tuple)):
        return mounts
    for entry in constructs:
        if not isinstance(entry, dict):
            continue
        if entry.get("parent_index") != construct_index:
            continue
        raw_pos = entry.get("local_position")
        if raw_pos is None:
            continue
        fx, fy, fz = parse_vec3(raw_pos)
        mounts.add((int(round(fx)), int(round(fy)), int(round(fz))))
    return mounts


def _block_data_indices(loaded: Any, construct_index: int) -> set[int]:
    indices: set[int] = set()
    for method_name in ("get_block_data_map", "get_block_string_data_map"):
        method = getattr(loaded, method_name, None)
        if not callable(method):
            continue
        try:
            mapping = method(construct_index)
        except Exception:
            continue
        if not isinstance(mapping, dict):
            continue
        for key, value in mapping.items():
            if isinstance(key, bool):
                continue
            if method_name == "get_block_string_data_map":
                if not value:
                    continue
            try:
                indices.add(int(key))
            except (TypeError, ValueError):
                continue
    return indices


def _record_has_block_data(record: Any) -> bool:
    if getattr(record, "has_block_data", False):
        return True
    if getattr(record, "has_string_data", False):
        return True
    if _safe_int(getattr(record, "block_data_bytes", None)):
        return True
    for attr in ("block_data_b64", "block_data", "block_data_body"):
        value = getattr(record, attr, None)
        if value:
            return True
    string_data = getattr(record, "string_data", None)
    if string_data:
        return True
    return False


def _record_position(record: Any) -> tuple[int, int, int] | None:
    raw = getattr(record, "local_position", None)
    if isinstance(raw, (list, tuple)) and len(raw) >= 3:
        coords = []
        for value in raw[:3]:
            if isinstance(value, bool):
                return None
            if isinstance(value, int):
                coords.append(value)
            elif isinstance(value, float) and value.is_integer():
                coords.append(int(value))
            else:
                return None
        return (coords[0], coords[1], coords[2])
    return None


def _record_color(record: Any) -> int:
    value = getattr(record, "color_index", 0)
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return 0


def _validate_slot_indices(
    slot_indices: Sequence[int] | None,
    expected_len: int,
) -> tuple[int, ...] | None:
    if slot_indices is None:
        return None
    if isinstance(slot_indices, (str, bytes, bytearray)) or not isinstance(
        slot_indices, Sequence
    ):
        raise BeamOptimizeError("slot_indices must be a sequence of non-negative integers")
    if len(slot_indices) != expected_len:
        raise BeamOptimizeError(
            f"slot_indices length ({len(slot_indices)}) must match construct block count ({expected_len})"
        )
    normalized: list[int] = []
    for idx, raw in enumerate(slot_indices):
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise BeamOptimizeError(
                f"slot_indices[{idx}] must be a non-negative integer, got {raw!r}"
            )
        if raw < 0:
            raise BeamOptimizeError(
                f"slot_indices[{idx}] must be non-negative, got {raw!r}"
            )
        normalized.append(raw)
    return tuple(normalized)


def _resolve_slot_index(block_index: int, slot_indices: Sequence[int] | None) -> int:
    if slot_indices is not None and 0 <= block_index < len(slot_indices):
        return int(slot_indices[block_index])
    return int(block_index)


def plan_beam_consolidation(
    loaded: Any,
    catalog: Any,
    *,
    construct_index: int = 0,
    region_min: tuple[int, int, int] | None = None,
    region_max: tuple[int, int, int] | None = None,
    preserve_paint: bool = True,
    beam_families: dict[str, dict[int, str]] | None = None,
    slot_indices: Sequence[int] | None = None,
) -> dict[str, Any]:
    """Plan greedy longest-run-first beam consolidation for one construct.

    Selection order is exact: largest length first, axis tie-break
    ``z < x < y``, then smallest ``(x, y, z)`` start coordinate.  Consumed
    voxels are never reused.  Returns the savings summary dict described in
    the D21 specification, with editor-compatible ``ops``.
    """
    ci = _require_int(construct_index, "construct_index")
    if type(preserve_paint) is not bool:
        raise BeamOptimizeError(f"preserve_paint must be a boolean, got {preserve_paint!r}")
    if (region_min is None) != (region_max is None):
        raise BeamOptimizeError("region_min and region_max must be given together")
    lo: tuple[int, int, int] | None = None
    hi: tuple[int, int, int] | None = None
    if region_min is not None and region_max is not None:
        r_min = _validate_region_bound(region_min, "region_min")
        r_max = _validate_region_bound(region_max, "region_max")
        lo = (min(r_min[0], r_max[0]), min(r_min[1], r_max[1]), min(r_min[2], r_max[2]))
        hi = (max(r_min[0], r_max[0]), max(r_min[1], r_max[1]), max(r_min[2], r_max[2]))

    if loaded is None:
        raise BeamOptimizeError("loaded blueprint is required")
    construct_blocks = getattr(loaded, "construct_blocks", None)
    if construct_blocks is None:
        raise BeamOptimizeError("loaded blueprint has no construct_blocks")
    try:
        n_constructs = len(construct_blocks)
    except TypeError as exc:
        raise BeamOptimizeError("loaded construct_blocks must be a sequence") from exc
    if ci < 0 or ci >= n_constructs:
        raise BeamOptimizeError(f"construct_index out of range: {ci}")
    if catalog is None:
        raise BeamOptimizeError("catalog is required")

    blocks = construct_blocks[ci]
    blocks_before = len(blocks)
    resolved_slots = _validate_slot_indices(slot_indices, blocks_before)
    families = (
        _normalize_beam_families(beam_families)
        if beam_families is not None
        else discover_beam_families(catalog)
    )
    block_data_ids = _block_data_indices(loaded, ci)
    mounts = _mount_positions(loaded, ci)

    skipped_block_data = 0
    skipped_mount = 0
    skipped_unmapped = 0
    groups: dict[tuple[str, int | None], dict[tuple[int, int, int], tuple[int, int]]] = {}

    for idx, record in enumerate(blocks):
        pos = _record_position(record)
        if pos is None:
            skipped_unmapped += 1
            continue
        if lo is not None and hi is not None:
            if not (lo[0] <= pos[0] <= hi[0] and lo[1] <= pos[1] <= hi[1] and lo[2] <= pos[2] <= hi[2]):
                continue
        if idx in block_data_ids or _record_has_block_data(record):
            skipped_block_data += 1
            continue
        if pos in mounts:
            skipped_mount += 1
            continue
        guid = getattr(record, "guid", None)
        family = families.get(guid) if isinstance(guid, str) else None
        if not family:
            skipped_unmapped += 1
            continue
        voxel_count = _safe_int(getattr(record, "voxel_count", None))
        if voxel_count is not None and voxel_count != 1:
            skipped_unmapped += 1
            continue
        unit_item = _catalog_get(catalog, guid)
        if unit_item is not None and not _is_unit_cube_item(unit_item):
            skipped_unmapped += 1
            continue
        color = _record_color(record)
        group_key = (guid, color if preserve_paint else None)
        pos_map = groups.setdefault(group_key, {})
        if pos not in pos_map:
            pos_map[pos] = (idx, color)

    # Generate every candidate once; consuming cells never creates new ones,
    # so sorting candidates by the greedy priority and accepting disjoint
    # ones is exactly repeated best-pick selection.
    template_cache: dict[tuple[str, str, int], tuple[int, tuple[int, int, int]] | None] = {}

    def template_for(beam_guid: str, axis: str, length: int) -> tuple[int, tuple[int, int, int]] | None:
        key = (beam_guid, axis, length)
        if key in template_cache:
            return template_cache[key]
        item = _catalog_get(catalog, beam_guid)
        result: tuple[int, tuple[int, int, int]] | None = None
        if item is not None and _is_beam_shape(item, length):
            result = _beam_orientation_template(item, axis, length)
        template_cache[key] = result
        return result

    candidates: list[tuple[tuple[int, int, tuple[int, int, int], str, int], Any]] = []
    for (unit_guid, group_color), pos_map in groups.items():
        family = families[unit_guid]
        for axis in ("z", "x", "y"):
            ax_idx = _AXIS_INDEX[axis]
            for start in pos_map:
                for length in BEAM_LENGTHS:
                    beam_guid = family.get(length)
                    if beam_guid is None:
                        continue
                    cells: list[tuple[int, int, int]] = []
                    present = True
                    for k in range(length):
                        cell = list(start)
                        cell[ax_idx] += k
                        cell_t = (cell[0], cell[1], cell[2])
                        if cell_t not in pos_map:
                            present = False
                            break
                        cells.append(cell_t)
                    if not present:
                        continue
                    template = template_for(beam_guid, axis, length)
                    if template is None:
                        continue
                    blr, delta = template
                    sort_key = (
                        -length,
                        _AXIS_ORDER[axis],
                        start,
                        unit_guid,
                        group_color if group_color is not None else -1,
                    )
                    candidates.append((sort_key, {
                        "unit_guid": unit_guid,
                        "group_color": group_color,
                        "beam_guid": beam_guid,
                        "length": length,
                        "axis": axis,
                        "start": start,
                        "cells": cells,
                        "blr": blr,
                        "delta": delta,
                    }))
    candidates.sort(key=lambda pair: pair[0])

    used_cells: set[tuple[int, int, int]] = set()
    placements: list[dict[str, Any]] = []
    removed_indices: list[int] = []
    by_length: dict[str, int] = {"4": 0, "3": 0, "2": 0}

    for _key, cand in candidates:
        group_key = (cand["unit_guid"], cand["group_color"])
        if any(cell in used_cells for cell in cand["cells"]):
            continue
        used_cells.update(cand["cells"])
        pos_map = groups[group_key]
        raw_block_indices = [pos_map[cell][0] for cell in cand["cells"]]
        block_indices = [
            _resolve_slot_index(raw_idx, resolved_slots)
            for raw_idx in raw_block_indices
        ]
        removed_indices.extend(block_indices)
        start: tuple[int, int, int] = cand["start"]
        delta: tuple[int, int, int] = cand["delta"]
        position = [start[0] - delta[0], start[1] - delta[1], start[2] - delta[2]]
        if preserve_paint and cand["group_color"] is not None and 0 <= int(cand["group_color"]) <= 31:
            color_index = int(cand["group_color"])
        else:
            color_index = 0
        by_length[str(cand["length"])] += 1
        placements.append({
            "guid": cand["beam_guid"],
            "unit_guid": cand["unit_guid"],
            "length": cand["length"],
            "axis": cand["axis"],
            "position": position,
            "rotation_index": cand["blr"],
            "color_index": color_index,
            "block_indices": block_indices,
        })

    delete_slot_indices = sorted(set(removed_indices))
    ops: list[dict[str, Any]] = []
    if placements:
        for start_idx in range(0, len(delete_slot_indices), MAX_PLACE_BLOCKS_PER_OP):
            ops.append(
                {
                    "type": "delete_blocks",
                    "construct_index": ci,
                    "block_indices": delete_slot_indices[
                        start_idx : start_idx + MAX_PLACE_BLOCKS_PER_OP
                    ],
                }
            )
        block_payloads = [
            {
                "guid": p["guid"],
                "position": list(p["position"]),
                "rotation_index": p["rotation_index"],
                "color_index": p["color_index"],
            }
            for p in placements
        ]
        for start_idx in range(0, len(block_payloads), MAX_PLACE_BLOCKS_PER_OP):
            ops.append(
                {
                    "type": "place_blocks",
                    "construct_index": ci,
                    "blocks": block_payloads[start_idx : start_idx + MAX_PLACE_BLOCKS_PER_OP],
                }
            )

    removed_unit_count = len(removed_indices)
    return {
        "construct_index": ci,
        "blocks_before": blocks_before,
        "blocks_after_delta": len(placements) - removed_unit_count,
        "removed_unit_count": removed_unit_count,
        "placed_beam_count": len(placements),
        "by_length": by_length,
        "skipped_block_data_count": skipped_block_data,
        "skipped_mount_count": skipped_mount,
        "skipped_unmapped_count": skipped_unmapped,
        "preserve_paint": preserve_paint,
        "delete_slot_indices": delete_slot_indices,
        "ops": ops,
        "placements": placements,
    }
