"""Tier 5 headless Pillow PNG renderer tests (synthetic fixtures + optional real blueprint smoke)."""

from __future__ import annotations

import io
import json
import time
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from ftd_cad.blueprint import LoadedBlueprint, parse_blueprint_data, parse_blueprint_file
from ftd_cad.catalog import Catalog, load_or_build_catalog
from ftd_cad.config import DEFAULT_GAME_DIR, Settings, discover_blueprint_files
from ftd_cad.diff import LoadedDiff, diff_blueprints
from ftd_cad.linter import LintOptions, LoadedLint, lint_blueprint
from ftd_cad.renderer import (
    DEFAULT_SLICE_HEIGHT,
    DEFAULT_SLICE_WIDTH,
    DEFAULT_VIEWS_HEIGHT,
    DEFAULT_VIEWS_WIDTH,
    MAX_IMAGE_DIM,
    MIN_IMAGE_DIM,
    VALID_OVERLAYS,
    VALID_VIEW_MODES,
    render_slice_png,
    render_views_png,
)

PNG_SIG = b"\x89PNG\r\n\x1a\n"

WOOD = "aaaaaaaa-1111-4111-8111-111111111111"
METAL = "bbbbbbbb-2222-4222-8222-222222222222"
HEAVY_ARMOUR = "bbbbbbbb-2222-4222-8222-999999999999"
HEART = "cccccccc-3333-4333-8333-333333333333"
AMMO = "dddddddd-4444-4444-8444-444444444444"
TURRET_MOUNT = "11111111-7777-4777-8777-777777777777"
MIMIC = "22222222-8888-4888-8888-888888888888"

ITEM_IDS: dict[int, str] = {
    1: WOOD,
    2: METAL,
    3: HEAVY_ARMOUR,
    4: HEART,
    5: AMMO,
    6: TURRET_MOUNT,
    7: MIMIC,
}


def _make_item(
    guid: str,
    name: str,
    *,
    ac: float,
    class_name: str = "",
    structural: bool = False,
    lod_color: str = "0.45,0.50,0.55,1",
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
        "LowLevelOfDetailColor": lod_color,
        "SizeInfo": {
            "SizePos": {"x": size_pos[0], "y": size_pos[1], "z": size_pos[2]},
            "SizeNeg": {"x": size_neg[0], "y": size_neg[1], "z": size_neg[2]},
            "VolumeFactor": sx * sy * sz,
            "ArrayPositionsUsed": sx * sy * sz,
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
            "ExplosionOnDeath": 0,
            "Flammability": 0,
        },
    }


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


@pytest.fixture(scope="module")
def synth_catalog(tmp_path_factory: pytest.TempPathFactory) -> Catalog:
    root = tmp_path_factory.mktemp("tier5_renderer_mods")
    mods = root / "Mods"
    _write_json(
        mods / "Core_Structural" / "wood.item",
        _make_item(WOOD, "Wood Block", ac=8.0, structural=True, lod_color="0.60,0.45,0.30,1"),
    )
    _write_json(
        mods / "Core_Structural" / "metal.item",
        _make_item(METAL, "Metal Block", ac=40.0, structural=True, lod_color="0.38,0.42,0.48,1"),
    )
    _write_json(
        mods / "Core_Structural" / "heavy.item",
        _make_item(HEAVY_ARMOUR, "Heavy Armour Block", ac=60.0, structural=True, lod_color="0.25,0.25,0.30,1"),
    )
    _write_json(
        mods / "Core_Ai" / "mainframe.item",
        _make_item(HEART, "AI Mainframe", ac=10.0, class_name="AIMainframe", lod_color="0.20,0.65,0.85,1"),
    )
    _write_json(
        mods / "Core_Resources" / "ammo.item",
        _make_item(AMMO, "Ammo Box", ac=5.0, class_name="AmmoBarrel", lod_color="0.75,0.65,0.20,1"),
    )
    _write_json(
        mods / "Core_Turrets" / "turret.item",
        _make_item(TURRET_MOUNT, "One Axis Turret", ac=25.0, class_name="TurretBlock", lod_color="0.50,0.50,0.50,1"),
    )
    _write_json(
        mods / "Core_Decoration" / "mimic.item",
        _make_item(MIMIC, "Mimic Block", ac=0.0, class_name="Mimic", lod_color="0.80,0.30,0.80,1"),
    )
    return Catalog.build(mods_dir=mods, cache_path=root / "catalog.json")


def _make_bp_raw(
    blocks: list[tuple[int, tuple[int, int, int]]],
    *,
    scs: list[dict[str, Any]] | None = None,
    name: str = "Synthetic Ship",
    palette: list[str] | None = None,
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
            "COL": palette or ["0.45,0.52,0.60,0.8"],
            "BLP": [f"{p[0]},{p[1]},{p[2]}" for _, p in blocks],
            "BLR": [0] * len(blocks),
            "BlockIds": [bid for bid, _ in blocks],
            "BCI": [0] * len(blocks),
            "BlockCount": len(blocks),
            "TotalBlockCount": len(blocks),
            "SCs": scs or [],
        },
    }


def _decode_png(data: bytes) -> Image.Image:
    assert data.startswith(PNG_SIG), "Output bytes must begin with valid PNG signature"
    img = Image.open(io.BytesIO(data))
    img.load()
    return img


def _count_pixels(img: Image.Image, predicate, *, crop_box: tuple[int, int, int, int] | None = None) -> int:
    region = img.crop(crop_box) if crop_box is not None else img
    raw = region.convert("RGB").tobytes()
    return sum(1 for i in range(0, len(raw), 3) if predicate((raw[i], raw[i + 1], raw[i + 2])))


@pytest.fixture(scope="module")
def sample_scene(synth_catalog: Catalog) -> tuple[LoadedBlueprint, LoadedBlueprint, LoadedDiff, LoadedLint]:
    # Build a small 5x3x5 hull with wood, metal, heavy armour, exposed heart, ammo next to heart, mimic, and turret subconstruct
    base_blocks: list[tuple[int, tuple[int, int, int]]] = []
    for x in range(-2, 3):
        for z in range(-2, 3):
            bid = 2 if abs(x) == 2 else (3 if z == 2 else 1)
            base_blocks.append((bid, (x, 0, z)))
    # Upper deck with heart + adjacent ammo (critical vulnerability) + mimic decoration
    base_blocks.append((4, (0, 1, 0)))   # Heart
    base_blocks.append((5, (1, 1, 0)))   # Ammo next to heart -> Critical + Exposed
    base_blocks.append((2, (-1, 1, 0)))  # Metal block
    base_blocks.append((7, (0, 1, 2)))   # Mimic decoration
    # Block to be removed in target
    base_blocks.append((1, (-2, 1, -2)))

    turret_sc = {
        "blueprintName": "Deck Turret",
        "ItemNumber": 6,
        "PersistentSubObjectIndex": 1,
        "LocalPosition": "0,2,0",
        "LocalRotation": "0,0,0,1",
        "BLP": ["0,0,0", "0,0,1", "0,0,2"],
        "BLR": [0, 0, 0],
        "BlockIds": [2, 2, 3],
        "BCI": [0, 0, 0],
        "SCs": [],
    }

    target_blocks = [item for item in base_blocks if item != (1, (-2, 1, -2))]
    # Modify (-1, 1, 0) from Metal (2) to Heavy Armour (3)
    target_blocks = [
        (3, pos) if pos == (-1, 1, 0) else (bid, pos)
        for bid, pos in target_blocks
    ]
    # Add a new block at (2, 1, 2)
    target_blocks.append((3, (2, 1, 2)))

    bp_base = parse_blueprint_data(_make_bp_raw(base_blocks, scs=[turret_sc], name="Base Hull"), synth_catalog)
    bp_target = parse_blueprint_data(_make_bp_raw(target_blocks, scs=[turret_sc], name="Target Hull"), synth_catalog)
    loaded_diff = diff_blueprints(bp_base, bp_target, synth_catalog)
    loaded_lint = lint_blueprint(bp_target, synth_catalog, LintOptions())
    return bp_base, bp_target, loaded_diff, loaded_lint


def test_contract_constants() -> None:
    assert MIN_IMAGE_DIM == 128
    assert MAX_IMAGE_DIM == 2048
    assert DEFAULT_SLICE_WIDTH == 960
    assert DEFAULT_SLICE_HEIGHT == 720
    assert DEFAULT_VIEWS_WIDTH == 1280
    assert DEFAULT_VIEWS_HEIGHT == 960
    assert VALID_OVERLAYS == ("paint", "armour", "category", "diff", "lint")
    assert VALID_VIEW_MODES == ("4view", "top", "bottom", "side", "left", "front", "back", "iso", "iso_all")


@pytest.mark.parametrize("axis", ["x", "y", "z"])
@pytest.mark.parametrize("overlay", VALID_OVERLAYS)
def test_render_slice_all_axes_and_overlays(
    sample_scene: tuple[LoadedBlueprint, LoadedBlueprint, LoadedDiff, LoadedLint],
    axis: str,
    overlay: str,
) -> None:
    _base, target, loaded_diff, loaded_lint = sample_scene
    png = render_slice_png(
        target,
        axis=axis,
        coord=0,
        overlay=overlay,
        loaded_diff=loaded_diff if overlay == "diff" else None,
        loaded_lint=loaded_lint if overlay == "lint" else None,
        width=480,
        height=360,
    )
    img = _decode_png(png)
    assert img.size == (480, 360)


@pytest.mark.parametrize("views", VALID_VIEW_MODES)
@pytest.mark.parametrize("overlay", VALID_OVERLAYS)
def test_render_views_all_modes_and_overlays(
    sample_scene: tuple[LoadedBlueprint, LoadedBlueprint, LoadedDiff, LoadedLint],
    views: str,
    overlay: str,
) -> None:
    _base, target, loaded_diff, loaded_lint = sample_scene
    png = render_views_png(
        target,
        views=views,
        overlay=overlay,
        loaded_diff=loaded_diff if overlay == "diff" else None,
        loaded_lint=loaded_lint if overlay == "lint" else None,
        width=640,
        height=480,
    )
    img = _decode_png(png)
    assert img.size == (640, 480)


def test_default_dimensions_and_minimum_dimensions(
    sample_scene: tuple[LoadedBlueprint, LoadedBlueprint, LoadedDiff, LoadedLint],
) -> None:
    _base, target, _diff, _lint = sample_scene

    slice_default = _decode_png(render_slice_png(target))
    assert slice_default.size == (DEFAULT_SLICE_WIDTH, DEFAULT_SLICE_HEIGHT)

    views_default = _decode_png(render_views_png(target))
    assert views_default.size == (DEFAULT_VIEWS_WIDTH, DEFAULT_VIEWS_HEIGHT)

    slice_min = _decode_png(render_slice_png(target, width=MIN_IMAGE_DIM, height=MIN_IMAGE_DIM))
    assert slice_min.size == (MIN_IMAGE_DIM, MIN_IMAGE_DIM)

    views_min = _decode_png(render_views_png(target, views="4view", width=MIN_IMAGE_DIM, height=MIN_IMAGE_DIM))
    assert views_min.size == (MIN_IMAGE_DIM, MIN_IMAGE_DIM)


def test_empty_blueprint_and_empty_slice_render_gracefully(synth_catalog: Catalog) -> None:
    empty_bp = parse_blueprint_data(_make_bp_raw([], name="Empty Craft"), synth_catalog)
    empty_diff = diff_blueprints(empty_bp, empty_bp, synth_catalog)
    empty_lint = lint_blueprint(empty_bp, synth_catalog)

    for overlay in VALID_OVERLAYS:
        png_slice = render_slice_png(
            empty_bp,
            axis="y",
            coord=0,
            overlay=overlay,
            loaded_diff=empty_diff if overlay == "diff" else None,
            loaded_lint=empty_lint if overlay == "lint" else None,
            width=320,
            height=240,
        )
        assert _decode_png(png_slice).size == (320, 240)

    for mode in VALID_VIEW_MODES:
        png_views = render_views_png(empty_bp, views=mode, width=320, height=240)
        assert _decode_png(png_views).size == (320, 240)

    # Non-empty blueprint sliced at an empty plane (Y=99)
    non_empty = parse_blueprint_data(_make_bp_raw([(2, (0, 0, 0))], name="Single Block"), synth_catalog)
    png_empty_plane = render_slice_png(non_empty, axis="y", coord=99, width=320, height=240)
    assert _decode_png(png_empty_plane).size == (320, 240)


def test_construct_filtering_and_decoration_toggle(
    sample_scene: tuple[LoadedBlueprint, LoadedBlueprint, LoadedDiff, LoadedLint],
) -> None:
    _base, target, _diff, _lint = sample_scene

    all_views = render_views_png(target, views="side", width=400, height=300)
    hull_only = render_views_png(target, views="side", construct_index=0, width=400, height=300)
    turret_only = render_views_png(target, views="side", construct_index=1, width=400, height=300)

    assert _decode_png(hull_only).size == (400, 300)
    assert _decode_png(turret_only).size == (400, 300)
    assert hull_only != all_views
    assert turret_only != hull_only

    # Decoration toggle on Y=1 slice (contains Mimic at (0, 1, 2))
    with_dec = render_slice_png(target, axis="y", coord=1, include_decorations=True, width=400, height=300)
    no_dec = render_slice_png(target, axis="y", coord=1, include_decorations=False, width=400, height=300)
    assert with_dec != no_dec


def test_overlay_pixel_color_semantics(
    sample_scene: tuple[LoadedBlueprint, LoadedBlueprint, LoadedDiff, LoadedLint],
) -> None:
    _base, target, loaded_diff, loaded_lint = sample_scene
    # Crop out header (top 36px) and legend (bottom 32px) so assertions prove actual voxel canvas colors!
    canvas_box = (20, 44, 620, 436)

    # 1. Armour overlay vs Paint overlay: Heavy Armour AC=60 renders magenta/crimson (R>180, B>80, G<100)
    paint_img = _decode_png(render_slice_png(target, axis="y", coord=0, overlay="paint", width=640, height=480, show_legend=False))
    armour_img = _decode_png(render_slice_png(target, axis="y", coord=0, overlay="armour", width=640, height=480, show_legend=False))
    cat_img = _decode_png(render_slice_png(target, axis="y", coord=0, overlay="category", width=640, height=480, show_legend=False))

    assert paint_img.tobytes() != armour_img.tobytes()
    assert armour_img.tobytes() != cat_img.tobytes()

    heavy_magenta_px = _count_pixels(
        armour_img,
        lambda px: px[0] >= 190 and px[1] <= 90 and px[2] >= 90,
        crop_box=canvas_box,
    )
    metal_blue_px = _count_pixels(
        armour_img,
        lambda px: px[2] >= 190 and px[0] <= 100 and px[1] >= 110,
        crop_box=canvas_box,
    )
    assert heavy_magenta_px > 50, "Armour overlay must paint Heavy Armour AC=60 magenta/crimson cells"
    assert metal_blue_px > 50, "Armour overlay must paint Metal AC=40 blue cells"

    # 2. Diff overlay on Y=1 slice (has Added (2,1,2), Removed (-2,1,-2), Modified (-1,1,0))
    diff_slice_img = _decode_png(
        render_slice_png(
            target,
            axis="y",
            coord=1,
            overlay="diff",
            loaded_diff=loaded_diff,
            width=640,
            height=480,
            show_legend=False,
        )
    )
    green_added = _count_pixels(diff_slice_img, lambda px: px[1] >= 190 and px[0] <= 80, crop_box=canvas_box)
    red_removed = _count_pixels(diff_slice_img, lambda px: px[0] >= 210 and px[1] <= 95 and px[2] <= 100, crop_box=canvas_box)
    amber_modified = _count_pixels(diff_slice_img, lambda px: px[0] >= 220 and px[1] >= 160 and px[2] <= 70, crop_box=canvas_box)

    assert green_added > 50, "Diff slice must paint bright green Added pixels"
    assert red_removed > 50, "Diff slice must paint bright red Removed pixels"
    assert amber_modified > 50, "Diff slice must paint bright amber Modified pixels"

    # 3. Diff overlay in 4view & iso also shows bright green/red/amber
    diff_views_img = _decode_png(
        render_views_png(
            target,
            views="4view",
            overlay="diff",
            loaded_diff=loaded_diff,
            width=640,
            height=480,
            show_legend=False,
        )
    )
    assert _count_pixels(diff_views_img, lambda px: px[1] >= 160 and px[0] <= 80, crop_box=canvas_box) > 30
    assert _count_pixels(diff_views_img, lambda px: px[0] >= 190 and px[1] <= 90 and px[2] <= 95, crop_box=canvas_box) > 30
    assert _count_pixels(diff_views_img, lambda px: px[0] >= 190 and px[1] >= 130 and px[2] <= 65, crop_box=canvas_box) > 30

    # 4. Lint overlay shows bright Critical red pixels
    lint_slice_img = _decode_png(
        render_slice_png(
            target,
            axis="y",
            coord=1,
            overlay="lint",
            loaded_lint=loaded_lint,
            width=640,
            height=480,
            show_legend=False,
        )
    )
    crit_red = _count_pixels(lint_slice_img, lambda px: px[0] >= 210 and px[1] <= 95 and px[2] <= 100, crop_box=canvas_box)
    assert crit_red > 50, "Lint slice must paint bright red Critical pixels"


def test_buried_occluded_lint_critical_shines_through_in_3d_views(synth_catalog: Catalog) -> None:
    """An internal occluded Critical vulnerability inside a solid 5x5x5 armor shell must NOT be culled."""
    blocks: list[tuple[int, tuple[int, int, int]]] = []
    for x in range(-2, 3):
        for y in range(-2, 3):
            for z in range(-2, 3):
                if (x, y, z) == (0, 0, 0):
                    blocks.append((4, (0, 0, 0)))  # Heart completely buried inside 5x5x5 metal shell
                elif (x, y, z) == (1, 0, 0):
                    blocks.append((5, (1, 0, 0)))  # Ammo directly adjacent to buried heart -> VOLATILE_NEXT_TO_HEART (Critical!)
                else:
                    blocks.append((2, (x, y, z)))  # Solid metal shell

    bp = parse_blueprint_data(_make_bp_raw(blocks, name="Armored Box"), synth_catalog)
    loaded_lint = lint_blueprint(bp, synth_catalog, LintOptions())
    assert loaded_lint.scene["summary"]["critical_count"] >= 1

    # Confirm the buried block really was marked occluded in the blueprint!
    occ = bp.scene["instances"]["occluded_flags"]
    assert any(flag == 1 for flag in occ)

    canvas_box = (16, 44, 624, 440)
    for mode in ("top", "side", "front", "iso", "4view"):
        img = _decode_png(
            render_views_png(
                bp,
                views=mode,
                overlay="lint",
                loaded_lint=loaded_lint,
                width=640,
                height=480,
                show_legend=False,
            )
        )
        red_px = _count_pixels(img, lambda px: px[0] >= 180 and px[1] <= 80 and px[2] <= 85, crop_box=canvas_box)
        assert red_px > 10, f"Buried Critical vulnerability must remain visible in views={mode!r}"


def test_com_crosshair_appears_on_nearby_slice(synth_catalog: Catalog) -> None:
    # Symmetric 3x1x3 slab at Y=0 -> CoM is exactly (0, 0, 0)
    blocks = [(2, (x, 0, z)) for x in range(-1, 2) for z in range(-1, 2)]
    bp = parse_blueprint_data(_make_bp_raw(blocks, name="Flat Slab"), synth_catalog)

    img_at_com = _decode_png(
        render_slice_png(bp, axis="y", coord=0, overlay="paint", width=480, height=360, show_legend=False)
    )
    # CoM crosshair uses bright cyan (56, 232, 255)
    cyan_px = _count_pixels(
        img_at_com,
        lambda px: px[0] <= 80 and px[1] >= 210 and px[2] >= 230,
        crop_box=(30, 40, 450, 330),
    )
    assert cyan_px > 20, "CoM crosshair cyan pixels should appear when CoM is within 1.0m of slice"


def test_validation_error_guards(
    sample_scene: tuple[LoadedBlueprint, LoadedBlueprint, LoadedDiff, LoadedLint],
) -> None:
    _base, target, _diff, _lint = sample_scene

    # Invalid dimensions
    for bad_w, bad_h in [
        (MIN_IMAGE_DIM - 1, 512),
        (512, MIN_IMAGE_DIM - 1),
        (MAX_IMAGE_DIM + 1, 512),
        (512, MAX_IMAGE_DIM + 1),
        (True, 512),
        (512, False),
    ]:
        with pytest.raises(ValueError):
            render_slice_png(target, width=bad_w, height=bad_h)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            render_views_png(target, width=bad_w, height=bad_h)  # type: ignore[arg-type]

    # Invalid overlay
    with pytest.raises(ValueError):
        render_slice_png(target, overlay="invalid_overlay")
    with pytest.raises(ValueError):
        render_views_png(target, overlay="invalid_overlay")

    # Invalid axis / coord
    with pytest.raises(ValueError):
        render_slice_png(target, axis="w")
    with pytest.raises(ValueError):
        render_slice_png(target, coord=True)  # type: ignore[arg-type]

    # Invalid views mode
    with pytest.raises(ValueError):
        render_views_png(target, views="perspective")

    # Missing required loaded_diff / loaded_lint
    with pytest.raises(ValueError):
        render_slice_png(target, overlay="diff", loaded_diff=None)
    with pytest.raises(ValueError):
        render_views_png(target, overlay="diff", loaded_diff=None)
    with pytest.raises(ValueError):
        render_slice_png(target, overlay="lint", loaded_lint=None)
    with pytest.raises(ValueError):
        render_views_png(target, overlay="lint", loaded_lint=None)

    # Construct index bounds
    with pytest.raises(IndexError):
        render_slice_png(target, construct_index=-1)
    with pytest.raises(IndexError):
        render_slice_png(target, construct_index=99)
    with pytest.raises(IndexError):
        render_views_png(target, construct_index=99)
    with pytest.raises(ValueError):
        render_views_png(target, construct_index=True)  # type: ignore[arg-type]


def test_real_blueprint_smoke_render_and_performance() -> None:
    """Smoke render real local blueprints (smallest & largest) if Steam install and saves exist."""
    if not DEFAULT_GAME_DIR.exists():
        pytest.skip("Local FtD Steam install not present")
    settings = Settings.from_env()
    discovered = discover_blueprint_files(settings.blueprint_dirs)
    if not discovered:
        pytest.skip("No local .blueprint files discovered")

    catalog = load_or_build_catalog(settings)
    by_size = sorted(discovered, key=lambda entry: entry["size_bytes"])
    sample_paths = [Path(by_size[0]["path"])]
    if len(by_size) > 1:
        sample_paths.append(Path(by_size[-1]["path"]))

    for bp_path in sample_paths:
        loaded = parse_blueprint_file(bp_path, catalog)
        bounds_min = loaded.scene["summary"]["bounds_min"]
        bounds_max = loaded.scene["summary"]["bounds_max"]
        mid_y = int(round((bounds_min[1] + bounds_max[1]) * 0.5))

        t0 = time.perf_counter()
        views_png = render_views_png(loaded, views="4view", overlay="armour")
        dt_views = time.perf_counter() - t0
        assert _decode_png(views_png).size == (DEFAULT_VIEWS_WIDTH, DEFAULT_VIEWS_HEIGHT)
        assert dt_views < 1.5, f"4view render took too long ({dt_views:.2f}s) on {loaded.scene['summary']['total_blocks']} blocks"

        t1 = time.perf_counter()
        slice_png = render_slice_png(loaded, axis="y", coord=mid_y, overlay="paint")
        dt_slice = time.perf_counter() - t1
        assert _decode_png(slice_png).size == (DEFAULT_SLICE_WIDTH, DEFAULT_SLICE_HEIGHT)
        assert dt_slice < 1.5, f"slice render took too long ({dt_slice:.2f}s) on {loaded.scene['summary']['total_blocks']} blocks"


def _find_color_centroid(img: Image.Image, target_rgb: tuple[int, int, int], tol: int = 45) -> tuple[float, float]:
    """Return average (x, y) of pixels matching target_rgb within Euclidean/L1 tolerance inside the viewport body."""
    w, h = img.size
    px = img.load()
    xs: list[int] = []
    ys: list[int] = []
    # Skip top header (~36px) and bottom legend (~36px)
    for y in range(44, h - 44):
        for x in range(8, w - 8):
            r, g, b = px[x, y][:3]
            if abs(r - target_rgb[0]) <= tol and abs(g - target_rgb[1]) <= tol and abs(b - target_rgb[2]) <= tol:
                xs.append(x)
                ys.append(y)
    assert xs, f"No pixels found near RGB {target_rgb}"
    return sum(xs) / len(xs), sum(ys) / len(ys)


def test_blr_multivoxel_no_aabb_bloat_and_orientation_handedness(
    synth_catalog: Catalog, tmp_path: Path
) -> None:
    """Verify BLR rotated 1m-tall beams do not bloat into Y=+1/-1, and Iso/Front match FtD handedness."""
    beam_guid = "eeeeeeee-5555-4555-8555-555555555555"
    mods = tmp_path / "Mods"
    _write_json(
        mods / "Core_Structural" / "beam4m.item",
        _make_item(beam_guid, "Metal Beam 4m", ac=40.0, structural=True, size_pos=(0, 0, 3)),
    )
    beam_catalog = Catalog.build(mods_dir=mods, cache_path=tmp_path / "catalog.json")

    # Rotation index 1 (90-deg yaw around Y): beam lies purely on Y=0, so Y=1 slice must be empty.
    beam_bp = {
        "Name": "BeamBLRCheck",
        "ItemDictionary": {"1": beam_guid},
        "Blueprint": {
            "Name": "Main",
            "BlockIds": [1],
            "BLP": ["0,0,0"],
            "BLR": [1],
            "BCI": [0],
            "COL": ["0.95,0.1,0.1,1.0"],
            "SCs": [],
        },
    }
    loaded_beam = parse_blueprint_data(beam_bp, beam_catalog)
    png_y0 = render_slice_png(loaded_beam, axis="y", coord=0, overlay="paint", width=256, height=256, show_legend=False)
    png_y1 = render_slice_png(loaded_beam, axis="y", coord=1, overlay="paint", width=256, height=256, show_legend=False)
    img_y0 = _decode_png(png_y0)
    img_y1 = _decode_png(png_y1)
    # Y=0 must show the red beam; Y=1 must NOT contain any red beam pixels (no _AABB_EPS bloat).
    _find_color_centroid(img_y0, (242, 26, 26), tol=50)
    with pytest.raises(AssertionError):
        _find_color_centroid(img_y1, (242, 26, 26), tol=50)

    # Handedness test: Red marker at +Z Bow (0, 0, 12), Green marker at +X Starboard (12, 0, 0), Blue at origin (0, 0, 0)
    hand_bp = {
        "Name": "HandednessCraft",
        "ItemDictionary": {"1": METAL},
        "Blueprint": {
            "Name": "Main",
            "BlockIds": [1, 1, 1],
            "BLP": ["0,0,0", "0,0,12", "12,0,0"],
            "BLR": [0, 0, 0],
            "BCI": [0, 1, 2],
            "COL": [
                "0.1,0.3,0.95,1.0",  # 0: Blue origin
                "0.95,0.1,0.1,1.0",  # 1: Red +Z Bow
                "0.1,0.9,0.2,1.0",   # 2: Green +X Starboard
            ],
            "SCs": [],
        },
    }
    loaded_hand = parse_blueprint_data(hand_bp, synth_catalog)

    # Iso 3/4 Bow-Starboard-Above: +Z Bow down-right (higher screen X), +X Stbd down-left (lower screen X)
    iso_img = _decode_png(
        render_views_png(loaded_hand, views="iso", overlay="paint", width=512, height=512, show_legend=False)
    )
    bow_x, _ = _find_color_centroid(iso_img, (242, 26, 26), tol=80)
    stbd_x, _ = _find_color_centroid(iso_img, (26, 230, 51), tol=80)
    assert bow_x > stbd_x, f"Expected +Z Bow right of +X Stbd in Iso view, got bow_x={bow_x:.1f}, stbd_x={stbd_x:.1f}"

    # Front view (Bow +Z -> -Z): +X Stbd appears to the LEFT of origin (-X Port is right)
    front_img = _decode_png(
        render_views_png(loaded_hand, views="front", overlay="paint", width=512, height=512, show_legend=False)
    )
    stbd_fx, _ = _find_color_centroid(front_img, (26, 230, 51), tol=60)
    bow_fx, _ = _find_color_centroid(front_img, (242, 26, 26), tol=60)
    assert stbd_fx < bow_fx, f"Expected +X Stbd left of centerline in Front view, got stbd_x={stbd_fx:.1f}, center_x={bow_fx:.1f}"
