"""Tier 5 local MCP JSON-RPC 2.0 stdio server tests."""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path
from typing import Any

import pytest

from ftd_cad import __version__
from ftd_cad.catalog import load_or_build_catalog
from ftd_cad.config import Settings
from ftd_cad.mcp_server import (
    AGENT_GUIDE_URI,
    JSONRPC_INVALID_PARAMS,
    JSONRPC_INVALID_REQUEST,
    JSONRPC_METHOD_NOT_FOUND,
    JSONRPC_PARSE_ERROR,
    MAX_BATCH_OPS,
    MCP_RESOURCE_NOT_FOUND,
    MCP_SERVER_INSTRUCTIONS,
    FtdCadMcpServer,
)

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"

MESH_CUBE = "0351e648-f409-430d-b45f-ec58f7b1623f"

WOOD = "aaaaaaaa-1111-4111-8111-111111111111"
METAL = "bbbbbbbb-2222-4222-8222-222222222222"
HEAVY = "bbbbbbbb-2222-4222-8222-333333333333"
HEART = "cccccccc-3333-4333-8333-333333333333"
AMMO = "dddddddd-4444-4444-8444-444444444444"

ITEM_IDS: dict[int, str] = {
    1: WOOD,
    2: METAL,
    3: HEAVY,
    4: HEART,
    5: AMMO,
}

EXPECTED_TOOLS: frozenset[str] = frozenset({
    "list_blueprints",
    "list_prefabs",
    "load_blueprint",
    "search_catalog_palette",
    "inspect_block_geometry",
    "find_block_rotation",
    "query_region",
    "query_slice",
    "inspect_block",
    "diff_blueprints",
    "lint_blueprint",
    "render_slice_png",
    "render_views_png",
    "open_workspace",
    "create_prefab",
    "place_prefab",
    "optimize_beams",
    "audit_symmetry",
    "mirror_sync",
    "apply_cad_ops",
    "undo_redo_workspace",
    "export_blueprint",
})


def _item(
    guid: str,
    name: str,
    *,
    ac: float,
    cost: float = 5.0,
    weight: float = 10.0,
    class_name: str = "Block",
    structural: bool = True,
    explosion_on_death: int = 0,
) -> dict[str, Any]:
    return {
        "ComponentId": {"Guid": guid, "Name": name},
        "DisplayName": name,
        "Code": {"ClassName": class_name},
        "Cost": {"Material": cost},
        "Weight": weight,
        "Health": 200.0,
        "ArmourClass": ac,
        "LowLevelOfDetailColor": "0.35,0.45,0.55,1",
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
            "ExplosionOnDeath": explosion_on_death,
            "Flammability": 0,
        },
        "MeshReference": {
            "IsValidReference": True,
            "Reference": {"Guid": MESH_CUBE, "Name": MESH_CUBE},
        },
    }


def _blueprint_dict(
    blocks: list[tuple[int, tuple[int, int, int], int]],
    *,
    name: str = "MCP Test Hull",
) -> dict[str, Any]:
    return {
        "FileModelVersion": {"Major": 1, "Minor": 0},
        "Name": name,
        "Version": 1,
        "SavedTotalBlockCount": len(blocks),
        "SavedMaterialCost": 0.0,
        "ContainedMaterialCost": 50.0,
        "ItemDictionary": {str(k): v for k, v in ITEM_IDS.items()},
        "Blueprint": {
            "GameVersion": "synthetic-4.4",
            "LocalPosition": "0,0,0",
            "LocalRotation": "0,0,0,1",
            "COL": ["0,0,0,0", "1,0,0,1", "0,1,0,1", "0,0,1,1"] + ["0.5,0.5,0.5,1"] * 28,
            "CSI": [0.0, 1.0, -1.0],
            "BLP": [f"{p[0]},{p[1]},{p[2]}" for _, p, _ in blocks],
            "BLR": [r for _, _, r in blocks],
            "BlockIds": [bid for bid, _, _ in blocks],
            "BCI": [0] * len(blocks),
            "BlockData": "",
            "BlockState": f"=0,{len(blocks)}" if blocks else "",
            "BlockStringDataIds": [],
            "BlockStringData": [],
            "BlockCount": len(blocks),
            "TotalBlockCount": len(blocks),
            "AliveCount": len(blocks),
            "SCs": [],
        },
    }


def _rpc_call_tool(
    server: FtdCadMcpServer,
    name: str,
    arguments: dict[str, Any] | None = None,
    req_id: int = 1,
) -> dict[str, Any]:
    resp = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        }
    )
    assert resp is not None
    assert "result" in resp, f"Expected result, got: {resp}"
    return resp["result"]


def _parse_text_json(tool_result: dict[str, Any]) -> dict[str, Any]:
    assert tool_result["isError"] is False, f"Tool returned error: {tool_result}"
    text_blocks = [b for b in tool_result["content"] if b["type"] == "text"]
    assert text_blocks, f"No text block in {tool_result}"
    return json.loads(text_blocks[0]["text"])


@pytest.fixture
def mcp_env(tmp_path: Path) -> dict[str, Any]:
    game = tmp_path / "game"
    mods = game / "From_The_Depths_Data" / "StreamingAssets" / "Mods"
    specs = [
        ("Core_Structural", "Wood.item", _item(WOOD, "Wood Block", ac=8, cost=1, weight=5)),
        ("Core_Structural", "Metal.item", _item(METAL, "Metal Block", ac=40, cost=5, weight=20)),
        ("Core_Structural", "Heavy.item", _item(HEAVY, "Heavy Armour Block", ac=60, cost=25, weight=80)),
        (
            "Core_AI",
            "Mainframe.item",
            _item(HEART, "AI Mainframe", ac=15, cost=50, weight=30, class_name="AIMainframe", structural=False),
        ),
        (
            "Core_Weapons",
            "AmmoBox.item",
            _item(
                AMMO,
                "Ammo Box",
                ac=10,
                cost=20,
                weight=15,
                class_name="AmmoBox",
                structural=False,
                explosion_on_death=1,
            ),
        ),
    ]
    for category, fname, payload in specs:
        out_dir = mods / category / "Items"
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / fname).write_text(json.dumps(payload), encoding="utf-8")

    bp_dir = tmp_path / "blueprints"
    bp_dir.mkdir()
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()

    base_blocks = [
        (2, (0, 0, 0), 0),
        (2, (1, 0, 0), 0),
        (2, (-1, 0, 0), 0),
        (2, (0, 0, 1), 0),
        (2, (0, 0, -1), 0),
        (4, (0, 1, 0), 0),  # AI Mainframe (heart, exposed)
        (5, (1, 1, 0), 0),  # Ammo Box adjacent to heart (volatile)
    ]
    target_blocks = [
        (3, (0, 0, 0), 0),  # modified: Metal -> Heavy
        (2, (1, 0, 0), 0),
        (2, (-1, 0, 0), 0),
        (2, (0, 0, 1), 0),
        (2, (0, 0, -1), 0),
        (4, (0, 1, 0), 0),
        (5, (1, 1, 0), 0),
        (2, (0, 1, 1), 0),  # added bow armor block
    ]

    base_path = bp_dir / "base_hull.blueprint"
    target_path = bp_dir / "upgraded_hull.blueprint"
    outside_path = outside_dir / "secret.blueprint"

    base_path.write_text(json.dumps(_blueprint_dict(base_blocks, name="Base Hull")), encoding="utf-8")
    target_path.write_text(json.dumps(_blueprint_dict(target_blocks, name="Upgraded Hull")), encoding="utf-8")
    outside_path.write_text(json.dumps(_blueprint_dict(base_blocks, name="Secret Hull")), encoding="utf-8")

    settings = Settings(
        game_dir=game,
        blueprint_dirs=(bp_dir,),
        catalog_cache_path=tmp_path / "catalog.json",
    )
    catalog = load_or_build_catalog(settings, force_rebuild=True)
    server = FtdCadMcpServer(settings=settings, catalog=catalog)
    return {
        "server": server,
        "bp_dir": bp_dir,
        "outside_dir": outside_dir,
        "base_path": base_path,
        "target_path": target_path,
        "outside_path": outside_path,
    }


def test_jsonrpc_protocol_lifecycle_and_errors(mcp_env: dict[str, Any]) -> None:
    server: FtdCadMcpServer = mcp_env["server"]

    # Initialize (default / 2025-03-26)
    init_resp = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "clientInfo": {"name": "pytest", "version": "1.0"}},
        }
    )
    assert init_resp is not None
    assert init_resp["id"] == 1
    assert init_resp["result"]["protocolVersion"] == "2025-03-26"
    assert init_resp["result"]["capabilities"] == {
        "tools": {"listChanged": False},
        "resources": {"subscribe": False, "listChanged": False},
    }
    assert init_resp["result"]["serverInfo"] == {"name": "ftd-cad-mcp", "version": __version__}
    assert init_resp["result"]["instructions"] == MCP_SERVER_INSTRUCTIONS

    # Initialize echoing 2024-11-05
    init_legacy = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": "init-legacy",
            "method": "initialize",
            "params": {"protocolVersion": "2024-11-05"},
        }
    )
    assert init_legacy is not None
    assert init_legacy["result"]["protocolVersion"] == "2024-11-05"

    # Notifications (omitted id -> None)
    assert server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert server.handle_message({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 1}}) is None

    # Ping
    ping_resp = server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "ping"})
    assert ping_resp == {"jsonrpc": "2.0", "id": 2, "result": {}}

    # tools/list returns all 22 typed tools with JSON schemas
    list_resp = server.handle_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    assert list_resp is not None
    tools = list_resp["result"]["tools"]
    names = {t["name"] for t in tools}
    assert names == EXPECTED_TOOLS
    assert len(tools) == 22
    for tool in tools:
        assert isinstance(tool["description"], str) and tool["description"]
        assert tool["inputSchema"]["type"] == "object"

    # Unknown method -> -32601
    unknown_resp = server.handle_message({"jsonrpc": "2.0", "id": 4, "method": "unknown/method"})
    assert unknown_resp is not None
    assert unknown_resp["error"]["code"] == JSONRPC_METHOD_NOT_FOUND
    assert unknown_resp["id"] == 4

    # Bad JSON -> -32700
    parse_err = server.handle_message("{not valid json")
    assert parse_err is not None
    assert parse_err["error"]["code"] == JSONRPC_PARSE_ERROR
    assert parse_err["id"] is None

    # Non-standard NaN constant in JSON -> -32700
    nan_err = server.handle_message('{"jsonrpc":"2.0","id":5,"method":"ping","params":{"x":NaN}}')
    assert nan_err is not None
    assert nan_err["error"]["code"] == JSONRPC_PARSE_ERROR

    # Invalid request -> -32600
    bad_ver = server.handle_message({"jsonrpc": "1.0", "id": 6, "method": "ping"})
    assert bad_ver is not None
    assert bad_ver["error"]["code"] == JSONRPC_INVALID_REQUEST

    bad_root = server.handle_message("[1, 2, 3]")
    assert bad_root is not None
    assert bad_root["error"]["code"] == JSONRPC_INVALID_REQUEST

    # Invalid params -> -32602
    bad_params = server.handle_message({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"arguments": {}}})
    assert bad_params is not None
    assert bad_params["error"]["code"] == JSONRPC_INVALID_PARAMS

    bad_args_type = server.handle_message(
        {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "list_blueprints", "arguments": "nope"}}
    )
    assert bad_args_type is not None
    assert bad_args_type["error"]["code"] == JSONRPC_INVALID_PARAMS

    # Unknown tool -> JSON-RPC -32602 per MCP spec
    unknown_tool = server.handle_message(
        {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "nonexistent_tool", "arguments": {}}}
    )
    assert unknown_tool is not None
    assert unknown_tool["error"]["code"] == JSONRPC_INVALID_PARAMS
    assert "Unknown tool" in unknown_tool["error"]["message"]

    # id: null rejected with -32600 per MCP spec
    null_id = server.handle_message({"jsonrpc": "2.0", "id": None, "method": "ping"})
    assert null_id is not None
    assert null_id["error"]["code"] == JSONRPC_INVALID_REQUEST

    # Notification with an id rejected with -32600
    bad_notif = server.handle_message({"jsonrpc": "2.0", "id": 10, "method": "notifications/initialized"})
    assert bad_notif is not None
    assert bad_notif["error"]["code"] == JSONRPC_INVALID_REQUEST

    # Unknown tool argument rejected (additionalProperties: false enforced)
    bad_arg = _rpc_call_tool(server, "list_blueprints", {"unknown_typo": 123}, req_id=11)
    assert bad_arg["isError"] is True
    assert "Unknown argument" in bad_arg["content"][0]["text"]


def test_all_13_mcp_tools_end_to_end(mcp_env: dict[str, Any]) -> None:
    server: FtdCadMcpServer = mcp_env["server"]
    base_path: Path = mcp_env["base_path"]
    target_path: Path = mcp_env["target_path"]
    bp_dir: Path = mcp_env["bp_dir"]

    # 1. list_blueprints
    listed = _parse_text_json(_rpc_call_tool(server, "list_blueprints", {"query": "hull", "limit": 10}))
    assert listed["total_found"] == 2
    assert listed["returned_count"] == 2
    assert listed["truncated"] is False
    assert {f["name"] for f in listed["files"]} == {"base_hull", "upgraded_hull"}

    # 2. load_blueprint (compact: include_instances=false)
    loaded_base = _parse_text_json(_rpc_call_tool(server, "load_blueprint", {"path": str(base_path)}))
    base_id = loaded_base["blueprint_id"]
    assert loaded_base["name"] == "Base Hull"
    assert loaded_base["summary"]["total_blocks"] == 7
    assert loaded_base["instances"]["count"] == 0
    assert loaded_base["instances"]["centers"] == []

    # 3. search_catalog_palette
    palette = _parse_text_json(_rpc_call_tool(server, "search_catalog_palette", {"q": "metal", "limit": 10}))
    assert palette["returned_count"] >= 1
    assert any(item["guid"] == METAL for item in palette["items"])
    assert isinstance(palette["refit_materials"], list)

    # 4. query_region (on loaded blueprint)
    region = _parse_text_json(
        _rpc_call_tool(
            server,
            "query_region",
            {
                "blueprint_id": base_id,
                "min_pos": [-1, 0, -1],
                "max_pos": [1, 1, 1],
                "space": "world",
            },
        )
    )
    assert region["blueprint_id"] == base_id
    assert region["total_matched"] == 7
    assert len(region["blocks"]) == 7

    # 6. diff_blueprints (compact, no instance float arrays)
    diff_res = _parse_text_json(
        _rpc_call_tool(
            server,
            "diff_blueprints",
            {
                "base_blueprint_id": base_id,
                "target_path": str(target_path),
                "align_origin": True,
            },
        )
    )
    diff_id = diff_res["diff_id"]
    assert diff_res["summary"]["added_blocks"] == 1
    assert diff_res["summary"]["modified_blocks"] == 1
    assert diff_res["instances"]["count"] == 0
    assert diff_res["instances"]["centers"] == []
    assert diff_res["instances"]["diff_colors"] == []
    assert diff_res["instances"]["diff_statuses"] == []

    # 7. lint_blueprint (compact, no instance float arrays)
    lint_res = _parse_text_json(
        _rpc_call_tool(
            server,
            "lint_blueprint",
            {
                "blueprint_id": base_id,
                "enable_armor_rules": True,
                "enable_volatility_rules": True,
                "enable_structural_rules": True,
                "min_armor_m": 2,
                "min_armor_ac": 30.0,
            },
        )
    )
    lint_id = lint_res["lint_id"]
    assert lint_res["summary"]["total_findings"] >= 1
    assert len(lint_res["findings"]) >= 1
    assert lint_res["instances"]["count"] == 0
    assert lint_res["instances"]["lint_severities"] == []
    assert lint_res["instances"]["lint_colors"] == []

    # 5. query_slice (material + diff + lint overlays)
    slice_mat = _parse_text_json(
        _rpc_call_tool(
            server,
            "query_slice",
            {"blueprint_id": base_id, "axis": "y", "coord": 0, "legend_mode": "material"},
        )
    )
    assert slice_mat["axis"] == "y"
    assert slice_mat["coord"] == 0
    assert slice_mat["occupied_cells"] == 5
    assert isinstance(slice_mat["ascii_grid"], str) and slice_mat["ascii_grid"]

    slice_lint = _parse_text_json(
        _rpc_call_tool(
            server,
            "query_slice",
            {
                "blueprint_id": base_id,
                "axis": "y",
                "coord": 1,
                "legend_mode": "lint",
                "lint_id": lint_id,
            },
        )
    )
    assert slice_lint["legend_mode"] == "lint"
    assert slice_lint["occupied_cells"] == 2

    # 8. render_slice_png (valid PNG header + metadata text block)
    slice_png_res = _rpc_call_tool(
        server,
        "render_slice_png",
        {
            "blueprint_id": base_id,
            "axis": "y",
            "coord": 0,
            "overlay": "paint",
            "width": 320,
            "height": 240,
        },
    )
    assert slice_png_res["isError"] is False
    assert len(slice_png_res["content"]) == 2
    img_block, meta_block = slice_png_res["content"]
    assert img_block["type"] == "image"
    assert img_block["mimeType"] == "image/png"
    raw_slice_png = base64.b64decode(img_block["data"])
    assert raw_slice_png.startswith(PNG_MAGIC)
    slice_meta = json.loads(meta_block["text"])
    assert slice_meta["blueprint_id"] == base_id
    assert slice_meta["size_bytes"] == len(raw_slice_png)

    # 9. render_views_png (with diff overlay using cached diff_id)
    views_png_res = _rpc_call_tool(
        server,
        "render_views_png",
        {
            "blueprint_id": base_id,
            "views": "4view",
            "overlay": "diff",
            "diff_id": diff_id,
            "width": 400,
            "height": 300,
        },
    )
    assert views_png_res["isError"] is False
    assert len(views_png_res["content"]) == 2
    views_img, views_meta_block = views_png_res["content"]
    assert views_img["type"] == "image"
    assert views_img["mimeType"] == "image/png"
    raw_views_png = base64.b64decode(views_img["data"])
    assert raw_views_png.startswith(PNG_MAGIC)
    views_meta = json.loads(views_meta_block["text"])
    assert views_meta["views"] == "4view"
    assert views_meta["overlay"] == "diff"

    # 10. open_workspace (from blueprint_id and blank=true)
    ws_open = _parse_text_json(_rpc_call_tool(server, "open_workspace", {"blueprint_id": base_id}))
    ws_id = ws_open["workspace_id"]
    assert ws_open["revision"] == 0
    assert ws_open["dirty"] is False
    assert ws_open["scene"]["instances"]["count"] == 0
    assert ws_open["summary"]["total_blocks"] == 7

    blank_ws = _parse_text_json(_rpc_call_tool(server, "open_workspace", {"blank": True, "name": "Scratch Hull"}))
    assert blank_ws["name"] == "Scratch Hull"
    assert blank_ws["summary"]["total_blocks"] == 0

    # 11. apply_cad_ops (single op + sequential batch)
    single_op_res = _parse_text_json(
        _rpc_call_tool(
            server,
            "apply_cad_ops",
            {
                "workspace_id": ws_id,
                "op": {
                    "type": "place_blocks",
                    "construct_index": 0,
                    "blocks": [{"guid": HEAVY, "position": [0, 1, 1], "rotation_index": 0, "color_index": 0}],
                },
            },
        )
    )
    assert single_op_res["applied_count"] == 1
    assert single_op_res["dirty"] is True
    assert single_op_res["summary"]["total_blocks"] == 8
    assert single_op_res["scene"]["instances"]["count"] == 0

    batch_res = _parse_text_json(
        _rpc_call_tool(
            server,
            "apply_cad_ops",
            {
                "workspace_id": ws_id,
                "ops": [
                    {
                        "type": "place_blocks",
                        "construct_index": 0,
                        "blocks": [{"guid": METAL, "position": [0, 1, -1], "rotation_index": 0, "color_index": 0}],
                    },
                    {
                        "type": "place_blocks",
                        "construct_index": 0,
                        "blocks": [{"guid": METAL, "position": [-1, 1, 0], "rotation_index": 0, "color_index": 0}],
                    },
                ],
            },
        )
    )
    assert batch_res["applied_count"] == 2
    assert len(batch_res["results"]) == 2
    assert batch_res["summary"]["total_blocks"] == 10

    # Query & render directly against workspace_id
    ws_region = _parse_text_json(
        _rpc_call_tool(
            server,
            "query_region",
            {"workspace_id": ws_id, "min_pos": [-2, 0, -2], "max_pos": [2, 2, 2]},
        )
    )
    assert ws_region["workspace_id"] == ws_id
    assert ws_region["total_matched"] == 10

    ws_png_res = _rpc_call_tool(
        server,
        "render_slice_png",
        {"workspace_id": ws_id, "axis": "y", "coord": 1, "width": 256, "height": 256},
    )
    assert ws_png_res["isError"] is False
    assert base64.b64decode(ws_png_res["content"][0]["data"]).startswith(PNG_MAGIC)

    # 12. undo_redo_workspace (multi-step undo then redo)
    undone = _parse_text_json(
        _rpc_call_tool(server, "undo_redo_workspace", {"workspace_id": ws_id, "action": "undo", "steps": 2})
    )
    assert undone["steps_applied"] == 2
    assert undone["summary"]["total_blocks"] == 8
    assert undone["can_redo"] is True

    redone = _parse_text_json(
        _rpc_call_tool(server, "undo_redo_workspace", {"workspace_id": ws_id, "action": "redo", "steps": 2})
    )
    assert redone["steps_applied"] == 2
    assert redone["summary"]["total_blocks"] == 10

    # 13. export_blueprint (diff, lint, and safe non-overwriting save_copy)
    exp_diff = _parse_text_json(
        _rpc_call_tool(server, "export_blueprint", {"workspace_id": ws_id, "mode": "diff"})
    )
    assert exp_diff["mode"] == "diff"
    assert exp_diff["summary"]["added_blocks"] == 3
    assert exp_diff["instances"]["diff_colors"] == []

    exp_lint = _parse_text_json(
        _rpc_call_tool(server, "export_blueprint", {"workspace_id": ws_id, "mode": "lint"})
    )
    assert exp_lint["mode"] == "lint"
    assert exp_lint["instances"]["lint_severities"] == []

    exp_save = _parse_text_json(
        _rpc_call_tool(
            server,
            "export_blueprint",
            {
                "workspace_id": ws_id,
                "mode": "save_copy",
                "filename": "mcp_saved_copy",
                "target_dir": str(bp_dir),
            },
        )
    )
    assert exp_save["mode"] == "save_copy"
    saved_file = Path(exp_save["saved_path"])
    assert saved_file.exists()
    assert saved_file.name == "mcp_saved_copy.blueprint"
    assert exp_save["size_bytes"] == saved_file.stat().st_size

    # Verify saved copy reloads cleanly
    reloaded = _parse_text_json(_rpc_call_tool(server, "load_blueprint", {"path": str(saved_file)}))
    assert reloaded["summary"]["total_blocks"] == 10


def test_security_guards_and_caps(mcp_env: dict[str, Any]) -> None:
    server: FtdCadMcpServer = mcp_env["server"]
    base_path: Path = mcp_env["base_path"]
    outside_path: Path = mcp_env["outside_path"]
    outside_dir: Path = mcp_env["outside_dir"]
    bp_dir: Path = mcp_env["bp_dir"]

    # Outside-allowlist reads rejected (403)
    for tool_name, args in (
        ("load_blueprint", {"path": str(outside_path)}),
        ("lint_blueprint", {"path": str(outside_path)}),
        ("open_workspace", {"path": str(outside_path)}),
        ("diff_blueprints", {"base_path": str(outside_path), "target_path": str(base_path)}),
    ):
        res = _rpc_call_tool(server, tool_name, args)
        assert res["isError"] is True, f"Expected allowlist rejection for {tool_name}"
        assert "403" in res["content"][0]["text"]

    # Open workspace for save_copy & batch cap tests
    ws = _parse_text_json(_rpc_call_tool(server, "open_workspace", {"path": str(base_path)}))
    ws_id = ws["workspace_id"]

    # save_copy refuses overwrite of existing file (409) and preserves original bytes
    original_bytes = base_path.read_bytes()
    overwrite_res = _rpc_call_tool(
        server,
        "export_blueprint",
        {
            "workspace_id": ws_id,
            "mode": "save_copy",
            "filename": "base_hull.blueprint",
            "target_dir": str(bp_dir),
        },
    )
    assert overwrite_res["isError"] is True
    assert "409" in overwrite_res["content"][0]["text"]
    assert base_path.read_bytes() == original_bytes

    # save_copy rejects outside target_dir (403)
    escape_dir_res = _rpc_call_tool(
        server,
        "export_blueprint",
        {
            "workspace_id": ws_id,
            "mode": "save_copy",
            "filename": "escape.blueprint",
            "target_dir": str(outside_dir),
        },
    )
    assert escape_dir_res["isError"] is True
    assert "403" in escape_dir_res["content"][0]["text"]
    assert not (outside_dir / "escape.blueprint").exists()

    # save_copy rejects path traversal filename
    traversal_res = _rpc_call_tool(
        server,
        "export_blueprint",
        {
            "workspace_id": ws_id,
            "mode": "save_copy",
            "filename": "../escape.blueprint",
            "target_dir": str(bp_dir),
        },
    )
    assert traversal_res["isError"] is True
    assert "400" in traversal_res["content"][0]["text"]

    # apply_cad_ops batch cap (> 50 ops rejected without mutating workspace)
    too_many_ops = [
        {
            "type": "place_blocks",
            "construct_index": 0,
            "blocks": [{"guid": METAL, "position": [i, 5, 0], "rotation_index": 0, "color_index": 0}],
        }
        for i in range(MAX_BATCH_OPS + 1)
    ]
    cap_res = _rpc_call_tool(server, "apply_cad_ops", {"workspace_id": ws_id, "ops": too_many_ops})
    assert cap_res["isError"] is True
    assert str(MAX_BATCH_OPS) in cap_res["content"][0]["text"]
    assert server.state.get_workspace(ws_id).revision == 0  # type: ignore[union-attr]

    # Non-finite float rejected in lint_blueprint
    loaded = _parse_text_json(_rpc_call_tool(server, "load_blueprint", {"path": str(base_path)}))
    nan_lint = _rpc_call_tool(
        server,
        "lint_blueprint",
        {"blueprint_id": loaded["blueprint_id"], "min_armor_ac": float("inf")},
    )
    assert nan_lint["isError"] is True
    assert "finite" in nan_lint["content"][0]["text"].lower()

    # Render dimension bounds enforced
    bad_dim = _rpc_call_tool(
        server,
        "render_slice_png",
        {"blueprint_id": loaded["blueprint_id"], "width": 4096, "height": 512},
    )
    assert bad_dim["isError"] is True


def test_stdio_roundtrip_and_loop_resilience(mcp_env: dict[str, Any]) -> None:
    server: FtdCadMcpServer = mcp_env["server"]
    base_path: Path = mcp_env["base_path"]

    requests = [
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),  # must NOT emit stdout line
        "",  # blank line must be skipped cleanly
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
        "{corrupt json line",  # must emit -32700 and NOT crash loop
        json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}),
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "load_blueprint", "arguments": {"path": str(base_path)}},
            }
        ),
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "load_blueprint", "arguments": {"path": str(mcp_env["outside_path"])}},
            }
        ),
    ]

    stdin = io.StringIO("\n".join(requests) + "\n")
    stdout = io.StringIO()
    exit_code = server.run_stdio(stdin=stdin, stdout=stdout)
    assert exit_code == 0

    lines = [line for line in stdout.getvalue().splitlines() if line.strip()]
    # 6 responses: ids 1, 2, None(-32700), 3, 4, 5 (notification & blank line emit nothing)
    assert len(lines) == 6
    parsed = [json.loads(line) for line in lines]

    assert parsed[0]["id"] == 1
    assert parsed[0]["result"]["serverInfo"]["name"] == "ftd-cad-mcp"

    assert parsed[1] == {"jsonrpc": "2.0", "id": 2, "result": {}}

    assert parsed[2]["id"] is None
    assert parsed[2]["error"]["code"] == JSONRPC_PARSE_ERROR

    assert parsed[3]["id"] == 3
    assert len(parsed[3]["result"]["tools"]) == 22

    assert parsed[4]["id"] == 4
    assert parsed[4]["result"]["isError"] is False
    bp_payload = json.loads(parsed[4]["result"]["content"][0]["text"])
    assert bp_payload["summary"]["total_blocks"] == 7

    assert parsed[5]["id"] == 5
    assert parsed[5]["result"]["isError"] is True
    assert "403" in parsed[5]["result"]["content"][0]["text"]


def test_stdio_oversized_line_and_utf8_roundtrip(
    mcp_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    import ftd_cad.mcp_server as mcp_mod

    server: FtdCadMcpServer = mcp_env["server"]
    monkeypatch.setattr(mcp_mod, "MAX_MCP_MESSAGE_BYTES", 256)

    oversized_req = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {"name": "list_blueprints", "arguments": {"query": "A" * 512}},
        }
    )
    utf8_req = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {"name": "list_blueprints", "arguments": {"query": "巡洋艦_äöü"}},
        },
        ensure_ascii=False,
    )
    ping_req = json.dumps({"jsonrpc": "2.0", "id": 12, "method": "ping"})

    stdin = io.StringIO(oversized_req + "\n" + utf8_req + "\n" + ping_req + "\n")
    stdout = io.StringIO()
    exit_code = server.run_stdio(stdin=stdin, stdout=stdout)
    assert exit_code == 0

    raw_output = stdout.getvalue()
    # Output must remain pure ASCII JSON lines (ensure_ascii=True)
    raw_output.encode("ascii")
    lines = [line for line in raw_output.splitlines() if line.strip()]
    assert len(lines) == 3
    parsed = [json.loads(line) for line in lines]

    assert parsed[0]["id"] is None
    assert parsed[0]["error"]["code"] == JSONRPC_INVALID_REQUEST
    assert "maximum" in parsed[0]["error"]["message"].lower() or "size" in parsed[0]["error"]["message"].lower()

    assert parsed[1]["id"] == 11
    assert parsed[1]["result"]["isError"] is False
    utf8_payload = json.loads(parsed[1]["result"]["content"][0]["text"])
    assert utf8_payload["total_found"] == 0
    assert utf8_payload["returned_count"] == 0
    assert utf8_payload["files"] == []

    assert parsed[2] == {"jsonrpc": "2.0", "id": 12, "result": {}}


def test_inspect_block_mcp_tool_and_move_region_schema(mcp_env: dict[str, Any]) -> None:
    import struct
    from ftd_cad.serializer import encode_block_data_records

    server: FtdCadMcpServer = mcp_env["server"]
    bp_dir: Path = mcp_env["bp_dir"]

    # Check apply_cad_ops description advertises move_region
    list_resp = server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert list_resp is not None
    tools_by_name = {t["name"]: t for t in list_resp["result"]["tools"]}
    apply_desc = tools_by_name["apply_cad_ops"]["description"]
    assert "move_region" in apply_desc
    assert "place_blocks" in apply_desc
    assert "copy_paste_region" in apply_desc

    # Create a blueprint with BlockData + BlockStringData
    ai_body = struct.pack("<IH", 7, 13) + b"\x05\x00\x00\x00\x00\x00\x00" + struct.pack("<HB", 2, 10) + b"TestTag123"
    raw = _blueprint_dict(
        [(2, (0, 0, 0), 0), (4, (0, 1, 0), 0)],
        name="Inspect Block Test",
    )
    raw["Blueprint"]["BlockData"] = encode_block_data_records({1: ai_body})
    raw["Blueprint"]["BlockStringDataIds"] = [1]
    raw["Blueprint"]["BlockStringData"] = ["Main Brain"]
    bp_path = bp_dir / "inspect_block.blueprint"
    bp_path.write_text(json.dumps(raw), encoding="utf-8")

    loaded = _parse_text_json(_rpc_call_tool(server, "load_blueprint", {"path": str(bp_path)}))
    bp_id = loaded["blueprint_id"]

    # inspect_block on loaded blueprint (without and with TLV)
    plain = _parse_text_json(
        _rpc_call_tool(server, "inspect_block", {"blueprint_id": bp_id, "construct_index": 0, "block_index": 1})
    )
    assert plain["has_block_data"] is True
    assert plain["block_data_bytes"] == len(ai_body)
    assert plain["string_data"] == ["Main Brain"]
    assert plain["block_data_tlv"] is None

    with_tlv = _parse_text_json(
        _rpc_call_tool(
            server,
            "inspect_block",
            {"blueprint_id": bp_id, "construct_index": 0, "block_index": 1, "include_block_data_tlv": True},
        )
    )
    assert with_tlv["block_data_tlv"]["format"] == "ftd_tlv_v1"
    assert with_tlv["block_data_tlv"]["sections"][0]["tag_id"] == 5
    assert with_tlv["block_data_tlv"]["sections"][0]["fields"][0]["ascii_preview"] == "TestTag123"

    # inspect_block on active workspace after move_region
    ws = _parse_text_json(_rpc_call_tool(server, "open_workspace", {"blueprint_id": bp_id}))
    ws_id = ws["workspace_id"]
    moved = _parse_text_json(
        _rpc_call_tool(
            server,
            "apply_cad_ops",
            {
                "workspace_id": ws_id,
                "op": {
                    "type": "move_region",
                    "construct_index": 0,
                    "min_pos": [0, 1, 0],
                    "max_pos": [0, 1, 0],
                    "offset": [2, 0, 0],
                },
            },
        )
    )
    assert moved["results"][0]["moved_with_block_data"] == 1
    assert "warning" in moved["results"][0]

    ws_blk = _parse_text_json(
        _rpc_call_tool(
            server,
            "inspect_block",
            {"workspace_id": ws_id, "construct_index": 0, "block_index": 1, "include_block_data_tlv": True},
        )
    )
    assert ws_blk["workspace_id"] == ws_id
    assert ws_blk["local_position"] == [2, 1, 0]
    assert ws_blk["has_block_data"] is True
    assert ws_blk["block_data_tlv"]["format"] == "ftd_tlv_v1"

    # Error handling: both or neither of blueprint_id/workspace_id
    err_both = _rpc_call_tool(
        server,
        "inspect_block",
        {"blueprint_id": bp_id, "workspace_id": ws_id, "construct_index": 0, "block_index": 0},
    )
    assert err_both["isError"] is True
    err_none = _rpc_call_tool(server, "inspect_block", {"construct_index": 0, "block_index": 0})
    assert err_none["isError"] is True


def test_initialize_instructions_and_agent_guide_resource(mcp_env: dict[str, Any]) -> None:
    import re
    from ftd_cad.editor import _SUPPORTED_OPS
    from ftd_cad.rotations import BLR_MATRICES, mat_apply

    server: FtdCadMcpServer = mcp_env["server"]
    base_path: Path = mcp_env["base_path"]

    # 1. initialize returns concise instructions and resources capability
    init_resp = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2024-11-05"},
        }
    )
    assert init_resp is not None
    result = init_resp["result"]
    assert result["protocolVersion"] == "2024-11-05"
    assert result["capabilities"]["resources"] == {"subscribe": False, "listChanged": False}
    instructions = result["instructions"]
    assert isinstance(instructions, str) and 500 <= len(instructions) <= 2000
    assert "move_region" in instructions
    assert AGENT_GUIDE_URI in instructions
    assert "ftd_tlv_v1" in instructions
    assert "subsystems" in instructions
    assert "save_copy" in instructions
    assert "list_prefabs" in instructions
    assert "create_prefab" in instructions
    assert "prefab_id" in instructions
    assert "place_prefab" in instructions
    assert "optimize_beams" in instructions
    assert "audit_symmetry" in instructions
    assert "mirror_sync" in instructions

    # 2. resources/list exposes ftd-cad://guide/agent as text/markdown
    list_resp = server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "resources/list"})
    assert list_resp is not None
    resources = list_resp["result"]["resources"]
    assert len(resources) == 1
    assert resources[0]["uri"] == AGENT_GUIDE_URI
    assert resources[0]["mimeType"] == "text/markdown"
    assert resources[0]["name"] == "FtD CAD Agent Guide"

    # 3. resources/read returns full guide covering all 10 CAD ops and all 24 BLR rows
    read_resp = server.handle_message(
        {"jsonrpc": "2.0", "id": 3, "method": "resources/read", "params": {"uri": AGENT_GUIDE_URI}}
    )
    assert read_resp is not None
    contents = read_resp["result"]["contents"]
    assert len(contents) == 1
    assert contents[0]["uri"] == AGENT_GUIDE_URI
    assert contents[0]["mimeType"] == "text/markdown"
    guide_text = contents[0]["text"]

    for op_name in _SUPPORTED_OPS:
        assert op_name in guide_text, f"Missing op {op_name!r} in agent guide"
    assert "AdvCannonAmmoIntake" in guide_text
    assert "ftd_tlv_v1" in guide_text
    assert "raw_hex_fallback" in guide_text
    assert "has_block_data" in guide_text
    assert "list_prefabs" in guide_text
    assert "create_prefab" in guide_text
    assert "prefab_id" in guide_text

    # Verify every BLR row 0..23 matches rotations.py BLR_MATRICES
    for i in range(24):
        m = BLR_MATRICES[i]
        r = mat_apply(m, (1, 0, 0))
        u = mat_apply(m, (0, 1, 0))
        f = mat_apply(m, (0, 0, 1))
        expected_row = f"| {i} | `{r}` | `{u}` | `{f}` |"
        assert expected_row in guide_text, f"BLR row mismatch or missing: {expected_row}"

    # 4. Verify every JSON op example in Section 3 matches _SUPPORTED_OPS and executes cleanly
    json_blocks = re.findall(r"```json\s*(\{.*?\})\s*```", guide_text, flags=re.DOTALL)
    parsed_ops = [json.loads(blk) for blk in json_blocks]
    assert {op["type"] for op in parsed_ops} == _SUPPORTED_OPS
    assert len(parsed_ops) == len(_SUPPORTED_OPS)

    ws = _parse_text_json(_rpc_call_tool(server, "open_workspace", {"path": str(base_path)}))
    ws_id = ws["workspace_id"]
    for op_example in parsed_ops:
        op_payload = dict(op_example)
        if op_payload["type"] == "place_blocks":
            op_payload["blocks"] = [
                {**blk, "guid": METAL, "position": [5, 5, 5]} for blk in op_payload["blocks"]
            ]
        elif op_payload["type"] == "fill_box":
            op_payload["guid"] = METAL
            op_payload["min_pos"] = [6, 0, 6]
            op_payload["max_pos"] = [7, 0, 7]
        elif op_payload["type"] == "move_region":
            op_payload["min_pos"] = [6, 0, 6]
            op_payload["max_pos"] = [7, 0, 7]
            op_payload["offset"] = [1, 0, 0]
        elif op_payload["type"] == "copy_paste_region":
            op_payload["min_pos"] = [0, 0, 0]
            op_payload["max_pos"] = [0, 0, 0]
            op_payload["offset"] = [10, 0, 0]
        elif op_payload["type"] == "mirror_region":
            op_payload["min_pos"] = [10, 0, 0]
            op_payload["max_pos"] = [10, 0, 0]
            op_payload["axis"] = "x"
            op_payload["plane"] = 0.0
        elif op_payload["type"] == "delete_blocks":
            op_payload["block_indices"] = [0]
        res = _rpc_call_tool(server, "apply_cad_ops", {"workspace_id": ws_id, "op": op_payload})
        assert res["isError"] is False, f"Example op {op_payload['type']} failed: {res}"

    # 5. Error handling for resources/read
    for bad_params in ({}, {"uri": ""}, {"uri": "   "}, {"uri": 123}, {"uri": None}):
        err_resp = server.handle_message(
            {"jsonrpc": "2.0", "id": 10, "method": "resources/read", "params": bad_params}
        )
        assert err_resp is not None
        assert err_resp["error"]["code"] == JSONRPC_INVALID_PARAMS

    not_found = server.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 11,
            "method": "resources/read",
            "params": {"uri": "ftd-cad://guide/does-not-exist"},
        }
    )
    assert not_found is not None
    assert not_found["error"]["code"] == MCP_RESOURCE_NOT_FOUND
    assert "ftd-cad://guide/does-not-exist" in not_found["error"]["message"]
