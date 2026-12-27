"""Tier 4 structural CAD editor, lossless serializer, and safe-export tests."""

from __future__ import annotations

import base64
import json
import struct
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ftd_cad.api import create_app
from ftd_cad.blueprint import parse_blueprint_data, parse_blueprint_file
from ftd_cad.catalog import load_or_build_catalog
from ftd_cad.config import Settings, discover_blueprint_files
from ftd_cad.editor import BlueprintWorkspace, MirrorConfig, compute_mirrored_placement
from ftd_cad.rotations import blr_matrix, mirror_blr, rotate_blr_90
from ftd_cad.serializer import (
    decode_block_data_records,
    decode_block_states,
    encode_block_data_records,
    encode_block_states,
    get_construct_node,
)

MESH_CUBE = "0351e648-f409-430d-b45f-ec58f7b1623f"
MESH_SLOPE_L = "9cf42e3c-1e19-4620-88a3-4e59dcd4959e"
MESH_SLOPE_R = "c7ce44f6-b0f0-42aa-977c-4f979dd9535a"
MESH_BEAM_4M = "44444444-4444-4444-8444-444444444444"

WOOD = "aaaaaaaa-1111-4111-8111-111111111111"
ALLOY = "bbbbbbbb-2222-4222-8222-222222222222"
METAL = "bbbbbbbb-2222-4222-8222-333333333333"
WOOD_SLOPE_L = "aaaaaaaa-1111-4111-8111-111111111101"
WOOD_SLOPE_R = "aaaaaaaa-1111-4111-8111-111111111102"
ALLOY_SLOPE_L = "bbbbbbbb-2222-4222-8222-222222222201"
ALLOY_SLOPE_R = "bbbbbbbb-2222-4222-8222-222222222202"
ALLOY_BEAM_4M = "bbbbbbbb-2222-4222-8222-222222222204"
HEART = "cccccccc-3333-4333-8333-333333333333"
AMMO = "dddddddd-4444-4444-8444-444444444444"
TURRET = "eeeeeeee-5555-4555-8555-555555555555"


def _make_record_body(payload_a: bytes, payload_b: bytes = b"") -> bytes:
    return struct.pack("<IH", len(payload_a), len(payload_b)) + payload_a + payload_b


def _item(
    guid: str,
    name: str,
    *,
    ac: float,
    cost: float = 5.0,
    class_name: str = "Block",
    structural: bool = True,
    mesh_guid: str | None = MESH_CUBE,
    size_pos: tuple[int, int, int] = (0, 0, 0),
    size_neg: tuple[int, int, int] = (0, 0, 0),
    lat_mirror: str | None = None,
    vert_mirror: str | None = None,
) -> dict[str, Any]:
    sx = size_neg[0] + size_pos[0] + 1
    sy = size_neg[1] + size_pos[1] + 1
    sz = size_neg[2] + size_pos[2] + 1
    out: dict[str, Any] = {
        "ComponentId": {"Guid": guid, "Name": name},
        "DisplayName": name,
        "Code": {"ClassName": class_name},
        "Cost": {"Material": cost},
        "Weight": 10.0,
        "Health": 200.0,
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
            "ExplosionOnDeath": 0,
            "Flammability": 0,
        },
    }
    if mesh_guid:
        out["MeshReference"] = {
            "IsValidReference": True,
            "Reference": {"Guid": mesh_guid, "Name": mesh_guid},
        }
    if lat_mirror:
        out["MirrorLaterialFlipReplacementReference"] = {
            "IsValidReference": True,
            "Reference": {"Guid": lat_mirror, "Name": lat_mirror},
        }
    if vert_mirror:
        out["MirrorVerticalFlipReplacementReference"] = {
            "IsValidReference": True,
            "Reference": {"Guid": vert_mirror, "Name": vert_mirror},
        }
    return out


ITEM_IDS: dict[int, str] = {
    1: WOOD,
    2: ALLOY,
    3: METAL,
    4: WOOD_SLOPE_L,
    5: WOOD_SLOPE_R,
    6: ALLOY_SLOPE_L,
    7: ALLOY_SLOPE_R,
    8: ALLOY_BEAM_4M,
    9: HEART,
    10: AMMO,
    11: TURRET,
}


def _blueprint(
    blocks: list[tuple[int, tuple[int, int, int], int]],
    *,
    block_data: str = "",
    block_string_data_ids: list[int] | None = None,
    block_string_data: list[str] | None = None,
    scs: list[dict[str, Any]] | None = None,
    name: str = "Synthetic CAD Craft",
) -> dict[str, Any]:
    return {
        "FileModelVersion": {"Major": 1, "Minor": 0},
        "Name": name,
        "Version": 1,
        "SavedTotalBlockCount": len(blocks) + sum(len(sc.get("BlockIds") or []) for sc in (scs or [])),
        "SavedMaterialCost": 0.0,
        "ContainedMaterialCost": 123.5,
        "ItemDictionary": {str(k): v for k, v in ITEM_IDS.items()},
        "Blueprint": {
            "GameVersion": "synthetic-4.4",
            "LocalPosition": "0,0,0",
            "LocalRotation": "0,0,0,1",
            "COL": ["0,0,0,0", "1,0,0,1", "0,1,0,1", "0,0,1,1"] + ["0.5,0.5,0.5,1"] * 28,
            "CSI": [0.0, 1.0, -1.0],
            "VehicleData": "UNTOUCHED_VEHICLE_DATA_SENTINEL",
            "BLP": [f"{p[0]},{p[1]},{p[2]}" for _, p, _ in blocks],
            "BLR": [r for _, _, r in blocks],
            "BlockIds": [bid for bid, _, _ in blocks],
            "BCI": [0] * len(blocks),
            "BlockData": block_data,
            "BlockState": f"=0,{len(blocks)}" if blocks else "",
            "BlockStringDataIds": block_string_data_ids or [],
            "BlockStringData": block_string_data or [],
            "BlockCount": len(blocks),
            "TotalBlockCount": len(blocks),
            "AliveCount": len(blocks),
            "SCs": scs or [],
        },
    }


def _subconstruct(
    blocks: list[tuple[int, tuple[int, int, int], int]],
    *,
    block_data: str = "",
    local_pos: tuple[float, float, float] = (0.0, 2.0, 0.0),
    name: str = "Main Turret",
) -> dict[str, Any]:
    return {
        "blueprintName": name,
        "ItemNumber": 11,
        "PersistentSubObjectIndex": 1,
        "LocalPosition": f"{local_pos[0]},{local_pos[1]},{local_pos[2]}",
        "LocalRotation": "0,0,0,1",
        "BLP": [f"{p[0]},{p[1]},{p[2]}" for _, p, _ in blocks],
        "BLR": [r for _, _, r in blocks],
        "BlockIds": [bid for bid, _, _ in blocks],
        "BCI": [0] * len(blocks),
        "BlockData": block_data,
        "BlockState": f"=0,{len(blocks)}" if blocks else "",
        "BlockCount": len(blocks),
        "TotalBlockCount": len(blocks),
        "AliveCount": len(blocks),
        "SCs": [],
    }


@pytest.fixture
def editor_env(tmp_path: Path):
    game = tmp_path / "game"
    mods = game / "From_The_Depths_Data" / "StreamingAssets" / "Mods"
    specs = [
        ("Core_Structural", "Wood.item", _item(WOOD, "Wood Block", ac=8, cost=1)),
        ("Core_Structural", "Alloy.item", _item(ALLOY, "Light-weight Alloy Block", ac=35, cost=5)),
        ("Core_Structural", "Metal.item", _item(METAL, "Metal Block", ac=40, cost=5)),
        (
            "Core_Structural",
            "WoodSlopeL.item",
            _item(
                WOOD_SLOPE_L,
                "Wood 1m offset left",
                ac=8,
                cost=1,
                mesh_guid=MESH_SLOPE_L,
                lat_mirror=WOOD_SLOPE_R,
                vert_mirror=WOOD_SLOPE_R,
            ),
        ),
        (
            "Core_Structural",
            "WoodSlopeR.item",
            _item(
                WOOD_SLOPE_R,
                "Wood 1m offset right",
                ac=8,
                cost=1,
                mesh_guid=MESH_SLOPE_R,
                lat_mirror=WOOD_SLOPE_L,
                vert_mirror=WOOD_SLOPE_L,
            ),
        ),
        (
            "Core_Structural",
            "AlloySlopeL.item",
            _item(
                ALLOY_SLOPE_L,
                "Alloy 1m offset left",
                ac=35,
                cost=5,
                mesh_guid=MESH_SLOPE_L,
                lat_mirror=ALLOY_SLOPE_R,
                vert_mirror=ALLOY_SLOPE_R,
            ),
        ),
        (
            "Core_Structural",
            "AlloySlopeR.item",
            _item(
                ALLOY_SLOPE_R,
                "Alloy 1m offset right",
                ac=35,
                cost=5,
                mesh_guid=MESH_SLOPE_R,
                lat_mirror=ALLOY_SLOPE_L,
                vert_mirror=ALLOY_SLOPE_L,
            ),
        ),
        (
            "Core_Structural",
            "AlloyBeam4m.item",
            _item(
                ALLOY_BEAM_4M,
                "Alloy Beam 4m",
                ac=35,
                cost=20,
                mesh_guid=MESH_BEAM_4M,
                size_pos=(0, 0, 3),
            ),
        ),
        ("Core_AI", "AIMainframe.item", _item(HEART, "AI Mainframe", ac=20, cost=50, class_name="AIMainframe", structural=False)),
        ("Core_Resource", "AmmoBarrel.item", _item(AMMO, "Ammo Barrel", ac=1, cost=20, class_name="AmmoBarrel", structural=False)),
        ("Core_Constructs", "Turret.item", _item(TURRET, "Block Turret One Axis", ac=15, cost=30, class_name="Turret360Precision", structural=False)),
    ]
    for mod_name, fname, payload in specs:
        d = mods / mod_name / "Items"
        d.mkdir(parents=True, exist_ok=True)
        (d / fname).write_text(json.dumps(payload), encoding="utf-8")

    bp_dir = tmp_path / "blueprints"
    bp_dir.mkdir()
    settings = Settings(
        game_dir=game,
        blueprint_dirs=(bp_dir,),
        catalog_cache_path=tmp_path / "catalog.json",
        frontend_dist_dir=tmp_path / "dist",
    )
    with TestClient(create_app(settings=settings)) as client:
        yield client, bp_dir


def test_block_data_and_state_roundtrip_and_corrupt_framing():
    body_0 = _make_record_body(b"deleted_block_payload")
    body_1 = _make_record_body(b"ai_mainframe_cfg_bytes", b"extra_named_bytes")
    encoded = encode_block_data_records({0: body_0, 1: body_1})
    decoded = decode_block_data_records(encoded)
    assert decoded == {0: body_0, 1: body_1}

    remapped = encode_block_data_records({0: decoded[1]})
    assert decode_block_data_records(remapped) == {0: body_1}

    with pytest.raises(ValueError):
        decode_block_data_records(base64.b64encode(b"\x00\x00").decode())
    with pytest.raises(ValueError):
        # Claim 100 bytes but provide only 2
        bad = b"\x00\x00\x00" + struct.pack("<IH", 100, 0) + b"ab"
        decode_block_data_records(base64.b64encode(bad).decode())

    assert decode_block_states("=0,4", 4) == ["0", "0", "0", "0"]
    assert encode_block_states(["0", "0", "0"]) == "=0,3"
    assert encode_block_states(["0", "1", "0"]) == "010"


def test_rotation_mirror_and_90deg_step_identities():
    for i in range(24):
        assert mirror_blr(mirror_blr(i, "x", "x"), "x", "x") == i
        assert mirror_blr(mirror_blr(i, "y", "y"), "y", "y") == i
        assert mirror_blr(mirror_blr(i, "z", "z"), "z", "z") == i
        for axis in ("x", "y", "z"):
            r = i
            for _ in range(4):
                r = rotate_blr_90(r, axis, 1)
            assert r == i


def test_editor_palette_open_place_collision_undo_redo_and_export_guards(editor_env):
    client, bp_dir = editor_env

    # Palette endpoint
    pal = client.get("/api/catalog/palette", params={"q": "alloy"})
    assert pal.status_code == 200, pal.text
    pal_data = pal.json()
    assert any(it["guid"] == ALLOY for it in pal_data["items"])
    assert "Alloy" in pal_data["refit_materials"]
    assert "Wood" in pal_data["refit_materials"]

    # Open validation
    assert client.post("/api/editor/open", json={}).status_code == 400
    assert client.post("/api/editor/open", json={"blank": True, "path": str(bp_dir / "x.blueprint")}).status_code == 400

    # Open blank workspace with include_instances=False (Tier 5 readiness!)
    opened = client.post("/api/editor/open", json={"blank": True, "name": "Starter Craft", "include_instances": False})
    assert opened.status_code == 200, opened.text
    ws = opened.json()
    ws_id = ws["workspace_id"]
    assert ws["dirty"] is False
    assert ws["scene"]["instances"]["count"] == 0

    # Place a 4m Alloy Beam at (0, 0, 0) with BLR=0 (occupies z=0,1,2,3)
    res1 = client.post(
        f"/api/editor/{ws_id}/ops",
        json={
            "op": {
                "type": "place_blocks",
                "construct_index": 0,
                "blocks": [{"guid": ALLOY_BEAM_4M, "position": [0, 0, 0], "rotation_index": 0, "color_index": 1}],
                "overwrite": False,
            }
        },
    )
    assert res1.status_code == 200, res1.text
    assert res1.json()["last_op"]["placed"] == 1
    assert res1.json()["scene"]["summary"]["total_blocks"] == 1

    # Colliding placement at (0, 0, 2) with overwrite=False must be skipped!
    res_skip = client.post(
        f"/api/editor/{ws_id}/ops",
        json={
            "op": {
                "type": "place_blocks",
                "construct_index": 0,
                "blocks": [{"guid": WOOD, "position": [0, 0, 2], "rotation_index": 0, "color_index": 0}],
                "overwrite": False,
            }
        },
    )
    assert res_skip.status_code == 200
    assert res_skip.json()["last_op"]["placed"] == 0
    assert res_skip.json()["last_op"]["skipped"] == 1
    assert res_skip.json()["scene"]["summary"]["total_blocks"] == 1

    # Colliding placement at (0, 0, 2) with overwrite=True removes the 4m beam and places Wood!
    res_ov = client.post(
        f"/api/editor/{ws_id}/ops",
        json={
            "op": {
                "type": "place_blocks",
                "construct_index": 0,
                "blocks": [{"guid": WOOD, "position": [0, 0, 2], "rotation_index": 0, "color_index": 2}],
                "overwrite": True,
            }
        },
    )
    assert res_ov.status_code == 200
    assert res_ov.json()["last_op"]["placed"] == 1
    assert res_ov.json()["last_op"]["deleted"] == 1
    assert res_ov.json()["can_undo"] is True

    # Undo restores the 4m beam; Redo brings back Wood
    undone = client.post(f"/api/editor/{ws_id}/undo", json={}).json()
    assert undone["can_redo"] is True
    assert undone["scene"]["summary"]["total_volume_voxels"] == 4
    redone = client.post(f"/api/editor/{ws_id}/redo", json={}).json()
    assert redone["scene"]["summary"]["total_volume_voxels"] == 1

    # Export download returns valid re-parseable FtD blueprint JSON
    exp = client.get(f"/api/editor/{ws_id}/export")
    assert exp.status_code == 200
    assert "attachment" in exp.headers.get("content-disposition", "")
    exported_json = json.loads(exp.content)
    assert exported_json["Name"] == "Starter Craft"
    assert len(exported_json["Blueprint"]["BlockIds"]) == 1

    # Save copy guards: 200 new file, 409 conflict on overwrite, 400 path sep, 403 outside dir
    saved = client.post(f"/api/editor/{ws_id}/save-copy", json={"filename": "my_starter"})
    assert saved.status_code == 200, saved.text
    saved_path = Path(saved.json()["saved_path"])
    assert saved_path.is_file() and saved_path.name == "my_starter.blueprint"
    assert client.post(f"/api/editor/{ws_id}/save-copy", json={"filename": "my_starter.blueprint"}).status_code == 409
    assert client.post(f"/api/editor/{ws_id}/save-copy", json={"filename": "../escape.blueprint"}).status_code == 400
    assert client.post(
        f"/api/editor/{ws_id}/save-copy",
        json={"filename": "outside.blueprint", "target_dir": str(bp_dir.parent)},
    ).status_code == 403


def test_mirror_symmetry_box_fill_hollow_refit_and_subconstruct_lossless_blockdata(editor_env):
    client, bp_dir = editor_env

    # Craft with Main Hull (Wood + AI Mainframe with binary BlockData + BlockStringData) AND Sub-Construct 1 (Turret with Wood Slope + BlockData)
    ai_body = _make_record_body(b"AI_MAINFRAME_SECRET_CONFIG_1234", b"AI_NAME_META")
    turret_body = _make_record_body(b"TURRET_SUB_BLOCKDATA_5678")
    raw_bp = _blueprint(
        [(1, (0, 0, 0), 0), (9, (0, 1, 0), 0), (4, (2, 0, 0), 1)],
        block_data=encode_block_data_records({1: ai_body}),
        block_string_data_ids=[1],
        block_string_data=["Main AI Label"],
        scs=[
            _subconstruct(
                [(1, (0, 0, 0), 0), (4, (1, 0, 0), 0)],
                block_data=encode_block_data_records({0: turret_body}),
            )
        ],
    )
    src_path = bp_dir / "source_ship.blueprint"
    src_path.write_text(json.dumps(raw_bp), encoding="utf-8")

    ws_resp = client.post("/api/editor/open", json={"path": str(src_path)})
    assert ws_resp.status_code == 200, ws_resp.text
    ws_id = ws_resp.json()["workspace_id"]

    # 1. Delete block 0 (Wood at 0,0,0) on Main Hull -> AI Mainframe shifts from index 1 -> 0!
    del_resp = client.post(
        f"/api/editor/{ws_id}/ops",
        json={"op": {"type": "delete_blocks", "construct_index": 0, "block_indices": [0]}},
    )
    assert del_resp.status_code == 200, del_resp.text
    assert del_resp.json()["last_op"]["deleted"] == 1

    # Verify exported JSON preserved AI Mainframe's exact binary BlockData shifted to index 0, BlockStringDataIds shifted to [0], and VehicleData untouched!
    exported = json.loads(client.get(f"/api/editor/{ws_id}/export").content)
    assert exported["Blueprint"]["VehicleData"] == "UNTOUCHED_VEHICLE_DATA_SENTINEL"
    assert exported["ContainedMaterialCost"] == 123.5
    assert decode_block_data_records(exported["Blueprint"]["BlockData"]) == {0: ai_body}
    assert exported["Blueprint"]["BlockStringDataIds"] == [0]
    assert exported["Blueprint"]["BlockStringData"] == ["Main AI Label"]

    # 2. Mirror symmetry placement across X=0.0 of an asymmetric Wood Slope Left at (3, 0, 0) BLR=1
    mir_resp = client.post(
        f"/api/editor/{ws_id}/ops",
        json={
            "op": {
                "type": "place_blocks",
                "construct_index": 0,
                "blocks": [{"guid": WOOD_SLOPE_L, "position": [3, 0, 0], "rotation_index": 1, "color_index": 0}],
                "mirror": {"enabled": True, "axis": "x", "plane": 0.0},
            }
        },
    )
    assert mir_resp.status_code == 200, mir_resp.text
    assert mir_resp.json()["last_op"]["placed"] == 2
    exported_mir = json.loads(client.get(f"/api/editor/{ws_id}/export").content)
    id_to_guid = {int(k): v for k, v in exported_mir["ItemDictionary"].items()}
    bp_node = exported_mir["Blueprint"]
    pos_map = {
        bp_node["BLP"][i]: (id_to_guid[bp_node["BlockIds"][i]], bp_node["BLR"][i])
        for i in range(len(bp_node["BlockIds"]))
    }
    assert pos_map["3,0,0"] == (WOOD_SLOPE_L, 1)
    assert pos_map["-3,0,0"] == (WOOD_SLOPE_R, mirror_blr(1, "x", "x"))

    # 3. Bulk Material Refit: Wood -> Alloy on Main Hull (preserves left/right slopes AND skips AI Mainframe!)
    refit_resp = client.post(
        f"/api/editor/{ws_id}/ops",
        json={
            "op": {
                "type": "refit_material",
                "construct_index": 0,
                "from_material": "Wood",
                "to_material": "Alloy",
            }
        },
    )
    assert refit_resp.status_code == 200, refit_resp.text
    assert refit_resp.json()["last_op"]["changed"] == 3
    exported_refit = json.loads(client.get(f"/api/editor/{ws_id}/export").content)
    id_to_guid2 = {int(k): v for k, v in exported_refit["ItemDictionary"].items()}
    bp_node2 = exported_refit["Blueprint"]
    pos_map2 = {
        bp_node2["BLP"][i]: id_to_guid2[bp_node2["BlockIds"][i]]
        for i in range(len(bp_node2["BlockIds"]))
    }
    assert pos_map2["3,0,0"] == ALLOY_SLOPE_L
    assert pos_map2["-3,0,0"] == ALLOY_SLOPE_R
    assert pos_map2["0,1,0"] == HEART  # untouched!

    # 4. Edit Sub-Construct 1 (Turret): hollow 3x3x3 Alloy shell + refit Wood -> Alloy without touching Main Hull!
    sc_fill = client.post(
        f"/api/editor/{ws_id}/ops",
        json={
            "op": {
                "type": "fill_box",
                "construct_index": 1,
                "min_pos": [5, 0, 5],
                "max_pos": [7, 2, 7],
                "guid": ALLOY,
                "rotation_index": 0,
                "color_index": 1,
                "hollow": True,
                "overwrite": False,
            }
        },
    )
    assert sc_fill.status_code == 200, sc_fill.text
    # 3x3x3 cube has 27 voxels minus 1 interior voxel = 26 shell blocks
    assert sc_fill.json()["last_op"]["placed"] == 26
    exported_sc = json.loads(client.get(f"/api/editor/{ws_id}/export").content)
    assert decode_block_data_records(exported_sc["Blueprint"]["SCs"][0]["BlockData"]) == {0: turret_body}
    assert decode_block_data_records(exported_sc["Blueprint"]["BlockData"]) == {0: ai_body}

    # 5. Live Diff vs Original & Live Lint on unsaved workspace!
    diff_resp = client.post(f"/api/editor/{ws_id}/diff", json={"align_origin": False})
    assert diff_resp.status_code == 200, diff_resp.text
    diff_data = diff_resp.json()
    assert diff_data["summary"]["added_blocks"] >= 28
    # Verify diff block inspection works via cached diff_id
    assert client.get(f"/api/diff/{diff_data['diff_id']}/block/0").status_code == 200

    lint_resp = client.post(f"/api/editor/{ws_id}/lint", json={"include_surrounding_armor": True})
    assert lint_resp.status_code == 200, lint_resp.text
    lint_data = lint_resp.json()
    assert lint_data["summary"]["total_blocks"] == exported_sc["SavedTotalBlockCount"]
    assert client.get(f"/api/lint/{lint_data['lint_id']}/block/0").status_code == 200

    # Original file on disk must remain completely untouched!
    assert json.loads(src_path.read_text(encoding="utf-8")) == raw_bp


def test_real_blueprint_lossless_blockdata_roundtrip():
    """Open a real local blueprint with binary BlockData, mutate it, export, and verify lossless integrity."""
    settings = Settings.from_env()
    mods_dir = settings.resolved_mods_dir()
    if not mods_dir.exists():
        pytest.skip("Local From The Depths install not found")
    files = discover_blueprint_files(settings.blueprint_dirs)
    if not files:
        pytest.skip("No local blueprints discovered")

    catalog = load_or_build_catalog(settings)
    # Find a medium real blueprint that actually contains non-empty binary BlockData
    chosen_loaded = None
    for entry in sorted(files, key=lambda f: f["size_bytes"]):
        if entry["size_bytes"] < 20_000 or entry["size_bytes"] > 500_000:
            continue
        loaded = parse_blueprint_file(entry["path"], catalog)
        bd = (loaded.raw_data or {}).get("Blueprint", {}).get("BlockData") or ""
        if bd and len(loaded.construct_blocks[0]) >= 10:
            chosen_loaded = loaded
            break
    if chosen_loaded is None:
        pytest.skip("No medium real blueprint with BlockData found")

    orig_records = decode_block_data_records(chosen_loaded.raw_data["Blueprint"]["BlockData"])
    assert len(orig_records) > 0

    ws = BlueprintWorkspace.from_loaded(chosen_loaded, catalog)
    # Delete a block at index 0 (shifting all subsequent BlockData indices down by 1!)
    ws.apply_operation({"type": "delete_blocks", "construct_index": 0, "block_indices": [0]})
    exported_bytes = ws.export_bytes()
    reparsed_raw = json.loads(exported_bytes.decode("utf-8"))

    # Verify every surviving BlockData record shifted cleanly by -1 with bit-for-bit identical payload!
    new_records = decode_block_data_records(reparsed_raw["Blueprint"]["BlockData"])
    expected_records = {idx - 1: body for idx, body in orig_records.items() if idx > 0}
    assert new_records == expected_records

    # Verify the exported blueprint re-parses cleanly through parse_blueprint_data
    reparsed_loaded = parse_blueprint_data(reparsed_raw, catalog, name="Roundtrip Check")
    assert reparsed_loaded.scene["summary"]["total_blocks"] == chosen_loaded.scene["summary"]["total_blocks"] - 1


def test_review_fixes_mirror_axes_multivoxel_fill_bounds_and_regions(editor_env):
    """Regression suite covering Y/Z mirror parity, half-int planes, multi-voxel fill/delete/bounds,
    copy_paste_region, mirror_region, delete_region, paint_region, and rename."""
    client, bp_dir = editor_env

    opened = client.post("/api/editor/open", json={"blank": True, "name": "Original Name"})
    assert opened.status_code == 200, opened.text
    ws_id = opened.json()["workspace_id"]

    # 1. Y and Z mirror symmetry on asymmetric slope uses local X mirror axis
    for axis, pos, expected_pos in (("y", [2, 3, 1], "2,-3,1"), ("z", [2, 1, 4], "2,1,-4")):
        r = client.post(
            f"/api/editor/{ws_id}/ops",
            json={
                "op": {
                    "type": "place_blocks",
                    "construct_index": 0,
                    "blocks": [{"guid": WOOD_SLOPE_L, "position": pos, "rotation_index": 1, "color_index": 0}],
                    "mirror": {"enabled": True, "axis": axis, "plane": 0.0},
                }
            },
        )
        assert r.status_code == 200, r.text
        assert r.json()["last_op"]["placed"] == 2
        exp = json.loads(client.get(f"/api/editor/{ws_id}/export").content)
        id_map = {int(k): v for k, v in exp["ItemDictionary"].items()}
        bp = exp["Blueprint"]
        pmap = {bp["BLP"][i]: (id_map[bp["BlockIds"][i]], bp["BLR"][i]) for i in range(len(bp["BlockIds"]))}
        assert pmap[expected_pos] == (WOOD_SLOPE_R, mirror_blr(1, axis, "x"))

    # 2. Half-integer mirror plane (0.5) works; non-half-integer (0.25) is rejected with 400
    bad_plane = client.post(
        f"/api/editor/{ws_id}/ops",
        json={
            "op": {
                "type": "place_blocks",
                "construct_index": 0,
                "blocks": [{"guid": WOOD, "position": [1, 0, 0], "rotation_index": 0}],
                "mirror": {"enabled": True, "axis": "x", "plane": 0.25},
            }
        },
    )
    assert bad_plane.status_code == 400

    half_plane = client.post(
        f"/api/editor/{ws_id}/ops",
        json={
            "op": {
                "type": "place_blocks",
                "construct_index": 0,
                "blocks": [{"guid": WOOD, "position": [1, 0, 0], "rotation_index": 0}],
                "mirror": {"enabled": True, "axis": "x", "plane": 0.5},
            }
        },
    )
    assert half_plane.status_code == 200, half_plane.text
    assert half_plane.json()["last_op"]["placed"] == 2  # (1,0,0) and (0,0,0)

    # 3. Multi-voxel fill_box strict containment + hollow interior + multi-voxel MinCords/MaxCords
    blank2 = client.post("/api/editor/open", json={"blank": True, "name": "Beam Box"}).json()
    ws2 = blank2["workspace_id"]

    # Place a single 4m Alloy Beam at (0,0,0) BLR=0 -> occupies (0,0,0)..(0,0,3)
    p_beam = client.post(
        f"/api/editor/{ws2}/ops",
        json={
            "op": {
                "type": "place_blocks",
                "construct_index": 0,
                "blocks": [{"guid": ALLOY_BEAM_4M, "position": [0, 0, 0], "rotation_index": 0}],
            }
        },
    )
    assert p_beam.status_code == 200, p_beam.text
    exp_beam = json.loads(client.get(f"/api/editor/{ws2}/export").content)
    assert exp_beam["Blueprint"]["MinCords"] == "0,0,0"
    assert exp_beam["Blueprint"]["MaxCords"] == "0,0,3"

    # Self-overlapping mirror skipped cleanly when primary collides (overwrite=False)
    # Beam at (0,0,0) occupies z=0..3; try placing a 4m beam at (0,0,0) mirrored across z=1.5 with overwrite=False
    skip_self = client.post(
        f"/api/editor/{ws2}/ops",
        json={
            "op": {
                "type": "place_blocks",
                "construct_index": 0,
                "blocks": [{"guid": ALLOY_BEAM_4M, "position": [0, 0, 0], "rotation_index": 0}],
                "overwrite": False,
                "mirror": {"enabled": True, "axis": "z", "plane": 1.5},
            }
        },
    )
    assert skip_self.status_code == 200, skip_self.text
    assert skip_self.json()["last_op"]["placed"] == 0
    assert skip_self.json()["last_op"]["skipped"] >= 1

    # Mirrored delete_blocks finds multi-voxel beam placed from the opposite end!
    # Place second 4m beam at (5,0,0) BLR=0 (occupies x=5, z=0..3) and its mirror at (-5,0,3) BLR=2 (occupies x=-5, z=0..3)
    p_pair = client.post(
        f"/api/editor/{ws2}/ops",
        json={
            "op": {
                "type": "place_blocks",
                "construct_index": 0,
                "blocks": [
                    {"guid": ALLOY_BEAM_4M, "position": [5, 0, 0], "rotation_index": 0},
                    {"guid": ALLOY_BEAM_4M, "position": [-5, 0, 3], "rotation_index": 2},
                ],
            }
        },
    )
    assert p_pair.status_code == 200, p_pair.text
    # Delete index 1 (at 5,0,0) with mirror across X=0.0 -> must also delete index 2 (at -5,0,3)!
    d_pair = client.post(
        f"/api/editor/{ws2}/ops",
        json={
            "op": {
                "type": "delete_blocks",
                "construct_index": 0,
                "block_indices": [1],
                "mirror": {"enabled": True, "axis": "x", "plane": 0.0},
            }
        },
    )
    assert d_pair.status_code == 200, d_pair.text
    assert d_pair.json()["last_op"]["deleted"] == 2

    # Multi-voxel hollow fill_box: 3x3x4 box with 4m beam along Z must stay strictly inside box and keep interior empty!
    hollow_beam = client.post(
        f"/api/editor/{ws2}/ops",
        json={
            "op": {
                "type": "fill_box",
                "construct_index": 0,
                "min_pos": [10, 0, 0],
                "max_pos": [12, 2, 3],
                "guid": ALLOY_BEAM_4M,
                "rotation_index": 0,
                "hollow": True,
                "overwrite": False,
            }
        },
    )
    assert hollow_beam.status_code == 200, hollow_beam.text
    # 3x3 perimeter ring = 8 beams of length 4m (center column (11,1,0..3) stays hollow; none protrude past z=3)
    assert hollow_beam.json()["last_op"]["placed"] == 8
    exp_hb = json.loads(client.get(f"/api/editor/{ws2}/export").content)
    assert exp_hb["Blueprint"]["MaxCords"] == "12,2,3"

    # 4. paint_region (box + mirror), copy_paste_region, mirror_region, delete_region, and rename
    paint_res = client.post(
        f"/api/editor/{ws2}/ops",
        json={
            "op": {
                "type": "paint_region",
                "construct_index": 0,
                "min_pos": [10, 0, 0],
                "max_pos": [12, 2, 3],
                "color_index": 3,
            }
        },
    )
    assert paint_res.status_code == 200, paint_res.text
    assert paint_res.json()["last_op"]["changed"] == 8

    copy_res = client.post(
        f"/api/editor/{ws2}/ops",
        json={
            "op": {
                "type": "copy_paste_region",
                "construct_index": 0,
                "min_pos": [10, 0, 0],
                "max_pos": [12, 2, 3],
                "offset": [10, 0, 0],
                "overwrite": False,
            }
        },
    )
    assert copy_res.status_code == 200, copy_res.text
    assert copy_res.json()["last_op"]["placed"] == 8

    mir_reg = client.post(
        f"/api/editor/{ws2}/ops",
        json={
            "op": {
                "type": "mirror_region",
                "construct_index": 0,
                "min_pos": [20, 0, 0],
                "max_pos": [22, 2, 3],
                "axis": "x",
                "plane": 0.0,
                "overwrite": False,
            }
        },
    )
    assert mir_reg.status_code == 200, mir_reg.text
    assert mir_reg.json()["last_op"]["placed"] == 8

    del_reg = client.post(
        f"/api/editor/{ws2}/ops",
        json={
            "op": {
                "type": "delete_region",
                "construct_index": 0,
                "min_pos": [20, 0, 0],
                "max_pos": [22, 2, 3],
                "mirror": {"enabled": True, "axis": "x", "plane": 0.0},
            }
        },
    )
    assert del_reg.status_code == 200, del_reg.text
    assert del_reg.json()["last_op"]["deleted"] == 16

    ren_res = client.post(
        f"/api/editor/{ws2}/ops",
        json={"op": {"type": "rename", "name": "Renamed Cruiser"}},
    )
    assert ren_res.status_code == 200, ren_res.text
    assert ren_res.json()["name"] == "Renamed Cruiser"
    assert json.loads(client.get(f"/api/editor/{ws2}/export").content)["Name"] == "Renamed Cruiser"


def test_legacy_bp_bei_multi_string_workspace_inspect_unicode_and_guards(editor_env):
    """Verify legacy BP1/BP2/BEI & multi-entry BlockStringDataIds, workspace block inspect,
    empty-body POSTs, Unicode export header, and hardened save-copy filename validation."""
    client, bp_dir = editor_env

    raw_bp = _blueprint(
        [(1, (0, 0, 0), 0), (4, (2, 0, 0), 0)],
        block_string_data_ids=[1, 1],
        block_string_data=["Primary Note", "Secondary Note"],
        name="Legacy Ship",
    )
    raw_bp["Blueprint"]["BP1"] = ["1,2,3,4", "5,6,7,8"]
    raw_bp["Blueprint"]["BP2"] = ["9,8,7,6", "4,3,2,1"]
    raw_bp["Blueprint"]["BEI"] = [0.0, 2.0, 1.5, 2.5, 1.0, 1.0, 99.25]
    src_path = bp_dir / "legacy_ship.blueprint"
    src_path.write_text(json.dumps(raw_bp), encoding="utf-8")

    # Open with a custom Unicode name and verify it survives export
    opened = client.post("/api/editor/open", json={"path": str(src_path), "name": "巡洋艦 Alpha"})
    assert opened.status_code == 200, opened.text
    ws = opened.json()
    ws_id = ws["workspace_id"]
    ws_bp_id = ws["scene"]["blueprint_id"]

    # Workspace block inspect (GET /api/blueprints/{ws_bp_id}/block/0/1) returns 200 with mirror metadata!
    detail = client.get(f"/api/blueprints/{ws_bp_id}/block/0/1")
    assert detail.status_code == 200, detail.text
    djson = detail.json()
    assert djson["guid"] == WOOD_SLOPE_L
    assert djson["mirror_lateral_guid"] == WOOD_SLOPE_R
    assert djson["mirror_vertical_guid"] == WOOD_SLOPE_R

    # Delete block 0 -> block 1 shifts to index 0, keeping BP1, BP2, BEI, and BOTH BlockStringData entries!
    del0 = client.post(
        f"/api/editor/{ws_id}/ops",
        json={"op": {"type": "delete_blocks", "construct_index": 0, "block_indices": [0]}},
    )
    assert del0.status_code == 200, del0.text
    exp_resp = client.get(f"/api/editor/{ws_id}/export")
    assert exp_resp.status_code == 200
    cd = exp_resp.headers.get("content-disposition", "")
    assert "attachment;" in cd and "filename*=UTF-8''" in cd
    exported = json.loads(exp_resp.content)
    assert exported["Name"] == "巡洋艦 Alpha"
    bp = exported["Blueprint"]
    assert bp["BP1"] == ["5,6,7,8"]
    assert bp["BP2"] == ["4,3,2,1"]
    assert bp["BEI"] == [0.0, 1.0, 99.25]
    assert bp["BlockStringDataIds"] == [0, 0]
    assert bp["BlockStringData"] == ["Primary Note", "Secondary Note"]

    # Export with custom ?filename= query override works cleanly with Unicode too
    exp_q = client.get(f"/api/editor/{ws_id}/export", params={"filename": "戦艦_test"})
    assert exp_q.status_code == 200
    assert "filename*=UTF-8''" in exp_q.headers.get("content-disposition", "")

    # Empty-body POSTs to /diff, /lint, /undo, /redo must all succeed with 200
    assert client.post(f"/api/editor/{ws_id}/diff").status_code == 200
    assert client.post(f"/api/editor/{ws_id}/lint").status_code == 200
    assert client.post(f"/api/editor/{ws_id}/undo").status_code == 200
    assert client.post(f"/api/editor/{ws_id}/redo").status_code == 200

    # Hardened save-copy filename validation
    for bad_name in (".blueprint", ".hidden", "CON.blueprint", "nul", "ship:1.blueprint", "a" * 260 + ".blueprint"):
        resp = client.post(f"/api/editor/{ws_id}/save-copy", json={"filename": bad_name})
        assert resp.status_code == 400, f"Expected 400 for {bad_name!r}, got {resp.status_code}: {resp.text}"
