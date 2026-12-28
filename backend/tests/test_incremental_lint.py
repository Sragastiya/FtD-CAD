"""Comprehensive parity and incremental-behavior tests for `IncrementalWorkspaceLint`."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest

from ftd_cad.catalog import Catalog, load_or_build_catalog
from ftd_cad.config import Settings
from ftd_cad.editor import BlueprintWorkspace, _BlockMutState, _WorkspaceBlock
from ftd_cad.incremental_lint import BlockSnap, IncrementalWorkspaceLint
from ftd_cad.linter import LintOptions, LoadedLint, lint_blueprint
from ftd_cad.spatial import _build_lint_severity_lookup

MESH_CUBE = "0351e648-f409-430d-b45f-ec58f7b1623f"
WOOD = "aaaaaaaa-1111-4111-8111-111111111111"
METAL = "bbbbbbbb-2222-4222-8222-222222222222"
HEAVY_ARMOUR = "bbbbbbbb-2222-4222-8222-999999999999"
HEART = "cccccccc-3333-4333-8333-333333333333"
AMMO = "dddddddd-4444-4444-8444-444444444444"
AMMO_EMPTY = "dddddddd-4444-4444-8444-000000000000"
APS_CLIP = "dddddddd-4444-4444-8444-777777777777"
APS_CLIP_4M = "dddddddd-4444-4444-8444-444444444404"
ENGINE = "eeeeeeee-5555-4555-8555-555555555555"
FUEL_TANK = "dddddddd-4444-4444-8444-000000000006"
WEAPON = "ffffffff-6666-4666-8666-666666666666"
TURRET_MOUNT = "11111111-7777-4777-8777-777777777777"
MIMIC = "22222222-8888-4888-8888-888888888888"

ITEM_IDS: dict[int, str] = {
    1: WOOD,
    2: METAL,
    3: HEART,
    4: AMMO,
    5: ENGINE,
    6: WEAPON,
    7: HEAVY_ARMOUR,
    8: AMMO_EMPTY,
    9: APS_CLIP,
    10: TURRET_MOUNT,
    11: MIMIC,
    12: APS_CLIP_4M,
    13: FUEL_TANK,
}


def _item(
    guid: str,
    name: str,
    *,
    ac: float,
    cost: float = 5.0,
    weight: float = 10.0,
    class_name: str = "",
    structural: bool = False,
    mesh_guid: str | None = None,
    attach: dict[str, bool] | None = None,
    size_pos: tuple[int, int, int] = (0, 0, 0),
    size_neg: tuple[int, int, int] = (0, 0, 0),
) -> dict[str, Any]:
    sx = size_neg[0] + size_pos[0] + 1
    sy = size_neg[1] + size_pos[1] + 1
    sz = size_neg[2] + size_pos[2] + 1
    out: dict[str, Any] = {
        "ComponentId": {"Guid": guid, "Name": name},
        "DisplayName": name,
        "Code": {"ClassName": class_name},
        "Cost": {"Material": cost},
        "Weight": weight,
        "Health": 200,
        "ArmourClass": ac,
        "LowLevelOfDetailColor": "0.35,0.45,0.55,1",
        "SizeInfo": {
            "SizePos": {"x": size_pos[0], "y": size_pos[1], "z": size_pos[2]},
            "SizeNeg": {"x": size_neg[0], "y": size_neg[1], "z": size_neg[2]},
            "VolumeFactor": sx * sy * sz,
            "ArrayPositionsUsed": sx * sy * sz,
            "LocalCenter": "0,0,0",
        },
        "AttachDirections": attach
        or {
            "Up": True,
            "Down": True,
            "Left": True,
            "Right": True,
            "Forwards": True,
            "Back": True,
        },
        "ExtraSettings": {
            "StructuralComponent": structural,
            "ExplosionOnDeath": 0,
            "Flammability": 0,
        },
    }
    if mesh_guid:
        out["MeshReference"] = {
            "IsValidReference": True,
            "Reference": {"Guid": mesh_guid, "Name": mesh_guid},
        }
    return out


def _blueprint(
    blocks: list[tuple[int, tuple[int, int, int]]],
    *,
    scs: list[dict[str, Any]] | None = None,
    name: str = "Incremental Lint Craft",
) -> dict[str, Any]:
    return {
        "FileModelVersion": {"Major": 1, "Minor": 0},
        "Name": name,
        "Version": 1,
        "SavedTotalBlockCount": len(blocks) + sum(len(sc.get("BlockIds") or []) for sc in (scs or [])),
        "SavedMaterialCost": 0.0,
        "ContainedMaterialCost": 0.0,
        "ItemDictionary": {str(k): v for k, v in ITEM_IDS.items()},
        "Blueprint": {
            "GameVersion": "synthetic-inc",
            "LocalPosition": "0,0,0",
            "LocalRotation": "0,0,0,1",
            "COL": ["0,0,0,0", "1,0,0,1", "0,1,0,1", "0,0,1,1"] + ["0.5,0.5,0.5,1"] * 28,
            "BLP": [f"{p[0]},{p[1]},{p[2]}" for _, p in blocks],
            "BLR": [0] * len(blocks),
            "BlockIds": [bid for bid, _ in blocks],
            "BCI": [0] * len(blocks),
            "BlockCount": len(blocks),
            "TotalBlockCount": len(blocks),
            "SCs": scs or [],
        },
    }


def _subconstruct(
    blocks: list[tuple[int, tuple[int, int, int]]],
    *,
    local_pos: tuple[float, float, float] = (0.0, 2.0, 0.0),
    local_rot: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 1.0),
    item_number: int = 10,
    name: str = "Turret Sub-Construct",
) -> dict[str, Any]:
    return {
        "blueprintName": name,
        "ItemNumber": item_number,
        "PersistentSubObjectIndex": 1,
        "LocalPosition": f"{local_pos[0]},{local_pos[1]},{local_pos[2]}",
        "LocalRotation": f"{local_rot[0]},{local_rot[1]},{local_rot[2]},{local_rot[3]}",
        "BLP": [f"{p[0]},{p[1]},{p[2]}" for _, p in blocks],
        "BLR": [0] * len(blocks),
        "BlockIds": [bid for bid, _ in blocks],
        "BCI": [0] * len(blocks),
        "SCs": [],
    }


@pytest.fixture
def synth_catalog(tmp_path: Path) -> Catalog:
    game = tmp_path / "game"
    mods = game / "From_The_Depths_Data" / "StreamingAssets" / "Mods"
    catalog_specs = [
        ("Core_Structural", "Wood.item", _item(WOOD, "Wood Block", ac=8, cost=1, class_name="WoodBlock", structural=True, mesh_guid=MESH_CUBE)),
        ("Core_Structural", "Metal.item", _item(METAL, "Metal Block", ac=40, cost=5, class_name="Block", structural=True, mesh_guid=MESH_CUBE)),
        ("Core_Structural", "HA.item", _item(HEAVY_ARMOUR, "Heavy Armour", ac=60, cost=25, class_name="", structural=True, mesh_guid=MESH_CUBE)),
        ("Core_AI", "AIMainframe.item", _item(HEART, "AI Mainframe", ac=20, cost=100, class_name="AIMainframe")),
        ("Core_Resource", "AmmoBarrel.item", _item(AMMO, "Ammo Barrel", ac=1, cost=20, class_name="AmmoBarrel")),
        ("Core_Resource", "AmmoBarrelEmpty.item", _item(AMMO_EMPTY, "Ammo Barrel (empty)", ac=1, cost=20, class_name="AmmoBarrel")),
        ("Core_APS", "AmmoClip.item", _item(APS_CLIP, "Ammo Clip (1m shells)", ac=4, cost=15, class_name="AdvCannonAmmoClip")),
        (
            "Core_APS",
            "AmmoClip4m.item",
            _item(APS_CLIP_4M, "Ammo Clip (4m shells)", ac=4, cost=40, class_name="AdvCannonAmmoClip", size_pos=(0, 3, 0)),
        ),
        ("Core_FuelEngine", "FuelGen.item", _item(ENGINE, "Fuel Engine Generator", ac=10, cost=50, class_name="EngineModelBlock")),
        ("Core_Resource", "FuelTank.item", _item(FUEL_TANK, "Fuel Storage Box", ac=5, cost=10, class_name="FuelTank")),
        ("Core_APS", "FiringPiece.item", _item(WEAPON, "Adv. Firing piece", ac=15, cost=80, class_name="AdvCannonFiringPiece")),
        ("Core_Constructs", "Turret.item", _item(TURRET_MOUNT, "Block Turret One Axis", ac=15, cost=60, class_name="Turret360Precision")),
        ("Core_Decorations", "Mimic.item", _item(MIMIC, "Mimic", ac=4, cost=1, class_name="Mimic")),
    ]
    for mod_name, fname, payload in catalog_specs:
        items_dir = mods / mod_name / "Items"
        items_dir.mkdir(parents=True, exist_ok=True)
        (items_dir / fname).write_text(json.dumps(payload), encoding="utf-8")

    settings = Settings(
        game_dir=game,
        blueprint_dirs=(tmp_path,),
        catalog_cache_path=tmp_path / "catalog.json",
        frontend_dist_dir=tmp_path / "dist",
    )
    return load_or_build_catalog(settings)


def _snap_blk(blk: _WorkspaceBlock) -> BlockSnap:
    return (
        blk.block_index,
        blk.block_id,
        blk.guid,
        blk.position,
        blk.rotation_index,
        blk.color_index,
        blk.orig_index,
    )


def _snap_mut(slot_idx: int, st: _BlockMutState, orig_index: int | None) -> BlockSnap:
    return (
        slot_idx,
        st.block_id,
        st.guid,
        st.position,
        st.rotation_index,
        st.color_index,
        orig_index,
    )


def _notify_from_delta(
    ws: BlueprintWorkspace,
    inc: IncrementalWorkspaceLint,
    delta: Any,
    *,
    reverse: bool,
) -> None:
    if delta.construct_index is None:
        inc.on_workspace_change(None, [], [], [], name_changed=True)
        return
    cs = ws._constructs[delta.construct_index]
    removed_blocks = delta.added if reverse else delta.removed
    added_blocks = delta.removed if reverse else delta.added
    removed = [(b.block_index, _snap_blk(b)) for b in removed_blocks]
    added = [(b.block_index, _snap_blk(b)) for b in added_blocks]
    mutated: list[tuple[int, BlockSnap, BlockSnap]] = []
    for slot_idx, before, after in delta.mutated:
        live = cs.slots[slot_idx]
        orig_idx = live.orig_index if live is not None else None
        old_s, new_s = (after, before) if reverse else (before, after)
        mutated.append((slot_idx, _snap_mut(slot_idx, old_s, orig_idx), _snap_mut(slot_idx, new_s, orig_idx)))
    inc.on_workspace_change(
        delta.construct_index,
        removed,
        added,
        mutated,
        name_changed=False,
    )


def _apply_op(ws: BlueprintWorkspace, inc: IncrementalWorkspaceLint, op: dict[str, Any]) -> dict[str, Any]:
    prev_rev = ws.revision
    res = ws.apply_operation(op)
    if ws.revision != prev_rev:
        _notify_from_delta(ws, inc, ws.undo_stack[-1], reverse=False)
    return res


def _undo(ws: BlueprintWorkspace, inc: IncrementalWorkspaceLint) -> dict[str, Any]:
    prev_rev = ws.revision
    res = ws.undo()
    if ws.revision != prev_rev:
        _notify_from_delta(ws, inc, ws.redo_stack[-1], reverse=True)
    return res


def _redo(ws: BlueprintWorkspace, inc: IncrementalWorkspaceLint) -> dict[str, Any]:
    prev_rev = ws.revision
    res = ws.redo()
    if ws.revision != prev_rev:
        _notify_from_delta(ws, inc, ws.undo_stack[-1], reverse=False)
    return res


def _assert_float_list_close(a: list[float], b: list[float], tol: float = 1e-6) -> None:
    assert len(a) == len(b)
    for x, y in zip(a, b):
        assert math.isclose(x, y, abs_tol=tol, rel_tol=tol), f"{x} != {y}"


def _assert_parity(
    ws: BlueprintWorkspace,
    inc_lint: LoadedLint,
    opts: LintOptions | None = None,
    *,
    check_no_materialize: bool = True,
) -> LoadedLint:
    """Assert 100% parity between `inc_lint` and full `lint_blueprint(ws.current_loaded, ...)`."""
    if check_no_materialize:
        assert ws._materialized_raw is None, "IncrementalWorkspaceLint must not materialize raw JSON"
        assert ws._loaded_cache is None, "IncrementalWorkspaceLint must not trigger parse_blueprint_data"

    # Exercise get_block & get_armor_profile BEFORE oracle materializes raw!
    count = inc_lint.scene["instances"]["count"]
    inc_blocks = [inc_lint.get_block(i) for i in range(count)]
    inc_profiles = [inc_lint.get_armor_profile(i) for i in range(count)]
    assert inc_lint.get_block(-1) is None
    assert inc_lint.get_block(count) is None
    assert inc_lint.get_armor_profile(-1) is None
    assert inc_lint.get_armor_profile(count) is None

    if check_no_materialize:
        assert ws._materialized_raw is None, "get_block / get_armor_profile must not materialize raw JSON"

    ref_lint = lint_blueprint(ws.current_loaded, ws.catalog, opts)

    assert isinstance(inc_lint, LoadedLint)
    assert inc_lint.lint_id == ref_lint.lint_id
    assert inc_lint.scene["lint_id"] == ref_lint.scene["lint_id"]
    assert inc_lint.scene["blueprint_id"] == ref_lint.scene["blueprint_id"]
    assert inc_lint.scene["name"] == ref_lint.scene["name"]
    assert inc_lint.scene["source_path"] == ref_lint.scene["source_path"]
    assert inc_lint.scene["game_version"] == ref_lint.scene["game_version"]
    assert inc_lint.scene["options"] == ref_lint.scene["options"]
    assert inc_lint.scene["summary"] == ref_lint.scene["summary"]
    assert inc_lint.scene["constructs"] == ref_lint.scene["constructs"]
    assert inc_lint.scene["findings"] == ref_lint.scene["findings"]

    inc_inst = inc_lint.scene["instances"]
    ref_inst = ref_lint.scene["instances"]
    assert set(inc_inst.keys()) == set(ref_inst.keys())
    assert inc_inst["count"] == ref_inst["count"]
    assert inc_inst["lint_severities"] == ref_inst["lint_severities"]
    assert inc_inst["lint_colors"] == ref_inst["lint_colors"]
    assert inc_inst["construct_indices"] == ref_inst["construct_indices"]
    assert inc_inst["block_indices"] == ref_inst["block_indices"]
    assert inc_inst["occluded_flags"] == ref_inst["occluded_flags"]
    assert inc_inst["mesh_palette"] == ref_inst["mesh_palette"]
    assert inc_inst["mesh_indices"] == ref_inst["mesh_indices"]

    for float_key in (
        "centers",
        "anchors",
        "extents",
        "quaternions",
        "paint_colors",
        "lod_colors",
        "category_colors",
        "armour_colors",
    ):
        _assert_float_list_close(inc_inst[float_key], ref_inst[float_key])

    assert inc_lint.instance_to_cb == ref_lint.instance_to_cb
    assert inc_lint.lint_severities == ref_lint.lint_severities
    assert _build_lint_severity_lookup(inc_lint) == _build_lint_severity_lookup(ref_lint)

    for i in range(count):
        assert inc_blocks[i] == ref_lint.get_block(i), f"Block detail mismatch at instance {i}"
        assert inc_profiles[i] == ref_lint.get_armor_profile(i), f"Armor profile mismatch at instance {i}"

    return ref_lint


def _make_workspace(catalog: Catalog, raw: dict[str, Any], name: str = "Test Craft") -> BlueprintWorkspace:
    return BlueprintWorkspace(
        workspace_id="w_testinc",
        name=name,
        source_path=None,
        catalog=catalog,
        raw_data=raw,
    )


def test_initial_lint_and_repeat_cache_hit(synth_catalog: Catalog) -> None:
    raw = _blueprint([(3, (0, 0, 0)), (2, (1, 0, 0)), (2, (-1, 0, 0))])
    ws = _make_workspace(synth_catalog, raw)
    inc = IncrementalWorkspaceLint(ws)

    assert ws._materialized_raw is None
    opts = LintOptions()
    lint1 = inc.compute_lint(opts)
    assert inc.last_lint_stats["mode"] == "initial"
    assert inc.last_lint_stats["rays_recast"] == 1
    assert inc.last_lint_stats["structure_recomputed"] is True
    assert inc.last_lint_stats["revision"] == 0
    _assert_parity(ws, lint1, opts)

    # Repeat call at same (revision, options) hits O(1) cache.
    lint2 = inc.compute_lint(opts)
    assert lint2 is lint1
    assert inc.last_lint_stats["mode"] == "cached"
    assert inc.last_lint_stats["rays_recast"] == 0
    assert inc.last_lint_stats["volatility_rechecked"] == 0
    assert inc.last_lint_stats["structure_recomputed"] is False


def test_lane_selective_armor_ray_invalidation(synth_catalog: Catalog) -> None:
    # Two hearts on completely disjoint (x, y), (x, z), (y, z) lanes.
    raw = _blueprint([
        (3, (0, 0, 0)),      # Heart A
        (3, (10, 10, 10)),   # Heart B
    ])
    ws = _make_workspace(synth_catalog, raw)
    inc = IncrementalWorkspaceLint(ws)
    opts = LintOptions()

    l0 = inc.compute_lint(opts)
    assert inc.last_lint_stats["mode"] == "initial"
    assert inc.last_lint_stats["rays_recast"] == 2
    _assert_parity(ws, l0, opts)

    # Place armor block on Heart A's +X lane ONLY; Heart B shares NO lane with (1, 0, 0).
    _apply_op(ws, inc, {
        "type": "place_blocks",
        "construct_index": 0,
        "blocks": [{"guid": METAL, "position": [1, 0, 0], "rotation_index": 0, "color_index": 0}],
    })
    l1 = inc.compute_lint(opts)
    assert inc.last_lint_stats["mode"] == "incremental"
    assert inc.last_lint_stats["rays_recast"] == 1  # ONLY Heart A!
    assert inc.last_lint_stats["armor_voxels_patched"] == 1
    _assert_parity(ws, l1, opts)

    # Cover remaining 5 faces of Heart A with 1m Metal -> transitions ARMOR_EXPOSED -> ARMOR_THIN.
    _apply_op(ws, inc, {
        "type": "place_blocks",
        "construct_index": 0,
        "blocks": [
            {"guid": METAL, "position": [-1, 0, 0]},
            {"guid": METAL, "position": [0, 1, 0]},
            {"guid": METAL, "position": [0, -1, 0]},
            {"guid": METAL, "position": [0, 0, 1]},
            {"guid": METAL, "position": [0, 0, -1]},
        ],
    })
    l2 = inc.compute_lint(opts)
    assert inc.last_lint_stats["rays_recast"] == 1
    assert any(f["rule_id"] == "ARMOR_THIN" and f["local_position"] == [0, 0, 0] for f in l2.scene["findings"])
    _assert_parity(ws, l2, opts)

    # Add 2nd layer of Metal with 1m air gap on horizontal faces, direct on top -> Heart A becomes completely clean!
    _apply_op(ws, inc, {
        "type": "place_blocks",
        "construct_index": 0,
        "blocks": [
            {"guid": METAL, "position": [3, 0, 0]},
            {"guid": METAL, "position": [-3, 0, 0]},
            {"guid": METAL, "position": [0, 2, 0]},
            {"guid": METAL, "position": [0, 0, 3]},
            {"guid": METAL, "position": [0, 0, -3]},
        ],
    })
    l3 = inc.compute_lint(opts)
    assert inc.last_lint_stats["rays_recast"] == 1
    assert not any(f["local_position"] == [0, 0, 0] and f["rule_group"] == "armor" for f in l3.scene["findings"])
    _assert_parity(ws, l3, opts)

    # Delete the +X armor blocks at (1, 0, 0) and (3, 0, 0) -> Heart A re-exposed on +X only!
    _apply_op(ws, inc, {
        "type": "delete_region",
        "construct_index": 0,
        "min_pos": [1, 0, 0],
        "max_pos": [3, 0, 0],
    })
    l4 = inc.compute_lint(opts)
    assert inc.last_lint_stats["rays_recast"] == 1
    assert any(f["rule_id"] == "ARMOR_EXPOSED" and f["local_position"] == [0, 0, 0] for f in l4.scene["findings"])
    _assert_parity(ws, l4, opts)


def test_volatility_same_and_cross_construct_incremental(synth_catalog: Catalog) -> None:
    # Hull has heart at (0, 0, 0), engine at (5, 0, 0), distant ammo at (20, 20, 20).
    # Turret sub-construct at local_pos=(0, 2, 0) starts with 1 Metal block at (0, 0, 0) -> world (0, 2, 0).
    raw = _blueprint(
        [(3, (0, 0, 0)), (5, (5, 0, 0)), (4, (20, 20, 20))],
        scs=[_subconstruct([(2, (0, 0, 0))], local_pos=(0.0, 2.0, 0.0))],
    )
    ws = _make_workspace(synth_catalog, raw)
    inc = IncrementalWorkspaceLint(ws)

    opts_sur = LintOptions(include_surrounding_armor=True)
    opts_loc = LintOptions(include_surrounding_armor=False)

    l0 = inc.compute_lint(opts_sur)
    _assert_parity(ws, l0, opts_sur)

    # Place Ammo next to Hull Heart (1, 0, 0) -> triggers VOLATILE_NEXT_TO_HEART (same-construct).
    _apply_op(ws, inc, {
        "type": "place_blocks",
        "construct_index": 0,
        "blocks": [{"guid": AMMO, "position": [1, 0, 0]}],
    })
    l1 = inc.compute_lint(opts_sur)
    assert inc.last_lint_stats["volatility_rechecked"] == 1  # Distant ammo at (20,20,20) NOT rechecked!
    assert any(f["rule_id"] == "VOLATILE_NEXT_TO_HEART" for f in l1.scene["findings"])
    _assert_parity(ws, l1, opts_sur)

    # Place APS Clip next to Engine at (6, 0, 0) -> triggers VOLATILE_NEXT_TO_ENGINE (with APS caveat).
    _apply_op(ws, inc, {
        "type": "place_blocks",
        "construct_index": 0,
        "blocks": [{"guid": APS_CLIP, "position": [6, 0, 0]}],
    })
    l2 = inc.compute_lint(opts_sur)
    assert any(f["rule_id"] == "VOLATILE_NEXT_TO_ENGINE" for f in l2.scene["findings"])
    _assert_parity(ws, l2, opts_sur)

    # Place 4m APS Clip on Turret at local (0, -1, 0) -> world (0, 1, 0)..(0, 4, 0), 1m from Hull Heart (0, 0, 0)!
    # Sub-construct edit MUST NOT recompute main hull structure!
    _apply_op(ws, inc, {
        "type": "place_blocks",
        "construct_index": 1,
        "overwrite": True,
        "blocks": [{"guid": APS_CLIP_4M, "position": [0, -1, 0]}],
    })
    l3 = inc.compute_lint(opts_sur)
    assert inc.last_lint_stats["structure_recomputed"] is False
    assert any(
        f["rule_id"] == "VOLATILE_NEXT_TO_HEART" and f["construct_index"] == 1
        for f in l3.scene["findings"]
    )
    _assert_parity(ws, l3, opts_sur)

    # Toggle include_surrounding_armor=False -> cross-construct VOLATILE_NEXT_TO_HEART disappears!
    l3_loc = inc.compute_lint(opts_loc)
    assert not any(
        f["rule_id"] == "VOLATILE_NEXT_TO_HEART" and f["construct_index"] == 1
        for f in l3_loc.scene["findings"]
    )
    _assert_parity(ws, l3_loc, opts_loc, check_no_materialize=False)

    # Delete Hull Heart at (0, 0, 0) -> BOTH same-construct and cross-construct VOLATILE_NEXT_TO_HEART disappear!
    _apply_op(ws, inc, {
        "type": "delete_blocks",
        "construct_index": 0,
        "block_indices": [0],
    })
    l4 = inc.compute_lint(opts_sur)
    assert not any(f["rule_id"] == "VOLATILE_NEXT_TO_HEART" for f in l4.scene["findings"])
    _assert_parity(ws, l4, opts_sur)

    # Add FuelTank next to Ammo at (21, 20, 20) -> triggers VOLATILE_NEXT_TO_ENGINE on distant Ammo!
    _apply_op(ws, inc, {
        "type": "place_blocks",
        "construct_index": 0,
        "blocks": [{"guid": FUEL_TANK, "position": [21, 20, 20]}],
    })
    l5 = inc.compute_lint(opts_sur)
    assert any(
        f["rule_id"] == "VOLATILE_NEXT_TO_ENGINE" and f["local_position"] == [20, 20, 20]
        for f in l5.scene["findings"]
    )
    _assert_parity(ws, l5, opts_sur)


def test_paint_and_rename_fastpath(synth_catalog: Catalog) -> None:
    raw = _blueprint([
        (3, (0, 0, 0)),
        (2, (1, 0, 0)),
        (2, (-1, 0, 0)),
        (4, (5, 0, 0)),
    ])
    ws = _make_workspace(synth_catalog, raw, name="Original Name")
    inc = IncrementalWorkspaceLint(ws)
    opts = LintOptions()

    l0 = inc.compute_lint(opts)
    _assert_parity(ws, l0, opts)

    # Paint region -> paint_or_rename_fastpath with 0 raycasts, 0 volatility, 0 structure!
    _apply_op(ws, inc, {
        "type": "paint_region",
        "construct_index": 0,
        "min_pos": [-1, 0, 0],
        "max_pos": [1, 0, 0],
        "color_index": 2,
    })
    l1 = inc.compute_lint(opts)
    assert inc.last_lint_stats["mode"] == "paint_or_rename_fastpath"
    assert inc.last_lint_stats["rays_recast"] == 0
    assert inc.last_lint_stats["volatility_rechecked"] == 0
    assert inc.last_lint_stats["structure_recomputed"] is False
    assert inc.last_lint_stats["armor_voxels_patched"] == 0
    assert inc.last_lint_stats["graph_blocks_patched"] == 0
    assert l1.get_block(0)["block"]["color_index"] == 2
    _assert_parity(ws, l1, opts)

    # Rename -> paint_or_rename_fastpath with 0 raycasts and 0 structure!
    _apply_op(ws, inc, {"type": "rename", "name": "Renamed Destroyer"})
    l2 = inc.compute_lint(opts)
    assert inc.last_lint_stats["mode"] == "paint_or_rename_fastpath"
    assert inc.last_lint_stats["rays_recast"] == 0
    assert inc.last_lint_stats["structure_recomputed"] is False
    assert l2.scene["name"] == "Renamed Destroyer"
    _assert_parity(ws, l2, opts)

    # Both paint AND rename in sequence before compute_lint -> still fastpath!
    _apply_op(ws, inc, {
        "type": "paint_region",
        "construct_index": 0,
        "min_pos": [5, 0, 0],
        "max_pos": [5, 0, 0],
        "color_index": 3,
    })
    _apply_op(ws, inc, {"type": "rename", "name": "Renamed Cruiser"})
    l3 = inc.compute_lint(opts)
    assert inc.last_lint_stats["mode"] == "paint_or_rename_fastpath"
    assert inc.last_lint_stats["rays_recast"] == 0
    assert inc.last_lint_stats["structure_recomputed"] is False
    _assert_parity(ws, l3, opts)


def test_decoration_only_edits_skip_structure_and_armor(synth_catalog: Catalog) -> None:
    raw = _blueprint([
        (11, (0, 5, 0)),  # Existing Mimic at slot 0 (deleting it shifts dense indices!)
        (3, (0, 0, 0)),   # Heart
        (2, (1, 0, 0)),   # Metal bridge
        (2, (2, 0, 0)),   # Metal
        (2, (3, 0, 0)),   # Metal
    ])
    ws = _make_workspace(synth_catalog, raw)
    inc = IncrementalWorkspaceLint(ws)
    opts = LintOptions()

    l0 = inc.compute_lint(opts)
    assert inc.last_lint_stats["structure_recomputed"] is True
    _assert_parity(ws, l0, opts)

    # Place a Mimic right on the Heart's +X lane at (5, 0, 0) -> 0 armor raycasts, 0 structure!
    _apply_op(ws, inc, {
        "type": "place_blocks",
        "construct_index": 0,
        "blocks": [{"guid": MIMIC, "position": [5, 0, 0]}],
    })
    l1 = inc.compute_lint(opts)
    assert inc.last_lint_stats["structure_recomputed"] is False
    assert inc.last_lint_stats["rays_recast"] == 0
    assert inc.last_lint_stats["armor_voxels_patched"] == 0
    assert inc.last_lint_stats["graph_blocks_patched"] == 0
    _assert_parity(ws, l1, opts)

    # Delete the Mimic at slot 0 (shifts dense block_index & instance_index of ALL structural blocks!)
    # Structure MUST NOT be recomputed, yet translated indices MUST have 100% parity!
    _apply_op(ws, inc, {
        "type": "delete_blocks",
        "construct_index": 0,
        "block_indices": [0],
    })
    l2 = inc.compute_lint(opts)
    assert inc.last_lint_stats["structure_recomputed"] is False
    assert inc.last_lint_stats["rays_recast"] == 0
    _assert_parity(ws, l2, opts)


def test_subconstruct_edits_skip_structure_and_update_surrounding_armor(synth_catalog: Catalog) -> None:
    raw = _blueprint(
        [(3, (0, 0, 0)), (2, (-1, 0, 0)), (2, (-2, 0, 0))],
        scs=[_subconstruct([(2, (0, 0, 0))], local_pos=(0.0, 2.0, 0.0))],
    )
    ws = _make_workspace(synth_catalog, raw)
    inc = IncrementalWorkspaceLint(ws)
    opts = LintOptions(include_surrounding_armor=True)

    l0 = inc.compute_lint(opts)
    _assert_parity(ws, l0, opts)

    # Add Heavy Armour on sub-construct at local (0, 1, 0) -> world (0, 3, 0) on Hull Heart's +Y lane!
    _apply_op(ws, inc, {
        "type": "place_blocks",
        "construct_index": 1,
        "blocks": [{"guid": HEAVY_ARMOUR, "position": [0, 1, 0]}],
    })
    l1 = inc.compute_lint(opts)
    assert inc.last_lint_stats["structure_recomputed"] is False
    assert inc.last_lint_stats["rays_recast"] == 1
    assert l1.get_armor_profile(0)["pos_y"]["solid_armor_m"] == 2
    assert l1.get_armor_profile(0)["pos_y"]["max_ac"] == 60.0
    _assert_parity(ws, l1, opts)

    # Delete that sub-construct block -> structure still NOT recomputed, hull heart armor reverts!
    _apply_op(ws, inc, {
        "type": "delete_region",
        "construct_index": 1,
        "min_pos": [0, 1, 0],
        "max_pos": [0, 1, 0],
    })
    l2 = inc.compute_lint(opts)
    assert inc.last_lint_stats["structure_recomputed"] is False
    assert l2.get_armor_profile(0)["pos_y"]["solid_armor_m"] == 1
    _assert_parity(ws, l2, opts)


def test_structural_floating_island_and_chokepoints(synth_catalog: Catalog) -> None:
    # Build two 3x3 plates connected by a single bridge block at (3, 0, 0), with a heart on the right plate.
    blocks: list[tuple[int, tuple[int, int, int]]] = []
    # Left plate: x in [0..2], z in [0..2] (9 blocks)
    for x in range(3):
        for z in range(3):
            blocks.append((2, (x, 0, z)))
    # Single bridge block at (3, 0, 0)
    blocks.append((2, (3, 0, 0)))
    # Right plate: x in [4..6], z in [0..1] (5 metal + 1 heart at (5, 0, 0))
    for x in range(4, 7):
        for z in range(2):
            bid = 3 if (x, z) == (5, 0) else 2
            blocks.append((bid, (x, 0, z)))

    ws = _make_workspace(synth_catalog, _blueprint(blocks))
    inc = IncrementalWorkspaceLint(ws)
    opts = LintOptions(min_chokepoint_blocks=4, min_chokepoint_pct=5.0)

    l0 = inc.compute_lint(opts)
    assert inc.last_lint_stats["structure_recomputed"] is True
    assert any(f["rule_id"] == "CHOKEPOINT_HEART" and f["local_position"] == [3, 0, 0] for f in l0.scene["findings"])
    _assert_parity(ws, l0, opts)

    # Delete bridge at (3, 0, 0) -> creates FLOATING_ISLAND!
    _apply_op(ws, inc, {
        "type": "delete_region",
        "construct_index": 0,
        "min_pos": [3, 0, 0],
        "max_pos": [3, 0, 0],
    })
    l1 = inc.compute_lint(opts)
    assert inc.last_lint_stats["structure_recomputed"] is True
    assert any(f["rule_id"] == "FLOATING_ISLAND" for f in l1.scene["findings"])
    assert l1.scene["summary"]["floating_island_count"] == 1
    _assert_parity(ws, l1, opts)

    # Reconnect bridge at (3, 0, 0) AND add second bridge at (3, 0, 1) -> neither island nor chokepoint!
    _apply_op(ws, inc, {
        "type": "place_blocks",
        "construct_index": 0,
        "blocks": [
            {"guid": METAL, "position": [3, 0, 0]},
            {"guid": METAL, "position": [3, 0, 1]},
        ],
    })
    l2 = inc.compute_lint(opts)
    assert inc.last_lint_stats["structure_recomputed"] is True
    assert l2.scene["summary"]["floating_island_count"] == 0
    assert not any(f["rule_id"] == "CHOKEPOINT_HEART" and f["local_position"] == [3, 0, 0] for f in l2.scene["findings"])
    _assert_parity(ws, l2, opts)

    # Delete the Heart so remaining bridge creates CHOKEPOINT_MAJOR instead of CHOKEPOINT_HEART!
    _apply_op(ws, inc, {
        "type": "delete_region",
        "construct_index": 0,
        "min_pos": [5, 0, 0],
        "max_pos": [5, 0, 0],
    })
    _apply_op(ws, inc, {
        "type": "place_blocks",
        "construct_index": 0,
        "blocks": [{"guid": METAL, "position": [5, 0, 0]}],
    })
    _apply_op(ws, inc, {
        "type": "delete_region",
        "construct_index": 0,
        "min_pos": [3, 0, 1],
        "max_pos": [3, 0, 1],
    })
    l3 = inc.compute_lint(opts)
    assert any(f["rule_id"] == "CHOKEPOINT_MAJOR" and f["local_position"] == [3, 0, 0] for f in l3.scene["findings"])
    _assert_parity(ws, l3, opts)


def test_undo_redo_refit_move_fill_mirror_and_options_switching(synth_catalog: Catalog) -> None:
    raw = _blueprint([
        (3, (0, 0, 0)),
        (1, (1, 0, 0)),
        (1, (-1, 0, 0)),
        (4, (2, 0, 0)),
        (6, (0, 0, 3)),
        (5, (0, 0, -3)),
    ])
    ws = _make_workspace(synth_catalog, raw)
    inc = IncrementalWorkspaceLint(ws)
    opts_default = LintOptions()

    _assert_parity(ws, inc.compute_lint(opts_default), opts_default)

    # 1. fill_box (hollow)
    _apply_op(ws, inc, {
        "type": "fill_box",
        "construct_index": 0,
        "min_pos": [-2, -1, -2],
        "max_pos": [2, 1, 2],
        "guid": WOOD,
        "hollow": True,
        "overwrite": False,
    })
    _assert_parity(ws, inc.compute_lint(opts_default), opts_default)

    # 2. refit_material (Wood -> Metal)
    refit_res = _apply_op(ws, inc, {
        "type": "refit_material",
        "construct_index": 0,
        "min_pos": [-2, -1, -2],
        "max_pos": [2, 1, 2],
        "from_material": "Wood",
        "to_material": "Metal",
    })
    assert refit_res["changed"] > 0
    _assert_parity(ws, inc.compute_lint(opts_default), opts_default)

    # 3. move_region (with overlapping shift along +X)
    _apply_op(ws, inc, {
        "type": "move_region",
        "construct_index": 0,
        "min_pos": [1, 0, 0],
        "max_pos": [2, 0, 0],
        "offset": [1, 0, 0],
        "overwrite": True,
    })
    _assert_parity(ws, inc.compute_lint(opts_default), opts_default)

    # 4. mirror_region across X=0
    _apply_op(ws, inc, {
        "type": "mirror_region",
        "construct_index": 0,
        "min_pos": [1, -1, -3],
        "max_pos": [4, 1, 3],
        "axis": "x",
        "plane": 0.0,
        "overwrite": False,
    })
    _assert_parity(ws, inc.compute_lint(opts_default), opts_default)

    # 5. Multi-step undo all the way back to rev 0, then redo all the way forward!
    for _ in range(4):
        _undo(ws, inc)
        _assert_parity(ws, inc.compute_lint(opts_default), opts_default)

    for _ in range(4):
        _redo(ws, inc)
        _assert_parity(ws, inc.compute_lint(opts_default), opts_default)

    # 6. Exhaustive LintOptions permutations (including ARMOR_EXPOSED vs VOLATILE_EXPOSED dedup!)
    option_variants = [
        LintOptions(armor_targets=("heart",), enable_armor_rules=True, enable_volatility_rules=True),
        LintOptions(armor_targets=("heart", "volatile", "weapons", "engines"), min_armor_m=3, min_armor_ac=50.0),
        LintOptions(include_surrounding_armor=False, armor_targets=("heart", "volatile")),
        LintOptions(enable_armor_rules=False, enable_volatility_rules=True, enable_structural_rules=False),
        LintOptions(enable_armor_rules=False, enable_volatility_rules=False, enable_structural_rules=True),
        LintOptions(enable_armor_rules=False, enable_volatility_rules=False, enable_structural_rules=False),
        LintOptions(include_surrounding_armor=True, armor_targets=("heart", "volatile")),
    ]
    for opt_v in option_variants:
        lint_v = inc.compute_lint(opt_v)
        _assert_parity(ws, lint_v, opt_v, check_no_materialize=False)


def test_overlapping_armor_collision_stack_and_stale_lint_snapshot(synth_catalog: Catalog) -> None:
    # Main hull has Heart at (0, 0, 0) and Wood (AC=8) at (0, 2, 0).
    # Sub-construct at local_pos=(0, 2, 0) has Heavy Armour (AC=60) at local (0, 0, 0) -> world (0, 2, 0) (overlap!).
    raw = _blueprint(
        [(3, (0, 0, 0)), (1, (0, 2, 0))],
        scs=[_subconstruct([(7, (0, 0, 0))], local_pos=(0.0, 2.0, 0.0))],
    )
    ws = _make_workspace(synth_catalog, raw)
    inc = IncrementalWorkspaceLint(ws)
    opts = LintOptions(include_surrounding_armor=True)

    l0 = inc.compute_lint(opts)
    assert l0.get_armor_profile(0)["pos_y"]["max_ac"] == 60.0
    _assert_parity(ws, l0, opts)

    # Delete the overlapping Heavy Armour on sub-construct -> Wood (AC=8) MUST be restored!
    _apply_op(ws, inc, {
        "type": "delete_blocks",
        "construct_index": 1,
        "block_indices": [0],
    })
    l1 = inc.compute_lint(opts)
    assert l1.get_armor_profile(0)["pos_y"]["max_ac"] == 8.0
    assert l1.get_armor_profile(0)["pos_y"]["solid_armor_m"] == 1
    _assert_parity(ws, l1, opts)

    # Querying the STALE l0 snapshot after newer edits still returns l0's exact uncorrupted block & profile!
    assert l0.get_armor_profile(0)["pos_y"]["max_ac"] == 60.0
    # Even an uncached healthy block on stale l0 (instance 1 = Wood at (0, 2, 0)) works cleanly!
    stale_wood_profile = l0.get_armor_profile(1)
    assert stale_wood_profile is not None


def test_blank_workspace_and_delete_all_blocks(synth_catalog: Catalog) -> None:
    ws = BlueprintWorkspace.create_blank(synth_catalog, name="Blank Craft", workspace_id="w_blankinc")
    inc = IncrementalWorkspaceLint(ws)
    opts = LintOptions()

    l0 = inc.compute_lint(opts)
    assert l0.scene["summary"]["total_blocks"] == 0
    _assert_parity(ws, l0, opts)

    # Place a heart and metal block on blank craft
    _apply_op(ws, inc, {
        "type": "place_blocks",
        "construct_index": 0,
        "blocks": [
            {"guid": HEART, "position": [0, 0, 0]},
            {"guid": METAL, "position": [1, 0, 0]},
        ],
    })
    l1 = inc.compute_lint(opts)
    assert l1.scene["summary"]["total_blocks"] == 2
    _assert_parity(ws, l1, opts)

    # Delete all blocks -> back to 0 blocks
    _apply_op(ws, inc, {
        "type": "delete_region",
        "construct_index": 0,
        "min_pos": [-1, -1, -1],
        "max_pos": [2, 2, 2],
    })
    l2 = inc.compute_lint(opts)
    assert l2.scene["summary"]["total_blocks"] == 0
    _assert_parity(ws, l2, opts)

    # Undo back to 2 blocks -> structure & armor restored accurately!
    _undo(ws, inc)
    l3 = inc.compute_lint(opts)
    assert l3.scene["summary"]["total_blocks"] == 2
    _assert_parity(ws, l3, opts)


def test_volatile_exposed_deduplication_and_distant_lane_armor(synth_catalog: Catalog) -> None:
    # Volatile Ammo at (0, 0, 0), surrounded on 5 faces by Metal, open ONLY on +X.
    blocks: list[tuple[int, tuple[int, int, int]]] = [
        (4, (0, 0, 0)),
        (2, (-1, 0, 0)),
        (2, (0, 1, 0)),
        (2, (0, -1, 0)),
        (2, (0, 0, 1)),
        (2, (0, 0, -1)),
    ]
    ws = _make_workspace(synth_catalog, _blueprint(blocks))
    inc = IncrementalWorkspaceLint(ws)

    # With armor_targets=("heart",), Ammo is NOT in armor targets -> VOLATILE_EXPOSED fires (NOT ARMOR_EXPOSED).
    opts_heart_only = LintOptions(armor_targets=("heart",), enable_armor_rules=True, enable_volatility_rules=True)
    l0 = inc.compute_lint(opts_heart_only)
    rules0 = {f["rule_id"] for f in l0.scene["findings"]}
    assert "VOLATILE_EXPOSED" in rules0
    assert "ARMOR_EXPOSED" not in rules0
    _assert_parity(ws, l0, opts_heart_only)

    # Switch to armor_targets=("heart", "volatile") -> ARMOR_EXPOSED fires and suppresses VOLATILE_EXPOSED!
    opts_both = LintOptions(armor_targets=("heart", "volatile"), enable_armor_rules=True, enable_volatility_rules=True)
    l1 = inc.compute_lint(opts_both)
    rules1 = {f["rule_id"] for f in l1.scene["findings"]}
    assert "ARMOR_EXPOSED" in rules1
    assert "VOLATILE_EXPOSED" not in rules1
    _assert_parity(ws, l1, opts_both, check_no_materialize=False)

    # Switch back to heart-only and place Metal 5m away on +X lane at (5, 0, 0) -> VOLATILE_EXPOSED disappears!
    inc.compute_lint(opts_heart_only)
    _apply_op(ws, inc, {
        "type": "place_blocks",
        "construct_index": 0,
        "blocks": [{"guid": METAL, "position": [5, 0, 0]}],
    })
    l2 = inc.compute_lint(opts_heart_only)
    assert "VOLATILE_EXPOSED" not in {f["rule_id"] for f in l2.scene["findings"]}
    assert inc.last_lint_stats["rays_recast"] == 1
    assert inc.last_lint_stats["volatility_rechecked"] == 1
    _assert_parity(ws, l2, opts_heart_only)


def test_lazy_init_after_edits_and_rotated_subconstruct(synth_catalog: Catalog) -> None:
    # Sub-construct rotated 90 deg around Y: quat (0, sin(45), 0, cos(45))
    s45 = math.sqrt(0.5)
    raw = _blueprint(
        [(3, (0, 0, 0)), (2, (1, 0, 0)), (2, (2, 0, 0)), (1, (3, 0, 0))],
        scs=[
            _subconstruct(
                [(2, (0, 0, 0)), (4, (1, 0, 0))],
                local_pos=(0.0, 1.0, 1.0),
                local_rot=(0.0, s45, 0.0, s45),
            )
        ],
    )
    ws = _make_workspace(synth_catalog, raw)

    # Make edits BEFORE IncrementalWorkspaceLint is even instantiated (simulating lazy init on first lint_current)!
    ws.apply_operation({
        "type": "delete_blocks",
        "construct_index": 0,
        "block_indices": [1],
    })
    ws.apply_operation({
        "type": "place_blocks",
        "construct_index": 1,
        "blocks": [{"guid": METAL, "position": [2, 0, 0]}],
    })

    # Instantiate lazily at revision 2 (with tombstoned slot 1 on hull!).
    inc = IncrementalWorkspaceLint(ws)
    opts = LintOptions(include_surrounding_armor=True)
    l0 = inc.compute_lint(opts)
    assert inc.last_lint_stats["mode"] == "initial"
    assert inc.last_lint_stats["revision"] == ws.revision
    _assert_parity(ws, l0, opts)

    # Now undo one op and verify incremental parity!
    _undo(ws, inc)
    l1 = inc.compute_lint(opts)
    assert inc.last_lint_stats["mode"] == "incremental"
    assert inc.last_lint_stats["structure_recomputed"] is False
    _assert_parity(ws, l1, opts)

    # Undo the hull delete -> hull structure recomputes and matches!
    _undo(ws, inc)
    l2 = inc.compute_lint(opts)
    assert inc.last_lint_stats["structure_recomputed"] is True
    _assert_parity(ws, l2, opts)


def test_new_guid_not_in_original_item_dictionary_undo_and_replace(synth_catalog: Catalog) -> None:
    # Start with a minimal ItemDictionary containing only HEART and METAL.
    raw = _blueprint([(3, (0, 0, 0)), (2, (1, 0, 0))])
    raw["ItemDictionary"] = {"1": HEART, "2": METAL}
    raw["Blueprint"]["BlockIds"] = [1, 2]

    ws = _make_workspace(synth_catalog, raw)
    inc = IncrementalWorkspaceLint(ws)
    opts = LintOptions()
    _assert_parity(ws, inc.compute_lint(opts), opts)

    # Place WOOD (not in original ItemDictionary), undo, then place HEAVY_ARMOUR (also not in original ItemDictionary).
    _apply_op(ws, inc, {
        "type": "place_blocks",
        "construct_index": 0,
        "blocks": [{"guid": WOOD, "position": [-1, 0, 0]}],
    })
    _assert_parity(ws, inc.compute_lint(opts), opts)

    _undo(ws, inc)
    _assert_parity(ws, inc.compute_lint(opts), opts)

    _apply_op(ws, inc, {
        "type": "place_blocks",
        "construct_index": 0,
        "blocks": [{"guid": HEAVY_ARMOUR, "position": [-1, 0, 0]}],
    })
    _assert_parity(ws, inc.compute_lint(opts), opts)
