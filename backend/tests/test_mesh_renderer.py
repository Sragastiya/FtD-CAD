"""Adversarial unit tests for D19 Part 1: real .obj mesh rendering in 3D views & 2D slices."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from ftd_cad.blueprint import parse_blueprint_data
from ftd_cad.catalog import Catalog, CatalogItem, MeshRecord
from ftd_cad.linter import LintOptions, lint_blueprint
from ftd_cad.renderer import (
    VALID_ISO_CORNERS,
    VALID_RENDER_MODES,
    VALID_VIEW_MODES,
    render_slice_png,
    render_slice_png_with_meta,
    render_views_png,
    render_views_png_with_meta,
)
try:
    from tests._mesh_fixtures import (
        build_obj_from_ftd_tris,
        make_ftd_box_tris,
        make_slope_tris,
        make_triangle_corner_tris,
    )
except ImportError:
    from _mesh_fixtures import (  # type: ignore[no-redef]
        build_obj_from_ftd_tris,
        make_ftd_box_tris,
        make_slope_tris,
        make_triangle_corner_tris,
    )

PNG_SIG = b"\x89PNG\r\n\x1a\n"

CUBE_GUID = "11111111-aaaa-4aaa-8aaa-111111111111"
SLOPE_GUID = "22222222-bbbb-4bbb-8bbb-222222222222"
CORNER_GUID = "33333333-cccc-4ccc-8ccc-333333333333"
HEART_GUID = "44444444-dddd-4ddd-8ddd-444444444444"
AMMO_GUID = "55555555-eeee-4eee-8eee-555555555555"


def _decode(data: bytes) -> Image.Image:
    assert data.startswith(PNG_SIG)
    img = Image.open(io.BytesIO(data))
    img.load()
    return img


def _crop_canvas(img: Image.Image) -> bytes:
    """Strip header/legend chrome so pixel comparisons prove actual 3D/2D canvas differences."""
    w, h = img.size
    return img.crop((16, 44, w - 16, h - 40)).convert("RGB").tobytes()


def _make_render_catalog(tmp_path: Path, *, with_obj: bool = True) -> Catalog:
    cube = CatalogItem(
        guid=CUBE_GUID,
        display_name="Metal Block",
        raw_name="Metal Block",
        category="Core_Structural",
        category_label="Structural",
        material_group="Metal",
        category_color=[0.5, 0.55, 0.65],
        lod_color=[0.55, 0.60, 0.68, 1.0],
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
        lod_color=[0.75, 0.65, 0.45, 1.0],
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
    corner = CatalogItem(
        guid=CORNER_GUID,
        display_name="Metal Triangle Corner",
        raw_name="Metal Triangle Corner",
        category="Core_Structural",
        category_label="Structural",
        material_group="Metal",
        category_color=[0.5, 0.55, 0.65],
        lod_color=[0.75, 0.65, 0.45, 1.0],
        cost=2.0,
        weight=4.0,
        health=120.0,
        armour_class=40.0,
        size_neg=[0, 0, 0],
        size_pos=[0, 0, 0],
        local_center=[0.0, 0.0, 0.0],
        voxel_count=1,
        flags={"structural_component": True},
        attach_directions={"up": False, "down": True, "left": True, "right": False, "forwards": False, "back": True},
        mesh_guid="mesh-corner" if with_obj else None,
        is_full_opaque_box=False,
    )
    heart = CatalogItem(
        guid=HEART_GUID,
        display_name="AI Mainframe",
        raw_name="AI Mainframe",
        category="Core_AI",
        category_label="AI",
        material_group="AI",
        category_color=[0.95, 0.76, 0.20],
        lod_color=[0.20, 0.65, 0.85, 1.0],
        cost=50.0,
        weight=20.0,
        health=100.0,
        armour_class=10.0,
        size_neg=[0, 0, 0],
        size_pos=[0, 0, 0],
        local_center=[0.0, 0.0, 0.0],
        voxel_count=1,
        flags={"structural_component": False},
        attach_directions={"up": True, "down": True, "left": True, "right": True, "forwards": True, "back": True},
        class_name="AIMainframe",
        roles=["heart"],
        mesh_guid="mesh-cube" if with_obj else None,
        is_full_opaque_box=True,
    )
    ammo = CatalogItem(
        guid=AMMO_GUID,
        display_name="Ammo Box",
        raw_name="Ammo Box",
        category="Core_Resource",
        category_label="Resource",
        material_group="Resource",
        category_color=[0.75, 0.65, 0.20],
        lod_color=[0.75, 0.65, 0.20, 1.0],
        cost=20.0,
        weight=10.0,
        health=80.0,
        armour_class=5.0,
        size_neg=[0, 0, 0],
        size_pos=[0, 0, 0],
        local_center=[0.0, 0.0, 0.0],
        voxel_count=1,
        flags={"structural_component": False, "explosion_on_death": 1.0},
        attach_directions={"up": True, "down": True, "left": True, "right": True, "forwards": True, "back": True},
        class_name="AmmoBarrel",
        roles=["volatile", "volatile_explosive"],
        mesh_guid="mesh-cube" if with_obj else None,
        is_full_opaque_box=True,
    )

    meshes: dict[str, MeshRecord] = {}
    if with_obj:
        for m_guid, tris in (
            ("mesh-cube", make_ftd_box_tris()),
            ("mesh-slope", make_slope_tris(length_z=1, height_y=1.0)),
            ("mesh-corner", make_triangle_corner_tris()),
        ):
            p = tmp_path / f"{m_guid}.obj"
            p.write_text(build_obj_from_ftd_tris(tris), encoding="utf-8")
            meshes[m_guid] = MeshRecord(m_guid, m_guid, str(p), [1.0, 1.0, 1.0], "Synthetic", [0.0, 0.0, 0.0])

    return Catalog(
        items={it.guid: it for it in (cube, slope, corner, heart, ammo)},
        meshes=meshes,
        base_item_count=5,
        dup_item_count=0,
        mesh_count=len(meshes),
        game_dir="",
        cache_path="",
        built_at="",
    )


def _bp_from_blocks(
    blocks: list[tuple[int, tuple[int, int, int], int]],
    *,
    scs: list[dict[str, Any]] | None = None,
    name: str = "Mesh Render Test",
) -> dict[str, Any]:
    return {
        "FileModelVersion": {"Major": 1, "Minor": 0},
        "Name": name,
        "Version": 1,
        "SavedTotalBlockCount": len(blocks) + sum(len(sc.get("BlockIds") or []) for sc in (scs or [])),
        "SavedMaterialCost": 0,
        "ContainedMaterialCost": 0,
        "ItemDictionary": {
            "1": CUBE_GUID,
            "2": SLOPE_GUID,
            "3": CORNER_GUID,
            "4": HEART_GUID,
            "5": AMMO_GUID,
        },
        "Blueprint": {
            "GameVersion": "synthetic",
            "LocalPosition": "0,0,0",
            "LocalRotation": "0,0,0,1",
            "COL": ["0.72,0.58,0.36,1.0"],
            "BLP": [f"{p[0]},{p[1]},{p[2]}" for _, p, _ in blocks],
            "BLR": [r for _, _, r in blocks],
            "BlockIds": [bid for bid, _, _ in blocks],
            "BCI": [0] * len(blocks),
            "BlockCount": len(blocks),
            "TotalBlockCount": len(blocks),
            "SCs": scs or [],
        },
    }


def test_mesh_renderer_constants() -> None:
    assert set(("4view", "top", "bottom", "side", "left", "front", "back", "iso", "iso_all")).issubset(VALID_VIEW_MODES)
    assert VALID_ISO_CORNERS == ("bow_stbd", "bow_port", "stern_stbd", "stern_port")
    assert VALID_RENDER_MODES == ("auto", "mesh", "voxel")


def test_mesh_mode_distinguishes_opposite_slope_rotations_while_voxel_mode_is_blind(tmp_path: Path) -> None:
    """Core D19 regression proof: BLR=0 vs BLR=2 on a 1m slope MUST look visually distinct in mesh mode."""
    cat = _make_render_catalog(tmp_path, with_obj=True)
    bp_blr0 = parse_blueprint_data(_bp_from_blocks([(2, (0, 0, 0), 0)], name="Slope BLR0"), cat)
    bp_blr2 = parse_blueprint_data(_bp_from_blocks([(2, (0, 0, 0), 2)], name="Slope BLR2"), cat)

    # Voxel mode treats both 1x1x1 blocks identically in canvas pixels!
    vox0 = _decode(render_views_png(bp_blr0, views="iso", render_mode="voxel", catalog=cat, width=400, height=320))
    vox2 = _decode(render_views_png(bp_blr2, views="iso", render_mode="voxel", catalog=cat, width=400, height=320))
    assert _crop_canvas(vox0) == _crop_canvas(vox2)

    # Mesh mode (and default auto mode!) renders real rotated .obj triangles -> clearly distinct pixels!
    png0, meta0 = render_views_png_with_meta(bp_blr0, views="iso", render_mode="auto", catalog=cat, width=400, height=320)
    png2, meta2 = render_views_png_with_meta(bp_blr2, views="iso", render_mode="auto", catalog=cat, width=400, height=320)
    assert meta0["render_mode_used"] == "mesh"
    assert meta0["mesh_blocks_rendered"] >= 1
    assert meta2["render_mode_used"] == "mesh"
    assert _crop_canvas(_decode(png0)) != _crop_canvas(_decode(png2))


def test_render_mode_auto_fallback_and_mesh_without_catalog_error(tmp_path: Path) -> None:
    """auto falls back cleanly to voxel without catalog or meshes; explicit mesh without catalog raises ValueError."""
    cat_no_obj = _make_render_catalog(tmp_path, with_obj=False)
    bp = parse_blueprint_data(_bp_from_blocks([(2, (0, 0, 0), 0)]), cat_no_obj)

    _, meta_no_cat = render_views_png_with_meta(bp, views="iso", render_mode="auto", catalog=None, width=320, height=240)
    assert meta_no_cat["render_mode_used"] == "voxel"

    _, meta_no_obj = render_views_png_with_meta(bp, views="iso", render_mode="auto", catalog=cat_no_obj, width=320, height=240)
    assert meta_no_obj["render_mode_used"] == "voxel"

    with pytest.raises(ValueError, match="catalog"):
        render_views_png(bp, views="iso", render_mode="mesh", catalog=None, width=320, height=240)

    with pytest.raises(ValueError, match="catalog"):
        render_slice_png(bp, axis="y", coord=0, render_mode="mesh", catalog=None, width=320, height=240)


def test_all_new_view_modes_iso_corners_and_region_cropping(tmp_path: Path) -> None:
    """Verify iso_all, back/bottom/left, all 4 iso corners, region crop zoom, empty crop, and validation."""
    cat = _make_render_catalog(tmp_path, with_obj=True)
    blocks = [
        (1, (0, 0, 0), 0),
        (1, (1, 0, 0), 0),
        (2, (2, 0, 0), 1),
        (3, (0, 1, 0), 0),
        (1, (10, 0, 10), 0),
    ]
    bp = parse_blueprint_data(_bp_from_blocks(blocks, name="Multi View Craft"), cat)

    for view_mode in VALID_VIEW_MODES:
        png = render_views_png(bp, views=view_mode, catalog=cat, render_mode="auto", width=480, height=360)
        assert _decode(png).size == (480, 360)

    corner_canvases = set()
    for corner in VALID_ISO_CORNERS:
        png = render_views_png(bp, views="iso", iso_corner=corner, catalog=cat, render_mode="mesh", width=360, height=300)
        corner_canvases.add(_crop_canvas(_decode(png)))
    assert len(corner_canvases) == 4, "All 4 iso_corner angles must produce distinct projections"

    # Region crop zooms tightly onto (0..2, 0..1, 0..0), producing a distinct frame from full craft
    full_png = render_views_png(bp, views="iso", catalog=cat, render_mode="mesh", width=400, height=320)
    crop_png, crop_meta = render_views_png_with_meta(
        bp,
        views="iso",
        catalog=cat,
        render_mode="mesh",
        min_pos=[0, 0, 0],
        max_pos=[2, 1, 0],
        width=400,
        height=320,
    )
    assert crop_meta["region"] == {"min_pos": [0.0, 0.0, 0.0], "max_pos": [2.0, 1.0, 0.0]}
    assert _crop_canvas(_decode(crop_png)) != _crop_canvas(_decode(full_png))

    # Empty crop region must render cleanly without crashing
    empty_crop = render_views_png(
        bp,
        views="iso",
        catalog=cat,
        render_mode="mesh",
        min_pos=[50, 50, 50],
        max_pos=[55, 55, 55],
        width=400,
        height=320,
    )
    assert _decode(empty_crop).size == (400, 320)

    # Invalid partial or non-finite crop raises ValueError
    with pytest.raises(ValueError):
        render_views_png(bp, views="iso", catalog=cat, min_pos=[0, 0, 0], max_pos=None)
    with pytest.raises(ValueError):
        render_views_png(bp, views="iso", catalog=cat, min_pos=[float("nan"), 0, 0], max_pos=[1, 1, 1])


def test_slice_mesh_mode_distinguishes_upright_vs_inverted_slope_and_rotations(tmp_path: Path) -> None:
    """2D Y-slice in mesh mode must distinguish upright slope, inverted slope, and yawed slope."""
    cat = _make_render_catalog(tmp_path, with_obj=True)
    # Upright slope (BLR=0: sloped face +Y+Z) vs inverted slope (flipped upside down) vs yawed 180 (BLR=2)
    bp_up = parse_blueprint_data(_bp_from_blocks([(2, (0, 0, 0), 0)], name="Up"), cat)
    bp_yaw = parse_blueprint_data(_bp_from_blocks([(2, (0, 0, 0), 2)], name="Yaw"), cat)
    # Find a BLR that flips +Y -> -Y (inverted slope!)
    from ftd_cad.rotations import BLR_MATRICES, mat_apply

    inv_blr = next(i for i, m in enumerate(BLR_MATRICES) if mat_apply(m, (0, 1, 0)) == (0, -1, 0))
    bp_inv = parse_blueprint_data(_bp_from_blocks([(2, (0, 0, 0), inv_blr)], name="Inv"), cat)

    up_png, up_meta = render_slice_png_with_meta(bp_up, axis="y", coord=0, catalog=cat, render_mode="auto", width=360, height=300)
    yaw_png, _ = render_slice_png_with_meta(bp_yaw, axis="y", coord=0, catalog=cat, render_mode="auto", width=360, height=300)
    inv_png, _ = render_slice_png_with_meta(bp_inv, axis="y", coord=0, catalog=cat, render_mode="auto", width=360, height=300)

    assert up_meta["render_mode_used"] == "mesh"
    c_up = _crop_canvas(_decode(up_png))
    c_yaw = _crop_canvas(_decode(yaw_png))
    c_inv = _crop_canvas(_decode(inv_png))
    assert c_up != c_yaw, "Mesh Y-slice must distinguish BLR=0 vs BLR=2 slopes"
    assert c_up != c_inv, "Mesh Y-slice must distinguish upright vs inverted slopes"


def test_mesh_mode_preserves_buried_critical_lint_and_rotated_subconstruct(tmp_path: Path) -> None:
    """Buried Critical lint blocks must shine through opaque armor shell in mesh mode too."""
    cat = _make_render_catalog(tmp_path, with_obj=True)
    blocks: list[tuple[int, tuple[int, int, int], int]] = []
    for x in range(-2, 3):
        for y in range(-2, 3):
            for z in range(-2, 3):
                if (x, y, z) == (0, 0, 0):
                    blocks.append((4, (0, 0, 0), 0))  # Buried Heart
                elif (x, y, z) == (1, 0, 0):
                    blocks.append((5, (1, 0, 0), 0))  # Buried Ammo -> Critical!
                else:
                    blocks.append((1, (x, y, z), 0))
    # Add a rotated sub-construct (45 deg yaw) on top
    rot_sc = {
        "blueprintName": "Rotated Turret",
        "ItemNumber": 1,
        "PersistentSubObjectIndex": 1,
        "LocalPosition": "0,3,0",
        "LocalRotation": "0,0.3826834,0,0.9238795",
        "BLP": ["0,0,0", "0,0,1"],
        "BLR": [0, 0],
        "BlockIds": [1, 2],
        "BCI": [0, 0],
        "SCs": [],
    }
    bp = parse_blueprint_data(_bp_from_blocks(blocks, scs=[rot_sc], name="Armored Box"), cat)
    loaded_lint = lint_blueprint(bp, cat, LintOptions())
    assert loaded_lint.scene["summary"]["critical_count"] >= 1

    png, meta = render_views_png_with_meta(
        bp,
        views="iso",
        overlay="lint",
        loaded_lint=loaded_lint,
        catalog=cat,
        render_mode="mesh",
        width=480,
        height=360,
        show_legend=False,
    )
    assert meta["render_mode_used"] == "mesh"
    img = _decode(png)
    raw = img.crop((16, 44, 464, 344)).convert("RGB").tobytes()
    crit_red_px = sum(
        1 for i in range(0, len(raw), 3)
        if raw[i] >= 180 and raw[i + 1] <= 95 and raw[i + 2] <= 95
    )
    assert crit_red_px > 20, "Buried Critical lint highlight must remain visible in mesh mode"


def test_mesh_mode_diff_overlay_and_multivoxel_beam_sizing(tmp_path: Path) -> None:
    """Verify overlay='diff' renders green/red/amber in mesh mode and 1x1x4 beams span full 4m."""
    from ftd_cad.diff import diff_blueprints

    cat = _make_render_catalog(tmp_path, with_obj=True)
    beam_guid = "66666666-ffff-4fff-8fff-666666666666"
    beam_item = CatalogItem(
        guid=beam_guid,
        display_name="Metal Beam 4m",
        raw_name="Metal Beam 4m",
        category="Core_Structural",
        category_label="Structural",
        material_group="Metal",
        category_color=[0.5, 0.55, 0.65],
        lod_color=[0.55, 0.60, 0.68, 1.0],
        cost=20.0,
        weight=40.0,
        health=1200.0,
        armour_class=40.0,
        size_neg=[0, 0, 0],
        size_pos=[0, 0, 3],
        local_center=[0.0, 0.0, 1.5],
        voxel_count=4,
        flags={"structural_component": True},
        attach_directions={"up": True, "down": True, "left": True, "right": True, "forwards": True, "back": True},
        mesh_guid="mesh-cube",
        is_full_opaque_box=True,
    )
    cat.items[beam_guid] = beam_item

    anchors = [(1, (0, 0, 0), 0), (1, (0, 0, 1), 0), (1, (0, 0, 2), 0)]
    base_raw = _bp_from_blocks(anchors + [(2, (1, 0, 0), 0), (2, (-1, 0, 0), 0)], name="Diff Base")
    target_raw = _bp_from_blocks(anchors + [(2, (1, 0, 0), 2), (2, (2, 0, 0), 0)], name="Diff Target")
    bp_base = parse_blueprint_data(base_raw, cat)
    bp_target = parse_blueprint_data(target_raw, cat)
    loaded_diff = diff_blueprints(bp_base, bp_target, cat)

    diff_png, diff_meta = render_views_png_with_meta(
        bp_target,
        views="iso",
        overlay="diff",
        loaded_diff=loaded_diff,
        catalog=cat,
        render_mode="mesh",
        width=480,
        height=360,
        show_legend=False,
    )
    assert diff_meta["render_mode_used"] == "mesh"
    raw = _crop_canvas(_decode(diff_png))
    green_px = sum(1 for i in range(0, len(raw), 3) if raw[i + 1] >= 160 and raw[i] <= 90)
    red_px = sum(1 for i in range(0, len(raw), 3) if raw[i] >= 180 and raw[i + 1] <= 95 and raw[i + 2] <= 95)
    amber_px = sum(1 for i in range(0, len(raw), 3) if raw[i] >= 180 and raw[i + 1] >= 120 and raw[i + 2] <= 70)
    assert green_px > 20 and red_px > 20 and amber_px > 20

    # Verify 1x1x4 opaque beam renders distinctly from a 1x1x1 cube in side view
    raw_cube = _bp_from_blocks([(1, (0, 0, 0), 0)], name="Cube1m")
    raw_beam = _bp_from_blocks([(6, (0, 0, 0), 0)], name="Beam4m")
    raw_beam["ItemDictionary"]["6"] = beam_guid
    png_cube = render_views_png(parse_blueprint_data(raw_cube, cat), views="side", catalog=cat, render_mode="mesh", width=360, height=280)
    png_beam = render_views_png(parse_blueprint_data(raw_beam, cat), views="side", catalog=cat, render_mode="mesh", width=360, height=280)
    assert _crop_canvas(_decode(png_cube)) != _crop_canvas(_decode(png_beam))
