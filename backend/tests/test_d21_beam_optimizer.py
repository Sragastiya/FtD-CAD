"""Synthetic contract tests for D21 automatic beam consolidator."""

from __future__ import annotations

import pytest

from ftd_cad import beam_optimizer
from ftd_cad.beam_optimizer import (
    BEAM_LENGTHS,
    MAX_PLACE_BLOCKS_PER_OP,
    BeamOptimizeError,
    beam_voxels,
    discover_beam_families,
    find_beam_blr,
    plan_beam_consolidation,
)
from ftd_cad.blueprint import parse_blueprint_data
from ftd_cad.catalog import Catalog, CatalogItem
from ftd_cad.rotations import blr_matrix
from ftd_cad.serializer import encode_block_data_records

METAL = "guid-metal-block"
METAL2 = "guid-metal-2m"
METAL3 = "guid-metal-3m"
METAL4 = "guid-metal-4m"
WOOD = "guid-wood-block"
WOOD2 = "guid-wood-2m"
WOOD3 = "guid-wood-3m"
WOOD4 = "guid-wood-4m"
SLOPE4 = "guid-metal-slope-4m"
WEDGE = "guid-metal-wedge"
TRIANGLE = "guid-metal-triangle"
RUBBER = "guid-rubber-block"
WIDGET = "guid-metal-widget"
ALPHA = "guid-alpha-unit"
ALPHA2 = "guid-alpha-long-2"
ALPHA3 = "guid-alpha-long-3"
ALPHA4 = "guid-alpha-long-4"


def _item(guid, name, sn, sp, voxel, *, cat="Core_Structural", mat="Metal", roles=None):
    return CatalogItem(
        guid=guid, raw_name=name, display_name=name, category=cat,
        category_label=cat, material_group=mat,
        category_color=[1.0, 1.0, 1.0], lod_color=[1.0, 1.0, 1.0],
        cost=1.0, weight=1.0, health=10.0, armour_class=5.0,
        size_neg=sn, size_pos=sp, local_center=[0.0, 0.0, 0.0],
        voxel_count=voxel, flags={}, attach_directions={},
        roles=list(roles or []), is_full_opaque_box=True,
    )


def _catalog(extra=()):
    items_list = [
        _item(METAL, "Metal Block", [0, 0, 0], [0, 0, 0], 1),
        _item(METAL2, "Metal 2m Beam", [0, 0, 0], [0, 0, 1], 2),
        _item(METAL3, "Metal 3m Beam", [0, 0, 0], [0, 0, 2], 3),
        _item(METAL4, "Metal 4m Beam", [0, 0, 0], [0, 0, 3], 4),
        # Wood beams run along +X natively (different long axis).
        _item(WOOD, "Wood Block", [0, 0, 0], [0, 0, 0], 1, mat="Wood"),
        _item(WOOD2, "Wood 2m Beam", [0, 0, 0], [1, 0, 0], 2, mat="Wood"),
        _item(WOOD3, "Wood 3m Beam", [0, 0, 0], [2, 0, 0], 3, mat="Wood"),
        _item(WOOD4, "Wood 4m Beam", [0, 0, 0], [3, 0, 0], 4, mat="Wood"),
        _item(SLOPE4, "Metal Slope 4m", [0, 0, 0], [0, 0, 3], 4),
        _item(WEDGE, "Metal Wedge", [0, 0, 0], [0, 0, 0], 1),
        _item(TRIANGLE, "Metal Triangle", [0, 0, 0], [0, 0, 1], 1),
        _item(RUBBER, "Rubber Block", [0, 0, 0], [0, 0, 0], 1, mat="Rubber"),
        _item(WIDGET, "Metal Widget", [0, 0, 0], [0, 0, 0], 1, cat="Core_Misc"),
        _item(ALPHA, "Alpha Unit", [0, 0, 0], [0, 0, 0], 1, mat="Alpha"),
        _item(ALPHA2, "Alpha Long Two", [0, 0, 0], [0, 0, 1], 2, mat="Alpha"),
        _item(ALPHA3, "Alpha Long Three", [0, 0, 0], [0, 0, 2], 3, mat="Alpha"),
        _item(ALPHA4, "Alpha Long Four", [0, 0, 0], [0, 0, 3], 4, mat="Alpha"),
        *extra,
    ]
    items = {it.guid: it for it in items_list}
    return Catalog(items=items, base_item_count=len(items), dup_item_count=0,
                   mesh_count=0, game_dir="", cache_path="", built_at="")


def _bd(payload: bytes) -> bytes:
    return len(payload).to_bytes(4, "little") + b"\x00\x00" + payload


def _construct(block_ids, positions, colors=None, *, scs=None, block_data="",
               string_ids=None, string_vals=None):
    n = len(block_ids)
    return {
        "ItemNumber": 0, "BlockIds": block_ids,
        "BLP": [f"{x},{y},{z}" for x, y, z in positions],
        "BLR": [0] * n,
        "BCI": list(colors) if colors is not None else [0] * n,
        "BlockData": block_data, "BlockState": "0" * n,
        "BlockCount": n, "AliveCount": n, "TotalBlockCount": n,
        "COL": ["0,0,0,0"], "LocalPosition": "0,0,0",
        "LocalRotation": "0,0,0,1", "PersistentSubObjectIndex": 0,
        "SCs": [] if scs is None else scs,
        "BlockStringData": [] if string_vals is None else string_vals,
        "BlockStringDataIds": [] if string_ids is None else string_ids,
    }


def _loaded(catalog, specs, *, block_data=None, string_data=None, scs=None):
    """specs: list of (guid, (x,y,z)) or (guid, (x,y,z), color)."""
    guid_to_id = {g: i + 1 for i, g in enumerate(catalog.items)}
    positions, colors, ids = [], [], []
    for spec in specs:
        ids.append(guid_to_id[spec[0]])
        positions.append(spec[1])
        colors.append(spec[2] if len(spec) > 2 else 0)
    bd = encode_block_data_records(
        {i: _bd(b"\x01") for i in (block_data or [])}
    ) if block_data else ""
    s_ids, s_vals = [], []
    for idx in (string_data or []):
        s_ids.append(idx)
        s_vals.append("payload")
    root = _construct(ids, positions, colors, scs=scs, block_data=bd,
                      string_ids=s_ids, string_vals=s_vals)
    # Child subconstruct nodes need the same shape.
    for node in (scs or []):
        node.setdefault("COL", ["0,0,0,0"])
    raw = {
        "Name": "D21", "Version": 3,
        "ItemDictionary": {str(v): k for k, v in guid_to_id.items()},
        "SavedTotalBlockCount": len(specs), "SavedMaterialCost": 0.0,
        "ContainedMaterialCost": 0.0, "Blueprint": root,
    }
    return parse_blueprint_data(raw, catalog)


def _run(catalog, *, guid=METAL, length=4, axis="z", start=(0, 0, 0), color=0, colors=None):
    specs = []
    for k in range(length):
        pos = list(start)
        pos[{"x": 0, "y": 1, "z": 2}[axis]] += k
        specs.append((guid, tuple(pos), colors[k] if colors else color))
    return _loaded(catalog, specs)


def _assert_footprints(catalog, result, loaded, construct_index=0):
    blocks = loaded.construct_blocks[construct_index]
    seen: set[tuple[int, int, int]] = set()
    for placement in result["placements"]:
        item = catalog.get(placement["guid"])
        voxels = set(beam_voxels(item, tuple(placement["position"]), placement["rotation_index"]))
        # Cross-check rotated voxels via raw blr_matrix math.
        rot = blr_matrix(placement["rotation_index"])
        manual = set()
        for ox in range(-item.size_neg[0], item.size_pos[0] + 1):
            for oy in range(-item.size_neg[1], item.size_pos[1] + 1):
                for oz in range(-item.size_neg[2], item.size_pos[2] + 1):
                    manual.add(tuple(
                        placement["position"][i] + rot[i][0] * ox + rot[i][1] * oy + rot[i][2] * oz
                        for i in range(3)
                    ))
        assert voxels == manual
        consumed = {tuple(blocks[i].local_position) for i in placement["block_indices"]}
        assert voxels == consumed, (voxels, consumed)
        assert not (voxels & seen)
        seen |= voxels
    removed_positions = {
        tuple(blocks[i].local_position) for i in result["ops"][0]["block_indices"]
    } if result["ops"] else set()
    assert seen == removed_positions


def test_constants_and_discover_families():
    assert BEAM_LENGTHS == (4, 3, 2)
    families = discover_beam_families(_catalog())
    assert families[METAL] == {2: METAL2, 3: METAL3, 4: METAL4}
    assert families[WOOD] == {2: WOOD2, 3: WOOD3, 4: WOOD4}
    assert all(SLOPE4 not in family.values() for family in families.values())
    assert METAL2 not in families and SLOPE4 not in families
    assert WEDGE not in families and TRIANGLE not in families
    assert RUBBER not in families  # 1m block with no beams
    assert WIDGET not in families  # non-structural category
    assert ALPHA not in families  # names do not follow Block/<L>m Beam


def test_discovery_requires_matching_material_and_excludes_functional_roles():
    mismatched = _item(
        "guid-metal-name-wood",
        "Metal 2m Beam",
        [0, 0, 0],
        [0, 0, 1],
        2,
        mat="Wood",
    )
    functional = _item(
        "guid-metal-functional-beam",
        "Metal 3m Beam",
        [0, 0, 0],
        [0, 0, 2],
        3,
        roles=["weapon"],
    )
    malformed_cube = _item(
        "guid-metal-offset-cube",
        "Metal Block",
        [1, 0, 0],
        [0, 0, 0],
        1,
    )
    catalog = _catalog((mismatched, functional, malformed_cube))

    families = discover_beam_families(catalog)

    assert mismatched.guid not in families[METAL].values()
    assert functional.guid not in families[METAL].values()
    assert malformed_cube.guid not in families


def test_discovery_matches_real_ftd_catalog_naming_conventions():
    alloy_1m = _item("guid-ftd-alloy-1m", "Light-weight alloy block", [0, 0, 0], [0, 0, 0], 1, mat="Alloy")
    alloy_2m = _item("guid-ftd-alloy-2m", "Alloy beam (2m)", [0, 0, 0], [0, 0, 1], 2, mat="Alloy")
    alloy_3m = _item("guid-ftd-alloy-3m", "Alloy beam (3m)", [0, 0, 0], [0, 0, 2], 3, mat="Alloy")
    alloy_4m = _item("guid-ftd-alloy-4m", "Alloy beam (4m)", [0, 0, 0], [0, 0, 3], 4, mat="Alloy")
    heavy_1m = _item("guid-ftd-heavy-1m", "Heavy armour", [0, 0, 0], [0, 0, 0], 1, mat="Heavy Armour")
    heavy_2m = _item("guid-ftd-heavy-2m", "Heavy armour beam (2m)", [0, 0, 0], [0, 0, 1], 2, mat="Heavy Armour")
    heavy_4m = _item("guid-ftd-heavy-4m", "Heavy armour beam (4m)", [0, 0, 0], [0, 0, 3], 4, mat="Heavy Armour")
    morph_wood = _item("guid-ftd-morph-wood", "Morph wood block", [0, 0, 0], [0, 0, 0], 1, mat="Wood")
    variant_wood = _item("guid-ftd-variant-wood", "Wood Block Variant 2", [0, 0, 0], [0, 0, 0], 1, mat="Wood")
    alloy_slope = _item("guid-ftd-alloy-slope-4m", "Alloy beam slope (4m)", [0, 0, 0], [0, 0, 3], 4, mat="Alloy")

    catalog = _catalog((
        alloy_1m, alloy_2m, alloy_3m, alloy_4m,
        heavy_1m, heavy_2m, heavy_4m,
        morph_wood, variant_wood, alloy_slope,
    ))
    families = discover_beam_families(catalog)

    assert families[alloy_1m.guid] == {2: alloy_2m.guid, 3: alloy_3m.guid, 4: alloy_4m.guid}
    assert families[heavy_1m.guid] == {2: heavy_2m.guid, 4: heavy_4m.guid}
    assert morph_wood.guid not in families
    assert variant_wood.guid not in families
    assert all(alloy_slope.guid not in mapping.values() for mapping in families.values())


@pytest.mark.parametrize("run_length,expected_lengths", [
    (9, [4, 4]),
    (7, [4, 3]),
    (6, [4, 2]),
    (5, [4]),       # greedy longest-first: 4+1, never 3+2
    (4, [4]),
    (3, [3]),
    (2, [2]),
    (1, []),
])
def test_run_decomposition_along_z(run_length, expected_lengths):
    catalog = _catalog()
    loaded = _run(catalog, length=run_length)
    result = plan_beam_consolidation(loaded, catalog)
    assert [p["length"] for p in result["placements"]] == expected_lengths
    assert result["placed_beam_count"] == len(expected_lengths)
    assert result["removed_unit_count"] == sum(expected_lengths)
    assert result["blocks_before"] == run_length
    assert result["blocks_after_delta"] == len(expected_lengths) - sum(expected_lengths)
    _assert_footprints(catalog, result, loaded)


def test_axis_rotations_and_footprints():
    catalog = _catalog()
    metal4 = catalog.get(METAL4)
    assert find_beam_blr(metal4, "z", 4) == 0
    assert find_beam_blr(metal4, "x", 4) == 1
    assert find_beam_blr(metal4, "y", 4) == 8
    assert find_beam_blr(metal4, "z", 3) is None  # length mismatch
    with pytest.raises(BeamOptimizeError):
        find_beam_blr(metal4, "w", 4)
    for axis in ("x", "y", "z"):
        loaded = _run(catalog, length=4, axis=axis)
        result = plan_beam_consolidation(loaded, catalog)
        assert result["placed_beam_count"] == 1
        assert result["placements"][0]["axis"] == axis
        assert result["placements"][0]["rotation_index"] == find_beam_blr(metal4, axis, 4)
        _assert_footprints(catalog, result, loaded)
    # Wood beams are natively along +X; a Z run must still resolve exactly.
    loaded = _run(catalog, guid=WOOD, length=3, axis="z")
    result = plan_beam_consolidation(loaded, catalog)
    assert [p["guid"] for p in result["placements"]] == [WOOD3]
    _assert_footprints(catalog, result, loaded)


def test_z_x_y_tie_break_cube_and_slab():
    catalog = _catalog()
    cube = [(METAL, (x, y, z)) for x in (0, 1) for y in (0, 1) for z in (0, 1)]
    loaded = _loaded(catalog, cube)
    result = plan_beam_consolidation(loaded, catalog)
    assert [p["axis"] for p in result["placements"]] == ["z"] * 4
    assert [tuple(p["position"]) for p in result["placements"]] == [
        (0, 0, 0), (0, 1, 0), (1, 0, 0), (1, 1, 0)]
    _assert_footprints(catalog, result, loaded)

    slab = [(METAL, (x, y, 0)) for x in range(4) for y in range(4)]
    loaded = _loaded(catalog, slab)
    result = plan_beam_consolidation(loaded, catalog)
    assert [p["length"] for p in result["placements"]] == [4, 4, 4, 4]
    assert [p["axis"] for p in result["placements"]] == ["x"] * 4
    assert [tuple(p["position"]) for p in result["placements"]] == [
        (0, 0, 0), (0, 1, 0), (0, 2, 0), (0, 3, 0)]
    _assert_footprints(catalog, result, loaded)


def test_paint_and_material_separation():
    catalog = _catalog()
    loaded = _run(catalog, length=4, colors=[1, 1, 2, 2])
    preserved = plan_beam_consolidation(loaded, catalog, preserve_paint=True)
    assert [p["length"] for p in preserved["placements"]] == [2, 2]
    assert [p["color_index"] for p in preserved["placements"]] == [1, 2]
    _assert_footprints(catalog, preserved, loaded)

    collapsed = plan_beam_consolidation(loaded, catalog, preserve_paint=False)
    assert [p["length"] for p in collapsed["placements"]] == [4]
    assert collapsed["placements"][0]["color_index"] == 0
    _assert_footprints(catalog, collapsed, loaded)

    specs = [(METAL, (0, 0, z)) for z in range(4)] + [(WOOD, (0, 1, z)) for z in range(4)]
    loaded = _loaded(catalog, specs)
    result = plan_beam_consolidation(loaded, catalog)
    assert sorted(p["guid"] for p in result["placements"]) == [METAL4, WOOD4]
    _assert_footprints(catalog, result, loaded)


def test_exclusions_block_data_string_data_mount_and_region():
    catalog = _catalog()

    loaded = _run(catalog, length=4)
    # Rebuild with BlockData on index 1 via fresh loaded fixture.
    loaded = _loaded(catalog, [(METAL, (0, 0, z)) for z in range(4)], block_data=[1])
    result = plan_beam_consolidation(loaded, catalog)
    assert result["skipped_block_data_count"] == 1
    assert [p["length"] for p in result["placements"]] == [2]
    assert tuple(result["placements"][0]["position"]) == (0, 0, 2)

    loaded = _loaded(catalog, [(METAL, (0, 0, z)) for z in range(4)], string_data=[0])
    result = plan_beam_consolidation(loaded, catalog)
    assert result["skipped_block_data_count"] == 1
    assert [p["length"] for p in result["placements"]] == [3]
    assert tuple(result["placements"][0]["position"]) == (0, 0, 1)

    child = {
        "ItemNumber": 0, "BlockIds": [], "BLP": [], "BLR": [], "BCI": [],
        "BlockData": "", "BlockState": "", "BlockCount": 0, "AliveCount": 0,
        "TotalBlockCount": 0, "COL": ["0,0,0,0"], "LocalPosition": "2,0,0",
        "LocalRotation": "0,0,0,1", "PersistentSubObjectIndex": 0, "SCs": [],
    }
    loaded = _loaded(catalog, [(METAL, (x, 0, 0)) for x in range(4)], scs=[child])
    result = plan_beam_consolidation(loaded, catalog)
    assert result["skipped_mount_count"] == 1
    assert [p["length"] for p in result["placements"]] == [2]
    assert tuple(result["placements"][0]["position"]) == (0, 0, 0)

    loaded = _run(catalog, length=6)
    result = plan_beam_consolidation(
        loaded, catalog, region_min=(0, 0, 5), region_max=(0, 0, 2))  # normalized
    assert [p["length"] for p in result["placements"]] == [4]
    assert tuple(result["placements"][0]["position"]) == (0, 0, 2)
    _assert_footprints(catalog, result, loaded)


def test_exclusions_unmapped_slope_and_nonstructural():
    catalog = _catalog()
    specs = (
        [(METAL, (0, 0, z)) for z in range(2)]
        + [(SLOPE4, (5, 0, z)) for z in range(2)]
        + [(WIDGET, (9, 0, 0))]
        + [(METAL4, (20, 0, 0))]
    )
    loaded = _loaded(catalog, specs)
    result = plan_beam_consolidation(loaded, catalog)
    assert [p["length"] for p in result["placements"]] == [2]
    assert result["skipped_unmapped_count"] == 4
    _assert_footprints(catalog, result, loaded)


def test_explicit_beam_families_override():
    catalog = _catalog()
    loaded = _run(catalog, guid=ALPHA, length=4)
    override = {ALPHA: {2: ALPHA2, 3: ALPHA3, 4: ALPHA4}}
    result = plan_beam_consolidation(loaded, catalog, beam_families=override)
    assert [p["guid"] for p in result["placements"]] == [ALPHA4]
    _assert_footprints(catalog, result, loaded)
    assert discover_beam_families(catalog, override) == override

    result = plan_beam_consolidation(
        loaded, catalog, beam_families={ALPHA: {2: ALPHA2}})
    assert [p["length"] for p in result["placements"]] == [2, 2]


def test_empty_and_single_block_noop():
    catalog = _catalog()
    loaded = _loaded(catalog, [])
    result = plan_beam_consolidation(loaded, catalog)
    assert result["ops"] == [] and result["placements"] == []
    assert result["blocks_before"] == 0
    assert result["removed_unit_count"] == 0 and result["placed_beam_count"] == 0
    assert result["by_length"] == {"4": 0, "3": 0, "2": 0}

    loaded = _run(catalog, length=1)
    result = plan_beam_consolidation(loaded, catalog)
    assert result["ops"] == [] and result["removed_unit_count"] == 0


@pytest.mark.parametrize("kwargs", [
    {"construct_index": True},
    {"construct_index": 1.0},
    {"construct_index": "0"},
    {"construct_index": -1},
    {"construct_index": 99},
    {"preserve_paint": 1},
    {"preserve_paint": "yes"},
    {"preserve_paint": None},
    {"region_min": (0, 0, 0)},
    {"region_max": (0, 0, 0)},
    {"region_min": (0, 0, True), "region_max": (1, 1, 1)},
    {"region_min": (0, 0, 0.0), "region_max": (1, 1, 1)},
    {"region_min": (0, 0), "region_max": (1, 1, 1)},
    {"region_min": "0,0,0", "region_max": (1, 1, 1)},
    {"beam_families": []},
    {"beam_families": {METAL: {5: METAL4}}},
    {"beam_families": {METAL: {True: METAL4}}},
    {"beam_families": {METAL: {4: ""}}},
    {"beam_families": {"": {4: METAL4}}},
])
def test_strict_validation(kwargs):
    catalog = _catalog()
    loaded = _run(catalog, length=4)
    with pytest.raises(BeamOptimizeError):
        plan_beam_consolidation(loaded, catalog, **kwargs)


def test_ops_apply_cleanly_in_workspace_and_preserve_volume():
    from ftd_cad.editor import BlueprintWorkspace

    catalog = _catalog()
    specs = [(METAL, (0, 0, z)) for z in range(7)] + [(METAL, (3, 3, 3))]
    loaded = _loaded(catalog, specs)
    result = plan_beam_consolidation(loaded, catalog)
    assert [op["type"] for op in result["ops"]] == ["delete_blocks", "place_blocks"]
    assert result["ops"][0]["construct_index"] == 0
    assert result["ops"][1]["blocks"][0].keys() == {
        "guid", "position", "rotation_index", "color_index"}
    volume_before = loaded.scene["summary"]["total_volume_voxels"]

    workspace = BlueprintWorkspace.from_loaded(loaded, catalog)
    for op in result["ops"]:
        workspace.apply_operation(op)
    after = workspace.current_loaded
    assert after.scene["summary"]["total_blocks"] == (
        result["blocks_before"] + result["blocks_after_delta"])
    assert after.scene["summary"]["total_volume_voxels"] == volume_before
    # The run of 7 became 4+3; the isolated block remains.
    guids = [after.construct_blocks[0][i].guid for i in range(len(after.construct_blocks[0]))]
    assert sorted(guids) == sorted([METAL4, METAL3, METAL])


def test_sparse_slot_indices_remapping_and_block_data():
    catalog = _catalog()
    # Basic sparse remapping simulating deleted None holes in cs.slots.
    loaded = _run(catalog, length=4)
    sparse_slots = [0, 3, 7, 12]
    result = plan_beam_consolidation(loaded, catalog, slot_indices=sparse_slots)
    assert result["placed_beam_count"] == 1
    assert result["removed_unit_count"] == 4
    assert result["placements"][0]["block_indices"] == [0, 3, 7, 12]
    assert result["delete_slot_indices"] == [0, 3, 7, 12]
    assert result["ops"][0] == {
        "type": "delete_blocks",
        "construct_index": 0,
        "block_indices": [0, 3, 7, 12],
    }

    # BlockData on compact index 1 (slot 3) must skip z=1 and leave z=2,3 (slots 7, 12).
    loaded_bd = _loaded(
        catalog,
        [(METAL, (0, 0, z)) for z in range(4)],
        block_data=[1],
    )
    res_bd = plan_beam_consolidation(loaded_bd, catalog, slot_indices=[0, 3, 7, 12])
    assert res_bd["skipped_block_data_count"] == 1
    assert [p["length"] for p in res_bd["placements"]] == [2]
    assert res_bd["placements"][0]["position"] == [0, 0, 2]
    assert res_bd["placements"][0]["block_indices"] == [7, 12]
    assert res_bd["delete_slot_indices"] == [7, 12]
    assert res_bd["ops"][0]["block_indices"] == [7, 12]

    # Disambiguate compact index vs slot index: compact index 3 has BlockData,
    # while compact index 0 happens to map to slot index 3. Compact index 3
    # (z=3, slot 20) must be skipped, leaving z=0,1,2 (slots 3, 7, 12).
    loaded_bd_disambig = _loaded(
        catalog,
        [(METAL, (0, 0, z)) for z in range(4)],
        block_data=[3],
    )
    res_disambig = plan_beam_consolidation(
        loaded_bd_disambig, catalog, slot_indices=[3, 7, 12, 20]
    )
    assert res_disambig["skipped_block_data_count"] == 1
    assert [p["length"] for p in res_disambig["placements"]] == [3]
    assert res_disambig["placements"][0]["position"] == [0, 0, 0]
    assert res_disambig["placements"][0]["block_indices"] == [3, 7, 12]
    assert res_disambig["delete_slot_indices"] == [3, 7, 12]
    assert res_disambig["ops"][0]["block_indices"] == [3, 7, 12]

    # BlockStringData also uses compact index while emitting remapped slot indices.
    loaded_sd = _loaded(
        catalog,
        [(METAL, (0, 0, z)) for z in range(4)],
        string_data=[0],
    )
    res_sd = plan_beam_consolidation(loaded_sd, catalog, slot_indices=(2, 5, 9, 14))
    assert res_sd["skipped_block_data_count"] == 1
    assert [p["length"] for p in res_sd["placements"]] == [3]
    assert res_sd["placements"][0]["block_indices"] == [5, 9, 14]
    assert res_sd["delete_slot_indices"] == [5, 9, 14]
    assert res_sd["ops"][0]["block_indices"] == [5, 9, 14]

    # No-op construct with valid slot_indices returns empty delete_slot_indices.
    noop = plan_beam_consolidation(_run(catalog, length=1), catalog, slot_indices=[9])
    assert noop["delete_slot_indices"] == []
    assert noop["ops"] == []


def test_sparse_workspace_slots_end_to_end():
    from ftd_cad.editor import BlueprintWorkspace

    catalog = _catalog()
    specs = [
        (METAL, (10, 0, 0)),  # slot 0 -> deleted to create hole
        (METAL, (0, 0, 0)),   # slot 1
        (METAL, (11, 0, 0)),  # slot 2 -> deleted to create hole
        (METAL, (0, 0, 1)),   # slot 3
        (METAL, (0, 0, 2)),   # slot 4
        (METAL, (12, 0, 0)),  # slot 5 -> deleted to create hole
        (METAL, (0, 0, 3)),   # slot 6
        (METAL, (5, 5, 5)),   # slot 7 -> isolated surviving block
    ]
    loaded = _loaded(catalog, specs)
    workspace = BlueprintWorkspace.from_loaded(loaded, catalog)
    workspace.apply_operation(
        {"type": "delete_blocks", "construct_index": 0, "block_indices": [0, 2, 5]}
    )
    current_loaded, slot_map = workspace.current_loaded_and_slot_map(0)
    assert slot_map == [1, 3, 4, 6, 7]

    volume_before = current_loaded.scene["summary"]["total_volume_voxels"]
    result = plan_beam_consolidation(current_loaded, catalog, slot_indices=slot_map)
    assert result["placements"][0]["block_indices"] == [1, 3, 4, 6]
    assert result["delete_slot_indices"] == [1, 3, 4, 6]
    assert result["ops"][0]["block_indices"] == [1, 3, 4, 6]

    for op in result["ops"]:
        workspace.apply_operation(op)
    after = workspace.current_loaded
    assert after.scene["summary"]["total_blocks"] == 2
    assert after.scene["summary"]["total_volume_voxels"] == volume_before
    surviving = sorted(
        (b.guid, tuple(b.local_position)) for b in after.construct_blocks[0]
    )
    assert surviving == sorted([(METAL4, (0, 0, 0)), (METAL, (5, 5, 5))])


@pytest.mark.parametrize(
    "bad_slot_indices",
    [
        [],
        [0, 1, 2],
        [0, 1, 2, 3, 4],
        [0, True, 2, 3],
        [False, 1, 2, 3],
        [0, -1, 2, 3],
        [0, 1.0, 2, 3],
        [0, "1", 2, 3],
        {0, 1, 2, 3},
        123,
        "0123",
        b"\x00\x01\x02\x03",
    ],
)
def test_invalid_slot_indices_raises(bad_slot_indices):
    catalog = _catalog()
    loaded = _run(catalog, length=4)
    with pytest.raises(BeamOptimizeError):
        plan_beam_consolidation(loaded, catalog, slot_indices=bad_slot_indices)


def test_delete_blocks_ops_chunking(monkeypatch):
    assert MAX_PLACE_BLOCKS_PER_OP == 20_000
    catalog = _catalog()
    loaded = _run(catalog, length=7)
    sparse_slots = [10, 20, 30, 40, 50, 60, 70]

    # Exact boundary (<= chunk limit): single delete_blocks op.
    monkeypatch.setattr(beam_optimizer, "MAX_PLACE_BLOCKS_PER_OP", 7)
    res_single = plan_beam_consolidation(loaded, catalog, slot_indices=sparse_slots)
    delete_ops_single = [op for op in res_single["ops"] if op["type"] == "delete_blocks"]
    place_ops_single = [op for op in res_single["ops"] if op["type"] == "place_blocks"]
    assert len(delete_ops_single) == 1
    assert delete_ops_single[0]["block_indices"] == sparse_slots
    assert len(place_ops_single) == 1
    assert res_single["delete_slot_indices"] == sparse_slots

    # Above chunk limit (> chunk limit): multiple chunked delete_blocks ops before place_blocks ops.
    monkeypatch.setattr(beam_optimizer, "MAX_PLACE_BLOCKS_PER_OP", 3)
    res_chunked = plan_beam_consolidation(loaded, catalog, slot_indices=sparse_slots)
    assert [op["type"] for op in res_chunked["ops"]] == [
        "delete_blocks",
        "delete_blocks",
        "delete_blocks",
        "place_blocks",
    ]
    delete_chunks = [
        op["block_indices"]
        for op in res_chunked["ops"]
        if op["type"] == "delete_blocks"
    ]
    assert delete_chunks == [[10, 20, 30], [40, 50, 60], [70]]
    assert all(
        op["construct_index"] == 0
        for op in res_chunked["ops"]
        if op["type"] == "delete_blocks"
    )
    assert [idx for chunk in delete_chunks for idx in chunk] == res_chunked["delete_slot_indices"]
    assert res_chunked["delete_slot_indices"] == sparse_slots

    # Chunk limit of 1 exercises both delete_blocks and place_blocks chunking together.
    monkeypatch.setattr(beam_optimizer, "MAX_PLACE_BLOCKS_PER_OP", 1)
    res_both = plan_beam_consolidation(loaded, catalog, slot_indices=sparse_slots)
    assert [op["type"] for op in res_both["ops"]] == (
        ["delete_blocks"] * 7 + ["place_blocks"] * 2
    )
    assert [
        op["block_indices"] for op in res_both["ops"] if op["type"] == "delete_blocks"
    ] == [[s] for s in sparse_slots]
