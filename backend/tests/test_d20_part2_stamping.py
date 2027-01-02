"""D20 Part 2 tests: undoable SCs tree mutations, atomic single-undo place_prefab, and apply_atomic_block_ops."""

from __future__ import annotations

import copy
import json
import math
import struct
from pathlib import Path
from typing import Any

import pytest

from ftd_cad import editor as editor_mod
from ftd_cad.blueprint import parse_blueprint_data
from ftd_cad.catalog import Catalog, CatalogItem, DEFAULT_ATTACH, DEFAULT_FLAGS, load_or_build_catalog
from ftd_cad.config import Settings, discover_prefab_files
from ftd_cad.diff import diff_blueprints
from ftd_cad.editor import BlueprintWorkspace
from ftd_cad.linter import lint_blueprint
from ftd_cad.prefab_stamp import PrefabStampError
from ftd_cad.rotations import blr_matrix, quat_mul, quat_rotate
from ftd_cad.serializer import (
    apply_construct_mutations_to_raw,
    decode_block_data_records,
    encode_block_data_records,
    merge_item_dictionary_for_sc,
    normalize_sc_local_rotation,
    format_sc_local_rotation,
)
from ftd_cad.voxel_graph import block_local_voxels

VEHICLE_GUID = "e63040c9-0027-4fd3-be30-67fe3e950140"
WOOD_GUID = "aaaaaaaa-1111-4111-8111-111111111111"
METAL_GUID = "bbbbbbbb-2222-4222-8222-222222222222"
ALLOY_GUID = "cccccccc-3333-4333-8333-333333333333"
SLOPE_L_GUID = "dddddddd-4444-4444-8444-444444444401"
SLOPE_R_GUID = "dddddddd-4444-4444-8444-444444444402"
BEAM_4M_GUID = "eeeeeeee-5555-4555-8555-555555555504"
ASYM_X_GUID = "eeeeeeee-5555-4555-8555-555555555509"
TURRET_GUID = "ffffffff-6666-4666-8666-666666666601"
SPINBLOCK_GUID = "ffffffff-6666-4666-8666-666666666602"
HEART_GUID = "99999999-7777-4777-8777-777777777701"
AMMO_GUID = "99999999-7777-4777-8777-777777777702"
DECO_GUID = "99999999-7777-4777-8777-777777777709"


def _bd_body(payload: bytes) -> bytes:
    return struct.pack("<IH", len(payload), 0) + payload


def _make_item(
    guid: str,
    name: str,
    *,
    cost: float = 5.0,
    weight: float = 40.0,
    ac: float = 40.0,
    size_neg: tuple[int, int, int] = (0, 0, 0),
    size_pos: tuple[int, int, int] = (0, 0, 0),
    lat_mirror: str | None = None,
    roles: list[str] | None = None,
    opaque: bool = True,
) -> CatalogItem:
    sx = size_neg[0] + size_pos[0] + 1
    sy = size_neg[1] + size_pos[1] + 1
    sz = size_neg[2] + size_pos[2] + 1
    lc = [
        (size_pos[0] - size_neg[0]) * 0.5,
        (size_pos[1] - size_neg[1]) * 0.5,
        (size_pos[2] - size_neg[2]) * 0.5,
    ]
    return CatalogItem(
        guid=guid,
        raw_name=name,
        display_name=name,
        category="Core_Structural",
        category_label="Structural",
        material_group="Metal",
        category_color=[0.5, 0.55, 0.6],
        lod_color=[0.55, 0.58, 0.62],
        cost=cost,
        weight=weight,
        health=1000.0,
        armour_class=ac,
        size_neg=list(size_neg),
        size_pos=list(size_pos),
        local_center=lc,
        voxel_count=sx * sy * sz,
        flags=dict(DEFAULT_FLAGS),
        attach_directions=dict(DEFAULT_ATTACH),
        roles=list(roles or []),
        mirror_lateral_guid=lat_mirror,
        is_full_opaque_box=opaque,
    )


def _build_catalog() -> Catalog:
    items = {
        WOOD_GUID: _make_item(WOOD_GUID, "Wood Block", cost=1.0, weight=10.0, ac=8.0, roles=["armor"]),
        METAL_GUID: _make_item(METAL_GUID, "Metal Block", cost=5.0, weight=40.0, ac=40.0, roles=["armor"]),
        ALLOY_GUID: _make_item(ALLOY_GUID, "Alloy Block", cost=5.0, weight=5.0, ac=35.0, roles=["armor"]),
        SLOPE_L_GUID: _make_item(
            SLOPE_L_GUID,
            "Metal Slope Left",
            cost=5.0,
            weight=30.0,
            ac=40.0,
            lat_mirror=SLOPE_R_GUID,
            roles=["armor"],
            opaque=False,
        ),
        SLOPE_R_GUID: _make_item(
            SLOPE_R_GUID,
            "Metal Slope Right",
            cost=5.0,
            weight=30.0,
            ac=40.0,
            lat_mirror=SLOPE_L_GUID,
            roles=["armor"],
            opaque=False,
        ),
        BEAM_4M_GUID: _make_item(
            BEAM_4M_GUID,
            "Metal Beam 4m",
            cost=20.0,
            weight=160.0,
            ac=40.0,
            size_neg=(0, 0, 0),
            size_pos=(0, 0, 3),
            roles=["armor"],
        ),
        ASYM_X_GUID: _make_item(
            ASYM_X_GUID,
            "Asym X Block 2m",
            cost=10.0,
            weight=80.0,
            ac=40.0,
            size_neg=(1, 0, 0),
            size_pos=(0, 0, 0),
            roles=["armor"],
        ),
        TURRET_GUID: _make_item(TURRET_GUID, "Two Axis Turret", cost=50.0, weight=100.0, ac=20.0, roles=["subconstruct_mount"]),
        SPINBLOCK_GUID: _make_item(SPINBLOCK_GUID, "Spin Block", cost=30.0, weight=60.0, ac=20.0, roles=["subconstruct_mount"]),
        HEART_GUID: _make_item(HEART_GUID, "AI Mainframe", cost=100.0, weight=50.0, ac=15.0, roles=["heart"]),
        AMMO_GUID: _make_item(AMMO_GUID, "Ammo Box", cost=25.0, weight=20.0, ac=10.0, roles=["volatile"]),
        DECO_GUID: _make_item(DECO_GUID, "Deco Flag", cost=1.0, weight=0.0, ac=1.0, roles=["decoration"], opaque=False),
    }
    return Catalog(
        items,
        meshes={},
        base_item_count=len(items),
        dup_item_count=0,
        mesh_count=0,
        resolved_mesh_count=0,
        mod_count=1,
        extra_mod_item_count=0,
        game_dir="",
        cache_path="",
        built_at="2027-01-02T00:00:00Z",
    )


def _sc_node(
    blocks: list[tuple[int, tuple[int, int, int], int]],
    *,
    item_number: int = 10,
    pid: int = 1,
    local_pos: str = "0,0,0",
    local_rot: str = "0,0,0,1",
    name: str | None = "SubObj",
    bci: list[int] | None = None,
    block_data: str = "",
    col: Any = None,
    scs: list[dict[str, Any]] | None = None,
    bp1: list[str] | None = None,
    bp2: list[str] | None = None,
    bei: list[float] | None = None,
) -> dict[str, Any]:
    n = len(blocks)
    node: dict[str, Any] = {
        "ItemNumber": item_number,
        "PersistentSubObjectIndex": pid,
        "LocalPosition": local_pos,
        "LocalRotation": local_rot,
        "BlockIds": [b[0] for b in blocks],
        "BLP": [f"{b[1][0]},{b[1][1]},{b[1][2]}" for b in blocks],
        "BLR": [b[2] for b in blocks],
        "BCI": list(bci) if bci is not None else [0] * n,
        "BlockData": block_data,
        "BlockState": f"=0,{n}" if n else "",
        "BlockCount": n,
        "AliveCount": n,
        "TotalBlockCount": n,
        "COL": col,
        "SCs": list(scs) if scs is not None else [],
    }
    if name is not None:
        node["blueprintName"] = name
    if bp1 is not None:
        node["BP1"] = list(bp1)
    if bp2 is not None:
        node["BP2"] = list(bp2)
    if bei is not None:
        node["BEI"] = list(bei)
    return node


def _wrap_prefab(
    bp_node: dict[str, Any],
    item_dict: dict[str, str],
    *,
    name: str = "TestPrefab",
) -> dict[str, Any]:
    return {
        "Name": name,
        "Version": 1,
        "FileModelVersion": {"Major": 1, "Minor": 0},
        "ItemDictionary": dict(item_dict),
        "Blueprint": bp_node,
    }


def _make_host_workspace(
    catalog: Catalog,
    *,
    root_blocks: list[tuple[int, tuple[int, int, int], int]] | None = None,
    scs: list[dict[str, Any]] | None = None,
    item_dict: dict[str, str] | None = None,
    name: str = "HostCraft",
) -> BlueprintWorkspace:
    idict = item_dict or {
        "0": VEHICLE_GUID,
        "1": WOOD_GUID,
        "2": METAL_GUID,
        "10": TURRET_GUID,
        "11": SPINBLOCK_GUID,
        "12": HEART_GUID,
    }
    col_palette = ["0,0,0,0", "1,0,0,1", "0,1,0,1", "0,0,1,1"] + ["0.5,0.5,0.5,1"] * 28
    root_b = root_blocks if root_blocks is not None else [(2, (0, 0, 0), 0)]
    root = _sc_node(
        root_b,
        item_number=0,
        pid=0,
        local_pos="0,0,0",
        local_rot="0,0,0,1",
        name=name,
        col=col_palette,
        scs=scs or [],
    )
    raw = {
        "Name": name,
        "Version": 1,
        "FileModelVersion": {"Major": 1, "Minor": 0},
        "ItemDictionary": idict,
        "SavedTotalBlockCount": len(root_b),
        "SavedMaterialCost": 0.0,
        "ContainedMaterialCost": 0.0,
        "Blueprint": root,
    }
    return BlueprintWorkspace(
        workspace_id="ws_test",
        name=name,
        source_path=None,
        catalog=catalog,
        raw_data=raw,
    )


def _occupied_voxels_in_construct(ws: BlueprintWorkspace, c_idx: int) -> set[tuple[int, int, int]]:
    loaded = ws.current_loaded
    voxels: set[tuple[int, int, int]] = set()
    for rec in loaded.construct_blocks[c_idx]:
        for vx in block_local_voxels(rec):
            assert vx not in voxels, f"Overlap detected at {vx} in construct {c_idx}!"
            voxels.add(vx)
    return voxels


# ---------------------------------------------------------------------------
# 1. Single-construct stamp_blocks: yaw 0..3, BLR 0..23, mirror_x + multi-voxel
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("yaw", [0, 1, 2, 3])
def test_stamp_blocks_yaw_all_four_and_roundtrip(yaw: int) -> None:
    cat = _build_catalog()
    ws = BlueprintWorkspace.create_blank(cat, name="Blank")
    prefab = _wrap_prefab(
        _sc_node(
            [
                (1, (0, 0, 0), 0),  # Metal block at origin
                (2, (1, 0, 0), 0),  # 4m beam along +Z from (1,0,0) -> (1,0,0..3)
                (3, (2, 0, 1), 1),  # Slope L rotated yaw 1
            ],
            pid=-1,
            local_rot="0,0,0,0",
        ),
        {"1": METAL_GUID, "2": BEAM_4M_GUID, "3": SLOPE_L_GUID},
        name="HullSection",
    )
    snap_prefab = copy.deepcopy(prefab)

    resp = ws.place_prefab(
        prefab,
        construct_index=0,
        position=(10, 5, -3),
        yaw=yaw,
        mode="auto",
        response_mode="delta",
    )
    assert prefab == snap_prefab  # input never mutated
    assert resp["response_mode"] == "delta"
    assert resp["last_op"]["type"] == "place_prefab"
    assert resp["last_op"]["mode"] == "stamp_blocks"
    assert resp["last_op"]["placed"] == 3
    assert resp["last_op"]["deleted"] == 0
    assert resp["last_op"]["skipped"] == 0
    assert resp["last_op"]["attached_subconstructs"] == 0

    # Verify exact rigid rotation of every occupied voxel with ZERO overlap.
    rm = blr_matrix(yaw)
    expected_voxels: set[tuple[int, int, int]] = set()
    orig_voxels = [
        (0, 0, 0),
        (1, 0, 0), (1, 0, 1), (1, 0, 2), (1, 0, 3),
        (2, 0, 1),
    ]
    for vx, vy, vz in orig_voxels:
        rx = rm[0][0] * vx + rm[0][1] * vy + rm[0][2] * vz
        ry = rm[1][0] * vx + rm[1][1] * vy + rm[1][2] * vz
        rz = rm[2][0] * vx + rm[2][1] * vy + rm[2][2] * vz
        expected_voxels.add((10 + rx, 5 + ry, -3 + rz))

    actual_voxels = _occupied_voxels_in_construct(ws, 0)
    assert actual_voxels == expected_voxels

    # Round-trip serialize & re-parse.
    exported = ws.export_bytes()
    reparsed = parse_blueprint_data(json.loads(exported.decode("utf-8")), cat)
    assert reparsed.scene["summary"]["total_blocks"] == 3

    # Undo -> back to blank.
    undo_resp = ws.undo_response(response_mode="delta")
    assert undo_resp["response_mode"] == "delta"
    assert ws.current_loaded.scene["summary"]["total_blocks"] == 0

    # Redo -> exact voxel restoration.
    redo_resp = ws.redo_response(response_mode="delta")
    assert redo_resp["response_mode"] == "delta"
    assert _occupied_voxels_in_construct(ws, 0) == expected_voxels


@pytest.mark.parametrize("rot_idx", list(range(24)))
def test_stamp_blocks_all_24_blr_states_zero_drift(rot_idx: int) -> None:
    cat = _build_catalog()
    ws = BlueprintWorkspace.create_blank(cat, name="All24")
    prefab = _wrap_prefab(
        _sc_node(
            [
                (1, (0, 0, 0), 0),  # 4m beam along +Z
                (2, (1, 0, 0), 0),  # Asym X block covering (0,0,0)? Wait: put at (2,0,0) so voxels (1,0,0),(2,0,0)
            ],
            pid=-1,
            local_rot="0,0,0,0",
        ),
        {"1": BEAM_4M_GUID, "2": ASYM_X_GUID},
    )
    # Fix second block position to (2,0,0) so voxels are (1,0,0),(2,0,0) - disjoint from beam at (0,0,0..3)
    prefab["Blueprint"]["BLP"][1] = "2,0,0"

    ws.place_prefab(prefab, position=(3, -2, 7), rotation_index=rot_idx, mode="stamp_blocks")

    rm = blr_matrix(rot_idx)
    orig_voxels = [(0, 0, 0), (0, 0, 1), (0, 0, 2), (0, 0, 3), (1, 0, 0), (2, 0, 0)]
    expected = {
        (
            3 + rm[0][0] * x + rm[0][1] * y + rm[0][2] * z,
            -2 + rm[1][0] * x + rm[1][1] * y + rm[1][2] * z,
            7 + rm[2][0] * x + rm[2][1] * y + rm[2][2] * z,
        )
        for x, y, z in orig_voxels
    }
    assert _occupied_voxels_in_construct(ws, 0) == expected


@pytest.mark.parametrize("yaw", [0, 1, 2, 3])
def test_stamp_blocks_mirror_x_chiral_slopes_and_multivoxel_beams(yaw: int) -> None:
    cat = _build_catalog()
    ws = BlueprintWorkspace.create_blank(cat, name="MirrorTest")
    # Prefab has:
    # - 4m beam at (2,0,0) rotated BLR=1 (occupies (2,0,0),(3,0,0),(4,0,0),(5,0,0))
    # - Asym X block at (2,1,0) BLR=0 (occupies (1,1,0),(2,1,0))
    # - Chiral SLOPE_L at (3,1,0) BLR=0 (occupies (3,1,0), should swap to SLOPE_R)
    prefab = _wrap_prefab(
        _sc_node(
            [
                (1, (2, 0, 0), 1),
                (2, (2, 1, 0), 0),
                (3, (3, 1, 0), 0),
            ],
            pid=-1,
            local_rot="0,0,0,0",
        ),
        {"1": BEAM_4M_GUID, "2": ASYM_X_GUID, "3": SLOPE_L_GUID},
    )
    ws.place_prefab(prefab, position=(10, 0, 0), yaw=yaw, mirror_x=True, mode="stamp_blocks")

    rm = blr_matrix(yaw)
    orig_voxels = [
        (2, 0, 0), (3, 0, 0), (4, 0, 0), (5, 0, 0),
        (1, 1, 0), (2, 1, 0),
        (3, 1, 0),
    ]
    # First mirror X -> (-x, y, z), then rotate by yaw, then translate by (10, 0, 0).
    expected: set[tuple[int, int, int]] = set()
    for x, y, z in orig_voxels:
        mx, my, mz = -x, y, z
        rx = rm[0][0] * mx + rm[0][1] * my + rm[0][2] * mz
        ry = rm[1][0] * mx + rm[1][1] * my + rm[1][2] * mz
        rz = rm[2][0] * mx + rm[2][1] * my + rm[2][2] * mz
        expected.add((10 + rx, ry, rz))

    assert _occupied_voxels_in_construct(ws, 0) == expected
    # Chiral slope must have swapped to SLOPE_R_GUID!
    guids = {rec.guid for rec in ws.current_loaded.construct_blocks[0]}
    assert SLOPE_R_GUID in guids
    assert SLOPE_L_GUID not in guids


def test_stamp_blocks_bp1_bp2_emitted_when_host_empty_and_missing_guid_safe() -> None:
    cat = _build_catalog()
    ws = _make_host_workspace(cat, root_blocks=[(1, (0, 0, 0), 0)])  # Wood (id 1) at origin, no BP1/BP2
    # Prefab has block 0 mapped to ALLOY_GUID (id 2) with BP1/BP2, and block 1 with missing GUID (raw id 1!)
    # Raw id 1 exists in HOST as WOOD_GUID — must NEVER fall back to WOOD_GUID!
    prefab = _wrap_prefab(
        _sc_node(
            [
                (2, (1, 0, 0), 0),
                (1, (2, 0, 0), 0),
            ],
            pid=-1,
            local_rot="0,0,0,0",
            bp1=["1,2,3,4", "9,8,7,6"],
            bp2=["0.1,0.2,0.3,0.4", "0,0,0,0"],
        ),
        {"2": ALLOY_GUID},  # Note "1" intentionally missing!
    )
    ws.place_prefab(prefab, position=(0, 0, 0), mode="stamp_blocks")
    raw = ws.materialize_raw()
    bp = raw["Blueprint"]
    assert bp["BP1"] == ["0,0,0,0", "1,2,3,4", "9,8,7,6"]
    assert bp["BP2"] == ["0,0,0,0", "0.1,0.2,0.3,0.4", "0,0,0,0"]

    reparsed = parse_blueprint_data(json.loads(ws.export_bytes().decode("utf-8")), cat)
    blocks = list(reparsed.construct_blocks[0])
    assert blocks[0].guid == WOOD_GUID
    assert blocks[1].guid == ALLOY_GUID
    # Block 2 had missing GUID in prefab -> must remain unmapped (guid is None), NOT WOOD_GUID!
    assert blocks[2].guid is None
    assert blocks[2].mapped is False
    assert blocks[2].block_id != 1


# ---------------------------------------------------------------------------
# 2. Parameter validation & collision modes ("error", "skip", "overwrite")
# ---------------------------------------------------------------------------


def test_place_prefab_validation_errors_no_mutation() -> None:
    cat = _build_catalog()
    ws = _make_host_workspace(cat, root_blocks=[(2, (0, 0, 0), 0)])
    prefab = _wrap_prefab(_sc_node([(1, (1, 0, 0), 0)], pid=-1, local_rot="0,0,0,0"), {"1": METAL_GUID})

    with pytest.raises(PrefabStampError):
        ws.place_prefab(prefab, position=(True, 0, 0))  # type: ignore[arg-type]
    with pytest.raises(PrefabStampError):
        ws.place_prefab(prefab, position=(float("nan"), 0, 0))  # type: ignore[arg-type]
    with pytest.raises(PrefabStampError):
        ws.place_prefab(prefab, yaw=4)
    with pytest.raises(PrefabStampError):
        ws.place_prefab(prefab, yaw=True)  # type: ignore[arg-type]
    with pytest.raises(PrefabStampError):
        ws.place_prefab(prefab, rotation_index=24)
    with pytest.raises(PrefabStampError):
        ws.place_prefab(prefab, yaw=1, rotation_index=2)
    with pytest.raises(PrefabStampError):
        ws.place_prefab(prefab, mirror_x=1)  # type: ignore[arg-type]
    with pytest.raises(PrefabStampError):
        ws.place_prefab(prefab, preserve_block_data="yes")  # type: ignore[arg-type]
    with pytest.raises(PrefabStampError):
        ws.place_prefab(prefab, mode="invalid_mode")
    with pytest.raises(PrefabStampError):
        ws.place_prefab(prefab, collision_mode="explode")
    with pytest.raises(PrefabStampError):
        ws.place_prefab(prefab, construct_index=99)

    assert ws.revision == 0
    assert ws.dirty is False
    assert ws.current_loaded.scene["summary"]["total_blocks"] == 1


def test_place_prefab_block_cap_rejected_before_mutation(monkeypatch: pytest.MonkeyPatch) -> None:
    cat = _build_catalog()
    ws = BlueprintWorkspace.create_blank(cat, name="CapTest")
    monkeypatch.setattr(editor_mod, "MAX_OPS_BLOCKS_PER_CALL", 2)
    prefab = _wrap_prefab(
        _sc_node([(1, (0, 0, 0), 0), (1, (1, 0, 0), 0), (1, (2, 0, 0), 0)], pid=-1, local_rot="0,0,0,0"),
        {"1": METAL_GUID},
    )
    with pytest.raises(PrefabStampError, match="exceeding maximum"):
        ws.place_prefab(prefab, mode="stamp_blocks")
    assert ws.revision == 0
    assert ws.current_loaded.scene["summary"]["total_blocks"] == 0


def test_place_prefab_collision_modes_error_skip_overwrite() -> None:
    cat = _build_catalog()
    ws = _make_host_workspace(
        cat,
        root_blocks=[(1, (0, 0, 0), 0), (1, (1, 0, 0), 0)],  # 2 wood blocks
    )
    prefab = _wrap_prefab(
        _sc_node(
            [(1, (0, 0, 0), 0), (1, (2, 0, 0), 0)],  # 1 collides at (0,0,0), 1 free at (2,0,0)
            pid=-1,
            local_rot="0,0,0,0",
        ),
        {"1": ALLOY_GUID},
    )

    # 1) collision_mode="error": raises with coordinate and performs ZERO mutation.
    with pytest.raises(PrefabStampError, match=r"\[0, 0, 0\]"):
        ws.place_prefab(prefab, position=(0, 0, 0), collision_mode="error")
    assert ws.revision == 0
    assert ws.current_loaded.scene["summary"]["total_blocks"] == 2
    assert ws.get_block(0, 0)["guid"] == WOOD_GUID

    # 2) collision_mode="skip": skips colliding block, stamps free block.
    skip_resp = ws.place_prefab(prefab, position=(0, 0, 0), collision_mode="skip")
    assert skip_resp["last_op"]["placed"] == 1
    assert skip_resp["last_op"]["skipped"] == 1
    assert skip_resp["last_op"]["deleted"] == 0
    assert ws.current_loaded.scene["summary"]["total_blocks"] == 3
    assert ws.get_block(0, 0)["guid"] == WOOD_GUID
    ws.undo()
    assert ws.current_loaded.scene["summary"]["total_blocks"] == 2

    # 3) collision_mode="overwrite": atomically deletes colliding wood block and places both alloy blocks.
    ovr_resp = ws.place_prefab(prefab, position=(0, 0, 0), collision_mode="overwrite")
    assert ovr_resp["last_op"]["placed"] == 2
    assert ovr_resp["last_op"]["deleted"] == 1
    assert ovr_resp["last_op"]["skipped"] == 0
    assert ws.current_loaded.scene["summary"]["total_blocks"] == 3
    by_pos = {tuple(r.local_position): r.guid for r in ws.current_loaded.construct_blocks[0]}
    assert by_pos == {(0, 0, 0): ALLOY_GUID, (1, 0, 0): WOOD_GUID, (2, 0, 0): ALLOY_GUID}

    # Single undo restores original wood block at (0,0,0)!
    ws.undo()
    by_pos_undo = {tuple(r.local_position): r.guid for r in ws.current_loaded.construct_blocks[0]}
    assert by_pos_undo == {(0, 0, 0): WOOD_GUID, (1, 0, 0): WOOD_GUID}
    ws.redo()
    by_pos_redo = {tuple(r.local_position): r.guid for r in ws.current_loaded.construct_blocks[0]}
    assert by_pos_redo == {(0, 0, 0): ALLOY_GUID, (1, 0, 0): WOOD_GUID, (2, 0, 0): ALLOY_GUID}


# ---------------------------------------------------------------------------
# 3. Multi-construct attach_subconstruct, nested SCs, editing inside attached SC
# ---------------------------------------------------------------------------


def test_attach_subconstruct_nested_sc_remapping_col_and_editing_inside() -> None:
    cat = _build_catalog()
    # Host has existing spinblock with PersistentSubObjectIndex=1.
    existing_sc = _sc_node([(2, (0, 0, 0), 0)], item_number=11, pid=1, local_pos="0,1,0", name="HostSpin")
    ws = _make_host_workspace(
        cat,
        root_blocks=[(2, (0, 0, 0), 0), (12, (0, 0, -1), 0)],
        scs=[existing_sc],
    )

    # Nested subobject: Turret (pid=1 collides with host!, LocalRotation="0,0,0,0", COL=null)
    # -> Mantlet (pid=1 duplicate!, LocalRotation="0,0,0,0", COL=null)
    # ItemDictionary uses overlapping numeric IDs 1, 2, 3 (and missing ID 99!)
    mantlet = _sc_node(
        [(2, (0, 0, 1), 0), (99, (0, 1, 1), 0)],  # 99 has NO GUID in prefab ItemDictionary
        item_number=3,
        pid=1,
        local_pos="0,2,0",
        local_rot="0,0,0,0",
        name="Mantlet",
        col=None,
    )
    turret = _sc_node(
        [(1, (0, 0, 0), 0)],
        item_number=4,
        pid=1,
        local_pos="0,0,0",
        local_rot="0,0,0,0",
        name="APSTurret",
        col=None,
        scs=[mantlet],
    )
    subobj = _wrap_prefab(
        turret,
        {"1": ALLOY_GUID, "2": AMMO_GUID, "3": SPINBLOCK_GUID, "4": TURRET_GUID},
        name="APSTurret",
    )

    # Attach onto existing HostSpin (construct_index=1) with yaw=1 (90 deg around +Y)
    resp = ws.place_prefab(
        subobj,
        construct_index=1,
        position=(0, 3, 0),
        yaw=1,
        mode="attach_subconstruct",
        source_kind="subobject",
        response_mode="delta",
    )
    # Topology changed -> MUST fall back to response_mode="full"
    assert resp["response_mode"] == "full"
    assert resp["patch"] is None
    assert resp["last_op"]["mode"] == "attach_subconstruct"
    assert resp["last_op"]["attached_subconstructs"] == 2
    assert resp["last_op"]["attached_subconstruct_blocks"] == 3
    assert resp["last_op"]["placed"] == 3
    assert resp["last_op"]["attached_construct_indices"] == [2, 3]

    # Verify persistent indices are unique and positive across all SCs.
    constructs = resp["scene"]["constructs"]
    assert len(constructs) == 4
    pids = [c["persistent_index"] for c in constructs[1:]]
    assert all(p > 0 for p in pids)
    assert len(set(pids)) == 3
    assert constructs[2]["parent_index"] == 1
    assert constructs[3]["parent_index"] == 2

    # Verify normalized LocalRotation, inherited COL, and remapped ItemNumber + BlockIds in exported JSON.
    raw = ws.materialize_raw()
    turret_raw = raw["Blueprint"]["SCs"][0]["SCs"][0]
    mantlet_raw = turret_raw["SCs"][0]
    assert turret_raw["LocalPosition"] == "0,3,0"
    assert turret_raw["LocalRotation"] != "0,0,0,0"
    assert mantlet_raw["LocalRotation"] == "0,0,0,1"
    assert turret_raw["COL"] == raw["Blueprint"]["COL"]
    assert mantlet_raw["COL"] == raw["Blueprint"]["COL"]
    assert raw["ItemDictionary"][str(turret_raw["ItemNumber"])] == TURRET_GUID
    assert raw["ItemDictionary"][str(mantlet_raw["ItemNumber"])] == SPINBLOCK_GUID
    # Missing-GUID block (raw id 99) must NOT map to any host GUID.
    unmapped_bid = mantlet_raw["BlockIds"][1]
    assert str(unmapped_bid) not in raw["ItemDictionary"]

    # Round-trip parse exported JSON.
    reparsed = parse_blueprint_data(json.loads(ws.export_bytes().decode("utf-8")), cat)
    assert len(reparsed.construct_blocks) == 4
    assert reparsed.scene["summary"]["total_blocks"] == 6
    assert reparsed.construct_blocks[3][1].guid is None
    assert reparsed.construct_blocks[3][1].mapped is False

    # Edit blocks INSIDE the newly attached turret (construct_index=2)!
    edit_resp = ws.apply_operation_response(
        {
            "type": "place_blocks",
            "construct_index": 2,
            "blocks": [{"guid": METAL_GUID, "position": [1, 0, 0], "rotation_index": 0, "color_index": 1}],
        },
        response_mode="delta",
    )
    assert edit_resp["response_mode"] == "delta"
    assert ws.current_loaded.scene["summary"]["total_blocks"] == 7
    assert len(ws.current_loaded.construct_blocks[2]) == 2

    # Round-trip after editing inside attached SC.
    reparsed2 = parse_blueprint_data(json.loads(ws.export_bytes().decode("utf-8")), cat)
    assert len(reparsed2.construct_blocks[2]) == 2
    assert reparsed2.construct_blocks[2][1].guid == METAL_GUID
    assert reparsed2.construct_blocks[2][1].color_index == 1

    # Undo edit inside turret, then undo attach, then redo attach, then redo edit!
    ws.undo()
    assert ws.current_loaded.scene["summary"]["total_blocks"] == 6
    assert len(ws.current_loaded.construct_blocks[2]) == 1

    undo_attach = ws.undo_response(response_mode="delta")
    assert undo_attach["response_mode"] == "full"
    assert len(ws.current_loaded.construct_blocks) == 2
    assert ws.current_loaded.scene["summary"]["total_blocks"] == 3

    ws.redo()
    assert len(ws.current_loaded.construct_blocks) == 4
    assert ws.current_loaded.scene["summary"]["total_blocks"] == 6

    ws.redo()
    assert len(ws.current_loaded.construct_blocks[2]) == 2
    assert ws.current_loaded.scene["summary"]["total_blocks"] == 7


def test_attach_subconstruct_mirror_x_mirrors_inner_blocks_and_child_sc() -> None:
    cat = _build_catalog()
    ws = BlueprintWorkspace.create_blank(cat, name="MirrorSC")
    child = _sc_node(
        [(1, (2, 0, 0), 0)],  # Slope L at (2,0,0) inside child
        item_number=2,
        pid=2,
        local_pos="3,1,0",
        local_rot="0,0.70710678,0,0.70710678",  # +90 deg yaw
        name="ChildSC",
    )
    parent = _sc_node(
        [(1, (1, 0, 0), 0)],  # Slope L at (1,0,0) inside parent
        item_number=2,
        pid=1,
        local_pos="0,0,0",
        local_rot="0,0,0,1",
        name="ParentSC",
        scs=[child],
    )
    subobj = _wrap_prefab(parent, {"1": SLOPE_L_GUID, "2": TURRET_GUID}, name="ChiralTurret")

    ws.place_prefab(subobj, position=(0, 5, 0), mirror_x=True, mode="attach_subconstruct")
    loaded = ws.current_loaded
    assert len(loaded.construct_blocks) == 3
    # Parent SC block mirrored to (-1, 0, 0) and swapped to SLOPE_R!
    p_blk = loaded.construct_blocks[1][0]
    assert p_blk.guid == SLOPE_R_GUID
    assert p_blk.local_position == [-1, 0, 0]
    # Child SC LocalPosition X negated to -3, and its inner block mirrored to (-2, 0, 0) as SLOPE_R!
    assert loaded.scene["constructs"][2]["local_position"] == [-3.0, 1.0, 0.0]
    c_blk = loaded.construct_blocks[2][0]
    assert c_blk.guid == SLOPE_R_GUID
    assert c_blk.local_position == [-2, 0, 0]


# ---------------------------------------------------------------------------
# 4. Region prefab with child SCs stamped in stamp_blocks mode (single undo!)
# ---------------------------------------------------------------------------


def test_region_prefab_with_child_scs_stamped_atomically_single_undo() -> None:
    cat = _build_catalog()
    ws = _make_host_workspace(cat, root_blocks=[(1, (5, 0, 0), 0)])  # Wood at (5,0,0) will be overwritten!

    child_turret = _sc_node(
        [(2, (0, 1, 0), 0)],
        item_number=3,
        pid=5,
        local_pos="2,1,0",
        local_rot="0,0,0,1",
        name="DeckTurret",
    )
    region_prefab = _wrap_prefab(
        _sc_node(
            [(1, (0, 0, 0), 0), (1, (1, 0, 0), 0)],  # root blocks
            item_number=0,
            pid=-1,
            local_pos="0,0,0",
            local_rot="0,0,0,0",
            scs=[child_turret],
        ),
        {"1": ALLOY_GUID, "2": METAL_GUID, "3": TURRET_GUID},
        name="DeckWithTurret",
    )

    # Stamp at (5, 0, 0) with yaw=1 (+90 deg: +X -> -Z), overwrite wood at (5,0,0)!
    resp = ws.place_prefab(
        region_prefab,
        position=(5, 0, 0),
        yaw=1,
        mode="stamp_blocks",
        collision_mode="overwrite",
        response_mode="delta",
    )
    assert resp["response_mode"] == "full"  # attached child SC -> full fallback
    assert resp["last_op"]["mode"] == "stamp_blocks"
    assert resp["last_op"]["stamped_blocks"] == 2
    assert resp["last_op"]["deleted"] == 1
    assert resp["last_op"]["attached_subconstructs"] == 1
    assert resp["last_op"]["attached_subconstruct_blocks"] == 1
    assert resp["last_op"]["placed"] == 3
    assert ws.undo_stack and len(ws.undo_stack) == 1

    loaded = ws.current_loaded
    assert len(loaded.construct_blocks) == 2
    root_positions = {tuple(r.local_position): r.guid for r in loaded.construct_blocks[0]}
    # (0,0,0) -> (5,0,0); (1,0,0) rotated yaw=1 -> (0,0,-1) + (5,0,0) = (5,0,-1)
    assert root_positions == {(5, 0, 0): ALLOY_GUID, (5, 0, -1): ALLOY_GUID}
    # Child turret LocalPosition (2,1,0) rotated yaw=1 -> (0,1,-2) + (5,0,0) = (5,1,-2)
    assert loaded.scene["constructs"][1]["local_position"] == [5.0, 1.0, -2.0]

    # ONE undo reverses stamped root blocks, overwritten wood block, AND attached child SC!
    ws.undo()
    assert len(ws.current_loaded.construct_blocks) == 1
    assert ws.current_loaded.scene["summary"]["total_blocks"] == 1
    assert ws.current_loaded.construct_blocks[0][0].guid == WOOD_GUID
    assert ws.current_loaded.construct_blocks[0][0].local_position == [5, 0, 0]

    # ONE redo restores everything cleanly!
    ws.redo()
    assert len(ws.current_loaded.construct_blocks) == 2
    assert ws.current_loaded.scene["summary"]["total_blocks"] == 3


# ---------------------------------------------------------------------------
# 5. Mid-tree SC insertion, DFS index shifting, diff & lint parity
# ---------------------------------------------------------------------------


def test_mid_tree_sc_insertion_shifts_indices_and_preserves_diff_lint_parity() -> None:
    cat = _build_catalog()
    # Tree:
    # 0: Hull (metal + heart)
    # 1: SpinA (parent=0)
    #   2: SubA1 (parent=1)
    # 3: TurretB (parent=0)
    #   4: SubB1 (parent=3)
    sub_a1 = _sc_node([(2, (0, 1, 0), 0)], item_number=10, pid=2, local_pos="0,1,0", name="SubA1")
    spin_a = _sc_node([(2, (0, 0, 0), 0)], item_number=11, pid=1, local_pos="0,2,0", name="SpinA", scs=[sub_a1])
    sub_b1 = _sc_node([(2, (0, 1, 0), 0)], item_number=10, pid=4, local_pos="0,1,0", name="SubB1")
    turret_b = _sc_node([(2, (0, 0, 0), 0)], item_number=10, pid=3, local_pos="0,2,5", name="TurretB", scs=[sub_b1])
    ws = _make_host_workspace(
        cat,
        root_blocks=[(2, (0, 0, 0), 0), (12, (0, 1, 0), 0)],
        scs=[spin_a, turret_b],
    )

    # Prime BOTH incremental diff and incremental lint BEFORE tree mutation!
    d0 = ws.diff_against_original(align_origin=False)
    assert d0.scene["summary"]["added_blocks"] == 0
    l0 = ws.lint_current()
    assert l0.scene["summary"]["total_blocks"] == 6

    # Place a regular block on TurretB (index 3) first so undo stack has pre-shift edit too.
    ws.apply_operation(
        {
            "type": "place_blocks",
            "construct_index": 3,
            "blocks": [{"guid": METAL_GUID, "position": [1, 0, 0], "rotation_index": 0, "color_index": 0}],
        }
    )
    assert ws.diff_against_original().scene["summary"]["added_blocks"] == 1

    # Now insert a 2-level SC subtree under SpinA (construct_index=1)!
    # Expected DFS indices after insertion:
    # 0: Hull, 1: SpinA, 2: SubA1, 3: InsertedParent (p=1), 4: InsertedChild (p=3), 5: TurretB (p=0), 6: SubB1 (p=5)
    ins_child = _sc_node([(1, (0, 0, 1), 0)], item_number=2, pid=2, local_pos="0,1,0", name="InsChild")
    ins_parent = _sc_node([(1, (0, 0, 0), 0)], item_number=2, pid=1, local_pos="1,0,0", name="InsParent", scs=[ins_child])
    subobj = _wrap_prefab(ins_parent, {"1": ALLOY_GUID, "2": TURRET_GUID}, name="InsParent")

    ws.place_prefab(subobj, construct_index=1, position=(2, 0, 0), mode="attach_subconstruct")

    names = [cs.name for cs in ws._constructs]
    parents = [cs.parent_index for cs in ws._constructs]
    assert names == ["HostCraft" if False else "Main Hull", "SpinA", "SubA1", "InsParent", "InsChild", "TurretB", "SubB1"]
    assert parents == [None, 0, 1, 1, 3, 0, 5]

    # Verify every single live _WorkspaceBlock.construct_index matches its owning cs.index!
    for idx, cs in enumerate(ws._constructs):
        assert cs.index == idx
        for blk in cs.slots:
            if blk is not None:
                assert blk.construct_index == idx

    # Verify serialize -> re-parse round-trip!
    reparsed = parse_blueprint_data(json.loads(ws.export_bytes().decode("utf-8")), cat)
    assert [c["name"] for c in reparsed.scene["constructs"]] == names
    assert [c["parent_index"] for c in reparsed.scene["constructs"]] == parents
    assert reparsed.scene["summary"]["total_blocks"] == 9

    # Verify diff_against_original has 100% parity with full diff_blueprints!
    ws_diff = ws.diff_against_original(align_origin=False)
    ref_diff = diff_blueprints(ws.original_loaded, ws.current_loaded, cat, align_origin=False)
    assert ws_diff.scene["summary"] == ref_diff.scene["summary"]
    assert len(ws_diff.scene["constructs"]) == len(ref_diff.scene["constructs"])

    # Verify stale l0 snapshot still safely answers get_armor_profile after tree mutation!
    stale_prof = l0.get_armor_profile(0)
    assert stale_prof is not None

    # Verify lint_current has 100% parity with full lint_blueprint!
    ws_lint = ws.lint_current()
    ref_lint = lint_blueprint(ws.current_loaded, cat)
    assert ws_lint.scene["summary"] == ref_lint.scene["summary"]
    assert len(ws_lint.scene["findings"]) == len(ref_lint.scene["findings"])

    # Undo mid-tree SC insertion -> baseline topology restored!
    ws.undo()
    assert [cs.name for cs in ws._constructs] == ["Main Hull", "SpinA", "SubA1", "TurretB", "SubB1"]
    assert [cs.parent_index for cs in ws._constructs] == [None, 0, 1, 0, 3]
    assert ws._construct_tree_modified is False

    # Incremental diff must re-enable cleanly after undo restores baseline topology!
    d_after_undo = ws.diff_against_original(align_origin=False)
    assert ws._incremental_diff is not None
    assert d_after_undo.scene["summary"]["added_blocks"] == 1  # the TurretB block edit is still present
    ref_undo_diff = diff_blueprints(ws.original_loaded, ws.current_loaded, cat, align_origin=False)
    assert d_after_undo.scene["summary"] == ref_undo_diff.scene["summary"]

    # Lint after undo matches full lint_blueprint!
    l_after_undo = ws.lint_current()
    ref_undo_lint = lint_blueprint(ws.current_loaded, cat)
    assert l_after_undo.scene["summary"] == ref_undo_lint.scene["summary"]

    # Undo the earlier TurretB block edit as well -> back to 0 edits!
    ws.undo()
    assert ws.diff_against_original(align_origin=False).scene["summary"]["added_blocks"] == 0
    assert ws.dirty is False

    # Redo both steps -> exact restoration!
    ws.redo()
    ws.redo()
    assert [cs.name for cs in ws._constructs] == names
    assert [cs.parent_index for cs in ws._constructs] == parents
    assert ws.current_loaded.scene["summary"]["total_blocks"] == 9


# ---------------------------------------------------------------------------
# 6. BlockData preservation & warning count
# ---------------------------------------------------------------------------


def test_place_prefab_block_data_preservation_and_warnings() -> None:
    cat = _build_catalog()
    bd0 = _bd_body(b"\x01\x02\x03\x04")
    bd1 = _bd_body(b"\xaa\xbb\xcc")
    bd_stream = encode_block_data_records({0: bd0, 1: bd1})
    prefab = _wrap_prefab(
        _sc_node(
            [(1, (0, 0, 0), 0), (1, (1, 0, 0), 0)],
            pid=-1,
            local_rot="0,0,0,0",
            block_data=bd_stream,
        ),
        {"1": METAL_GUID},
    )

    # Case A: Untransformed stamp -> preserved verbatim, 0 warnings!
    ws_a = BlueprintWorkspace.create_blank(cat, name="Untransformed")
    r_a = ws_a.place_prefab(prefab, position=(0, 0, 0), yaw=0, mirror_x=False, mode="stamp_blocks")
    assert r_a["last_op"]["block_data_preserved_count"] == 2
    assert r_a["last_op"]["block_data_warning_count"] == 0
    assert r_a["last_op"]["warning"] is None
    assert decode_block_data_records(ws_a.materialize_raw()["Blueprint"]["BlockData"]) == {0: bd0, 1: bd1}

    # Case B: Rotated/translated stamp -> preserved verbatim, warning count == 2!
    ws_b = BlueprintWorkspace.create_blank(cat, name="Rotated")
    r_b = ws_b.place_prefab(prefab, position=(5, 0, 0), yaw=1, mode="stamp_blocks")
    assert r_b["last_op"]["block_data_preserved_count"] == 2
    assert r_b["last_op"]["block_data_warning_count"] == 2
    assert r_b["last_op"]["warning"] is not None
    assert "BlockData" in r_b["last_op"]["warning"]
    assert decode_block_data_records(ws_b.materialize_raw()["Blueprint"]["BlockData"]) == {0: bd0, 1: bd1}

    # Case C: Skipped colliding block with BlockData -> only non-skipped block counted!
    ws_c = _make_host_workspace(cat, root_blocks=[(2, (0, 0, 0), 0)])
    r_c = ws_c.place_prefab(prefab, position=(0, 0, 0), collision_mode="skip", mode="stamp_blocks")
    assert r_c["last_op"]["skipped"] == 1
    assert r_c["last_op"]["placed"] == 1
    assert r_c["last_op"]["block_data_preserved_count"] == 1
    assert r_c["last_op"]["block_data_warning_count"] == 0

    # Case D: preserve_block_data=False -> stripped completely!
    ws_d = BlueprintWorkspace.create_blank(cat, name="Stripped")
    r_d = ws_d.place_prefab(prefab, position=(1, 0, 0), preserve_block_data=False, mode="stamp_blocks")
    assert r_d["last_op"]["block_data_preserved_count"] == 0
    assert r_d["last_op"]["block_data_warning_count"] == 0
    assert r_d["last_op"]["warning"] is None
    assert decode_block_data_records(ws_d.materialize_raw()["Blueprint"]["BlockData"]) == {}

    # Case E: attach_subconstruct without mirror_x -> intra-SC coords unchanged -> 0 warnings!
    ws_e = BlueprintWorkspace.create_blank(cat, name="AttachBD")
    r_e = ws_e.place_prefab(prefab, position=(10, 2, 0), yaw=2, mirror_x=False, mode="attach_subconstruct")
    assert r_e["last_op"]["block_data_preserved_count"] == 2
    assert r_e["last_op"]["block_data_warning_count"] == 0
    assert r_e["last_op"]["warning"] is None

    # Case F: attach_subconstruct WITH mirror_x -> inner blocks mirrored -> warning count == 2!
    ws_f = BlueprintWorkspace.create_blank(cat, name="AttachBDMirror")
    r_f = ws_f.place_prefab(prefab, position=(10, 2, 0), mirror_x=True, mode="attach_subconstruct")
    assert r_f["last_op"]["block_data_preserved_count"] == 2
    assert r_f["last_op"]["block_data_warning_count"] == 2
    assert r_f["last_op"]["warning"] is not None


# ---------------------------------------------------------------------------
# 7. apply_atomic_block_ops: sparse slots, single-undo, rollback, delta/full
# ---------------------------------------------------------------------------


def test_apply_atomic_block_ops_sparse_slots_single_undo_and_rollback() -> None:
    cat = _build_catalog()
    # Place 6 blocks in a line along +Z: slots 0..5 at (0,0,0..5)
    ws = _make_host_workspace(
        cat,
        root_blocks=[(2, (0, 0, z), 0) for z in range(6)],
    )
    # Delete slot 1 to create a sparse tombstone (None) in cs.slots!
    ws.apply_operation({"type": "delete_blocks", "construct_index": 0, "block_indices": [1]})
    assert ws._constructs[0].slots[1] is None

    # Prime diff & lint before atomic op.
    ws.diff_against_original()
    ws.lint_current()

    # Validation rollbacks (ZERO mutation):
    rev_before = ws.revision
    # a) Tombstone slot in delete_slot_indices
    with pytest.raises(ValueError, match="empty/deleted slot"):
        ws.apply_atomic_block_ops(0, op_type="opt", label="Bad", delete_slot_indices=[1])
    # b) Out of range slot
    with pytest.raises(ValueError, match="out of range"):
        ws.apply_atomic_block_ops(0, op_type="opt", label="Bad", delete_slot_indices=[99])
    # c) Collides with surviving block (slot 0 at (0,0,0) is NOT deleted!)
    with pytest.raises(ValueError, match="collides with surviving"):
        ws.apply_atomic_block_ops(
            0,
            op_type="opt",
            label="Bad",
            delete_slot_indices=[2, 3, 4, 5],
            place_blocks=[{"guid": BEAM_4M_GUID, "position": [0, 0, 0], "rotation_index": 0, "color_index": 0}],
        )
    # d) Intra-batch collision
    with pytest.raises(ValueError, match="collides with another placed block"):
        ws.apply_atomic_block_ops(
            0,
            op_type="opt",
            label="Bad",
            delete_slot_indices=[2, 3, 4, 5],
            place_blocks=[
                {"guid": METAL_GUID, "position": [0, 0, 2], "rotation_index": 0, "color_index": 0},
                {"guid": METAL_GUID, "position": [0, 0, 2], "rotation_index": 0, "color_index": 0},
            ],
        )
    assert ws.revision == rev_before
    assert ws.current_loaded.scene["summary"]["total_blocks"] == 5

    # Valid atomic merge: delete slots [2, 3, 4, 5] (with duplicate 2 to test dedupe) and place 1x 4m beam at (0,0,2)!
    resp = ws.apply_atomic_block_ops(
        0,
        op_type="optimize_beams",
        label="Merge 4 blocks into 4m beam",
        delete_slot_indices=[2, 3, 4, 5, 2],
        place_blocks=[{"guid": BEAM_4M_GUID, "position": [0, 0, 2], "rotation_index": 0, "color_index": 2}],
        warning="Demo note",
        response_mode="delta",
    )
    assert resp["response_mode"] == "delta"
    assert resp["patch"] is not None
    assert len(resp["patch"]["removed_instance_indices"]) == 4
    assert len(resp["patch"]["added"]["instance_indices"]) == 1
    assert resp["last_op"]["type"] == "optimize_beams"
    assert resp["last_op"]["deleted"] == 4
    assert resp["last_op"]["placed"] == 1
    assert resp["last_op"]["warning"] == "Demo note"
    assert ws.current_loaded.scene["summary"]["total_blocks"] == 2
    assert _occupied_voxels_in_construct(ws, 0) == {(0, 0, 0), (0, 0, 2), (0, 0, 3), (0, 0, 4), (0, 0, 5)}

    # Diff & lint parity!
    assert ws.diff_against_original().scene["summary"] == diff_blueprints(ws.original_loaded, ws.current_loaded, cat).scene["summary"]
    assert ws.lint_current().scene["summary"] == lint_blueprint(ws.current_loaded, cat).scene["summary"]

    # Single undo reverses BOTH deletions AND beam placement!
    ws.undo()
    assert ws.current_loaded.scene["summary"]["total_blocks"] == 5
    assert _occupied_voxels_in_construct(ws, 0) == {(0, 0, 0), (0, 0, 2), (0, 0, 3), (0, 0, 4), (0, 0, 5)}
    assert all(r.guid == METAL_GUID for r in ws.current_loaded.construct_blocks[0])

    # Single redo re-applies!
    ws.redo()
    assert ws.current_loaded.scene["summary"]["total_blocks"] == 2
    assert BEAM_4M_GUID in {r.guid for r in ws.current_loaded.construct_blocks[0]}


def test_apply_atomic_block_ops_delta_falls_back_to_full_over_threshold(monkeypatch: pytest.MonkeyPatch) -> None:
    cat = _build_catalog()
    ws = BlueprintWorkspace.create_blank(cat, name="Fallback")
    monkeypatch.setattr(editor_mod, "MAX_DELTA_PATCH_BLOCKS", 2)
    resp = ws.apply_atomic_block_ops(
        0,
        op_type="batch",
        label="Place 3",
        place_blocks=[
            {"guid": METAL_GUID, "position": [0, 0, 0], "rotation_index": 0, "color_index": 0},
            {"guid": METAL_GUID, "position": [1, 0, 0], "rotation_index": 0, "color_index": 0},
            {"guid": METAL_GUID, "position": [2, 0, 0], "rotation_index": 0, "color_index": 0},
        ],
        response_mode="delta",
    )
    assert resp["response_mode"] == "full"
    assert resp["patch"] is None
    assert resp["scene"]["summary"]["total_blocks"] == 3


# ---------------------------------------------------------------------------
# 8. Serializer helper direct tests
# ---------------------------------------------------------------------------


def test_serializer_helpers_merge_item_dict_and_rotation_normalization() -> None:
    assert normalize_sc_local_rotation("0,0,0,0") == (0.0, 0.0, 0.0, 1.0)
    assert format_sc_local_rotation("0,0,0,0") == "0,0,0,1"
    assert format_sc_local_rotation(None) == "0,0,0,1"
    assert format_sc_local_rotation("nan,0,0,1") == "0,0,0,1"

    host_dict = {"0": VEHICLE_GUID, "1": WOOD_GUID}
    src_dict = {"1": ALLOY_GUID, "2": TURRET_GUID}
    sc = _sc_node(
        [(1, (0, 0, 0), 0), (5, (1, 0, 0), 0)],  # 5 is missing from src_dict
        item_number=2,
        local_rot="0,0,0,0",
        scs=[_sc_node([(1, (0, 0, 0), 0)], item_number=5, local_rot="0,0,0,0")],
    )
    merged, remapped = merge_item_dictionary_for_sc(host_dict, src_dict, sc)
    # Inputs untouched!
    assert host_dict == {"0": VEHICLE_GUID, "1": WOOD_GUID}
    assert sc["LocalRotation"] == "0,0,0,0"
    # Remapped cleanly!
    assert remapped["LocalRotation"] == "0,0,0,1"
    assert remapped["SCs"][0]["LocalRotation"] == "0,0,0,1"
    assert merged[str(remapped["ItemNumber"])] == TURRET_GUID
    assert merged[str(remapped["BlockIds"][0])] == ALLOY_GUID
    # Missing-GUID id 5 got a fresh non-colliding ID NOT in merged!
    unmapped_id = remapped["BlockIds"][1]
    assert str(unmapped_id) not in merged
    assert remapped["SCs"][0]["ItemNumber"] == unmapped_id


# ---------------------------------------------------------------------------
# 9. Real-game prefab smoke test (strictly read-only on game files!)
# ---------------------------------------------------------------------------


def test_real_game_prefab_stamp_serialize_undo_redo_smoke() -> None:
    settings = Settings.from_env()
    if not settings.game_dir.exists():
        pytest.skip("From The Depths game install not mounted")
    prefabs = discover_prefab_files(
        settings.blueprint_dirs,
        settings.game_dir,
        extra_mod_dirs=settings.extra_mod_dirs,
    )
    if not prefabs:
        pytest.skip("No real-game prefabs found on disk")

    catalog = load_or_build_catalog(settings)
    # Pick the smallest non-empty real prefab for fast deterministic smoke test.
    chosen = min(prefabs, key=lambda p: p["size_bytes"])
    raw_bytes = Path(chosen["path"]).read_bytes()
    prefab_raw = json.loads(raw_bytes.decode("utf-8-sig"))

    ws = BlueprintWorkspace.create_blank(catalog, name="RealPrefabSmoke")
    resp = ws.place_prefab(
        prefab_raw,
        construct_index=0,
        position=(0, 5, 0),
        yaw=1,
        mode="auto",
        source_kind=chosen["kind"],
        prefab_name=chosen["name"],
    )
    assert resp["last_op"]["placed"] > 0
    placed_total = ws.current_loaded.scene["summary"]["total_blocks"]
    assert placed_total == resp["last_op"]["placed"]

    # Export -> re-parse round-trip must succeed with exact matching block count!
    exported = ws.export_bytes()
    reparsed = parse_blueprint_data(json.loads(exported.decode("utf-8")), catalog)
    assert reparsed.scene["summary"]["total_blocks"] == placed_total

    # Undo -> blank; Redo -> exact placed_total!
    ws.undo()
    assert ws.current_loaded.scene["summary"]["total_blocks"] == 0
    assert len(ws._constructs) == 1
    ws.redo()
    assert ws.current_loaded.scene["summary"]["total_blocks"] == placed_total


# ---------------------------------------------------------------------------
# 10. Adversarial regression tests (unmapped ID hijacking, atomic Phase 2c, recursion/int bounds)
# ---------------------------------------------------------------------------


def test_export_unmapped_block_not_hijacked_by_subsequent_new_mapped_guid() -> None:
    cat = _build_catalog()
    # Host has ItemDictionary keys "0".."4" so serializer's next_id starts at 5.
    host_raw = {
        "Name": "UnmappedHost",
        "Version": 3,
        "FileModelVersion": {"Major": 1, "Minor": 0},
        "ItemDictionary": {
            "0": VEHICLE_GUID,
            "1": WOOD_GUID,
            "2": METAL_GUID,
            "3": TURRET_GUID,
            "4": SPINBLOCK_GUID,
        },
        "Blueprint": _sc_node([(1, (0, 0, 0), 0)], item_number=0, pid=0, name="UnmappedHost"),
    }
    host_loaded = parse_blueprint_data(host_raw, cat, keep_raw=True)
    ws = BlueprintWorkspace.from_loaded(host_loaded, cat)

    # Stamp a prefab containing an unmapped block with raw_bid=5 (NOT in host ItemDictionary,
    # colliding directly with serializer's initial next_id=5!).
    prefab = _wrap_prefab(
        _sc_node([(5, (1, 0, 0), 0)], pid=-1, local_rot="0,0,0,0"),
        {},
        name="UnmappedPrefab",
    )
    ws.place_prefab(prefab, position=(0, 0, 0), mode="stamp_blocks")

    # Now place a brand-new mapped GUID (ALLOY_GUID, not yet in host ItemDictionary) AFTER the unmapped block.
    ws.apply_operation(
        {
            "type": "place_blocks",
            "construct_index": 0,
            "blocks": [{"guid": ALLOY_GUID, "position": [2, 0, 0], "rotation_index": 0, "color_index": 0}],
        }
    )

    exported = json.loads(ws.export_bytes().decode("utf-8"))
    bids = exported["Blueprint"]["BlockIds"]
    item_dict = exported["ItemDictionary"]
    assert len(bids) == 3
    unmapped_bid = bids[1]
    alloy_bid = bids[2]
    assert unmapped_bid != alloy_bid
    assert str(unmapped_bid) not in item_dict
    assert item_dict[str(alloy_bid)] == ALLOY_GUID

    reparsed = parse_blueprint_data(exported, cat)
    assert reparsed.construct_blocks[0][1].guid is None
    assert reparsed.construct_blocks[0][1].mapped is False
    assert reparsed.construct_blocks[0][2].guid == ALLOY_GUID
    assert reparsed.construct_blocks[0][2].mapped is True

    # Also verify pre-existing unmapped block_id (not from prefab) is never hijacked by a new mapped GUID!
    pre_raw = {
        "Name": "PreUnmapped",
        "Version": 3,
        "FileModelVersion": {"Major": 1, "Minor": 0},
        "ItemDictionary": {"0": VEHICLE_GUID, "1": WOOD_GUID},
        "Blueprint": _sc_node([(1, (0, 0, 0), 0), (2, (1, 0, 0), 0)], item_number=0, pid=0, name="PreUnmapped"),
    }
    pre_ws = BlueprintWorkspace.from_loaded(parse_blueprint_data(pre_raw, cat, keep_raw=True), cat)
    pre_ws.apply_operation(
        {
            "type": "place_blocks",
            "construct_index": 0,
            "blocks": [{"guid": ALLOY_GUID, "position": [2, 0, 0], "rotation_index": 0, "color_index": 0}],
        }
    )
    pre_exported = json.loads(pre_ws.export_bytes().decode("utf-8"))
    pre_bids = pre_exported["Blueprint"]["BlockIds"]
    assert pre_bids[1] == 2
    assert pre_bids[2] != 2
    assert "2" not in pre_exported["ItemDictionary"]
    assert pre_exported["ItemDictionary"][str(pre_bids[2])] == ALLOY_GUID


def test_place_prefab_malformed_child_sc_is_fully_atomic() -> None:
    cat = _build_catalog()
    ws = _make_host_workspace(cat, root_blocks=[(1, (0, 0, 0), 0)])
    orig_rev = ws.revision
    orig_total = ws.current_loaded.scene["summary"]["total_blocks"]
    orig_slot_len = len(ws._constructs[0].slots)
    orig_next_inst = ws._next_instance_index
    orig_next_item_id = ws._next_item_id
    orig_guid_map = dict(ws._guid_to_id)

    bad_children = [
        # Boolean BlockId in child SC
        _sc_node([(True, (0, 0, 0), 0)], item_number=3, pid=2, local_pos="0,2,0", name="BadBoolId"),  # type: ignore[list-item]
        # Float BlockId in child SC
        _sc_node([(1.5, (0, 0, 0), 0)], item_number=3, pid=2, local_pos="0,2,0", name="BadFloatId"),  # type: ignore[list-item]
        # Malformed RLE BlockState in child SC
        {
            **_sc_node([(2, (0, 0, 0), 0)], item_number=3, pid=2, local_pos="0,2,0", name="BadState"),
            "BlockState": "=0,notanint",
        },
        # Boolean BLR in child SC
        {
            **_sc_node([(2, (0, 0, 0), 0)], item_number=3, pid=2, local_pos="0,2,0", name="BadBlr"),
            "BLR": [True],
        },
    ]

    for bad_child in bad_children:
        prefab = _wrap_prefab(
            _sc_node(
                [(1, (0, 0, 0), 0), (1, (1, 0, 0), 0)],  # valid root blocks (first collides for overwrite)
                pid=-1,
                local_rot="0,0,0,0",
                scs=[bad_child],
            ),
            {"1": ALLOY_GUID, "2": METAL_GUID, "3": TURRET_GUID},
            name="BadChildPrefab",
        )
        with pytest.raises(PrefabStampError):
            ws.place_prefab(prefab, position=(0, 0, 0), mode="stamp_blocks", collision_mode="overwrite")
        assert ws.revision == orig_rev
        assert ws.current_loaded.scene["summary"]["total_blocks"] == orig_total
        assert len(ws._constructs) == 1
        assert len(ws._constructs[0].slots) == orig_slot_len
        assert ws._constructs[0].slots[0] is not None
        assert ws._constructs[0].slots[0].guid == WOOD_GUID
        assert ws._next_instance_index == orig_next_inst
        assert ws._next_item_id == orig_next_item_id
        assert ws._guid_to_id == orig_guid_map


def test_place_prefab_rejects_deep_recursion_construct_cap_and_overflow_ints() -> None:
    cat = _build_catalog()
    ws = BlueprintWorkspace.create_blank(cat, name="DepthCap")

    # Build a 70-level deeply nested SC chain (> MAX_PREFAB_DEPTH=64)
    node = _sc_node([], pid=70, local_rot="0,0,0,1", name="Leaf")
    for lvl in range(69, -1, -1):
        node = _sc_node([], pid=lvl, local_rot="0,0,0,1", name=f"L{lvl}", scs=[node])
    deep_prefab = _wrap_prefab(node, {}, name="TooDeep")
    with pytest.raises(PrefabStampError, match="depth exceeds maximum"):
        ws.place_prefab(deep_prefab, mode="attach_subconstruct")
    assert ws.revision == 0

    # Overflow BlockId (> 32-bit int)
    overflow_prefab = _wrap_prefab(
        _sc_node([(10**20, (0, 0, 0), 0)], pid=-1, local_rot="0,0,0,0"),
        {},
        name="OverflowId",
    )
    with pytest.raises(PrefabStampError, match="32-bit integer range"):
        ws.place_prefab(overflow_prefab, mode="stamp_blocks")
    assert ws.revision == 0
