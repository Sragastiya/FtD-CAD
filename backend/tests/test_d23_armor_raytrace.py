"""D23 oblique broadside and HEAT/HESH air-gap armor raytracer tests."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ftd_cad.api import create_app
from ftd_cad.armor_raytrace import (
    MAX_RAY_DISTANCE,
    MAX_RAYS,
    MAX_SEGMENTS_PER_RAY,
    ArmorRaytraceError,
    raytrace_armor,
    sweep_broadside_armor,
)
from ftd_cad.blueprint import BlockRecord, LoadedBlueprint, parse_blueprint_data, parse_blueprint_file
from ftd_cad.catalog import Catalog, CatalogItem, load_or_build_catalog
from ftd_cad.config import DEFAULT_GAME_DIR, Settings, discover_blueprint_files

METAL = "guid-d23-metal"
HEAVY = "guid-d23-heavy"
BEAM4X = "guid-d23-beam4x"
HEART = "guid-d23-heart"
VOLATILE = "guid-d23-volatile"
DECO = "guid-d23-deco"


def _item(
    guid: str,
    name: str,
    *,
    health: float = 100.0,
    ac: float = 40.0,
    size_pos: tuple[int, int, int] = (0, 0, 0),
    roles: tuple[str, ...] = ("armor",),
    heat_hesh: bool = True,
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
        cost=5.0,
        weight=10.0,
        health=health,
        armour_class=ac,
        size_neg=[0, 0, 0],
        size_pos=list(size_pos),
        local_center=[size_pos[0] * 0.5, size_pos[1] * 0.5, size_pos[2] * 0.5],
        voxel_count=(size_pos[0] + 1) * (size_pos[1] + 1) * (size_pos[2] + 1),
        flags={"armour_for_heat_and_hesh": heat_hesh},
        attach_directions={},
        roles=list(roles),
        is_full_opaque_box=True,
    )


def _catalog() -> Catalog:
    items = [
        _item(METAL, "Metal Block", health=100.0, ac=40.0),
        _item(HEAVY, "Heavy Armour", health=400.0, ac=60.0),
        _item(BEAM4X, "Metal Beam 4m", health=400.0, ac=40.0, size_pos=(3, 0, 0)),
        _item(HEART, "AI Mainframe", health=50.0, ac=10.0, roles=("heart",), heat_hesh=False),
        _item(VOLATILE, "Ammo Barrel", health=40.0, ac=5.0, roles=("volatile",), heat_hesh=False),
        _item(DECO, "Mimic Deco", health=10.0, ac=1.0, roles=("decoration",), heat_hesh=False),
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


def _make_raw(
    catalog: Catalog,
    specs: list[tuple[str, tuple[int, int, int]]],
    *,
    child_specs: list[tuple[str, tuple[int, int, int]]] | None = None,
    child_pos: tuple[float, float, float] = (0.0, 2.0, 0.0),
) -> dict[str, Any]:
    guid_to_id = {g: i + 1 for i, g in enumerate(catalog.items)}

    def build_node(items: list[tuple[str, tuple[int, int, int]]], pos=(0.0, 0.0, 0.0), scs=None):
        n = len(items)
        return {
            "ItemNumber": 0,
            "BlockIds": [guid_to_id[g] for g, _ in items],
            "BLP": [f"{p[0]},{p[1]},{p[2]}" for _, p in items],
            "BLR": [0] * n,
            "BCI": [0] * n,
            "BlockData": "",
            "BlockState": "0" * n,
            "BlockCount": n,
            "AliveCount": n,
            "TotalBlockCount": n,
            "COL": ["0,0,0,0"],
            "LocalPosition": f"{pos[0]},{pos[1]},{pos[2]}",
            "LocalRotation": "0,0,0,1",
            "PersistentSubObjectIndex": 0,
            "SCs": scs or [],
        }

    children = []
    if child_specs is not None:
        child = build_node(child_specs, pos=child_pos)
        child["PersistentSubObjectIndex"] = 1
        children.append(child)

    return {
        "Name": "D23 Synthetic",
        "Version": 3,
        "ItemDictionary": {str(v): k for k, v in guid_to_id.items()},
        "SavedTotalBlockCount": len(specs),
        "SavedMaterialCost": 0.0,
        "ContainedMaterialCost": 0.0,
        "Blueprint": build_node(specs, scs=children),
    }


def _loaded(
    specs: list[tuple[str, tuple[int, int, int]]],
    *,
    child_specs: list[tuple[str, tuple[int, int, int]]] | None = None,
    child_pos: tuple[float, float, float] = (0.0, 2.0, 0.0),
) -> LoadedBlueprint:
    cat = _catalog()
    raw = _make_raw(cat, specs, child_specs=child_specs, child_pos=child_pos)
    return parse_blueprint_data(raw, cat, keep_raw=True)


def test_axis_aligned_stacking_vs_airgap():
    # Solid stacked: outer metal (x=1, AC=40) immediately backed by heavy armour (x=0, AC=60).
    solid = _loaded([(HEAVY, (0, 0, 0)), (METAL, (1, 0, 0))])
    res = raytrace_armor(solid, origin=(5, 0, 0), direction=(-1, 0, 0), max_distance=20.0)
    assert res["is_engineering_estimate"] is True
    assert res["caveat"]
    assert res["air_gap_count"] == 0
    assert res["heat_stopped_by_airgap"] is False
    assert res["first_air_gap_depth_m"] is None
    # Solid wall without internal air gap still reports last armor layer AC for HESH spall.
    assert res["hesh_spall_ac"] == pytest.approx(60.0)
    hits = [s for s in res["segments"] if s["kind"] == "block"]
    assert [h["block_index"] for h in hits] == [1, 0]
    assert hits[0]["base_ac"] == pytest.approx(40.0)
    assert hits[0]["stacked_ac"] == pytest.approx(40.0 + 0.2 * 60.0)  # 52.0
    assert hits[1]["stacked_ac"] == pytest.approx(60.0)
    assert res["total_raw_hp"] == pytest.approx(500.0)
    expected_ehp = 100.0 * (52.0 / 40.0) + 400.0 * (60.0 / 40.0)
    assert res["stacked_kinetic_ehp"] == pytest.approx(expected_ehp)

    # Air-gapped: metal (x=2) + 1m air (x=1) + heavy armour (x=0).
    gapped = _loaded([(HEAVY, (0, 0, 0)), (METAL, (2, 0, 0))])
    gres = raytrace_armor(gapped, origin=(5, 0, 0), direction=(-1, 0, 0), max_distance=20.0)
    assert gres["air_gap_count"] == 1
    assert gres["max_air_gap_m"] == pytest.approx(1.0)
    assert gres["first_air_gap_depth_m"] == pytest.approx(1.0)
    assert gres["heat_stopped_by_airgap"] is True
    assert gres["hesh_spall_ac"] == pytest.approx(40.0)
    ghits = [s for s in gres["segments"] if s["kind"] == "block"]
    # No backing bonus across an air gap.
    assert ghits[0]["stacked_ac"] == pytest.approx(40.0)


def test_multivoxel_beam_deduplicates_hp_and_preserves_length():
    bp = _loaded([(BEAM4X, (0, 0, 0))])  # occupies x = 0, 1, 2, 3
    res = raytrace_armor(bp, origin=(-3, 0, 0), direction=(1, 0, 0))
    hits = [s for s in res["segments"] if s["kind"] == "block"]
    assert len(hits) == 1
    assert hits[0]["path_length_m"] == pytest.approx(4.0)
    assert res["total_raw_hp"] == pytest.approx(400.0)
    assert res["stacked_kinetic_ehp"] == pytest.approx(400.0)


def test_oblique_rays_and_corner_normal_normalization():
    bp = _loaded([(METAL, (0, 0, 0))])
    for angle in (30.0, 45.0):
        theta = math.radians(angle)
        res = raytrace_armor(
            bp,
            origin=(2.0, -2.0 * math.tan(theta) + 0.05, 0.0),
            direction=(-math.cos(theta), math.sin(theta), 0.0),
        )
        hit = next(s for s in res["segments"] if s["kind"] == "block")
        assert hit["incidence_angle_deg"] == pytest.approx(angle, abs=1e-3)

    # Exact 45-deg corner entry normal must be unit length (not [1, 1, 0]).
    diag_bp = _loaded([(METAL, (0, 0, 0)), (METAL, (1, 1, 0))])
    diag = raytrace_armor(diag_bp, origin=(3.0, 3.0, 0.0), direction=(-1.0, -1.0, 0.0))
    hits = [s for s in diag["segments"] if s["kind"] == "block"]
    assert len(hits) == 2
    for h in hits:
        nx, ny, nz = h["entry_normal"]
        assert math.sqrt(nx * nx + ny * ny + nz * nz) == pytest.approx(1.0, abs=1e-5)
        assert 0.0 <= h["incidence_angle_deg"] <= 90.0


def test_miss_ray_and_empty_blueprint():
    bp = _loaded([(METAL, (0, 0, 0))])
    miss = raytrace_armor(bp, origin=(5, 5, 0), direction=(-1, 0, 0))
    assert miss["segments"] == []
    assert miss["total_raw_hp"] == 0.0
    assert miss["hesh_spall_ac"] is None

    empty = _loaded([])
    empty_res = raytrace_armor(empty, origin=(5, 0, 0), direction=(-1, 0, 0))
    assert empty_res["segments"] == []
    assert empty_res["stacked_kinetic_ehp"] == 0.0
    empty_sweep = sweep_broadside_armor(empty)
    assert empty_sweep["ray_count"] == 0
    assert empty_sweep["hit_count"] == 0
    assert empty_sweep["weakest_ray"] is None


def test_subconstruct_and_decoration_toggles():
    bp = _loaded(
        [(METAL, (0, 0, 0)), (DECO, (1, 0, 0))],
        child_specs=[(HEAVY, (0, 0, 0))],
        child_pos=(0.0, 2.0, 0.0),
    )
    # Without decorations, deco at (1,0,0) is ignored.
    no_deco = raytrace_armor(bp, origin=(4, 0, 0), direction=(-1, 0, 0), include_decorations=False)
    assert len([s for s in no_deco["segments"] if s["kind"] == "block"]) == 1
    with_deco = raytrace_armor(bp, origin=(4, 0, 0), direction=(-1, 0, 0), include_decorations=True)
    assert len([s for s in with_deco["segments"] if s["kind"] == "block"]) == 2

    # Sub-construct block at world (0, 2, 0).
    with_sc = raytrace_armor(bp, origin=(4, 2, 0), direction=(-1, 0, 0), include_subconstructs=True)
    assert len(with_sc["segments"]) == 1
    assert with_sc["segments"][0]["construct_index"] == 1
    without_sc = raytrace_armor(bp, origin=(4, 2, 0), direction=(-1, 0, 0), include_subconstructs=False)
    assert without_sc["segments"] == []


def test_broadside_direction_conventions_and_weakest_vital():
    # Starboard (+X) has thick heavy armor protecting heart at (0,0,0),
    # while volatile at (0,0,4) has only thin metal on starboard (+X).
    bp = _loaded(
        [
            (HEART, (0, 0, 0)),
            (HEAVY, (1, 0, 0)),
            (METAL, (2, 0, 0)),
            (VOLATILE, (0, 0, 4)),
            (METAL, (1, 0, 4)),
        ]
    )
    stbd = sweep_broadside_armor(bp, azimuth_deg=90.0, elevation_deg=0.0, max_rays=16)
    # Azimuth 90 = from Starboard (+X) toward -X => [-1, 0, 0].
    assert stbd["direction"] == pytest.approx([-1.0, 0.0, 0.0], abs=1e-6)
    assert stbd["ray_count"] == 2
    assert stbd["hit_count"] == 2
    assert stbd["min_stacked_kinetic_ehp"] < stbd["max_stacked_kinetic_ehp"]
    # Weakest ray must hit the thinly armored volatile lane (z=4).
    weak_z = {s["entry_voxel"][2] for s in stbd["weakest_ray"]["segments"] if s["kind"] == "block"}
    assert weak_z == {4}

    bow = sweep_broadside_armor(bp, azimuth_deg=0.0, elevation_deg=0.0, max_rays=16)
    assert bow["direction"] == pytest.approx([0.0, 0.0, -1.0], abs=1e-6)

    plunging = sweep_broadside_armor(bp, azimuth_deg=90.0, elevation_deg=30.0, max_rays=16)
    assert plunging["direction"][0] == pytest.approx(-math.cos(math.radians(30.0)), abs=1e-6)
    assert plunging["direction"][1] == pytest.approx(-0.5, abs=1e-6)


def test_broadside_oblique_grid_fallback_hits_craft():
    bp = _loaded([(METAL, (x, y, z)) for x in range(-1, 2) for y in range(0, 2) for z in range(-1, 2)])
    sweep = sweep_broadside_armor(
        bp,
        azimuth_deg=45.0,
        elevation_deg=20.0,
        target_roles=(),
        grid_step=1,
        max_rays=16,
    )
    assert 1 <= sweep["ray_count"] <= 16
    assert sweep["hit_count"] > 0
    assert sweep["weakest_ray"] is not None


def test_first_air_gap_depth_excludes_pre_armor_blocks():
    # Non-armor block in front (x=3), metal armor (x=2), air gap (x=1), heavy armor (x=0).
    bp = _loaded(
        [
            (HEAVY, (0, 0, 0)),
            (METAL, (2, 0, 0)),
            (HEART, (3, 0, 0)),
        ]
    )
    res = raytrace_armor(bp, origin=(6, 0, 0), direction=(-1, 0, 0))
    # Depth from first armor hit (x=2) to first air gap (x=1) is 1.0m, not 2.0m.
    assert res["first_air_gap_depth_m"] == pytest.approx(1.0)
    assert res["heat_stopped_by_airgap"] is True
    assert res["hesh_spall_ac"] == pytest.approx(40.0)


def test_segment_truncation_caps_gracefully():
    # Build >512 alternating block/air segments along +X.
    specs = [(METAL, (2 * i, 0, 0)) for i in range(300)]
    bp = _loaded(specs)
    res = raytrace_armor(bp, origin=(-5, 0, 0), direction=(1, 0, 0), max_distance=1000.0)
    assert res["total_segments"] == 599
    assert res["truncated"] is True
    assert len(res["segments"]) == MAX_SEGMENTS_PER_RAY


@pytest.mark.parametrize(
    "kwargs",
    [
        {"origin": (0, 0, 0), "direction": (0, 0, 0)},
        {"origin": (math.nan, 0, 0), "direction": (1, 0, 0)},
        {"origin": (0, 0, 0), "direction": (math.inf, 0, 0)},
        {"origin": (0, 0, 0), "direction": (1, 0, 0), "max_distance": 0.0},
        {"origin": (0, 0, 0), "direction": (1, 0, 0), "max_distance": MAX_RAY_DISTANCE + 1.0},
        {"origin": (0, 0, 0), "direction": (1, 0, 0), "max_distance": math.nan},
        {"origin": (True, 0, 0), "direction": (1, 0, 0)},
    ],
)
def test_raytrace_validation_errors(kwargs):
    bp = _loaded([(METAL, (0, 0, 0))])
    with pytest.raises(ArmorRaytraceError):
        raytrace_armor(bp, **kwargs)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"elevation_deg": 89.5},
        {"elevation_deg": -90.0},
        {"azimuth_deg": math.nan},
        {"max_rays": 0},
        {"max_rays": MAX_RAYS + 1},
        {"max_rays": True},
        {"grid_step": 0},
        {"target_roles": "heart"},
    ],
)
def test_broadside_validation_errors(kwargs):
    bp = _loaded([(METAL, (0, 0, 0))])
    with pytest.raises(ArmorRaytraceError):
        sweep_broadside_armor(bp, **kwargs)


def test_rest_blueprint_and_live_editor_endpoints(tmp_path: Path):
    cat = _catalog()
    raw = _make_raw(cat, [(HEAVY, (0, 0, 0)), (METAL, (1, 0, 0)), (HEART, (-1, 0, 0))])
    bp_dir = tmp_path / "bps"
    bp_dir.mkdir(parents=True)
    bp_path = bp_dir / "armor.blueprint"
    bp_path.write_bytes(json.dumps(raw).encode("utf-8"))

    settings = Settings(
        game_dir=tmp_path / "game",
        blueprint_dirs=(bp_dir,),
        catalog_cache_path=tmp_path / "catalog.json",
        frontend_dist_dir=tmp_path / "no_dist",
    )
    app = create_app(settings=settings, catalog=cat)
    with TestClient(app) as client:
        loaded_resp = client.post(
            "/api/blueprints/load", json={"path": str(bp_path), "include_instances": False}
        )
        assert loaded_resp.status_code == 200
        bp_id = loaded_resp.json()["blueprint_id"]

        r1 = client.post(
            f"/api/blueprints/{bp_id}/armor-raytrace",
            json={"mode": "single", "origin": [5, 0, 0], "direction": [-1, 0, 0]},
        )
        assert r1.status_code == 200, r1.text
        assert r1.json()["total_raw_hp"] == pytest.approx(550.0)

        r2 = client.post(
            f"/api/blueprints/{bp_id}/armor-raytrace",
            json={"mode": "broadside", "azimuth_deg": 90.0, "elevation_deg": 0.0, "max_rays": 8},
        )
        assert r2.status_code == 200, r2.text
        assert r2.json()["direction"] == pytest.approx([-1.0, 0.0, 0.0], abs=1e-6)
        assert r2.json()["hit_count"] == 1

        # Live editor workspace endpoint (including post-edit reflection!).
        ws_resp = client.post("/api/editor/open", json={"path": str(bp_path), "include_instances": False})
        assert ws_resp.status_code == 200
        ws_id = ws_resp.json()["workspace_id"]
        e1 = client.post(
            f"/api/editor/{ws_id}/armor-raytrace",
            json={"mode": "single", "origin": [5, 0, 0], "direction": [-1, 0, 0]},
        )
        assert e1.status_code == 200, e1.text
        assert e1.json()["air_gap_count"] == 0

        # Add an outer metal plate at x=3 to create a 1m air gap at x=2 in live workspace.
        op_r = client.post(
            f"/api/editor/{ws_id}/ops",
            json={
                "op": {
                    "type": "place_blocks",
                    "construct_index": 0,
                    "blocks": [{"guid": METAL, "position": [3, 0, 0], "rotation_index": 0, "color_index": 0}],
                },
                "include_instances": False,
            },
        )
        assert op_r.status_code == 200
        e2 = client.post(
            f"/api/editor/{ws_id}/armor-raytrace",
            json={"mode": "single", "origin": [6, 0, 0], "direction": [-1, 0, 0]},
        )
        assert e2.status_code == 200
        assert e2.json()["air_gap_count"] == 1
        assert e2.json()["heat_stopped_by_airgap"] is True

        # Validation 400 & missing ID 404.
        assert (
            client.post(
                f"/api/blueprints/{bp_id}/armor-raytrace",
                json={"mode": "invalid"},
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/api/blueprints/{bp_id}/armor-raytrace",
                json={"mode": "single", "origin": [0, 0, 0], "direction": [0, 0, 0]},
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/api/editor/{ws_id}/armor-raytrace",
                content='{"mode": "broadside", "azimuth_deg": NaN}',
                headers={"content-type": "application/json"},
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/api/editor/{ws_id}/armor-raytrace",
                json={"mode": "broadside", "max_rays": 999},
            ).status_code
            == 400
        )
        assert client.post("/api/blueprints/missing/armor-raytrace", json={}).status_code == 404
        assert client.post("/api/editor/missing/armor-raytrace", json={}).status_code == 404


def test_real_blueprint_raytrace_smoke():
    if not DEFAULT_GAME_DIR.exists():
        pytest.skip("Local FtD Steam install not present")
    settings = Settings.from_env()
    files = discover_blueprint_files(settings.blueprint_dirs)
    if not files:
        pytest.skip("No local blueprints discovered")
    catalog = load_or_build_catalog(settings)
    loaded = parse_blueprint_file(sorted(files, key=lambda f: f["size_bytes"])[0]["path"], catalog)
    result = sweep_broadside_armor(loaded, azimuth_deg=90.0, elevation_deg=0.0, max_rays=8)
    assert result["is_engineering_estimate"] is True
    assert result["ray_count"] <= 8
    for ray in result["rays"]:
        assert len(ray["segments"]) <= MAX_SEGMENTS_PER_RAY
