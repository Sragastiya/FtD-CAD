"""D21 backend REST API & MCP wiring integration tests (optimize_beams, audit_symmetry, mirror_sync)."""

from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ftd_cad.api import create_app
from ftd_cad.catalog import Catalog, CatalogItem, DEFAULT_ATTACH, DEFAULT_FLAGS
from ftd_cad.config import Settings
from ftd_cad.mcp_server import FtdCadMcpServer
from ftd_cad.serializer import encode_block_data_records

METAL_1M = "11111111-1111-4111-8111-000000000001"
METAL_2M = "11111111-1111-4111-8111-000000000002"
METAL_3M = "11111111-1111-4111-8111-000000000003"
METAL_4M = "11111111-1111-4111-8111-000000000004"
WOOD_1M = "22222222-2222-4222-8222-000000000001"
SLOPE_L = "33333333-3333-4333-8333-000000000001"
SLOPE_R = "33333333-3333-4333-8333-000000000002"
AI_CORE = "44444444-4444-4444-8444-000000000001"

ITEM_DICT = {
    "1": METAL_1M,
    "2": METAL_2M,
    "3": METAL_3M,
    "4": METAL_4M,
    "5": WOOD_1M,
    "6": SLOPE_L,
    "7": SLOPE_R,
    "8": AI_CORE,
}


def _make_item(
    guid: str,
    name: str,
    *,
    category: str = "Core_Structural",
    material: str = "Metal",
    size_pos: list[int] | None = None,
    voxel_count: int = 1,
    mirror_lateral_guid: str | None = None,
    roles: list[str] | None = None,
) -> CatalogItem:
    sp = list(size_pos or [0, 0, 0])
    return CatalogItem(
        guid=guid,
        raw_name=name,
        display_name=name,
        category=category,
        category_label=category,
        material_group=material,
        category_color=[0.5, 0.5, 0.5],
        lod_color=[0.5, 0.5, 0.5],
        cost=5.0 * voxel_count,
        weight=20.0 * voxel_count,
        health=100.0 * voxel_count,
        armour_class=40.0,
        size_neg=[0, 0, 0],
        size_pos=sp,
        local_center=[sp[0] * 0.5, sp[1] * 0.5, sp[2] * 0.5],
        voxel_count=voxel_count,
        flags=dict(DEFAULT_FLAGS),
        attach_directions=dict(DEFAULT_ATTACH),
        roles=list(roles or []),
        mirror_lateral_guid=mirror_lateral_guid,
        is_full_opaque_box=(voxel_count == 1 and mirror_lateral_guid is None),
    )


def _catalog() -> Catalog:
    items = {
        METAL_1M: _make_item(METAL_1M, "Metal Block", material="Metal"),
        METAL_2M: _make_item(METAL_2M, "Metal 2m Beam", material="Metal", size_pos=[0, 0, 1], voxel_count=2),
        METAL_3M: _make_item(METAL_3M, "Metal 3m Beam", material="Metal", size_pos=[0, 0, 2], voxel_count=3),
        METAL_4M: _make_item(METAL_4M, "Metal 4m Beam", material="Metal", size_pos=[0, 0, 3], voxel_count=4),
        WOOD_1M: _make_item(WOOD_1M, "Wood Block", material="Wood"),
        SLOPE_L: _make_item(SLOPE_L, "Metal Left Slope", material="Metal", mirror_lateral_guid=SLOPE_R),
        SLOPE_R: _make_item(SLOPE_R, "Metal Right Slope", material="Metal", mirror_lateral_guid=SLOPE_L),
        AI_CORE: _make_item(AI_CORE, "AI Mainframe", category="Core_AI", material="AI", roles=["heart"]),
    }
    return Catalog(
        items,
        meshes={},
        base_item_count=len(items),
        dup_item_count=0,
        mesh_count=0,
        resolved_mesh_count=0,
        mod_count=0,
        extra_mod_item_count=0,
        game_dir="",
        cache_path="",
        built_at="",
    )


def _blueprint_json(
    blocks: list[tuple[int, tuple[int, int, int], int, int]],
    *,
    name: str = "D21 Test Craft",
    block_data_map: dict[int, bytes] | None = None,
) -> dict[str, Any]:
    return {
        "FileModelVersion": {"Major": 1, "Minor": 0},
        "Name": name,
        "Version": 3,
        "ItemDictionary": dict(ITEM_DICT),
        "Blueprint": {
            "GameVersion": "synthetic-4.4",
            "LocalPosition": "0,0,0",
            "LocalRotation": "0,0,0,1",
            "COL": ["0.5,0.5,0.5,1"] * 32,
            "CSI": [0.0, 1.0, -1.0],
            "BLP": [f"{p[0]},{p[1]},{p[2]}" for _, p, _, _ in blocks],
            "BLR": [r for _, _, r, _ in blocks],
            "BlockIds": [bid for bid, _, _, _ in blocks],
            "BCI": [c for _, _, _, c in blocks],
            "BlockData": encode_block_data_records(block_data_map) if block_data_map else "",
            "BlockState": f"=0,{len(blocks)}" if blocks else "",
            "BlockStringDataIds": [],
            "BlockStringData": [],
            "BlockCount": len(blocks),
            "TotalBlockCount": len(blocks),
            "AliveCount": len(blocks),
            "SCs": [],
        },
    }


@pytest.fixture
def d21_env(tmp_path: Path) -> dict[str, Any]:
    bp_dir = tmp_path / "bps"
    bp_dir.mkdir()

    # Beam craft:
    # Slot 0: sacrificial dummy block at (10, 0, 0) to delete for sparse-workspace tests
    # Slots 1..4: 4 contiguous Metal 1m blocks along +Z at (0,0,0..3) -> merges to 1x 4m beam
    # Slots 5..7: 3 contiguous Metal 1m blocks along +X at (2..4,0,0) -> merges to 1x 3m beam
    # Slot 8: Wood 1m block (no wood beam family -> stays unmerged)
    beam_blocks = [
        (5, (10, 0, 0), 0, 0),
        (1, (0, 0, 0), 0, 1),
        (1, (0, 0, 1), 0, 1),
        (1, (0, 0, 2), 0, 1),
        (1, (0, 0, 3), 0, 1),
        (1, (2, 0, 0), 0, 2),
        (1, (3, 0, 0), 0, 2),
        (1, (4, 0, 0), 0, 2),
        (5, (0, 5, 0), 0, 0),
    ]
    beam_path = bp_dir / "beam_craft.blueprint"
    beam_path.write_text(json.dumps(_blueprint_json(beam_blocks, name="Beam Craft")), encoding="utf-8")

    # Asymmetric craft:
    # Slot 0: dummy block at (0, 10, 0) (straddling X=0, symmetric) — deleted to create sparse slots
    # Slot 1: Metal at (+2, 0, 0), color 3
    # Slot 2: Left slope at (+1, 0, 1), color 1
    # Slot 3: Wrong block on negative side: Wood at (-2, 0, 0), color 0 (should be replaced with Metal color 3)
    # Slot 4: Extra orphan block on negative side: Wood at (-3, 0, 0) (should be deleted)
    asym_blocks = [
        (1, (0, 10, 0), 0, 0),
        (1, (2, 0, 0), 0, 3),
        (6, (1, 0, 1), 0, 1),
        (5, (-2, 0, 0), 0, 0),
        (5, (-3, 0, 0), 0, 0),
    ]
    asym_path = bp_dir / "asym_craft.blueprint"
    asym_path.write_text(json.dumps(_blueprint_json(asym_blocks, name="Asym Craft")), encoding="utf-8")

    # Asymmetric craft with binary BlockData on positive-side AI_CORE at (+1, 0, 0)
    bd_body = struct.pack("<IH", 7, 0) + b"\x01\x00\x00\x00\x00\x00\x00"
    bd_blocks = [
        (1, (0, 0, 0), 0, 0),
        (8, (1, 0, 0), 0, 0),  # slot 1 has BlockData, missing counterpart on -X
    ]
    bd_path = bp_dir / "asym_blockdata.blueprint"
    bd_path.write_text(
        json.dumps(_blueprint_json(bd_blocks, name="Asym BlockData", block_data_map={1: bd_body})),
        encoding="utf-8",
    )

    settings = Settings(
        game_dir=tmp_path / "game",
        blueprint_dirs=(bp_dir,),
        catalog_cache_path=tmp_path / "catalog.json",
        frontend_dist_dir=tmp_path / "nonexistent_dist",
    )
    catalog = _catalog()
    app = create_app(settings=settings, catalog=catalog)
    return {
        "client": TestClient(app),
        "state": app.state.ftd_cad,
        "mcp": FtdCadMcpServer(settings=settings, catalog=catalog),
        "beam_path": beam_path,
        "asym_path": asym_path,
        "bd_path": bd_path,
    }


def _mcp_call(server: FtdCadMcpServer, name: str, args: dict[str, Any]) -> dict[str, Any]:
    resp = server.handle_message(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}
    )
    assert resp is not None and "result" in resp, resp
    return resp["result"]


def _mcp_json(server: FtdCadMcpServer, name: str, args: dict[str, Any]) -> dict[str, Any]:
    res = _mcp_call(server, name, args)
    assert res["isError"] is False, res
    return json.loads(res["content"][0]["text"])


# ---------------------------------------------------------------------------
# REST: optimize-beams (blueprint + workspace)
# ---------------------------------------------------------------------------


def test_blueprint_optimize_beams_preview_and_guards(d21_env: dict[str, Any]) -> None:
    client: TestClient = d21_env["client"]
    loaded = client.post("/api/blueprints/load", json={"path": str(d21_env["beam_path"]), "include_instances": False})
    assert loaded.status_code == 200
    bp_id = loaded.json()["blueprint_id"]

    # Preview succeeds
    res = client.post(f"/api/blueprints/{bp_id}/optimize-beams", json={"construct_index": 0, "preserve_paint": True})
    assert res.status_code == 200
    body = res.json()
    assert body["applied"] is False
    assert body["workspace"] is None
    plan = body["plan"]
    assert plan["removed_unit_count"] == 7
    assert plan["placed_beam_count"] == 2
    assert plan["by_length"] == {"4": 1, "3": 1, "2": 0}

    # apply=True rejected with 400 on read-only blueprint endpoint
    reject_apply = client.post(f"/api/blueprints/{bp_id}/optimize-beams", json={"apply": True})
    assert reject_apply.status_code == 400

    # Strict type validation
    assert client.post(f"/api/blueprints/{bp_id}/optimize-beams", json={"construct_index": True}).status_code == 400
    assert client.post(f"/api/blueprints/{bp_id}/optimize-beams", json={"preserve_paint": "yes"}).status_code == 400
    assert client.post(f"/api/blueprints/{bp_id}/optimize-beams", json={"apply": 1}).status_code == 400

    # 404 on unknown blueprint
    assert client.post("/api/blueprints/does_not_exist/optimize-beams", json={}).status_code == 404


def test_editor_optimize_beams_sparse_atomic_undo_redo_and_modes(d21_env: dict[str, Any]) -> None:
    client: TestClient = d21_env["client"]
    opened = client.post("/api/editor/open", json={"path": str(d21_env["beam_path"]), "include_instances": False})
    assert opened.status_code == 200
    ws_id = opened.json()["workspace_id"]
    assert opened.json()["scene"]["summary"]["total_blocks"] == 9

    # Delete slot 0 to make the workspace slot array SPARSE (slots 1..8 live, slot 0 is None)
    del_res = client.post(
        f"/api/editor/{ws_id}/ops",
        json={
            "op": {"type": "delete_blocks", "construct_index": 0, "block_indices": [0]},
            "include_instances": False,
            "response_mode": "delta",
        },
    )
    assert del_res.status_code == 200
    assert del_res.json()["summary"]["total_blocks"] == 8

    # Preview with region filter: only cover the 4m Z-run
    reg_preview = client.post(
        f"/api/editor/{ws_id}/optimize-beams",
        json={
            "construct_index": 0,
            "region": {"min_pos": [0, 0, 0], "max_pos": [0, 0, 3]},
            "apply": False,
        },
    )
    assert reg_preview.status_code == 200
    assert reg_preview.json()["applied"] is False
    assert reg_preview.json()["plan"]["removed_unit_count"] == 4
    assert reg_preview.json()["plan"]["placed_beam_count"] == 1
    # Sparse slot indices must be [1, 2, 3, 4], NOT compact [0, 1, 2, 3]!
    assert reg_preview.json()["plan"]["delete_slot_indices"] == [1, 2, 3, 4]

    # Apply full optimization with response_mode="delta"
    applied_delta = client.post(
        f"/api/editor/{ws_id}/optimize-beams",
        json={"construct_index": 0, "apply": True, "response_mode": "delta", "include_instances": True},
    )
    assert applied_delta.status_code == 200
    body = applied_delta.json()
    assert body["applied"] is True
    assert body["plan"]["removed_unit_count"] == 7
    assert body["plan"]["placed_beam_count"] == 2
    ws_data = body["workspace"]
    assert ws_data["response_mode"] == "delta"
    assert ws_data["scene"] is None
    assert ws_data["patch"] is not None
    assert ws_data["summary"]["total_blocks"] == 3  # 2 beams + 1 Wood block
    assert ws_data["last_op"]["type"] == "optimize_beams"
    assert ws_data["last_op"]["deleted"] == 7
    assert ws_data["last_op"]["placed"] == 2
    rev_after_apply = ws_data["revision"]
    undo_depth_after_apply = ws_data["undo_depth"]

    # Second optimize-beams is a clean no-op (no empty undo step)
    noop = client.post(f"/api/editor/{ws_id}/optimize-beams", json={"construct_index": 0, "apply": True})
    assert noop.status_code == 200
    assert noop.json()["applied"] is False
    assert noop.json()["workspace"] is None
    assert client.get(f"/api/editor/{ws_id}?include_instances=false").json()["revision"] == rev_after_apply

    # Single UNDO restores all 8 blocks cleanly
    undone = client.post(f"/api/editor/{ws_id}/undo", json={"include_instances": False, "response_mode": "full"})
    assert undone.status_code == 200
    assert undone.json()["scene"]["summary"]["total_blocks"] == 8
    assert undone.json()["undo_depth"] == undo_depth_after_apply - 1

    # Single REDO re-applies the 2 beams atomically
    redone = client.post(f"/api/editor/{ws_id}/redo", json={"include_instances": False, "response_mode": "full"})
    assert redone.status_code == 200
    assert redone.json()["scene"]["summary"]["total_blocks"] == 3

    # Undo once more and apply with response_mode="full"
    assert client.post(f"/api/editor/{ws_id}/undo", json={"include_instances": False}).status_code == 200
    applied_full = client.post(
        f"/api/editor/{ws_id}/optimize-beams",
        json={"construct_index": 0, "apply": True, "response_mode": "full", "include_instances": True},
    )
    assert applied_full.status_code == 200
    ws_full = applied_full.json()["workspace"]
    assert ws_full["response_mode"] == "full"
    assert ws_full["patch"] is None
    assert ws_full["scene"]["summary"]["total_blocks"] == 3
    assert ws_full["scene"]["instances"]["count"] == 3


# ---------------------------------------------------------------------------
# REST: symmetry/audit (integral float ci_hint) & symmetry/sync
# ---------------------------------------------------------------------------


def test_editor_symmetry_audit_integral_float_and_sparse_sync(d21_env: dict[str, Any]) -> None:
    client: TestClient = d21_env["client"]
    opened = client.post("/api/editor/open", json={"path": str(d21_env["asym_path"]), "include_instances": False})
    assert opened.status_code == 200
    ws_id = opened.json()["workspace_id"]

    # Delete slot 0 to make slots SPARSE (remaining live slots: 1, 2, 3, 4)
    del_res = client.post(
        f"/api/editor/{ws_id}/ops",
        json={"op": {"type": "delete_blocks", "construct_index": 0, "block_indices": [0]}, "include_instances": False},
    )
    assert del_res.status_code == 200
    assert del_res.json()["scene"]["summary"]["total_blocks"] == 4

    # Audit with integral float construct_index=0.0 must STILL map to sparse slot indices (1..4, never 0)!
    audit_float = client.post(
        f"/api/editor/{ws_id}/symmetry/audit",
        json={"construct_index": 0.0, "plane_x": 0.0, "check_color": True, "generate_sync_plan": True},
    )
    assert audit_float.status_code == 200
    audit_body = audit_float.json()
    assert audit_body["symmetry_pct"] < 100.0
    finding_indices = {f["block_index"] for f in audit_body["findings"]}
    assert 0 not in finding_indices
    assert finding_indices <= {1, 2, 3, 4}
    delete_ops = [op for op in audit_body["sync_plan"]["ops"] if op["type"] == "delete_blocks"]
    assert delete_ops and sorted(delete_ops[0]["block_indices"]) == [3, 4]

    # Apply atomic mirror_sync via POST /api/editor/{id}/symmetry/sync
    sync_res = client.post(
        f"/api/editor/{ws_id}/symmetry/sync",
        json={
            "construct_index": 0,
            "plane_x": 0.0,
            "source_side": "positive",
            "include_color": True,
            "response_mode": "delta",
        },
    )
    assert sync_res.status_code == 200
    sync_body = sync_res.json()
    assert sync_body["applied"] is True
    assert sync_body["sync_plan"]["blocks_to_delete"] == 2
    assert sync_body["sync_plan"]["blocks_to_place"] == 2
    ws_sync = sync_body["workspace"]
    assert ws_sync["last_op"]["type"] == "mirror_sync"
    assert ws_sync["last_op"]["deleted"] == 2
    assert ws_sync["last_op"]["placed"] == 2
    assert ws_sync["summary"]["total_blocks"] == 4
    rev_synced = ws_sync["revision"]

    # Re-audit reaches 100% symmetry (including color & chiral slope swap)!
    re_audit = client.post(
        f"/api/editor/{ws_id}/symmetry/audit",
        json={"construct_index": 0, "plane_x": 0.0, "check_color": True},
    )
    assert re_audit.status_code == 200
    assert re_audit.json()["symmetry_pct"] == 100.0
    assert re_audit.json()["asymmetric_blocks"] == 0

    # Second sync is a clean no-op (no empty undo step)
    noop_sync = client.post(f"/api/editor/{ws_id}/symmetry/sync", json={"construct_index": 0, "plane_x": 0.0})
    assert noop_sync.status_code == 200
    assert noop_sync.json()["applied"] is False
    assert noop_sync.json()["workspace"] is None
    assert client.get(f"/api/editor/{ws_id}?include_instances=false").json()["revision"] == rev_synced

    # Single UNDO restores exact asymmetric state; single REDO restores 100% symmetry
    assert client.post(f"/api/editor/{ws_id}/undo", json={"include_instances": False}).status_code == 200
    post_undo_audit = client.post(
        f"/api/editor/{ws_id}/symmetry/audit",
        json={"construct_index": 0, "plane_x": 0.0, "check_color": True},
    ).json()
    assert post_undo_audit["symmetry_pct"] < 100.0

    assert client.post(f"/api/editor/{ws_id}/redo", json={"include_instances": False}).status_code == 200
    post_redo_audit = client.post(
        f"/api/editor/{ws_id}/symmetry/audit",
        json={"construct_index": 0, "plane_x": 0.0, "check_color": True},
    ).json()
    assert post_redo_audit["symmetry_pct"] == 100.0


def test_editor_symmetry_sync_surfaces_block_data_warning(d21_env: dict[str, Any]) -> None:
    client: TestClient = d21_env["client"]
    opened = client.post("/api/editor/open", json={"path": str(d21_env["bd_path"]), "include_instances": False})
    assert opened.status_code == 200
    ws_id = opened.json()["workspace_id"]

    sync_res = client.post(
        f"/api/editor/{ws_id}/symmetry/sync",
        json={"construct_index": 0, "plane_x": 0.0, "source_side": "positive"},
    )
    assert sync_res.status_code == 200
    body = sync_res.json()
    assert body["applied"] is True
    assert body["sync_plan"]["block_data_warning_count"] == 1
    assert isinstance(body["workspace"]["last_op"]["warning"], str)
    assert "BlockData" in body["workspace"]["last_op"]["warning"]


# ---------------------------------------------------------------------------
# MCP: optimize_beams, audit_symmetry, mirror_sync
# ---------------------------------------------------------------------------


def test_mcp_d21_tools_end_to_end_sparse_and_guards(d21_env: dict[str, Any]) -> None:
    server: FtdCadMcpServer = d21_env["mcp"]

    # 1. optimize_beams on loaded blueprint_id (preview ok, apply=True rejected)
    loaded_beam = _mcp_json(server, "load_blueprint", {"path": str(d21_env["beam_path"])})
    bp_id = loaded_beam["blueprint_id"]

    opt_preview = _mcp_json(server, "optimize_beams", {"blueprint_id": bp_id})
    assert opt_preview["applied"] is False
    assert opt_preview["workspace"] is None
    assert opt_preview["plan"]["removed_unit_count"] == 7
    assert opt_preview["plan"]["placed_beam_count"] == 2
    # Compact MCP response omits raw arrays
    assert "ops" not in opt_preview["plan"]
    assert "placements" not in opt_preview["plan"]
    assert "delete_slot_indices" not in opt_preview["plan"]

    opt_bp_apply_err = _mcp_call(server, "optimize_beams", {"blueprint_id": bp_id, "apply": True})
    assert opt_bp_apply_err["isError"] is True
    assert "400" in opt_bp_apply_err["content"][0]["text"]

    # 2. optimize_beams on SPARSE workspace_id
    ws_beam = _mcp_json(server, "open_workspace", {"blueprint_id": bp_id})
    ws_beam_id = ws_beam["workspace_id"]
    _mcp_json(
        server,
        "apply_cad_ops",
        {"workspace_id": ws_beam_id, "op": {"type": "delete_blocks", "construct_index": 0, "block_indices": [0]}},
    )
    opt_applied = _mcp_json(server, "optimize_beams", {"workspace_id": ws_beam_id, "apply": True})
    assert opt_applied["applied"] is True
    assert opt_applied["workspace"]["summary"]["total_blocks"] == 3
    assert opt_applied["workspace"]["scene"]["instances"]["count"] == 0
    assert opt_applied["workspace"]["scene"]["instances"]["centers"] == []

    # Undo reverts beam optimization in 1 step
    undone_beam = _mcp_json(server, "undo_redo_workspace", {"workspace_id": ws_beam_id, "action": "undo", "steps": 1})
    assert undone_beam["summary"]["total_blocks"] == 8

    # 3. audit_symmetry on blueprint_id and SPARSE workspace_id
    loaded_asym = _mcp_json(server, "load_blueprint", {"path": str(d21_env["asym_path"])})
    asym_bp_id = loaded_asym["blueprint_id"]
    bp_audit = _mcp_json(
        server,
        "audit_symmetry",
        {"blueprint_id": asym_bp_id, "plane_x": 0.0, "check_color": True, "generate_sync_plan": True},
    )
    assert bp_audit["symmetry_pct"] < 100.0
    assert "sync_plan" in bp_audit
    assert "ops" not in bp_audit["sync_plan"]
    assert bp_audit["sync_plan"]["blocks_to_delete"] == 2
    assert bp_audit["sync_plan"]["blocks_to_place"] == 2

    ws_asym = _mcp_json(server, "open_workspace", {"blueprint_id": asym_bp_id})
    ws_asym_id = ws_asym["workspace_id"]
    _mcp_json(
        server,
        "apply_cad_ops",
        {"workspace_id": ws_asym_id, "op": {"type": "delete_blocks", "construct_index": 0, "block_indices": [0]}},
    )
    ws_audit = _mcp_json(server, "audit_symmetry", {"workspace_id": ws_asym_id, "plane_x": 0.0, "check_color": True})
    assert 0 not in {f["block_index"] for f in ws_audit["findings"]}

    # 4. mirror_sync on SPARSE workspace_id -> compact response -> 100% symmetry -> no-op on repeat -> 1-step undo
    synced = _mcp_json(
        server,
        "mirror_sync",
        {"workspace_id": ws_asym_id, "plane_x": 0.0, "source_side": "positive", "include_color": True},
    )
    assert synced["applied"] is True
    assert "ops" not in synced["sync_plan_summary"]
    assert synced["sync_plan_summary"]["blocks_to_delete"] == 2
    assert synced["sync_plan_summary"]["blocks_to_place"] == 2
    assert synced["workspace"]["summary"]["total_blocks"] == 4
    assert synced["workspace"]["scene"]["instances"]["count"] == 0
    assert synced["workspace"]["scene"]["instances"]["centers"] == []

    re_audit = _mcp_json(server, "audit_symmetry", {"workspace_id": ws_asym_id, "plane_x": 0.0, "check_color": True})
    assert re_audit["symmetry_pct"] == 100.0

    noop_sync = _mcp_json(server, "mirror_sync", {"workspace_id": ws_asym_id, "plane_x": 0.0})
    assert noop_sync["applied"] is False
    assert noop_sync["workspace"] is None

    _mcp_json(server, "undo_redo_workspace", {"workspace_id": ws_asym_id, "action": "undo", "steps": 1})
    after_undo = _mcp_json(server, "audit_symmetry", {"workspace_id": ws_asym_id, "plane_x": 0.0, "check_color": True})
    assert after_undo["symmetry_pct"] < 100.0

    # 5. Unknown-argument rejection (additionalProperties: False) on all 3 tools
    for tool_name, base_args in (
        ("optimize_beams", {"blueprint_id": bp_id, "bogus_arg": 1}),
        ("audit_symmetry", {"blueprint_id": asym_bp_id, "bogus_arg": 1}),
        ("mirror_sync", {"workspace_id": ws_asym_id, "bogus_arg": 1}),
    ):
        err = _mcp_call(server, tool_name, base_args)
        assert err["isError"] is True, f"Expected unknown arg error for {tool_name}"
        assert "Unknown argument" in err["content"][0]["text"]


def test_toctou_revision_conflict_and_atomic_ops_guards(
    d21_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from ftd_cad import api as api_mod, mcp_server as mcp_mod
    from ftd_cad.editor import WorkspaceRevisionConflictError
    from ftd_cad.symmetry import SymmetryError, audit_construct_symmetry, plan_mirror_sync

    client: TestClient = d21_env["client"]
    server: FtdCadMcpServer = d21_env["mcp"]

    # Open workspaces for beam + symmetry TOCTOU checks
    ws_beam_id = client.post(
        "/api/editor/open", json={"path": str(d21_env["beam_path"]), "include_instances": False}
    ).json()["workspace_id"]
    ws_beam = d21_env["state"].get_workspace(ws_beam_id)
    assert ws_beam is not None

    # Direct apply_atomic_block_ops guards:
    # 1) Rejects oversized delete_slot_indices / place_blocks before looping
    with pytest.raises(ValueError, match="exceeds maximum"):
        ws_beam.apply_atomic_block_ops(
            0, op_type="t", label="t", delete_slot_indices=[0, 1, 2], max_blocks=2
        )
    with pytest.raises(ValueError, match="exceeds maximum"):
        ws_beam.apply_atomic_block_ops(
            0,
            op_type="t",
            label="t",
            place_blocks=[{"guid": METAL_1M, "position": [20, 0, 0]}] * 3,
            max_blocks=2,
        )
    # 2) Rejects non-bytes block_data (prevents bytes(10**9) DoS)
    with pytest.raises(ValueError, match="bytes-like"):
        ws_beam.apply_atomic_block_ops(
            0,
            op_type="t",
            label="t",
            place_blocks=[{"guid": METAL_1M, "position": [20, 0, 0], "block_data": 10**9}],
        )
    # 3) Rejects stale expected_revision with WorkspaceRevisionConflictError
    with pytest.raises(WorkspaceRevisionConflictError, match="revision conflict"):
        ws_beam.apply_atomic_block_ops(
            0,
            op_type="t",
            label="t",
            place_blocks=[{"guid": METAL_1M, "position": [20, 0, 0]}],
            expected_revision=ws_beam.revision + 99,
        )

    # 4) REST optimize-beams returns 409 Conflict when workspace mutates between plan and apply
    orig_plan_beams = api_mod.plan_beam_consolidation

    def racy_plan_beams(*args: Any, **kwargs: Any) -> dict[str, Any]:
        plan = orig_plan_beams(*args, **kwargs)
        ws_beam.apply_operation({"type": "rename", "name": "ConcurrentEdit"})
        return plan

    monkeypatch.setattr(api_mod, "plan_beam_consolidation", racy_plan_beams)
    race_beam_resp = client.post(f"/api/editor/{ws_beam_id}/optimize-beams", json={"apply": True})
    assert race_beam_resp.status_code == 409
    assert "revision conflict" in race_beam_resp.json()["detail"].lower()

    # 5) REST symmetry/sync returns 409 Conflict on concurrent mutation
    ws_asym_id = client.post(
        "/api/editor/open", json={"path": str(d21_env["asym_path"]), "include_instances": False}
    ).json()["workspace_id"]
    ws_asym = d21_env["state"].get_workspace(ws_asym_id)
    assert ws_asym is not None
    orig_plan_sync = api_mod.plan_mirror_sync

    def racy_plan_sync(*args: Any, **kwargs: Any) -> dict[str, Any]:
        plan = orig_plan_sync(*args, **kwargs)
        ws_asym.apply_operation({"type": "rename", "name": "ConcurrentSyncEdit"})
        return plan

    monkeypatch.setattr(api_mod, "plan_mirror_sync", racy_plan_sync)
    race_sync_resp = client.post(f"/api/editor/{ws_asym_id}/symmetry/sync", json={"plane_x": 0.0})
    assert race_sync_resp.status_code == 409
    assert "revision conflict" in race_sync_resp.json()["detail"].lower()

    # 6) MCP optimize_beams and mirror_sync surface clean 409 errors on concurrent mutation
    mcp_ws_beam_id = _mcp_json(server, "open_workspace", {"path": str(d21_env["beam_path"])})["workspace_id"]
    mcp_ws_beam = server.state.get_workspace(mcp_ws_beam_id)
    assert mcp_ws_beam is not None

    def racy_mcp_beams(*args: Any, **kwargs: Any) -> dict[str, Any]:
        plan = orig_plan_beams(*args, **kwargs)
        mcp_ws_beam.apply_operation({"type": "rename", "name": "McpRace"})
        return plan

    monkeypatch.setattr(mcp_mod, "plan_beam_consolidation", racy_mcp_beams)
    mcp_beam_err = _mcp_call(server, "optimize_beams", {"workspace_id": mcp_ws_beam_id, "apply": True})
    assert mcp_beam_err["isError"] is True
    assert "409" in mcp_beam_err["content"][0]["text"]

    mcp_ws_asym_id = _mcp_json(server, "open_workspace", {"path": str(d21_env["asym_path"])})["workspace_id"]
    mcp_ws_asym = server.state.get_workspace(mcp_ws_asym_id)
    assert mcp_ws_asym is not None

    def racy_mcp_sync(*args: Any, **kwargs: Any) -> dict[str, Any]:
        plan = orig_plan_sync(*args, **kwargs)
        mcp_ws_asym.apply_operation({"type": "rename", "name": "McpSyncRace"})
        return plan

    monkeypatch.setattr(mcp_mod, "plan_mirror_sync", racy_mcp_sync)
    mcp_sync_err = _mcp_call(server, "mirror_sync", {"workspace_id": mcp_ws_asym_id, "plane_x": 0.0})
    assert mcp_sync_err["isError"] is True
    assert "409" in mcp_sync_err["content"][0]["text"]

    # 7) symmetry.py validates slot_indices length, bools, and negative ints
    loaded_asym = ws_asym.current_loaded
    with pytest.raises(SymmetryError, match="length"):
        audit_construct_symmetry(loaded_asym, ws_asym.catalog, slot_indices=[0, 1])
    with pytest.raises(SymmetryError, match="non-negative integer"):
        audit_construct_symmetry(
            loaded_asym,
            ws_asym.catalog,
            slot_indices=[True] + list(range(1, len(loaded_asym.construct_blocks[0]))),
        )
    with pytest.raises(SymmetryError, match="non-negative"):
        plan_mirror_sync(
            loaded_asym,
            ws_asym.catalog,
            slot_indices=[-1] + list(range(1, len(loaded_asym.construct_blocks[0]))),
        )
