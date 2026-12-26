"""Tier 2 Blueprint Diff Engine and API tests (synthetic fixtures + dynamic real smoke)."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ftd_cad.api import create_app
from ftd_cad.blueprint import parse_blueprint_data, parse_blueprint_file
from ftd_cad.catalog import load_or_build_catalog
from ftd_cad.config import Settings, discover_blueprint_files
from ftd_cad.diff import (
    DIFF_COLORS,
    STATUS_ADDED,
    STATUS_MODIFIED,
    STATUS_REMOVED,
    STATUS_UNCHANGED,
    diff_blueprints,
)

WOOD_GUID = "aaaaaaaa-1111-4111-8111-111111111111"
METAL_GUID = "bbbbbbbb-2222-4222-8222-222222222222"
HEAVY_GUID = "cccccccc-3333-4333-8333-333333333333"
AI_GUID = "dddddddd-4444-4444-8444-444444444444"
TURRET_GUID = "eeeeeeee-5555-4555-8555-555555555555"


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _make_item(
    guid: str,
    name: str,
    display_name: str,
    category: str,
    cost: float,
    weight: float,
    health: float,
    armour: float,
    lod_color: str,
    *,
    size_pos: tuple[int, int, int] = (0, 0, 0),
    local_center: str = "0,0,0",
    voxels: int = 1,
) -> dict[str, Any]:
    return {
        "ComponentId": {"Guid": guid, "Name": name},
        "DisplayName": f"###Core_Structural.{guid}_displayName#?!{display_name}",
        "InventoryCategoryNameOverride": f"###Core_Structural.cat#?!{category}",
        "Cost": {"Material": cost},
        "Weight": weight,
        "Health": health,
        "ArmourClass": armour,
        "LowLevelOfDetailColor": lod_color,
        "SizeInfo": {
            "SizePos": {"x": size_pos[0], "y": size_pos[1], "z": size_pos[2]},
            "SizeNeg": {"x": 0, "y": 0, "z": 0},
            "VolumeFactor": float(voxels),
            "ArrayPositionsUsed": voxels,
            "LocalCenter": local_center,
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
    }


def _make_blueprint(
    name: str,
    blocks: list[tuple[int, tuple[int, int, int], int, int]],
    *,
    scs: list[dict[str, Any]] | None = None,
    saved_cost: float | None = None,
    contained_cost: float = 0.0,
) -> dict[str, Any]:
    sc_list = scs or []
    total_blocks = len(blocks) + sum(_count_sc_blocks(sc) for sc in sc_list)
    return {
        "FileModelVersion": {"Major": 1, "Minor": 0},
        "Name": name,
        "Version": 1,
        "SavedTotalBlockCount": total_blocks,
        "SavedMaterialCost": saved_cost if saved_cost is not None else 0.0,
        "ContainedMaterialCost": contained_cost,
        "ItemDictionary": {
            "1": WOOD_GUID,
            "2": METAL_GUID,
            "3": HEAVY_GUID,
            "4": AI_GUID,
            "5": TURRET_GUID,
        },
        "Blueprint": {
            "GameVersion": "4.3.4.1",
            "LocalPosition": "0,0,0",
            "LocalRotation": "0,0,0,1",
            "COL": ["0.01,0,0,0", "0.2,0.4,0.8,1"],
            "BLP": [f"{p[0]},{p[1]},{p[2]}" for _, p, _, _ in blocks],
            "BLR": [r for _, _, r, _ in blocks],
            "BlockIds": [bid for bid, _, _, _ in blocks],
            "BCI": [bci for _, _, _, bci in blocks],
            "BlockCount": len(blocks),
            "TotalBlockCount": total_blocks,
            "SCs": sc_list,
        },
    }


def _make_sc(
    name: str,
    item_num: int,
    persistent_index: int,
    local_pos: str,
    blocks: list[tuple[int, tuple[int, int, int], int, int]],
    *,
    local_rot: str = "0,0,0,1",
    scs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    sc_list = scs or []
    return {
        "blueprintName": name,
        "ItemNumber": item_num,
        "PersistentSubObjectIndex": persistent_index,
        "LocalPosition": local_pos,
        "LocalRotation": local_rot,
        "COL": None,
        "BLP": [f"{p[0]},{p[1]},{p[2]}" for _, p, _, _ in blocks],
        "BLR": [r for _, _, r, _ in blocks],
        "BlockIds": [bid for bid, _, _, _ in blocks],
        "BCI": [bci for _, _, _, bci in blocks],
        "BlockCount": len(blocks),
        "TotalBlockCount": len(blocks) + sum(_count_sc_blocks(c) for c in sc_list),
        "SCs": sc_list,
    }


def _count_sc_blocks(sc: dict[str, Any]) -> int:
    return len(sc.get("BlockIds") or []) + sum(_count_sc_blocks(c) for c in (sc.get("SCs") or []))


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    game_dir = tmp_path / "game"
    mod_dir = game_dir / "From_The_Depths_Data" / "StreamingAssets" / "Mods" / "Core_Structural"

    _write_json(
        mod_dir / "Items" / "Wood_1.item",
        _make_item(WOOD_GUID, "Wood", "Wood Block", "Wood", 1.0, 0.1, 180.0, 8.0, "0.6,0.4,0.2,1"),
    )
    _write_json(
        mod_dir / "Items" / "Metal_2.item",
        _make_item(METAL_GUID, "Metal", "Metal Block", "Metal", 5.0, 0.4, 350.0, 40.0, "0.2,0.25,0.25,1"),
    )
    _write_json(
        mod_dir / "Items" / "Heavy_3.item",
        _make_item(HEAVY_GUID, "Heavy Armour", "Heavy Armour Block", "Heavy Armour", 25.0, 1.6, 1650.0, 48.0, "0.1,0.1,0.12,1"),
    )
    _write_json(
        mod_dir / "Items" / "AI_4.item",
        _make_item(AI_GUID, "AI Mainframe", "AI Mainframe", "AI", 50.0, 0.8, 300.0, 20.0, "0.2,0.7,0.9,1"),
    )
    _write_json(
        mod_dir / "Items" / "Turret_5.item",
        _make_item(TURRET_GUID, "Two Axis Turret", "Two Axis Turret", "Weapons", 100.0, 1.0, 600.0, 25.0, "0.4,0.4,0.4,1"),
    )

    bp_dir = tmp_path / "blueprints"
    bp_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("FTD_GAME_DIR", str(game_dir))
    monkeypatch.setenv("FTD_BLUEPRINT_DIRS", str(bp_dir))
    monkeypatch.setenv("FTD_CATALOG_CACHE", str(tmp_path / "cache" / "catalog.json"))
    app = create_app()
    with TestClient(app) as client:
        yield client, bp_dir, tmp_path, app.state.ftd_cad.get_catalog()


def _assert_diff_invariants(scene: dict[str, Any]) -> None:
    inst = scene["instances"]
    summary = scene["summary"]
    count = inst["count"]
    assert count == (
        summary["added_blocks"]
        + summary["removed_blocks"]
        + summary["modified_blocks"]
        + summary["unchanged_blocks"]
    )
    assert len(inst["centers"]) == count * 3
    assert len(inst["anchors"]) == count * 3
    assert len(inst["extents"]) == count * 3
    assert len(inst["quaternions"]) == count * 4
    assert len(inst["paint_colors"]) == count * 3
    assert len(inst["lod_colors"]) == count * 3
    assert len(inst["category_colors"]) == count * 3
    assert len(inst["armour_colors"]) == count * 3
    assert len(inst["diff_colors"]) == count * 3
    assert len(inst["diff_statuses"]) == count
    assert len(inst["mesh_indices"]) == count
    assert len(inst["construct_indices"]) == count
    assert inst["block_indices"] == list(range(count))
    assert inst["mesh_palette"][0] is None

    for arr_name in (
        "centers",
        "anchors",
        "extents",
        "quaternions",
        "paint_colors",
        "lod_colors",
        "category_colors",
        "armour_colors",
        "diff_colors",
    ):
        assert all(math.isfinite(v) for v in inst[arr_name]), f"Non-finite value in {arr_name}"

    assert all(math.isfinite(v) for v in summary["bounds_min"])
    assert all(math.isfinite(v) for v in summary["bounds_max"])
    assert all(math.isfinite(v) for v in summary["center_of_mass_delta"])
    assert math.isfinite(summary["center_of_mass_shift_m"])


def test_identical_blueprints_zero_deltas(env):
    client, bp_dir, _, _ = env
    bp = _make_blueprint(
        "Same Ship",
        [
            (2, (0, 0, 0), 0, 0),
            (2, (0, 0, 1), 0, 0),
            (4, (0, 1, 0), 0, 0),
        ],
        saved_cost=60.0,
        contained_cost=5.0,
    )
    p = bp_dir / "same.blueprint"
    _write_json(p, bp)

    resp = client.post("/api/diff", json={"base_path": str(p), "target_path": str(p)})
    assert resp.status_code == 200, resp.text
    scene = resp.json()
    _assert_diff_invariants(scene)

    assert scene["alignment"] == {
        "enabled": True,
        "applied_offset": [0, 0, 0],
        "match_count_unaligned": 3,
        "match_count_aligned": 3,
    }
    s = scene["summary"]
    assert s["added_blocks"] == 0
    assert s["removed_blocks"] == 0
    assert s["modified_blocks"] == 0
    assert s["unchanged_blocks"] == 3
    assert s["calculated_cost_delta"] == 0.0
    assert s["saved_cost_delta"] == 0.0
    assert s["contained_cost_delta"] == 0.0
    assert s["weight_delta"] == 0.0
    assert s["volume_voxels_delta"] == 0
    assert s["center_of_mass_shift_m"] == 0.0
    assert s["category_deltas"] == []
    assert s["material_deltas"] == []
    assert s["item_deltas"] == []
    assert all(st == STATUS_UNCHANGED for st in scene["instances"]["diff_statuses"])


def test_added_removed_material_and_rotation_changes(env):
    client, bp_dir, _, _ = env
    bp_a = _make_blueprint(
        "Hull V1",
        [
            (2, (0, 0, 0), 0, 0),  # unchanged (paint-only change stays unchanged)
            (1, (1, 0, 0), 0, 0),  # material changed: wood -> heavy
            (2, (2, 0, 0), 0, 0),  # rotation changed: blr 0 -> 1
            (1, (3, 0, 0), 0, 0),  # removed
        ],
        saved_cost=12.0,
        contained_cost=1.0,
    )
    bp_b = _make_blueprint(
        "Hull V2",
        [
            (2, (0, 0, 0), 0, 1),  # unchanged (different BCI only)
            (3, (1, 0, 0), 0, 0),  # material changed
            (2, (2, 0, 0), 1, 0),  # rotation changed
            (3, (4, 0, 0), 0, 0),  # added
        ],
        saved_cost=60.0,
        contained_cost=4.0,
    )
    pa = bp_dir / "v1.blueprint"
    pb = bp_dir / "v2.blueprint"
    _write_json(pa, bp_a)
    _write_json(pb, bp_b)

    resp = client.post("/api/diff", json={"base_path": str(pa), "target_path": str(pb)})
    assert resp.status_code == 200, resp.text
    scene = resp.json()
    _assert_diff_invariants(scene)

    s = scene["summary"]
    assert s["unchanged_blocks"] == 1
    assert s["modified_blocks"] == 2
    assert s["added_blocks"] == 1
    assert s["removed_blocks"] == 1
    assert s["calculated_cost_a"] == pytest.approx(12.0)
    assert s["calculated_cost_b"] == pytest.approx(60.0)
    assert s["calculated_cost_delta"] == pytest.approx(48.0)
    assert s["saved_cost_delta"] == pytest.approx(48.0)
    assert s["contained_cost_delta"] == pytest.approx(3.0)
    assert s["center_of_mass_shift_m"] > 0.0
    assert len(s["category_deltas"]) > 0
    assert len(s["material_deltas"]) > 0
    assert len(s["item_deltas"]) > 0

    diff_id = scene["diff_id"]
    statuses = scene["instances"]["diff_statuses"]
    diff_colors = scene["instances"]["diff_colors"]

    by_pos: dict[tuple[int, int, int], dict[str, Any]] = {}
    for idx in range(scene["instances"]["count"]):
        st = statuses[idx]
        expected_rgb = DIFF_COLORS[st]
        assert diff_colors[idx * 3 : idx * 3 + 3] == pytest.approx(list(expected_rgb))
        d_resp = client.get(f"/api/diff/{diff_id}/block/{idx}")
        assert d_resp.status_code == 200, d_resp.text
        detail = d_resp.json()
        by_pos[tuple(detail["aligned_position"])] = detail

    assert by_pos[(0, 0, 0)]["status"] == "unchanged"
    assert by_pos[(0, 0, 0)]["change_reasons"] == []
    assert by_pos[(0, 0, 0)]["base_block"] is not None
    assert by_pos[(0, 0, 0)]["target_block"] is not None

    assert by_pos[(1, 0, 0)]["status"] == "modified"
    assert by_pos[(1, 0, 0)]["change_reasons"] == ["material_or_block_changed"]
    assert by_pos[(1, 0, 0)]["base_block"]["guid"] == WOOD_GUID
    assert by_pos[(1, 0, 0)]["target_block"]["guid"] == HEAVY_GUID

    assert by_pos[(2, 0, 0)]["status"] == "modified"
    assert by_pos[(2, 0, 0)]["change_reasons"] == ["rotation_changed"]
    assert by_pos[(2, 0, 0)]["base_block"]["rotation_index"] == 0
    assert by_pos[(2, 0, 0)]["target_block"]["rotation_index"] == 1

    assert by_pos[(3, 0, 0)]["status"] == "removed"
    assert by_pos[(3, 0, 0)]["change_reasons"] == ["removed_from_base"]
    assert by_pos[(3, 0, 0)]["base_block"] is not None
    assert by_pos[(3, 0, 0)]["target_block"] is None

    assert by_pos[(4, 0, 0)]["status"] == "added"
    assert by_pos[(4, 0, 0)]["change_reasons"] == ["added_in_target"]
    assert by_pos[(4, 0, 0)]["base_block"] is None
    assert by_pos[(4, 0, 0)]["target_block"] is not None


def test_origin_shift_alignment(env):
    client, bp_dir, _, _ = env
    base_blocks = [
        (2, (0, 0, z), 0, 0) for z in range(10)
    ] + [
        (4, (0, 1, 2), 0, 0),  # rare anchor
    ]
    shifted_blocks = [(bid, (x, y, z + 4), r, c) for bid, (x, y, z), r, c in base_blocks]
    # Add one stern block to target to test rare anchor robustness
    shifted_blocks.append((3, (0, 0, 20), 0, 0))

    pa = bp_dir / "orig_a.blueprint"
    pb = bp_dir / "orig_b.blueprint"
    _write_json(pa, _make_blueprint("Orig A", base_blocks))
    _write_json(pb, _make_blueprint("Orig B", shifted_blocks))

    aligned = client.post("/api/diff", json={"base_path": str(pa), "target_path": str(pb), "align_origin": True})
    assert aligned.status_code == 200
    a_scene = aligned.json()
    _assert_diff_invariants(a_scene)
    assert a_scene["alignment"]["enabled"] is True
    assert a_scene["alignment"]["applied_offset"] == [0, 0, 4]
    assert a_scene["alignment"]["match_count_aligned"] == len(base_blocks)
    assert a_scene["summary"]["removed_blocks"] == 0
    assert a_scene["summary"]["added_blocks"] == 1
    assert a_scene["summary"]["unchanged_blocks"] == len(base_blocks)

    unaligned = client.post("/api/diff", json={"base_path": str(pa), "target_path": str(pb), "align_origin": False})
    assert unaligned.status_code == 200
    u_scene = unaligned.json()
    _assert_diff_invariants(u_scene)
    assert u_scene["alignment"]["enabled"] is False
    assert u_scene["alignment"]["applied_offset"] == [0, 0, 0]
    assert u_scene["summary"]["removed_blocks"] > 0


def test_sub_construct_matching_and_world_alignment(env):
    client, bp_dir, _, _ = env
    # Root hull shifted by +0, +0, +4 in target
    hull_a = [(2, (0, 0, z), 0, 0) for z in range(6)] + [(4, (0, 1, 1), 0, 0)]
    hull_b = [(bid, (x, y, z + 4), r, c) for bid, (x, y, z), r, c in hull_a]

    # Turret 1: matched by persistent_index=7 even though moved +3m along Z relative to aligned hull
    t1_a = _make_sc("Turret Persistent A", 5, 7, "0,2,2", [(2, (0, 0, 0), 0, 0), (1, (0, 1, 0), 0, 0)])
    t1_b = _make_sc("Turret Persistent B", 5, 7, "0,2,9", [(2, (0, 0, 0), 0, 0), (3, (0, 2, 0), 0, 0)])

    # Turret 2: matched by item_guid + close distance (persistent_index=0), moved 1.0m on X
    t2_a = _make_sc("Turret Guid A", 5, 0, "4,2,2", [(2, (0, 0, 0), 0, 0)])
    t2_b = _make_sc("Turret Guid B", 5, 0, "5,2,6", [(2, (0, 0, 0), 0, 0)])

    # Turret 3 (removed): on base only at local 0,2,5 -> aligned world 0,2,9
    t3_a = _make_sc("Turret Removed", 5, 0, "-6,2,5", [(3, (0, 0, 0), 0, 0)])

    # Turret 4 (added): on target only at local 6,2,9
    t4_b = _make_sc("Turret Added", 5, 0, "6,2,9", [(3, (0, 0, 0), 0, 0)])

    pa = bp_dir / "sc_a.blueprint"
    pb = bp_dir / "sc_b.blueprint"
    _write_json(pa, _make_blueprint("SC A", hull_a, scs=[t1_a, t2_a, t3_a]))
    _write_json(pb, _make_blueprint("SC B", hull_b, scs=[t1_b, t2_b, t4_b]))

    resp = client.post("/api/diff", json={"base_path": str(pa), "target_path": str(pb)})
    assert resp.status_code == 200, resp.text
    scene = resp.json()
    _assert_diff_invariants(scene)

    assert scene["alignment"]["applied_offset"] == [0, 0, 4]
    c_diffs = scene["summary"]["construct_diffs"]
    by_name = {(c["name_a"], c["name_b"]): c for c in c_diffs}

    # Verify persistent_index match & mount_shift
    p_match = by_name[("Turret Persistent A", "Turret Persistent B")]
    assert p_match["status"] == "matched"
    assert p_match["mount_shift"] == pytest.approx([0.0, 0.0, 3.0])
    assert p_match["unchanged_blocks"] == 1
    assert p_match["added_blocks"] == 1
    assert p_match["removed_blocks"] == 1

    # Verify item_guid + radius match & mount_shift
    g_match = by_name[("Turret Guid A", "Turret Guid B")]
    assert g_match["status"] == "matched"
    assert g_match["mount_shift"] == pytest.approx([1.0, 0.0, 0.0])
    assert g_match["unchanged_blocks"] == 1

    # Verify removed & added sub-constructs
    rem_c = by_name[("Turret Removed", None)]
    assert rem_c["status"] == "removed"
    assert rem_c["removed_blocks"] == 1

    add_c = by_name[(None, "Turret Added")]
    assert add_c["status"] == "added"
    assert add_c["added_blocks"] == 1

    # Verify removed block on matched shifted turret sits at B's turret world position (0, 3, 9)
    inst = scene["instances"]
    found_shifted_removed = False
    found_removed_turret_shifted = False
    for i in range(inst["count"]):
        if inst["diff_statuses"][i] == STATUS_REMOVED:
            c_idx = inst["construct_indices"][i]
            pos = inst["centers"][i * 3 : i * 3 + 3]
            if c_idx == p_match["diff_construct_index"]:
                assert pos == pytest.approx([0.0, 3.0, 9.0])
                found_shifted_removed = True
            elif c_idx == rem_c["diff_construct_index"]:
                assert pos == pytest.approx([-6.0, 2.0, 9.0])
                found_removed_turret_shifted = True
    assert found_shifted_removed
    assert found_removed_turret_shifted


def test_security_error_guards_upload_and_cache_invalidation(env):
    client, bp_dir, tmp_path, _ = env
    valid_a = bp_dir / "a.blueprint"
    valid_b = bp_dir / "b.blueprint"
    _write_json(valid_a, _make_blueprint("A", [(2, (0, 0, 0), 0, 0)]))
    _write_json(valid_b, _make_blueprint("B", [(2, (0, 0, 0), 0, 0), (3, (1, 0, 0), 0, 0)]))

    outside = tmp_path / "outside.blueprint"
    _write_json(outside, _make_blueprint("Outside", [(2, (0, 0, 0), 0, 0)]))

    # 403 on disallowed base_path or target_path
    assert client.post("/api/diff", json={"base_path": str(outside), "target_path": str(valid_b)}).status_code == 403
    assert client.post("/api/diff", json={"base_path": str(valid_a), "target_path": str(outside)}).status_code == 403

    # 400 on missing or both base/target inputs
    assert client.post("/api/diff", json={"target_path": str(valid_b)}).status_code == 400
    assert client.post("/api/diff", json={"base_path": str(valid_a)}).status_code == 400
    assert (
        client.post(
            "/api/diff",
            json={"base_path": str(valid_a), "base_blueprint_id": "abc", "target_path": str(valid_b)},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/diff",
            json={"base_path": str(valid_a), "target_path": str(valid_b), "target_blueprint_id": "xyz"},
        ).status_code
        == 400
    )

    # 404 on unknown blueprint_id
    assert (
        client.post("/api/diff", json={"base_blueprint_id": "nope1", "target_path": str(valid_b)}).status_code == 404
    )
    assert (
        client.post("/api/diff", json={"base_path": str(valid_a), "target_blueprint_id": "nope2"}).status_code == 404
    )

    # Diff two uploaded blueprints by blueprint_id
    with valid_a.open("rb") as fa:
        id_a = client.post("/api/blueprints/upload", files={"file": ("a.blueprint", fa, "application/json")}).json()[
            "blueprint_id"
        ]
    with valid_b.open("rb") as fb:
        id_b = client.post("/api/blueprints/upload", files={"file": ("b.blueprint", fb, "application/json")}).json()[
            "blueprint_id"
        ]

    diff_resp = client.post("/api/diff", json={"base_blueprint_id": id_a, "target_blueprint_id": id_b})
    assert diff_resp.status_code == 200, diff_resp.text
    diff_id = diff_resp.json()["diff_id"]
    assert diff_resp.json()["summary"]["added_blocks"] == 1

    # 404 on unknown diff_id and out-of-range instance_index
    assert client.get("/api/diff/doesnotexist/block/0").status_code == 404
    assert client.get(f"/api/diff/{diff_id}/block/999").status_code == 404
    assert client.get(f"/api/diff/{diff_id}/block/-1").status_code == 404

    # Rebuilding catalog clears cached diffs
    assert client.post("/api/catalog/rebuild").status_code == 200
    assert client.get(f"/api/diff/{diff_id}/block/0").status_code == 404


def test_duplicate_coords_handled_defensively(env):
    _, _, _, catalog = env
    bp_a = parse_blueprint_data(
        _make_blueprint("Dup A", [(2, (0, 0, 0), 0, 0), (2, (0, 0, 0), 0, 0)]),
        catalog,
    )
    bp_b = parse_blueprint_data(
        _make_blueprint("Dup B", [(2, (0, 0, 0), 0, 0), (3, (0, 0, 0), 0, 0)]),
        catalog,
    )
    loaded = diff_blueprints(bp_a, bp_b, catalog)
    _assert_diff_invariants(loaded.scene)
    s = loaded.scene["summary"]
    assert s["unchanged_blocks"] == 1
    assert s["modified_blocks"] == 1
    assert s["added_blocks"] == 0
    assert s["removed_blocks"] == 0


def test_real_blueprints_diff_smoke():
    settings = Settings.from_env()
    if not settings.game_dir.exists():
        pytest.skip("Local FtD game directory not available")
    files = discover_blueprint_files(settings.blueprint_dirs)
    if len(files) < 2:
        pytest.skip("Fewer than 2 local blueprints available")

    # Pick the two smallest local blueprints dynamically without hardcoding any filenames
    smallest = sorted(files, key=lambda entry: entry["size_bytes"])[:2]
    catalog = load_or_build_catalog(settings, force_rebuild=False)
    bp_a = parse_blueprint_file(smallest[0]["path"], catalog)
    bp_b = parse_blueprint_file(smallest[1]["path"], catalog)

    loaded_diff = diff_blueprints(bp_a, bp_b, catalog, align_origin=True)
    _assert_diff_invariants(loaded_diff.scene)
    # Self-diff on real blueprint should be 100% unchanged
    self_diff = diff_blueprints(bp_a, bp_a, catalog, align_origin=True)
    _assert_diff_invariants(self_diff.scene)
    assert self_diff.scene["summary"]["added_blocks"] == 0
    assert self_diff.scene["summary"]["removed_blocks"] == 0
    assert self_diff.scene["summary"]["modified_blocks"] == 0


def test_origin_shifted_identical_craft_has_zero_com_shift_and_order_independent_dups(env) -> None:
    client, bp_dir, _tmp_path, cat = env
    bp_a_data = _make_blueprint(
        "Shifted A",
        [(1, (0, 0, 0), 0, 0), (2, (0, 0, 1), 0, 0), (3, (0, 0, 2), 0, 0)],
    )
    bp_b_data = _make_blueprint(
        "Shifted B",
        [(1, (0, 0, 10), 0, 0), (2, (0, 0, 11), 0, 0), (3, (0, 0, 12), 0, 0)],
    )
    loaded_a = parse_blueprint_data(bp_a_data, cat, name="Shifted A", blueprint_id="sh_a")
    loaded_b = parse_blueprint_data(bp_b_data, cat, name="Shifted B", blueprint_id="sh_b")

    diff = diff_blueprints(loaded_a, loaded_b, cat, align_origin=True)
    assert diff.scene["alignment"]["applied_offset"] == [0, 0, 10]
    assert diff.scene["summary"]["added_blocks"] == 0
    assert diff.scene["summary"]["removed_blocks"] == 0
    assert diff.scene["summary"]["modified_blocks"] == 0
    assert diff.scene["summary"]["center_of_mass_delta"] == [0.0, 0.0, 0.0]
    assert diff.scene["summary"]["center_of_mass_shift_m"] == 0.0

    # Duplicate-coordinate order-independent matching: [Metal, Heavy] vs [Heavy, Metal] -> 2 unchanged
    dup_a = _make_blueprint("Dup A", [(2, (0, 0, 0), 0, 0), (3, (0, 0, 0), 0, 0)])
    dup_b = _make_blueprint("Dup B", [(3, (0, 0, 0), 0, 0), (2, (0, 0, 0), 0, 0)])
    diff_dup = diff_blueprints(
        parse_blueprint_data(dup_a, cat, name="Dup A", blueprint_id="da"),
        parse_blueprint_data(dup_b, cat, name="Dup B", blueprint_id="db"),
        cat,
        align_origin=True,
    )
    assert diff_dup.scene["summary"]["unchanged_blocks"] == 2
    assert diff_dup.scene["summary"]["modified_blocks"] == 0

    # Malformed non-object JSON file returns 400 on POST /api/diff
    bad_bp = bp_dir / "malformed.blueprint"
    bad_bp.write_text("[1, 2, 3]", encoding="utf-8")
    good_bp = bp_dir / "good.blueprint"
    _write_json(good_bp, bp_a_data)
    res_bad = client.post("/api/diff", json={"base_path": str(bad_bp), "target_path": str(good_bp)})
    assert res_bad.status_code == 400
