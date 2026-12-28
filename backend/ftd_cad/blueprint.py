"""From The Depths `.blueprint` parser, transform resolver, and summary statistics."""

from __future__ import annotations

import copy
import hashlib
import json
import math
from array import array
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, overload

from .catalog import Catalog, DEFAULT_ATTACH, DEFAULT_FLAGS, DEFAULT_LOD_COLOR
from .rotations import (
    BLR_MATRICES,
    BLR_QUATERNIONS,
    Quat,
    Vec3,
    combine_transform,
    parse_quat,
    parse_vec3,
    quat_mul,
    quat_rotate,
)
from .serializer import decode_block_data_records, get_construct_node

UNMAPPED_CATEGORY = "Unmapped"
UNMAPPED_CATEGORY_COLOR: list[float] = [0.95, 0.20, 0.65]
UNMAPPED_LOD_COLOR: list[float] = [0.95, 0.20, 0.65]
IDENTITY_POS: Vec3 = (0.0, 0.0, 0.0)
IDENTITY_ROT: Quat = (0.0, 0.0, 0.0, 1.0)


_DECO_CATEGORIES: frozenset[str] = frozenset({
    "Core_Decorations",
    "Core_ACDeco",
    "Core_Candle",
})

_AI_SENSOR_TOKENS: tuple[str, ...] = (
    "radar",
    "sonar",
    "camera",
    "rangefinder",
    "detector",
    "tracker",
    "warner",
    "acoustic",
    "snooper",
)

_AI_CARD_CLASSES: frozenset[str] = frozenset({
    "aicardslot",
    "aiconnector",
    "aigppcard",
    "aibreadboard",
    "ailocalweaponcontrol",
    "aiolwcblock",
    "antimissilecannoncontroller",
    "aiociwscontrollerblock",
    "aifailsafe",
    "aipid",
    "aiwirelessreciever",
    "aiwirelessreceiver",
    "aiwirelesstransmitter",
    "aiintervehicletransmitter",
    "aitargetprioritisationcard",
    "aiaimpointselection",
    "aicarddepreciated",
})

_MISC_DEFENSE_CLASSES: frozenset[str] = frozenset({
    "shieldprojector",
    "chaffemitter",
    "heatdecoy",
    "radardecoy",
    "sonardecoy",
    "surgeprotector",
    "repairother",
    "repairotherstatic",
    "repairself",
})

_APS_COOLER_RECOIL_CLASSES: frozenset[str] = frozenset({
    "advcannon4way",
    "advcannon5way",
    "advcannoncorner",
    "advcannonsplitter",
    "advcannonventing",
    "advcannonrecoilabsorber",
    "hydraulicrecoil",
})

_ENGINE_RESOURCE_CLASSES: frozenset[str] = frozenset({
    "electricengine",
    "rtg",
    "battery",
})


def classify_subsystem_bucket(
    *,
    category: str,
    class_name: str,
    display_name: str,
    roles: Sequence[str] = (),
) -> str | None:
    """Map a catalog block to a canonical compact subsystem bucket key (or None)."""
    cls_low = class_name.strip().lower()
    name_low = display_name.strip().lower()

    if category == "Core_APS":
        if cls_low == "advcannonfiringpiece":
            return "aps_firing_pieces"
        if cls_low == "advcannongaugeincrease":
            return "aps_gauge_increasers"
        if cls_low in ("advcannonautoloader", "advcannonbeltfeedautoloader"):
            return "aps_autoloaders"
        if cls_low == "advcannonammoclip":
            return "aps_clips"
        if cls_low == "advcannonammointake":
            return "aps_ammo_intakes"
        if cls_low in ("advcannonbarrel", "advcannonrailbarrel"):
            return "aps_barrels"
        if cls_low in _APS_COOLER_RECOIL_CLASSES or "cooler" in name_low or "heatsink" in name_low or "recoil" in name_low:
            return "aps_coolers_recoil"
        if cls_low == "advammocontroller":
            return "ammo_controllers"
        return None

    if category == "Core_CRAM":
        return "cram_parts"
    if category == "Core_Missile":
        return "missile_parts"
    if category == "Core_Plasma":
        return "plasma_parts"
    if category == "Core_Laser":
        if cls_low.startswith("particlecannon"):
            return "particle_cannon_parts"
        if "plasma" in name_low:
            return "plasma_parts"
        return "laser_parts"
    if category == "Core_Constructs":
        if "turret" in cls_low:
            return "turrets"
        if "spin" in cls_low or "piston" in cls_low or "balljoint" in cls_low:
            return "spinblocks_pistons"
        return None
    if category == "Core_AI":
        if cls_low == "aimainframe":
            return "ai_mainframes"
        if cls_low in ("smokedispenser", "ciwsjammerblock"):
            return "shields_defenses"
        if any(tok in cls_low or tok in name_low for tok in _AI_SENSOR_TOKENS):
            return "sensors_detection"
        if cls_low in _AI_CARD_CLASSES or "card" in cls_low or "card" in name_low or "connector" in cls_low:
            return "ai_cards_connectors"
        return None
    if category in ("Core_FuelEngine", "Core_SteamEngine", "Core_NuclearEngine"):
        return "engines_generators"
    if category == "Core_Resource":
        if cls_low in _ENGINE_RESOURCE_CLASSES:
            return "engines_generators"
        return None
    if category in ("Core_Air", "Core_Water", "Core_Land", "Core_ControlSurfaces"):
        return "propulsion"
    if category == "Core_RingShields":
        return "shields_defenses"
    if category == "Core_Misc":
        if cls_low in _MISC_DEFENSE_CLASSES:
            return "shields_defenses"
        if cls_low == "firecontrolcomputer":
            return "ai_cards_connectors"
        return None
    return None


def summarize_construct_subsystems(
    entries: Sequence[tuple[int, str, str, str, Sequence[str], bool, bool]],
) -> dict[str, Any]:
    """Summarize construct subsystems from per-item tuples.

    Each tuple is `(count, category, class_name, display_name, roles, is_decoration, mapped)`.
    """
    counts: dict[str, int] = {}
    top_agg: dict[tuple[str, str], int] = {}

    for count, category, class_name, display_name, roles, is_deco, mapped in entries:
        if count <= 0 or not mapped:
            continue
        bucket = classify_subsystem_bucket(
            category=category,
            class_name=class_name,
            display_name=display_name,
            roles=roles,
        )
        if bucket is not None:
            counts[bucket] = counts.get(bucket, 0) + count
        if (
            category != "Core_Structural"
            and category not in _DECO_CATEGORIES
            and not is_deco
        ):
            key = (display_name, class_name)
            top_agg[key] = top_agg.get(key, 0) + count

    top_components = [
        {"display_name": dname, "class_name": cname, "count": cnt}
        for (dname, cname), cnt in sorted(top_agg.items(), key=lambda kv: (-kv[1], kv[0][0], kv[0][1]))[:12]
    ]
    return {
        "counts": {k: counts[k] for k in sorted(counts)},
        "top_components": top_components,
    }


def armour_color_for(armour_class: float) -> tuple[float, float, float]:
    """Map block Armor Class (AC) to its Tier 1.5 heatmap sRGB color."""
    if not math.isfinite(armour_class) or armour_class <= 0.0:
        return (0.28, 0.32, 0.38)
    if armour_class <= 8.0:
        return (0.76, 0.58, 0.36)
    if armour_class <= 24.0:
        return (0.84, 0.72, 0.34)
    if armour_class <= 36.0:
        return (0.44, 0.78, 0.86)
    if armour_class <= 48.0:
        return (0.28, 0.54, 0.88)
    if armour_class <= 60.0:
        return (0.86, 0.26, 0.44)
    return (0.70, 0.30, 0.96)


@dataclass(slots=True)
class BlockRecord:
    """Compact stored metadata for instant block inspector lookups."""

    construct_index: int
    construct_name: str
    block_index: int
    block_id: int
    guid: str | None
    mesh_guid: str | None
    display_name: str
    raw_name: str
    category: str
    category_label: str
    material_group: str
    local_position: list[int]
    world_center: list[float]
    rotation_index: int
    color_index: int
    size_neg: list[int]
    size_pos: list[int]
    voxel_count: int
    cost: float
    weight: float
    health: float
    armour_class: float
    flags: dict[str, Any]
    attach_directions: dict[str, bool]
    mapped: bool
    class_name: str = ""
    roles: list[str] = None  # type: ignore[assignment]
    mirror_lateral_guid: str | None = None
    mirror_vertical_guid: str | None = None

    def __post_init__(self) -> None:
        if self.roles is None:
            self.roles = []

    def to_dict(self) -> dict[str, Any]:
        return {
            "construct_index": self.construct_index,
            "construct_name": self.construct_name,
            "block_index": self.block_index,
            "block_id": self.block_id,
            "guid": self.guid,
            "mesh_guid": self.mesh_guid,
            "display_name": self.display_name,
            "raw_name": self.raw_name,
            "category": self.category,
            "category_label": self.category_label,
            "material_group": self.material_group,
            "local_position": self.local_position,
            "world_center": self.world_center,
            "rotation_index": self.rotation_index,
            "color_index": self.color_index,
            "size_neg": self.size_neg,
            "size_pos": self.size_pos,
            "voxel_count": self.voxel_count,
            "cost": self.cost,
            "weight": self.weight,
            "health": self.health,
            "armour_class": self.armour_class,
            "flags": self.flags,
            "attach_directions": self.attach_directions,
            "mapped": self.mapped,
            "class_name": self.class_name,
            "roles": list(self.roles),
            "mirror_lateral_guid": self.mirror_lateral_guid,
            "mirror_vertical_guid": self.mirror_vertical_guid,
        }


@dataclass(slots=True)
class _ItemDescriptor:
    """Shared per-item immutable metadata for compact SoA storage and fast parsing."""

    block_id: int
    guid: str | None
    mapped: bool
    mesh_guid: str | None
    mesh_idx: int
    display_name: str
    raw_name: str
    category: str
    category_label: str
    material_group: str
    cat_rgb: tuple[float, float, float]
    lod_rgb: tuple[float, float, float]
    armour_rgb: tuple[float, float, float]
    size_neg_t: tuple[int, int, int]
    size_pos_t: tuple[int, int, int]
    local_center_t: tuple[float, float, float]
    ext_x: float
    ext_y: float
    ext_z: float
    voxel_count: int
    cost: float
    weight: float
    health: float
    armour_class: float
    cost_r: float
    weight_r: float
    health_r: float
    ac_r: float
    flags: dict[str, Any]
    attach_directions: dict[str, bool]
    class_name: str
    roles_t: tuple[str, ...]
    mirror_lateral_guid: str | None
    mirror_vertical_guid: str | None
    is_full_opaque_box: bool
    is_decoration: bool
    is_unit_cube: bool


class ConstructBlockList(Sequence[BlockRecord]):
    """Compact Structure-of-Arrays sequence yielding `BlockRecord` on demand."""

    __slots__ = (
        "construct_index",
        "construct_name",
        "item_palette",
        "block_ids",
        "local_px",
        "local_py",
        "local_pz",
        "world_cx",
        "world_cy",
        "world_cz",
        "rotation_indices",
        "color_indices",
        "item_palette_indices",
    )

    def __init__(
        self,
        construct_index: int,
        construct_name: str,
        item_palette: list[_ItemDescriptor],
        block_ids: array,
        local_px: array,
        local_py: array,
        local_pz: array,
        world_cx: array,
        world_cy: array,
        world_cz: array,
        rotation_indices: array,
        color_indices: array,
        item_palette_indices: array,
    ) -> None:
        self.construct_index = construct_index
        self.construct_name = construct_name
        self.item_palette = item_palette
        self.block_ids = block_ids
        self.local_px = local_px
        self.local_py = local_py
        self.local_pz = local_pz
        self.world_cx = world_cx
        self.world_cy = world_cy
        self.world_cz = world_cz
        self.rotation_indices = rotation_indices
        self.color_indices = color_indices
        self.item_palette_indices = item_palette_indices

    def __len__(self) -> int:
        return len(self.block_ids)

    def _record_at(self, idx: int) -> BlockRecord:
        desc = self.item_palette[self.item_palette_indices[idx]]
        return BlockRecord(
            construct_index=self.construct_index,
            construct_name=self.construct_name,
            block_index=idx,
            block_id=int(self.block_ids[idx]),
            guid=desc.guid,
            mesh_guid=desc.mesh_guid,
            display_name=desc.display_name,
            raw_name=desc.raw_name,
            category=desc.category,
            category_label=desc.category_label,
            material_group=desc.material_group,
            local_position=[int(self.local_px[idx]), int(self.local_py[idx]), int(self.local_pz[idx])],
            world_center=[
                round(self.world_cx[idx], 4),
                round(self.world_cy[idx], 4),
                round(self.world_cz[idx], 4),
            ],
            rotation_index=int(self.rotation_indices[idx]),
            color_index=int(self.color_indices[idx]),
            size_neg=list(desc.size_neg_t),
            size_pos=list(desc.size_pos_t),
            voxel_count=desc.voxel_count,
            cost=desc.cost_r,
            weight=desc.weight_r,
            health=desc.health_r,
            armour_class=desc.ac_r,
            flags=desc.flags,
            attach_directions=desc.attach_directions,
            mapped=desc.mapped,
            class_name=desc.class_name,
            roles=list(desc.roles_t),
            mirror_lateral_guid=desc.mirror_lateral_guid,
            mirror_vertical_guid=desc.mirror_vertical_guid,
        )

    @overload
    def __getitem__(self, idx: int) -> BlockRecord: ...

    @overload
    def __getitem__(self, idx: slice) -> list[BlockRecord]: ...

    def __getitem__(self, idx: int | slice) -> BlockRecord | list[BlockRecord]:
        n = len(self.block_ids)
        if isinstance(idx, slice):
            return [self._record_at(i) for i in range(*idx.indices(n))]
        if idx < 0:
            idx += n
        if idx < 0 or idx >= n:
            raise IndexError(f"Block index out of range: {idx}")
        return self._record_at(idx)

    def __iter__(self) -> Iterator[BlockRecord]:
        n = len(self.block_ids)
        for i in range(n):
            yield self._record_at(i)

    def to_dict(self, idx: int) -> dict[str, Any]:
        n = len(self.block_ids)
        if idx < 0:
            idx += n
        if idx < 0 or idx >= n:
            raise IndexError(f"Block index out of range: {idx}")
        desc = self.item_palette[self.item_palette_indices[idx]]
        return {
            "construct_index": self.construct_index,
            "construct_name": self.construct_name,
            "block_index": idx,
            "block_id": int(self.block_ids[idx]),
            "guid": desc.guid,
            "mesh_guid": desc.mesh_guid,
            "display_name": desc.display_name,
            "raw_name": desc.raw_name,
            "category": desc.category,
            "category_label": desc.category_label,
            "material_group": desc.material_group,
            "local_position": [int(self.local_px[idx]), int(self.local_py[idx]), int(self.local_pz[idx])],
            "world_center": [
                round(self.world_cx[idx], 4),
                round(self.world_cy[idx], 4),
                round(self.world_cz[idx], 4),
            ],
            "rotation_index": int(self.rotation_indices[idx]),
            "color_index": int(self.color_indices[idx]),
            "size_neg": list(desc.size_neg_t),
            "size_pos": list(desc.size_pos_t),
            "voxel_count": desc.voxel_count,
            "cost": desc.cost_r,
            "weight": desc.weight_r,
            "health": desc.health_r,
            "armour_class": desc.ac_r,
            "flags": desc.flags,
            "attach_directions": desc.attach_directions,
            "mapped": desc.mapped,
            "class_name": desc.class_name,
            "roles": list(desc.roles_t),
            "mirror_lateral_guid": desc.mirror_lateral_guid,
            "mirror_vertical_guid": desc.mirror_vertical_guid,
        }


@dataclass(slots=True)
class LoadedBlueprint:
    """Parsed blueprint scene response paired with per-construct block records."""

    blueprint_id: str
    scene: dict[str, Any]
    construct_blocks: list[ConstructBlockList | list[BlockRecord]]
    construct_world_transforms: list[tuple[Vec3, Quat]] = field(default_factory=list)
    raw_data: dict[str, Any] | None = None
    _block_data_cache: dict[int, dict[int, bytes]] = field(default_factory=dict, repr=False, compare=False)
    _string_data_cache: dict[int, dict[int, list[str]]] = field(default_factory=dict, repr=False, compare=False)

    def get_block_data_map(self, construct_index: int) -> dict[int, bytes]:
        """Lazily decode and cache `BlockData` records `{block_index: body_bytes}` for one construct."""
        cached = self._block_data_cache.get(construct_index)
        if cached is not None:
            return cached
        if self.raw_data is None or construct_index < 0 or construct_index >= len(self.construct_blocks):
            return {}
        try:
            node = get_construct_node(self.raw_data, construct_index)
            raw_bd = node.get("BlockData")
            decoded = decode_block_data_records(raw_bd) if isinstance(raw_bd, str) and raw_bd else {}
        except (IndexError, ValueError):
            decoded = {}
        self._block_data_cache[construct_index] = decoded
        return decoded

    def get_block_string_data_map(self, construct_index: int) -> dict[int, list[str]]:
        """Lazily decode and cache `BlockStringDataIds`/`BlockStringData` for one construct."""
        cached = self._string_data_cache.get(construct_index)
        if cached is not None:
            return cached
        if self.raw_data is None or construct_index < 0 or construct_index >= len(self.construct_blocks):
            return {}
        result: dict[int, list[str]] = {}
        try:
            node = get_construct_node(self.raw_data, construct_index)
            str_ids = node.get("BlockStringDataIds") or []
            str_vals = node.get("BlockStringData") or []
            if isinstance(str_ids, list) and isinstance(str_vals, list):
                for raw_idx, raw_val in zip(str_ids, str_vals):
                    try:
                        idx_int = int(raw_idx)
                    except (TypeError, ValueError):
                        continue
                    result.setdefault(idx_int, []).append(str(raw_val))
        except (IndexError, ValueError):
            result = {}
        self._string_data_cache[construct_index] = result
        return result

    def get_block(self, construct_index: int, block_index: int) -> dict[str, Any] | None:
        if construct_index < 0 or construct_index >= len(self.construct_blocks):
            return None
        blocks = self.construct_blocks[construct_index]
        if block_index < 0 or block_index >= len(blocks):
            return None
        detail = blocks.to_dict(block_index) if isinstance(blocks, ConstructBlockList) else blocks[block_index].to_dict()
        bd_body = self.get_block_data_map(construct_index).get(block_index)
        str_entries = self.get_block_string_data_map(construct_index).get(block_index)
        detail["has_block_data"] = bd_body is not None
        detail["block_data_bytes"] = len(bd_body) if bd_body is not None else 0
        detail["string_data"] = list(str_entries) if str_entries is not None else []
        return detail


def _parse_palette(raw_col: Any) -> list[list[float]]:
    if not isinstance(raw_col, list):
        return []
    palette: list[list[float]] = []
    for entry in raw_col:
        if isinstance(entry, str):
            parts = entry.split(",")
            if len(parts) in (3, 4):
                try:
                    vals = [max(0.0, min(1.0, float(p.strip()))) for p in parts]
                    if len(vals) == 3:
                        vals.append(1.0)
                    palette.append(vals)
                    continue
                except ValueError:
                    pass
        elif isinstance(entry, (list, tuple)) and len(entry) >= 3:
            try:
                vals = [max(0.0, min(1.0, float(entry[i]))) for i in range(3)]
                alpha = max(0.0, min(1.0, float(entry[3]))) if len(entry) >= 4 else 1.0
                vals.append(alpha)
                palette.append(vals)
                continue
            except (TypeError, ValueError):
                pass
        palette.append([0.5, 0.5, 0.5, 0.0])
    return palette


def _parse_int_pos(raw: Any) -> list[int]:
    fx, fy, fz = parse_vec3(raw)
    return [int(round(fx)), int(round(fy)), int(round(fz))]


def _round4(value: float) -> float:
    return round(float(value), 4)


def parse_blueprint_data(
    raw: dict[str, Any],
    catalog: Catalog,
    *,
    source_path: str | None = None,
    name: str | None = None,
    blueprint_id: str | None = None,
    keep_raw: bool = True,
    copy_raw: bool = True,
) -> LoadedBlueprint:
    """Parse an FtD blueprint JSON dictionary into a `LoadedBlueprint`."""
    if not isinstance(raw, dict) or not isinstance(raw.get("Blueprint"), dict):
        raise ValueError("Invalid blueprint JSON: missing top-level 'Blueprint' object")

    root_bp: dict[str, Any] = raw["Blueprint"]
    item_dict: dict[str, str] = {str(k): str(v) for k, v in (raw.get("ItemDictionary") or {}).items()}
    root_palette = _parse_palette(root_bp.get("COL"))

    bp_name = (
        str(name).strip()
        if name
        else str(raw.get("Name") or root_bp.get("blueprintName") or (Path(source_path).stem if source_path else "blueprint"))
    )
    if blueprint_id is None:
        id_seed = json.dumps(raw, sort_keys=True, separators=(",", ":")).encode("utf-8")
        blueprint_id = hashlib.sha1(id_seed).hexdigest()[:12]

    game_version = root_bp.get("GameVersion") or raw.get("GameVersion")
    game_version_str = str(game_version) if game_version is not None else None

    constructs: list[dict[str, Any]] = []
    construct_blocks: list[ConstructBlockList | list[BlockRecord]] = []
    construct_world_transforms: list[tuple[Vec3, Quat]] = []

    centers: list[float] = []
    anchors: list[float] = []
    extents: list[float] = []
    quaternions: list[float] = []
    paint_colors: list[float] = []
    lod_colors: list[float] = []
    category_colors: list[float] = []
    armour_colors: list[float] = []
    mesh_palette: list[str | None] = [None]
    mesh_palette_map: dict[str, int] = {}
    mesh_indices: list[int] = []
    construct_indices: list[int] = []
    block_indices: list[int] = []
    occluded_flags: list[int] = []

    desc_cache: dict[int, _ItemDescriptor] = {}
    unmapped_cat_rgb = (UNMAPPED_CATEGORY_COLOR[0], UNMAPPED_CATEGORY_COLOR[1], UNMAPPED_CATEGORY_COLOR[2])
    unmapped_lod_rgb = (UNMAPPED_LOD_COLOR[0], UNMAPPED_LOD_COLOR[1], UNMAPPED_LOD_COLOR[2])
    zero_armour_rgb = armour_color_for(0.0)
    blr_mats = BLR_MATRICES
    blr_quats = BLR_QUATERNIONS
    cat_get = catalog.get
    cat_get_mesh = catalog.get_mesh

    def _get_item_desc(block_id: int) -> _ItemDescriptor:
        desc = desc_cache.get(block_id)
        if desc is not None:
            return desc
        guid = item_dict.get(str(block_id))
        item = cat_get(guid) if guid else None
        if item is not None:
            mesh_guid = item.mesh_guid
            mesh_idx = 0
            if mesh_guid:
                mesh_rec = cat_get_mesh(mesh_guid)
                if mesh_rec is not None and mesh_rec.obj_path:
                    existing_idx = mesh_palette_map.get(mesh_guid)
                    if existing_idx is None:
                        existing_idx = len(mesh_palette)
                        mesh_palette.append(mesh_guid)
                        mesh_palette_map[mesh_guid] = existing_idx
                    mesh_idx = existing_idx
            sn = item.size_neg
            sp = item.size_pos
            sn_t = (int(sn[0]), int(sn[1]), int(sn[2]))
            sp_t = (int(sp[0]), int(sp[1]), int(sp[2]))
            lc = item.local_center
            lc_t = (float(lc[0]), float(lc[1]), float(lc[2]))
            ext_x, ext_y, ext_z = item.extents
            cat_c = item.category_color
            lod_c = item.lod_color
            cost = float(item.cost)
            weight = float(item.weight)
            health = float(item.health)
            ac = float(item.armour_class)
            roles_t = tuple(item.roles)
            desc = _ItemDescriptor(
                block_id=block_id,
                guid=guid,
                mapped=True,
                mesh_guid=mesh_guid,
                mesh_idx=mesh_idx,
                display_name=item.display_name,
                raw_name=item.raw_name,
                category=item.category,
                category_label=item.category_label,
                material_group=item.material_group,
                cat_rgb=(float(cat_c[0]), float(cat_c[1]), float(cat_c[2])),
                lod_rgb=(float(lod_c[0]), float(lod_c[1]), float(lod_c[2])),
                armour_rgb=armour_color_for(ac),
                size_neg_t=sn_t,
                size_pos_t=sp_t,
                local_center_t=lc_t,
                ext_x=ext_x,
                ext_y=ext_y,
                ext_z=ext_z,
                voxel_count=int(item.voxel_count),
                cost=cost,
                weight=weight,
                health=health,
                armour_class=ac,
                cost_r=round(cost, 4),
                weight_r=round(weight, 4),
                health_r=round(health, 4),
                ac_r=round(ac, 4),
                flags=item.flags,
                attach_directions=item.attach_directions,
                class_name=item.class_name,
                roles_t=roles_t,
                mirror_lateral_guid=item.mirror_lateral_guid,
                mirror_vertical_guid=item.mirror_vertical_guid,
                is_full_opaque_box=bool(item.is_full_opaque_box),
                is_decoration=(
                    ("decoration" in roles_t)
                    or ("mimic" in item.display_name.lower())
                    or ("mimic" in item.raw_name.lower())
                ),
                is_unit_cube=(
                    sn_t == (0, 0, 0) and sp_t == (0, 0, 0)
                ),
            )
        else:
            if guid:
                unmapped_guids.add(guid)
            desc = _ItemDescriptor(
                block_id=block_id,
                guid=guid,
                mapped=False,
                mesh_guid=None,
                mesh_idx=0,
                display_name=f"Unmapped ({guid[:8]})" if guid else f"Unmapped (ID {block_id})",
                raw_name=guid or f"id_{block_id}",
                category=UNMAPPED_CATEGORY,
                category_label=UNMAPPED_CATEGORY,
                material_group=UNMAPPED_CATEGORY,
                cat_rgb=unmapped_cat_rgb,
                lod_rgb=unmapped_lod_rgb,
                armour_rgb=zero_armour_rgb,
                size_neg_t=(0, 0, 0),
                size_pos_t=(0, 0, 0),
                local_center_t=(0.0, 0.0, 0.0),
                ext_x=1.0,
                ext_y=1.0,
                ext_z=1.0,
                voxel_count=1,
                cost=0.0,
                weight=0.0,
                health=0.0,
                armour_class=0.0,
                cost_r=0.0,
                weight_r=0.0,
                health_r=0.0,
                ac_r=0.0,
                flags=dict(DEFAULT_FLAGS),
                attach_directions=dict(DEFAULT_ATTACH),
                class_name="",
                roles_t=(),
                mirror_lateral_guid=None,
                mirror_vertical_guid=None,
                is_full_opaque_box=False,
                is_decoration=False,
                is_unit_cube=True,
            )
        desc_cache[block_id] = desc
        return desc

    total_blocks = 0
    calculated_cost = 0.0
    total_weight = 0.0
    total_volume_voxels = 0
    com_wx = 0.0
    com_wy = 0.0
    com_wz = 0.0
    geom_wx = 0.0
    geom_wy = 0.0
    geom_wz = 0.0

    min_x = math.inf
    min_y = math.inf
    min_z = math.inf
    max_x = -math.inf
    max_y = -math.inf
    max_z = -math.inf

    unmapped_count = 0
    unmapped_guids: set[str] = set()

    by_category: dict[str, dict[str, Any]] = {}
    by_material: dict[str, dict[str, Any]] = {}

    def walk(
        node: dict[str, Any],
        *,
        parent_index: int | None,
        world_pos: Vec3,
        world_rot: Quat,
        local_pos_meta: Vec3,
        local_rot_meta: Quat,
        is_root: bool,
    ) -> None:
        nonlocal total_blocks, calculated_cost, total_weight, total_volume_voxels
        nonlocal com_wx, com_wy, com_wz, geom_wx, geom_wy, geom_wz
        nonlocal min_x, min_y, min_z, max_x, max_y, max_z
        nonlocal unmapped_count

        c_idx = len(constructs)
        item_num = node.get("ItemNumber")
        item_guid = item_dict.get(str(item_num)) if item_num is not None else None
        if is_root:
            c_name = "Main Hull"
            item_guid = None
        else:
            raw_c_name = node.get("blueprintName") or node.get("CustomName") or node.get("Name")
            if raw_c_name:
                c_name = str(raw_c_name)
            elif item_guid and catalog.get(item_guid) is not None:
                c_name = catalog.get(item_guid).display_name  # type: ignore[union-attr]
            else:
                c_name = f"Sub-Construct {c_idx}"

        persistent_raw = node.get("PersistentSubObjectIndex")
        persistent_index = int(persistent_raw) if persistent_raw is not None else 0

        block_ids = node.get("BlockIds") or []
        blp_list = node.get("BLP") or []
        blr_list = node.get("BLR") or []
        bci_list = node.get("BCI") or []
        node_palette = _parse_palette(node.get("COL")) if node.get("COL") else root_palette

        block_count = len(block_ids)
        constructs.append(
            {
                "index": c_idx,
                "parent_index": parent_index,
                "name": c_name,
                "item_guid": item_guid,
                "persistent_index": persistent_index,
                "block_count": block_count,
                "local_position": [_round4(local_pos_meta[0]), _round4(local_pos_meta[1]), _round4(local_pos_meta[2])],
                "local_rotation": [
                    _round4(local_rot_meta[0]),
                    _round4(local_rot_meta[1]),
                    _round4(local_rot_meta[2]),
                    _round4(local_rot_meta[3]),
                ],
            }
        )

        item_palette: list[_ItemDescriptor] = []
        item_palette_map: dict[int, int] = {}
        soa_block_ids = array("q")
        soa_px = array("q")
        soa_py = array("q")
        soa_pz = array("q")
        soa_cx = array("d")
        soa_cy = array("d")
        soa_cz = array("d")
        soa_rot = array("i")
        soa_col = array("i")
        soa_pi = array("i")
        construct_blocks.append(
            ConstructBlockList(
                c_idx,
                c_name,
                item_palette,
                soa_block_ids,
                soa_px,
                soa_py,
                soa_pz,
                soa_cx,
                soa_cy,
                soa_cz,
                soa_rot,
                soa_col,
                soa_pi,
            )
        )
        construct_world_transforms.append((world_pos, world_rot))

        premul_palette: list[tuple[float, float, float, float] | None] = []
        for col_entry in node_palette:
            alpha = max(0.0, min(1.0, float(col_entry[3])))
            if alpha > 0.001:
                premul_palette.append((col_entry[0] * alpha, col_entry[1] * alpha, col_entry[2] * alpha, 1.0 - alpha))
            else:
                premul_palette.append(None)
        pal_len = len(premul_palette)
        blp_len = len(blp_list)
        blr_len = len(blr_list)
        bci_len = len(bci_list)
        is_identity_transform = is_root or (world_pos == IDENTITY_POS and world_rot == IDENTITY_ROT)
        wp0, wp1, wp2 = world_pos
        opaque_voxels: set[tuple[int, int, int]] = set()
        ov_add = opaque_voxels.add
        c_centers = centers.extend
        c_anchors = anchors.extend
        c_extents = extents.extend
        c_quats = quaternions.extend
        c_paint = paint_colors.extend
        c_lod = lod_colors.extend
        c_cat = category_colors.extend
        c_armour = armour_colors.extend
        c_mesh_idx = mesh_indices.append
        c_cidx = construct_indices.append
        c_bidx = block_indices.append
        bid_append = soa_block_ids.append
        px_append = soa_px.append
        py_append = soa_py.append
        pz_append = soa_pz.append
        cx_append = soa_cx.append
        cy_append = soa_cy.append
        cz_append = soa_cz.append
        rot_append = soa_rot.append
        col_append = soa_col.append
        pi_append = soa_pi.append

        for b_idx in range(block_count):
            raw_bid = block_ids[b_idx]
            if raw_bid is None:
                raise ValueError(f"Construct {c_idx} has null BlockId at index {b_idx}")
            block_id = int(raw_bid)
            desc = desc_cache.get(block_id)
            if desc is None:
                desc = _get_item_desc(block_id)
            if not desc.mapped:
                unmapped_count += 1

            p_idx = item_palette_map.get(block_id)
            if p_idx is None:
                p_idx = len(item_palette)
                item_palette.append(desc)
                item_palette_map[block_id] = p_idx

            if b_idx < blp_len:
                raw_pos = blp_list[b_idx]
                if type(raw_pos) is str:
                    parts = raw_pos.split(",")
                    if len(parts) == 3:
                        try:
                            lx = int(parts[0])
                            ly = int(parts[1])
                            lz = int(parts[2])
                        except ValueError:
                            fx, fy, fz = parse_vec3(raw_pos)
                            lx, ly, lz = int(round(fx)), int(round(fy)), int(round(fz))
                    else:
                        fx, fy, fz = parse_vec3(raw_pos)
                        lx, ly, lz = int(round(fx)), int(round(fy)), int(round(fz))
                else:
                    fx, fy, fz = parse_vec3(raw_pos)
                    lx, ly, lz = int(round(fx)), int(round(fy)), int(round(fz))
            else:
                lx = ly = lz = 0

            raw_blr = blr_list[b_idx] if b_idx < blr_len else 0
            raw_bci = bci_list[b_idx] if b_idx < bci_len else 0
            blr_idx = int(raw_blr) if raw_blr is not None else 0
            color_idx = int(raw_bci) if raw_bci is not None else 0
            safe_blr = blr_idx if 0 <= blr_idx < 24 else 0

            rot_mat = blr_mats[safe_blr]
            if desc.is_unit_cube:
                blcx = float(lx)
                blcy = float(ly)
                blcz = float(lz)
                if desc.is_full_opaque_box and not desc.is_decoration:
                    ov_add((lx, ly, lz))
            else:
                lcx, lcy, lcz = desc.local_center_t
                if lcx == 0.0 and lcy == 0.0 and lcz == 0.0:
                    blcx = float(lx)
                    blcy = float(ly)
                    blcz = float(lz)
                else:
                    m0, m1, m2 = rot_mat
                    blcx = lx + (m0[0] * lcx + m0[1] * lcy + m0[2] * lcz)
                    blcy = ly + (m1[0] * lcx + m1[1] * lcy + m1[2] * lcz)
                    blcz = lz + (m2[0] * lcx + m2[1] * lcy + m2[2] * lcz)
                if desc.is_full_opaque_box and not desc.is_decoration:
                    snx, sny, snz = desc.size_neg_t
                    spx, spy, spz = desc.size_pos_t
                    m0, m1, m2 = rot_mat
                    m00, m01, m02 = m0
                    m10, m11, m12 = m1
                    m20, m21, m22 = m2
                    for ox in range(-snx, spx + 1):
                        mx0 = lx + m00 * ox
                        my0 = ly + m10 * ox
                        mz0 = lz + m20 * ox
                        for oy in range(-sny, spy + 1):
                            mx1 = mx0 + m01 * oy
                            my1 = my0 + m11 * oy
                            mz1 = mz0 + m21 * oy
                            for oz in range(-snz, spz + 1):
                                ov_add((mx1 + m02 * oz, my1 + m12 * oz, mz1 + m22 * oz))

            ext_x = desc.ext_x
            ext_y = desc.ext_y
            ext_z = desc.ext_z
            if is_identity_transform:
                anchor_x = float(lx)
                anchor_y = float(ly)
                anchor_z = float(lz)
                wx = blcx
                wy = blcy
                wz = blcz
                w_quat = blr_quats[safe_blr]
                if desc.is_unit_cube:
                    ax = ay = az = 0.5
                else:
                    hx, hy, hz = ext_x * 0.5, ext_y * 0.5, ext_z * 0.5
                    m0, m1, m2 = rot_mat
                    ax = abs(m0[0]) * hx + abs(m0[1]) * hy + abs(m0[2]) * hz
                    ay = abs(m1[0]) * hx + abs(m1[1]) * hy + abs(m1[2]) * hz
                    az = abs(m2[0]) * hx + abs(m2[1]) * hy + abs(m2[2]) * hz
            else:
                rwa = quat_rotate(world_rot, (float(lx), float(ly), float(lz)))
                anchor_x = wp0 + rwa[0]
                anchor_y = wp1 + rwa[1]
                anchor_z = wp2 + rwa[2]
                rwo = quat_rotate(world_rot, (blcx, blcy, blcz))
                wx = wp0 + rwo[0]
                wy = wp1 + rwo[1]
                wz = wp2 + rwo[2]
                w_quat = quat_mul(world_rot, blr_quats[safe_blr])
                hx, hy, hz = ext_x * 0.5, ext_y * 0.5, ext_z * 0.5
                qx, qy, qz, qw = w_quat
                xx, yy, zz = qx * qx, qy * qy, qz * qz
                xy, xz, yz = qx * qy, qx * qz, qy * qz
                xw, yw, zw = qx * qw, qy * qw, qz * qw
                ax = abs(1.0 - 2.0 * (yy + zz)) * hx + abs(2.0 * (xy - zw)) * hy + abs(2.0 * (xz + yw)) * hz
                ay = abs(2.0 * (xy + zw)) * hx + abs(1.0 - 2.0 * (xx + zz)) * hy + abs(2.0 * (yz - xw)) * hz
                az = abs(2.0 * (xz - yw)) * hx + abs(2.0 * (yz + xw)) * hy + abs(1.0 - 2.0 * (xx + yy)) * hz

            lod_r, lod_g, lod_b = desc.lod_rgb
            if 0 <= color_idx < pal_len:
                pe = premul_palette[color_idx]
                if pe is not None:
                    inv_a = pe[3]
                    pr = lod_r * inv_a + pe[0]
                    pg = lod_g * inv_a + pe[1]
                    pb = lod_b * inv_a + pe[2]
                else:
                    pr, pg, pb = lod_r, lod_g, lod_b
            else:
                pr, pg, pb = lod_r, lod_g, lod_b

            c_centers((wx, wy, wz))
            c_anchors((anchor_x, anchor_y, anchor_z))
            c_extents((ext_x, ext_y, ext_z))
            c_quats(w_quat)
            c_paint((pr, pg, pb))
            c_lod(desc.lod_rgb)
            c_cat(desc.cat_rgb)
            c_armour(desc.armour_rgb)
            c_mesh_idx(desc.mesh_idx)
            c_cidx(c_idx)
            c_bidx(b_idx)

            cost = desc.cost
            weight = desc.weight
            total_blocks += 1
            calculated_cost += cost
            total_weight += weight
            total_volume_voxels += desc.voxel_count
            com_wx += wx * weight
            com_wy += wy * weight
            com_wz += wz * weight
            geom_wx += wx
            geom_wy += wy
            geom_wz += wz

            if wx - ax < min_x:
                min_x = wx - ax
            if wy - ay < min_y:
                min_y = wy - ay
            if wz - az < min_z:
                min_z = wz - az
            if wx + ax > max_x:
                max_x = wx + ax
            if wy + ay > max_y:
                max_y = wy + ay
            if wz + az > max_z:
                max_z = wz + az

            category = desc.category
            cat_entry = by_category.get(category)
            if cat_entry is None:
                by_category[category] = {
                    "name": category,
                    "label": desc.category_label,
                    "block_count": 1,
                    "cost": cost,
                    "weight": weight,
                }
            else:
                cat_entry["block_count"] += 1
                cat_entry["cost"] += cost
                cat_entry["weight"] += weight

            material_group = desc.material_group
            mat_entry = by_material.get(material_group)
            if mat_entry is None:
                by_material[material_group] = {
                    "name": material_group,
                    "block_count": 1,
                    "cost": cost,
                    "weight": weight,
                }
            else:
                mat_entry["block_count"] += 1
                mat_entry["cost"] += cost
                mat_entry["weight"] += weight

            try:
                bid_append(block_id)
                px_append(lx)
                py_append(ly)
                pz_append(lz)
                cx_append(wx)
                cy_append(wy)
                cz_append(wz)
                rot_append(safe_blr)
                col_append(color_idx if -2147483648 <= color_idx <= 2147483647 else 0)
                pi_append(p_idx)
            except OverflowError as exc:
                raise ValueError(f"Blueprint integer coordinate or ID out of range: {exc}") from exc

        # Compute compact catalog-derived subsystem breakdown from per-construct palette counts.
        pal_len_sub = len(item_palette)
        if pal_len_sub > 0:
            pal_counts = [0] * pal_len_sub
            for p_idx in soa_pi:
                pal_counts[p_idx] += 1
            sub_entries = [
                (
                    pal_counts[i],
                    desc.category,
                    desc.class_name,
                    desc.display_name,
                    desc.roles_t,
                    desc.is_decoration,
                    desc.mapped,
                )
                for i, desc in enumerate(item_palette)
                if pal_counts[i] > 0
            ]
            constructs[c_idx]["subsystems"] = summarize_construct_subsystems(sub_entries)
        else:
            constructs[c_idx]["subsystems"] = {"counts": {}, "top_components": []}

        # Conservative 6-neighbor opaque-box occlusion pass for this construct.
        if not opaque_voxels:
            occluded_flags.extend([0] * block_count)
        else:
            c_occ = [0] * block_count
            ov_contains = opaque_voxels.__contains__
            for i in range(block_count):
                desc = item_palette[soa_pi[i]]
                if desc.is_decoration:
                    continue
                bx = soa_px[i]
                by = soa_py[i]
                bz = soa_pz[i]
                if desc.is_unit_cube:
                    if (
                        ov_contains((bx + 1, by, bz))
                        and ov_contains((bx - 1, by, bz))
                        and ov_contains((bx, by + 1, bz))
                        and ov_contains((bx, by - 1, bz))
                        and ov_contains((bx, by, bz + 1))
                        and ov_contains((bx, by, bz - 1))
                    ):
                        c_occ[i] = 1
                else:
                    r_idx = soa_rot[i]
                    m0, m1, m2 = blr_mats[r_idx if 0 <= r_idx < 24 else 0]
                    m00, m01, m02 = m0
                    m10, m11, m12 = m1
                    m20, m21, m22 = m2
                    snx, sny, snz = desc.size_neg_t
                    spx, spy, spz = desc.size_pos_t
                    all_occ = True
                    for ox in range(-snx, spx + 1):
                        mx0 = bx + m00 * ox
                        my0 = by + m10 * ox
                        mz0 = bz + m20 * ox
                        for oy in range(-sny, spy + 1):
                            mx1 = mx0 + m01 * oy
                            my1 = my0 + m11 * oy
                            mz1 = mz0 + m21 * oy
                            for oz in range(-snz, spz + 1):
                                vx = mx1 + m02 * oz
                                vy = my1 + m12 * oz
                                vz = mz1 + m22 * oz
                                if not (
                                    ov_contains((vx + 1, vy, vz))
                                    and ov_contains((vx - 1, vy, vz))
                                    and ov_contains((vx, vy + 1, vz))
                                    and ov_contains((vx, vy - 1, vz))
                                    and ov_contains((vx, vy, vz + 1))
                                    and ov_contains((vx, vy, vz - 1))
                                ):
                                    all_occ = False
                                    break
                            if not all_occ:
                                break
                        if not all_occ:
                            break
                    if all_occ:
                        c_occ[i] = 1
            occluded_flags.extend(c_occ)

        for sc in node.get("SCs") or []:
            if not isinstance(sc, dict):
                continue
            sc_local_pos = parse_vec3(sc.get("LocalPosition"), default=IDENTITY_POS)
            sc_local_rot = parse_quat(sc.get("LocalRotation"), default=IDENTITY_ROT)
            child_world_pos, child_world_rot = combine_transform(
                world_pos, world_rot, sc_local_pos, sc_local_rot
            )
            walk(
                sc,
                parent_index=c_idx,
                world_pos=child_world_pos,
                world_rot=child_world_rot,
                local_pos_meta=sc_local_pos,
                local_rot_meta=sc_local_rot,
                is_root=False,
            )

    # Ignore root Blueprint.LocalPosition and Blueprint.LocalRotation so the main hull
    # stays anchored at origin in local CAD space.
    walk(
        root_bp,
        parent_index=None,
        world_pos=IDENTITY_POS,
        world_rot=IDENTITY_ROT,
        local_pos_meta=IDENTITY_POS,
        local_rot_meta=IDENTITY_ROT,
        is_root=True,
    )

    if total_blocks == 0:
        bounds_min = [0.0, 0.0, 0.0]
        bounds_max = [0.0, 0.0, 0.0]
        dimensions = [0.0, 0.0, 0.0]
        center_of_mass = [0.0, 0.0, 0.0]
    else:
        bounds_min = [_round4(min_x), _round4(min_y), _round4(min_z)]
        bounds_max = [_round4(max_x), _round4(max_y), _round4(max_z)]
        dimensions = [_round4(max_x - min_x), _round4(max_y - min_y), _round4(max_z - min_z)]
        if total_weight > 1e-12:
            center_of_mass = [
                _round4(com_wx / total_weight),
                _round4(com_wy / total_weight),
                _round4(com_wz / total_weight),
            ]
        else:
            center_of_mass = [
                _round4(geom_wx / total_blocks),
                _round4(geom_wy / total_blocks),
                _round4(geom_wz / total_blocks),
            ]

    saved_total_blocks = int(raw.get("SavedTotalBlockCount") or total_blocks)
    contained_material_cost = float(raw.get("ContainedMaterialCost") or 0.0)
    saved_material_cost = float(raw.get("SavedMaterialCost") or 0.0)
    # Verified empirically across real blueprints: SavedMaterialCost tracks block cost only
    # (ContainedMaterialCost is cargo/ammo/fuel stored inside containers and is separate).
    cost_delta = _round4(calculated_cost - saved_material_cost)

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
    material_rows = [
        {
            "name": row["name"],
            "block_count": row["block_count"],
            "cost": _round4(row["cost"]),
            "weight": _round4(row["weight"]),
        }
        for row in sorted(by_material.values(), key=lambda r: (-r["cost"], -r["block_count"], r["name"]))
    ]

    scene: dict[str, Any] = {
        "blueprint_id": blueprint_id,
        "name": bp_name,
        "source_path": source_path,
        "game_version": game_version_str,
        "summary": {
            "total_blocks": total_blocks,
            "saved_total_block_count": saved_total_blocks,
            "calculated_block_cost": _round4(calculated_cost),
            "contained_material_cost": _round4(contained_material_cost),
            "saved_material_cost": _round4(saved_material_cost),
            "cost_delta": cost_delta,
            "total_weight": _round4(total_weight),
            "total_volume_voxels": total_volume_voxels,
            "center_of_mass": center_of_mass,
            "bounds_min": bounds_min,
            "bounds_max": bounds_max,
            "dimensions": dimensions,
            "unmapped_guid_count": unmapped_count,
            "unmapped_guids": sorted(unmapped_guids),
            "by_category": category_rows,
            "by_material": material_rows,
        },
        "palette": root_palette,
        "constructs": constructs,
        "instances": {
            "count": total_blocks,
            "centers": centers,
            "anchors": anchors,
            "extents": extents,
            "quaternions": quaternions,
            "paint_colors": paint_colors,
            "lod_colors": lod_colors,
            "category_colors": category_colors,
            "armour_colors": armour_colors,
            "mesh_palette": mesh_palette,
            "mesh_indices": mesh_indices,
            "construct_indices": construct_indices,
            "block_indices": block_indices,
            "occluded_flags": occluded_flags,
        },
    }
    stored_raw = (copy.deepcopy(raw) if copy_raw else raw) if keep_raw else None
    return LoadedBlueprint(
        blueprint_id=blueprint_id,
        scene=scene,
        construct_blocks=construct_blocks,
        construct_world_transforms=construct_world_transforms,
        raw_data=stored_raw,
    )


def parse_blueprint_file(path: Path | str, catalog: Catalog) -> LoadedBlueprint:
    """Read and parse a `.blueprint` file from disk."""
    bp_path = Path(path)
    raw_bytes = bp_path.read_bytes()
    if not raw_bytes:
        raise ValueError(f"Blueprint file is empty: {bp_path}")
    data = json.loads(raw_bytes.decode("utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("Blueprint JSON root must be an object")
    bp_id = hashlib.sha1(raw_bytes).hexdigest()[:12]
    return parse_blueprint_data(
        data,
        catalog,
        source_path=str(bp_path.resolve()),
        name=data.get("Name") or bp_path.stem,
        blueprint_id=bp_id,
        keep_raw=True,
        copy_raw=False,
    )
