"""Tier 3 vulnerability linter tests (synthetic fixtures + dynamic real-blueprint checks)."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ftd_cad.api import create_app
from ftd_cad.blueprint import parse_blueprint_file
from ftd_cad.catalog import load_or_build_catalog
from ftd_cad.config import Settings, discover_blueprint_files
from ftd_cad.linter import LintOptions, lint_blueprint

WOOD = "aaaaaaaa-1111-4111-8111-111111111111"
METAL = "bbbbbbbb-2222-4222-8222-222222222222"
HEAVY_ARMOUR = "bbbbbbbb-2222-4222-8222-999999999999"
HEART = "cccccccc-3333-4333-8333-333333333333"
AMMO = "dddddddd-4444-4444-8444-444444444444"
AMMO_EMPTY = "dddddddd-4444-4444-8444-000000000000"
APS_CLIP = "dddddddd-4444-4444-8444-777777777777"
ENGINE = "eeeeeeee-5555-4555-8555-555555555555"
WEAPON = "ffffffff-6666-4666-8666-666666666666"
TURRET_MOUNT = "11111111-7777-4777-8777-777777777777"
MIMIC = "22222222-8888-4888-8888-888888888888"
APS_CLIP_4M = "dddddddd-4444-4444-8444-444444444404"
FUEL_EMPTY = "dddddddd-4444-4444-8444-000000000005"


def _item(
    guid: str,
    name: str,
    *,
    ac: float,
    class_name: str = "",
    structural: bool = False,
    attach: dict[str, bool] | None = None,
    size_pos: tuple[int, int, int] = (0, 0, 0),
    size_neg: tuple[int, int, int] = (0, 0, 0),
) -> dict[str, Any]:
    sx = size_neg[0] + size_pos[0] + 1
    sy = size_neg[1] + size_pos[1] + 1
    sz = size_neg[2] + size_pos[2] + 1
    return {
        "ComponentId": {"Guid": guid, "Name": name},
        "DisplayName": name,
        "Code": {"ClassName": class_name},
        "Cost": {"Material": 5},
        "Weight": 10,
        "Health": 200,
        "ArmourClass": ac,
        "LowLevelOfDetailColor": "0.35,0.45,0.55,1",
        "SizeInfo": {
            "SizePos": {"x": size_pos[0], "y": size_pos[1], "z": size_pos[2]},
            "SizeNeg": {"x": size_neg[0], "y": size_neg[1], "z": size_neg[2]},
            "VolumeFactor": sx * sy * sz,
            "ArrayPositionsUsed": sx * sy * sz,
            "LocalCenter": "0,0,0",
        },
        "AttachDirections": attach
        or {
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


ITEM_IDS: dict[int, str] = {
    1: WOOD,
    2: METAL,
    3: HEART,
    4: AMMO,
    5: ENGINE,
    6: WEAPON,
    7: HEAVY_ARMOUR,
    8: AMMO_EMPTY,
    9: APS_CLIP,
    10: TURRET_MOUNT,
    11: MIMIC,
    12: APS_CLIP_4M,
    13: FUEL_EMPTY,
}


def _blueprint(
    blocks: list[tuple[int, tuple[int, int, int]]],
    *,
    scs: list[dict[str, Any]] | None = None,
    name: str = "Synthetic Lint Fixture",
) -> dict[str, Any]:
    return {
        "FileModelVersion": {"Major": 1, "Minor": 0},
        "Name": name,
        "Version": 1,
        "SavedTotalBlockCount": len(blocks) + sum(len(sc.get("BlockIds") or []) for sc in (scs or [])),
        "SavedMaterialCost": 0,
        "ContainedMaterialCost": 0,
        "ItemDictionary": {str(k): v for k, v in ITEM_IDS.items()},
        "Blueprint": {
            "GameVersion": "synthetic",
            "LocalPosition": "0,0,0",
            "LocalRotation": "0,0,0,1",
            "COL": [],
            "BLP": [f"{p[0]},{p[1]},{p[2]}" for _, p in blocks],
            "BLR": [0] * len(blocks),
            "BlockIds": [bid for bid, _ in blocks],
            "BCI": [0] * len(blocks),
            "BlockCount": len(blocks),
            "TotalBlockCount": len(blocks),
            "SCs": scs or [],
        },
    }


def _subconstruct(
    blocks: list[tuple[int, tuple[int, int, int]]],
    *,
    local_pos: tuple[float, float, float] = (0.0, 0.0, 0.0),
    local_rot: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 1.0),
    item_number: int = 10,
    name: str = "Turret Sub-Construct",
) -> dict[str, Any]:
    return {
        "blueprintName": name,
        "ItemNumber": item_number,
        "PersistentSubObjectIndex": 1,
        "LocalPosition": f"{local_pos[0]},{local_pos[1]},{local_pos[2]}",
        "LocalRotation": f"{local_rot[0]},{local_rot[1]},{local_rot[2]},{local_rot[3]}",
        "BLP": [f"{p[0]},{p[1]},{p[2]}" for _, p in blocks],
        "BLR": [0] * len(blocks),
        "BlockIds": [bid for bid, _ in blocks],
        "BCI": [0] * len(blocks),
        "SCs": [],
    }


def _write(path: Path, data: dict[str, Any]) -> None:
    path.write_text(json.dumps(data), encoding="utf-8")


@pytest.fixture
def lint_env(tmp_path: Path):
    game = tmp_path / "game"
    mods = game / "From_The_Depths_Data" / "StreamingAssets" / "Mods"
    catalog_specs = [
        ("Core_Structural", "Wood.item", _item(WOOD, "Wood Block", ac=8, class_name="WoodBlock", structural=True)),
        ("Core_Structural", "Metal.item", _item(METAL, "Metal Block", ac=40, class_name="Block", structural=True)),
        ("Core_Structural", "HA.item", _item(HEAVY_ARMOUR, "Heavy Armour", ac=60, class_name="", structural=True)),
        ("Core_AI", "AIMainframe.item", _item(HEART, "AI Mainframe", ac=20, class_name="AIMainframe")),
        ("Core_Resource", "AmmoBarrel.item", _item(AMMO, "Ammo Barrel", ac=1, class_name="AmmoBarrel")),
        ("Core_Resource", "AmmoBarrelEmpty.item", _item(AMMO_EMPTY, "Ammo Barrel (empty)", ac=1, class_name="AmmoBarrel")),
        ("Core_APS", "AmmoClip.item", _item(APS_CLIP, "Ammo Clip (1m shells)", ac=4, class_name="AdvCannonAmmoClip")),
        ("Core_APS", "FiringPiece.item", _item(WEAPON, "Adv. Firing piece", ac=15, class_name="AdvCannonFiringPiece")),
        ("Core_FuelEngine", "FuelGen.item", _item(ENGINE, "Fuel Engine Generator", ac=10, class_name="EngineModelBlock")),
        ("Core_Constructs", "Turret.item", _item(TURRET_MOUNT, "Block Turret One Axis", ac=15, class_name="Turret360Precision")),
        ("Core_Decorations", "Mimic.item", _item(MIMIC, "Mimic", ac=4, class_name="Mimic")),
        ("Core_APS", "AmmoClip4m.item", _item(APS_CLIP_4M, "Ammo Clip (4m shells)", ac=4, class_name="AdvCannonAmmoClip", size_pos=(0, 3, 0))),
        ("Core_Resource", "FuelTankEmpty.item", _item(FUEL_EMPTY, "Fuel Storage Box (empty)", ac=5, class_name="FuelTank")),
    ]
    for mod_name, fname, payload in catalog_specs:
        items_dir = mods / mod_name / "Items"
        items_dir.mkdir(parents=True, exist_ok=True)
        (items_dir / fname).write_text(json.dumps(payload), encoding="utf-8")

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


def _lint(client: TestClient, *, path: Path | None = None, blueprint_id: str | None = None, **options: Any) -> dict[str, Any]:
    body: dict[str, Any] = dict(options)
    if path is not None:
        body["path"] = str(path)
    if blueprint_id is not None:
        body["blueprint_id"] = blueprint_id
    response = client.post("/api/lint", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _rule_ids(report: dict[str, Any]) -> set[str]:
    return {finding["rule_id"] for finding in report["findings"]}


def test_lint_post_selectors_and_security(lint_env):
    client, bp_dir = lint_env
    path = bp_dir / "fixture.blueprint"
    _write(path, _blueprint([(3, (0, 0, 0))]))

    assert client.post("/api/lint", json={}).status_code == 400
    assert client.post("/api/lint", json={"path": str(path), "blueprint_id": "x"}).status_code == 400
    assert client.post("/api/lint", json={"path": str(bp_dir.parent / "outside.blueprint")}).status_code == 403
    assert client.post("/api/lint", json={"blueprint_id": "nonexistent"}).status_code == 404

    report = _lint(client, path=path)
    assert report["summary"]["total_blocks"] == 1
    assert len(report["instances"]["lint_severities"]) == 1
    assert len(report["instances"]["lint_colors"]) == 3

    report_by_id = _lint(client, blueprint_id=report["blueprint_id"])
    assert report_by_id["lint_id"] == report["lint_id"]
    assert report_by_id["summary"]["total_blocks"] == 1

    detail_resp = client.get(f"/api/lint/{report['lint_id']}/block/0")
    assert detail_resp.status_code == 200, detail_resp.text
    detail = detail_resp.json()
    assert detail["instance_index"] == 0
    assert detail["severity"] == "critical"
    assert detail["armor_profile"] is not None
    assert "pos_x" in detail["armor_profile"]
    assert detail["block"]["class_name"] == "AIMainframe"
    assert "heart" in detail["block"]["roles"]

    assert client.get("/api/lint/missing/block/0").status_code == 404
    assert client.get(f"/api/lint/{report['lint_id']}/block/999").status_code == 404


def test_armor_profiles_exposed_thin_no_airgap_and_spaced_armor(lint_env):
    client, bp_dir = lint_env

    # 1. Exposed AI -> ARMOR_EXPOSED (critical)
    exposed_path = bp_dir / "exposed_ai.blueprint"
    _write(exposed_path, _blueprint([(3, (0, 0, 0))]))
    exposed_rep = _lint(client, path=exposed_path, enable_volatility_rules=False, enable_structural_rules=False)
    assert "ARMOR_EXPOSED" in _rule_ids(exposed_rep)
    assert exposed_rep["summary"]["critical_count"] == 1

    # 2. 1m Metal shell all around -> ARMOR_THIN (warning), not ARMOR_EXPOSED
    thin_blocks: list[tuple[int, tuple[int, int, int]]] = [(3, (0, 0, 0))]
    for dx, dy, dz in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)):
        thin_blocks.append((2, (dx, dy, dz)))
    thin_path = bp_dir / "thin_ai.blueprint"
    _write(thin_path, _blueprint(thin_blocks))
    thin_rep = _lint(client, path=thin_path, enable_volatility_rules=False, enable_structural_rules=False)
    assert "ARMOR_THIN" in _rule_ids(thin_rep)
    assert "ARMOR_EXPOSED" not in _rule_ids(thin_rep)

    # 3. 2m solid Metal on all 6 axes (no air gap) -> ARMOR_NO_AIRGAP (info only)
    solid_blocks: list[tuple[int, tuple[int, int, int]]] = [(3, (0, 0, 0))]
    for dx, dy, dz in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)):
        solid_blocks.append((2, (dx, dy, dz)))
        solid_blocks.append((2, (2 * dx, 2 * dy, 2 * dz)))
    solid_path = bp_dir / "solid_ai.blueprint"
    _write(solid_path, _blueprint(solid_blocks))
    solid_rep = _lint(client, path=solid_path, enable_volatility_rules=False, enable_structural_rules=False)
    assert _rule_ids(solid_rep) == {"ARMOR_NO_AIRGAP"}
    assert solid_rep["summary"]["info_count"] == 1

    # 4. Spaced armor [HA 1m | Air 1m | Metal 1m] on all horizontal axes + 2m Metal top/bottom -> 0 armor findings
    spaced_blocks: list[tuple[int, tuple[int, int, int]]] = [(3, (0, 0, 0))]
    for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        spaced_blocks.append((7, (dx, 0, dz)))
        # (2*dx, 0, 2*dz) is intentional air gap
        spaced_blocks.append((2, (3 * dx, 0, 3 * dz)))
    for dy in (1, -1):
        spaced_blocks.append((2, (0, dy, 0)))
        spaced_blocks.append((2, (0, 2 * dy, 0)))
    spaced_path = bp_dir / "spaced_ai.blueprint"
    _write(spaced_path, _blueprint(spaced_blocks))
    spaced_rep = _lint(client, path=spaced_path, enable_volatility_rules=False, enable_structural_rules=False)
    assert spaced_rep["findings"] == []
    detail = client.get(f"/api/lint/{spaced_rep['lint_id']}/block/0").json()
    pos_x = detail["armor_profile"]["pos_x"]
    assert pos_x["solid_armor_m"] == 2
    assert pos_x["air_gap_m"] == 1
    assert pos_x["max_ac"] == 60.0
    assert [layer["kind"] for layer in pos_x["layers"]] == ["armor", "air", "armor"]


def test_toggleable_turret_barbette_projection(lint_env):
    client, bp_dir = lint_env
    # Main hull barbette shell enclosing (0, 0, 0) at +/-2m and +/-3m along all 6 axes (with 1m clearance gap)
    hull_blocks: list[tuple[int, tuple[int, int, int]]] = []
    for dx, dy, dz in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)):
        hull_blocks.append((2, (2 * dx, 2 * dy, 2 * dz)))
        hull_blocks.append((2, (3 * dx, 3 * dy, 3 * dz)))

    # Turret sub-construct holding an APS Ammo Clip at world (0, 0, 0) with NO turret-owned armor
    turret_sc = _subconstruct([(9, (0, 0, 0))], local_pos=(0.0, 0.0, 0.0))
    path = bp_dir / "barbette.blueprint"
    _write(path, _blueprint(hull_blocks, scs=[turret_sc]))

    # With barbette projection ON -> clip sees 2m Metal barbette + 1m clearance air gap -> no exposure/thin findings!
    with_barbette = _lint(
        client,
        path=path,
        include_surrounding_armor=True,
        armor_targets=["volatile"],
        enable_volatility_rules=False,
        enable_structural_rules=False,
    )
    assert with_barbette["findings"] == []

    # With barbette projection OFF -> isolated turret clip has 0m armor -> ARMOR_EXPOSED (critical) + APS caveat!
    isolated = _lint(
        client,
        path=path,
        include_surrounding_armor=False,
        armor_targets=["volatile"],
        enable_volatility_rules=False,
        enable_structural_rules=False,
    )
    assert "ARMOR_EXPOSED" in _rule_ids(isolated)
    finding = isolated["findings"][0]
    assert finding["severity"] == "critical"
    assert finding["caveat"] and "BlockData" in finding["caveat"]


def test_toggleable_armor_target_categories(lint_env):
    client, bp_dir = lint_env
    path = bp_dir / "targets.blueprint"
    # Weapon + Engine only (no Heart/Volatile)
    _write(path, _blueprint([(6, (0, 0, 0)), (5, (4, 0, 0))]))

    default_rep = _lint(
        client,
        path=path,
        armor_targets=["heart", "volatile"],
        enable_volatility_rules=False,
        enable_structural_rules=False,
    )
    assert default_rep["findings"] == []

    all_targets = _lint(
        client,
        path=path,
        armor_targets=["heart", "volatile", "weapons", "engines"],
        enable_volatility_rules=False,
        enable_structural_rules=False,
    )
    assert len(all_targets["findings"]) == 2
    assert _rule_ids(all_targets) == {"ARMOR_EXPOSED"}
    assert all_targets["summary"]["audited_counts"]["weapons"] == 1
    assert all_targets["summary"]["audited_counts"]["engines"] == 1


def test_volatility_rules_and_empty_storage_exclusion(lint_env):
    client, bp_dir = lint_env
    path = bp_dir / "volatility.blueprint"
    # Heart at (0,0,0), AmmoBarrel adjacent at (1,0,0), Engine adjacent to AmmoBarrel at (2,0,0),
    # Empty AmmoBarrel adjacent to Heart at (-1,0,0) -> must NOT be flagged!
    _write(
        path,
        _blueprint([
            (3, (0, 0, 0)),
            (4, (1, 0, 0)),
            (5, (2, 0, 0)),
            (8, (-1, 0, 0)),
        ]),
    )
    report = _lint(client, path=path, enable_armor_rules=False, enable_structural_rules=False)
    ids = _rule_ids(report)
    assert "VOLATILE_NEXT_TO_HEART" in ids
    assert "VOLATILE_NEXT_TO_ENGINE" in ids
    assert "VOLATILE_EXPOSED" in ids
    # Empty storage at instance 3 must have severity 0 (ok)
    assert report["instances"]["lint_severities"][3] == 0


def test_structural_chokepoint_mount_exclusion_floating_and_mimic(lint_env):
    client, bp_dir = lint_env
    blocks: list[tuple[int, tuple[int, int, int]]] = []
    # Left hull section: 3x3x3 cube at x in [-4..-2], y in [-1..1], z in [-1..1] (27 blocks)
    for x in range(-4, -1):
        for y in range(-1, 2):
            for z in range(-1, 2):
                blocks.append((2, (x, y, z)))
    # Right hull section: 3x3x3 cube at x in [2..4], y in [-1..1], z in [-1..1] (27 blocks), with Heart at (3,0,0)
    for x in range(2, 5):
        for y in range(-1, 2):
            for z in range(-1, 2):
                bid = 3 if (x, y, z) == (3, 0, 0) else 2
                blocks.append((bid, (x, y, z)))
    # Single-block bridge at (-1,0,0), (0,0,0), (1,0,0):
    # (-1,0,0) separates 27 non-heart blocks from 29 heart-bearing blocks (CHOKEPOINT_MAJOR),
    # (0,0,0) is a Turret mount (excluded), and (1,0,0) severs the 27-block heart wing (CHOKEPOINT_HEART).
    blocks.append((2, (-1, 0, 0)))
    blocks.append((10, (0, 0, 0)))
    blocks.append((2, (1, 0, 0)))
    # Floating detached 2-block island at (20, 0, 0) and (21, 0, 0)
    blocks.append((1, (20, 0, 0)))
    blocks.append((1, (21, 0, 0)))
    # Floating Mimic decoration at (30, 0, 0) -> excluded from structural connectivity!
    blocks.append((11, (30, 0, 0)))

    path = bp_dir / "chokepoint.blueprint"
    _write(path, _blueprint(blocks))
    report = _lint(
        client,
        path=path,
        enable_armor_rules=False,
        enable_volatility_rules=False,
        enable_structural_rules=True,
        min_chokepoint_blocks=10,
        min_chokepoint_pct=5.0,
    )
    ids = _rule_ids(report)
    assert "CHOKEPOINT_HEART" in ids
    assert "CHOKEPOINT_MAJOR" in ids
    assert "FLOATING_ISLAND" in ids

    chokepoint_names = {f["block_name"] for f in report["findings"] if f["rule_id"].startswith("CHOKEPOINT_")}
    assert "Block Turret One Axis" not in chokepoint_names
    floating_findings = [f for f in report["findings"] if f["rule_id"] == "FLOATING_ISLAND"]
    assert len(floating_findings) == 1
    assert floating_findings[0]["block_name"] == "Wood Block"
    # Verify non-anchor floating island member also receives the FLOATING_ISLAND finding in /block/{idx}
    second_floating_idx = len(blocks) - 2
    detail_member = client.get(f"/api/lint/{report['lint_id']}/block/{second_floating_idx}").json()
    assert detail_member["severity"] == "warning"
    assert any(f["rule_id"] == "FLOATING_ISLAND" for f in detail_member["findings"])


def test_review_regressions_half_offset_multivoxel_symmetric_split_and_empty_fuel(lint_env):
    client, bp_dir = lint_env

    # 1. Half-integer (.5) sub-construct wall must project bijectively without phantom holes
    sc_wall = _subconstruct(
        [(2, (1, y, 0)) for y in range(4)] + [(2, (2, y, 0)) for y in range(4)],
        local_pos=(0.0, 0.5, 0.0),
        name="Shifted Wall",
    )
    half_path = bp_dir / "half_offset.blueprint"
    _write(half_path, _blueprint([(3, (0, 2, 0))], scs=[sc_wall]))
    half_rep = _lint(client, path=half_path, include_surrounding_armor=True, enable_volatility_rules=False, enable_structural_rules=False)
    detail_ai = client.get(f"/api/lint/{half_rep['lint_id']}/block/0").json()
    assert detail_ai["armor_profile"]["pos_x"]["solid_armor_m"] == 2
    assert detail_ai["armor_profile"]["pos_x"]["air_gap_m"] == 0

    # 2. Multi-voxel 4m APS clip on a turret touching a hull Heart at its top end (centroid > 1.5m)
    # Clip occupies world (1, 0..3, 0) with centroid (1, 1.5, 0); Heart at (0, 3, 0) is 1m from top voxel (1, 3, 0)
    clip_sc = _subconstruct([(12, (1, 0, 0))], local_pos=(0.0, 0.0, 0.0), name="Turret Clip")
    mv_path = bp_dir / "multivoxel_cross.blueprint"
    _write(mv_path, _blueprint([(3, (0, 3, 0))], scs=[clip_sc]))
    mv_rep = _lint(client, path=mv_path, include_surrounding_armor=True, enable_armor_rules=False, enable_structural_rules=False)
    assert "VOLATILE_NEXT_TO_HEART" in _rule_ids(mv_rep)

    # 3. Empty FuelTank adjacent to AmmoBarrel must NOT trigger VOLATILE_NEXT_TO_ENGINE
    ef_path = bp_dir / "empty_fuel.blueprint"
    _write(ef_path, _blueprint([(4, (0, 0, 0)), (13, (1, 0, 0))]))
    ef_rep = _lint(client, path=ef_path, enable_armor_rules=False, enable_structural_rules=False)
    assert "VOLATILE_NEXT_TO_ENGINE" not in _rule_ids(ef_rep)

    # 4. Symmetric bridge split keeps the heart-bearing side regardless of block ordering (root-invariant)
    # 7-block line x=0..6 with middle bridge x=3; heart at x=0 vs heart at x=6 must both yield severs_heart=False!
    for heart_x in (0, 6):
        sym_blocks = [(3 if x == heart_x else 2, (x, 0, 0)) for x in range(7)]
        sym_path = bp_dir / f"sym_{heart_x}.blueprint"
        _write(sym_path, _blueprint(sym_blocks))
        sym_rep = _lint(
            client,
            path=sym_path,
            enable_armor_rules=False,
            enable_volatility_rules=False,
            enable_structural_rules=True,
            min_chokepoint_blocks=2,
            min_chokepoint_pct=1.0,
        )
        mid_findings = [f for f in sym_rep["findings"] if f["instance_index"] == 3]
        assert len(mid_findings) == 1
        assert mid_findings[0]["rule_id"] == "CHOKEPOINT_MAJOR", (
            f"Symmetric middle bridge with heart at {heart_x} should retain heart side (not CHOKEPOINT_HEART)"
        )

    # 5. Catalog rebuild invalidates cached lint reports (404)
    assert client.post("/api/catalog/rebuild").status_code == 200
    assert client.get(f"/api/lint/{half_rep['lint_id']}/block/0").status_code == 404


def test_real_blueprint_lint_sanity():
    """Dynamically lint up to 2 real local blueprints if Steam install and saves are present."""
    settings = Settings.from_env()
    mods_dir = settings.resolved_mods_dir()
    if not mods_dir.exists():
        pytest.skip("Local From The Depths install not found")
    files = discover_blueprint_files(settings.blueprint_dirs)
    if not files:
        pytest.skip("No local blueprints discovered")

    catalog = load_or_build_catalog(settings)
    ordered = sorted(files, key=lambda f: f["size_bytes"])
    samples = [ordered[0], ordered[len(ordered) // 2]] if len(ordered) > 1 else [ordered[0]]

    for sample in samples:
        loaded = parse_blueprint_file(sample["path"], catalog)
        report = lint_blueprint(loaded, catalog, LintOptions())
        scene = report.scene
        count = scene["instances"]["count"]
        assert len(scene["instances"]["lint_severities"]) == count
        assert len(scene["instances"]["lint_colors"]) == count * 3
        assert all(math.isfinite(c) for c in scene["instances"]["lint_colors"])
        assert scene["summary"]["flagged_blocks"] + scene["summary"]["healthy_blocks"] == count
        assert scene["summary"]["returned_findings"] == len(scene["findings"])
        assert scene["summary"]["returned_findings"] + scene["summary"]["truncated_findings_count"] == scene["summary"]["total_findings"]
        if count > 0:
            bd = report.get_block(0)
            assert bd is not None
            assert bd["armor_profile"] is not None
