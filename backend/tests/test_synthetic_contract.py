"""Public API contract checks against a tiny, temporary FtD data tree."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ftd_cad.api import create_app
import ftd_cad.blueprint  # noqa: F401 - public module import contract
import ftd_cad.catalog  # noqa: F401 - public module import contract
import ftd_cad.config  # noqa: F401 - public module import contract


BASE_GUID = "11111111-1111-4111-8111-111111111111"
DERIVED_GUID = "22222222-2222-4222-8222-222222222222"
UNKNOWN_GUID = "33333333-3333-4333-8333-333333333333"
TURRET_GUID = "44444444-4444-4444-8444-444444444444"


def _write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


@pytest.fixture
def client_and_blueprint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    game_dir = tmp_path / "game"
    mod_dir = game_dir / "From_The_Depths_Data" / "StreamingAssets" / "Mods" / "Core_Structural"

    _write_json(
        mod_dir / "Items" / "Metal Block_1111111.item",
        {
            "ComponentId": {"Guid": BASE_GUID, "Name": "Metal Block"},
            "DisplayName": f"###Core_Structural.{BASE_GUID}_displayName#?!Metal block",
            "InventoryCategoryNameOverride": "###Core_Structural.cat#?!Metal ",
            "Cost": {"Material": 5.0},
            "Weight": 0.4,
            "Health": 350.0,
            "ArmourClass": 40.0,
            "LowLevelOfDetailColor": "0.18,0.21,0.21,0.99",
            "SizeInfo": {
                "SizePos": {"x": 0, "y": 0, "z": 0},
                "SizeNeg": {"x": 0, "y": 0, "z": 0},
                "VolumeFactor": 1.0,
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
                "WaterTight": True,
                "StructuralComponent": True,
                "ExplosionOnDeath": 0,
                "Flammability": 0.0,
                "ArmourForHeatAndHesh": False,
            },
        },
    )
    _write_json(
        mod_dir / "ItemDup" / "Metal Beam 4m_2222222.itemduplicateandmodify",
        {
            "ComponentId": {"Guid": DERIVED_GUID, "Name": "Metal Beam 4m"},
            "DisplayName": f"###Core_Structural.{DERIVED_GUID}_displayName#?!Metal Beam 4m",
            "IdToDuplicate": {"Reference": {"Guid": BASE_GUID, "Name": "Metal Block"}, "IsValidReference": True},
            "CostWeightHealthScaling": 4.0,
            "CostScaling": 1.0,
            "HealthScaling": 1.2,
            "ArmourScaling": 1.0,
            "WeightScaling": 1.0,
            "VolumeScaling": 1.0,
            "change_SizeInfo": True,
            "SizeInfo": {
                "SizePos": {"x": 0, "y": 0, "z": 3},
                "SizeNeg": {"x": 0, "y": 0, "z": 0},
                "VolumeFactor": 4.0,
                "ArrayPositionsUsed": 4,
                "LocalCenter": "0,0,1.5",
            },
        },
    )

    blueprint_path = tmp_path / "blueprints" / "synthetic.blueprint"
    _write_json(
        blueprint_path,
        {
            "FileModelVersion": {"Major": 1, "Minor": 0},
            "Name": "Synthetic Test",
            "Version": 1,
            "SavedTotalBlockCount": 4,
            "SavedMaterialCost": 30.0,
            "ContainedMaterialCost": 2.5,
            "ItemDictionary": {
                "10": BASE_GUID,
                "11": DERIVED_GUID,
                "12": UNKNOWN_GUID,
                "13": TURRET_GUID,
            },
            "Blueprint": {
                "GameVersion": "4.3.4.1",
                "LocalPosition": "100,0,200",
                "LocalRotation": "0,0,0,1",
                "COL": ["0.01,0,0,0", "1,0,0,1"],
                "BLP": ["0,0,0", "0,0,1", "1,0,0"],
                "BLR": [0, 0, 0],
                "BlockIds": [10, 11, 12],
                "BCI": [0, 1, 0],
                "BlockCount": 3,
                "TotalBlockCount": 4,
                "SCs": [
                    {
                        "blueprintName": "Synthetic Turret",
                        "ItemNumber": 13,
                        "PersistentSubObjectIndex": 1,
                        "LocalPosition": "0,5,10",
                        "LocalRotation": "0,0,0,1",
                        "COL": None,
                        "BLP": ["0,0,0"],
                        "BLR": [0],
                        "BlockIds": [10],
                        "BCI": [1],
                        "BlockCount": 1,
                        "TotalBlockCount": 1,
                        "SCs": [],
                    }
                ],
            },
        },
    )

    monkeypatch.setenv("FTD_GAME_DIR", str(game_dir))
    monkeypatch.setenv("FTD_BLUEPRINT_DIRS", str(blueprint_path.parent))
    monkeypatch.setenv("FTD_CATALOG_CACHE", str(tmp_path / "cache" / "catalog.json"))
    app = create_app()
    with TestClient(app) as client:
        yield client, blueprint_path


def test_health_and_catalog_contract(client_and_blueprint):
    client, _ = client_and_blueprint
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"

    for response in (client.get("/api/catalog/status"), client.post("/api/catalog/rebuild")):
        assert response.status_code == 200
        body = response.json()
        assert body["loaded"] is True
        assert body["item_count"] == 2
        assert body["base_item_count"] == 1
        assert body["dup_item_count"] == 1


def test_blueprint_scene_and_block_details_contract(client_and_blueprint):
    client, blueprint_path = client_and_blueprint
    loaded = client.post("/api/blueprints/load", json={"path": str(blueprint_path)})
    assert loaded.status_code == 200, loaded.text
    scene = loaded.json()
    assert {"summary", "palette", "constructs", "instances"} <= scene.keys()
    assert scene["summary"]["total_blocks"] == 4
    assert scene["summary"]["unmapped_guid_count"] == 1
    assert scene["summary"]["calculated_block_cost"] == pytest.approx(30.0)
    assert len(scene["constructs"]) == 2
    assert len(scene["instances"]["centers"]) == 12
    assert len(scene["instances"]["quaternions"]) == 16
    assert len(scene["instances"]["construct_indices"]) == 4

    blueprint_id = scene["blueprint_id"]
    base = client.get(f"/api/blueprints/{blueprint_id}/block/0/0")
    assert base.status_code == 200
    assert base.json()["display_name"] == "Metal block"
    assert base.json()["cost"] == pytest.approx(5.0)
    assert base.json()["mapped"] is True

    derived = client.get(f"/api/blueprints/{blueprint_id}/block/0/1")
    assert derived.status_code == 200
    assert derived.json()["display_name"] == "Metal Beam 4m"
    assert derived.json()["cost"] == pytest.approx(20.0)
    assert derived.json()["health"] == pytest.approx(1680.0)
    assert derived.json()["voxel_count"] == 4

    unknown = client.get(f"/api/blueprints/{blueprint_id}/block/0/2")
    assert unknown.status_code == 200
    assert unknown.json()["mapped"] is False

    turret_block = client.get(f"/api/blueprints/{blueprint_id}/block/1/0")
    assert turret_block.status_code == 200
    assert turret_block.json()["world_center"] == pytest.approx([0.0, 5.0, 10.0])


def test_blueprint_upload_endpoint(client_and_blueprint):
    client, blueprint_path = client_and_blueprint
    with blueprint_path.open("rb") as fh:
        uploaded = client.post(
            "/api/blueprints/upload",
            files={"file": ("synthetic.blueprint", fh, "application/json")},
        )
    assert uploaded.status_code == 200, uploaded.text
    assert uploaded.json()["summary"]["total_blocks"] == 4


def test_security_and_malformed_json_guards(client_and_blueprint, tmp_path: Path):
    client, _ = client_and_blueprint

    # Disallowed path outside configured blueprint_dirs returns 403
    outside = tmp_path / "secret.blueprint"
    outside.write_text("{}", encoding="utf-8")
    resp = client.post("/api/blueprints/load", json={"path": str(outside)})
    assert resp.status_code == 403

    # Non-object valid JSON upload returns 400 (not 500)
    bad_upload = client.post(
        "/api/blueprints/upload",
        files={"file": ("bad.blueprint", b"[1, 2, 3]", "application/json")},
    )
    assert bad_upload.status_code == 400


def test_partial_paint_alpha_blending(client_and_blueprint, tmp_path: Path):
    client, bp_path = client_and_blueprint
    bp_data = json.loads(bp_path.read_text(encoding="utf-8"))
    # Set palette index 1 to red with 0.5 alpha: blends 50/50 over Metal LoD [0.18, 0.21, 0.21]
    bp_data["Blueprint"]["COL"][1] = "1,0,0,0.5"
    blended_path = bp_path.parent / "blended.blueprint"
    blended_path.write_text(json.dumps(bp_data), encoding="utf-8")

    resp = client.post("/api/blueprints/load", json={"path": str(blended_path)})
    assert resp.status_code == 200
    paint_colors = resp.json()["instances"]["paint_colors"]
    # Block index 1 uses BCI=1 -> expected [0.59, 0.105, 0.105]
    assert paint_colors[3] == pytest.approx(0.59, abs=1e-3)
    assert paint_colors[4] == pytest.approx(0.105, abs=1e-3)
    assert paint_colors[5] == pytest.approx(0.105, abs=1e-3)


def test_default_blueprint_dirs_use_live_appdata_not_stale_documents():
    from ftd_cad.config import DEFAULT_BLUEPRINT_DIRS

    home = Path.home()
    live_appdata = home / "AppData" / "LocalLow" / "Brilliant Skies" / "From_The_Depths"
    linux_home = home / "From The Depths"
    stale_documents = home / "Documents" / "From The Depths"

    assert live_appdata in DEFAULT_BLUEPRINT_DIRS
    assert linux_home in DEFAULT_BLUEPRINT_DIRS
    assert stale_documents not in DEFAULT_BLUEPRINT_DIRS
