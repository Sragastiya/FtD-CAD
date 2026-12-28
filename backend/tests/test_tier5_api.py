"""Tier 5 REST API integration tests: compact include_instances=false, region, slice, and PNG render endpoints."""

from __future__ import annotations

import io
import json
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from ftd_cad.api import create_app
from ftd_cad.catalog import Catalog, CatalogItem, DEFAULT_ATTACH, DEFAULT_FLAGS
from ftd_cad.config import Settings

METAL_GUID = "11111111-1111-1111-1111-111111111111"
ALLOY_GUID = "22222222-2222-2222-2222-222222222222"
AI_GUID = "33333333-3333-3333-3333-333333333333"
AMMO_GUID = "44444444-4444-4444-4444-444444444444"


def _make_item(
    guid: str,
    name: str,
    *,
    category: str = "Core_Structural",
    category_label: str = "Structural",
    material_group: str = "Metal",
    ac: float = 40.0,
    cost: float = 5.0,
    weight: float = 40.0,
    health: float = 1680.0,
    roles: list[str] | None = None,
    flags: dict | None = None,
) -> CatalogItem:
    return CatalogItem(
        guid=guid,
        raw_name=name,
        display_name=name,
        category=category,
        category_label=category_label,
        material_group=material_group,
        category_color=[0.5, 0.55, 0.6],
        lod_color=[0.55, 0.58, 0.62],
        cost=cost,
        weight=weight,
        health=health,
        armour_class=ac,
        size_neg=[0, 0, 0],
        size_pos=[0, 0, 0],
        local_center=[0.0, 0.0, 0.0],
        voxel_count=1,
        flags={**DEFAULT_FLAGS, **(flags or {})},
        attach_directions=dict(DEFAULT_ATTACH),
        roles=list(roles or []),
        is_full_opaque_box=(category == "Core_Structural"),
    )


def _build_catalog() -> Catalog:
    items = {
        METAL_GUID: _make_item(METAL_GUID, "Metal Block", material_group="Metal", ac=40.0, roles=["armor"]),
        ALLOY_GUID: _make_item(ALLOY_GUID, "Alloy Block", material_group="Alloy", ac=35.0, roles=["armor"]),
        AI_GUID: _make_item(
            AI_GUID,
            "AI Mainframe",
            category="Core_Ai",
            category_label="AI",
            material_group="AI",
            ac=10.0,
            cost=50.0,
            roles=["heart"],
        ),
        AMMO_GUID: _make_item(
            AMMO_GUID,
            "Ammo Box",
            category="Core_Resources",
            category_label="Resources",
            material_group="Resources",
            ac=5.0,
            cost=20.0,
            roles=["volatile"],
            flags={"explosion_on_death": 1},
        ),
    }
    return Catalog(
        items,
        meshes={},
        base_item_count=len(items),
        dup_item_count=0,
        mesh_count=0,
        resolved_mesh_count=0,
        mod_count=1,
        extra_mod_item_count=0,
        game_dir="",
        cache_path="",
        built_at="2026-12-27T00:00:00Z",
    )


def _make_bp(name: str, blocks: list[tuple[int, int, int, int]]) -> dict:
    """Create a minimal FtD blueprint dict where each block is (block_id, x, y, z)."""
    return {
        "Name": name,
        "SavedTotalBlockCount": len(blocks),
        "SavedMaterialCost": 100.0,
        "ContainedMaterialCost": 0.0,
        "ItemDictionary": {
            "1": METAL_GUID,
            "2": ALLOY_GUID,
            "3": AI_GUID,
            "4": AMMO_GUID,
        },
        "Blueprint": {
            "COL": ["0.6,0.6,0.65,1"] * 32,
            "BlockIds": [b[0] for b in blocks],
            "BLP": [f"{b[1]},{b[2]},{b[3]}" for b in blocks],
            "BLR": [0] * len(blocks),
            "BCI": [0] * len(blocks),
            "BlockState": f"=0,{len(blocks)}",
            "SCs": [],
        },
    }


def _setup_client(tmp_path: Path) -> tuple[TestClient, Path, Path]:
    bp_dir = tmp_path / "bps"
    bp_dir.mkdir()
    bp_a = bp_dir / "craft_a.blueprint"
    bp_b = bp_dir / "craft_b.blueprint"

    # Craft A: 3x1x3 metal deck + AI core + exposed ammo next to AI
    blocks_a = [
        (1, x, 0, z)
        for x in (-1, 0, 1)
        for z in (-1, 0, 1)
    ] + [
        (3, 0, 1, 0),
        (4, 1, 1, 0),
    ]
    # Craft B: adds alloy cap on top and removes one corner
    blocks_b = [b for b in blocks_a if b != (1, -1, 0, -1)] + [(2, 0, 2, 0)]

    bp_a.write_text(json.dumps(_make_bp("CraftA", blocks_a)), encoding="utf-8")
    bp_b.write_text(json.dumps(_make_bp("CraftB", blocks_b)), encoding="utf-8")

    settings = Settings(
        game_dir=tmp_path / "game",
        blueprint_dirs=(bp_dir,),
        catalog_cache_path=tmp_path / "catalog.json",
        frontend_dist_dir=tmp_path / "nonexistent_dist",
    )
    app = create_app(settings=settings, catalog=_build_catalog())
    return TestClient(app), bp_a, bp_b


def test_compact_include_instances_false_across_load_upload_diff_lint_and_editor(tmp_path: Path) -> None:
    client, bp_a, bp_b = _setup_client(tmp_path)

    # 1. Load compact
    res = client.post("/api/blueprints/load", json={"path": str(bp_a), "include_instances": False})
    assert res.status_code == 200
    scene_a = res.json()
    assert scene_a["summary"]["total_blocks"] == 11
    assert scene_a["instances"]["count"] == 0
    assert scene_a["instances"]["centers"] == []
    bp_id_a = scene_a["blueprint_id"]

    # Block detail still resolves from cached full blueprint
    blk = client.get(f"/api/blueprints/{bp_id_a}/block/0/0")
    assert blk.status_code == 200

    # 2. Upload compact
    raw_b = bp_b.read_bytes()
    up_res = client.post(
        "/api/blueprints/upload?include_instances=false",
        files={"file": ("craft_b.blueprint", raw_b, "application/json")},
    )
    assert up_res.status_code == 200
    scene_b = up_res.json()
    assert scene_b["summary"]["total_blocks"] == 11
    assert scene_b["instances"]["count"] == 0
    bp_id_b = scene_b["blueprint_id"]

    # 3. Diff compact
    diff_res = client.post(
        "/api/diff",
        json={
            "base_blueprint_id": bp_id_a,
            "target_blueprint_id": bp_id_b,
            "align_origin": False,
            "include_instances": False,
        },
    )
    assert diff_res.status_code == 200
    diff_data = diff_res.json()
    assert diff_data["summary"]["added_blocks"] == 1
    assert diff_data["summary"]["removed_blocks"] == 1
    assert diff_data["instances"]["count"] == 0
    assert diff_data["instances"]["diff_colors"] == []
    assert diff_data["instances"]["diff_statuses"] == []
    diff_id = diff_data["diff_id"]

    # Diff block detail still resolves
    assert client.get(f"/api/diff/{diff_id}/block/0").status_code == 200

    # 4. Lint compact
    lint_res = client.post(
        "/api/lint",
        json={"blueprint_id": bp_id_a, "include_instances": False},
    )
    assert lint_res.status_code == 200
    lint_data = lint_res.json()
    assert lint_data["summary"]["total_findings"] > 0
    assert lint_data["instances"]["count"] == 0
    assert lint_data["instances"]["lint_severities"] == []
    assert lint_data["instances"]["lint_colors"] == []
    lint_id = lint_data["lint_id"]
    assert client.get(f"/api/lint/{lint_id}/block/0").status_code == 200

    # 5. Editor diff & lint compact
    ws_res = client.post("/api/editor/open", json={"blueprint_id": bp_id_a, "include_instances": False})
    assert ws_res.status_code == 200
    ws_id = ws_res.json()["workspace_id"]

    ed_diff = client.post(f"/api/editor/{ws_id}/diff", json={"align_origin": False, "include_instances": False})
    assert ed_diff.status_code == 200
    assert ed_diff.json()["instances"]["count"] == 0

    ed_lint = client.post(f"/api/editor/{ws_id}/lint", json={"include_instances": False})
    assert ed_lint.status_code == 200
    assert ed_lint.json()["instances"]["count"] == 0
    assert ed_lint.json()["summary"]["total_findings"] > 0


def test_region_slice_and_png_render_endpoints_including_workspace(tmp_path: Path) -> None:
    client, bp_a, bp_b = _setup_client(tmp_path)

    bp_id_a = client.post("/api/blueprints/load", json={"path": str(bp_a), "include_instances": False}).json()["blueprint_id"]
    bp_id_b = client.post("/api/blueprints/load", json={"path": str(bp_b), "include_instances": False}).json()["blueprint_id"]
    diff_id = client.post(
        "/api/diff",
        json={"base_blueprint_id": bp_id_a, "target_blueprint_id": bp_id_b, "align_origin": False, "include_instances": False},
    ).json()["diff_id"]
    lint_id = client.post(
        "/api/lint",
        json={"blueprint_id": bp_id_a, "include_instances": False},
    ).json()["lint_id"]

    # Region query
    reg = client.get(
        f"/api/blueprints/{bp_id_a}/region",
        params={"min_x": -1, "min_y": 1, "min_z": -1, "max_x": 1, "max_y": 1, "max_z": 1},
    )
    assert reg.status_code == 200
    reg_data = reg.json()
    assert reg_data["total_matched"] == 2
    assert {b["display_name"] for b in reg_data["blocks"]} == {"AI Mainframe", "Ammo Box"}

    # Region bounds cap -> 400
    bad_reg = client.get(
        f"/api/blueprints/{bp_id_a}/region",
        params={"min_x": 0, "min_y": 0, "min_z": 0, "max_x": 300, "max_y": 0, "max_z": 0},
    )
    assert bad_reg.status_code == 400

    # Slice query (material + diff + lint)
    slc = client.get(f"/api/blueprints/{bp_id_a}/slice", params={"axis": "y", "coord": 0, "legend_mode": "material"})
    assert slc.status_code == 200
    assert slc.json()["occupied_cells"] == 9

    slc_diff = client.get(
        f"/api/blueprints/{bp_id_b}/slice",
        params={"axis": "y", "coord": 0, "legend_mode": "diff", "diff_id": diff_id},
    )
    assert slc_diff.status_code == 200
    assert "-" in slc_diff.json()["ascii_grid"]

    slc_lint = client.get(
        f"/api/blueprints/{bp_id_a}/slice",
        params={"axis": "y", "coord": 1, "legend_mode": "lint", "lint_id": lint_id},
    )
    assert slc_lint.status_code == 200
    assert slc_lint.json()["occupied_cells"] == 2

    # Missing blueprint / diff / lint -> 404
    assert client.get("/api/blueprints/missing123/region", params={"min_x": 0, "min_y": 0, "min_z": 0, "max_x": 1, "max_y": 1, "max_z": 1}).status_code == 404
    assert client.get(f"/api/blueprints/{bp_id_a}/slice", params={"diff_id": "nope", "legend_mode": "diff"}).status_code == 404
    assert client.get(f"/api/blueprints/{bp_id_a}/render/slice.png", params={"lint_id": "nope", "overlay": "lint"}).status_code == 404

    # PNG slice render (armour & lint)
    png_res = client.get(
        f"/api/blueprints/{bp_id_a}/render/slice.png",
        params={"axis": "y", "coord": 1, "overlay": "lint", "lint_id": lint_id, "width": 480, "height": 360},
    )
    assert png_res.status_code == 200
    assert png_res.headers["content-type"] == "image/png"
    assert png_res.content.startswith(b"\x89PNG\r\n\x1a\n")
    im = Image.open(io.BytesIO(png_res.content))
    assert im.size == (480, 360)

    # PNG 4-view render (diff overlay)
    views_res = client.get(
        f"/api/blueprints/{bp_id_b}/render/views.png",
        params={"views": "4view", "overlay": "diff", "diff_id": diff_id, "width": 640, "height": 480},
    )
    assert views_res.status_code == 200
    assert views_res.headers["content-type"] == "image/png"
    im2 = Image.open(io.BytesIO(views_res.content))
    assert im2.size == (640, 480)

    # Invalid PNG dimensions -> 400
    assert client.get(f"/api/blueprints/{bp_id_a}/render/views.png", params={"width": 4096, "height": 512}).status_code == 400

    # Works directly on edited Tier 4 workspace's current_blueprint_id
    ws = client.post("/api/editor/open", json={"blueprint_id": bp_id_a, "include_instances": False}).json()
    ws_id = ws["workspace_id"]
    ws_bp_id_r0 = ws["scene"]["blueprint_id"]
    ws_png = client.get(f"/api/blueprints/{ws_bp_id_r0}/render/views.png", params={"views": "iso", "width": 320, "height": 240})
    assert ws_png.status_code == 200
    assert ws_png.content.startswith(b"\x89PNG\r\n\x1a\n")

    # Review regression checks:
    # 1. Stale lint_id/diff_id mismatched against a different blueprint -> 400
    assert client.get(
        f"/api/blueprints/{bp_id_b}/slice",
        params={"axis": "y", "coord": 0, "legend_mode": "lint", "lint_id": lint_id},
    ).status_code == 400
    assert client.get(
        f"/api/blueprints/{bp_id_b}/render/slice.png",
        params={"axis": "y", "coord": 0, "overlay": "lint", "lint_id": lint_id},
    ).status_code == 400

    # 2. Mutating workspace invalidates stale r0 blueprint_id for Tier 5 endpoints (-> 404)
    op_res = client.post(
        f"/api/editor/{ws_id}/ops",
        json={
            "op": {
                "type": "place_blocks",
                "construct_index": 0,
                "blocks": [{"guid": METAL_GUID, "position": [0, 3, 0], "rotation_index": 0, "color_index": 0}],
            },
            "include_instances": False,
        },
    )
    assert op_res.status_code == 200
    ws_bp_id_r1 = op_res.json()["scene"]["blueprint_id"]
    assert ws_bp_id_r1 != ws_bp_id_r0
    assert client.get(f"/api/blueprints/{ws_bp_id_r0}/slice", params={"axis": "y", "coord": 0}).status_code == 404
    assert client.get(f"/api/blueprints/{ws_bp_id_r1}/slice", params={"axis": "y", "coord": 3}).status_code == 200

    # 3. Huge coord (> MAX_ABS_COORD / 10**400) returns 400 (never 500 OverflowError)
    assert client.get(
        f"/api/blueprints/{bp_id_a}/region",
        params={"min_x": 10**40, "min_y": 0, "min_z": 0, "max_x": 10**40, "max_y": 0, "max_z": 0},
    ).status_code == 400
    assert client.get(
        f"/api/blueprints/{bp_id_a}/render/slice.png",
        params={"axis": "y", "coord": 10**40},
    ).status_code == 400

    # 4. Windows multi-dot reserved device filename & NUL byte guards -> 400/403 (never 500)
    assert client.post(
        f"/api/editor/{ws_id}/save-copy",
        json={"filename": "CON.v2.blueprint"},
    ).status_code == 400
    assert client.post(
        "/api/blueprints/load",
        json={"path": str(bp_a) + "\x00.blueprint"},
    ).status_code == 400


def test_block_detail_tlv_and_workspace_endpoint(tmp_path: Path) -> None:
    import struct
    from ftd_cad.serializer import encode_block_data_records

    client, bp_a, _ = _setup_client(tmp_path)
    bp_raw = json.loads(bp_a.read_text(encoding="utf-8"))
    ai_body = struct.pack("<IH", 7, 7) + b"\x0a\x00\x00\x00\x00\x00\x00" + struct.pack("<HB", 3, 4) + struct.pack("<f", 9.0)
    bp_raw["Blueprint"]["BlockData"] = encode_block_data_records({9: ai_body})
    bp_raw["Blueprint"]["BlockStringDataIds"] = [9]
    bp_raw["Blueprint"]["BlockStringData"] = ["Bridge AI"]
    bp_with_bd = bp_a.parent / "craft_bd.blueprint"
    bp_with_bd.write_text(json.dumps(bp_raw), encoding="utf-8")

    loaded = client.post("/api/blueprints/load", json={"path": str(bp_with_bd), "include_instances": False}).json()
    bp_id = loaded["blueprint_id"]

    # Default: no TLV payload, but metadata flags populated
    d_plain = client.get(f"/api/blueprints/{bp_id}/block/0/9").json()
    assert d_plain["has_block_data"] is True
    assert d_plain["block_data_bytes"] == len(ai_body)
    assert d_plain["string_data"] == ["Bridge AI"]
    assert d_plain["block_data_tlv"] is None

    # include_block_data_tlv=true populates parsed ftd_tlv_v1
    d_tlv = client.get(f"/api/blueprints/{bp_id}/block/0/9", params={"include_block_data_tlv": "true"}).json()
    assert d_tlv["block_data_tlv"]["format"] == "ftd_tlv_v1"
    assert d_tlv["block_data_tlv"]["sections"][0]["tag_id"] == 10
    assert d_tlv["block_data_tlv"]["sections"][0]["fields"][0]["float32_le"] == 9.0

    # Works identically on an edited workspace after move_region
    ws = client.post("/api/editor/open", json={"blueprint_id": bp_id, "include_instances": False}).json()
    ws_id = ws["workspace_id"]
    moved = client.post(
        f"/api/editor/{ws_id}/ops",
        json={
            "op": {
                "type": "move_region",
                "construct_index": 0,
                "min_pos": [0, 1, 0],
                "max_pos": [0, 1, 0],
                "offset": [0, 3, 0],
            },
            "include_instances": False,
        },
    ).json()
    ws_bp_id = moved["scene"]["blueprint_id"]
    ws_d = client.get(f"/api/blueprints/{ws_bp_id}/block/0/9", params={"include_block_data_tlv": "true"}).json()
    assert ws_d["local_position"] == [0, 4, 0]
    assert ws_d["has_block_data"] is True
    assert ws_d["block_data_bytes"] == len(ai_body)
    assert ws_d["string_data"] == ["Bridge AI"]
    assert ws_d["block_data_tlv"]["format"] == "ftd_tlv_v1"

