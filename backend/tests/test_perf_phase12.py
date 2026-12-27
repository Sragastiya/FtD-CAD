"""Performance Pass (Phase 1 + Phase 2) correctness and regression tests."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ftd_cad.api import create_app
from ftd_cad.blueprint import ConstructBlockList, parse_blueprint_data, parse_blueprint_file
from ftd_cad.catalog import CATALOG_SCHEMA_VERSION, load_or_build_catalog
from ftd_cad.config import Settings, discover_blueprint_files
from ftd_cad.editor import BlueprintWorkspace, MAX_DELTA_PATCH_BLOCKS
from ftd_cad.meshes import check_mesh_full_opaque_box, parse_obj_text

MESH_CUBE = "11111111-aaaa-4aaa-8aaa-111111111111"
MESH_OPEN = "22222222-bbbb-4bbb-8bbb-222222222222"
WOOD = "aaaa1111-1111-4111-8111-111111111111"
ALLOY = "bbbb2222-2222-4222-8222-222222222222"
GLASS = "cccc3333-3333-4333-8333-333333333333"
MIMIC_MOD = "dddd4444-4444-4444-8444-444444444444"
TURRET = "eeee5555-5555-4555-8555-555555555555"

# Unit cube [-0.5, 0.5]^3 with outward CCW winding
UNIT_CUBE_OBJ = """
v -0.5 -0.5 -0.5
v  0.5 -0.5 -0.5
v  0.5  0.5 -0.5
v -0.5  0.5 -0.5
v -0.5 -0.5  0.5
v  0.5 -0.5  0.5
v  0.5  0.5  0.5
v -0.5  0.5  0.5
f 1 4 3 2
f 5 6 7 8
f 1 2 6 5
f 4 8 7 3
f 1 5 8 4
f 2 3 7 6
"""

# Open box missing the +Z face (plus a degenerate triangle to verify L7 fix)
OPEN_BOX_OBJ = """
v -0.5 -0.5 -0.5
v  0.5 -0.5 -0.5
v  0.5  0.5 -0.5
v -0.5  0.5 -0.5
v -0.5 -0.5  0.5
v  0.5 -0.5  0.5
v  0.5  0.5  0.5
v -0.5  0.5  0.5
f 1 4 3 2
f 1 2 6 5
f 4 8 7 3
f 1 5 8 4
f 2 3 7 6
f 5 5 6
"""


def _item(
    guid: str,
    name: str,
    *,
    ac: float = 10.0,
    cost: float = 5.0,
    weight: float = 10.0,
    class_name: str = "Block",
    structural: bool = True,
    mesh_guid: str | None = MESH_CUBE,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "ComponentId": {"Guid": guid, "Name": name},
        "DisplayName": name,
        "Code": {"ClassName": class_name},
        "Cost": {"Material": cost},
        "Weight": weight,
        "Health": 200.0,
        "ArmourClass": ac,
        "LowLevelOfDetailColor": "0.5,0.5,0.5,1",
        "SizeInfo": {
            "SizePos": {"x": 0, "y": 0, "z": 0},
            "SizeNeg": {"x": 0, "y": 0, "z": 0},
            "VolumeFactor": 1,
            "ArrayPositionsUsed": 1,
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


def _mesh_json(guid: str, name: str, filename: str) -> dict[str, Any]:
    return {
        "ComponentId": {"Guid": guid, "Name": name},
        "FilenameOrUrl": filename,
        "ImportScaleFactor": {"x": 1.0, "y": 1.0, "z": 1.0},
    }


@pytest.fixture
def perf_env(tmp_path: Path):
    game = tmp_path / "game"
    mods = game / "From_The_Depths_Data" / "StreamingAssets" / "Mods"
    struct_dir = mods / "Core_Structural"
    (struct_dir / "Items").mkdir(parents=True)
    (struct_dir / "Meshes").mkdir(parents=True)
    (struct_dir / "Assets").mkdir(parents=True)
    (struct_dir / "Assets" / "cube.obj").write_text(UNIT_CUBE_OBJ, encoding="utf-8")
    (struct_dir / "Assets" / "open.obj").write_text(OPEN_BOX_OBJ, encoding="utf-8")
    (struct_dir / "Meshes" / "cube.mesh").write_text(
        json.dumps(_mesh_json(MESH_CUBE, "Cube", "cube.obj")), encoding="utf-8"
    )
    (struct_dir / "Meshes" / "open.mesh").write_text(
        json.dumps(_mesh_json(MESH_OPEN, "Open", "open.obj")), encoding="utf-8"
    )
    (struct_dir / "Items" / "Wood.item").write_text(
        json.dumps(_item(WOOD, "Wood Block", ac=8, cost=1, weight=10)), encoding="utf-8"
    )
    (struct_dir / "Items" / "Alloy.item").write_text(
        json.dumps(_item(ALLOY, "Light-weight Alloy Block", ac=35, cost=5, weight=5)), encoding="utf-8"
    )
    (struct_dir / "Items" / "Glass.item").write_text(
        json.dumps(_item(GLASS, "Glass Block", ac=20, cost=2, weight=8)), encoding="utf-8"
    )
    (struct_dir / "Items" / "MimicMod.item").write_text(
        json.dumps(_item(MIMIC_MOD, "Custom Mimic Hull", ac=10, cost=1, weight=1, mesh_guid=MESH_OPEN)),
        encoding="utf-8",
    )

    con_dir = mods / "Core_Constructs" / "Items"
    con_dir.mkdir(parents=True)
    (con_dir / "Turret.item").write_text(
        json.dumps(
            _item(
                TURRET,
                "Turret One Axis",
                ac=15,
                cost=30,
                weight=20,
                class_name="Turret360Precision",
                structural=False,
                mesh_guid=MESH_OPEN,
            )
        ),
        encoding="utf-8",
    )

    bp_dir = tmp_path / "blueprints"
    bp_dir.mkdir()
    settings = Settings(
        game_dir=game,
        blueprint_dirs=(bp_dir,),
        catalog_cache_path=tmp_path / "catalog.json",
        frontend_dist_dir=tmp_path / "dist",
    )
    with TestClient(create_app(settings=settings)) as client:
        yield client, bp_dir, settings


def test_mesh_manifold_and_opaque_box_detection(perf_env):
    client, _, settings = perf_env
    closed = parse_obj_text(UNIT_CUBE_OBJ, mesh_guid=MESH_CUBE, name="Cube")
    open_box = parse_obj_text(OPEN_BOX_OBJ, mesh_guid=MESH_OPEN, name="Open")
    assert closed["is_closed_manifold"] is True
    assert open_box["is_closed_manifold"] is False

    # Degenerate triangle on an otherwise open mesh must never trick half-edge pairing
    assert open_box["triangle_count"] == 10

    cat = load_or_build_catalog(settings)
    assert CATALOG_SCHEMA_VERSION == 6
    assert json.loads(settings.catalog_cache_path.read_text(encoding="utf-8"))["schema_version"] == 6
    assert cat.get(WOOD).is_full_opaque_box is True
    assert cat.get(ALLOY).is_full_opaque_box is True
    assert cat.get(GLASS).is_full_opaque_box is False
    assert cat.get(MIMIC_MOD).is_full_opaque_box is False
    assert cat.get(TURRET).is_full_opaque_box is False
    assert check_mesh_full_opaque_box(cat.get_mesh(MESH_CUBE), (0, 0, 0), (0, 0, 0)) is True
    assert check_mesh_full_opaque_box(cat.get_mesh(MESH_OPEN), (0, 0, 0), (0, 0, 0)) is False

    # API exposes is_closed_manifold on single and batch mesh endpoints
    r_single = client.get(f"/api/meshes/{MESH_CUBE}")
    assert r_single.status_code == 200
    assert r_single.json()["is_closed_manifold"] is True
    r_batch = client.post("/api/meshes/batch", json={"guids": [MESH_CUBE, MESH_OPEN]})
    assert r_batch.status_code == 200
    assert r_batch.json()["meshes"][MESH_CUBE]["is_closed_manifold"] is True
    assert r_batch.json()["meshes"][MESH_OPEN]["is_closed_manifold"] is False


def test_delta_ops_occlusion_undo_redo_original_raw_immutability_and_renames(perf_env):
    client, bp_dir, _ = perf_env

    # Build a 3x3x3 solid Wood cube (center block at (1,1,1) is occluded!) + an untouched sub-construct
    blocks = [
        (1, (x, y, z), 0)
        for x in range(3)
        for y in range(3)
        for z in range(3)
    ]
    raw_bp = {
        "FileModelVersion": {"Major": 1, "Minor": 0},
        "Name": "Cube Hull",
        "Version": 1,
        "SavedTotalBlockCount": len(blocks) + 2,
        "SavedMaterialCost": 123.45,
        "ContainedMaterialCost": 10.0,
        "ItemDictionary": {"1": WOOD, "2": ALLOY, "3": GLASS, "4": MIMIC_MOD, "5": TURRET},
        "Blueprint": {
            "LocalPosition": "0,0,0",
            "LocalRotation": "0,0,0,1",
            "COL": ["0,0,0,0", "1,0,0,1"] + ["0.5,0.5,0.5,1"] * 30,
            "BLP": [f"{p[0]},{p[1]},{p[2]}" for _, p, _ in blocks],
            "BLR": [0] * len(blocks),
            "BlockIds": [1] * len(blocks),
            "BCI": [0] * len(blocks),
            "BlockData": "",
            "BlockState": f"=0,{len(blocks)}",
            "BlockCount": len(blocks),
            "AliveCount": len(blocks),
            "SCs": [
                {
                    "blueprintName": "Turret SC",
                    "ItemNumber": 5,
                    "PersistentSubObjectIndex": 1,
                    "LocalPosition": "0,4,0",
                    "LocalRotation": "0,0.3826834,0,0.9238795",
                    "BLP": ["0,0,0", "0,0,1"],
                    "BLR": [0, 0],
                    "BlockIds": [1, 1],
                    "BCI": [0, 0],
                    "BlockData": "",
                    "BlockState": "=0,2",
                    "BlockCount": 2,
                    "AliveCount": 2,
                    "SCs": [],
                }
            ],
        },
    }
    raw_snapshot = copy.deepcopy(raw_bp)
    bp_path = bp_dir / "cube_hull.blueprint"
    bp_path.write_text(json.dumps(raw_bp), encoding="utf-8")

    # 1. Load blueprint and verify ConstructBlockList + occluded_flags (only center (1,1,1) = index 13 is occluded)
    load_resp = client.post("/api/blueprints/load", json={"path": str(bp_path)})
    assert load_resp.status_code == 200, load_resp.text
    loaded_scene = load_resp.json()
    occ = loaded_scene["instances"]["occluded_flags"]
    assert sum(occ) == 1
    assert occ[13] == 1  # (1,1,1)

    # 2. Open workspace and verify delta delete of neighbor (1,2,1) (index 16) un-occludes center (index 13)!
    ws_open = client.post("/api/editor/open", json={"path": str(bp_path)})
    assert ws_open.status_code == 200, ws_open.text
    ws_id = ws_open.json()["workspace_id"]

    del_resp = client.post(
        f"/api/editor/{ws_id}/ops",
        json={
            "op": {"type": "delete_blocks", "construct_index": 0, "block_indices": [16]},
            "response_mode": "delta",
        },
    )
    assert del_resp.status_code == 200, del_resp.text
    dd = del_resp.json()
    assert dd["response_mode"] == "delta"
    assert dd["scene"] is None
    assert dd["patch"]["removed_instance_indices"] == [16]
    assert [13, 0] in dd["patch"]["occlusion_updates"]

    # Tombstoned block 16 returns 404, surviving block 13 returns 200 with real block_id
    rev_bp_id = f"{ws_id}_r{dd['revision']}"
    assert client.get(f"/api/blueprints/{rev_bp_id}/block/0/16").status_code == 404
    b13 = client.get(f"/api/blueprints/{rev_bp_id}/block/0/13")
    assert b13.status_code == 200
    assert b13.json()["block_id"] == 1

    # 3. Undo restores block 16 at exact slot 16 and re-occludes block 13!
    undo_resp = client.post(f"/api/editor/{ws_id}/undo", json={"response_mode": "delta"})
    assert undo_resp.status_code == 200, undo_resp.text
    ud = undo_resp.json()
    assert ud["response_mode"] == "delta"
    assert ud["patch"]["added"]["instance_indices"] == [16]
    assert [13, 1] in ud["patch"]["occlusion_updates"]

    # 4. Place Alloy block at (10,0,0), verify real non-(-1) block_id, and check GET /api/editor/{ws_id}
    place_resp = client.post(
        f"/api/editor/{ws_id}/ops",
        json={
            "op": {
                "type": "place_blocks",
                "construct_index": 0,
                "blocks": [{"guid": ALLOY, "position": [10, 0, 0], "rotation_index": 0}],
            },
            "response_mode": "delta",
        },
    )
    assert place_resp.status_code == 200
    pd = place_resp.json()
    new_b_idx = pd["patch"]["added"]["block_indices"][0]
    b_new = client.get(f"/api/blueprints/{ws_id}_r{pd['revision']}/block/0/{new_b_idx}")
    assert b_new.status_code == 200
    assert b_new.json()["block_id"] == 2  # matches ItemDictionary["2"] = ALLOY, never -1

    resync = client.get(f"/api/editor/{ws_id}")
    assert resync.status_code == 200
    assert resync.json()["scene"]["summary"]["total_blocks"] == len(blocks) + 3

    # 5. Export (materialize_raw) must NEVER mutate original_raw or untouched sub-construct in place (Backend H1)
    exp = client.get(f"/api/editor/{ws_id}/export")
    assert exp.status_code == 200
    app_state = client.app.state.ftd_cad
    ws_obj = app_state.get_workspace(ws_id)
    assert ws_obj.original_raw == raw_snapshot
    assert "TotalBlockCount" not in ws_obj.original_raw["Blueprint"]["SCs"][0]

    # 6. 55 renames (overflowing MAX_UNDO_DEPTH=50) must NOT clobber SavedMaterialCost on rename-only craft (Backend H3)
    ws_ren_id = client.post("/api/editor/open", json={"path": str(bp_path)}).json()["workspace_id"]
    for i in range(55):
        r = client.post(
            f"/api/editor/{ws_ren_id}/ops",
            json={"op": {"type": "rename", "name": f"Rename {i}"}, "response_mode": "delta"},
        )
        assert r.status_code == 200
    assert r.json()["summary"]["saved_material_cost"] == 123.45
    exp_ren = json.loads(client.get(f"/api/editor/{ws_ren_id}/export").content)
    assert exp_ren["SavedMaterialCost"] == 123.45

    # 7. Diff response includes world_position / world_rotation on rotated sub-construct (Frontend H4)
    diff_resp = client.post(f"/api/editor/{ws_id}/diff", json={"align_origin": False})
    assert diff_resp.status_code == 200
    sc_diff = diff_resp.json()["constructs"][1]
    assert sc_diff["world_position"] == [0.0, 4.0, 0.0]
    assert len(sc_diff["world_rotation"]) == 4


def test_malformed_overflow_integers_return_400_not_500(perf_env):
    client, _, _ = perf_env
    for label, mutation in (
        ("huge_blr", {"BLR": [10**12]}),
        ("huge_bci", {"BCI": [10**12]}),
        ("huge_bid", {"BlockIds": [10**25]}),
        ("huge_blp", {"BLP": ["99999999999999999999,0,0"]}),
        ("inf_blp", {"BLP": ["inf,0,0"]}),
    ):
        bad_bp = {
            "Name": label,
            "ItemDictionary": {"1": WOOD},
            "Blueprint": {
                "LocalPosition": "0,0,0",
                "LocalRotation": "0,0,0,1",
                "BLP": ["0,0,0"],
                "BLR": [0],
                "BlockIds": [1],
                "BCI": [0],
                "SCs": [],
            },
        }
        bad_bp["Blueprint"].update(mutation)
        resp = client.post(
            "/api/blueprints/upload",
            files={"file": (f"{label}.blueprint", json.dumps(bad_bp).encode("utf-8"), "application/json")},
        )
        # huge_blr / huge_bci / inf_blp safely clamp or parse to 200, while huge_bid / huge_blp return 400 — NEVER 500!
        assert resp.status_code in (200, 400), f"{label} returned {resp.status_code}: {resp.text}"


def test_real_megaship_occlusion_and_soa_parity():
    settings = Settings.from_env()
    if not settings.resolved_mods_dir().exists():
        pytest.skip("Local From The Depths install not found")
    files = discover_blueprint_files(settings.blueprint_dirs)
    if not files:
        pytest.skip("No local blueprints discovered")

    catalog = load_or_build_catalog(settings)
    sample = max(files, key=lambda f: f["size_bytes"])
    loaded = parse_blueprint_file(sample["path"], catalog)
    assert isinstance(loaded.construct_blocks[0], ConstructBlockList)

    occ = loaded.scene["instances"]["occluded_flags"]
    assert len(occ) == loaded.scene["instances"]["count"]
    ws = BlueprintWorkspace.from_loaded(loaded, catalog)
    ws_scene = ws.to_response(include_instances=True)["scene"]
    assert ws_scene["instances"]["occluded_flags"] == occ
