"""Tier 1.5 verification tests: .obj mesh parsing, Armor Class heatmap, and user mod dirs."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ftd_cad.api import MAX_MESH_BATCH_GUIDS, create_app
from ftd_cad.blueprint import armour_color_for, parse_blueprint_file
from ftd_cad.catalog import CATALOG_SCHEMA_VERSION, Catalog, load_or_build_catalog
from ftd_cad.config import DEFAULT_GAME_DIR, Settings, discover_blueprint_files
from ftd_cad.meshes import clear_mesh_cache, load_mesh_geometry, parse_obj_text
from ftd_cad.rotations import blr_matrix, mat_apply

WEDGE_BACK_4M_GUID = "47e229d2-773e-42f4-b125-348970ffec3c"
WOOD_OFFSET_SLOPE_LEFT_1M_GUID = "9cf42e3c-1e19-4620-88a3-4e59dcd4959e"


def _first_local_blueprint() -> Path | None:
    discovered = discover_blueprint_files(Settings.from_env().blueprint_dirs)
    if not discovered:
        return None
    # Pick a medium-sized craft so multi-meter beams are present while parsing stays fast
    by_size = sorted(discovered, key=lambda entry: entry["size_bytes"])
    return Path(by_size[len(by_size) // 2]["path"])


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


@pytest.fixture(scope="module")
def real_catalog(tmp_path_factory: pytest.TempPathFactory) -> Catalog:
    if not DEFAULT_GAME_DIR.exists():
        pytest.skip("Local FtD Steam install not present")
    cache_path = tmp_path_factory.mktemp("ftd_tier15_cache") / "catalog.json"
    cat = Catalog.build(game_dir=DEFAULT_GAME_DIR, cache_path=cache_path)
    cat.save_cache(cache_path)
    return cat


def _assert_valid_mesh_geometry(geom: dict) -> None:
    positions = geom["positions"]
    normals = geom["normals"]
    indices = geom["indices"]
    vc = geom["vertex_count"]
    tc = geom["triangle_count"]

    assert vc > 0
    assert tc > 0
    assert len(positions) == 3 * vc
    assert len(normals) == 3 * vc
    assert len(indices) == 3 * tc
    assert all(math.isfinite(v) for v in positions)
    assert all(math.isfinite(v) for v in normals)
    assert all(0 <= idx < vc for idx in indices)

    for i in range(0, len(normals), 3):
        nx, ny, nz = normals[i], normals[i + 1], normals[i + 2]
        mag = math.sqrt(nx * nx + ny * ny + nz * nz)
        assert math.isclose(mag, 1.0, abs_tol=1e-2)


def test_real_catalog_mesh_resolution_and_cache_v2(real_catalog: Catalog) -> None:
    assert CATALOG_SCHEMA_VERSION >= 3
    status = real_catalog.status_dict()
    assert status["mesh_count"] == 1565
    assert status["resolved_mesh_count"] >= 1550
    assert status["mod_count"] >= 28
    assert status["extra_mod_item_count"] == 0

    reloaded = Catalog.load_cache(real_catalog.cache_path)
    assert reloaded.status_dict()["resolved_mesh_count"] == status["resolved_mesh_count"]
    assert reloaded.status_dict()["mod_count"] == status["mod_count"]
    assert len(reloaded.meshes) == len(real_catalog.meshes)
    wedge = reloaded.get_mesh(WEDGE_BACK_4M_GUID)
    assert wedge is not None and wedge.obj_path is not None
    assert wedge.scale == [1.0, 1.0, 1.0]

    # Metal beam (4m) should inherit or carry a resolved mesh_guid
    metal_beam_4m = reloaded.get("a7f5d8de-4882-4111-9d01-436493e5b2d8")
    assert metal_beam_4m is not None
    assert metal_beam_4m.mesh_guid is not None
    assert reloaded.get_mesh(metal_beam_4m.mesh_guid) is not None


def test_real_wedge_and_offset_slope_obj_parsing(real_catalog: Catalog) -> None:
    clear_mesh_cache()
    wedge_rec = real_catalog.get_mesh(WEDGE_BACK_4M_GUID)
    assert wedge_rec is not None and wedge_rec.obj_path is not None
    wedge = load_mesh_geometry(wedge_rec)
    assert wedge["mesh_guid"] == WEDGE_BACK_4M_GUID
    _assert_valid_mesh_geometry(wedge)

    zs = wedge["positions"][2::3]
    assert math.isclose(min(zs), -0.5, abs_tol=1e-3)
    assert math.isclose(max(zs), 3.5, abs_tol=1e-3)

    slope_rec = real_catalog.get_mesh(WOOD_OFFSET_SLOPE_LEFT_1M_GUID)
    assert slope_rec is not None and slope_rec.obj_path is not None
    slope = load_mesh_geometry(slope_rec)
    assert slope["mesh_guid"] == WOOD_OFFSET_SLOPE_LEFT_1M_GUID
    _assert_valid_mesh_geometry(slope)

    xs = slope["positions"][0::3]
    assert max(xs) >= 0.49
    assert min(xs) <= -0.49


def test_obj_parser_scaling_negative_mirror_ngons_and_flat_normals() -> None:
    # Single triangle on positive X/Y/Z face (no vn) -> flat face normal should be (+1, +1, +1)/sqrt(3)
    tri_obj = "\n".join(
        [
            "v 1.0 0.0 0.0",
            "v 0.0 1.0 0.0",
            "v 0.0 0.0 1.0",
            "f 1 2 3",
        ]
    )
    pos_geom = parse_obj_text(tri_obj, mesh_guid="g-pos", name="Pos", scale=(2.0, 1.0, 0.5))
    _assert_valid_mesh_geometry(pos_geom)
    assert pos_geom["positions"][:3] == [2.0, 0.0, 0.0]
    assert pos_geom["positions"][6:9] == [0.0, 0.0, 0.5]
    # Cross(((-2,1,0)) x ((-2,0,0.5))) = (0.5, 1.0, 2.0) -> normalized
    inv_len = 1.0 / math.sqrt(0.5**2 + 1.0**2 + 2.0**2)
    assert math.isclose(pos_geom["normals"][0], 0.5 * inv_len, abs_tol=1e-3)
    assert math.isclose(pos_geom["normals"][1], 1.0 * inv_len, abs_tol=1e-3)
    assert math.isclose(pos_geom["normals"][2], 2.0 * inv_len, abs_tol=1e-3)

    # Mirror in X: flips winding and negates X normal while staying outward-facing
    neg_geom = parse_obj_text(tri_obj, mesh_guid="g-neg", name="Neg", scale=(-1.0, 1.0, 1.0))
    _assert_valid_mesh_geometry(neg_geom)
    p0 = neg_geom["positions"][0:3]
    p1 = neg_geom["positions"][3:6]
    p2 = neg_geom["positions"][6:9]
    e1 = (p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
    e2 = (p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2])
    cross = (
        e1[1] * e2[2] - e1[2] * e2[1],
        e1[2] * e2[0] - e1[0] * e2[2],
        e1[0] * e2[1] - e1[1] * e2[0],
    )
    # Outward normal for mirrored triangle must have negative X, positive Y, positive Z
    assert cross[0] < 0 and cross[1] > 0 and cross[2] > 0
    assert neg_geom["normals"][0] < 0 and neg_geom["normals"][1] > 0 and neg_geom["normals"][2] > 0

    # Mirror in X with explicit vn also flips winding and inverse-transposes normals
    vn_obj = "\n".join(
        [
            "v 1 0 0",
            "v 0 1 0",
            "v 0 0 1",
            "vn 1 1 1",
            "f 1//1 2//1 3//1",
        ]
    )
    neg_vn = parse_obj_text(vn_obj, mesh_guid="g-neg-vn", name="NegVN", scale=(-1.0, 1.0, 1.0))
    _assert_valid_mesh_geometry(neg_vn)
    tri_pos = [
        neg_vn["positions"][3 * idx : 3 * idx + 3]
        for idx in neg_vn["indices"]
    ]
    assert tri_pos == [[-1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, 1.0, 0.0]]
    assert neg_vn["normals"][0] < 0 and neg_vn["normals"][1] > 0 and neg_vn["normals"][2] > 0

    # Zero-scale guard produces finite outputs
    zero_geom = parse_obj_text(vn_obj, mesh_guid="g-zero", name="Zero", scale=(0.0, 1.0, 1.0))
    assert all(math.isfinite(v) for v in zero_geom["positions"])
    assert all(math.isfinite(v) for v in zero_geom["normals"])

    # Quad + n-gon fan triangulation, negative indices, v/vt, v//vn, malformed line sentinel
    mixed_obj = "\n".join(
        [
            "v nan 0 0",          # malformed vertex #1 (sentinel, keeps subsequent indices stable!)
            "v 0 0 0",            # #2
            "v 1 0 0",            # #3
            "v 1 1 0",            # #4
            "v 0 1 0",            # #5
            "v 0 0 1",            # #6
            "f 2/1 3/2 4/3 5/4",  # quad -> 2 triangles (negative Z flat normal)
            "f -4 -3 -2 -1",      # references #3,#4,#5,#6 (quad -> 2 triangles)
            "f 1 2 3",            # references malformed sentinel -> skipped cleanly
        ]
    )
    mixed_geom = parse_obj_text(mixed_obj, mesh_guid="g-mix", name="Mix")
    _assert_valid_mesh_geometry(mixed_geom)
    assert mixed_geom["triangle_count"] == 4
    # Flat normals split vertices per triangle so crisp edges are preserved
    assert mixed_geom["vertex_count"] == 12


def test_armour_color_bands() -> None:
    assert armour_color_for(0.0) == (0.28, 0.32, 0.38)
    assert armour_color_for(-5.0) == (0.28, 0.32, 0.38)
    assert armour_color_for(1.0) == (0.76, 0.58, 0.36)
    assert armour_color_for(8.0) == (0.76, 0.58, 0.36)
    assert armour_color_for(9.0) == (0.84, 0.72, 0.34)
    assert armour_color_for(24.0) == (0.84, 0.72, 0.34)
    assert armour_color_for(25.0) == (0.44, 0.78, 0.86)
    assert armour_color_for(36.0) == (0.44, 0.78, 0.86)
    assert armour_color_for(37.0) == (0.28, 0.54, 0.88)
    assert armour_color_for(48.0) == (0.28, 0.54, 0.88)
    assert armour_color_for(49.0) == (0.86, 0.26, 0.44)
    assert armour_color_for(60.0) == (0.86, 0.26, 0.44)
    assert armour_color_for(61.0) == (0.70, 0.30, 0.96)


def test_real_blueprint_anchors_armour_and_mesh_palette(real_catalog: Catalog) -> None:
    sample_bp = _first_local_blueprint()
    if sample_bp is None or not sample_bp.exists():
        pytest.skip("No local blueprints discovered")

    loaded = parse_blueprint_file(sample_bp, real_catalog)
    inst = loaded.scene["instances"]
    n = inst["count"]
    assert len(inst["anchors"]) == 3 * n
    assert len(inst["armour_colors"]) == 3 * n
    assert len(inst["mesh_indices"]) == n
    palette = inst["mesh_palette"]
    assert palette[0] is None
    assert len(palette) > 1
    for m_guid in palette[1:]:
        rec = real_catalog.get_mesh(m_guid)
        assert rec is not None and rec.obj_path is not None
    assert all(0 <= idx < len(palette) for idx in inst["mesh_indices"])
    assert any(idx > 0 for idx in inst["mesh_indices"])

    # Confirm centers differs from anchors by R_blr @ local_center on multi-meter beams
    found_multi_meter = False
    for idx in range(n):
        c_idx = inst["construct_indices"][idx]
        b_idx = inst["block_indices"][idx]
        if c_idx != 0:
            continue
        rec = loaded.construct_blocks[c_idx][b_idx]
        item = real_catalog.get(rec.guid)
        if item is None or item.local_center == [0.0, 0.0, 0.0]:
            continue
        found_multi_meter = True
        anchor = inst["anchors"][3 * idx : 3 * idx + 3]
        center = inst["centers"][3 * idx : 3 * idx + 3]
        expected_offset = mat_apply(blr_matrix(rec.rotation_index), item.local_center)
        for axis in range(3):
            assert math.isclose(anchor[axis], float(rec.local_position[axis]), abs_tol=1e-6)
            assert math.isclose(center[axis] - anchor[axis], expected_offset[axis], abs_tol=1e-6)
    assert found_multi_meter


def test_real_mesh_api_endpoints_and_guards(real_catalog: Catalog) -> None:
    sample_bp = _first_local_blueprint()
    env_settings = Settings.from_env()
    if sample_bp is None or not sample_bp.exists() or not env_settings.blueprint_dirs:
        pytest.skip("No local blueprints discovered")

    settings = Settings(
        game_dir=DEFAULT_GAME_DIR,
        blueprint_dirs=env_settings.blueprint_dirs,
        catalog_cache_path=Path(real_catalog.cache_path),
        frontend_dist_dir=Path("/nonexistent/dist"),
    )
    client = TestClient(create_app(settings=settings, catalog=real_catalog))

    # Catalog status includes Tier 1.5 fields
    status = client.get("/api/catalog/status").json()
    assert status["resolved_mesh_count"] >= 1550
    assert status["mod_count"] >= 28
    assert status["extra_mod_item_count"] == 0

    # Single mesh endpoint
    res = client.get(f"/api/meshes/{WEDGE_BACK_4M_GUID}")
    assert res.status_code == 200
    _assert_valid_mesh_geometry(res.json())

    # Unknown GUID -> 404
    assert client.get("/api/meshes/00000000-0000-0000-0000-000000000000").status_code == 404

    # Unresolved .mesh (exists in catalog but .obj missing) -> 404
    unresolved = next((m.guid for m in real_catalog.meshes.values() if not m.obj_path), None)
    if unresolved:
        assert client.get(f"/api/meshes/{unresolved}").status_code == 404

    # Batch endpoint deduplicates and reports missing
    batch = client.post(
        "/api/meshes/batch",
        json={
            "guids": [
                WEDGE_BACK_4M_GUID,
                WEDGE_BACK_4M_GUID,
                WOOD_OFFSET_SLOPE_LEFT_1M_GUID,
                "missing-guid-123",
            ]
        },
    )
    assert batch.status_code == 200
    body = batch.json()
    assert set(body["meshes"].keys()) == {WEDGE_BACK_4M_GUID, WOOD_OFFSET_SLOPE_LEFT_1M_GUID}
    assert body["missing"] == ["missing-guid-123"]

    # Exceeding MAX_MESH_BATCH_GUIDS -> 400
    too_many = client.post("/api/meshes/batch", json={"guids": [f"g-{i}" for i in range(MAX_MESH_BATCH_GUIDS + 1)]})
    assert too_many.status_code == 400

    # Block detail exposes mesh_guid
    bp_scene = client.post("/api/blueprints/load", json={"path": str(sample_bp)}).json()
    detail = client.get(f"/api/blueprints/{bp_scene['blueprint_id']}/block/0/0").json()
    assert "mesh_guid" in detail


def test_user_mod_discovery_override_and_stale_cache_rebuild(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    game_dir = tmp_path / "game"
    mods_root = game_dir / "From_The_Depths_Data" / "StreamingAssets" / "Mods"
    core_dir = mods_root / "Core_Structural"

    base_guid = "aaaa0000-0000-4000-8000-000000000001"
    core_mesh_guid = "bbbb0000-0000-4000-8000-000000000001"
    new_mod_guid = "cccc0000-0000-4000-8000-000000000001"
    new_mod_mesh_guid = "dddd0000-0000-4000-8000-000000000001"
    dup_guid = "eeee0000-0000-4000-8000-000000000001"

    # Core item + mesh
    _write_json(
        core_dir / "Items" / "Base.item",
        {
            "ComponentId": {"Guid": base_guid, "Name": "Base Block"},
            "DisplayName": "Core Base Block",
            "Cost": {"Material": 5.0},
            "Weight": 1.0,
            "Health": 100.0,
            "ArmourClass": 20.0,
            "MeshReference": {"Reference": {"Guid": core_mesh_guid}, "IsValidReference": True},
        },
    )
    _write_json(
        core_dir / "Meshes" / "CoreCube.mesh",
        {
            "ComponentId": {"Guid": core_mesh_guid, "Name": "Core Cube"},
            "FilenameOrUrl": "cube.obj",
        },
    )
    (core_dir / "Assets").mkdir(parents=True, exist_ok=True)
    (core_dir / "Assets" / "cube.obj").write_text(
        "v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n",
        encoding="utf-8",
    )

    # ExampleMod and UI inside StreamingAssets/Mods must be skipped
    for ignored_name in ("ExampleMod", "UI"):
        _write_json(
            mods_root / ignored_name / "Items" / "Ignored.item",
            {
                "ComponentId": {"Guid": f"ignored-{ignored_name}", "Name": ignored_name},
                "DisplayName": ignored_name,
            },
        )

    # Non-Core mod directly inside StreamingAssets/Mods
    builtin_mod = mods_root / "CustomBuiltinMod"
    _write_json(
        builtin_mod / "Items" / "BuiltinCustom.item",
        {
            "ComponentId": {"Guid": "builtin-mod-guid-1", "Name": "Builtin Custom"},
            "DisplayName": "Builtin Custom",
            "Cost": {"Material": 12.0},
        },
    )

    # Auto-discovered <bp_dir>/Mods/<Mod> overrides Core base item
    bp_dir = tmp_path / "bp_root"
    bp_mod = bp_dir / "Mods" / "OverrideMod"
    _write_json(
        bp_mod / "Items" / "BaseOverride.item",
        {
            "ComponentId": {"Guid": base_guid, "Name": "Overridden Base"},
            "DisplayName": "Overridden Base Block",
            "Cost": {"Material": 99.0},
            "ArmourClass": 55.0,
            "MeshReference": {"Reference": {"Guid": core_mesh_guid}, "IsValidReference": True},
        },
    )

    # Explicit FTD_EXTRA_MOD_DIRS adds new item, new mesh, and ItemDup inheriting parent mesh
    extra_mod = tmp_path / "extra_mod"
    _write_json(
        extra_mod / "Items" / "Modded.item",
        {
            "ComponentId": {"Guid": new_mod_guid, "Name": "Modded Block"},
            "DisplayName": "Modded Block",
            "Cost": {"Material": 42.0},
            "ArmourClass": 65.0,
            "MeshReference": {"Reference": {"Guid": new_mod_mesh_guid}, "IsValidReference": True},
        },
    )
    _write_json(
        extra_mod / "ItemDup" / "ModdedDup.itemduplicateandmodify",
        {
            "ComponentId": {"Guid": dup_guid, "Name": "Modded Dup"},
            "DisplayName": "Modded Dup",
            "IdToDuplicate": {"Reference": {"Guid": new_mod_guid}, "IsValidReference": True},
            "CostWeightHealthScaling": 2.0,
        },
    )
    _write_json(
        extra_mod / "Meshes" / "ModTri.mesh",
        {
            "ComponentId": {"Guid": new_mod_mesh_guid, "Name": "Mod Tri"},
            "FilenameOrUrl": "sub/mod_tri.obj",
            "XImportScaleFactor": 2.0,
            "YImportScaleFactor": 1.0,
            "ZImportScaleFactor": 1.0,
        },
    )
    (extra_mod / "Assets" / "sub").mkdir(parents=True, exist_ok=True)
    (extra_mod / "Assets" / "sub" / "mod_tri.obj").write_text(
        "v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n",
        encoding="utf-8",
    )

    # Symlink (or NTFS junction on Windows) duplicate of extra_mod in FTD_EXTRA_MOD_DIRS must be deduplicated
    extra_mod_link = tmp_path / "extra_mod_link"
    try:
        extra_mod_link.symlink_to(extra_mod, target_is_directory=True)
    except OSError:
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(extra_mod), str(extra_mod_link))
        else:
            raise

    # Seed stale v1 cache file to verify auto-rebuild
    cache_path = tmp_path / "cache" / "catalog.json"
    _write_json(cache_path, {"schema_version": 1, "items": {}})

    monkeypatch.setenv("FTD_GAME_DIR", str(game_dir))
    monkeypatch.setenv("FTD_BLUEPRINT_DIRS", str(bp_dir))
    monkeypatch.setenv("FTD_EXTRA_MOD_DIRS", os.pathsep.join([str(extra_mod), str(extra_mod_link)]))
    monkeypatch.setenv("FTD_CATALOG_CACHE", str(cache_path))

    settings = Settings.from_env()
    assert len(settings.extra_mod_dirs) == 2  # extra_mod (deduped) + bp_dir/Mods

    cat = load_or_build_catalog(settings)
    assert cat.get("ignored-ExampleMod") is None
    assert cat.get("ignored-UI") is None
    assert cat.get("builtin-mod-guid-1") is not None

    overridden = cat.get(base_guid)
    assert overridden is not None
    assert overridden.display_name == "Overridden Base Block"
    assert math.isclose(overridden.cost, 99.0)

    modded = cat.get(new_mod_guid)
    assert modded is not None and modded.mesh_guid == new_mod_mesh_guid
    modded_dup = cat.get(dup_guid)
    assert modded_dup is not None and modded_dup.mesh_guid == new_mod_mesh_guid
    assert math.isclose(modded_dup.cost, 84.0)

    status = cat.status_dict()
    assert status["mod_count"] == 4  # Core_Structural + CustomBuiltinMod + OverrideMod + extra_mod
    assert status["extra_mod_item_count"] == 4  # builtin + overridden base + modded + dup
    assert status["resolved_mesh_count"] == 2

    # Confirm cache file was rewritten with current CATALOG_SCHEMA_VERSION
    saved = json.loads(cache_path.read_text(encoding="utf-8"))
    assert saved["schema_version"] == CATALOG_SCHEMA_VERSION


def test_mesh_offset_and_concave_ear_clipping_and_running_negative_indices(real_catalog: Catalog) -> None:
    from ftd_cad.meshes import parse_obj_text

    # 1. Verify real Core .mesh with non-zero XOffset (e.g. Rudder 4m) shifts X in Three.js (-ox)
    offset_meshes = [m for m in real_catalog.meshes.values() if any(abs(v) > 1e-6 for v in m.offset)]
    assert len(offset_meshes) >= 15, f"Expected >= 15 Core meshes with X/Y/ZOffset, found {len(offset_meshes)}"
    rudder = next((m for m in offset_meshes if "rudder 4m" in m.name.lower()), offset_meshes[0])
    geom = load_mesh_geometry(rudder)
    assert geom["triangle_count"] > 0
    xs = geom["positions"][0::3]
    # Rudder 4m has XOffset=1.5 -> shifted left in Three.js (-X_three) to align with SizePos.x=3
    if rudder.offset[0] > 0:
        assert min(xs) < -2.5

    # 2. Interleaved negative .obj indices must resolve against running counts, not EOF counts
    interleaved_obj = """
    v 0 0 0 # inline comment
    v 1 0 0
    v 0 1 0
    f -3 -2 -1 # triangle 1 uses first 3 verts
    v 10 0 0
    v 11 0 0
    v 10 1 0
    f -3 -2 -1
    """
    parsed = parse_obj_text(interleaved_obj, mesh_guid="neg-test", name="NegTest")
    assert parsed["triangle_count"] == 2
    xs_neg = parsed["positions"][0::3]
    assert min(xs_neg) == pytest.approx(0.0)
    assert max(xs_neg) == pytest.approx(11.0)

    # 3. Concave dart quad must triangulate inside the polygon (total area = 0.5, not > 0.5)
    dart_obj = """
    v 0 0 0
    v 2 0 0
    v 0.5 0.5 0
    v 0 2 0
    f 1 2 3 4
    """
    dart = parse_obj_text(dart_obj, mesh_guid="dart-test", name="DartTest")
    assert dart["triangle_count"] == 2
    pos = dart["positions"]
    idx = dart["indices"]
    total_area = 0.0
    for t in range(0, len(idx), 3):
        a, b, c = idx[t] * 3, idx[t + 1] * 3, idx[t + 2] * 3
        e1x, e1y = pos[b] - pos[a], pos[b + 1] - pos[a + 1]
        e2x, e2y = pos[c] - pos[a], pos[c + 1] - pos[a + 1]
        total_area += 0.5 * abs(e1x * e2y - e1y * e2x)
    # Exact area of dart (0,0)-(2,0)-(0.5,0.5)-(0,2) is 1.0
    assert total_area == pytest.approx(1.0, abs=1e-4)
