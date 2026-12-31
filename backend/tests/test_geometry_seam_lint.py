"""Adversarial unit, incremental-parity, REST API & MCP tests for D19 Part 3 & API/MCP."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ftd_cad.api import create_app
from ftd_cad.blueprint import parse_blueprint_data
from ftd_cad.catalog import Catalog, CatalogItem, MeshRecord
from ftd_cad.config import Settings
from ftd_cad.editor import BlueprintWorkspace
from ftd_cad.linter import LintOptions, lint_blueprint
from ftd_cad.mcp_server import FtdCadMcpServer
from ftd_cad.rotations import BLR_MATRICES, mat_apply
try:
    from tests._mesh_fixtures import (
        build_obj_from_ftd_tris,
        make_ftd_box_tris,
        make_slope_tris,
        make_strict_chiral_tris,
    )
except ImportError:
    from _mesh_fixtures import (  # type: ignore[no-redef]
        build_obj_from_ftd_tris,
        make_ftd_box_tris,
        make_slope_tris,
        make_strict_chiral_tris,
    )

CUBE_GUID = "11111111-1111-4111-8111-111111111111"
SLOPE_GUID = "22222222-2222-4222-8222-222222222222"
CHIRAL_L_GUID = "33333333-3333-4333-8333-333333333333"
CHIRAL_R_GUID = "44444444-4444-4444-8444-444444444444"


def _make_seam_catalog(tmp_path: Path, *, with_obj: bool = True) -> Catalog:
    cube = CatalogItem(
        guid=CUBE_GUID,
        display_name="Metal Block",
        raw_name="Metal Block",
        category="Core_Structural",
        category_label="Structural",
        material_group="Metal",
        category_color=[0.5, 0.55, 0.65],
        lod_color=[0.5, 0.55, 0.65, 1.0],
        cost=5.0,
        weight=10.0,
        health=300.0,
        armour_class=40.0,
        size_neg=[0, 0, 0],
        size_pos=[0, 0, 0],
        local_center=[0.0, 0.0, 0.0],
        voxel_count=1,
        flags={"structural_component": True},
        attach_directions={"up": True, "down": True, "left": True, "right": True, "forwards": True, "back": True},
        mesh_guid="mesh-cube" if with_obj else None,
        is_full_opaque_box=True,
    )
    slope = CatalogItem(
        guid=SLOPE_GUID,
        display_name="Metal Slope (1m)",
        raw_name="Metal Slope (1m)",
        category="Core_Structural",
        category_label="Structural",
        material_group="Metal",
        category_color=[0.5, 0.55, 0.65],
        lod_color=[0.6, 0.55, 0.45, 1.0],
        cost=3.0,
        weight=5.0,
        health=150.0,
        armour_class=40.0,
        size_neg=[0, 0, 0],
        size_pos=[0, 0, 0],
        local_center=[0.0, 0.0, 0.0],
        voxel_count=1,
        flags={"structural_component": True},
        attach_directions={"up": False, "down": True, "left": True, "right": True, "forwards": False, "back": True},
        mesh_guid="mesh-slope" if with_obj else None,
        is_full_opaque_box=False,
    )
    chiral_l = CatalogItem(
        guid=CHIRAL_L_GUID,
        display_name="Metal Transition Left",
        raw_name="Metal Transition Left",
        category="Core_Structural",
        category_label="Structural",
        material_group="Metal",
        category_color=[0.5, 0.55, 0.65],
        lod_color=[0.6, 0.55, 0.45, 1.0],
        cost=3.0,
        weight=5.0,
        health=150.0,
        armour_class=40.0,
        size_neg=[0, 0, 0],
        size_pos=[0, 0, 1],
        local_center=[0.0, 0.0, 0.5],
        voxel_count=2,
        flags={"structural_component": True},
        attach_directions={"up": False, "down": True, "left": True, "right": False, "forwards": False, "back": True},
        mesh_guid="mesh-chiral-l" if with_obj else None,
        mirror_lateral_guid=CHIRAL_R_GUID,
        is_full_opaque_box=False,
    )
    chiral_r = CatalogItem(
        guid=CHIRAL_R_GUID,
        display_name="Metal Transition Right",
        raw_name="Metal Transition Right",
        category="Core_Structural",
        category_label="Structural",
        material_group="Metal",
        category_color=[0.5, 0.55, 0.65],
        lod_color=[0.6, 0.55, 0.45, 1.0],
        cost=3.0,
        weight=5.0,
        health=150.0,
        armour_class=40.0,
        size_neg=[0, 0, 0],
        size_pos=[0, 0, 1],
        local_center=[0.0, 0.0, 0.5],
        voxel_count=2,
        flags={"structural_component": True},
        attach_directions={"up": False, "down": True, "left": False, "right": True, "forwards": False, "back": True},
        mesh_guid="mesh-chiral-r" if with_obj else None,
        mirror_lateral_guid=CHIRAL_L_GUID,
        is_full_opaque_box=False,
    )

    meshes: dict[str, MeshRecord] = {}
    if with_obj:
        for m_guid, tris, scale, offset in (
            ("mesh-cube", make_ftd_box_tris(), [1.0, 1.0, 1.0], [0.0, 0.0, 0.0]),
            ("mesh-slope", make_slope_tris(length_z=1, height_y=1.0), [1.0, 1.0, 1.0], [0.0, 0.0, 0.0]),
            ("mesh-chiral-l", make_strict_chiral_tris("left"), [1.0, 1.0, 2.0], [0.0, 0.0, 0.5]),
            ("mesh-chiral-r", make_strict_chiral_tris("right"), [1.0, 1.0, 2.0], [0.0, 0.0, 0.5]),
        ):
            p = tmp_path / f"{m_guid}.obj"
            p.write_text(build_obj_from_ftd_tris(tris), encoding="utf-8")
            meshes[m_guid] = MeshRecord(m_guid, m_guid, str(p), scale, "Synthetic", offset)

    return Catalog(
        items={it.guid: it for it in (cube, slope, chiral_l, chiral_r)},
        meshes=meshes,
        base_item_count=4,
        dup_item_count=0,
        mesh_count=len(meshes),
        game_dir="",
        cache_path="",
        built_at="",
    )


def _bp_raw(blocks: list[tuple[int, tuple[int, int, int], int]], name: str = "Seam Test") -> dict[str, Any]:
    return {
        "FileModelVersion": {"Major": 1, "Minor": 0},
        "Name": name,
        "Version": 1,
        "SavedTotalBlockCount": len(blocks),
        "SavedMaterialCost": 0,
        "ContainedMaterialCost": 0,
        "ItemDictionary": {
            "1": CUBE_GUID,
            "2": SLOPE_GUID,
            "3": CHIRAL_L_GUID,
            "4": CHIRAL_R_GUID,
        },
        "Blueprint": {
            "GameVersion": "synthetic",
            "LocalPosition": "0,0,0",
            "LocalRotation": "0,0,0,1",
            "COL": ["0.5,0.55,0.6,1.0"],
            "BLP": [f"{p[0]},{p[1]},{p[2]}" for _, p, _ in blocks],
            "BLR": [r for _, _, r in blocks],
            "BlockIds": [bid for bid, _, _ in blocks],
            "BCI": [0] * len(blocks),
            "BlockCount": len(blocks),
            "TotalBlockCount": len(blocks),
            "SCs": [],
        },
    }


def _find_blr(mapping: dict[tuple[int, int, int], tuple[int, int, int]]) -> int:
    for i, m in enumerate(BLR_MATRICES):
        if all(mat_apply(m, src) == dst for src, dst in mapping.items()):
            return i
    raise AssertionError(f"No BLR for mapping {mapping}")


# ---------------------------------------------------------------------------
# 1. Part 3 Seam Orientation Lint Rules & Zero False Positives
# ---------------------------------------------------------------------------


def test_reversed_exterior_slope_flagged_with_working_suggested_blr(tmp_path: Path) -> None:
    """Exterior slope facing into solid wall with full back facing open air fires SLOPE_REVERSED_EXTERIOR."""
    cat = _make_seam_catalog(tmp_path, with_obj=True)
    # Solid deck at y=0, solid wall at z=0 y=1.
    # At (0, 1, 1):
    # - Proper BLR=0 slope has full -Y (touches deck), full -Z (touches wall at z=0), sloped face +Y+Z (faces open air!).
    # - Reversed BLR=2 slope has full -Y, full +Z (exposed to open air at z=2!), open -Z (jammed into solid wall at z=0!).
    blr_reversed = _find_blr({(0, 1, 0): (0, 1, 0), (0, 0, 1): (0, 0, -1)})

    good_bp = parse_blueprint_data(
        _bp_raw([(1, (0, 0, 0), 0), (1, (0, 0, 1), 0), (1, (0, 1, 0), 0), (2, (0, 1, 1), 0)]),
        cat,
    )
    good_lint = lint_blueprint(good_bp, cat, LintOptions(enable_armor_rules=False, enable_volatility_rules=False, enable_structural_rules=False, enable_geometry_rules=True))
    geom_good = [f for f in good_lint.scene["findings"] if f["rule_group"] == "geometry"]
    assert geom_good == [], f"Properly oriented exterior slope should have 0 geometry findings, got {geom_good}"

    bad_bp = parse_blueprint_data(
        _bp_raw([(1, (0, 0, 0), 0), (1, (0, 0, 1), 0), (1, (0, 1, 0), 0), (2, (0, 1, 1), blr_reversed)]),
        cat,
    )
    bad_lint = lint_blueprint(bad_bp, cat, LintOptions(enable_armor_rules=False, enable_volatility_rules=False, enable_structural_rules=False, enable_geometry_rules=True))
    rev_findings = [f for f in bad_lint.scene["findings"] if f["rule_id"] == "SLOPE_REVERSED_EXTERIOR"]
    assert len(rev_findings) == 1
    finding = rev_findings[0]
    assert finding["rule_group"] == "geometry"
    assert finding["severity"] == "warning"
    assert finding.get("suggested_blr") == 0

    # Disabling geometry rules suppresses it cleanly
    disabled = lint_blueprint(bad_bp, cat, LintOptions(enable_armor_rules=False, enable_volatility_rules=False, enable_structural_rules=False, enable_geometry_rules=False))
    assert disabled.scene["findings"] == []


def test_enclosed_internal_hesh_heat_airgap_slope_has_zero_false_positives(tmp_path: Path) -> None:
    """An enclosed internal HESH/HEAT spall-liner slope surrounded by solid walls MUST NOT be flagged."""
    cat = _make_seam_catalog(tmp_path, with_obj=True)
    # 3x3x3 solid metal box with a slope at the exact center (0, 0, 0) pointing into the wall!
    blocks: list[tuple[int, tuple[int, int, int], int]] = []
    for x in (-1, 0, 1):
        for y in (-1, 0, 1):
            for z in (-1, 0, 1):
                if (x, y, z) == (0, 0, 0):
                    blocks.append((2, (0, 0, 0), 0))  # Internal HESH/HEAT spall slope
                else:
                    blocks.append((1, (x, y, z), 0))
    bp = parse_blueprint_data(_bp_raw(blocks, name="Spall Liner Box"), cat)
    report = lint_blueprint(
        bp,
        cat,
        LintOptions(enable_armor_rules=False, enable_volatility_rules=False, enable_structural_rules=False, enable_geometry_rules=True),
    )
    geom_findings = [f for f in report.scene["findings"] if f["rule_group"] == "geometry"]
    assert geom_findings == [], f"Internal HESH/HEAT air-gap slope must not be flagged: {geom_findings}"


def test_slope_seam_mismatch_info_and_metadata_only_skip(tmp_path: Path) -> None:
    """Adjacent exterior slopes with partial-vs-empty seam trigger SLOPE_SEAM_MISMATCH Info; metadata_only skips cleanly."""
    cat = _make_seam_catalog(tmp_path, with_obj=True)
    # Deck at y=0, x in {0, 1}.
    # At (0, 1, 0): slope BLR=0 (partial +X = 0.5, slopes +Y+Z).
    # At (1, 1, 0): slope rotated so its -X face is EMPTY (0.0) while abutting (0,1,0)'s partial +X (0.5)!
    # Rotate slope so +Z (empty) -> -X: BLR mapping +Z -> -X, +Y -> +Y
    blr_empty_neg_x = _find_blr({(0, 1, 0): (0, 1, 0), (0, 0, 1): (-1, 0, 0)})
    bp = parse_blueprint_data(
        _bp_raw([
            (1, (0, 0, 0), 0),
            (1, (1, 0, 0), 0),
            (2, (0, 1, 0), 0),
            (2, (1, 1, 0), blr_empty_neg_x),
        ]),
        cat,
    )
    report = lint_blueprint(
        bp,
        cat,
        LintOptions(enable_armor_rules=False, enable_volatility_rules=False, enable_structural_rules=False, enable_geometry_rules=True),
    )
    seam_findings = [f for f in report.scene["findings"] if f["rule_id"] == "SLOPE_SEAM_MISMATCH"]
    assert len(seam_findings) >= 1
    assert all(f["severity"] == "info" and f["rule_group"] == "geometry" for f in seam_findings)

    # Without .obj meshes, geometry rules skip gracefully with 0 findings
    cat_no_obj = _make_seam_catalog(tmp_path, with_obj=False)
    bp_no_obj = parse_blueprint_data(
        _bp_raw([(1, (0, 0, 0), 0), (1, (1, 0, 0), 0), (2, (0, 1, 0), 0), (2, (1, 1, 0), blr_empty_neg_x)]),
        cat_no_obj,
    )
    report_no_obj = lint_blueprint(
        bp_no_obj,
        cat_no_obj,
        LintOptions(enable_armor_rules=False, enable_volatility_rules=False, enable_structural_rules=False, enable_geometry_rules=True),
    )
    assert report_no_obj.scene["findings"] == []
    assert report_no_obj.scene["summary"].get("geometry_rules_available") is False


# ---------------------------------------------------------------------------
# 2. Exact Parity Between Full lint_blueprint and IncrementalLintSession
# ---------------------------------------------------------------------------


def test_incremental_lint_exact_parity_for_geometry_rules(tmp_path: Path) -> None:
    """Live CAD edits placing, fixing, and deleting reversed slopes must match full lint_blueprint exactly."""
    cat = _make_seam_catalog(tmp_path, with_obj=True)
    blr_reversed = _find_blr({(0, 1, 0): (0, 1, 0), (0, 0, 1): (0, 0, -1)})
    base_bp = parse_blueprint_data(
        _bp_raw([(1, (0, 0, 0), 0), (1, (0, 0, 1), 0), (1, (0, 1, 0), 0)]),
        cat,
    )
    ws = BlueprintWorkspace.from_loaded(base_bp, cat)
    opts = LintOptions(
        enable_armor_rules=False,
        enable_volatility_rules=False,
        enable_structural_rules=False,
        enable_geometry_rules=True,
    )
    # Prime incremental lint session before edits
    init_inc = ws.lint_current(opts)
    assert init_inc.scene["findings"] == []

    def _norm_findings(loaded_lint) -> list[tuple[str, str, int, int, int | None]]:
        return [
            (f["rule_id"], f["severity"], f["construct_index"], f["block_index"], f.get("suggested_blr"))
            for f in loaded_lint.scene["findings"]
        ]

    # Step 1: Place reversed slope -> incremental detects SLOPE_REVERSED_EXTERIOR identically to full lint
    ws.apply_operation({
        "type": "place_blocks",
        "construct_index": 0,
        "blocks": [{"guid": SLOPE_GUID, "position": [0, 1, 1], "rotation_index": blr_reversed, "color_index": 0}],
    })
    inc_report_1 = ws.lint_current(opts)
    full_report_1 = lint_blueprint(ws.current_loaded, cat, opts)
    assert _norm_findings(inc_report_1) == _norm_findings(full_report_1)
    assert len(inc_report_1.scene["findings"]) == 1
    assert inc_report_1.scene["findings"][0]["rule_id"] == "SLOPE_REVERSED_EXTERIOR"

    # Step 2: Replace with properly oriented BLR=0 slope -> finding disappears in both!
    ws.apply_operation({"type": "delete_region", "construct_index": 0, "min_pos": [0, 1, 1], "max_pos": [0, 1, 1]})
    ws.apply_operation({
        "type": "place_blocks",
        "construct_index": 0,
        "blocks": [{"guid": SLOPE_GUID, "position": [0, 1, 1], "rotation_index": 0, "color_index": 0}],
    })
    inc_report_2 = ws.lint_current(opts)
    full_report_2 = lint_blueprint(ws.current_loaded, cat, opts)
    assert _norm_findings(inc_report_2) == _norm_findings(full_report_2) == []


# ---------------------------------------------------------------------------
# 3. REST API & MCP Integration for D19
# ---------------------------------------------------------------------------


def test_rest_api_and_mcp_d19_endpoints_and_tools(tmp_path: Path) -> None:
    """Verify REST geometry/find-rotation/render-headers and MCP tools #15/#16 + updated render/lint."""
    cat = _make_seam_catalog(tmp_path, with_obj=True)
    bp_dir = tmp_path / "blueprints"
    bp_dir.mkdir()
    bp_file = bp_dir / "sample.blueprint"
    bp_file.write_text(
        json.dumps(_bp_raw([(1, (0, 0, 0), 0), (1, (0, 0, 1), 0), (1, (0, 1, 0), 0), (2, (0, 1, 1), 0)])),
        encoding="utf-8",
    )
    settings = Settings(game_dir=tmp_path, blueprint_dirs=(bp_dir,), catalog_cache_path=tmp_path / "catalog.json")
    app = create_app(settings=settings, catalog=cat)
    state = app.state.ftd_cad
    client = TestClient(app)

    # 1. REST GET /api/catalog/block/{guid}/geometry
    r_geo = client.get(f"/api/catalog/block/{SLOPE_GUID}/geometry?rotation_index=0")
    assert r_geo.status_code == 200, r_geo.text
    geo_body = r_geo.json()
    assert geo_body["geometry_source"] == "obj_mesh"
    assert geo_body["sloped_normals"][0]["direction_label"] == "+Y+Z"

    assert client.get("/api/catalog/block/missing-guid/geometry").status_code == 404
    assert client.get(f"/api/catalog/block/{SLOPE_GUID}/geometry?rotation_index=24").status_code == 400

    # 2. REST POST /api/catalog/block/find-rotation (including chiral mirror twin!)
    r_solve = client.post(
        "/api/catalog/block/find-rotation",
        json={
            "guid": CHIRAL_L_GUID,
            "full_faces": ["-Y"],
            "open_faces": ["-X", "+Y", "+Z"],
            "partial_faces": ["-Z", "+X"],
            "long_axis": "z",
        },
    )
    assert r_solve.status_code == 200, r_solve.text
    solve_body = r_solve.json()
    assert solve_body["used_mirror_twin"] is True
    assert solve_body["recommended_guid"] == CHIRAL_R_GUID
    assert solve_body["recommended_blr"] == 0

    # 3. REST render views & slice headers + partial min_x validation
    r_load = client.post("/api/blueprints/load", json={"path": str(bp_file), "include_instances": False})
    assert r_load.status_code == 200
    bp_id = r_load.json()["blueprint_id"]

    r_views = client.get(f"/api/blueprints/{bp_id}/render/views.png?views=iso_all&render_mode=auto&width=400&height=320")
    assert r_views.status_code == 200
    assert r_views.headers.get("x-render-mode-used") == "mesh"
    assert int(r_views.headers.get("x-mesh-blocks-rendered", "0")) >= 1

    r_slice = client.get(f"/api/blueprints/{bp_id}/render/slice.png?axis=y&coord=1&render_mode=auto&width=360&height=300")
    assert r_slice.status_code == 200
    assert r_slice.headers.get("x-render-mode-used") == "mesh"

    # Partial crop query params must fail with 400
    assert client.get(f"/api/blueprints/{bp_id}/render/views.png?min_x=0&max_x=2").status_code == 400
    assert client.get(f"/api/blueprints/{bp_id}/render/slice.png?min_x=0").status_code == 400

    # 4. MCP server tools #15 & #16 + render_views_png / render_slice_png telemetry
    server = FtdCadMcpServer(state=state)
    tools_resp = server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    assert tools_resp is not None
    tool_names = [t["name"] for t in tools_resp["result"]["tools"]]
    assert "inspect_block_geometry" in tool_names
    assert "find_block_rotation" in tool_names
    assert len(tool_names) == 16

    # Initialize instructions length stays within 500..2000 contract
    init_resp = server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": {}})
    assert init_resp is not None
    instr = init_resp["result"]["instructions"]
    assert 500 <= len(instr) <= 2000
    assert "find_block_rotation" in instr

    # Call inspect_block_geometry via MCP
    mcp_geo = server.handle_message({
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {"name": "inspect_block_geometry", "arguments": {"guid": SLOPE_GUID, "rotation_index": 0}},
    })
    assert mcp_geo is not None and not mcp_geo["result"].get("isError")
    mcp_geo_payload = json.loads(mcp_geo["result"]["content"][0]["text"])
    assert mcp_geo_payload["sloped_normals"][0]["direction_label"] == "+Y+Z"

    # Call find_block_rotation via MCP
    mcp_solve = server.handle_message({
        "jsonrpc": "2.0",
        "id": 4,
        "method": "tools/call",
        "params": {
            "name": "find_block_rotation",
            "arguments": {"guid": SLOPE_GUID, "slope_facing": "+Y+Z", "full_faces": ["-Y", "-Z"]},
        },
    })
    assert mcp_solve is not None and not mcp_solve["result"].get("isError")
    mcp_solve_payload = json.loads(mcp_solve["result"]["content"][0]["text"])
    assert mcp_solve_payload["recommended_blr"] == 0

    # Call render_views_png via MCP with iso_all + region crop + telemetry check
    mcp_render = server.handle_message({
        "jsonrpc": "2.0",
        "id": 5,
        "method": "tools/call",
        "params": {
            "name": "render_views_png",
            "arguments": {
                "blueprint_id": bp_id,
                "views": "iso_all",
                "render_mode": "auto",
                "min_pos": [0, 0, 0],
                "max_pos": [1, 1, 1],
                "width": 360,
                "height": 300,
            },
        },
    })
    assert mcp_render is not None and not mcp_render["result"].get("isError")
    mcp_render_meta = json.loads(mcp_render["result"]["content"][1]["text"])
    assert mcp_render_meta["render_mode_used"] == "mesh"
    assert mcp_render_meta["region"] == {"min_pos": [0.0, 0.0, 0.0], "max_pos": [1.0, 1.0, 1.0]}
