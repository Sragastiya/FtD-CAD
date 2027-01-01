"""Synthetic contract tests for D20 Part 3.1 prefab & subobject extraction."""

from __future__ import annotations

import copy
import json

import pytest

from ftd_cad.blueprint import parse_blueprint_data
from ftd_cad.catalog import Catalog, CatalogItem
from ftd_cad.prefab_extract import (
    VALID_BOUNDARY_MODES,
    VALID_COLOR_MODES,
    PrefabExtractError,
    extract_prefab_from_raw,
)
from ftd_cad.serializer import (
    decode_block_data_records,
    encode_block_data_records,
    encode_block_states,
)

GUID = {
    "vehicle": "guid-vehicle",
    "a": "guid-block-a",
    "b": "guid-block-b",
    "beam": "guid-beam",
    "turret": "guid-turret",
    "gun": "guid-gun",
    "unused": "guid-unused",
}


def _bd(payload: bytes) -> bytes:
    """Build a lossless BlockData raw body (uint32 len_a, uint16 len_b, payload)."""
    return len(payload).to_bytes(4, "little") + b"\x00\x00" + payload


def _make_catalog() -> Catalog:
    specs = [
        ("a", 10.0, [0, 0, 0], [0, 0, 0]),
        ("b", 20.0, [0, 0, 0], [0, 0, 0]),
        ("beam", 5.0, [0, 0, 0], [0, 0, 2]),
        ("turret", 50.0, [0, 0, 0], [0, 0, 0]),
        ("gun", 7.5, [0, 0, 0], [0, 0, 0]),
    ]
    items = {}
    for key, cost, sn, sp in specs:
        guid = GUID[key]
        items[guid] = CatalogItem(
            guid=guid, raw_name=guid, display_name=guid, category="cat",
            category_label="Cat", material_group="metal",
            category_color=[1.0, 1.0, 1.0], lod_color=[1.0, 1.0, 1.0],
            cost=cost, weight=1.0, health=100.0, armour_class=1.0,
            size_neg=sn, size_pos=sp, local_center=[0.0, 0.0, 0.0],
            voxel_count=1, flags={}, attach_directions={},
        )
    return Catalog(
        items=items, base_item_count=len(items), dup_item_count=0,
        mesh_count=0, game_dir="", cache_path="", built_at="",
    )


def _construct(item_num, block_ids, blp, blr, bci, *, pos="0,0,0", rot="0,0,0,1",
               pid=0, state="0", block_data="", scs=None):
    n = len(block_ids)
    return {
        "ItemNumber": item_num, "BlockIds": block_ids, "BLP": blp, "BLR": blr,
        "BCI": bci, "BlockData": block_data, "BlockState": state,
        "BlockCount": n, "AliveCount": n, "TotalBlockCount": n,
        "COL": ["0,0,0,0"], "LocalPosition": pos, "LocalRotation": rot,
        "PersistentSubObjectIndex": pid, "SCs": [] if scs is None else scs,
    }


def _raw() -> dict:
    grandchild = _construct(11, [3], ["0,0,0"], [1], [0], pos="1,0,0", pid=2, state="0")
    child1 = _construct(
        10, [2], ["0,0,0"], [0], [4], pos="4,0,0", pid=2, state="0",
        block_data=encode_block_data_records({0: _bd(b"\x11")}), scs=[grandchild],
    )
    child2 = _construct(11, [1], ["0,0,0"], [0], [0], pos="4,1,0", rot="0,0,0,0", pid=0, state="0")
    state = encode_block_states(["0", "1", "2", "0"])
    data = encode_block_data_records({0: _bd(b"\x01\x00\x02"), 2: _bd(b"\xaa\xbb"), 3: _bd(b"\xcc")})
    root = _construct(
        0, [1, 2, 1, 3], ["0,0,0", "4,0,0", "2,1,0", "2,2,0"], [0, 1, 2, 0], [0, 3, 0, 5],
        state=state, block_data=data, scs=[child1, child2],
    )
    root.update({
        "MinCords": "0,0,0", "MaxCords": "4,2,0", "AliveCount": 3, "TotalBlockCount": 8,
        "ContainedMaterialCost": 0.0, "BEI": [0, 2, 0.1, 0.2, 2, 1, 0.3],
        "BlockStringData": [], "BlockStringDataIds": [],
    })
    return {
        "Name": "Source", "Version": 3, "FileModelVersion": {"Major": 2, "Minor": 1},
        "ItemDictionary": {
            "0": GUID["vehicle"], "1": GUID["a"], "2": GUID["b"],
            "3": GUID["beam"], "10": GUID["turret"], "11": GUID["gun"], "12": GUID["unused"],
        },
        "SavedTotalBlockCount": 999, "SavedMaterialCost": 999.0, "ContainedMaterialCost": 999.0,
        "Blueprint": root,
    }


def _beam_raw(pos: str = "5,5,5", blr: int = 0, guid: str = GUID["beam"]) -> dict:
    root = _construct(0, [1], [pos], [blr], [0])
    return {"Name": "Beam", "ItemDictionary": {"1": guid}, "Blueprint": root}


def _key_of(item_dict: dict[str, str], guid: str) -> int:
    for key, value in item_dict.items():
        if value == guid:
            return int(key)
    raise AssertionError(f"{guid} not in {item_dict}")


def _assert_compacted(item_dict: dict[str, str], expected_guids: set[str]) -> None:
    assert item_dict == {str(i + 1): g for i, g in enumerate(sorted(expected_guids))}


def test_constants_and_single_region_subset_lossless() -> None:
    assert VALID_COLOR_MODES == ("preserve_bci", "reset_slot_0")
    assert VALID_BOUNDARY_MODES == ("anchor", "contained")
    raw = _raw()
    snapshot = copy.deepcopy(raw)
    out_bytes, meta = extract_prefab_from_raw(
        raw, name="  Beam Pair  ", min_pos=(2, 2, 0), max_pos=(2, 1, 0),
        include_child_subconstructs=False,
    )
    assert raw == snapshot
    out = json.loads(out_bytes)
    assert set(out) == {
        "Name", "Version", "FileModelVersion", "ItemDictionary",
        "SavedTotalBlockCount", "SavedMaterialCost", "ContainedMaterialCost", "Blueprint",
    }
    assert out["Name"] == "Beam Pair" and out["Version"] == 3
    assert out["FileModelVersion"] == {"Major": 2, "Minor": 1}
    root = out["Blueprint"]
    assert root["BLP"] == ["0,0,0", "0,1,0"] and root["BLR"] == [2, 0] and root["BCI"] == [0, 5]
    assert root["LocalPosition"] == "0,0,0" and root["LocalRotation"] == "0,0,0,0"
    assert root["PersistentSubObjectIndex"] == -1 and root["SCs"] == [] and root["COL"] is None
    assert root["MinCords"] == "0,0,0" and root["MaxCords"] == "0,1,0"
    assert root["BlockCount"] == 2 and root["AliveCount"] == 1 and root["TotalBlockCount"] == 2
    assert out["SavedTotalBlockCount"] == 2
    # Lossless BlockData/BlockState/BEI remap: old 0 dropped, old 2->0, old 3->1.
    assert decode_block_data_records(root["BlockData"]) == {0: _bd(b"\xaa\xbb"), 1: _bd(b"\xcc")}
    assert root["BlockState"] == "20" and root["BEI"] == [0.0, 1, 0.3]
    assert meta["has_block_data"] is True and meta["has_non_zero_bci"] is True
    assert meta["fallback_anchor_count"] == 0
    _assert_compacted(out["ItemDictionary"], {GUID["a"], GUID["beam"]})
    assert root["BlockIds"] == [
        _key_of(out["ItemDictionary"], GUID["a"]),
        _key_of(out["ItemDictionary"], GUID["beam"]),
    ]
    assert root["ItemNumber"] == 0
    assert set(meta) == {
        "name", "mode", "source_kind", "size_bytes", "root_block_count", "total_block_count",
        "subconstruct_count", "is_multi_construct", "has_block_data", "has_non_zero_bci",
        "col_is_null", "color_mode", "boundary_mode", "offset", "min_cords", "max_cords",
        "persistent_sub_object_index", "item_dictionary_count", "fallback_anchor_count",
        "recommended_place_mode",
    }
    assert meta["mode"] == "region" and meta["source_kind"] == "prefab"
    assert meta["root_block_count"] == 2 and meta["total_block_count"] == 2
    assert meta["subconstruct_count"] == 0 and meta["is_multi_construct"] is False
    assert meta["offset"] == [-2, -1, 0]
    assert meta["min_cords"] == "0,0,0" and meta["max_cords"] == "0,1,0"
    assert meta["persistent_sub_object_index"] == -1 and meta["item_dictionary_count"] == 2
    assert meta["col_is_null"] is True and meta["recommended_place_mode"] == "stamp_blocks"
    assert meta["size_bytes"] == len(out_bytes)


def test_region_multi_construct_shifts_offsets_and_persistent_ids() -> None:
    out_bytes, meta = extract_prefab_from_raw(
        _raw(), name="Multi", min_pos=(0, 0, 0), max_pos=(4, 2, 0)
    )
    out = json.loads(out_bytes)
    root = out["Blueprint"]
    assert root["BLP"] == ["-2,0,0", "2,0,0", "0,1,0", "0,2,0"]
    assert root["LocalPosition"] == "0,0,0" and root["LocalRotation"] == "0,0,0,1"
    assert root["PersistentSubObjectIndex"] == 1 and root["COL"] is None
    assert root["MinCords"] == "0,0,0" and root["MaxCords"] == "4,2,0"
    child1, child2 = root["SCs"]
    assert child1["LocalPosition"] == "2,0,0" and child2["LocalPosition"] == "2,1,0"
    grandchild = child1["SCs"][0]
    assert grandchild["LocalPosition"] == "1,0,0"  # not double-shifted
    assert child1["COL"] is None and grandchild["COL"] is None and child2["COL"] is None
    pids = [
        root["PersistentSubObjectIndex"], child1["PersistentSubObjectIndex"],
        grandchild["PersistentSubObjectIndex"], child2["PersistentSubObjectIndex"],
    ]
    assert pids == [1, 2, 3, 4]
    item_dict = out["ItemDictionary"]
    _assert_compacted(item_dict, {
        GUID["a"], GUID["b"], GUID["beam"], GUID["turret"], GUID["gun"],
    })
    assert root["ItemNumber"] == 0
    assert child1["ItemNumber"] == _key_of(item_dict, GUID["turret"])
    assert grandchild["ItemNumber"] == _key_of(item_dict, GUID["gun"])
    assert child2["ItemNumber"] == _key_of(item_dict, GUID["gun"])
    assert root["BlockCount"] == 4 and root["TotalBlockCount"] == 7
    assert child1["TotalBlockCount"] == 2 and grandchild["TotalBlockCount"] == 1
    assert out["SavedTotalBlockCount"] == 7
    assert meta["mode"] == "region" and meta["source_kind"] == "subobject"
    assert meta["root_block_count"] == 4 and meta["total_block_count"] == 7
    assert meta["subconstruct_count"] == 3 and meta["is_multi_construct"] is True
    assert meta["offset"] == [-2, 0, 0] and meta["item_dictionary_count"] == 5
    assert meta["recommended_place_mode"] == "attach_subconstruct"

    no_scs_bytes, no_scs_meta = extract_prefab_from_raw(
        _raw(), name="NoSCs", min_pos=(0, 0, 0), max_pos=(4, 2, 0),
        include_child_subconstructs=False,
    )
    no_scs_root = json.loads(no_scs_bytes)["Blueprint"]
    assert no_scs_root["SCs"] == [] and no_scs_root["PersistentSubObjectIndex"] == -1
    assert no_scs_root["LocalRotation"] == "0,0,0,0"
    assert no_scs_meta["subconstruct_count"] == 0 and no_scs_meta["source_kind"] == "prefab"
    assert no_scs_meta["recommended_place_mode"] == "stamp_blocks"


@pytest.mark.parametrize(
    ("rotation", "expected"),
    [
        ("0,0,0,1", "0,0,0,1"),
        ("0,0.7071068,0,0.7071068", "0,0.7071068,0,0.7071068"),
        ("1,0,0,0", "1,0,0,0"),
        ("0,0,0,0", "0,0,0,1"),
        ("1,1,1,1", "0,0,0,1"),
    ],
)
def test_subconstruct_mode_rotation_rules(rotation: str, expected: str) -> None:
    raw = _raw()
    raw["Blueprint"]["SCs"][0]["LocalRotation"] = rotation
    out_bytes, meta = extract_prefab_from_raw(raw, name="Turret", construct_index=1)
    assert json.loads(out_bytes)["Blueprint"]["LocalRotation"] == expected
    assert meta["mode"] == "subconstruct"


def test_subconstruct_mode_mount_origin_and_nested_subtree() -> None:
    raw = _raw()
    snapshot = copy.deepcopy(raw)
    out_bytes, meta = extract_prefab_from_raw(raw, name="Turret", construct_index=1)
    assert raw == snapshot
    out = json.loads(out_bytes)
    root = out["Blueprint"]
    assert root["LocalPosition"] == "0,0,0" and root["LocalRotation"] == "0,0,0,1"
    assert root["PersistentSubObjectIndex"] == 2
    assert root["BLP"] == ["0,0,0"] and root["BLR"] == [0] and root["COL"] is None
    assert root["MinCords"] == "0,0,0" and root["MaxCords"] == "0,0,0"
    grandchild = root["SCs"][0]
    assert grandchild["LocalPosition"] == "1,0,0" and grandchild["BLR"] == [1]
    assert grandchild["COL"] is None
    item_dict = out["ItemDictionary"]
    _assert_compacted(item_dict, {GUID["turret"], GUID["gun"], GUID["b"], GUID["beam"]})
    assert root["ItemNumber"] == _key_of(item_dict, GUID["turret"])
    assert grandchild["ItemNumber"] == _key_of(item_dict, GUID["gun"])
    assert root["BlockIds"] == [_key_of(item_dict, GUID["b"])]
    assert grandchild["BlockIds"] == [_key_of(item_dict, GUID["beam"])]
    assert meta["mode"] == "subconstruct" and meta["source_kind"] == "subobject"
    assert meta["root_block_count"] == 1 and meta["total_block_count"] == 2
    assert meta["subconstruct_count"] == 1 and meta["is_multi_construct"] is True
    assert meta["offset"] == [0, 0, 0]
    assert meta["recommended_place_mode"] == "attach_subconstruct"

    bad_bytes, bad_meta = extract_prefab_from_raw(_raw(), name="Turret2", construct_index=3)
    bad_root = json.loads(bad_bytes)["Blueprint"]
    assert bad_root["LocalPosition"] == "0,0,0" and bad_root["LocalRotation"] == "0,0,0,1"
    assert bad_root["PersistentSubObjectIndex"] == 1 and bad_root["SCs"] == []
    assert bad_meta["subconstruct_count"] == 0 and bad_meta["is_multi_construct"] is False
    assert bad_meta["source_kind"] == "subobject"


@pytest.mark.parametrize(
    ("color_mode", "expected_bci", "has_non_zero"),
    [("preserve_bci", [0, 3, 0, 5], True), ("reset_slot_0", [0, 0, 0, 0], False)],
)
def test_color_modes(color_mode: str, expected_bci: list[int], has_non_zero: bool) -> None:
    out_bytes, meta = extract_prefab_from_raw(
        _raw(), name="Paint", min_pos=(-10, -10, -10), max_pos=(10, 10, 10),
        include_child_subconstructs=False, color_mode=color_mode,
    )
    root = json.loads(out_bytes)["Blueprint"]
    assert root["BCI"] == expected_bci and root["COL"] is None
    assert meta["has_non_zero_bci"] is has_non_zero and meta["color_mode"] == color_mode


def test_boundary_anchor_vs_contained_and_fallback_count() -> None:
    cat = _make_catalog()
    anchor_out, anchor_meta = extract_prefab_from_raw(
        _beam_raw(), name="Beam", min_pos=(5, 5, 5), max_pos=(5, 5, 6), boundary_mode="anchor"
    )
    assert anchor_meta["fallback_anchor_count"] == 0
    assert json.loads(anchor_out)["Blueprint"]["BLP"] == ["0,0,0"]
    with pytest.raises(PrefabExtractError, match="Selection contains no blocks or sub-constructs"):
        extract_prefab_from_raw(
            _beam_raw(), name="Beam", min_pos=(5, 5, 5), max_pos=(5, 5, 6),
            boundary_mode="contained", catalog=cat,
        )
    full_out, _ = extract_prefab_from_raw(
        _beam_raw(), name="Beam", min_pos=(5, 5, 5), max_pos=(5, 5, 7),
        boundary_mode="contained", catalog=cat,
    )
    assert json.loads(full_out)["Blueprint"]["BLP"] == ["0,0,0"]
    rot = _beam_raw(pos="0,0,0", blr=1)
    with pytest.raises(PrefabExtractError, match="Selection contains no blocks or sub-constructs"):
        extract_prefab_from_raw(
            rot, name="Rot", min_pos=(0, 0, 0), max_pos=(1, 0, 0),
            boundary_mode="contained", catalog=cat,
        )
    rot_out, _ = extract_prefab_from_raw(
        rot, name="Rot", min_pos=(0, 0, 0), max_pos=(2, 0, 0),
        boundary_mode="contained", catalog=cat,
    )
    assert json.loads(rot_out)["Blueprint"]["BLR"] == [1]
    for fallback_raw, cat_arg in [(_beam_raw(), None), (_beam_raw(guid="guid-unknown"), cat)]:
        fb_out, fb_meta = extract_prefab_from_raw(
            fallback_raw, name="Fallback", min_pos=(5, 5, 5), max_pos=(5, 5, 6),
            boundary_mode="contained", catalog=cat_arg,
        )
        assert fb_meta["fallback_anchor_count"] == 1
        assert json.loads(fb_out)["Blueprint"]["BLP"] == ["0,0,0"]


def test_region_with_zero_root_blocks_captures_child_sc() -> None:
    with pytest.raises(PrefabExtractError, match="Selection contains no blocks or sub-constructs"):
        extract_prefab_from_raw(
            _raw(), name="ChildOnly", min_pos=(4, 1, 0), max_pos=(4, 1, 0),
            include_child_subconstructs=False,
        )
    out_bytes, meta = extract_prefab_from_raw(
        _raw(), name="ChildOnly", min_pos=(4, 1, 0), max_pos=(4, 1, 0)
    )
    root = json.loads(out_bytes)["Blueprint"]
    assert root["BlockIds"] == [] and root["BlockCount"] == 0 and root["TotalBlockCount"] == 1
    assert root["LocalRotation"] == "0,0,0,1" and root["PersistentSubObjectIndex"] == 1
    child = root["SCs"][0]
    assert child["LocalPosition"] == "0,0,0" and child["PersistentSubObjectIndex"] == 2
    assert meta["offset"] == [-4, -1, 0]
    assert meta["min_cords"] == "0,0,0" and meta["max_cords"] == "0,0,0"
    assert meta["root_block_count"] == 0 and meta["total_block_count"] == 1


@pytest.mark.parametrize("bad_name", ["", "   ", "a" * 129, "bad\x00name", 123])
def test_rejects_bad_names(bad_name: object) -> None:
    with pytest.raises(PrefabExtractError):
        extract_prefab_from_raw(_raw(), name=bad_name, min_pos=(0, 0, 0), max_pos=(1, 1, 1))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("raw", "kwargs"),
    [
        (None, {}), ({}, {}), ({"Blueprint": []}, {}),
        ({"Blueprint": {}, "ItemDictionary": []}, {}),
        (_raw(), {"construct_index": 0}), (_raw(), {"construct_index": True}),
        (_raw(), {"construct_index": -1}), (_raw(), {"construct_index": 1.0}),
        (_raw(), {"construct_index": 99, "min_pos": (0, 0, 0), "max_pos": (1, 1, 1)}),
        (_raw(), {"min_pos": (0, 0, 0)}), (_raw(), {"max_pos": (0, 0, 0)}),
        (_raw(), {"min_pos": (0, 0, 0), "max_pos": (1.0, 1, 1)}),
        (_raw(), {"min_pos": (True, 0, 0), "max_pos": (1, 1, 1)}),
        (_raw(), {"min_pos": (0, 0, 0), "max_pos": (float("nan"), 1, 1)}),
        (_raw(), {"min_pos": (0, 0, 0), "max_pos": (float("inf"), 1, 1)}),
        (_raw(), {"min_pos": (0, 0), "max_pos": (1, 1, 1)}),
        (_raw(), {"min_pos": "0,0,0", "max_pos": (1, 1, 1)}),
        (_raw(), {"boundary_mode": 123}), (_raw(), {"boundary_mode": "nope"}),
        (_raw(), {"color_mode": None}), (_raw(), {"color_mode": "nope"}),
        (_raw(), {"include_child_subconstructs": 1}),
    ],
)
def test_rejects_invalid_inputs(raw: object, kwargs: dict) -> None:
    with pytest.raises(PrefabExtractError):
        extract_prefab_from_raw(raw, name="Valid", **kwargs)  # type: ignore[arg-type]


def test_defaults_and_material_cost() -> None:
    raw = _raw()
    del raw["Version"]
    del raw["FileModelVersion"]
    cat = _make_catalog()
    out_bytes, _ = extract_prefab_from_raw(
        raw, name="Costed", min_pos=(2, 1, 0), max_pos=(2, 2, 0),
        include_child_subconstructs=False, catalog=cat,
    )
    out = json.loads(out_bytes)
    assert out["Version"] == 1 and out["FileModelVersion"] == {"Major": 1, "Minor": 0}
    assert out["SavedMaterialCost"] == 15.0 and out["ContainedMaterialCost"] == 15.0
    assert out["Blueprint"]["ContainedMaterialCost"] == 15.0
    no_cat_bytes, _ = extract_prefab_from_raw(
        _raw(), name="NoCat", min_pos=(2, 1, 0), max_pos=(2, 2, 0),
        include_child_subconstructs=False, catalog=None,
    )
    no_cat = json.loads(no_cat_bytes)
    assert no_cat["SavedMaterialCost"] == 0.0 and no_cat["ContainedMaterialCost"] == 0.0


def test_subconstruct_export_dedupes_persistent_indices() -> None:
    raw = _raw()
    sub = raw["Blueprint"]["SCs"][0]
    collide = _construct(11, [3], ["0,0,0"], [1], [0], pos="1,0,0", pid=2, state="0")
    zero_grandchild = _construct(11, [3], ["0,0,0"], [1], [0], pos="2,0,0", pid=0, state="0")
    collide["SCs"] = [zero_grandchild]
    preserved = _construct(10, [2], ["0,0,0"], [0], [4], pos="3,0,0", pid=7, state="0")
    sub["SCs"] = [collide, preserved]
    out_bytes, _ = extract_prefab_from_raw(raw, name="Turret", construct_index=1)
    root = json.loads(out_bytes)["Blueprint"]
    pids = [
        root["PersistentSubObjectIndex"],
        root["SCs"][0]["PersistentSubObjectIndex"],
        root["SCs"][0]["SCs"][0]["PersistentSubObjectIndex"],
        root["SCs"][1]["PersistentSubObjectIndex"],
    ]
    assert pids[0] == 2 and pids[3] == 7
    assert all(isinstance(pid, int) and pid > 0 for pid in pids)
    assert len(set(pids)) == len(pids)


@pytest.mark.parametrize(
    "bool_quat",
    [[False, False, False, True], {"x": False, "y": False, "z": False, "w": True}],
)
def test_boolean_quaternion_normalizes_to_identity(bool_quat: object) -> None:
    raw = _raw()
    raw["Blueprint"]["SCs"][0]["LocalRotation"] = bool_quat
    out_bytes, _ = extract_prefab_from_raw(raw, name="BoolQuat", construct_index=1)
    assert json.loads(out_bytes)["Blueprint"]["LocalRotation"] == "0,0,0,1"


def test_unmapped_block_id_and_child_item_number_remap_consistently() -> None:
    raw = _raw()
    sub = raw["Blueprint"]["SCs"][0]
    sub["BlockIds"] = [99]  # 99 is absent from source ItemDictionary
    grandchild = sub["SCs"][0]
    grandchild["ItemNumber"] = 99
    out_bytes, _ = extract_prefab_from_raw(raw, name="Unmapped", construct_index=1)
    out = json.loads(out_bytes)
    root = out["Blueprint"]
    item_dict = out["ItemDictionary"]
    out_grandchild = root["SCs"][0]
    _assert_compacted(item_dict, {GUID["turret"], GUID["beam"]})
    assert root["BlockIds"] == [out_grandchild["ItemNumber"]]
    assert root["BlockIds"][0] > len(item_dict)
    assert str(root["BlockIds"][0]) not in item_dict


def _root_zero_raw(block_id: int) -> dict:
    root = _construct(0, [block_id], ["0,0,0"], [0], [0])
    root["MinCords"] = "0,0,0"
    root["MaxCords"] = "0,0,0"
    return {
        "Name": "RootZero",
        "ItemDictionary": {"0": "vehicle-root-guid", "1": GUID["a"]},
        "Blueprint": root,
    }


def test_region_root_item_zero_excluded_unless_block_referenced() -> None:
    out_bytes, _ = extract_prefab_from_raw(
        _root_zero_raw(1), name="RootZero", min_pos=(0, 0, 0), max_pos=(0, 0, 0)
    )
    out = json.loads(out_bytes)
    assert out["Blueprint"]["ItemNumber"] == 0
    assert out["ItemDictionary"] == {"1": GUID["a"]}

    ref_bytes, _ = extract_prefab_from_raw(
        _root_zero_raw(0), name="RootZeroRef", min_pos=(0, 0, 0), max_pos=(0, 0, 0)
    )
    ref_out = json.loads(ref_bytes)
    assert ref_out["Blueprint"]["ItemNumber"] == 0
    assert ref_out["ItemDictionary"] == {"1": "vehicle-root-guid"}
    assert ref_out["Blueprint"]["BlockIds"] == [1]


def test_round_trip_parse_blueprint_data() -> None:
    cat = _make_catalog()
    single_bytes, _ = extract_prefab_from_raw(
        _raw(), name="Single", min_pos=(2, 1, 0), max_pos=(2, 2, 0),
        include_child_subconstructs=False, catalog=cat,
    )
    parsed_single = parse_blueprint_data(json.loads(single_bytes), cat)
    assert parsed_single.scene["summary"]["total_blocks"] == 2
    assert len(parsed_single.scene["constructs"]) == 1
    assert parsed_single.scene["name"] == "Single"
    assert parsed_single.get_block_data_map(0) == {0: _bd(b"\xaa\xbb"), 1: _bd(b"\xcc")}
    multi_bytes, multi_meta = extract_prefab_from_raw(
        _raw(), name="Multi", min_pos=(0, 0, 0), max_pos=(4, 2, 0), catalog=cat
    )
    parsed_multi = parse_blueprint_data(json.loads(multi_bytes), cat)
    assert parsed_multi.scene["summary"]["total_blocks"] == multi_meta["total_block_count"] == 7
    assert len(parsed_multi.scene["constructs"]) == 4
    assert parsed_multi.scene["summary"]["saved_total_block_count"] == 7
    assert parsed_multi.get_block_data_map(1) == {0: _bd(b"\x11")}
    sub_bytes, _ = extract_prefab_from_raw(_raw(), name="Sub", construct_index=1, catalog=cat)
    parsed_sub = parse_blueprint_data(json.loads(sub_bytes), cat)
    assert parsed_sub.scene["summary"]["total_blocks"] == 2
    assert len(parsed_sub.scene["constructs"]) == 2
