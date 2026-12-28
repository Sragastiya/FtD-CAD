"""Tier 5 spatial region and 2D cross-section slice query tests."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest

from ftd_cad.blueprint import LoadedBlueprint, parse_blueprint_data
from ftd_cad.catalog import Catalog
from ftd_cad.diff import diff_blueprints
from ftd_cad.linter import LintOptions, lint_blueprint
from ftd_cad.spatial import (
    MAX_REGION_RETURNED_BLOCKS,
    MAX_REGION_SPAN,
    MAX_REGION_VOLUME,
    MAX_SLICE_GRID_DIM,
    query_region,
    query_slice,
)

WOOD = "aaaaaaaa-1111-4111-8111-111111111111"
METAL = "bbbbbbbb-2222-4222-8222-222222222222"
HEAVY_ARMOUR = "bbbbbbbb-2222-4222-8222-999999999999"
ALLOY = "bbbbbbbb-2222-4222-8222-333333333333"
METAL_BEAM_4M = "bbbbbbbb-2222-4222-8222-444444444444"
HEART = "cccccccc-3333-4333-8333-333333333333"
AMMO = "dddddddd-4444-4444-8444-444444444444"
ENGINE = "eeeeeeee-5555-4555-8555-555555555555"
WEAPON = "ffffffff-6666-4666-8666-666666666666"
TURRET_MOUNT = "11111111-7777-4777-8777-777777777777"
MIMIC = "22222222-8888-4888-8888-888888888888"
ULTRA_ARMOUR = "33333333-9999-4999-8999-999999999999"

ITEM_IDS: dict[int, str] = {
    1: WOOD,
    2: METAL,
    3: HEAVY_ARMOUR,
    4: ALLOY,
    5: METAL_BEAM_4M,
    6: HEART,
    7: AMMO,
    8: ENGINE,
    9: WEAPON,
    10: TURRET_MOUNT,
    11: MIMIC,
    12: ULTRA_ARMOUR,
}


def _item(
    guid: str,
    name: str,
    *,
    ac: float,
    cost: float = 5.0,
    weight: float = 10.0,
    health: float = 200.0,
    class_name: str = "",
    structural: bool = False,
    size_pos: tuple[int, int, int] = (0, 0, 0),
    size_neg: tuple[int, int, int] = (0, 0, 0),
) -> dict[str, Any]:
    sx = size_neg[0] + size_pos[0] + 1
    sy = size_neg[1] + size_pos[1] + 1
    sz = size_neg[2] + size_pos[2] + 1
    return {
        "ComponentId": {"Guid": guid, "Name": name},
        "DisplayName": name,
        "Code": {"ClassName": class_name},
        "Cost": {"Material": cost},
        "Weight": weight,
        "Health": health,
        "ArmourClass": ac,
        "LowLevelOfDetailColor": "0.35,0.45,0.55,1",
        "SizeInfo": {
            "SizePos": {"x": size_pos[0], "y": size_pos[1], "z": size_pos[2]},
            "SizeNeg": {"x": size_neg[0], "y": size_neg[1], "z": size_neg[2]},
            "VolumeFactor": sx * sy * sz,
            "ArrayPositionsUsed": sx * sy * sz,
            "LocalCenter": "0,0,0",
        },
        "AttachDirections": {
            "Up": True,
            "Down": True,
            "Left": True,
            "Right": True,
            "Forwards": True,
            "Back": True,
        },
        "ExtraSettings": {
            "StructuralComponent": structural,
            "ExplosionOnDeath": 1 if class_name == "AmmoBarrel" else 0,
            "Flammability": 0,
        },
    }


@pytest.fixture(scope="module")
def synthetic_catalog(tmp_path_factory: pytest.TempPathFactory) -> Catalog:
    game_dir = tmp_path_factory.mktemp("ftd_spatial_game")
    mods_dir = game_dir / "From_The_Depths_Data" / "StreamingAssets" / "Mods"

    def write_item(category: str, filename: str, payload: dict[str, Any]) -> None:
        out = mods_dir / category / "Items" / filename
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload), encoding="utf-8")

    write_item("Core_Structural", "wood.item", _item(WOOD, "Wood Block", ac=8.0, cost=1.0, weight=2.0, structural=True))
    write_item("Core_Structural", "metal.item", _item(METAL, "Metal Block", ac=40.0, cost=5.0, weight=4.0, health=1680.0, structural=True))
    write_item("Core_Structural", "heavy.item", _item(HEAVY_ARMOUR, "Heavy Armour Block", ac=60.0, cost=25.0, weight=20.0, structural=True))
    write_item("Core_Structural", "alloy.item", _item(ALLOY, "Alloy Block", ac=35.0, cost=5.0, weight=1.0, structural=True))
    write_item(
        "Core_Structural",
        "metal_beam_4m.item",
        _item(METAL_BEAM_4M, "Metal Beam 4m", ac=40.0, cost=20.0, weight=16.0, structural=True, size_pos=(0, 0, 3)),
    )
    write_item("Core_Structural", "ultra.item", _item(ULTRA_ARMOUR, "Heavy Armour Ultra", ac=72.0, cost=50.0, weight=40.0, structural=True))
    write_item("Core_AI", "heart.item", _item(HEART, "AI Mainframe", ac=0.0, cost=40.0, weight=15.0, class_name="AIMainframe"))
    write_item("Core_Resource", "ammo.item", _item(AMMO, "Ammo Box", ac=10.0, cost=12.0, weight=8.0, class_name="AmmoBarrel"))
    write_item("Core_FuelEngine", "engine.item", _item(ENGINE, "Fuel Engine Generator", ac=15.0, cost=30.0, weight=18.0, class_name="EngineModelBlock"))
    write_item("Core_APS", "weapon.item", _item(WEAPON, "Advanced Firing Piece", ac=20.0, cost=60.0, weight=22.0, class_name="AdvCannonFiringPiece"))
    write_item("Core_Constructs", "turret.item", _item(TURRET_MOUNT, "One Axis Turret", ac=25.0, cost=20.0, weight=12.0, class_name="Turret360Precision"))
    write_item("Core_Decorations", "mimic.item", _item(MIMIC, "Mimic", ac=0.0, cost=1.0, weight=0.1, class_name="Mimic"))

    return Catalog.build(game_dir=game_dir, mods_dir=mods_dir)


def _make_bp(
    blocks: list[tuple[int, tuple[int, int, int]] | tuple[int, tuple[int, int, int], int]],
    catalog: Catalog,
    *,
    scs: list[dict[str, Any]] | None = None,
    name: str = "Spatial Fixture",
) -> LoadedBlueprint:
    block_ids: list[int] = []
    blp: list[str] = []
    blr: list[int] = []
    for entry in blocks:
        if len(entry) == 2:
            bid, pos = entry
            rot = 0
        else:
            bid, pos, rot = entry
        block_ids.append(bid)
        blp.append(f"{pos[0]},{pos[1]},{pos[2]}")
        blr.append(rot)

    raw: dict[str, Any] = {
        "FileModelVersion": {"Major": 1, "Minor": 0},
        "Name": name,
        "Version": 1,
        "SavedTotalBlockCount": len(block_ids) + sum(len(sc.get("BlockIds") or []) for sc in (scs or [])),
        "SavedMaterialCost": 0,
        "ContainedMaterialCost": 0,
        "ItemDictionary": {str(k): v for k, v in ITEM_IDS.items()},
        "Blueprint": {
            "GameVersion": "synthetic",
            "LocalPosition": "0,0,0",
            "LocalRotation": "0,0,0,1",
            "COL": [],
            "BLP": blp,
            "BLR": blr,
            "BlockIds": block_ids,
            "BCI": [0] * len(block_ids),
            "SCs": scs or [],
        },
    }
    return parse_blueprint_data(raw, catalog, name=name)


def _subconstruct(
    blocks: list[tuple[int, tuple[int, int, int]] | tuple[int, tuple[int, int, int], int]],
    *,
    local_pos: tuple[float, float, float],
    local_rot: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 1.0),
    name: str = "Turret",
    item_number: int = 10,
    persistent_index: int = 1,
) -> dict[str, Any]:
    block_ids: list[int] = []
    blp: list[str] = []
    blr: list[int] = []
    for entry in blocks:
        if len(entry) == 2:
            bid, pos = entry
            rot = 0
        else:
            bid, pos, rot = entry
        block_ids.append(bid)
        blp.append(f"{pos[0]},{pos[1]},{pos[2]}")
        blr.append(rot)
    return {
        "blueprintName": name,
        "ItemNumber": item_number,
        "PersistentSubObjectIndex": persistent_index,
        "LocalPosition": f"{local_pos[0]},{local_pos[1]},{local_pos[2]}",
        "LocalRotation": f"{local_rot[0]},{local_rot[1]},{local_rot[2]},{local_rot[3]}",
        "COL": [],
        "BLP": blp,
        "BLR": blr,
        "BlockIds": block_ids,
        "BCI": [0] * len(block_ids),
        "SCs": [],
    }


def test_contract_constants() -> None:
    assert MAX_REGION_SPAN == 200
    assert MAX_REGION_VOLUME == 125_000
    assert MAX_REGION_RETURNED_BLOCKS == 2000
    assert MAX_SLICE_GRID_DIM == 256


def test_query_region_world_local_and_normalization(synthetic_catalog: Catalog) -> None:
    # Sub-construct mounted at world (10, 2, 0), rotated +90 deg around +Y
    # For q = (0, sin(45), 0, cos(45)), local +Z (0, 0, 2) rotates to world (+2, 0, 0) -> world (12, 2, 0)
    s45 = math.sqrt(0.5)
    sc = _subconstruct(
        [(9, (0, 0, 2)), (2, (0, 0, 0))],
        local_pos=(10.0, 2.0, 0.0),
        local_rot=(0.0, s45, 0.0, s45),
        name="Main Turret",
    )
    bp = _make_bp(
        [
            (2, (0, 0, 0)),
            (3, (1, 0, 0)),
            (6, (0, 1, 0)),
            (11, (0, 0, 1)),
        ],
        synthetic_catalog,
        scs=[sc],
        name="Corvette",
    )

    # Swapped min/max normalization + world space across root hull
    res = query_region(bp, min_pos=(1, 1, 1), max_pos=(0, 0, 0), space="world")
    assert res["blueprint_id"] == bp.blueprint_id
    assert res["name"] == "Corvette"
    assert res["space"] == "world"
    assert res["construct_index"] is None
    assert res["bounds"] == {"min": [0, 0, 0], "max": [1, 1, 1]}
    assert res["total_matched"] == 4
    assert res["returned_count"] == 4
    assert res["truncated"] is False
    assert res["summary"]["total_cost"] == pytest.approx(71.0)
    assert res["summary"]["total_weight"] == pytest.approx(39.1)
    assert res["summary"]["total_volume_voxels"] == 4

    # Deterministic sort order: (construct_index, world_y, world_z, world_x, block_index)
    coords = [(b["local_position"][1], b["local_position"][2], b["local_position"][0]) for b in res["blocks"]]
    assert coords == [(0, 0, 0), (0, 0, 1), (0, 1, 0), (1, 0, 0)]
    sample = res["blocks"][0]
    for key in (
        "construct_index", "construct_name", "block_index", "guid", "display_name",
        "category", "material_group", "local_position", "world_center",
        "rotation_index", "color_index", "extents", "armour_class", "health", "cost", "roles",
    ):
        assert key in sample

    # World-space query finds rotated sub-construct weapon at world (12, 2, 0)
    turret_world = query_region(bp, min_pos=(12, 2, 0), max_pos=(12, 2, 0), space="world")
    assert turret_world["total_matched"] == 1
    assert turret_world["blocks"][0]["construct_index"] == 1
    assert turret_world["blocks"][0]["display_name"] == "Advanced Firing Piece"
    assert turret_world["blocks"][0]["local_position"] == [0, 0, 2]

    # Local-space query on sub-construct 1 finds weapon at local (0, 0, 2)
    turret_local = query_region(bp, min_pos=(0, 0, 2), max_pos=(0, 0, 2), construct_index=1, space="local")
    assert turret_local["space"] == "local"
    assert turret_local["construct_index"] == 1
    assert turret_local["total_matched"] == 1
    assert turret_local["blocks"][0]["display_name"] == "Advanced Firing Piece"


def test_query_region_multivoxel_intersection(synthetic_catalog: Catalog) -> None:
    # 4m metal beam anchored at (0, 0, 0) with BLR=0 occupies (0,0,0)..(0,0,3).
    # Another 4m metal beam anchored at (5, 0, 0) with BLR=1 (forward=+X) occupies (5,0,0)..(8,0,0).
    bp = _make_bp(
        [
            (5, (0, 0, 0), 0),
            (5, (5, 0, 0), 1),
        ],
        synthetic_catalog,
    )

    # Box at (0, 0, 3) does not contain anchor (0, 0, 0), but intersects tail voxel!
    hit_tail = query_region(bp, min_pos=(0, 0, 3), max_pos=(0, 0, 3))
    assert hit_tail["total_matched"] == 1
    assert hit_tail["blocks"][0]["local_position"] == [0, 0, 0]
    assert hit_tail["blocks"][0]["extents"] == [1.0, 1.0, 4.0]
    assert hit_tail["summary"]["total_volume_voxels"] == 4

    # Box at (8, 0, 0) intersects rotated second beam's far end
    hit_rot = query_region(bp, min_pos=(8, 0, 0), max_pos=(8, 0, 0))
    assert hit_rot["total_matched"] == 1
    assert hit_rot["blocks"][0]["local_position"] == [5, 0, 0]

    # Box at (5, 0, 3) misses rotated beam (which points along +X, not +Z)
    miss = query_region(bp, min_pos=(5, 0, 3), max_pos=(5, 0, 3))
    assert miss["total_matched"] == 0


def test_query_region_filters_and_truncation(synthetic_catalog: Catalog) -> None:
    bp = _make_bp(
        [
            (1, (0, 0, 0)),  # Wood, Structural, armor
            (2, (1, 0, 0)),  # Metal, Structural, armor
            (3, (2, 0, 0)),  # Heavy Armour, Structural, armor
            (6, (3, 0, 0)),  # AI Mainframe, Core_AI / AI, heart
            (7, (4, 0, 0)),  # Ammo Box, Core_Resource / Resource, volatile
            (8, (5, 0, 0)),  # Engine, Core_FuelEngine, engine
            (9, (6, 0, 0)),  # APS weapon, Core_APS, weapon
            (11, (7, 0, 0)), # Mimic, Core_Decorations, decoration
        ],
        synthetic_catalog,
    )

    # include_decorations=False excludes Mimic
    no_deco = query_region(bp, min_pos=(0, 0, 0), max_pos=(7, 0, 0), include_decorations=False)
    assert no_deco["total_matched"] == 7
    assert all(b["display_name"] != "Mimic" for b in no_deco["blocks"])

    # Category filter (by raw category and by label, case-insensitive)
    by_cat_id = query_region(bp, min_pos=(0, 0, 0), max_pos=(7, 0, 0), category="core_structural")
    assert by_cat_id["total_matched"] == 3
    by_cat_lbl = query_region(bp, min_pos=(0, 0, 0), max_pos=(7, 0, 0), category="structural")
    assert by_cat_lbl["total_matched"] == 3

    # Material filter (case-insensitive)
    by_mat = query_region(bp, min_pos=(0, 0, 0), max_pos=(7, 0, 0), material="heavy armour")
    assert by_mat["total_matched"] == 1
    assert by_mat["blocks"][0]["display_name"] == "Heavy Armour Block"

    # Role filter (case-insensitive)
    by_role = query_region(bp, min_pos=(0, 0, 0), max_pos=(7, 0, 0), role="HEART")
    assert by_role["total_matched"] == 1
    assert by_role["blocks"][0]["display_name"] == "AI Mainframe"

    # Truncation keeps full summary over all matched blocks
    trunc = query_region(bp, min_pos=(0, 0, 0), max_pos=(7, 0, 0), limit=2)
    assert trunc["total_matched"] == 8
    assert trunc["returned_count"] == 2
    assert trunc["truncated"] is True
    assert trunc["summary"]["total_cost"] == pytest.approx(1.0 + 5.0 + 25.0 + 40.0 + 12.0 + 30.0 + 60.0 + 1.0)
    assert [b["local_position"][0] for b in trunc["blocks"]] == [0, 1]

    # Limit clamped to >= 1
    clamped = query_region(bp, min_pos=(0, 0, 0), max_pos=(7, 0, 0), limit=0)
    assert clamped["returned_count"] == 1
    assert clamped["truncated"] is True


def test_query_region_error_guards(synthetic_catalog: Catalog) -> None:
    bp = _make_bp([(2, (0, 0, 0))], synthetic_catalog)

    with pytest.raises(ValueError, match="local"):
        query_region(bp, min_pos=(0, 0, 0), max_pos=(1, 1, 1), space="local")

    with pytest.raises(ValueError, match="space"):
        query_region(bp, min_pos=(0, 0, 0), max_pos=(1, 1, 1), space="camera")

    with pytest.raises(IndexError):
        query_region(bp, min_pos=(0, 0, 0), max_pos=(1, 1, 1), construct_index=5)

    with pytest.raises(IndexError):
        query_region(bp, min_pos=(0, 0, 0), max_pos=(1, 1, 1), construct_index=-1)

    # Span cap (> 200)
    with pytest.raises(ValueError, match="MAX_REGION_SPAN"):
        query_region(bp, min_pos=(0, 0, 0), max_pos=(200, 0, 0))  # span 201

    # Volume cap (> 125_000 while each span <= 200: 51*51*51 = 132_651)
    with pytest.raises(ValueError, match="MAX_REGION_VOLUME"):
        query_region(bp, min_pos=(0, 0, 0), max_pos=(50, 50, 50))

    # Reject booleans and NaN/Inf
    with pytest.raises(ValueError):
        query_region(bp, min_pos=(True, 0, 0), max_pos=(1, 1, 1))  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        query_region(bp, min_pos=(float("nan"), 0, 0), max_pos=(1, 1, 1))  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        query_region(bp, min_pos=(0, 0, 0), max_pos=(float("inf"), 1, 1))  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        query_region(bp, min_pos=(0, 0, 0), max_pos=(1, 1, 1), limit=True)  # type: ignore[arg-type]


def test_query_slice_axes_and_orientation(synthetic_catalog: Catalog) -> None:
    # Asymmetric markers at unique coordinates to prove orientation on every axis:
    # Wood (W) at (-1, 0, -1), Metal (M) at (0, 0, 0), Heavy (H) at (+1, 0, +1), Alloy (A) at (0, +2, 0)
    bp = _make_bp(
        [
            (1, (-1, 0, -1)),
            (2, (0, 0, 0)),
            (3, (1, 0, 1)),
            (4, (0, 2, 0)),
        ],
        synthetic_catalog,
    )

    # Y slice at Y=0: u=X (-1..1), v=Z (top=+1 down to bottom=-1)
    sy = query_slice(bp, axis="y", coord=0, legend_mode="material")
    assert sy["axis"] == "y"
    assert sy["u_axis"] == "x"
    assert sy["v_axis"] == "z"
    assert sy["u_range"] == [-1, 1]
    assert sy["v_range"] == [-1, 1]
    assert sy["width"] == 3
    assert sy["height"] == 3
    assert sy["occupied_cells"] == 3
    assert [r["v"] for r in sy["rows"]] == [1, 0, -1]
    assert sy["rows"][0]["line"] == "..H"  # z=+1, x=+1 -> H
    assert sy["rows"][1]["line"] == ".M."  # z=0, x=0 -> M
    assert sy["rows"][2]["line"] == "W.."  # z=-1, x=-1 -> W
    assert sy["ascii_grid"] == "..H\n.M.\nW.."
    assert sy["legend"]["."] == "Air / Empty"
    assert sy["legend"]["M"] == "Metal"
    assert sy["legend"]["H"] == "Heavy Armour"
    assert sy["legend"]["W"] == "Wood"
    assert sy["counts"] == {"Heavy Armour": 1, "Metal": 1, "Wood": 1}

    # X slice at X=0: u=Z (0..0), v=Y (top=+2 down to bottom=0)
    sx = query_slice(bp, axis="x", coord=0, legend_mode="material")
    assert sx["u_axis"] == "z"
    assert sx["v_axis"] == "y"
    assert [r["v"] for r in sx["rows"]] == [2, 1, 0]
    assert sx["ascii_grid"] == "A\n.\nM"

    # Z slice at Z=0: u=X (0..0), v=Y (top=+2 down to bottom=0)
    sz = query_slice(bp, axis="z", coord=0, legend_mode="material")
    assert sz["u_axis"] == "x"
    assert sz["v_axis"] == "y"
    assert [r["v"] for r in sz["rows"]] == [2, 1, 0]
    assert sz["ascii_grid"] == "A\n.\nM"

    # Empty slice without crop -> 0x0
    empty = query_slice(bp, axis="y", coord=99)
    assert empty["width"] == 0
    assert empty["height"] == 0
    assert empty["rows"] == []
    assert empty["ascii_grid"] == ""
    assert empty["occupied_cells"] == 0

    # Empty slice WITH explicit crop -> air grid
    empty_crop = query_slice(bp, axis="y", coord=99, min_u=0, max_u=2, min_v=0, max_v=1)
    assert empty_crop["width"] == 3
    assert empty_crop["height"] == 2
    assert empty_crop["occupied_cells"] == 0
    assert empty_crop["ascii_grid"] == "...\n..."


def test_query_slice_crop_window_and_cap_enforcement(synthetic_catalog: Catalog) -> None:
    # Span of 301m along X (exceeds MAX_SLICE_GRID_DIM = 256)
    bp = _make_bp([(2, (-150, 0, 0)), (3, (0, 0, 0)), (2, (150, 0, 0))], synthetic_catalog)

    with pytest.raises(ValueError, match="MAX_SLICE_GRID_DIM"):
        query_slice(bp, axis="y", coord=0)

    # Explicit crop > 256 also rejected
    with pytest.raises(ValueError, match="MAX_SLICE_GRID_DIM"):
        query_slice(bp, axis="y", coord=0, min_u=0, max_u=260, min_v=0, max_v=10)

    # Narrow crop window succeeds cleanly!
    cropped = query_slice(bp, axis="y", coord=0, min_u=-2, max_u=2, min_v=-1, max_v=1)
    assert cropped["width"] == 5
    assert cropped["height"] == 3
    assert cropped["occupied_cells"] == 1
    assert cropped["rows"][1]["line"] == "..H.."


def test_query_slice_armour_category_role_and_deco_priority(synthetic_catalog: Catalog) -> None:
    # Place one block of each AC band & role along X at Y=0, Z=0
    bp = _make_bp(
        [
            (6, (0, 0, 0)),   # AI Mainframe: AC 0, Heart (@), Core_AI
            (1, (1, 0, 0)),   # Wood: AC 8, Armor (#), Core_Structural
            (7, (2, 0, 0)),   # Ammo: AC 10, Volatile (!), Core_Resource
            (8, (3, 0, 0)),   # Engine: AC 15, Engine (E), Core_FuelEngine
            (9, (4, 0, 0)),   # Weapon: AC 20, Weapon (W), Core_APS
            (4, (5, 0, 0)),   # Alloy: AC 35, Armor (#), Core_Structural
            (2, (6, 0, 0)),   # Metal: AC 40, Armor (#), Core_Structural
            (3, (7, 0, 0)),   # Heavy Armour: AC 60, Armor (#), Core_Structural
            (12, (8, 0, 0)),  # Ultra Armour: AC 72, Armor (#), Core_Structural
            (11, (9, 0, 0)),  # Mimic: decoration at (9,0,0)
            (11, (6, 0, 0)),  # Mimic overlapping Metal at (6,0,0) -> non-deco must win
            # Overlapping Heart + Weapon at (0, 0, 1) -> Heart (@) beats Weapon (W)
            (9, (0, 0, 1)),
            (6, (0, 0, 1)),
        ],
        synthetic_catalog,
    )

    # Armour mode (exclude decorations by default)
    s_ac = query_slice(bp, axis="y", coord=0, legend_mode="armour", min_u=0, max_u=9, min_v=0, max_v=0)
    assert s_ac["rows"][0]["line"] == "012223456."

    # Armour mode with include_decorations=True: Mimic appears at x=9 ('0'), Metal still wins at x=6 ('4')
    s_ac_deco = query_slice(
        bp, axis="y", coord=0, legend_mode="armour", min_u=0, max_u=9, min_v=0, max_v=0, include_decorations=True
    )
    assert s_ac_deco["rows"][0]["line"] == "0122234560"

    # Category mode
    s_cat = query_slice(bp, axis="y", coord=0, legend_mode="category", min_u=0, max_u=8, min_v=0, max_v=0)
    assert s_cat["rows"][0]["line"] == "@S$EASSSS"
    assert s_cat["legend"]["S"] == "Structural"
    assert s_cat["legend"]["@"] == "AI"

    # Role mode including shared-cell priority at (0, 0, 1)
    s_role = query_slice(bp, axis="y", coord=0, legend_mode="role", min_u=0, max_u=8, min_v=0, max_v=1)
    assert s_role["rows"][0]["line"] == "@........"  # z=1: Heart beats Weapon
    assert s_role["rows"][1]["line"] == "@#!EW####"  # z=0: Heart, Armor, Volatile, Engine, Weapon, Armor*4


def test_query_slice_diff_mode_includes_removed_added_modified_unchanged(synthetic_catalog: Catalog) -> None:
    # Base A: unchanged Metal at (0,0,0), modified Wood->Heavy at (1,0,0), removed Metal at (2,0,0)
    base_bp = _make_bp([(2, (0, 0, 0)), (1, (1, 0, 0)), (2, (2, 0, 0))], synthetic_catalog, name="Base")
    # Target B: unchanged Metal at (0,0,0), modified Heavy at (1,0,0), added Alloy at (3,0,0)
    target_bp = _make_bp([(2, (0, 0, 0)), (3, (1, 0, 0)), (4, (3, 0, 0))], synthetic_catalog, name="Target")

    loaded_diff = diff_blueprints(base_bp, target_bp, synthetic_catalog, align_origin=False)
    s_diff = query_slice(target_bp, axis="y", coord=0, legend_mode="diff", loaded_diff=loaded_diff)

    assert s_diff["u_range"] == [0, 3]
    assert s_diff["v_range"] == [0, 0]
    assert s_diff["ascii_grid"] == "=~-+"
    assert s_diff["legend"]["="] == "Unchanged"
    assert s_diff["legend"]["~"] == "Modified"
    assert s_diff["legend"]["-"] == "Removed"
    assert s_diff["legend"]["+"] == "Added"
    assert s_diff["counts"] == {"Added": 1, "Modified": 1, "Removed": 1, "Unchanged": 1}

    # Missing loaded_diff raises ValueError
    with pytest.raises(ValueError, match="loaded_diff"):
        query_slice(target_bp, axis="y", coord=0, legend_mode="diff")


def test_query_slice_lint_mode_and_severity_priority(synthetic_catalog: Catalog) -> None:
    # Build a small ship where:
    # - Heart at (0,0,0) is exposed -> Critical (X)
    # - Ammo at (1,0,0) is adjacent to heart -> Critical (X)
    # - Metal at (2,0,0) is healthy -> Healthy (o)
    # - Engine at (3,0,0) is exposed when weapons/engines audited -> Warning (!)
    # - Overlapping healthy Metal + Critical Heart at (0,0,0) via subconstruct -> Critical (X) wins
    sc_overlap = _subconstruct([(2, (0, 0, 0))], local_pos=(0.0, 0.0, 0.0), name="Overlap")
    bp = _make_bp(
        [
            (6, (0, 0, 0)),  # Heart -> Critical (3)
            (2, (1, 0, 0)),  # Metal -> Healthy (0)
            (8, (2, 0, 0)),  # Exposed Engine -> Warning (2) when armor_targets includes engines
        ],
        synthetic_catalog,
        scs=[sc_overlap],
    )
    loaded_lint = lint_blueprint(
        bp,
        synthetic_catalog,
        LintOptions(
            armor_targets=("heart", "volatile", "engines"),
            enable_structural_rules=False,
        ),
    )

    # Also test Info severity (1) explicitly via synthetic lint_severities patch on a copy
    s_lint = query_slice(bp, axis="y", coord=0, legend_mode="lint", loaded_lint=loaded_lint)
    assert s_lint["u_range"] == [0, 2]
    assert s_lint["ascii_grid"] == "Xo!"
    assert s_lint["legend"]["X"] == "Critical"
    assert s_lint["legend"]["o"] == "Healthy"
    assert s_lint["legend"]["!"] == "Warning"

    # Verify Info ('i') mapping as well
    loaded_lint.scene["instances"]["lint_severities"][1] = 1
    s_lint_info = query_slice(bp, axis="y", coord=0, legend_mode="lint", loaded_lint=loaded_lint)
    assert s_lint_info["ascii_grid"] == "Xi!"
    assert s_lint_info["legend"]["i"] == "Info"

    # Missing loaded_lint raises ValueError
    with pytest.raises(ValueError, match="loaded_lint"):
        query_slice(bp, axis="y", coord=0, legend_mode="lint")


def test_query_slice_error_guards_and_list_block_record_path(synthetic_catalog: Catalog) -> None:
    bp = _make_bp([(2, (0, 0, 0)), (3, (1, 0, 0))], synthetic_catalog)

    with pytest.raises(ValueError, match="axis"):
        query_slice(bp, axis="w")
    with pytest.raises(ValueError, match="legend_mode"):
        query_slice(bp, legend_mode="rainbow")
    with pytest.raises(IndexError):
        query_slice(bp, construct_index=2)
    with pytest.raises(ValueError):
        query_slice(bp, coord=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        query_slice(bp, coord=float("nan"))  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        query_slice(bp, min_u=False)  # type: ignore[arg-type]

    # Exercise plain list[BlockRecord] fallback path (non-ConstructBlockList)
    plain_bp = LoadedBlueprint(
        blueprint_id=bp.blueprint_id,
        scene=bp.scene,
        construct_blocks=[list(bp.construct_blocks[0])],
        construct_world_transforms=list(bp.construct_world_transforms),
    )
    reg = query_region(plain_bp, min_pos=(0, 0, 0), max_pos=(1, 0, 0))
    assert reg["total_matched"] == 2
    sl = query_slice(plain_bp, axis="y", coord=0, legend_mode="material")
    assert sl["ascii_grid"] == "MH"


def test_query_slice_multivoxel_subconstruct_and_aligned_diff(synthetic_catalog: Catalog) -> None:
    # 4m beam anchored at (0, 0, 0) with BLR=8 (forward=+Y) occupies (0,0,0)..(0,3,0)
    # Plus rotated sub-construct mounted at (4, 2, 0) rotated +90 deg around +Y with a weapon at local (0, 0, 1) -> world (5, 2, 0)
    s45 = math.sqrt(0.5)
    sc = _subconstruct(
        [(9, (0, 0, 1))],
        local_pos=(4.0, 2.0, 0.0),
        local_rot=(0.0, s45, 0.0, s45),
        name="Top Turret",
    )
    bp = _make_bp([(5, (0, 0, 0), 8)], synthetic_catalog, scs=[sc], name="BeamAndTurret")

    # Y=2 slice sees both the vertical beam at (0, 2, 0) and rotated turret weapon at (5, 2, 0)
    sl_all = query_slice(bp, axis="y", coord=2, legend_mode="role")
    assert sl_all["u_range"] == [0, 5]
    assert sl_all["v_range"] == [0, 0]
    assert sl_all["ascii_grid"] == "#....W"

    # Filtering to construct_index=1 shows only the turret weapon at world (5, 2, 0)
    sl_turret = query_slice(bp, axis="y", coord=2, construct_index=1, legend_mode="role")
    assert sl_turret["u_range"] == [5, 5]
    assert sl_turret["ascii_grid"] == "W"

    # Origin-aligned diff: Base A shifted by (-10, 0, 0) relative to Target B, with a removed block at Base (-8, 0, 0) -> aligned (2, 0, 0)
    base_shifted = _make_bp(
        [(6, (-10, 0, 0)), (2, (-9, 0, 0)), (3, (-8, 0, 0))],
        synthetic_catalog,
        name="BaseShifted",
    )
    target_shifted = _make_bp(
        [(6, (0, 0, 0)), (2, (1, 0, 0)), (4, (3, 0, 0))],
        synthetic_catalog,
        name="TargetShifted",
    )
    aligned_diff = diff_blueprints(base_shifted, target_shifted, synthetic_catalog, align_origin=True)
    assert aligned_diff.scene["alignment"]["applied_offset"] == [10, 0, 0]

    s_aligned = query_slice(target_shifted, axis="y", coord=0, legend_mode="diff", loaded_diff=aligned_diff)
    assert s_aligned["u_range"] == [0, 3]
    assert s_aligned["ascii_grid"] == "==-+"


def test_spatial_aabb_precheck_performance_large_hull(synthetic_catalog: Catalog) -> None:
    import time

    # Build a 10,000-block hull (100 x 10 x 10) and verify small region + slice queries stay fast
    blocks = [
        (2, (x, y, z))
        for x in range(100)
        for y in range(10)
        for z in range(10)
    ]
    bp = _make_bp(blocks, synthetic_catalog, name="LargeHull")

    t0 = time.perf_counter()
    reg = query_region(bp, min_pos=(50, 5, 5), max_pos=(52, 6, 6))
    sl = query_slice(bp, axis="y", coord=5, legend_mode="material")
    elapsed = time.perf_counter() - t0

    assert reg["total_matched"] == 12
    assert sl["width"] == 100
    assert sl["height"] == 10
    assert sl["occupied_cells"] == 1000
    assert elapsed < 1.0


def test_query_region_has_block_data_flag(synthetic_catalog: Catalog) -> None:
    import struct
    from ftd_cad.editor import BlueprintWorkspace
    from ftd_cad.serializer import encode_block_data_records

    body = struct.pack("<IH", 7, 7) + b"\x01\x00\x00\x00\x00\x00\x00" + struct.pack("<HB", 1, 4) + struct.pack("<f", 1.5)
    raw = {
        "FileModelVersion": {"Major": 1, "Minor": 0},
        "Name": "BD Flag Test",
        "Version": 1,
        "SavedTotalBlockCount": 2,
        "SavedMaterialCost": 0,
        "ContainedMaterialCost": 0,
        "ItemDictionary": {str(k): v for k, v in ITEM_IDS.items()},
        "Blueprint": {
            "GameVersion": "synthetic",
            "LocalPosition": "0,0,0",
            "LocalRotation": "0,0,0,1",
            "COL": [],
            "BLP": ["0,0,0", "1,0,0"],
            "BLR": [0, 0],
            "BlockIds": [2, 6],
            "BCI": [0, 0],
            "BlockData": encode_block_data_records({1: body}),
            "SCs": [],
        },
    }
    loaded = parse_blueprint_data(raw, synthetic_catalog, name="BD Flag Test")
    reg = query_region(loaded, min_pos=(0, 0, 0), max_pos=(1, 0, 0))
    by_idx = {b["block_index"]: b for b in reg["blocks"]}
    assert by_idx[0]["has_block_data"] is False
    assert by_idx[1]["has_block_data"] is True

    # Live workspace current_loaded also preserves has_block_data accurately after move_region
    ws = BlueprintWorkspace.from_loaded(loaded, synthetic_catalog)
    ws.apply_operation({
        "type": "move_region",
        "construct_index": 0,
        "min_pos": [1, 0, 0],
        "max_pos": [1, 0, 0],
        "offset": [2, 0, 0],
    })
    ws_reg = query_region(ws.current_loaded, min_pos=(0, 0, 0), max_pos=(3, 0, 0))
    ws_by_idx = {b["block_index"]: b for b in ws_reg["blocks"]}
    assert ws_by_idx[0]["has_block_data"] is False
    assert ws_by_idx[1]["has_block_data"] is True
