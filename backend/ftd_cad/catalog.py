"""From The Depths Core_* catalog indexer and JSON cache."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import Settings

CATALOG_SCHEMA_VERSION = 6
SKIP_NON_CORE_MOD_NAMES: frozenset[str] = frozenset({"ExampleMod", "UI"})
OPAQUE_EXCLUDED_CLASS_NAMES: frozenset[str] = frozenset({"LightBlock", "EraArmour", "Glass"})
OPAQUE_EXCLUDED_NAME_SUBSTRINGS: tuple[str, ...] = ("glass", "window", "porthole", "mimic", "hologram")
OPAQUE_FALLBACK_EXCLUDED_SUBSTRINGS: tuple[str, ...] = (
    "slope",
    "wedge",
    "corner",
    "triangle",
    "offset",
    "transition",
    "pole",
    "duct",
    "strut",
    "plate",
    "glass",
    "beam slope",
)
NON_CANONICAL_REFIT_TARGET_NAMES: frozenset[str] = frozenset({
    "morph wood block",
    "light block",
    "wood block variant",
})

DECORATION_CLASS_NAMES: frozenset[str] = frozenset({
    "Mimic",
    "Mimic RubberBlock",
    "DecorationPivot",
    "HologramProjector",
    "LightFitting",
    "SpotLightFitting",
    "MovingLight",
    "SignPost",
    "PosterHolder",
    "VideoBlock",
    "DisplayPanel",
    "SoundBlock",
    "TrailGenerator",
    "SmokeGenerator",
    "Podium",
    "GuideSpawner",
    "HelpPageSpawner",
    "UsefulSpawnerBlock",
    "ScentedCandleHolder",
    "ScentedCandleHolderSafe",
})

HEART_CLASS_NAMES: frozenset[str] = frozenset({
    "AIMainframe",
    "HeartStone",
    "FortressController",
})

VOLATILE_EXPLOSIVE_CLASS_NAMES: frozenset[str] = frozenset({
    "AmmoBarrel",
    "AdvCannonAmmoClip",
    "AdvCannonAutoloader",
    "AdvCannonBeltFeedAutoloader",
    "CannonExplosiveWarhead",
    "CannonFragWarhead",
    "CannonIncendiaryWarhead",
    "CannonEmpWarhead",
    "SteamBoiler",
    "AprilFirst",
    "BoomBlock",
    "FlamerTank",
    "FlamerTankLarge",
})

VOLATILE_STORAGE_CLASS_NAMES: frozenset[str] = frozenset({
    "Battery",
    "FuelTank",
})

WEAPON_CLASS_NAMES: frozenset[str] = frozenset({
    "AdvCannonFiringPiece",
    "CannonFiringPiece",
    "MissileControl",
    "LaserCombiner",
    "ShortRangeLaser",
    "LaserMultipurpose",
    "LaserCavity",
    "ParticleCannonCloseRange",
    "ParticleCannonMeleeLens",
    "ParticleCannonScatter",
    "ParticleCannonSniperAsymmetric",
    "ParticleCannonSniperAsymmetricMirror",
    "ParticleCannonSniperRearInputs",
    "ParticleCannonSniperSymmetric",
    "ParticleCannonVertical",
    "PlasmaGenerator",
    "PlasmaChamber",
    "FlamerMainForward",
    "FlamerMainSwivel",
    "WorldWarCannon",
    "WorldWarCannonCustomShells",
    "Laser",
    "Drill",
})

ENGINE_CLASS_NAMES: frozenset[str] = frozenset({
    "EngineModelBlock",
    "FuelEngineCylinderBlock",
    "FuelEngineCrankBlock",
    "SteamBoilerController",
    "SteamCrankGenerator",
    "SteamTurbineGenerator",
    "SteamCrankPistonStandard",
    "SteamCrankPistonSerial",
    "SteamCrankPistonSerialMirror",
    "SteamCrankPistonParallel",
    "ElectricEngine",
    "RTG",
    "JetController",
    "JetGenerator",
    "JetCombuster",
    "WarpDriveController",
})

SUBCONSTRUCT_MOUNT_CLASS_NAMES: frozenset[str] = frozenset({
    "Turret360Precision",
    "Turret360PrecisionSubConstructable",
    "BallTurret",
    "PrecisionSpinBlock",
    "PrecisionSpinBlockSubConstructable",
    "TelescopicPiston",
    "TelescopicPistonSubConstructable",
    "BallJoint",
    "BallJointSubConstructable",
    "Separator",
    "AttachmentPoint",
})

NON_ARMOR_STRUCTURAL_CATEGORIES: frozenset[str] = frozenset({
    "Core_AI",
    "Core_APS",
    "Core_CRAM",
    "Core_Missile",
    "Core_Laser",
    "Core_Plasma",
    "Core_Flamer",
    "Core_SimpleWeapon",
    "Core_FuelEngine",
    "Core_SteamEngine",
    "Core_Resource",
    "Core_Constructs",
    "Core_Misc",
    "Core_Decorations",
    "Core_Candle",
})

CATEGORY_LABELS: dict[str, str] = {
    "Core_ACDeco": "Armour Deco",
    "Core_AI": "AI",
    "Core_APS": "APS",
    "Core_Air": "Air & Hull",
    "Core_AmmoFactory": "Ammo",
    "Core_CRAM": "CRAM",
    "Core_Candle": "Lights",
    "Core_Constructs": "Sub-Objects",
    "Core_ControlSurfaces": "Control Surfaces",
    "Core_Decorations": "Decorations",
    "Core_Depreciated": "Deprecated",
    "Core_Drill": "Melee & Drill",
    "Core_Flamer": "Flamer",
    "Core_FuelEngine": "Fuel Engine",
    "Core_Land": "Land",
    "Core_Laser": "Laser",
    "Core_Misc": "Misc",
    "Core_Missile": "Missile",
    "Core_NuclearEngine": "Nuclear Engine",
    "Core_Plasma": "Plasma",
    "Core_PlayerItems": "Player Items",
    "Core_Resource": "Resource",
    "Core_RingShields": "Ring Shield",
    "Core_SimpleWeapon": "Simple Weapon",
    "Core_SteamEngine": "Steam Engine",
    "Core_Structural": "Structural",
    "Core_Struts": "Struts",
    "Core_Surface": "Surface",
    "Core_WarpDrive": "Warp Drive",
    "Core_Water": "Water",
}

CATEGORY_COLORS: dict[str, list[float]] = {
    "Core_Structural": [0.46, 0.56, 0.68],
    "Core_ACDeco": [0.54, 0.60, 0.70],
    "Core_AI": [0.95, 0.76, 0.20],
    "Core_APS": [0.90, 0.42, 0.24],
    "Core_CRAM": [0.78, 0.28, 0.20],
    "Core_Missile": [0.92, 0.58, 0.22],
    "Core_Laser": [0.22, 0.84, 0.86],
    "Core_Plasma": [0.72, 0.38, 0.94],
    "Core_Flamer": [0.96, 0.48, 0.14],
    "Core_SimpleWeapon": [0.80, 0.46, 0.32],
    "Core_Drill": [0.74, 0.34, 0.44],
    "Core_FuelEngine": [0.86, 0.52, 0.34],
    "Core_SteamEngine": [0.68, 0.48, 0.32],
    "Core_NuclearEngine": [0.34, 0.88, 0.46],
    "Core_Resource": [0.32, 0.74, 0.48],
    "Core_Constructs": [0.96, 0.64, 0.80],
    "Core_Air": [0.56, 0.78, 0.94],
    "Core_Water": [0.22, 0.56, 0.86],
    "Core_Land": [0.64, 0.58, 0.42],
    "Core_ControlSurfaces": [0.44, 0.72, 0.82],
    "Core_Surface": [0.58, 0.66, 0.54],
    "Core_RingShields": [0.34, 0.76, 0.98],
    "Core_WarpDrive": [0.60, 0.40, 0.98],
    "Core_Decorations": [0.74, 0.68, 0.80],
    "Core_Struts": [0.56, 0.56, 0.62],
    "Core_Candle": [0.98, 0.90, 0.50],
    "Core_Misc": [0.60, 0.64, 0.66],
    "Core_Depreciated": [0.45, 0.40, 0.40],
}

MATERIAL_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Heavy Armour", ("heavy armour", "heavy armor")),
    ("ERA", ("era ", "explosive reactive")),
    ("Alloy", ("alloy",)),
    ("Metal", ("metal", "steel", "iron")),
    ("Wood", ("wood", "plank", "timber")),
    ("Stone", ("stone", "concrete")),
    ("Lead", ("lead",)),
    ("Rubber", ("rubber",)),
    ("Glass", ("glass", "window")),
)

DEFAULT_LOD_COLOR: list[float] = [0.5, 0.5, 0.5, 1.0]
DEFAULT_FLAGS: dict[str, Any] = {
    "water_tight": False,
    "structural_component": False,
    "explosion_on_death": 0,
    "flammability": 0.0,
    "armour_for_heat_and_hesh": False,
}
DEFAULT_ATTACH: dict[str, bool] = {
    "up": True,
    "down": True,
    "left": True,
    "right": True,
    "forwards": True,
    "back": True,
}


def strip_localization_prefix(value: str | None, fallback: str = "") -> str:
    """Strip FtD localization prefix like `###Core_Structural.<guid>_displayName#?!`."""
    if value and isinstance(value, str):
        if "#?!" in value:
            cleaned = value.split("#?!", 1)[1].strip()
            if cleaned:
                return cleaned
        stripped = value.strip()
        if stripped:
            return stripped
    return fallback.strip() if fallback else "Unknown Block"


def category_label_for(category: str) -> str:
    if category in CATEGORY_LABELS:
        return CATEGORY_LABELS[category]
    cleaned = category.removeprefix("Core_").replace("_", " ").strip()
    return cleaned or "Misc"


def category_color_for(category: str) -> list[float]:
    if category in CATEGORY_COLORS:
        return list(CATEGORY_COLORS[category])
    digest = hashlib.sha1(category.encode("utf-8")).digest()
    # Keep deterministic colors moderately bright and saturated for CAD legibility
    return [
        round(0.28 + (digest[0] / 255.0) * 0.62, 3),
        round(0.28 + (digest[1] / 255.0) * 0.62, 3),
        round(0.28 + (digest[2] / 255.0) * 0.62, 3),
    ]


MATERIAL_REGEXES: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (
        label,
        re.compile("|".join(rf"\b{re.escape(kw.strip())}\b" for kw in keywords), re.IGNORECASE),
    )
    for label, keywords in MATERIAL_PATTERNS
)


def infer_material_group(display_name: str, raw_name: str, category: str) -> str:
    haystack = f"{display_name} {raw_name}"
    for label, pattern in MATERIAL_REGEXES:
        if pattern.search(haystack):
            return label
    # Special case: plain structural duct (3x3) without explicit material word is Metal
    if raw_name.lower().startswith("duct ("):
        return "Metal"
    return category_label_for(category)


def _safe_finite_float(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if math.isfinite(parsed) else default


def parse_lod_color(raw: Any) -> list[float]:
    """Parse FtD `LowLevelOfDetailColor` string `"r,g,b,a"` into 4 floats in `[0, 1]`."""
    if not isinstance(raw, str):
        return list(DEFAULT_LOD_COLOR)
    parts = raw.split(",")
    if len(parts) not in (3, 4):
        return list(DEFAULT_LOD_COLOR)
    vals: list[float] = []
    for part in parts:
        try:
            f = float(part.strip())
        except ValueError:
            return list(DEFAULT_LOD_COLOR)
        if not math.isfinite(f):
            return list(DEFAULT_LOD_COLOR)
        vals.append(max(0.0, min(1.0, f)))
    if len(vals) == 3:
        vals.append(1.0)
    return vals


def _extract_size_info(size_info: dict[str, Any] | None) -> tuple[list[int], list[int], list[float], int]:
    if not isinstance(size_info, dict):
        return [0, 0, 0], [0, 0, 0], [0.0, 0.0, 0.0], 1
    sn = size_info.get("SizeNeg") or {}
    sp = size_info.get("SizePos") or {}
    # Verified empirically across all Core_* items: SizeNeg stores non-negative magnitudes
    # extending into -X, -Y, -Z from the anchor voxel (0, 0, 0).
    size_neg = [int(abs(sn.get("x", 0) or 0)), int(abs(sn.get("y", 0) or 0)), int(abs(sn.get("z", 0) or 0))]
    size_pos = [int(abs(sp.get("x", 0) or 0)), int(abs(sp.get("y", 0) or 0)), int(abs(sp.get("z", 0) or 0))]
    local_center = [
        (size_pos[0] - size_neg[0]) * 0.5,
        (size_pos[1] - size_neg[1]) * 0.5,
        (size_pos[2] - size_neg[2]) * 0.5,
    ]
    box_vol = (size_neg[0] + size_pos[0] + 1) * (size_neg[1] + size_pos[1] + 1) * (size_neg[2] + size_pos[2] + 1)
    used = size_info.get("ArrayPositionsUsed")
    voxel_count = int(used) if isinstance(used, (int, float)) and used > 0 else box_vol
    return size_neg, size_pos, local_center, voxel_count


def _extract_flags(extra: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(extra, dict):
        return dict(DEFAULT_FLAGS)
    return {
        "water_tight": bool(extra.get("WaterTight", False)),
        "structural_component": bool(extra.get("StructuralComponent", False)),
        "explosion_on_death": int(_safe_finite_float(extra.get("ExplosionOnDeath"), 0.0)),
        "flammability": _safe_finite_float(extra.get("Flammability"), 0.0),
        "armour_for_heat_and_hesh": bool(extra.get("ArmourForHeatAndHesh", False)),
    }


def _extract_attach_directions(attach: dict[str, Any] | None) -> dict[str, bool]:
    if not isinstance(attach, dict):
        return dict(DEFAULT_ATTACH)
    return {
        "up": bool(attach.get("Up", False)),
        "down": bool(attach.get("Down", False)),
        "left": bool(attach.get("Left", False)),
        "right": bool(attach.get("Right", False)),
        "forwards": bool(attach.get("Forwards", False)),
        "back": bool(attach.get("Back", False)),
    }


def _read_json_utf8(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _extract_class_name(raw: dict[str, Any]) -> str:
    code = raw.get("Code")
    if isinstance(code, dict):
        cls_name = code.get("ClassName")
        if isinstance(cls_name, str):
            return cls_name.strip()
    return ""


def derive_item_roles(
    *,
    class_name: str,
    category: str,
    display_name: str,
    raw_name: str,
    armour_class: float,
    flags: dict[str, Any],
) -> list[str]:
    """Derive canonical Tier 3 vulnerability-linter roles from verified FtD item metadata."""
    roles: set[str] = set()
    cls = (class_name or "").strip()
    name_lower = f"{display_name} {raw_name}".lower()

    is_decoration = (
        cls in DECORATION_CLASS_NAMES
        or category == "Core_Candle"
        or (category == "Core_Decorations" and cls not in ("StandardDoor", "StandardDoorMirrored"))
        or (category == "Core_ACDeco" and cls == "")
    )
    if is_decoration:
        roles.add("decoration")

    if not is_decoration:
        is_armor = (
            (category == "Core_Structural" and cls != "LightBlock" and armour_class >= 3.0)
            or (category == "Core_Struts" and armour_class >= 8.0)
            or (category == "Core_ACDeco" and cls in ("Plate", "Applique", "MovingDoor"))
            or (category == "Core_NuclearEngine" and cls == "Block" and "containment" in name_lower)
            or (
                bool(flags.get("structural_component"))
                and armour_class >= 8.0
                and category not in NON_ARMOR_STRUCTURAL_CATEGORIES
            )
        )
        if is_armor:
            roles.add("armor")

    if cls in HEART_CLASS_NAMES:
        roles.add("heart")

    is_empty_storage = "(empty)" in name_lower or ", empty)" in name_lower
    if not is_empty_storage:
        if cls in VOLATILE_EXPLOSIVE_CLASS_NAMES:
            roles.add("volatile")
            roles.add("volatile_explosive")
        elif cls in VOLATILE_STORAGE_CLASS_NAMES:
            roles.add("volatile")

    if cls in WEAPON_CLASS_NAMES:
        roles.add("weapon")

    if cls in ENGINE_CLASS_NAMES:
        roles.add("engine")

    if cls in SUBCONSTRUCT_MOUNT_CLASS_NAMES:
        roles.add("subconstruct_mount")

    return sorted(roles)


def _extract_reference_guid(raw: dict[str, Any], field_name: str) -> str | None:
    ref_wrap = raw.get(field_name)
    if not isinstance(ref_wrap, dict) or not ref_wrap.get("IsValidReference"):
        return None
    ref = ref_wrap.get("Reference")
    if not isinstance(ref, dict):
        return None
    guid = ref.get("Guid")
    if isinstance(guid, str):
        cleaned = guid.strip()
        if cleaned:
            return cleaned
    return None


def _compute_shape_key(
    *,
    category: str,
    mesh_guid: str | None,
    size_neg: list[int],
    size_pos: list[int],
    armour_class: float,
    class_name: str,
) -> str | None:
    if category != "Core_Structural" or not mesh_guid:
        return None
    if class_name in ("LightBlock", "EraArmour") or armour_class < 3.0:
        return None
    return (
        f"{mesh_guid}:"
        f"{size_neg[0]},{size_neg[1]},{size_neg[2]}:"
        f"{size_pos[0]},{size_pos[1]},{size_pos[2]}"
    )


def _extract_mesh_guid(raw: dict[str, Any]) -> str | None:
    mr = raw.get("MeshReference")
    if not isinstance(mr, dict):
        return None
    if not mr.get("IsValidReference"):
        return None
    ref = mr.get("Reference")
    if not isinstance(ref, dict):
        return None
    guid = ref.get("Guid")
    if isinstance(guid, str):
        cleaned = guid.strip()
        if cleaned:
            return cleaned
    return None


def _dir_has_mod_content(path: Path) -> bool:
    if not path.is_dir():
        return False
    if (path / "Items").is_dir() or (path / "ItemDup").is_dir() or (path / "Meshes").is_dir():
        return True
    try:
        for entry in path.iterdir():
            if entry.is_file() and entry.suffix.lower() in (".item", ".itemduplicateandmodify", ".mesh"):
                return True
    except OSError:
        return False
    return False


def _expand_mod_dir(root: Path, *, skip_names: frozenset[str] = frozenset()) -> list[Path]:
    """Expand a user mod path into actual mod directories.

    Supports both a direct mod folder (containing Items/ItemDup/Meshes) and a
    parent `Mods/` directory containing mod subdirectories.
    """
    if not root.exists() or not root.is_dir():
        return []
    if _dir_has_mod_content(root):
        return [root]
    found: list[Path] = []
    try:
        for child in sorted(root.iterdir(), key=lambda p: p.name.lower()):
            if not child.is_dir():
                continue
            if child.name in skip_names:
                continue
            if _dir_has_mod_content(child):
                found.append(child)
    except OSError:
        return []
    return found


def _iter_glob_files(mod_dir: Path, subdir_name: str, pattern: str) -> list[Path]:
    suffix = pattern.removeprefix("*").lower()
    files: list[Path] = []
    sub = mod_dir / subdir_name
    if sub.is_dir():
        try:
            files.extend(
                sorted(
                    (p for p in sub.iterdir() if p.is_file() and p.name.lower().endswith(suffix)),
                    key=lambda p: p.name.lower(),
                )
            )
        except OSError:
            pass
    try:
        files.extend(
            sorted(
                (p for p in mod_dir.iterdir() if p.is_file() and p.name.lower().endswith(suffix)),
                key=lambda p: p.name.lower(),
            )
        )
    except OSError:
        pass
    return files


@dataclass(slots=True)
class MeshRecord:
    guid: str
    name: str
    obj_path: str | None
    scale: list[float]
    mod_name: str
    offset: list[float] = field(default_factory=lambda: [0.0, 0.0, 0.0])

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MeshRecord:
        raw_scale = data.get("scale") or [1.0, 1.0, 1.0]
        scale = [_safe_finite_float(raw_scale[i], 1.0) if i < len(raw_scale) else 1.0 for i in range(3)]
        raw_offset = data.get("offset") or [0.0, 0.0, 0.0]
        offset = [_safe_finite_float(raw_offset[i], 0.0) if i < len(raw_offset) else 0.0 for i in range(3)]
        obj_path = data.get("obj_path")
        return cls(
            guid=str(data["guid"]),
            name=str(data.get("name") or data["guid"]),
            obj_path=str(obj_path) if obj_path else None,
            scale=scale,
            mod_name=str(data.get("mod_name") or ""),
            offset=offset,
        )


@dataclass(slots=True)
class CatalogItem:
    guid: str
    raw_name: str
    display_name: str
    category: str
    category_label: str
    material_group: str
    category_color: list[float]
    lod_color: list[float]
    cost: float
    weight: float
    health: float
    armour_class: float
    size_neg: list[int]
    size_pos: list[int]
    local_center: list[float]
    voxel_count: int
    flags: dict[str, Any]
    attach_directions: dict[str, bool]
    is_dup: bool = False
    base_guid: str | None = None
    mesh_guid: str | None = None
    class_name: str = ""
    roles: list[str] = field(default_factory=list)
    mirror_lateral_guid: str | None = None
    mirror_vertical_guid: str | None = None
    shape_key: str | None = None
    is_full_opaque_box: bool = False

    @property
    def extents(self) -> tuple[float, float, float]:
        return (
            float(self.size_neg[0] + self.size_pos[0] + 1),
            float(self.size_neg[1] + self.size_pos[1] + 1),
            float(self.size_neg[2] + self.size_pos[2] + 1),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CatalogItem:
        mesh_guid = data.get("mesh_guid")
        return cls(
            guid=data["guid"],
            raw_name=data["raw_name"],
            display_name=data["display_name"],
            category=data["category"],
            category_label=data["category_label"],
            material_group=data["material_group"],
            category_color=list(data["category_color"]),
            lod_color=list(data["lod_color"]),
            cost=float(data["cost"]),
            weight=float(data["weight"]),
            health=float(data["health"]),
            armour_class=float(data["armour_class"]),
            size_neg=[int(v) for v in data["size_neg"]],
            size_pos=[int(v) for v in data["size_pos"]],
            local_center=[float(v) for v in data["local_center"]],
            voxel_count=int(data["voxel_count"]),
            flags=dict(data["flags"]),
            attach_directions=dict(data["attach_directions"]),
            is_dup=bool(data.get("is_dup", False)),
            base_guid=data.get("base_guid"),
            mesh_guid=str(mesh_guid) if mesh_guid else None,
            class_name=str(data.get("class_name") or ""),
            roles=[str(r) for r in (data.get("roles") or [])],
            mirror_lateral_guid=str(data["mirror_lateral_guid"]) if data.get("mirror_lateral_guid") else None,
            mirror_vertical_guid=str(data["mirror_vertical_guid"]) if data.get("mirror_vertical_guid") else None,
            shape_key=str(data["shape_key"]) if data.get("shape_key") else None,
            is_full_opaque_box=bool(data.get("is_full_opaque_box", False)),
        )


def _scale_factor(raw: dict[str, Any], key: str) -> float:
    return _safe_finite_float(raw.get(key), 1.0)


def _offset_value(raw: dict[str, Any], key: str) -> float:
    return _safe_finite_float(raw.get(key), 0.0)


class Catalog:
    """In-memory From The Depths item and mesh catalog indexed by GUID."""

    def __init__(
        self,
        items: dict[str, CatalogItem],
        *,
        meshes: dict[str, MeshRecord] | None = None,
        base_item_count: int,
        dup_item_count: int,
        mesh_count: int,
        resolved_mesh_count: int | None = None,
        mod_count: int = 0,
        extra_mod_item_count: int = 0,
        game_dir: str,
        cache_path: str,
        built_at: str,
        source_roots: list[str] | None = None,
    ) -> None:
        self.items = items
        self.meshes: dict[str, MeshRecord] = meshes if meshes is not None else {}
        self.base_item_count = base_item_count
        self.dup_item_count = dup_item_count
        self.mesh_count = mesh_count
        self.resolved_mesh_count = (
            resolved_mesh_count
            if resolved_mesh_count is not None
            else sum(1 for m in self.meshes.values() if m.obj_path)
        )
        self.mod_count = mod_count
        self.extra_mod_item_count = extra_mod_item_count
        self.game_dir = game_dir
        self.cache_path = cache_path
        self.built_at = built_at
        self.source_roots: list[str] = list(source_roots) if source_roots is not None else []
        self._refit_index: dict[tuple[str, str], str] = {}
        self._refit_materials: list[str] = []
        self._build_refit_index()

    def _build_refit_index(self) -> None:
        index: dict[tuple[str, str], str] = {}
        materials: set[str] = set()
        for item in self.items.values():
            if not item.shape_key:
                continue
            name_low = item.raw_name.strip().lower()
            if name_low in NON_CANONICAL_REFIT_TARGET_NAMES:
                continue
            mat_key = item.material_group.strip().lower()
            if not mat_key or mat_key == "structural":
                continue
            pair = (item.shape_key, mat_key)
            if pair not in index:
                index[pair] = item.guid
                materials.add(item.material_group)
            else:
                # Prefer non-dup or shorter canonical name if multiple items share the exact same key
                prev = self.items[index[pair]]
                if (item.is_dup, len(item.display_name), item.guid) < (prev.is_dup, len(prev.display_name), prev.guid):
                    index[pair] = item.guid
        self._refit_index = index
        self._refit_materials = sorted(materials)

    def refit_materials(self) -> list[str]:
        return list(self._refit_materials)

    def find_refit_target(self, source_guid: str | None, target_material: str) -> CatalogItem | None:
        if not source_guid or not target_material:
            return None
        source = self.items.get(source_guid)
        if source is None or not source.shape_key:
            return None
        target_guid = self._refit_index.get((source.shape_key, target_material.strip().lower()))
        if not target_guid:
            return None
        return self.items.get(target_guid)

    @staticmethod
    def _format_palette_item(item: CatalogItem) -> dict[str, Any]:
        ext = item.extents
        return {
            "guid": item.guid,
            "display_name": item.display_name,
            "category": item.category,
            "category_label": item.category_label,
            "material_group": item.material_group,
            "cost": round(item.cost, 4),
            "weight": round(item.weight, 4),
            "health": round(item.health, 4),
            "armour_class": round(item.armour_class, 4),
            "size_neg": list(item.size_neg),
            "size_pos": list(item.size_pos),
            "extents": [ext[0], ext[1], ext[2]],
            "mesh_guid": item.mesh_guid,
            "lod_color": list(item.lod_color),
            "mirror_lateral_guid": item.mirror_lateral_guid,
            "mirror_vertical_guid": item.mirror_vertical_guid,
            "roles": list(item.roles),
        }

    def query_palette_items(
        self,
        *,
        query: str = "",
        category: str = "",
        material: str = "",
        limit: int = 120,
        offset: int = 0,
        guids: list[str] | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        if guids is not None:
            seen: set[str] = set()
            found: list[dict[str, Any]] = []
            for raw_guid in guids[:64]:
                g = str(raw_guid).strip()
                if not g or g in seen:
                    continue
                seen.add(g)
                item = self.items.get(g)
                if item is not None:
                    found.append(self._format_palette_item(item))
            return found, len(found)

        q = query.strip().lower()
        cat_filter = category.strip()
        mat_filter = material.strip().lower()
        capped = max(1, min(500, int(limit)))
        start = max(0, int(offset))

        matched: list[CatalogItem] = []
        for item in self.items.values():
            if cat_filter and item.category != cat_filter:
                continue
            if mat_filter and item.material_group.lower() != mat_filter:
                continue
            if q:
                hay = (
                    f"{item.display_name} {item.raw_name} {item.category_label} "
                    f"{item.material_group} {item.class_name} {item.guid}"
                ).lower()
                if q not in hay:
                    continue
            matched.append(item)

        # Put Core_Structural cubes/beams/slopes near top when browsing unfiltered
        matched.sort(
            key=lambda it: (
                0 if it.category == "Core_Structural" else 1,
                it.category_label.lower(),
                it.material_group.lower(),
                it.is_dup,
                it.display_name.lower(),
            )
        )
        total_matched = len(matched)
        sliced = matched[start : start + capped]
        return [self._format_palette_item(item) for item in sliced], total_matched

    def list_palette_items(
        self,
        *,
        query: str = "",
        category: str = "",
        material: str = "",
        limit: int = 120,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        items, _ = self.query_palette_items(
            query=query,
            category=category,
            material=material,
            limit=limit,
            offset=offset,
        )
        return items

    def get(self, guid: str | None) -> CatalogItem | None:
        if not guid:
            return None
        return self.items.get(guid)

    def get_mesh(self, guid: str | None) -> MeshRecord | None:
        if not guid:
            return None
        return self.meshes.get(guid)

    def status_dict(self) -> dict[str, Any]:
        return {
            "loaded": True,
            "item_count": len(self.items),
            "base_item_count": self.base_item_count,
            "dup_item_count": self.dup_item_count,
            "mesh_count": self.mesh_count,
            "resolved_mesh_count": self.resolved_mesh_count,
            "mod_count": self.mod_count,
            "extra_mod_item_count": self.extra_mod_item_count,
            "game_dir": self.game_dir,
            "cache_path": self.cache_path,
            "built_at": self.built_at,
        }

    def save_cache(self, cache_path: Path | str) -> None:
        target = Path(cache_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": CATALOG_SCHEMA_VERSION,
            "base_item_count": self.base_item_count,
            "dup_item_count": self.dup_item_count,
            "mesh_count": self.mesh_count,
            "resolved_mesh_count": self.resolved_mesh_count,
            "mod_count": self.mod_count,
            "extra_mod_item_count": self.extra_mod_item_count,
            "game_dir": self.game_dir,
            "cache_path": str(target),
            "built_at": self.built_at,
            "source_roots": self.source_roots,
            "items": {guid: item.to_dict() for guid, item in self.items.items()},
            "meshes": {guid: mesh.to_dict() for guid, mesh in self.meshes.items()},
        }
        fd, tmp_name = tempfile.mkstemp(prefix=".catalog-", suffix=".tmp", dir=str(target.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, separators=(",", ":"))
            os.replace(tmp_name, target)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        self.cache_path = str(target)

    @classmethod
    def load_cache(cls, cache_path: Path | str) -> Catalog:
        target = Path(cache_path)
        data = json.loads(target.read_text(encoding="utf-8"))
        if data.get("schema_version") != CATALOG_SCHEMA_VERSION:
            raise ValueError("Incompatible catalog cache schema version")
        items = {guid: CatalogItem.from_dict(item_data) for guid, item_data in data["items"].items()}
        meshes = {guid: MeshRecord.from_dict(mesh_data) for guid, mesh_data in (data.get("meshes") or {}).items()}
        return cls(
            items,
            meshes=meshes,
            base_item_count=int(data["base_item_count"]),
            dup_item_count=int(data["dup_item_count"]),
            mesh_count=int(data["mesh_count"]),
            resolved_mesh_count=int(
                data.get("resolved_mesh_count", sum(1 for m in meshes.values() if m.obj_path))
            ),
            mod_count=int(data.get("mod_count", 0)),
            extra_mod_item_count=int(data.get("extra_mod_item_count", 0)),
            game_dir=str(data.get("game_dir", "")),
            cache_path=str(target),
            built_at=str(data.get("built_at", "")),
            source_roots=[str(r) for r in (data.get("source_roots") or [])],
        )

    @classmethod
    def build(
        cls,
        game_dir: Path | str | None = None,
        *,
        mods_dir: Path | str | None = None,
        extra_mod_dirs: tuple[Path | str, ...] | list[Path | str] = (),
        cache_path: Path | str | None = None,
    ) -> Catalog:
        """Scan `Core_*` and user mod folders, resolving base items, `ItemDup`, and `.mesh`/`.obj` assets."""
        if mods_dir is not None:
            resolved_mods = Path(mods_dir)
            resolved_game = str(game_dir) if game_dir is not None else str(resolved_mods)
        else:
            if game_dir is None:
                raise ValueError("Either game_dir or mods_dir must be provided")
            resolved_game_path = Path(game_dir)
            resolved_game = str(resolved_game_path)
            resolved_mods = resolved_game_path / "From_The_Depths_Data" / "StreamingAssets" / "Mods"

        if not resolved_mods.exists() or not resolved_mods.is_dir():
            raise FileNotFoundError(f"FtD Mods directory not found: {resolved_mods}")

        seen_mod_realpaths: set[str] = set()
        scan_plan: list[tuple[Path, bool]] = []

        # 1. Core_* directories first (preserving canonical game definitions).
        for core_dir in sorted(p for p in resolved_mods.glob("Core_*") if p.is_dir()):
            if not _dir_has_mod_content(core_dir):
                continue
            real_str = os.path.realpath(str(core_dir))
            if real_str in seen_mod_realpaths:
                continue
            seen_mod_realpaths.add(real_str)
            scan_plan.append((Path(real_str), False))

        # 2. Non-Core_* mod subdirectories directly inside StreamingAssets/Mods (skip ExampleMod & UI).
        for child in sorted(resolved_mods.iterdir(), key=lambda p: p.name.lower()):
            if not child.is_dir() or child.name.startswith("Core_") or child.name in SKIP_NON_CORE_MOD_NAMES:
                continue
            if not _dir_has_mod_content(child):
                continue
            real_str = os.path.realpath(str(child))
            if real_str in seen_mod_realpaths:
                continue
            seen_mod_realpaths.add(real_str)
            scan_plan.append((Path(real_str), True))

        # 3. Extra user mod dirs (FTD_EXTRA_MOD_DIRS + auto-discovered <bp_dir>/Mods).
        for raw_extra in extra_mod_dirs:
            extra_path = Path(raw_extra)
            for mod_dir in _expand_mod_dir(extra_path, skip_names=SKIP_NON_CORE_MOD_NAMES):
                real_str = os.path.realpath(str(mod_dir))
                if real_str in seen_mod_realpaths:
                    continue
                seen_mod_realpaths.add(real_str)
                scan_plan.append((Path(real_str), True))

        items: dict[str, CatalogItem] = {}
        raw_dups: dict[str, tuple[str, dict[str, Any]]] = {}
        extra_mod_guids: set[str] = set()

        # Mesh indexing: collect all .obj assets across all scanned mods first so cross-mod fallback works.
        raw_meshes: dict[str, tuple[str, str, str, str, list[float], list[float]]] = {}
        mod_obj_by_rel: dict[str, dict[str, Path]] = {}
        mod_obj_by_base: dict[str, dict[str, Path]] = {}
        global_obj_by_base: dict[str, Path] = {}

        for mod_dir, is_extra in scan_plan:
            mod_key = str(mod_dir)
            real_mod_dir = os.path.realpath(mod_key)
            category = mod_dir.name
            cat_label = category_label_for(category)
            cat_color = category_color_for(category)

            # Index Assets/**/*.obj (case-insensitive) strictly contained inside mod_dir.
            assets_dir = mod_dir / "Assets"
            rel_map = mod_obj_by_rel.setdefault(mod_key, {})
            base_map = mod_obj_by_base.setdefault(mod_key, {})
            search_root = assets_dir if assets_dir.is_dir() else mod_dir
            for obj_path in sorted(search_root.rglob("*"), key=lambda p: p.as_posix().lower()):
                if obj_path.suffix.lower() != ".obj":
                    continue
                try:
                    real_obj = os.path.realpath(str(obj_path))
                    if os.path.commonpath([real_mod_dir, real_obj]) != real_mod_dir:
                        continue
                    if not os.path.isfile(real_obj):
                        continue
                except (OSError, ValueError):
                    continue
                rel_key = obj_path.relative_to(search_root).as_posix().lower()
                base_key = obj_path.name.lower()
                safe_obj_path = Path(real_obj)
                rel_map[rel_key] = safe_obj_path
                base_map.setdefault(base_key, safe_obj_path)
                # Later (user) mods can override basename fallback if needed.
                if is_extra or base_key not in global_obj_by_base:
                    global_obj_by_base[base_key] = safe_obj_path

            # Index Meshes/*.mesh
            for mesh_path in _iter_glob_files(mod_dir, "Meshes", "*.mesh"):
                try:
                    raw = _read_json_utf8(mesh_path)
                except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                    continue
                if not isinstance(raw, dict):
                    continue
                cid = raw.get("ComponentId")
                if not isinstance(cid, dict):
                    continue
                guid = cid.get("Guid")
                if not guid or not isinstance(guid, str):
                    continue
                guid = guid.strip()
                if not guid:
                    continue
                mesh_name = str(cid.get("Name") or mesh_path.stem)
                filename_or_url = str(raw.get("FilenameOrUrl") or "")
                scale = [
                    _scale_factor(raw, "XImportScaleFactor"),
                    _scale_factor(raw, "YImportScaleFactor"),
                    _scale_factor(raw, "ZImportScaleFactor"),
                ]
                offset = [
                    _offset_value(raw, "XOffset"),
                    _offset_value(raw, "YOffset"),
                    _offset_value(raw, "ZOffset"),
                ]
                raw_meshes[guid] = (mod_key, category, mesh_name, filename_or_url, scale, offset)

            # Index Items/*.item
            for item_path in _iter_glob_files(mod_dir, "Items", "*.item"):
                try:
                    raw = _read_json_utf8(item_path)
                except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                    continue
                if not isinstance(raw, dict):
                    continue
                cid = raw.get("ComponentId")
                if not isinstance(cid, dict):
                    continue
                guid = cid.get("Guid")
                if not guid or not isinstance(guid, str):
                    continue
                guid = guid.strip()
                if not guid:
                    continue
                try:
                    raw_name = str(cid.get("Name") or guid)
                    display_name = strip_localization_prefix(raw.get("DisplayName"), fallback=raw_name)
                    size_neg, size_pos, local_center, voxel_count = _extract_size_info(raw.get("SizeInfo"))
                    cost_obj = raw.get("Cost")
                    cost_val = (
                        _safe_finite_float(cost_obj.get("Material"), 0.0)
                        if isinstance(cost_obj, dict)
                        else _safe_finite_float(cost_obj, 0.0)
                    )
                    # Ensure a user mod base item cleanly overrides any earlier ItemDup of the same GUID.
                    raw_dups.pop(guid, None)
                    armour_val = _safe_finite_float(raw.get("ArmourClass"), 0.0)
                    item_flags = _extract_flags(raw.get("ExtraSettings"))
                    item_class = _extract_class_name(raw)
                    item_roles = derive_item_roles(
                        class_name=item_class,
                        category=category,
                        display_name=display_name,
                        raw_name=raw_name,
                        armour_class=armour_val,
                        flags=item_flags,
                    )
                    items[guid] = CatalogItem(
                        guid=guid,
                        raw_name=raw_name,
                        display_name=display_name,
                        category=category,
                        category_label=cat_label,
                        material_group=infer_material_group(display_name, raw_name, category),
                        category_color=list(cat_color),
                        lod_color=parse_lod_color(raw.get("LowLevelOfDetailColor")),
                        cost=cost_val,
                        weight=_safe_finite_float(raw.get("Weight"), 0.0),
                        health=_safe_finite_float(raw.get("Health"), 0.0),
                        armour_class=armour_val,
                        size_neg=size_neg,
                        size_pos=size_pos,
                        local_center=local_center,
                        voxel_count=voxel_count,
                        flags=item_flags,
                        attach_directions=_extract_attach_directions(raw.get("AttachDirections")),
                        is_dup=False,
                        base_guid=None,
                        mesh_guid=(item_mesh_guid := _extract_mesh_guid(raw)),
                        class_name=item_class,
                        roles=item_roles,
                        mirror_lateral_guid=_extract_reference_guid(raw, "MirrorLaterialFlipReplacementReference"),
                        mirror_vertical_guid=_extract_reference_guid(raw, "MirrorVerticalFlipReplacementReference"),
                        shape_key=_compute_shape_key(
                            category=category,
                            mesh_guid=item_mesh_guid,
                            size_neg=size_neg,
                            size_pos=size_pos,
                            armour_class=armour_val,
                            class_name=item_class,
                        ),
                    )
                    if is_extra:
                        extra_mod_guids.add(guid)
                except (TypeError, ValueError):
                    continue

            # Index ItemDup/*.itemduplicateandmodify
            for dup_path in _iter_glob_files(mod_dir, "ItemDup", "*.itemduplicateandmodify"):
                try:
                    raw = _read_json_utf8(dup_path)
                except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                    continue
                if not isinstance(raw, dict):
                    continue
                cid = raw.get("ComponentId")
                if not isinstance(cid, dict):
                    continue
                guid = cid.get("Guid")
                if not guid or not isinstance(guid, str):
                    continue
                guid = guid.strip()
                if not guid:
                    continue
                # Ensure a user mod ItemDup cleanly overrides any earlier base item of the same GUID.
                if is_extra:
                    items.pop(guid, None)
                    extra_mod_guids.add(guid)
                raw_dups[guid] = (category, raw)

        # Resolve .mesh -> .obj paths (mod-local relative path, mod-local basename, cross-mod basename fallback).
        meshes: dict[str, MeshRecord] = {}
        for m_guid, (mod_key, mod_name, mesh_name, filename_or_url, scale, offset) in raw_meshes.items():
            resolved_obj: Path | None = None
            if filename_or_url:
                norm_rel = filename_or_url.replace("\\", "/").strip().lstrip("/").lower()
                base_name = norm_rel.rsplit("/", 1)[-1]
                rel_lookup = mod_obj_by_rel.get(mod_key) or {}
                base_lookup = mod_obj_by_base.get(mod_key) or {}
                resolved_obj = (
                    rel_lookup.get(norm_rel)
                    or base_lookup.get(base_name)
                    or global_obj_by_base.get(base_name)
                )
            meshes[m_guid] = MeshRecord(
                guid=m_guid,
                name=mesh_name,
                obj_path=str(resolved_obj) if resolved_obj is not None else None,
                scale=scale,
                mod_name=mod_name,
                offset=offset,
            )

        # Resolve ItemDup entries with full support for chained dup-of-dup inheritance
        # and cycle protection.
        resolving: set[str] = set()

        def resolve_dup(guid: str) -> CatalogItem | None:
            if guid in items:
                return items[guid]
            if guid in resolving or guid not in raw_dups:
                return None
            resolving.add(guid)
            try:
                category, raw = raw_dups[guid]
                ref_guid = ((raw.get("IdToDuplicate") or {}).get("Reference") or {}).get("Guid")
                parent: CatalogItem | None = None
                if ref_guid:
                    parent = items.get(ref_guid) or resolve_dup(ref_guid)

                cid = raw.get("ComponentId") or {}
                raw_name = str(cid.get("Name") or (parent.raw_name if parent else guid))
                display_name = strip_localization_prefix(
                    raw.get("DisplayName"),
                    fallback=raw_name if raw_name else (parent.display_name if parent else guid),
                )
                cat_label = category_label_for(category)
                cat_color = category_color_for(category)

                cwh = _scale_factor(raw, "CostWeightHealthScaling")
                cost_scale = _scale_factor(raw, "CostScaling")
                health_scale = _scale_factor(raw, "HealthScaling")
                armour_scale = _scale_factor(raw, "ArmourScaling")
                weight_scale = _scale_factor(raw, "WeightScaling")
                volume_scale = _scale_factor(raw, "VolumeScaling")

                if raw.get("change_SizeInfo") and isinstance(raw.get("SizeInfo"), dict):
                    size_neg, size_pos, local_center, voxel_count = _extract_size_info(raw.get("SizeInfo"))
                elif parent is not None:
                    size_neg = list(parent.size_neg)
                    size_pos = list(parent.size_pos)
                    local_center = list(parent.local_center)
                    voxel_count = parent.voxel_count
                else:
                    size_neg, size_pos, local_center, voxel_count = [0, 0, 0], [0, 0, 0], [0.0, 0.0, 0.0], 1

                if abs(volume_scale - 1.0) > 1e-9:
                    voxel_count = max(1, int(round(voxel_count * volume_scale)))

                own_mesh_guid = _extract_mesh_guid(raw)
                mesh_guid = own_mesh_guid if own_mesh_guid is not None else (parent.mesh_guid if parent is not None else None)
                dup_armour = (parent.armour_class if parent is not None else 0.0) * armour_scale
                dup_flags = dict(parent.flags) if parent is not None else dict(DEFAULT_FLAGS)
                dup_class = _extract_class_name(raw) or (parent.class_name if parent is not None else "")
                dup_roles = derive_item_roles(
                    class_name=dup_class,
                    category=category,
                    display_name=display_name,
                    raw_name=raw_name,
                    armour_class=dup_armour,
                    flags=dup_flags,
                )

                own_lat = _extract_reference_guid(raw, "MirrorLaterialFlipReplacementReference")
                own_vert = _extract_reference_guid(raw, "MirrorVerticalFlipReplacementReference")
                dup_lat = own_lat if own_lat is not None else (parent.mirror_lateral_guid if parent is not None else None)
                dup_vert = own_vert if own_vert is not None else (parent.mirror_vertical_guid if parent is not None else None)
                dup_shape_key = _compute_shape_key(
                    category=category,
                    mesh_guid=mesh_guid,
                    size_neg=size_neg,
                    size_pos=size_pos,
                    armour_class=dup_armour,
                    class_name=dup_class,
                )

                resolved = CatalogItem(
                    guid=guid,
                    raw_name=raw_name,
                    display_name=display_name,
                    category=category,
                    category_label=cat_label,
                    material_group=infer_material_group(display_name, raw_name, category),
                    category_color=list(cat_color),
                    lod_color=list(parent.lod_color) if parent is not None else list(DEFAULT_LOD_COLOR),
                    cost=(parent.cost if parent is not None else 0.0) * cwh * cost_scale,
                    weight=(parent.weight if parent is not None else 0.0) * cwh * weight_scale,
                    health=(parent.health if parent is not None else 0.0) * cwh * health_scale,
                    armour_class=dup_armour,
                    size_neg=size_neg,
                    size_pos=size_pos,
                    local_center=local_center,
                    voxel_count=voxel_count,
                    flags=dup_flags,
                    attach_directions=dict(parent.attach_directions) if parent is not None else dict(DEFAULT_ATTACH),
                    is_dup=True,
                    base_guid=ref_guid,
                    mesh_guid=mesh_guid,
                    class_name=dup_class,
                    roles=dup_roles,
                    mirror_lateral_guid=dup_lat,
                    mirror_vertical_guid=dup_vert,
                    shape_key=dup_shape_key,
                )
                items[guid] = resolved
                return resolved
            finally:
                resolving.discard(guid)

        for dup_guid in raw_dups:
            resolve_dup(dup_guid)

        # Compute conservative full opaque box flags after resolving meshes and ItemDup overrides.
        from .meshes import check_mesh_full_opaque_box

        opaque_mesh_cache: dict[tuple[str, tuple[int, int, int], tuple[int, int, int]], bool] = {}
        for item in items.values():
            if (
                "decoration" in item.roles
                or item.material_group == "Glass"
                or item.class_name in OPAQUE_EXCLUDED_CLASS_NAMES
            ):
                item.is_full_opaque_box = False
                continue
            name_low = f"{item.display_name} {item.raw_name}".lower()
            if any(tok in name_low for tok in OPAQUE_EXCLUDED_NAME_SUBSTRINGS):
                item.is_full_opaque_box = False
                continue
            sx = item.size_neg[0] + item.size_pos[0] + 1
            sy = item.size_neg[1] + item.size_pos[1] + 1
            sz = item.size_neg[2] + item.size_pos[2] + 1
            if item.voxel_count != sx * sy * sz:
                item.is_full_opaque_box = False
                continue
            mesh_rec = meshes.get(item.mesh_guid) if item.mesh_guid else None
            if mesh_rec is not None and mesh_rec.obj_path and os.path.isfile(mesh_rec.obj_path):
                cache_key = (
                    mesh_rec.guid,
                    (item.size_neg[0], item.size_neg[1], item.size_neg[2]),
                    (item.size_pos[0], item.size_pos[1], item.size_pos[2]),
                )
                cached = opaque_mesh_cache.get(cache_key)
                if cached is None:
                    cached = check_mesh_full_opaque_box(mesh_rec, item.size_neg, item.size_pos)
                    opaque_mesh_cache[cache_key] = cached
                item.is_full_opaque_box = cached
            else:
                item.is_full_opaque_box = (
                    item.category == "Core_Structural"
                    and bool(item.flags.get("structural_component"))
                    and not any(tok in name_low for tok in OPAQUE_FALLBACK_EXCLUDED_SUBSTRINGS)
                )

        base_count = sum(1 for item in items.values() if not item.is_dup)
        dup_count = sum(1 for item in items.values() if item.is_dup)
        mesh_count = len(meshes)
        resolved_mesh_count = sum(1 for mesh in meshes.values() if mesh.obj_path)

        built_at = datetime.now(tz=timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        source_roots = [os.path.realpath(str(resolved_mods))] + [
            os.path.realpath(str(Path(p))) for p in extra_mod_dirs if Path(p).exists()
        ]
        return cls(
            items,
            meshes=meshes,
            base_item_count=base_count,
            dup_item_count=dup_count,
            mesh_count=mesh_count,
            resolved_mesh_count=resolved_mesh_count,
            mod_count=len(scan_plan),
            extra_mod_item_count=len(extra_mod_guids),
            game_dir=resolved_game,
            cache_path=str(cache_path) if cache_path else "",
            built_at=built_at,
            source_roots=source_roots,
        )


def _expected_source_roots(settings: Settings) -> list[str]:
    roots = [os.path.realpath(str(settings.resolved_mods_dir()))]
    for p in settings.resolved_extra_mod_dirs():
        if p.exists():
            roots.append(os.path.realpath(str(p)))
    return roots


def load_or_build_catalog(settings: Settings, *, force_rebuild: bool = False) -> Catalog:
    """Load catalog from JSON cache if valid and matching current sources, otherwise build and persist."""
    cache_path = settings.catalog_cache_path
    expected_roots = _expected_source_roots(settings)
    if not force_rebuild and cache_path.exists():
        try:
            loaded = Catalog.load_cache(cache_path)
            if loaded.source_roots == expected_roots:
                return loaded
        except (OSError, json.JSONDecodeError, KeyError, ValueError):
            pass
    catalog = Catalog.build(
        game_dir=settings.game_dir,
        mods_dir=settings.mods_dir,
        extra_mod_dirs=settings.resolved_extra_mod_dirs(),
        cache_path=cache_path,
    )
    try:
        catalog.save_cache(cache_path)
    except OSError:
        # Non-fatal if cache location is read-only
        pass
    return catalog
