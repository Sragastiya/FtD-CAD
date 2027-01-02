"""D21 symmetry audit & mirror sync engine + REST API tests."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ftd_cad.api import create_app
from ftd_cad.blueprint import parse_blueprint_data
from ftd_cad.catalog import Catalog, CatalogItem
from ftd_cad.config import DEFAULT_GAME_DIR, Settings, discover_blueprint_files
from ftd_cad.editor import BlueprintWorkspace
from ftd_cad.rotations import mirror_blr
from ftd_cad.serializer import encode_block_data_records
from ftd_cad.symmetry import (
    MAX_FINDINGS,
    SymmetryError,
    audit_construct_symmetry,
    plan_mirror_sync,
)

METAL = "guid-metal"
BEAM_X = "guid-beam-x"
BEAM_Z = "guid-beam-z"
SLOPE = "guid-slope"
CHIRAL_L = "guid-chiral-left"
CHIRAL_R = "guid-chiral-right"
DECO = "guid-decoration"


def _item(
    guid: str,
    name: str,
    sn: list[int],
    sp: list[int],
    *,
    mirror: str | None = None,
    roles: list[str] | None = None,
) -> CatalogItem:
    return CatalogItem(
        guid=guid,
        raw_name=name,
        display_name=name,
        category="Core_Structural",
        category_label="Structural",
        material_group="Metal",
        category_color=[0.5, 0.5, 0.5],
        lod_color=[0.5, 0.5, 0.5],
        cost=1.0,
        weight=1.0,
        health=10.0,
        armour_class=5.0,
        size_neg=sn,
        size_pos=sp,
        local_center=[0.0, 0.0, 0.0],
        voxel_count=max(1, (sn[0] + sp[0] + 1) * (sn[1] + sp[1] + 1) * (sn[2] + sp[2] + 1)),
        flags={},
        attach_directions={},
        roles=list(roles or []),
        mirror_lateral_guid=mirror,
        is_full_opaque_box=True,
    )


def _catalog() -> Catalog:
    items = [
        _item(METAL, "Metal Block", [0, 0, 0], [0, 0, 0]),
        _item(BEAM_X, "Metal Beam X", [0, 0, 0], [2, 0, 0]),
        _item(BEAM_Z, "Metal Beam Z", [0, 0, 0], [0, 0, 2]),
        _item(SLOPE, "Metal Slope", [0, 0, 0], [0, 0, 1]),
        _item(CHIRAL_L, "Chiral Left", [0, 0, 0], [0, 0, 0], mirror=CHIRAL_R),
        _item(CHIRAL_R, "Chiral Right", [0, 0, 0], [0, 0, 0], mirror=CHIRAL_L),
        _item(DECO, "Decoration", [0, 0, 0], [0, 0, 0], roles=["decoration"]),
    ]
    return Catalog(
        items={it.guid: it for it in items},
        base_item_count=len(items),
        dup_item_count=0,
        mesh_count=0,
        game_dir="",
        cache_path="",
        built_at="",
    )


def _bd(payload: bytes) -> bytes:
    return len(payload).to_bytes(4, "little") + b"\x00\x00" + payload


def _spec(guid: str, pos: tuple[int, int, int], blr: int = 0, color: int = 0) -> tuple:
    return (guid, pos, blr, color)


def _construct_node(
    ids: list[int],
    positions: list[tuple[int, int, int]],
    blrs: list[int],
    colors: list[int],
    *,
    block_data: str = "",
    scs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    n = len(ids)
    return {
        "ItemNumber": 0,
        "BlockIds": ids,
        "BLP": [f"{x},{y},{z}" for x, y, z in positions],
        "BLR": list(blrs),
        "BCI": list(colors),
        "BlockData": block_data,
        "BlockState": "0" * n,
        "BlockCount": n,
        "AliveCount": n,
        "TotalBlockCount": n,
        "COL": ["0,0,0,0"] * 32,
        "LocalPosition": "0,0,0",
        "LocalRotation": "0,0,0,1",
        "PersistentSubObjectIndex": 0,
        "SCs": scs or [],
        "BlockStringData": [],
        "BlockStringDataIds": [],
    }


def _make_raw(
    catalog: Catalog,
    specs: list[tuple],
    *,
    block_data_indices: list[int] | None = None,
    child_specs: list[tuple] | None = None,
) -> dict[str, Any]:
    guid_to_id = {g: i + 1 for i, g in enumerate(catalog.items)}

    def build(spec_list: list[tuple]) -> list:
        ids, positions, blrs, colors = [], [], [], []
        for guid, pos, blr, color in spec_list:
            ids.append(guid_to_id[guid])
            positions.append(pos)
            blrs.append(blr)
            colors.append(color)
        return [ids, positions, blrs, colors]

    ids, positions, blrs, colors = build(specs)
    children = []
    if child_specs is not None:
        cids, cpos, cblr, ccol = build(child_specs)
        child = _construct_node(cids, cpos, cblr, ccol)
        child["PersistentSubObjectIndex"] = 1
        children.append(child)
    bd = ""
    if block_data_indices:
        bd = encode_block_data_records(
            {idx: _bd(b"\x01") for idx in block_data_indices}
        )
    root = _construct_node(ids, positions, blrs, colors, block_data=bd, scs=children)
    return {
        "Name": "D21 Symmetry",
        "Version": 3,
        "ItemDictionary": {str(v): k for k, v in guid_to_id.items()},
        "SavedTotalBlockCount": len(specs),
        "SavedMaterialCost": 0.0,
        "ContainedMaterialCost": 0.0,
        "Blueprint": root,
    }


def _loaded(catalog: Catalog, specs: list[tuple], **kwargs: Any):
    raw = _make_raw(catalog, specs, **kwargs)
    return parse_blueprint_data(raw, catalog, keep_raw=True)


def test_symmetric_craft_is_100_pct():
    cat = _catalog()
    loaded = _loaded(cat, [_spec(METAL, (-2, 0, 0)), _spec(METAL, (2, 0, 0))])
    res = audit_construct_symmetry(loaded, cat)
    assert res["construct_index"] == 0
    assert res["plane_x"] == 0.0
    assert res["audited_blocks"] == 2
    assert res["symmetric_blocks"] == 2
    assert res["asymmetric_blocks"] == 0
    assert res["symmetry_pct"] == 100.0
    assert res["findings"] == []
    assert res["total_findings"] == 0
    assert res["truncated"] is False
    assert res["counts_by_status"]["symmetric"] == 2

    empty = _loaded(cat, [])
    empty_res = audit_construct_symmetry(empty, cat)
    assert empty_res["audited_blocks"] == 0
    assert empty_res["symmetry_pct"] == 100.0


def test_half_integer_plane_pairs_adjacent_voxels():
    cat = _catalog()
    loaded = _loaded(cat, [_spec(METAL, (0, 0, 0)), _spec(METAL, (1, 0, 0))])
    res = audit_construct_symmetry(loaded, cat, plane_x=0.5)
    assert res["plane_x"] == 0.5
    assert res["symmetric_blocks"] == 2
    assert res["symmetry_pct"] == 100.0

    res_zero = audit_construct_symmetry(loaded, cat, plane_x=0.0)
    assert res_zero["asymmetric_blocks"] == 1
    assert res_zero["symmetric_blocks"] == 1
    statuses = {f["status"] for f in res_zero["findings"]}
    assert statuses == {"missing_counterpart"}


def test_multi_voxel_beams_and_slopes_anchor_shift():
    cat = _catalog()
    # Beam along +X anchored at x=1 occupies 1..3; mirrored across 0 -> -3..-1.
    source_only = _loaded(cat, [_spec(BEAM_X, (1, 0, 0))])
    missing = audit_construct_symmetry(source_only, cat)
    assert missing["findings"][0]["status"] == "missing_counterpart"
    assert missing["findings"][0]["expected_position"] == [-3, 0, 0]

    paired = _loaded(
        cat,
        [_spec(BEAM_X, (1, 0, 0)), _spec(BEAM_X, (-3, 0, 0))],
    )
    res = audit_construct_symmetry(paired, cat)
    assert res["symmetric_blocks"] == 2
    assert res["symmetry_pct"] == 100.0

    # Rotated beam (BLR 1) along local +X -> world -Z; X mirror must flip anchor
    # in both X and Z (expected anchor is (-2, 0, -2), not (-2, 0, 0)).
    blr = 1
    expected_blr = mirror_blr(blr, "x", "x")
    rotated_source = _loaded(cat, [_spec(BEAM_X, (2, 0, 0), blr)])
    rotated_missing = audit_construct_symmetry(rotated_source, cat)
    assert rotated_missing["findings"][0]["expected_position"] == [-2, 0, -2]
    rotated = _loaded(
        cat,
        [
            _spec(BEAM_X, (2, 0, 0), blr),
            _spec(BEAM_X, (-2, 0, -2), expected_blr),
        ],
    )
    rotated_res = audit_construct_symmetry(rotated, cat)
    assert rotated_res["symmetry_pct"] == 100.0

    # Slopes use the same exact bounding-box anchor derivation.
    slope_loaded = _loaded(cat, [_spec(SLOPE, (1, 0, 0))])
    slope_missing = audit_construct_symmetry(slope_loaded, cat)
    assert slope_missing["findings"][0]["status"] == "missing_counterpart"
    assert slope_missing["findings"][0]["expected_position"] == [-1, 0, 0]

    slope_pair = _loaded(
        cat,
        [_spec(SLOPE, (1, 0, 0)), _spec(SLOPE, (-1, 0, 0))],
    )
    assert audit_construct_symmetry(slope_pair, cat)["symmetry_pct"] == 100.0

    beam_rotated_pair = _loaded(
        cat,
        [
            _spec(BEAM_Z, (1, 0, 0), 4),
            _spec(BEAM_Z, (-1, 0, 0), mirror_blr(4, "x", "x")),
        ],
    )
    assert audit_construct_symmetry(beam_rotated_pair, cat)["symmetry_pct"] == 100.0


def test_chiral_mirror_guid_and_mirror_blr_classification():
    cat = _catalog()
    src_blr = 1
    expected_blr = mirror_blr(src_blr, "x", "x")
    assert expected_blr != src_blr
    loaded = _loaded(
        cat,
        [
            _spec(CHIRAL_L, (2, 0, 0), src_blr),
            _spec(CHIRAL_R, (-2, 0, 0), expected_blr),
        ],
    )
    assert audit_construct_symmetry(loaded, cat)["symmetry_pct"] == 100.0

    # Wrong mirror replacement GUID -> mismatched_item on both sides.
    wrong_item = _loaded(
        cat,
        [
            _spec(CHIRAL_L, (2, 0, 0), src_blr),
            _spec(METAL, (-2, 0, 0), expected_blr),
        ],
    )
    res_item = audit_construct_symmetry(wrong_item, cat)
    assert res_item["counts_by_status"]["mismatched_item"] == 2

    # Same item, wrong mirrored rotation -> mismatched_rotation.
    wrong_rot = _loaded(
        cat,
        [
            _spec(CHIRAL_L, (2, 0, 0), src_blr),
            _spec(CHIRAL_L, (-2, 0, 0), 0),
        ],
    )
    res_rot = audit_construct_symmetry(wrong_rot, cat)
    assert res_rot["counts_by_status"]["mismatched_item"] == 2  # L expects R, not L


def test_mismatched_rotation_and_color_check():
    cat = _catalog()
    # Unit cubes have identical footprint under rotations; wrong BLR is detected.
    wrong_rot = _loaded(
        cat,
        [_spec(METAL, (2, 0, 0), 0), _spec(METAL, (-2, 0, 0), 1)],
    )
    res_rot = audit_construct_symmetry(wrong_rot, cat)
    assert res_rot["asymmetric_blocks"] == 2
    assert res_rot["counts_by_status"]["mismatched_rotation"] == 2

    colored = _loaded(
        cat,
        [_spec(METAL, (2, 0, 0), 0, 3), _spec(METAL, (-2, 0, 0), 0, 4)],
    )
    no_color_check = audit_construct_symmetry(colored, cat, check_color=False)
    assert no_color_check["symmetry_pct"] == 100.0
    with_color = audit_construct_symmetry(colored, cat, check_color=True)
    assert with_color["counts_by_status"]["mismatched_color"] == 2
    assert with_color["symmetry_pct"] == 0.0


def test_straddling_blocks_symmetric_and_asymmetric():
    cat = _catalog()
    # 3-voxel symmetric beam centered on plane 0.
    centered = _loaded(cat, [_spec(BEAM_X, (0, 0, 0))])
    # BEAM_X spans 0..2, not centered. Center by item with sn/sp? Use plane 1.
    centered = _loaded(cat, [_spec(BEAM_X, (0, 0, 0))])
    res_plane1 = audit_construct_symmetry(centered, cat, plane_x=1.0)
    assert res_plane1["counts_by_status"]["symmetric"] == 1
    assert res_plane1["symmetry_pct"] == 100.0

    res_plane0 = audit_construct_symmetry(centered, cat, plane_x=0.0)
    assert res_plane0["counts_by_status"]["straddling_asymmetric"] == 1
    assert res_plane0["findings"][0]["status"] == "straddling_asymmetric"

    # Single cube exactly on the plane maps onto itself cleanly.
    on_plane = _loaded(cat, [_spec(METAL, (0, 0, 0))])
    assert audit_construct_symmetry(on_plane, cat, plane_x=0.0)["symmetry_pct"] == 100.0
    assert audit_construct_symmetry(on_plane, cat, plane_x=0.5)["asymmetric_blocks"] == 1


def test_region_filter_and_decorations_optional():
    cat = _catalog()
    specs = [
        _spec(METAL, (2, 0, 0)),
        _spec(METAL, (-2, 0, 0)),
        _spec(METAL, (6, 0, 0)),
        _spec(DECO, (2, 1, 0)),
    ]
    loaded = _loaded(cat, specs)
    full = audit_construct_symmetry(loaded, cat)
    assert full["audited_blocks"] == 3  # decoration skipped
    assert full["symmetric_blocks"] == 2
    assert full["asymmetric_blocks"] == 1

    region = {"min_pos": [2, -1, -1], "max_pos": [-2, 1, 1]}
    scoped = audit_construct_symmetry(loaded, cat, region=region)
    assert scoped["audited_blocks"] == 2
    assert scoped["symmetry_pct"] == 100.0

    with_deco = audit_construct_symmetry(loaded, cat, include_decorations=True)
    assert with_deco["audited_blocks"] == 4
    assert with_deco["symmetric_blocks"] == 2

    # Decoration paired with its mirror is symmetric when included.
    deco_pair = _loaded(cat, [_spec(DECO, (2, 1, 0)), _spec(DECO, (-2, 1, 0))])
    assert audit_construct_symmetry(deco_pair, cat)["audited_blocks"] == 0
    assert audit_construct_symmetry(deco_pair, cat, include_decorations=True)["symmetry_pct"] == 100.0


def test_findings_cap_truncation():
    cat = _catalog()
    specs = [_spec(METAL, (i + 1, 0, 0)) for i in range(MAX_FINDINGS + 7)]
    loaded = _loaded(cat, specs)
    res = audit_construct_symmetry(loaded, cat)
    assert res["total_findings"] == MAX_FINDINGS + 7
    assert len(res["findings"]) == MAX_FINDINGS
    assert res["truncated"] is True
    assert res["asymmetric_blocks"] == MAX_FINDINGS + 7


def test_plan_mirror_sync_end_to_end_and_unchanged():
    cat = _catalog()
    src_blr = 1
    specs = [
        _spec(METAL, (2, 0, 0), 0, 5),
        _spec(BEAM_X, (1, 2, 0), 0, 0),
        _spec(CHIRAL_L, (3, 0, 0), src_blr, 2),
        # Existing stale destination blocks to delete/replace.
        _spec(METAL, (-2, 0, 0), 0, 1),
        _spec(METAL, (-5, 0, 0)),
        # Pre-existing correct counterpart kept unchanged.
        _spec(METAL, (-8, 0, 0)),
    ]
    # Source side has a block at (8,0,0) so (-8,0,0) is already correct.
    specs.append(_spec(METAL, (8, 0, 0)))
    # Asymmetric straddling beam left untouched.
    specs.append(_spec(BEAM_X, (0, 4, 0), 0, 0))
    loaded = _loaded(cat, specs)
    plan = plan_mirror_sync(loaded, cat, source_side="positive")
    assert plan["skipped_straddling"] == 1
    assert plan["unchanged_blocks"] == 1
    assert plan["blocks_to_place"] == 3  # 4 mirrored sources - 1 already-correct counterpart
    assert plan["blocks_to_delete"] >= 2
    assert plan["ops"]
    assert all(op["construct_index"] == 0 for op in plan["ops"])
    assert all(op["type"] in ("delete_blocks", "place_blocks") for op in plan["ops"])
    # Straddling block is never in delete ops.
    deleted: list[int] = []
    for op in plan["ops"]:
        if op["type"] == "delete_blocks":
            deleted.extend(op["block_indices"])
    assert deleted == sorted(set(deleted))
    assert len(deleted) == plan["blocks_to_delete"]

    ws = BlueprintWorkspace.from_loaded(loaded, cat)
    for op in plan["ops"]:
        ws.apply_operation(op)
    loaded_after = ws.current_loaded
    res_after = audit_construct_symmetry(loaded_after, cat)
    # The standalone asymmetric straddling beam remains asymmetric by design.
    assert res_after["counts_by_status"]["straddling_asymmetric"] == 1
    assert res_after["symmetric_blocks"] == res_after["audited_blocks"] - 1

    # Remove the straddling blocker from a clean craft -> re-audit is exactly 100%.
    clean_specs = [s for s in specs if s[1] != (0, 4, 0)]
    clean = _loaded(cat, clean_specs)
    clean_plan = plan_mirror_sync(clean, cat, source_side="positive")
    ws2 = BlueprintWorkspace.from_loaded(clean, cat)
    for op in clean_plan["ops"]:
        ws2.apply_operation(op)
    after = audit_construct_symmetry(ws2.current_loaded, cat)
    assert after["symmetry_pct"] == 100.0
    assert after["asymmetric_blocks"] == 0

    # Re-planning after sync is a no-op and reports all dest blocks unchanged.
    replan = plan_mirror_sync(ws2.current_loaded, cat, source_side="positive")
    assert replan["blocks_to_delete"] == 0
    assert replan["blocks_to_place"] == 0
    assert replan["unchanged_blocks"] == 4
    assert replan["ops"] == []


def test_plan_mirror_sync_negative_side_and_include_color():
    cat = _catalog()
    loaded = _loaded(
        cat,
        [
            _spec(METAL, (-2, 0, 0), 0, 6),
            _spec(METAL, (2, 2, 0), 0, 2),  # orphan on destination side
        ],
    )
    plan = plan_mirror_sync(loaded, cat, source_side="negative", include_color=True)
    assert plan["blocks_to_delete"] == 1
    assert plan["blocks_to_place"] == 1
    place_op = [op for op in plan["ops"] if op["type"] == "place_blocks"][0]
    assert place_op["blocks"][0]["color_index"] == 6
    ws = BlueprintWorkspace.from_loaded(loaded, cat)
    for op in plan["ops"]:
        ws.apply_operation(op)
    after = audit_construct_symmetry(ws.current_loaded, cat, check_color=True)
    assert after["symmetry_pct"] == 100.0

    plan_no_color = plan_mirror_sync(loaded, cat, source_side="negative", include_color=False)
    place_op2 = [op for op in plan_no_color["ops"] if op["type"] == "place_blocks"][0]
    assert place_op2["blocks"][0]["color_index"] == 0


def test_plan_op_chunking_boundary(monkeypatch):
    # Exercise chunking logic deterministically by lowering the cap.
    import ftd_cad.symmetry as sym

    cat = _catalog()
    specs = [_spec(METAL, (i + 1, 0, 0)) for i in range(5)]
    loaded = _loaded(cat, specs)
    monkeypatch.setattr(sym, "MAX_OPS_BLOCKS_PER_OP", 2)
    plan = plan_mirror_sync(loaded, cat)
    place_ops = [op for op in plan["ops"] if op["type"] == "place_blocks"]
    assert len(place_ops) == 3
    assert [len(op["blocks"]) for op in place_ops] == [2, 2, 1]
    assert all(len(op["blocks"]) <= 2 for op in place_ops)


def test_plan_block_data_warning_count_and_unavailable_note():
    cat = _catalog()
    raw = _make_raw(
        cat,
        [
            _spec(METAL, (2, 0, 0), 0, 3),  # source block with BlockData -> mirrored
            _spec(METAL, (-2, 0, 0), 0, 1),  # stale destination block -> deleted
            _spec(METAL, (-6, 0, 0), 0, 0),  # orphan with BlockData -> deleted
        ],
        block_data_indices=[0, 2],
    )
    loaded = parse_blueprint_data(raw, cat, keep_raw=True)
    plan = plan_mirror_sync(loaded, cat, raw_blueprint=raw)
    assert plan["block_data_checked"] is True
    # Source block 0 (mirrored placement) and deleted orphan index 2 both carry BlockData.
    assert plan["block_data_warning_count"] == 2
    assert isinstance(plan["block_data_note"], str) and plan["block_data_note"]

    loaded_no_raw = parse_blueprint_data(raw, cat, keep_raw=False)
    plan_missing = plan_mirror_sync(loaded_no_raw, cat, raw_blueprint=None)
    assert plan_missing["block_data_checked"] is False
    assert plan_missing["block_data_warning_count"] == 0
    assert isinstance(plan_missing["block_data_note"], str)
    assert plan_missing["block_data_note"]


def test_plan_mirror_sync_respects_region_and_subconstructs():
    cat = _catalog()
    specs = [
        _spec(METAL, (2, 0, 0)),
        _spec(METAL, (10, 0, 0)),
        _spec(METAL, (-10, 0, 0)),
    ]
    child_specs = [_spec(METAL, (4, 0, 0))]
    loaded = _loaded(cat, specs, child_specs=child_specs)
    assert len(loaded.construct_blocks) == 2
    plan = plan_mirror_sync(
        loaded,
        cat,
        construct_index=0,
        region={"min_pos": [1, -2, -2], "max_pos": [3, 2, 2]},
    )
    assert plan["blocks_to_place"] == 1
    assert all(op["construct_index"] == 0 for op in plan["ops"])
    place_op = [op for op in plan["ops"] if op["type"] == "place_blocks"][0]
    assert place_op["blocks"][0]["position"] == [-2, 0, 0]

    # Construct 1 is independent and auditable on its own.
    child_audit = audit_construct_symmetry(loaded, cat, construct_index=1)
    assert child_audit["construct_index"] == 1
    assert child_audit["audited_blocks"] == 1


def test_error_cases():
    cat = _catalog()
    loaded = _loaded(cat, [_spec(METAL, (1, 0, 0))])

    for bad_plane in (float("nan"), float("inf"), float("-inf"), 0.3, -0.25, True, "abc"):
        with pytest.raises(SymmetryError):
            audit_construct_symmetry(loaded, cat, plane_x=bad_plane)

    for bad_ci in (-1, 5, True, 1.5, "0"):
        with pytest.raises(SymmetryError):
            audit_construct_symmetry(loaded, cat, construct_index=bad_ci)

    with pytest.raises(SymmetryError):
        plan_mirror_sync(loaded, cat, source_side="up")
    with pytest.raises(SymmetryError):
        plan_mirror_sync(loaded, cat, source_side=123)

    with pytest.raises(SymmetryError):
        audit_construct_symmetry(loaded, cat, region={"min_pos": [0, 0, 0]})
    with pytest.raises(SymmetryError):
        audit_construct_symmetry(
            loaded, cat, region={"min_pos": [0, 0, 0], "max_pos": [1.5, 1, 1]}
        )
    with pytest.raises(SymmetryError):
        audit_construct_symmetry(loaded, cat, region=[0, 0, 0])

    with pytest.raises(SymmetryError):
        audit_construct_symmetry(loaded, cat, check_color="yes")
    with pytest.raises(SymmetryError):
        plan_mirror_sync(loaded, cat, include_color=1)


def _api_env(tmp_path: Path, raw: dict[str, Any], catalog: Catalog) -> tuple[TestClient, dict[str, Any], Path]:
    bp_dir = tmp_path / "bps"
    bp_dir.mkdir(parents=True)
    bp_path = bp_dir / "symmetry.blueprint"
    bp_path.write_bytes(json.dumps(raw).encode("utf-8"))
    settings = Settings(
        game_dir=tmp_path / "game",
        blueprint_dirs=(bp_dir,),
        catalog_cache_path=tmp_path / "catalog.json",
        frontend_dist_dir=tmp_path / "nonexistent_dist",
    )
    app = create_app(settings=settings, catalog=catalog)
    return TestClient(app), raw, bp_path


def test_rest_endpoints_audit_plan_apply_and_errors(tmp_path: Path):
    cat = _catalog()
    raw = _make_raw(
        cat,
        [
            _spec(METAL, (2, 0, 0), 0, 3),
            _spec(CHIRAL_L, (3, 1, 0), 1, 0),
            _spec(METAL, (-2, 0, 0), 0, 3),
            _spec(METAL, (-4, 4, 0), 0, 0),
        ],
    )
    client, _, bp_path = _api_env(tmp_path, raw, cat)

    loaded = client.post("/api/blueprints/load", json={"path": str(bp_path), "include_instances": False})
    assert loaded.status_code == 200, loaded.text
    bp_id = loaded.json()["blueprint_id"]

    audit = client.post(f"/api/blueprints/{bp_id}/symmetry/audit", json={})
    assert audit.status_code == 200, audit.text
    body = audit.json()
    assert body["audited_blocks"] == 4
    assert body["symmetric_blocks"] == 2
    assert body["symmetry_pct"] == 50.0
    assert "sync_plan" not in body

    with_plan = client.post(
        f"/api/blueprints/{bp_id}/symmetry/audit",
        json={"generate_sync_plan": True, "source_side": "positive", "plane_x": 0.0},
    )
    assert with_plan.status_code == 200, with_plan.text
    plan = with_plan.json()["sync_plan"]
    assert plan["blocks_to_place"] == 1  # chiral source mirrored; metal pair already symmetric
    assert plan["blocks_to_delete"] == 1
    assert plan["ops"]

    # Region + check_color + decorations parameters accepted.
    scoped = client.post(
        f"/api/blueprints/{bp_id}/symmetry/audit",
        json={
            "region": {"min_pos": [-3, -2, -2], "max_pos": [3, 2, 2]},
            "check_color": True,
            "include_decorations": False,
        },
    )
    assert scoped.status_code == 200
    assert scoped.json()["audited_blocks"] == 3

    assert client.post("/api/blueprints/nope/symmetry/audit", json={}).status_code == 404
    assert (
        client.post(f"/api/blueprints/{bp_id}/symmetry/audit", json={"plane_x": 0.3}).status_code
        == 400
    )
    assert (
        client.post(f"/api/blueprints/{bp_id}/symmetry/audit", json={"construct_index": -1}).status_code
        == 400
    )
    assert (
        client.post(
            f"/api/blueprints/{bp_id}/symmetry/audit",
            json={"generate_sync_plan": True, "source_side": "up"},
        ).status_code
        == 400
    )
    nan_resp = client.post(
        f"/api/blueprints/{bp_id}/symmetry/audit",
        content='{"plane_x": NaN}',
        headers={"content-type": "application/json"},
    )
    assert nan_resp.status_code == 400
    assert (
        client.post(
            f"/api/blueprints/{bp_id}/symmetry/audit",
            json={"region": {"min_pos": [0, 0, 0]}},
        ).status_code
        == 400
    )

    # Editor workspace endpoint: audit, get plan, apply via /ops, re-audit 100%.
    opened = client.post(
        "/api/editor/open",
        json={"path": str(bp_path), "include_instances": False},
    )
    assert opened.status_code == 200, opened.text
    ws_id = opened.json()["workspace_id"]
    editor_audit = client.post(f"/api/editor/{ws_id}/symmetry/audit", json={})
    assert editor_audit.status_code == 200
    assert editor_audit.json()["audited_blocks"] == 4
    editor_plan_resp = client.post(
        f"/api/editor/{ws_id}/symmetry/audit",
        json={"generate_sync_plan": True, "source_side": "positive"},
    )
    assert editor_plan_resp.status_code == 200
    editor_plan = editor_plan_resp.json()["sync_plan"]
    for op in editor_plan["ops"]:
        op_resp = client.post(
            f"/api/editor/{ws_id}/ops",
            json={"op": op, "include_instances": False},
        )
        assert op_resp.status_code == 200, op_resp.text
    after = client.post(f"/api/editor/{ws_id}/symmetry/audit", json={})
    assert after.status_code == 200
    assert after.json()["symmetry_pct"] == 100.0

    assert client.post("/api/editor/missing/symmetry/audit", json={}).status_code == 404
    inf_resp = client.post(
        f"/api/editor/{ws_id}/symmetry/audit",
        content='{"plane_x": Infinity}',
        headers={"content-type": "application/json"},
    )
    assert inf_resp.status_code == 400
    assert (
        client.post(f"/api/editor/{ws_id}/symmetry/audit", json={"source_side": "sideways"}).status_code
        == 400
    )


def test_real_catalog_smoke(tmp_path: Path):
    if not DEFAULT_GAME_DIR.exists():
        pytest.skip("Local FtD Steam install not present")
    try:
        cat = Catalog.build(game_dir=DEFAULT_GAME_DIR, cache_path=tmp_path / "catalog.json")
    except Exception as exc:  # pragma: no cover - environment dependent
        pytest.skip(f"Local FtD catalog unavailable: {exc}")

    discovered = discover_blueprint_files(Settings.from_env().blueprint_dirs)
    if not discovered:
        pytest.skip("No local blueprints available for real-catalog smoke test")
    smallest = min(discovered, key=lambda entry: entry["size_bytes"])
    try:
        from ftd_cad.blueprint import parse_blueprint_file

        loaded = parse_blueprint_file(smallest["path"], cat)
    except Exception as exc:  # pragma: no cover - environment dependent
        pytest.skip(f"Could not parse local sample blueprint: {exc}")
    if not loaded.construct_blocks:
        pytest.skip("Sample blueprint has no constructs")

    res = audit_construct_symmetry(loaded, cat, construct_index=0, plane_x=0.0)
    assert 0.0 <= res["symmetry_pct"] <= 100.0
    assert res["audited_blocks"] == res["symmetric_blocks"] + res["asymmetric_blocks"]
    assert len(res["findings"]) <= MAX_FINDINGS
    assert res["truncated"] is (res["total_findings"] > len(res["findings"]))
    assert sum(res["counts_by_status"].values()) == res["audited_blocks"]
    # JSON serializable / finite.
    encoded = json.dumps(res)
    assert "NaN" not in encoded
    assert math.isfinite(res["symmetry_pct"])


def test_sparse_workspace_after_deletion_syncs_exact_slots(tmp_path: Path):
    """After deleting slot 0, editor mirror-sync must emit live sparse slot indices."""
    cat = _catalog()
    raw = _make_raw(
        cat,
        [
            _spec(METAL, (1, 0, 0), 0, 0),   # slot 0 (will be deleted -> None hole)
            _spec(METAL, (2, 0, 0), 0, 0),   # slot 1 (source block on +X)
            _spec(METAL, (-1, 0, 0), 0, 2),  # slot 2 (stale block on -X to delete)
        ],
    )
    client, _, bp_path = _api_env(tmp_path, raw, cat)
    opened = client.post("/api/editor/open", json={"path": str(bp_path), "include_instances": False})
    assert opened.status_code == 200
    ws_id = opened.json()["workspace_id"]

    # Create a sparse None hole at slot 0.
    d_resp = client.post(
        f"/api/editor/{ws_id}/ops",
        json={"op": {"type": "delete_blocks", "construct_index": 0, "block_indices": [0]}, "include_instances": False},
    )
    assert d_resp.status_code == 200

    audit = client.post(
        f"/api/editor/{ws_id}/symmetry/audit",
        json={"plane_x": 0.0, "generate_sync_plan": True, "source_side": "positive"},
    )
    assert audit.status_code == 200, audit.text
    plan = audit.json()["sync_plan"]
    # Slot 2 (not compact index 1!) must be deleted so slot 1 at (2,0,0) survives.
    delete_ops = [op for op in plan["ops"] if op["type"] == "delete_blocks"]
    assert delete_ops and delete_ops[0]["block_indices"] == [2]

    for op in plan["ops"]:
        r = client.post(f"/api/editor/{ws_id}/ops", json={"op": op, "include_instances": False})
        assert r.status_code == 200, r.text

    after = client.post(f"/api/editor/{ws_id}/symmetry/audit", json={"plane_x": 0.0})
    assert after.status_code == 200
    assert after.json()["audited_blocks"] == 2
    assert after.json()["symmetry_pct"] == 100.0


def test_centered_chiral_or_rotated_straddling_block_is_straddling_asymmetric():
    cat = _catalog()
    chiral_center = _loaded(cat, [_spec(CHIRAL_L, (0, 0, 0), 0)])
    res_c = audit_construct_symmetry(chiral_center, cat, plane_x=0.0)
    assert res_c["counts_by_status"]["straddling_asymmetric"] == 1
    assert res_c["findings"][0]["status"] == "straddling_asymmetric"

    rot_center = _loaded(cat, [_spec(SLOPE, (0, 0, 0), 1)])
    res_r = audit_construct_symmetry(rot_center, cat, plane_x=0.0)
    assert res_r["counts_by_status"]["straddling_asymmetric"] == 1
    assert res_r["findings"][0]["status"] == "straddling_asymmetric"

