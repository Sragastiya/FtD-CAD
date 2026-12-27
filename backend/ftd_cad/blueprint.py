"""From The Depths `.blueprint` parser, transform resolver, and summary statistics."""

from __future__ import annotations

import copy
import hashlib
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .catalog import Catalog, DEFAULT_ATTACH, DEFAULT_FLAGS, DEFAULT_LOD_COLOR
from .rotations import (
    Quat,
    Vec3,
    blr_matrix,
    blr_quaternion,
    combine_transform,
    mat_apply,
    parse_quat,
    parse_vec3,
    quat_mul,
    quat_rotate,
)

UNMAPPED_CATEGORY = "Unmapped"
UNMAPPED_CATEGORY_COLOR: list[float] = [0.95, 0.20, 0.65]
UNMAPPED_LOD_COLOR: list[float] = [0.95, 0.20, 0.65]
IDENTITY_POS: Vec3 = (0.0, 0.0, 0.0)
IDENTITY_ROT: Quat = (0.0, 0.0, 0.0, 1.0)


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
class LoadedBlueprint:
    """Parsed blueprint scene response paired with per-construct block records."""

    blueprint_id: str
    scene: dict[str, Any]
    construct_blocks: list[list[BlockRecord]]
    construct_world_transforms: list[tuple[Vec3, Quat]] = field(default_factory=list)
    raw_data: dict[str, Any] | None = None

    def get_block(self, construct_index: int, block_index: int) -> dict[str, Any] | None:
        if construct_index < 0 or construct_index >= len(self.construct_blocks):
            return None
        blocks = self.construct_blocks[construct_index]
        if block_index < 0 or block_index >= len(blocks):
            return None
        return blocks[block_index].to_dict()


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
    construct_blocks: list[list[BlockRecord]] = []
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

        records: list[BlockRecord] = []
        construct_blocks.append(records)
        construct_world_transforms.append((world_pos, world_rot))

        for b_idx in range(block_count):
            raw_bid = block_ids[b_idx]
            if raw_bid is None:
                raise ValueError(f"Construct {c_idx} has null BlockId at index {b_idx}")
            block_id = int(raw_bid)
            guid = item_dict.get(str(block_id))
            item = catalog.get(guid) if guid else None

            local_pos_int = _parse_int_pos(blp_list[b_idx]) if b_idx < len(blp_list) else [0, 0, 0]
            raw_blr = blr_list[b_idx] if b_idx < len(blr_list) else 0
            raw_bci = bci_list[b_idx] if b_idx < len(bci_list) else 0
            blr_idx = int(raw_blr) if raw_blr is not None else 0
            color_idx = int(raw_bci) if raw_bci is not None else 0

            if item is not None:
                mapped = True
                mesh_guid = item.mesh_guid
                display_name = item.display_name
                raw_name = item.raw_name
                category = item.category
                category_label = item.category_label
                material_group = item.material_group
                cat_rgb = item.category_color
                lod_rgb = item.lod_color[:3]
                size_neg = item.size_neg
                size_pos = item.size_pos
                local_center = item.local_center
                ext_x, ext_y, ext_z = item.extents
                voxel_count = item.voxel_count
                cost = item.cost
                weight = item.weight
                health = item.health
                armour_class = item.armour_class
                flags = item.flags
                attach = item.attach_directions
                class_name = item.class_name
                roles = list(item.roles)
                mirror_lateral_guid = item.mirror_lateral_guid
                mirror_vertical_guid = item.mirror_vertical_guid
            else:
                mapped = False
                mesh_guid = None
                unmapped_count += 1
                if guid:
                    unmapped_guids.add(guid)
                display_name = f"Unmapped ({guid[:8]})" if guid else f"Unmapped (ID {block_id})"
                raw_name = guid or f"id_{block_id}"
                category = UNMAPPED_CATEGORY
                category_label = UNMAPPED_CATEGORY
                material_group = UNMAPPED_CATEGORY
                cat_rgb = UNMAPPED_CATEGORY_COLOR
                lod_rgb = UNMAPPED_LOD_COLOR
                size_neg = [0, 0, 0]
                size_pos = [0, 0, 0]
                local_center = [0.0, 0.0, 0.0]
                ext_x, ext_y, ext_z = 1.0, 1.0, 1.0
                voxel_count = 1
                cost = 0.0
                weight = 0.0
                health = 0.0
                armour_class = 0.0
                flags = dict(DEFAULT_FLAGS)
                attach = dict(DEFAULT_ATTACH)
                class_name = ""
                roles = []
                mirror_lateral_guid = None
                mirror_vertical_guid = None

            rot_mat = blr_matrix(blr_idx)
            rotated_offset = mat_apply(rot_mat, local_center)
            block_local_anchor = (
                float(local_pos_int[0]),
                float(local_pos_int[1]),
                float(local_pos_int[2]),
            )
            block_local_center = (
                local_pos_int[0] + rotated_offset[0],
                local_pos_int[1] + rotated_offset[1],
                local_pos_int[2] + rotated_offset[2],
            )
            if is_root:
                anchor_x, anchor_y, anchor_z = block_local_anchor
                wx, wy, wz = block_local_center
                w_quat = blr_quaternion(blr_idx)
            else:
                rot_world_anchor = quat_rotate(world_rot, block_local_anchor)
                anchor_x = world_pos[0] + rot_world_anchor[0]
                anchor_y = world_pos[1] + rot_world_anchor[1]
                anchor_z = world_pos[2] + rot_world_anchor[2]
                rot_world_offset = quat_rotate(world_rot, block_local_center)
                wx = world_pos[0] + rot_world_offset[0]
                wy = world_pos[1] + rot_world_offset[1]
                wz = world_pos[2] + rot_world_offset[2]
                w_quat = quat_mul(world_rot, blr_quaternion(blr_idx))

            # Blend paint color over LoD base color by palette alpha (0 = unpainted LoD fallback).
            if 0 <= color_idx < len(node_palette) and node_palette[color_idx][3] > 0.001:
                col_entry = node_palette[color_idx]
                alpha = max(0.0, min(1.0, float(col_entry[3])))
                paint_rgb = [
                    lod_rgb[0] * (1.0 - alpha) + col_entry[0] * alpha,
                    lod_rgb[1] * (1.0 - alpha) + col_entry[1] * alpha,
                    lod_rgb[2] * (1.0 - alpha) + col_entry[2] * alpha,
                ]
            else:
                paint_rgb = lod_rgb

            armour_rgb = armour_color_for(armour_class)
            mesh_idx = 0
            if mesh_guid:
                mesh_rec = catalog.get_mesh(mesh_guid)
                if mesh_rec is not None and mesh_rec.obj_path:
                    existing_idx = mesh_palette_map.get(mesh_guid)
                    if existing_idx is None:
                        existing_idx = len(mesh_palette)
                        mesh_palette.append(mesh_guid)
                        mesh_palette_map[mesh_guid] = existing_idx
                    mesh_idx = existing_idx

            centers.extend((wx, wy, wz))
            anchors.extend((anchor_x, anchor_y, anchor_z))
            extents.extend((ext_x, ext_y, ext_z))
            quaternions.extend(w_quat)
            paint_colors.extend((paint_rgb[0], paint_rgb[1], paint_rgb[2]))
            lod_colors.extend((lod_rgb[0], lod_rgb[1], lod_rgb[2]))
            category_colors.extend((cat_rgb[0], cat_rgb[1], cat_rgb[2]))
            armour_colors.extend(armour_rgb)
            mesh_indices.append(mesh_idx)
            construct_indices.append(c_idx)
            block_indices.append(b_idx)

            total_blocks += 1
            calculated_cost += cost
            total_weight += weight
            total_volume_voxels += voxel_count
            com_wx += wx * weight
            com_wy += wy * weight
            com_wz += wz * weight
            geom_wx += wx
            geom_wy += wy
            geom_wz += wz

            # Compute exact AABB contribution of the oriented box
            hx, hy, hz = ext_x * 0.5, ext_y * 0.5, ext_z * 0.5
            qx, qy, qz, qw = w_quat
            xx, yy, zz = qx * qx, qy * qy, qz * qz
            xy, xz, yz = qx * qy, qx * qz, qy * qz
            xw, yw, zw = qx * qw, qy * qw, qz * qw
            ax = abs(1.0 - 2.0 * (yy + zz)) * hx + abs(2.0 * (xy - zw)) * hy + abs(2.0 * (xz + yw)) * hz
            ay = abs(2.0 * (xy + zw)) * hx + abs(1.0 - 2.0 * (xx + zz)) * hy + abs(2.0 * (yz - xw)) * hz
            az = abs(2.0 * (xz - yw)) * hx + abs(2.0 * (yz + xw)) * hy + abs(1.0 - 2.0 * (xx + yy)) * hz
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

            cat_entry = by_category.get(category)
            if cat_entry is None:
                by_category[category] = {
                    "name": category,
                    "label": category_label,
                    "block_count": 1,
                    "cost": cost,
                    "weight": weight,
                }
            else:
                cat_entry["block_count"] += 1
                cat_entry["cost"] += cost
                cat_entry["weight"] += weight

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

            records.append(
                BlockRecord(
                    construct_index=c_idx,
                    construct_name=c_name,
                    block_index=b_idx,
                    block_id=block_id,
                    guid=guid,
                    mesh_guid=mesh_guid,
                    display_name=display_name,
                    raw_name=raw_name,
                    category=category,
                    category_label=category_label,
                    material_group=material_group,
                    local_position=local_pos_int,
                    world_center=[_round4(wx), _round4(wy), _round4(wz)],
                    rotation_index=blr_idx,
                    color_index=color_idx,
                    size_neg=list(size_neg),
                    size_pos=list(size_pos),
                    voxel_count=voxel_count,
                    cost=_round4(cost),
                    weight=_round4(weight),
                    health=_round4(health),
                    armour_class=_round4(armour_class),
                    flags=flags,
                    attach_directions=attach,
                    mapped=mapped,
                    class_name=class_name,
                    roles=roles,
                    mirror_lateral_guid=mirror_lateral_guid,
                    mirror_vertical_guid=mirror_vertical_guid,
                )
            )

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
