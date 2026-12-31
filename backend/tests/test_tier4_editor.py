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
    parse_block_data_tlv,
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

    # Palette endpoint (search, pagination, total_matched, materials, counts, and exact GUID hydration)
    pal = client.get("/api/catalog/palette", params={"q": "alloy"})
    assert pal.status_code == 200, pal.text
    pal_data = pal.json()
    assert any(it["guid"] == ALLOY for it in pal_data["items"])
    assert pal_data["total_matched"] >= len(pal_data["items"])
    assert "Alloy" in pal_data["refit_materials"]
    assert "Wood" in pal_data["refit_materials"]
    assert "Alloy" in pal_data["materials"]
    assert all(cat["count"] >= 1 for cat in pal_data["categories"])

    pal_page = client.get("/api/catalog/palette", params={"limit": 2, "offset": 1})
    assert pal_page.status_code == 200
    assert len(pal_page.json()["items"]) <= 2
    assert pal_page.json()["total_matched"] >= len(pal_page.json()["items"])

    pal_guids = client.get("/api/catalog/palette", params={"guids": f"{ALLOY_BEAM_4M},{WOOD},nonexistent-guid"})
    assert pal_guids.status_code == 200
    guid_items = pal_guids.json()["items"]
    assert [it["guid"] for it in guid_items] == [ALLOY_BEAM_4M, WOOD]
    assert pal_guids.json()["total_matched"] == 2

    # >64 GUIDs or comma-only GUIDs rejected cleanly with 400
    too_many = ",".join(f"g-{i}" for i in range(65))
    assert client.get("/api/catalog/palette", params={"guids": too_many}).status_code == 400
    assert client.get("/api/catalog/palette", params={"guids": ",,,"}).status_code == 400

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


def _build_tlv_body(sections: list[tuple[int, int, list[tuple[int, bytes]]]]) -> bytes:
    """Build a valid ftd_tlv_v1 BlockData record body (without outer 3-byte block_index)."""
    directory = bytearray()
    payload = bytearray()
    for tag_id, reserved, fields in sections:
        pb_off = len(payload)
        directory.append(tag_id & 0xFF)
        directory.append((tag_id >> 8) & 0xFF)
        directory.append((tag_id >> 16) & 0xFF)
        directory.extend(struct.pack("<HH", reserved, pb_off))
        for field_id, val in fields:
            directory_len_check = len(val)
            assert directory_len_check <= 255
            payload.extend(struct.pack("<HB", field_id, len(val)))
            payload.extend(val)
    return struct.pack("<IH", len(directory), len(payload)) + bytes(directory) + bytes(payload)


def test_parse_block_data_tlv_synthetic_fallback_and_real_data():
    # 1. Valid synthetic ftd_tlv_v1 body with 4B, 8B, 12B, non-finite float, and ASCII preview fields
    f4_finite = struct.pack("<f", 3.5)
    f4_nan = struct.pack("<I", 0x7FC00000)
    f8_val = struct.pack("<d", 42.25)
    v12_i32 = struct.pack("<3i", 1, -2, 3)  # -2 (0xFFFFFFFE) is NaN as float32
    v12_f32 = struct.pack("<3f", 1.5, -2.5, 3.0)
    ascii_val = b"RangeFinder_A"
    body = _build_tlv_body([
        (100, 7, [(1, f4_finite), (2, f4_nan), (3, f8_val)]),
        (200, 0, [(10, v12_i32), (11, v12_f32), (12, ascii_val)]),
    ])
    parsed = parse_block_data_tlv(body)
    assert parsed["format"] == "ftd_tlv_v1"
    assert parsed["total_bytes"] == len(body)
    assert parsed["section_count"] == 2
    assert parsed["truncated"] is False
    assert len(parsed["sections"]) == 2
    s0 = parsed["sections"][0]
    assert s0["tag_id"] == 100 and s0["reserved"] == 7
    assert s0["fields"][0]["float32_le"] == pytest.approx(3.5)
    assert "int32_le" in s0["fields"][0]
    assert "float32_le" not in s0["fields"][1]  # NaN omitted
    assert s0["fields"][2]["float64_le"] == pytest.approx(42.25)
    assert "int64_le" in s0["fields"][2]
    s1 = parsed["sections"][1]
    assert s1["tag_id"] == 200
    assert s1["fields"][0]["vec3_i32"] == [1, -2, 3]
    assert "vec3_f32" not in s1["fields"][0]  # 0xFFFFFFFE is NaN as float32
    assert s1["fields"][1]["vec3_f32"] == [1.5, -2.5, 3.0]
    assert "vec3_i32" in s1["fields"][1]
    assert s1["fields"][2]["ascii_preview"] == "RangeFinder_A"

    # C1 control characters (0x80..0x9F) excluded from UTF-8 ascii_preview
    c1_body = _build_tlv_body([(300, 0, [(1, "abc\u009bdef".encode("utf-8"))])])
    c1_parsed = parse_block_data_tlv(c1_body)
    c1_field = c1_parsed["sections"][0]["fields"][0]
    assert c1_field.get("ascii_preview") in ("abc", "def")  # regex fallback extracts clean ASCII run only
    c1_only_body = _build_tlv_body([(301, 0, [(1, "\u0080\u0085\u009f".encode("utf-8"))])])
    assert "ascii_preview" not in parse_block_data_tlv(c1_only_body)["sections"][0]["fields"][0]

    # Empty valid body
    empty_parsed = parse_block_data_tlv(struct.pack("<IH", 0, 0))
    assert empty_parsed["format"] == "ftd_tlv_v1"
    assert empty_parsed["section_count"] == 0
    assert empty_parsed["truncated"] is False
    assert empty_parsed["sections"] == []

    # Oversized valid bodies enforce default caps while preserving exact header metrics
    many_sections = _build_tlv_body([(i + 1, 0, [(1, b"\x01\x02\x03\x04")]) for i in range(70)])
    capped_sec = parse_block_data_tlv(many_sections)
    assert capped_sec["format"] == "ftd_tlv_v1"
    assert capped_sec["total_bytes"] == len(many_sections)
    assert capped_sec["len_a"] == 70 * 7
    assert capped_sec["len_b"] == 70 * 7
    assert capped_sec["section_count"] == 70
    assert capped_sec["truncated"] is True
    assert len(capped_sec["sections"]) == 64

    many_fields = _build_tlv_body([(1, 0, [(j, b"\xaa") for j in range(140)])])
    capped_fld = parse_block_data_tlv(many_fields)
    assert capped_fld["format"] == "ftd_tlv_v1"
    assert capped_fld["total_bytes"] == len(many_fields)
    assert capped_fld["section_count"] == 1
    assert capped_fld["truncated"] is True
    assert len(capped_fld["sections"][0]["fields"]) == 128

    large_payload = _build_tlv_body([
        (i + 1, 0, [(1, b"\x01" * 200)]) for i in range(50)
    ])
    capped_bytes = parse_block_data_tlv(large_payload)
    assert capped_bytes["format"] == "ftd_tlv_v1"
    assert capped_bytes["total_bytes"] == len(large_payload)
    assert capped_bytes["len_a"] == 50 * 7
    assert capped_bytes["len_b"] == 50 * 203
    assert capped_bytes["section_count"] == 50
    assert capped_bytes["truncated"] is True
    rendered_bytes = sum(
        f["length"] for s in capped_bytes["sections"] for f in s["fields"]
    )
    assert rendered_bytes <= 8192

    # Corrupt framing past the section cap MUST still fall back to raw_hex_fallback
    bad_tail_dir = bytearray()
    bad_tail_pb = bytearray()
    for i in range(65):
        off = len(bad_tail_pb)
        bad_tail_dir.extend(struct.pack("<B", (i + 1) & 0xFF) + b"\x00\x00\x00\x00" + struct.pack("<H", off))
        if i < 64:
            bad_tail_pb.extend(struct.pack("<HB", 1, 1) + b"\x00")
        else:
            bad_tail_pb.extend(b"\x01\x00")  # truncated 2-byte TLV header
    bad_tail = struct.pack("<IH", len(bad_tail_dir), len(bad_tail_pb)) + bytes(bad_tail_dir) + bytes(bad_tail_pb)
    assert parse_block_data_tlv(bad_tail)["format"] == "raw_hex_fallback"

    # 2. Malformed/corrupt bodies fall back cleanly without raising
    for bad in (
        b"\x01\x02",  # too short
        struct.pack("<IH", 10, 0) + b"\x00" * 10,  # len_a not multiple of 7
        struct.pack("<IH", 7, 1) + b"\x00" * 7,  # header length mismatch
        struct.pack("<IH", 7, 5) + b"\x01\x00\x00\x00\x00\x01\x00" + b"\x00" * 5,  # first pb_offset != 0
        struct.pack("<IH", 7, 2) + b"\x01\x00\x00\x00\x00\x00\x00" + b"\x01\x00",  # truncated TLV header
        struct.pack("<IH", 7, 4) + b"\x01\x00\x00\x00\x00\x00\x00" + b"\x01\x00\x05\xAA",  # truncated TLV value
        b"\xFF" * 2048,  # truncated hex cap at 1024 bytes
    ):
        fb = parse_block_data_tlv(bad)
        assert fb["format"] == "raw_hex_fallback"
        assert fb["total_bytes"] == len(bad)
        assert fb["truncated"] is (len(bad) > 1024)
        assert len(fb["raw_hex"]) == min(len(bad), 1024) * 2
        assert fb["note"]

    # 3. Verify real FtD blueprint BlockData records parse cleanly as ftd_tlv_v1
    settings = Settings.from_env()
    mods_dir = settings.resolved_mods_dir()
    if not mods_dir.exists():
        pytest.skip("Local From The Depths install not found")
    files = discover_blueprint_files(settings.blueprint_dirs)
    checked = 0
    for entry in sorted(files, key=lambda f: f["size_bytes"]):
        if entry["size_bytes"] < 20_000 or entry["size_bytes"] > 500_000:
            continue
        raw = json.loads(Path(entry["path"]).read_bytes().decode("utf-8-sig"))
        bd = (raw.get("Blueprint") or {}).get("BlockData") or ""
        if not bd:
            continue
        for _, rbody in list(decode_block_data_records(bd).items())[:20]:
            res = parse_block_data_tlv(rbody)
            assert res["format"] == "ftd_tlv_v1"
            checked += 1
        if checked >= 20:
            break
    if checked == 0:
        pytest.skip("No real blueprints with BlockData found")


def test_workspace_get_block_with_raw_data_single_lock(editor_env):
    client, bp_dir = editor_env
    ai_body = _build_tlv_body([(42, 0, [(1, struct.pack("<f", 9.0))])])
    raw_bp = _blueprint(
        [(1, (0, 0, 0), 0), (9, (1, 0, 0), 0)],
        name="Locked Lookup",
        block_data=encode_block_data_records({1: ai_body}),
    )
    p = bp_dir / "locked_lookup.blueprint"
    p.write_text(json.dumps(raw_bp), encoding="utf-8")

    ws_resp = client.post("/api/editor/open", json={"path": str(p)})
    assert ws_resp.status_code == 200
    ws_id = ws_resp.json()["workspace_id"]
    ws = client.app.state.ftd_cad.get_workspace(ws_id)
    assert ws is not None

    detail0, raw0 = ws.get_block_with_raw_data(0, 0)
    assert detail0 is not None and detail0["has_block_data"] is False
    assert raw0 is None
    assert ws.get_block(0, 0) == detail0

    detail1, raw1 = ws.get_block_with_raw_data(0, 1)
    assert detail1 is not None and detail1["has_block_data"] is True
    assert detail1["block_data_bytes"] == len(ai_body)
    assert raw1 == ai_body
    assert ws.get_block(0, 1) == detail1

    assert ws.get_block_with_raw_data(99, 0) == (None, None)
    assert ws.get_block_with_raw_data(0, 99) == (None, None)

    # Also exercise API detail endpoint with include_block_data_tlv=True on the workspace blueprint_id
    bp_id = ws.current_blueprint_id
    api_resp = client.get(f"/api/blueprints/{bp_id}/block/0/1?include_block_data_tlv=true")
    assert api_resp.status_code == 200
    payload = api_resp.json()
    assert payload["has_block_data"] is True
    assert payload["block_data_tlv"]["format"] == "ftd_tlv_v1"
    assert payload["block_data_tlv"]["section_count"] == 1
    assert payload["block_data_tlv"]["truncated"] is False


def test_move_region_overlapping_overwrite_undo_redo_multivoxel_subconstruct_and_blockdata(editor_env):
    client, bp_dir = editor_env

    # Main hull: 3-block overlapping row (0,0,0), (1,0,0), (2,0,0) with AI BlockData at slot 1,
    # plus an external obstacle at (3,0,0), plus a 4m beam at (0,3,0) BLR=0 (occupies z=0..3),
    # plus StringData, BP1, BP2, BEI, and a Sub-Construct with its own BlockData.
    ai_body = _build_tlv_body([(42, 0, [(1, struct.pack("<3i", 10, 20, 30))])])
    sc_body = _build_tlv_body([(99, 0, [(2, b"TurretData")])])
    raw_bp = _blueprint(
        [
            (1, (0, 0, 0), 0),  # 0: Wood
            (9, (1, 0, 0), 0),  # 1: AI Mainframe with BlockData + StringData
            (1, (2, 0, 0), 0),  # 2: Wood
            (3, (3, 0, 0), 0),  # 3: External Metal blocker
            (8, (0, 3, 0), 0),  # 4: 4m Alloy Beam occupying (0,3,0)..(0,3,3)
        ],
        block_data=encode_block_data_records({1: ai_body}),
        block_string_data_ids=[1],
        block_string_data=["Core AI"],
        scs=[_subconstruct([(9, (0, 0, 0), 0), (1, (1, 0, 0), 0)], block_data=encode_block_data_records({0: sc_body}))],
        name="Move Test Craft",
    )
    raw_bp["Blueprint"]["BP1"] = ["1,0,0,0", "2,0,0,0", "3,0,0,0", "4,0,0,0", "5,0,0,0"]
    raw_bp["Blueprint"]["BP2"] = ["10,0,0,0", "20,0,0,0", "30,0,0,0", "40,0,0,0", "50,0,0,0"]
    raw_bp["Blueprint"]["BEI"] = [1.0, 1.0, 77.5]
    src_path = bp_dir / "move_test.blueprint"
    src_path.write_text(json.dumps(raw_bp), encoding="utf-8")

    ws_id = client.post("/api/editor/open", json={"path": str(src_path)}).json()["workspace_id"]

    # 1. Overlapping move_region with empty cutout (slot 0..2 shifted by +1 -> hits external Metal at (3,0,0))
    # With overwrite=False -> MUST abort atomically (400) with zero mutation!
    abort_res = client.post(
        f"/api/editor/{ws_id}/ops",
        json={
            "op": {
                "type": "move_region",
                "construct_index": 0,
                "min_pos": [0, 0, 0],
                "max_pos": [2, 0, 0],
                "offset": [1, 0, 0],
                "overwrite": False,
            }
        },
    )
    assert abort_res.status_code == 400
    assert "collides" in abort_res.json()["detail"].lower()
    assert client.get(f"/api/editor/{ws_id}").json()["revision"] == 0

    # 2. Overlapping move_region shifting left by [-1, 0, 0] (no external hit, overlapping internal voxels!)
    left_res = client.post(
        f"/api/editor/{ws_id}/ops",
        json={
            "op": {
                "type": "move_region",
                "construct_index": 0,
                "min_pos": [0, 0, 0],
                "max_pos": [2, 0, 0],
                "offset": [-1, 0, 0],
                "overwrite": False,
            },
            "response_mode": "delta",
        },
    )
    assert left_res.status_code == 200, left_res.text
    left_op = left_res.json()["last_op"]
    assert left_op["type"] == "move_region"
    assert left_op["changed"] == 3
    assert left_op["deleted"] == 0
    assert left_op["moved_with_block_data"] == 1
    assert "warning" in left_op

    # Undo restores exact original positions
    u1 = client.post(f"/api/editor/{ws_id}/undo", json={"response_mode": "delta"})
    assert u1.status_code == 200
    exp_u1 = json.loads(client.get(f"/api/editor/{ws_id}/export").content)
    assert exp_u1["Blueprint"]["BLP"][:4] == ["0,0,0", "1,0,0", "2,0,0", "3,0,0"]

    # 3. Overlapping move_region with overwrite=True onto external Metal at (3,0,0)
    ov_res = client.post(
        f"/api/editor/{ws_id}/ops",
        json={
            "op": {
                "type": "move_region",
                "construct_index": 0,
                "min_pos": [0, 0, 0],
                "max_pos": [2, 0, 0],
                "offset": [1, 0, 0],
                "overwrite": True,
            },
            "response_mode": "delta",
        },
    )
    assert ov_res.status_code == 200, ov_res.text
    ov_op = ov_res.json()["last_op"]
    assert ov_op["changed"] == 3
    assert ov_op["deleted"] == 1
    assert ov_op["moved_with_block_data"] == 1

    exp_ov = json.loads(client.get(f"/api/editor/{ws_id}/export").content)
    bp_ov = exp_ov["Blueprint"]
    assert bp_ov["BlockCount"] == 4
    assert bp_ov["BLP"] == ["1,0,0", "2,0,0", "3,0,0", "0,3,0"]
    assert decode_block_data_records(bp_ov["BlockData"]) == {1: ai_body}
    assert bp_ov["BlockStringDataIds"] == [1]
    assert bp_ov["BlockStringData"] == ["Core AI"]
    assert bp_ov["BP1"] == ["1,0,0,0", "2,0,0,0", "3,0,0,0", "5,0,0,0"]
    assert bp_ov["BP2"] == ["10,0,0,0", "20,0,0,0", "30,0,0,0", "50,0,0,0"]
    assert bp_ov["BEI"] == [1.0, 1.0, 77.5]

    # Undo of overwrite=True MUST cleanly restore the overwritten Metal block AND move all 3 back without overlap!
    u2 = client.post(f"/api/editor/{ws_id}/undo", json={"response_mode": "delta"})
    assert u2.status_code == 200
    exp_u2 = json.loads(client.get(f"/api/editor/{ws_id}/export").content)
    assert exp_u2["Blueprint"]["BlockCount"] == 5
    assert exp_u2["Blueprint"]["BLP"][:4] == ["0,0,0", "1,0,0", "2,0,0", "3,0,0"]
    assert decode_block_data_records(exp_u2["Blueprint"]["BlockData"]) == {1: ai_body}

    # Redo re-applies cleanly
    r2 = client.post(f"/api/editor/{ws_id}/redo", json={"response_mode": "delta"})
    assert r2.status_code == 200
    exp_r2 = json.loads(client.get(f"/api/editor/{ws_id}/export").content)
    assert exp_r2["Blueprint"]["BlockCount"] == 4
    assert exp_r2["Blueprint"]["BLP"] == ["1,0,0", "2,0,0", "3,0,0", "0,3,0"]

    # 4. Multi-voxel 4m beam move overlapping itself (z=0..3 -> z=2..5)
    beam_res = client.post(
        f"/api/editor/{ws_id}/ops",
        json={
            "op": {
                "type": "move_region",
                "construct_index": 0,
                "min_pos": [0, 3, 2],
                "max_pos": [0, 3, 2],
                "offset": [0, 0, 2],
                "overwrite": False,
            }
        },
    )
    assert beam_res.status_code == 200, beam_res.text
    assert beam_res.json()["last_op"]["changed"] == 1
    exp_beam = json.loads(client.get(f"/api/editor/{ws_id}/export").content)
    assert exp_beam["Blueprint"]["BLP"][3] == "0,3,2"
    assert exp_beam["Blueprint"]["MaxCords"] == "3,3,5"

    # 5. Sub-construct local move preserves SC BlockData
    sc_move = client.post(
        f"/api/editor/{ws_id}/ops",
        json={
            "op": {
                "type": "move_region",
                "construct_index": 1,
                "min_pos": [0, 0, 0],
                "max_pos": [1, 0, 0],
                "offset": [0, 1, 0],
            }
        },
    )
    assert sc_move.status_code == 200, sc_move.text
    assert sc_move.json()["last_op"]["moved_with_block_data"] == 1
    exp_sc = json.loads(client.get(f"/api/editor/{ws_id}/export").content)
    assert exp_sc["Blueprint"]["SCs"][0]["BLP"] == ["0,1,0", "1,1,0"]
    assert decode_block_data_records(exp_sc["Blueprint"]["SCs"][0]["BlockData"]) == {0: sc_body}

    # 6. copy_paste_region reports copied_with_block_data and warning
    cp_res = client.post(
        f"/api/editor/{ws_id}/ops",
        json={
            "op": {
                "type": "copy_paste_region",
                "construct_index": 0,
                "min_pos": [1, 0, 0],
                "max_pos": [3, 0, 0],
                "offset": [0, 5, 0],
                "overwrite": False,
            }
        },
    )
    assert cp_res.status_code == 200, cp_res.text
    cp_op = cp_res.json()["last_op"]
    assert cp_op["placed"] == 3
    assert cp_op["copied_with_block_data"] == 1
    assert "warning" in cp_op


def test_construct_subsystems_summary_synthetic_and_real(editor_env):
    client, bp_dir = editor_env
    raw_bp = _blueprint(
        [(1, (0, 0, 0), 0), (9, (0, 1, 0), 0), (10, (1, 1, 0), 0)],
        scs=[_subconstruct([(9, (0, 0, 0), 0), (1, (1, 0, 0), 0)])],
        name="Subsystems Check",
    )
    p = bp_dir / "subsystems.blueprint"
    p.write_text(json.dumps(raw_bp), encoding="utf-8")

    ws_resp = client.post("/api/editor/open", json={"path": str(p)})
    assert ws_resp.status_code == 200
    c0_sub = ws_resp.json()["scene"]["constructs"][0]["subsystems"]
    assert c0_sub["counts"]["ai_mainframes"] == 1
    assert all(c["class_name"] != "Block" for c in c0_sub["top_components"])  # structural excluded
    assert any(c["class_name"] == "AIMainframe" and c["count"] == 1 for c in c0_sub["top_components"])

    # Real blueprint subsystem check
    settings = Settings.from_env()
    mods_dir = settings.resolved_mods_dir()
    if not mods_dir.exists():
        pytest.skip("Local From The Depths install not found")
    files = discover_blueprint_files(settings.blueprint_dirs)
    if not files:
        pytest.skip("No local blueprints discovered")
    catalog = load_or_build_catalog(settings)
    checked = False
    for entry in sorted(files, key=lambda f: f["size_bytes"]):
        if entry["size_bytes"] < 20_000 or entry["size_bytes"] > 500_000:
            continue
        loaded = parse_blueprint_file(entry["path"], catalog)
        sub0 = loaded.scene["constructs"][0]["subsystems"]
        assert "counts" in sub0 and "top_components" in sub0
        assert len(sub0["top_components"]) <= 12
        ws = BlueprintWorkspace.from_loaded(loaded, catalog)
        ws_sub0 = ws.build_scene(include_instances=False)["constructs"][0]["subsystems"]
        assert ws_sub0 == sub0
        checked = True
        break
    if not checked:
        pytest.skip("No suitable medium real blueprint found")


def test_blank_blueprint_includes_valid_root_vehicle_item_number(editor_env):
    """Blank crafts must set Blueprint.ItemNumber mapped to Vehicle GUID in ItemDictionary so FtD can load them."""
    from ftd_cad.serializer import DEFAULT_VEHICLE_CONSTRUCT_GUID

    client, _ = editor_env
    opened = client.post("/api/editor/open", json={"blank": True, "name": "Spawnable Craft", "include_instances": False})
    assert opened.status_code == 200, opened.text
    ws_id = opened.json()["workspace_id"]

    res = client.post(
        f"/api/editor/{ws_id}/ops",
        json={
            "op": {
                "type": "place_blocks",
                "construct_index": 0,
                "blocks": [{"guid": WOOD, "position": [0, 0, 0], "rotation_index": 0, "color_index": 1}],
            }
        },
    )
    assert res.status_code == 200, res.text

    exported = json.loads(client.get(f"/api/editor/{ws_id}/export").content)
    bp = exported["Blueprint"]
    item_dict = exported["ItemDictionary"]
    assert "ItemNumber" in bp
    item_num = bp["ItemNumber"]
    assert isinstance(item_num, int)
    assert str(item_num) in item_dict
    assert item_dict[str(item_num)] == DEFAULT_VEHICLE_CONSTRUCT_GUID
    assert bp["BlockIds"] == [1]
    assert item_dict["1"] == WOOD
    assert bp["BlockStringData"] == []
    assert bp["BlockStringDataIds"] == []
    assert bp["SerialisedInfo"] == {"JsonDictionary": {}, "IsEmpty": True}
