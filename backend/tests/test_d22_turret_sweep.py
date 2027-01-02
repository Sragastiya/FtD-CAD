"""Synthetic contract tests for D22 turret/spinblock sweep-collision checker."""

from __future__ import annotations

import math
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ftd_cad.api import create_app
from ftd_cad.blueprint import parse_blueprint_data, parse_blueprint_file
from ftd_cad.catalog import Catalog, CatalogItem, load_or_build_catalog
from ftd_cad.config import DEFAULT_GAME_DIR, Settings, discover_blueprint_files
from ftd_cad.editor import BlueprintWorkspace
from ftd_cad.turret_sweep import (
    MAX_COLLISION_RECORDS,
    MAX_SWEEP_SAMPLES,
    TurretSweepError,
    check_turret_sweep,
)

UNIT = "guid-d22-unit-block"
BEAM3X = "guid-d22-beam3-x"
DECO = "guid-d22-deco-block"


def _item(guid, name, sn, sp, voxel, *, roles=None):
    return CatalogItem(
        guid=guid, raw_name=name, display_name=name, category="Core_Structural",
        category_label="Core_Structural", material_group="Metal",
        category_color=[1.0, 1.0, 1.0], lod_color=[1.0, 1.0, 1.0],
        cost=1.0, weight=1.0, health=10.0, armour_class=5.0,
        size_neg=list(sn), size_pos=list(sp), local_center=[0.0, 0.0, 0.0],
        voxel_count=voxel, flags={}, attach_directions={},
        roles=list(roles or []), is_full_opaque_box=True,
    )


def _catalog():
    items = [
        _item(UNIT, "Metal Block", (0, 0, 0), (0, 0, 0), 1),
        _item(BEAM3X, "Metal Beam 3m X", (0, 0, 0), (2, 0, 0), 3),
        _item(DECO, "Metal Decoration", (0, 0, 0), (0, 0, 0), 1, roles=["decoration"]),
    ]
    return Catalog(
        items={it.guid: it for it in items},
        base_item_count=len(items), dup_item_count=0, mesh_count=0,
        game_dir="", cache_path="", built_at="",
    )


def _node(blocks, *, local_pos=(0.0, 0.0, 0.0), scs=None, name=None):
    """blocks: (guid, (x,y,z)) or (guid, (x,y,z), blr)."""
    catalog = _catalog()
    guid_to_id = {g: i + 1 for i, g in enumerate(catalog.items)}
    n = len(blocks)
    node = {
        "ItemNumber": 0,
        "BlockIds": [guid_to_id[b[0]] for b in blocks],
        "BLP": [f"{b[1][0]},{b[1][1]},{b[1][2]}" for b in blocks],
        "BLR": [b[2] if len(b) > 2 else 0 for b in blocks],
        "BCI": [0] * n,
        "BlockData": "", "BlockState": "0" * n,
        "BlockCount": n, "AliveCount": n, "TotalBlockCount": n,
        "COL": ["0,0,0,0"],
        "LocalPosition": f"{local_pos[0]},{local_pos[1]},{local_pos[2]}",
        "LocalRotation": "0,0,0,1",
        "PersistentSubObjectIndex": 0,
        "SCs": [] if scs is None else scs,
    }
    if name is not None:
        node["blueprintName"] = name
    return node


def _loaded(hull_blocks, scs=None):
    catalog = _catalog()
    guid_to_id = {g: i + 1 for i, g in enumerate(catalog.items)}
    root = _node(hull_blocks, scs=scs)
    raw = {
        "Name": "D22 Synthetic",
        "Version": 1,
        "ItemDictionary": {str(v): k for k, v in guid_to_id.items()},
        "SavedTotalBlockCount": 0, "SavedMaterialCost": 0.0,
        "ContainedMaterialCost": 0.0, "Blueprint": root,
    }
    return parse_blueprint_data(raw, catalog)


def _turret_node(blocks, *, local_pos=(0.0, 2.0, 0.0), scs=None, name="Turret"):
    return _node(blocks, local_pos=local_pos, scs=scs, name=name)


def _simple_loaded(hull_extra=(), turret_blocks=None):
    """Hull (deck + mount + extras) with one turret sub-construct at (0,2,0)."""
    hull = [
        (UNIT, (0, 0, 0)),   # 0 deck
        (UNIT, (0, 1, 0)),   # 1 mount socket (1m below pivot)
        *hull_extra,
    ]
    if turret_blocks is None:
        turret_blocks = [(UNIT, (0, 0, 0)), (UNIT, (0, 0, 3))]  # base idx0, barrel idx1
    return _loaded(hull, scs=[_turret_node(turret_blocks)])


def _arc_tuples(arcs):
    return [(a["start_deg"], a["end_deg"], a["span_deg"], a["peak_collision_voxels"]) for a in arcs]


def test_constants():
    assert MAX_SWEEP_SAMPLES == 720
    assert MAX_COLLISION_RECORDS == 500
    assert issubclass(TurretSweepError, ValueError)


def test_clear_full_360_turret():
    loaded = _simple_loaded()
    result = check_turret_sweep(loaded, construct_index=1)
    assert result["construct_index"] == 1
    assert result["moving_construct_indices"] == [1]
    assert result["obstacle_construct_indices"] == [0]
    assert result["sample_count"] == 72  # 360/5, endpoint 360 duplicates 0 -> excluded
    assert result["blocked_sample_count"] == 0
    assert result["clear_sample_count"] == 72
    assert result["blocked_arcs"] == []
    assert result["clear_arcs"] == [
        {"start_deg": 0.0, "end_deg": 360.0, "span_deg": 360.0,
         "peak_collision_voxels": 0, "sample_count": 72}
    ]
    assert result["unobstructed_pct"] == 100.0
    assert result["max_continuous_clear_arc_deg"] == 360.0
    assert result["is_full_360_clear"] is True
    assert result["worst_angle_deg"] is None
    assert result["worst_collision_voxels"] == 0
    assert result["collisions"] == [] and result["total_collisions"] == 0
    assert result["truncated"] is False
    assert len(result["angle_samples"]) == 72
    assert result["angle_samples"][0]["angle_deg"] == 0.0
    assert result["angle_samples"][-1]["angle_deg"] == 355.0


def test_starboard_wall_collision_exact_arcs():
    # Wall on +X (starboard) at radius 3, z = 1,0,-1 (hull indices 2,3,4).
    hull_extra = [(UNIT, (3, 2, 1)), (UNIT, (3, 2, 0)), (UNIT, (3, 2, -1))]
    loaded = _simple_loaded(hull_extra=hull_extra)
    result = check_turret_sweep(loaded, construct_index=1)
    assert result["sample_count"] == 72
    assert result["blocked_sample_count"] == 12
    # Barrel tip at local (0,0,3) rounds onto (3,2,z in -1..1) for 65..120 deg.
    assert _arc_tuples(result["blocked_arcs"]) == [(65.0, 120.0, 55.0, 1)]
    assert result["blocked_arcs"][0]["sample_count"] == 12
    # Clear arc wraps through 0 deg: 125 .. 60 (through 360/0).
    assert _arc_tuples(result["clear_arcs"]) == [(125.0, 60.0, 295.0, 0)]
    assert result["max_continuous_clear_arc_deg"] == 295.0
    assert result["is_full_360_clear"] is False
    assert result["worst_angle_deg"] == 65.0  # first angle attaining the peak (1)
    assert result["worst_collision_voxels"] == 1
    assert result["unobstructed_pct"] == pytest.approx(100.0 * 60 / 72)
    # Exact collision records: moving barrel block 1 hits hull blocks 2,3,4.
    assert result["total_collisions"] == 12
    assert result["truncated"] is False
    by_angle = {c["angle_deg"]: c for c in result["collisions"]}
    assert sorted(by_angle) == [float(a) for a in range(65, 121, 5)]
    assert by_angle[80.0] == {
        "angle_deg": 80.0, "moving_construct_index": 1, "moving_block_index": 1,
        "obstacle_construct_index": 0, "obstacle_block_index": 2, "world_voxel": [3, 2, 1],
    }
    assert by_angle[90.0]["obstacle_block_index"] == 3
    assert by_angle[90.0]["world_voxel"] == [3, 2, 0]
    assert by_angle[100.0]["obstacle_block_index"] == 4
    assert by_angle[100.0]["world_voxel"] == [3, 2, -1]
    assert all(c["moving_block_index"] == 1 for c in result["collisions"])


def test_partial_sweep_includes_both_endpoints():
    loaded = _simple_loaded(hull_extra=[(UNIT, (3, 2, 0))])  # hull idx2 starboard single
    result = check_turret_sweep(
        loaded, construct_index=1, min_angle_deg=0.0, max_angle_deg=90.0, step_deg=5.0
    )
    assert result["sample_count"] == 19  # 0,5,...,90 inclusive
    assert result["blocked_sample_count"] == 2  # 85 and 90 round onto (3,2,0)
    assert _arc_tuples(result["blocked_arcs"]) == [(85.0, 90.0, 5.0, 1)]
    assert _arc_tuples(result["clear_arcs"]) == [(0.0, 80.0, 80.0, 0)]
    assert result["is_full_360_clear"] is False


def test_wraparound_collision_crossing_0_360():
    # Single bow wall block at (0,2,3): barrel tip hits at 355, 0, 5 deg.
    loaded = _simple_loaded(hull_extra=[(UNIT, (0, 2, 3))])  # hull idx2
    result = check_turret_sweep(loaded, construct_index=1)
    assert result["blocked_sample_count"] == 3
    # One merged wrap arc: starts 355, ends (wrapped) 5.
    assert _arc_tuples(result["blocked_arcs"]) == [(355.0, 5.0, 10.0, 1)]
    assert result["blocked_arcs"][0]["sample_count"] == 3
    assert _arc_tuples(result["clear_arcs"]) == [(10.0, 350.0, 340.0, 0)]
    assert sorted(c["angle_deg"] for c in result["collisions"]) == [0.0, 5.0, 355.0]
    assert all(c["world_voxel"] == [0, 2, 3] for c in result["collisions"])
    assert all(c["obstacle_block_index"] == 2 for c in result["collisions"])


def test_nested_two_axis_child_subconstruct():
    # Azimuth turret (1) at (0,2,0); elevation child (2) at local (0,1,0)
    # with barrel at its local (0,0,3) -> world (0,3,3) at theta=0.
    elevation = _turret_node(
        [(UNIT, (0, 0, 0)), (UNIT, (0, 0, 3))], local_pos=(0.0, 1.0, 0.0), name="Elevation"
    )
    azimuth = _turret_node([(UNIT, (0, 0, 0))], scs=[elevation], name="Azimuth")
    hull = [
        (UNIT, (0, 0, 0)), (UNIT, (0, 1, 0)),       # 0 deck, 1 mount
        (UNIT, (3, 3, 1)), (UNIT, (3, 3, 0)), (UNIT, (3, 3, -1)),  # 2,3,4 starboard wall at y=3
    ]
    loaded = _loaded(hull, scs=[azimuth])
    assert len(loaded.construct_blocks) == 3

    result = check_turret_sweep(loaded, construct_index=1)
    assert result["moving_construct_indices"] == [1, 2]
    assert result["obstacle_construct_indices"] == [0]
    assert result["blocked_sample_count"] == 12
    assert _arc_tuples(result["blocked_arcs"]) == [(65.0, 120.0, 55.0, 1)]
    # Every collision is the elevation barrel (construct 2, block 1).
    assert all(c["moving_construct_index"] == 2 for c in result["collisions"])
    assert all(c["moving_block_index"] == 1 for c in result["collisions"])
    assert sorted(c["angle_deg"] for c in result["collisions"]) == [float(a) for a in range(65, 121, 5)]

    # Without descendants, the elevation barrel is neither moving nor an
    # obstacle, so the azimuth base alone sweeps clear.
    flat = check_turret_sweep(loaded, construct_index=1, include_descendants=False)
    assert flat["moving_construct_indices"] == [1]
    assert flat["blocked_sample_count"] == 0
    assert flat["is_full_360_clear"] is True


def test_multi_voxel_rotated_block_on_turret():
    # 3m beam along +X local from (1,0,0): local voxels x=1,2,3. Rotating
    # +90deg about Y maps +X -> -Z, so at 90deg tip voxels land on (0,2,-2)
    # and (0,2,-3); near 80/100deg only the x=2 voxel rounds onto (0,2,-2).
    hull_extra = [(UNIT, (0, 2, -2)), (UNIT, (0, 2, -3))]  # hull idx 2,3
    loaded = _simple_loaded(
        hull_extra=hull_extra,
        turret_blocks=[(BEAM3X, (1, 0, 0))],  # moving block 0 (3 voxels)
    )
    result = check_turret_sweep(loaded, construct_index=1)
    assert _arc_tuples(result["blocked_arcs"]) == [(80.0, 100.0, 20.0, 2)]
    assert result["worst_collision_voxels"] == 2
    assert result["worst_angle_deg"] == 85.0
    at90 = [c for c in result["collisions"] if c["angle_deg"] == 90.0]
    assert len(at90) == 2
    assert {tuple(c["world_voxel"]) for c in at90} == {(0, 2, -2), (0, 2, -3)}
    assert {c["obstacle_block_index"] for c in at90} == {2, 3}
    assert all(c["moving_block_index"] == 0 for c in result["collisions"])
    at80 = [c for c in result["collisions"] if c["angle_deg"] == 80.0]
    assert len(at80) == 1 and at80[0]["world_voxel"] == [0, 2, -2]


def test_include_siblings_true_vs_false():
    # Neighboring turret (construct 2) at (4,2,0) with a block reaching to
    # world (3,2,0) -- exactly where the target barrel tip arrives at 90deg.
    neighbor = _turret_node(
        [(UNIT, (0, 0, 0)), (UNIT, (-1, 0, 0))], local_pos=(4.0, 2.0, 0.0), name="Neighbor"
    )
    target = _turret_node([(UNIT, (0, 0, 0)), (UNIT, (0, 0, 3))])
    hull = [(UNIT, (0, 0, 0)), (UNIT, (0, 1, 0))]
    loaded = _loaded(hull, scs=[target, neighbor])
    assert len(loaded.construct_blocks) == 3

    with_sib = check_turret_sweep(loaded, construct_index=1, include_siblings=True)
    assert with_sib["obstacle_construct_indices"] == [0, 2]
    assert with_sib["blocked_sample_count"] == 3  # 85, 90, 95 -> (3,2,0)
    assert _arc_tuples(with_sib["blocked_arcs"]) == [(85.0, 95.0, 10.0, 1)]
    assert all(c["obstacle_construct_index"] == 2 for c in with_sib["collisions"])
    assert all(c["obstacle_block_index"] == 1 for c in with_sib["collisions"])
    assert all(c["world_voxel"] == [3, 2, 0] for c in with_sib["collisions"])

    without = check_turret_sweep(loaded, construct_index=1, include_siblings=False)
    assert without["obstacle_construct_indices"] == [0]
    assert without["blocked_sample_count"] == 0
    assert without["total_collisions"] == 0
    assert without["is_full_360_clear"] is True


def test_mount_clearance_excludes_mount_socket():
    # Turret block directly below the pivot at local (0,-1,0) sits on the
    # hull mount socket voxel (0,1,0), 1m from the pivot (0,2,0), at every
    # angle (it lies on the Y rotation axis).
    loaded = _simple_loaded(turret_blocks=[(UNIT, (0, -1, 0)), (UNIT, (0, 0, 3))])

    default = check_turret_sweep(loaded, construct_index=1)  # clearance 1.0
    assert default["mount_clearance_radius_m"] == 1.0
    assert default["blocked_sample_count"] == 0
    assert default["total_collisions"] == 0

    zero = check_turret_sweep(loaded, construct_index=1, mount_clearance_radius_m=0.0)
    assert zero["blocked_sample_count"] == 72
    assert zero["total_collisions"] == 72
    assert _arc_tuples(zero["blocked_arcs"]) == [(0.0, 360.0, 360.0, 1)]
    assert zero["clear_arcs"] == []
    assert zero["unobstructed_pct"] == 0.0
    assert zero["max_continuous_clear_arc_deg"] == 0.0
    assert zero["worst_angle_deg"] == 0.0
    assert all(c["moving_block_index"] == 0 for c in zero["collisions"])
    assert all(c["obstacle_block_index"] == 1 for c in zero["collisions"])  # mount socket
    assert all(c["world_voxel"] == [0, 1, 0] for c in zero["collisions"])


def test_decorations_skipped_unless_included():
    # Starboard deco block at (3,2,0): ignored by default on both sides.
    loaded = _simple_loaded(hull_extra=[(DECO, (3, 2, 0))])
    default = check_turret_sweep(loaded, construct_index=1)
    assert default["blocked_sample_count"] == 0
    included = check_turret_sweep(loaded, construct_index=1, include_decorations=True)
    assert included["blocked_sample_count"] == 3  # 85,90,95
    assert all(c["obstacle_block_index"] == 2 for c in included["collisions"])


def test_collision_records_are_bounded():
    # Every angle blocked by both the mount voxel (clearance 0) and resolves
    # through many samples: force >500 records with a denser step.
    loaded = _simple_loaded(turret_blocks=[(UNIT, (0, -1, 0)), (UNIT, (0, 0, 3))])
    result = check_turret_sweep(
        loaded, construct_index=1, step_deg=0.5, mount_clearance_radius_m=0.0
    )
    assert result["sample_count"] == 720
    assert result["total_collisions"] == 720
    assert len(result["collisions"]) == MAX_COLLISION_RECORDS
    assert result["truncated"] is True


@pytest.mark.parametrize("kwargs", [
    {"construct_index": 0},
    {"construct_index": -1},
    {"construct_index": 99},
    {"construct_index": True},
    {"construct_index": 1.0},
    {"construct_index": "1"},
    {"construct_index": 1, "min_angle_deg": float("nan")},
    {"construct_index": 1, "max_angle_deg": float("inf")},
    {"construct_index": 1, "step_deg": float("nan")},
    {"construct_index": 1, "step_deg": float("-inf")},
    {"construct_index": 1, "mount_clearance_radius_m": float("nan")},
    {"construct_index": 1, "axis": (0.0, float("nan"), 0.0)},
    {"construct_index": 1, "axis": (0.0, 0.0, 0.0)},
    {"construct_index": 1, "axis": (0.0, 1.0)},
    {"construct_index": 1, "axis": "y"},
    {"construct_index": 1, "axis": (True, 0.0, 0.0)},
    {"construct_index": 1, "step_deg": 0.4},
    {"construct_index": 1, "step_deg": 90.1},
    {"construct_index": 1, "min_angle_deg": 10.0, "max_angle_deg": 5.0},
    {"construct_index": 1, "mount_clearance_radius_m": -0.5},
    {"construct_index": 1, "include_siblings": 1},
    # 0..400 at 0.5deg needs 801 samples > 720.
    {"construct_index": 1, "min_angle_deg": 0.0, "max_angle_deg": 400.0, "step_deg": 0.5},
    # 0..360 at 0.5deg is exactly 720 (allowed, full-circle): use a wider
    # non-full span to exceed the cap instead.
    {"construct_index": 1, "min_angle_deg": -180.0, "max_angle_deg": 181.0, "step_deg": 0.5},
])
def test_invalid_inputs_raise_turret_sweep_error(kwargs):
    loaded = _simple_loaded()
    with pytest.raises(TurretSweepError):
        check_turret_sweep(loaded, **kwargs)


def test_boundary_inputs_are_accepted():
    loaded = _simple_loaded()
    # Exactly 720 samples on a full 360 sweep at the minimum step.
    result = check_turret_sweep(loaded, construct_index=1, step_deg=0.5)
    assert result["sample_count"] == 720
    # Maximum step / degenerate single-angle sweep.
    result2 = check_turret_sweep(
        loaded, construct_index=1, min_angle_deg=30.0, max_angle_deg=30.0, step_deg=90.0
    )
    assert result2["sample_count"] == 1
    assert result2["angle_samples"][0]["angle_deg"] == 30.0
    # Non-unit axis is normalized internally.
    result3 = check_turret_sweep(loaded, construct_index=1, axis=(0.0, 7.5, 0.0), step_deg=90.0)
    assert result3["axis"] == pytest.approx([0.0, 1.0, 0.0])
    for value in result3["axis"]:
        assert math.isfinite(value)


def _rest_env(tmp_path: Path):
    catalog = _catalog()
    loaded = _simple_loaded(hull_extra=[(UNIT, (3, 2, 1)), (UNIT, (3, 2, 0)), (UNIT, (3, 2, -1))])
    settings = Settings(
        game_dir=tmp_path / "game",
        blueprint_dirs=(tmp_path,),
        catalog_cache_path=tmp_path / "catalog.json",
        frontend_dist_dir=tmp_path / "dist",
    )
    app = create_app(settings=settings, catalog=catalog)
    state = app.state.ftd_cad
    state.cache_blueprint(loaded)
    workspace = BlueprintWorkspace.from_loaded(loaded, catalog)
    assert state.cache_workspace(workspace)
    return TestClient(app), loaded, workspace


def test_rest_blueprint_endpoint(tmp_path):
    client, loaded, _ws = _rest_env(tmp_path)

    bp_id = loaded.blueprint_id
    ok = client.post(
        f"/api/blueprints/{bp_id}/turret-sweep",
        json={"construct_index": 1, "step_deg": 5.0},
    )
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["construct_index"] == 1
    assert body["blocked_sample_count"] == 12
    assert body["blocked_arcs"][0]["start_deg"] == 65.0
    assert body["blocked_arcs"][0]["end_deg"] == 120.0

    # 404 for a missing blueprint id.
    assert client.post(
        "/api/blueprints/deadbeefcafe/turret-sweep", json={"construct_index": 1}
    ).status_code == 404

    # 400 for invalid construct / non-finite / excessive samples.
    assert client.post(
        f"/api/blueprints/{bp_id}/turret-sweep", json={"construct_index": 0}
    ).status_code == 400
    assert client.post(
        f"/api/blueprints/{bp_id}/turret-sweep", json={"construct_index": 99}
    ).status_code == 400
    assert client.post(
        f"/api/blueprints/{bp_id}/turret-sweep", json={"construct_index": True}
    ).status_code == 400
    # Non-finite floats must be sent as raw JSON tokens (httpx refuses them).
    assert client.post(
        f"/api/blueprints/{bp_id}/turret-sweep",
        content='{"construct_index": 1, "step_deg": NaN}',
        headers={"Content-Type": "application/json"},
    ).status_code == 400
    assert client.post(
        f"/api/blueprints/{bp_id}/turret-sweep",
        json={"construct_index": 1, "min_angle_deg": 0.0, "max_angle_deg": 400.0, "step_deg": 0.5},
    ).status_code == 400
    assert client.post(
        f"/api/blueprints/{bp_id}/turret-sweep",
        json={"construct_index": 1, "axis": [0.0, 0.0, 0.0]},
    ).status_code == 400


def test_rest_editor_endpoint(tmp_path):
    client, _loaded_bp, ws = _rest_env(tmp_path)

    ok = client.post(
        f"/api/editor/{ws.workspace_id}/turret-sweep",
        json={"construct_index": 1, "step_deg": 45.0},
    )
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["sample_count"] == 8
    assert body["blocked_sample_count"] == 1  # only 90deg lands on the wall centre voxel
    assert body["blocked_arcs"] == [
        {"start_deg": 90.0, "end_deg": 90.0, "span_deg": 0.0,
         "peak_collision_voxels": 1, "sample_count": 1}
    ]

    assert client.post(
        "/api/editor/no-such-workspace/turret-sweep", json={"construct_index": 1}
    ).status_code == 404
    assert client.post(
        f"/api/editor/{ws.workspace_id}/turret-sweep", json={"construct_index": 0}
    ).status_code == 400
    assert client.post(
        f"/api/editor/{ws.workspace_id}/turret-sweep",
        content='{"construct_index": 1, "mount_clearance_radius_m": Infinity}',
        headers={"Content-Type": "application/json"},
    ).status_code == 400


def test_real_blueprint_smoke_auto_skipped():
    settings = Settings.from_env()
    if not DEFAULT_GAME_DIR.exists():
        pytest.skip("Local From The Depths install not found")
    files = discover_blueprint_files(settings.blueprint_dirs)
    if not files:
        pytest.skip("No local blueprints discovered")
    catalog = load_or_build_catalog(settings)
    chosen = None
    for entry in sorted(files, key=lambda f: f["size_bytes"])[:40]:
        try:
            loaded = parse_blueprint_file(entry["path"], catalog)
        except Exception:
            continue
        if len(loaded.construct_blocks) > 1:
            chosen = loaded
            break
    if chosen is None:
        pytest.skip("No local blueprints with sub-constructs found")
    result = check_turret_sweep(chosen, construct_index=1, step_deg=45.0)
    assert result["sample_count"] == 8
    assert result["construct_index"] == 1
    assert 1 in result["moving_construct_indices"]
    assert 0 <= result["unobstructed_pct"] <= 100.0
    assert len(result["collisions"]) <= MAX_COLLISION_RECORDS
    assert result["total_collisions"] >= len(result["collisions"])
    for arc in result["blocked_arcs"] + result["clear_arcs"]:
        assert set(arc) >= {"start_deg", "end_deg", "span_deg", "peak_collision_voxels"}
        assert math.isfinite(arc["start_deg"]) and math.isfinite(arc["span_deg"])


def test_huge_angle_span_rejected_in_o1_before_allocation():
    import time

    loaded = _simple_loaded()
    t0 = time.perf_counter()
    with pytest.raises(TurretSweepError):
        check_turret_sweep(
            loaded,
            construct_index=1,
            min_angle_deg=0.0,
            max_angle_deg=1e12,
            step_deg=0.5,
        )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 50.0


def test_mount_clearance_zero_disables_pivot_exclusion():
    # Hull block placed directly at pivot (0, 2, 0) overlaps turret base at (0, 2, 0).
    loaded = _simple_loaded(hull_extra=[(UNIT, (0, 2, 0))])
    res_default = check_turret_sweep(loaded, construct_index=1, step_deg=90.0)
    assert res_default["blocked_sample_count"] == 0

    res_zero = check_turret_sweep(
        loaded,
        construct_index=1,
        step_deg=90.0,
        mount_clearance_radius_m=0.0,
    )
    assert res_zero["blocked_sample_count"] == 4
    assert all(c["world_voxel"] == [0, 2, 0] for c in res_zero["collisions"])

