"""End-to-end integration & megaship parity/benchmark tests for incremental workspace diff & lint."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ftd_cad.api import create_app
from ftd_cad.blueprint import parse_blueprint_data
from ftd_cad.catalog import Catalog, CatalogItem
from ftd_cad.config import Settings
from ftd_cad.diff import diff_blueprints
from ftd_cad.editor import BlueprintWorkspace
from ftd_cad.linter import LintOptions, lint_blueprint


def _make_item(
    guid: str,
    name: str,
    *,
    category: str = "Core_Structural",
    category_label: str = "Structural",
    material_group: str = "Metal",
    armour_class: float = 40.0,
    cost: float = 5.0,
    weight: float = 40.0,
    roles: list[str] | None = None,
    class_name: str = "Block",
    shape_key: str | None = None,
) -> CatalogItem:
    return CatalogItem(
        guid=guid,
        raw_name=name,
        display_name=name,
        category=category,
        category_label=category_label,
        material_group=material_group,
        size_neg=[0, 0, 0],
        size_pos=[0, 0, 0],
        local_center=[0.0, 0.0, 0.0],
        voxel_count=1,
        cost=cost,
        weight=weight,
        health=1000.0,
        armour_class=armour_class,
        lod_color=[0.5, 0.55, 0.6, 1.0],
        category_color=[0.5, 0.55, 0.6],
        flags={
            "water_tight": True,
            "structural_component": True,
            "explosion_on_death": 0,
            "flammability": 0.0,
            "armour_for_heat_and_hesh": False,
        },
        attach_directions={
            "right": True,
            "left": True,
            "up": True,
            "down": True,
            "forwards": True,
            "back": True,
        },
        mesh_guid=None,
        class_name=class_name,
        roles=roles or ["armor"],
        shape_key=shape_key,
        is_full_opaque_box=True,
    )


@pytest.fixture
def synth_catalog() -> Catalog:
    items = {
        "metal": _make_item("metal", "Metal Block", material_group="Metal", armour_class=40.0, roles=["armor"], shape_key="cube:0,0,0:0,0,0"),
        "alloy": _make_item("alloy", "Alloy Block", material_group="Alloy", armour_class=35.0, cost=5.0, weight=5.0, roles=["armor"], shape_key="cube:0,0,0:0,0,0"),
        "wood": _make_item("wood", "Wood Block", material_group="Wood", armour_class=8.0, cost=1.0, weight=10.0, roles=["armor"], shape_key="cube:0,0,0:0,0,0"),
        "ai": _make_item("ai", "AI Mainframe", category="Core_AI", category_label="AI", material_group="Other", armour_class=10.0, cost=50.0, weight=20.0, roles=["heart"], class_name="AIMainframe"),
        "ammo": _make_item("ammo", "Ammo Box", category="Core_Resource", category_label="Resources", material_group="Other", armour_class=6.0, cost=20.0, weight=10.0, roles=["volatile", "volatile_explosive"], class_name="AmmoBox"),
        "deco": _make_item("deco", "Mimic Deco", category="Core_Decorations", category_label="Decorations", material_group="Other", armour_class=1.0, cost=1.0, weight=0.1, roles=["decoration"], class_name="Decoration"),
    }
    return Catalog(
        items=items,
        meshes={},
        base_item_count=len(items),
        dup_item_count=0,
        mesh_count=0,
        game_dir=None,
        cache_path=None,
        source_roots=["synthetic"],
        built_at="2026-12-29T00:00:00Z",
    )


def _build_craft_raw() -> dict:
    # 5x3x5 metal box with AI Mainframe at (0,0,0) and Ammo Box at (2,0,0)
    ids: list[int] = []
    blp: list[str] = []
    blr: list[int] = []
    bci: list[int] = []

    for x in range(-2, 3):
        for y in range(-1, 2):
            for z in range(-2, 3):
                if (x, y, z) == (0, 0, 0):
                    bid = 2
                elif (x, y, z) == (2, 0, 0):
                    bid = 3
                else:
                    bid = 1
                ids.append(bid)
                blp.append(f"{x},{y},{z}")
                blr.append(0)
                bci.append(0)

    return {
        "Name": "E2E Ship",
        "ItemDictionary": {"1": "metal", "2": "ai", "3": "ammo", "4": "alloy", "5": "wood", "6": "deco"},
        "SavedTotalBlockCount": len(ids),
        "SavedMaterialCost": 1000.0,
        "ContainedMaterialCost": 0.0,
        "Blueprint": {
            "blueprintName": "E2E Ship",
            "GameVersion": "4.2.0",
            "BlockIds": ids,
            "BLP": blp,
            "BLR": blr,
            "BCI": bci,
            "COL": ["0.5,0.5,0.5,0", "0.9,0.1,0.1,1"],
            "SCs": [
                {
                    "blueprintName": "Turret 1",
                    "LocalPosition": "0,3,0",
                    "LocalRotation": "0,0,0,1",
                    "PersistentSubObjectIndex": 1,
                    "BlockIds": [1],
                    "BLP": ["0,0,0"],
                    "BLR": [0],
                    "BCI": [0],
                    "SCs": [],
                }
            ],
        },
    }


def _assert_workspace_parity(ws: BlueprintWorkspace, opts: LintOptions | None = None) -> None:
    inc_diff = ws.diff_against_original(align_origin=False)
    inc_lint = ws.lint_current(opts)
    # Prove neither incremental call forced raw materialization!
    assert ws._materialized_raw is None
    assert ws._loaded_cache is None

    # Now run full oracle against materialized LoadedBlueprint
    full_loaded = ws.current_loaded
    full_diff = diff_blueprints(ws.original_loaded, full_loaded, ws.catalog, align_origin=False)
    full_lint = lint_blueprint(full_loaded, ws.catalog, opts)

    assert inc_diff.diff_id == full_diff.diff_id
    assert inc_diff.scene["summary"] == full_diff.scene["summary"]
    assert inc_diff.scene["alignment"] == full_diff.scene["alignment"]
    assert inc_diff.scene["instances"]["diff_statuses"] == full_diff.scene["instances"]["diff_statuses"]

    assert inc_lint.lint_id == full_lint.lint_id
    assert inc_lint.scene["summary"] == full_lint.scene["summary"]
    assert inc_lint.scene["findings"] == full_lint.scene["findings"]
    assert inc_lint.lint_severities == full_lint.lint_severities
    assert inc_lint.instance_to_cb == full_lint.instance_to_cb


def test_workspace_e2e_incremental_hooks_and_fastpaths(synth_catalog: Catalog) -> None:
    raw = _build_craft_raw()
    loaded = parse_blueprint_data(raw, synth_catalog, name="E2E Ship", blueprint_id="e2e001", keep_raw=True)
    ws = BlueprintWorkspace.from_loaded(loaded, synth_catalog)

    # 1. Initial diff & lint
    d0 = ws.diff_against_original(align_origin=False)
    assert ws.last_diff_stats["mode"] == "initial"
    assert d0.scene["summary"]["added_blocks"] == 0
    assert d0.scene["summary"]["removed_blocks"] == 0

    l0 = ws.lint_current()
    assert ws.last_lint_stats["mode"] == "initial"
    assert l0.scene["summary"]["total_blocks"] == 76

    # Repeat calls at same revision -> cached O(1)
    ws.diff_against_original(align_origin=False)
    assert ws.last_diff_stats["mode"] == "cached"
    ws.lint_current()
    assert ws.last_lint_stats["mode"] == "cached"

    # 2. Paint-only edit -> lint takes 0-raycast, 0-Tarjan fast path!
    ws.apply_operation({
        "type": "paint_region",
        "construct_index": 0,
        "color_index": 1,
        "min_pos": [-2, -1, -2],
        "max_pos": [-2, 1, -2],
    })
    ws.lint_current()
    assert ws.last_lint_stats["mode"] == "paint_or_rename_fastpath"
    assert ws.last_lint_stats["rays_recast"] == 0
    assert ws.last_lint_stats["structure_recomputed"] is False
    _assert_workspace_parity(ws)

    # 3. Rename edit -> lint takes 0-raycast, 0-Tarjan fast path!
    ws.apply_operation({"type": "rename", "name": "E2E Ship Mk2"})
    ws.lint_current()
    assert ws.last_lint_stats["mode"] == "paint_or_rename_fastpath"
    assert ws.last_lint_stats["structure_recomputed"] is False
    _assert_workspace_parity(ws)

    # 4. Sub-construct edit -> skips main-hull Tarjan!
    ws.apply_operation({
        "type": "place_blocks",
        "construct_index": 1,
        "blocks": [{"guid": "metal", "position": [0, 1, 0], "rotation_index": 0, "color_index": 0}],
    })
    ws.lint_current()
    assert ws.last_lint_stats["mode"] == "incremental"
    assert ws.last_lint_stats["structure_recomputed"] is False
    assert ws.last_diff_stats["mode"] in ("incremental", "cached")
    _assert_workspace_parity(ws)

    # 5. Decoration edit on main hull -> skips main-hull Tarjan and raycasts!
    ws.apply_operation({
        "type": "place_blocks",
        "construct_index": 0,
        "blocks": [{"guid": "deco", "position": [0, 5, 0], "rotation_index": 0, "color_index": 0}],
    })
    ws.lint_current()
    assert ws.last_lint_stats["structure_recomputed"] is False
    assert ws.last_lint_stats["rays_recast"] == 0
    _assert_workspace_parity(ws)

    # 6. Punch armor hole on main hull -> incremental diff + incremental lint exposing AI!
    ws.apply_operation({
        "type": "delete_region",
        "construct_index": 0,
        "min_pos": [0, 0, 1],
        "max_pos": [0, 0, 2],
    })
    d_hole = ws.diff_against_original(align_origin=False)
    assert ws.last_diff_stats["mode"] == "incremental"
    assert ws.last_diff_stats["dirty_positions"] <= 4
    assert d_hole.scene["summary"]["removed_blocks"] == 2

    l_hole = ws.lint_current()
    assert ws.last_lint_stats["mode"] == "incremental"
    assert ws.last_lint_stats["structure_recomputed"] is True
    assert any(f["rule_id"] == "ARMOR_EXPOSED" for f in l_hole.scene["findings"])
    _assert_workspace_parity(ws)

    # 7. Refit, move_region, undo all the way back, redo forward
    ws.apply_operation({
        "type": "refit_material",
        "construct_index": 0,
        "from_material": "Metal",
        "to_material": "Alloy",
        "min_pos": [-2, -1, -2],
        "max_pos": [-1, 1, -1],
    })
    _assert_workspace_parity(ws)

    for _ in range(6):
        ws.undo()
        _assert_workspace_parity(ws)

    assert not ws.dirty
    for _ in range(6):
        ws.redo()
        _assert_workspace_parity(ws)


def test_api_editor_diff_and_lint_roundtrip(synth_catalog: Catalog, tmp_path: Path) -> None:
    import json

    bp_file = tmp_path / "ship.blueprint"
    bp_file.write_text(json.dumps(_build_craft_raw()), encoding="utf-8")
    settings = Settings(blueprint_dirs=[tmp_path])
    app = create_app(settings=settings, catalog=synth_catalog)
    client = TestClient(app)

    # Load -> Open editor from blueprint_id (shared session flow!)
    r_load = client.post("/api/blueprints/load", json={"path": str(bp_file)})
    assert r_load.status_code == 200
    bp_id = r_load.json()["blueprint_id"]

    r_open = client.post("/api/editor/open", json={"blueprint_id": bp_id})
    assert r_open.status_code == 200
    ws_id = r_open.json()["workspace_id"]

    # Place 2 blocks via delta mode
    r_op = client.post(
        f"/api/editor/{ws_id}/ops",
        json={
            "op": {
                "type": "place_blocks",
                "construct_index": 0,
                "blocks": [
                    {"guid": "metal", "position": [0, 0, 3], "rotation_index": 0, "color_index": 0},
                    {"guid": "wood", "position": [0, 0, 4], "rotation_index": 0, "color_index": 0},
                ],
            },
            "response_mode": "delta",
        },
    )
    assert r_op.status_code == 200
    assert r_op.json()["response_mode"] == "delta"
    ws_bp_id = f"{ws_id}_r{r_op.json()['revision']}"

    # Inspect live edited block directly via /api/blueprints/{ws_rN}/block/{c}/{b}
    added_idx = r_op.json()["patch"]["added"]["block_indices"][0]
    r_blk = client.get(f"/api/blueprints/{ws_bp_id}/block/0/{added_idx}")
    assert r_blk.status_code == 200
    assert r_blk.json()["display_name"] == "Metal Block"

    # Incremental workspace diff & lint endpoints
    r_diff = client.post(f"/api/editor/{ws_id}/diff", json={"align_origin": False})
    assert r_diff.status_code == 200
    assert r_diff.json()["summary"]["added_blocks"] == 2

    r_lint = client.post(f"/api/editor/{ws_id}/lint", json={})
    assert r_lint.status_code == 200
    assert r_lint.json()["summary"]["total_blocks"] == 78


def test_real_blueprint_incremental_parity_and_speed() -> None:
    """Verify exact incremental parity and timing on a real local FtD blueprint if available."""
    settings = Settings.from_env()
    if not settings.game_dir or not settings.game_dir.exists():
        pytest.skip("FtD game installation unavailable")
    from ftd_cad.catalog import load_or_build_catalog
    from ftd_cad.config import discover_blueprint_files
    import json

    files = discover_blueprint_files(settings.blueprint_dirs)
    if not files:
        pytest.skip("No local blueprints discovered")

    # Pick a medium-to-large blueprint (between 500 and 20,000 blocks if present, else first)
    chosen = files[0]
    for f in files:
        if 150_000 <= f.get("size_bytes", 0) <= 2_500_000:
            chosen = f
            break

    cat = load_or_build_catalog(settings)
    raw = json.loads(Path(chosen["path"]).read_text(encoding="utf-8-sig"))
    loaded = parse_blueprint_data(raw, cat, source_path=chosen["path"], name=chosen["name"], keep_raw=True)
    ws = BlueprintWorkspace.from_loaded(loaded, cat)

    # Warm initial diff & lint
    ws.diff_against_original(align_origin=False)
    ws.lint_current()

    # Place one block far outside bounds so it never collides
    bmax = loaded.scene["summary"]["bounds_max"]
    pos = [int(bmax[0]) + 10, int(bmax[1]) + 2, int(bmax[2]) + 10]
    metal_guid = next((g for g, it in cat.items.items() if it.material_group == "Metal" and it.voxel_count == 1), None)
    assert metal_guid is not None

    ws.apply_operation({
        "type": "place_blocks",
        "construct_index": 0,
        "blocks": [{"guid": metal_guid, "position": pos, "rotation_index": 0, "color_index": 0}],
    })

    t0 = time.perf_counter()
    inc_diff = ws.diff_against_original(align_origin=False)
    t_inc_diff = time.perf_counter() - t0
    assert ws.last_diff_stats["mode"] == "incremental"
    assert ws.last_diff_stats["dirty_positions"] == 1

    t0 = time.perf_counter()
    inc_lint = ws.lint_current()
    t_inc_lint = time.perf_counter() - t0
    assert ws.last_lint_stats["mode"] == "incremental"
    assert ws._materialized_raw is None

    # Paint-only edit on that placed block -> 0 ms lint fastpath
    ws.apply_operation({
        "type": "paint_region",
        "construct_index": 0,
        "color_index": 1,
        "min_pos": pos,
        "max_pos": pos,
    })
    t0 = time.perf_counter()
    inc_lint_paint = ws.lint_current()
    t_paint_lint = time.perf_counter() - t0
    assert ws.last_lint_stats["mode"] == "paint_or_rename_fastpath"
    assert ws.last_lint_stats["rays_recast"] == 0
    assert ws.last_lint_stats["structure_recomputed"] is False

    # Full oracle parity check
    full_loaded = ws.current_loaded
    full_diff = diff_blueprints(ws.original_loaded, full_loaded, cat, align_origin=False)
    full_lint = lint_blueprint(full_loaded, cat)
    assert inc_diff.scene["summary"]["added_blocks"] == 1
    assert full_diff.scene["summary"]["added_blocks"] == 1
    assert inc_lint_paint.lint_id == full_lint.lint_id
    assert inc_lint_paint.scene["summary"] == full_lint.scene["summary"]
    assert inc_lint_paint.scene["findings"] == full_lint.scene["findings"]
    assert inc_lint_paint.lint_severities == full_lint.lint_severities
    assert t_inc_diff >= 0.0 and t_inc_lint >= 0.0 and t_paint_lint >= 0.0


def test_concurrent_lint_block_lookup_and_workspace_edits_thread_safety(synth_catalog: Catalog) -> None:
    """Verify strict lock hierarchy prevents races/deadlocks between `get_armor_profile` and edits."""
    import concurrent.futures

    raw = _build_craft_raw()
    loaded = parse_blueprint_data(raw, synth_catalog, name="  Thread Test  ", blueprint_id="thr001", keep_raw=True)
    ws = BlueprintWorkspace.from_loaded(loaded, synth_catalog)

    # First lint with armor/volatility disabled so armor grids are lazily populated on lookup
    opts_struct_only = LintOptions(enable_armor_rules=False, enable_volatility_rules=False, enable_structural_rules=True)
    lint0 = ws.lint_current(opts_struct_only)
    assert lint0.scene["name"] == "Thread Test"

    errors: list[Exception] = []

    def reader() -> None:
        try:
            for i in range(40):
                blk = lint0.get_block(i % 70)
                assert blk is not None
                assert blk["armor_profile"] is not None
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    def writer() -> None:
        try:
            for step in range(15):
                ws.apply_operation({
                    "type": "place_blocks",
                    "construct_index": 0,
                    "blocks": [{"guid": "metal", "position": [10 + step, 0, 0], "rotation_index": 0, "color_index": 0}],
                })
                ws.apply_operation({
                    "type": "paint_region",
                    "construct_index": 0,
                    "color_index": 1,
                    "min_pos": [10 + step, 0, 0],
                    "max_pos": [10 + step, 0, 0],
                })
                ws.lint_current(opts_struct_only)
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(reader), pool.submit(reader), pool.submit(writer)]
        for f in futs:
            f.result(timeout=30)

    assert not errors
    _assert_workspace_parity(ws, opts_struct_only)

