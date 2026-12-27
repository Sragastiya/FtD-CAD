"""Real-data verification tests against the local FtD Steam install and blueprints."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ftd_cad.api import create_app
from ftd_cad.blueprint import parse_blueprint_file
from ftd_cad.catalog import Catalog
from ftd_cad.config import DEFAULT_GAME_DIR, Settings, discover_blueprint_files
from ftd_cad.rotations import (
    BLR_MATRICES,
    BLR_QUATERNIONS,
    blr_matrix,
    blr_quaternion,
    combine_transform,
    mat_apply,
    mat_det,
    mat_is_orthogonal,
    quat_mul,
    quat_rotate,
    quat_to_matrix,
)

def _discover_sample_blueprints(max_samples: int = 4) -> list[Path]:
    """Dynamically pick a diverse sample of local blueprints (small, mid, large) without hardcoding names."""
    bp_dirs = Settings.from_env().blueprint_dirs
    discovered = discover_blueprint_files(bp_dirs)
    if not discovered:
        return []
    # Sort by file size ascending and pick evenly spaced samples (smallest to largest)
    by_size = sorted(discovered, key=lambda entry: entry["size_bytes"])
    if len(by_size) <= max_samples:
        return [Path(entry["path"]) for entry in by_size]
    chosen_indices = sorted(
        {
            0,
            len(by_size) // 3,
            (2 * len(by_size)) // 3,
            len(by_size) - 1,
        }
    )[:max_samples]
    return [Path(by_size[idx]["path"]) for idx in chosen_indices]


SAMPLE_BLUEPRINTS = _discover_sample_blueprints(max_samples=4)


@pytest.fixture(scope="module")
def real_catalog(tmp_path_factory: pytest.TempPathFactory) -> Catalog:
    if not DEFAULT_GAME_DIR.exists():
        pytest.skip("Local FtD Steam install not present")
    cache_path = tmp_path_factory.mktemp("ftd_cache") / "catalog.json"
    cat = Catalog.build(game_dir=DEFAULT_GAME_DIR, cache_path=cache_path)
    cat.save_cache(cache_path)
    return cat


def test_catalog_counts_and_cache_roundtrip(real_catalog: Catalog) -> None:
    assert real_catalog.base_item_count == 1083
    assert real_catalog.dup_item_count == 982
    assert len(real_catalog.items) == 2065
    assert real_catalog.mesh_count == 1565

    reloaded = Catalog.load_cache(real_catalog.cache_path)
    assert reloaded.status_dict()["item_count"] == 2065
    assert reloaded.status_dict()["base_item_count"] == 1083
    assert reloaded.status_dict()["dup_item_count"] == 982
    assert reloaded.status_dict()["mesh_count"] == 1565

    # Ensure localization prefixes are completely stripped
    for item in real_catalog.items.values():
        assert "###" not in item.display_name
        assert "#?!" not in item.display_name
        assert len(item.lod_color) == 4
        assert len(item.category_color) == 3
        assert all(0.0 <= c <= 1.0 for c in item.lod_color)
        assert all(0.0 <= c <= 1.0 for c in item.category_color)


def test_size_neg_and_local_center_convention(real_catalog: Catalog) -> None:
    # Alloy Plate 4m uses SizeNeg=(0,0,3), SizePos=(0,0,0), LocalCenter=(0,0,-1.5)
    alloy_plate_4m = next(
        (it for it in real_catalog.items.values() if it.raw_name == "Alloy Plate 4m"), None
    )
    assert alloy_plate_4m is not None
    assert alloy_plate_4m.size_neg == [0, 0, 3]
    assert alloy_plate_4m.size_pos == [0, 0, 0]
    assert alloy_plate_4m.local_center == [0.0, 0.0, -1.5]
    assert alloy_plate_4m.extents == (1.0, 1.0, 4.0)

    # Alloy duct (3x3) extends symmetrically in X and Y
    duct_3x3 = next(
        (it for it in real_catalog.items.values() if it.raw_name == "Alloy duct (3x3)"), None
    )
    assert duct_3x3 is not None
    assert duct_3x3.size_neg == [1, 1, 0]
    assert duct_3x3.size_pos == [1, 1, 0]
    assert duct_3x3.local_center == [0.0, 0.0, 0.0]
    assert duct_3x3.extents == (3.0, 3.0, 1.0)
    assert duct_3x3.voxel_count == 9

    # Metal beam (4m) inherits from Metal Block via ItemDup
    metal_beam_4m = real_catalog.get("a7f5d8de-4882-4111-9d01-436493e5b2d8")
    assert metal_beam_4m is not None
    assert metal_beam_4m.is_dup is True
    assert metal_beam_4m.size_neg == [0, 0, 0]
    assert metal_beam_4m.size_pos == [0, 0, 3]
    assert metal_beam_4m.local_center == [0.0, 0.0, 1.5]
    assert metal_beam_4m.extents == (1.0, 1.0, 4.0)
    assert math.isclose(metal_beam_4m.cost, 20.0, abs_tol=1e-6)
    assert math.isclose(metal_beam_4m.weight, 1.6, abs_tol=1e-6)
    assert math.isclose(metal_beam_4m.health, 1680.0, abs_tol=1e-6)
    assert math.isclose(metal_beam_4m.armour_class, 40.0, abs_tol=1e-6)
    assert metal_beam_4m.material_group == "Metal"
    assert metal_beam_4m.flags["water_tight"] is True
    assert metal_beam_4m.flags["structural_component"] is True


def test_item_dup_multi_factor_scaling(real_catalog: Catalog) -> None:
    mimic = real_catalog.get("61c56906-c2ae-4953-8fef-2e18e5ff7a68")
    mimic_lead = next(
        (it for it in real_catalog.items.values() if it.raw_name == "Mimic Lead"), None
    )
    assert mimic is not None and mimic_lead is not None
    # CostWeightHealthScaling=1.5, CostScaling=1.0, HealthScaling=3.0, WeightScaling=33.33, ArmourScaling=2.5
    assert math.isclose(mimic_lead.cost, mimic.cost * 1.5, rel_tol=1e-5)
    assert math.isclose(mimic_lead.health, mimic.health * 1.5 * 3.0, rel_tol=1e-5)
    assert math.isclose(mimic_lead.weight, mimic.weight * 1.5 * 33.33, rel_tol=1e-5)
    assert math.isclose(mimic_lead.armour_class, mimic.armour_class * 2.5, rel_tol=1e-5)


def test_blr_24_states_form_valid_so3_group() -> None:
    assert len(BLR_MATRICES) == 24
    assert len(BLR_QUATERNIONS) == 24
    assert len(set(BLR_MATRICES)) == 24

    for idx in range(24):
        mat = blr_matrix(idx)
        quat = blr_quaternion(idx)
        assert mat_is_orthogonal(mat)
        assert abs(mat_det(mat) - 1.0) < 1e-9
        # Unit quaternion norm
        norm = math.sqrt(sum(c * c for c in quat))
        assert math.isclose(norm, 1.0, abs_tol=1e-9)
        # Round-trip matrix == quat_to_matrix(quat)
        reconstructed = quat_to_matrix(quat)
        for r in range(3):
            for c in range(3):
                assert math.isclose(mat[r][c], reconstructed[r][c], abs_tol=1e-9)
        # Verify vector rotation agreement on all 3 basis axes
        for axis in ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)):
            mv = mat_apply(mat, axis)
            qv = quat_rotate(quat, axis)
            for k in range(3):
                assert math.isclose(mv[k], qv[k], abs_tol=1e-9)


def test_sub_construct_transform_math() -> None:
    # Yaw +90 deg in Unity left-handed (+Z -> +X)
    yaw_90 = blr_quaternion(1)
    world_pos, world_rot = combine_transform((10.0, 2.0, 5.0), yaw_90, (0.0, 0.0, 4.0), blr_quaternion(0))
    assert math.isclose(world_pos[0], 14.0, abs_tol=1e-6)
    assert math.isclose(world_pos[1], 2.0, abs_tol=1e-6)
    assert math.isclose(world_pos[2], 5.0, abs_tol=1e-6)
    assert all(math.isclose(a, b, abs_tol=1e-6) for a, b in zip(world_rot, quat_mul(yaw_90, (0.0, 0.0, 0.0, 1.0))))


def _assert_zero_voxel_overlap(bp_path: Path, catalog: Catalog) -> None:
    raw = json.loads(bp_path.read_text(encoding="utf-8-sig"))
    idict = raw["ItemDictionary"]

    def check_node(node: dict, label: str) -> None:
        bids = node.get("BlockIds") or []
        blp = node.get("BLP") or []
        blr = node.get("BLR") or []
        occupied: dict[tuple[int, int, int], tuple[int, int, str]] = {}
        for i in range(len(bids)):
            guid = idict.get(str(bids[i]))
            item = catalog.get(guid)
            if item is None:
                continue
            px_s, py_s, pz_s = blp[i].split(",")
            bx, by, bz = int(round(float(px_s))), int(round(float(py_s))), int(round(float(pz_s)))
            mat = blr_matrix(int(blr[i]))
            nx, ny, nz = item.size_neg
            sx, sy, sz = item.size_pos
            for ox in range(-nx, sx + 1):
                for oy in range(-ny, sy + 1):
                    for oz in range(-nz, sz + 1):
                        rx, ry, rz = mat_apply(mat, (ox, oy, oz))
                        wp = (bx + int(rx), by + int(ry), bz + int(rz))
                        assert wp not in occupied, (
                            f"Overlap at {wp} in {bp_path.name}/{label}: "
                            f"block {i} (BLR={blr[i]}, {item.raw_name}) vs {occupied[wp]}"
                        )
                        occupied[wp] = (i, int(blr[i]), item.raw_name)
        for idx, sc in enumerate(node.get("SCs") or []):
            check_node(sc, f"{label}/SC{idx}")

    check_node(raw["Blueprint"], "root")


@pytest.mark.parametrize(
    "sample_idx",
    range(len(SAMPLE_BLUEPRINTS)) if SAMPLE_BLUEPRINTS else [pytest.param(0, marks=pytest.mark.skip(reason="No local blueprints discovered"))],
    ids=lambda idx: f"real_bp_{idx}",
)
def test_real_blueprint_zero_overlap_and_parity(sample_idx: int, real_catalog: Catalog) -> None:
    bp_path = SAMPLE_BLUEPRINTS[sample_idx]
    if not bp_path.exists():
        pytest.skip("Missing local blueprint fixture")
    _assert_zero_voxel_overlap(bp_path, real_catalog)

    loaded = parse_blueprint_file(bp_path, real_catalog)
    summary = loaded.scene["summary"]
    assert summary["total_blocks"] == summary["saved_total_block_count"]
    if summary["unmapped_guid_count"] == 0:
        # Allow tiny float32 vs float64 rounding delta from FtD's C# SavedMaterialCost sum
        assert abs(summary["cost_delta"]) < 1.0

    # Verify flat array lengths match contract verbatim
    inst = loaded.scene["instances"]
    n = inst["count"]
    assert n == summary["total_blocks"]
    for key in ("centers", "extents", "paint_colors", "lod_colors", "category_colors"):
        assert len(inst[key]) == 3 * n
    assert len(inst["quaternions"]) == 4 * n
    assert len(inst["construct_indices"]) == n
    assert len(inst["block_indices"]) == n


def test_real_api_end_to_end(real_catalog: Catalog) -> None:
    env_settings = Settings.from_env()
    if not SAMPLE_BLUEPRINTS or not env_settings.blueprint_dirs:
        pytest.skip("No local blueprints discovered")
    sample_bp = SAMPLE_BLUEPRINTS[0]

    settings = Settings(
        game_dir=DEFAULT_GAME_DIR,
        blueprint_dirs=env_settings.blueprint_dirs,
        catalog_cache_path=Path(real_catalog.cache_path),
        frontend_dist_dir=Path("/nonexistent/dist"),
    )
    app = create_app(settings=settings, catalog=real_catalog)
    client = TestClient(app)

    # Health
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok", "version": "0.1.0"}

    # Catalog status
    res = client.get("/api/catalog/status")
    assert res.status_code == 200
    assert res.json()["item_count"] == 2065

    # Blueprint list deduplicates symlinked paths and sorts desc
    res = client.get("/api/blueprints")
    assert res.status_code == 200
    files = res.json()["files"]
    assert len(files) > 0
    assert len({f["path"] for f in files}) == len(files)
    mtimes = [f["modified_at"] for f in files]
    assert mtimes == sorted(mtimes, reverse=True)

    # Load discovered sample blueprint
    res = client.post("/api/blueprints/load", json={"path": str(sample_bp)})
    assert res.status_code == 200
    scene = res.json()
    assert scene["summary"]["total_blocks"] > 0
    assert len(scene["constructs"]) >= 1
    assert scene["constructs"][0]["name"] == "Main Hull"
    assert scene["constructs"][0]["local_position"] == [0.0, 0.0, 0.0]

    # Block detail lookup
    bp_id = scene["blueprint_id"]
    detail_res = client.get(f"/api/blueprints/{bp_id}/block/0/0")
    assert detail_res.status_code == 200
    detail = detail_res.json()
    assert detail["construct_index"] == 0
    assert detail["block_index"] == 0
    assert detail["mapped"] is True
    assert set(detail["flags"].keys()) == {
        "water_tight",
        "structural_component",
        "explosion_on_death",
        "flammability",
        "armour_for_heat_and_hesh",
    }
    assert set(detail["attach_directions"].keys()) == {
        "up",
        "down",
        "left",
        "right",
        "forwards",
        "back",
    }

    # Missing block/blueprint return 404; paths outside configured dirs return 403
    assert client.get(f"/api/blueprints/{bp_id}/block/0/999999").status_code == 404
    assert client.get("/api/blueprints/deadbeef/block/0/0").status_code == 404
    missing_inside = env_settings.blueprint_dirs[0] / "__nonexistent_test_file__.blueprint"
    assert client.post("/api/blueprints/load", json={"path": str(missing_inside)}).status_code == 404
    assert client.post("/api/blueprints/load", json={"path": "/nonexistent/nope.blueprint"}).status_code == 403


def _link_dir(link: Path, target: Path) -> None:
    import os

    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(target), str(link))
        else:
            raise


def test_discover_blueprint_files_deduplicates_symlinks(tmp_path: Path) -> None:
    real_dir = tmp_path / "real_bps"
    real_dir.mkdir()
    (real_dir / "craft.blueprint").write_text("{}", encoding="utf-8")
    link_dir = tmp_path / "linked_bps"
    _link_dir(link_dir, real_dir)

    files = discover_blueprint_files((real_dir, link_dir))
    paths = [f["path"] for f in files]
    assert len(paths) == 1
    assert len(paths) == len(set(paths))
