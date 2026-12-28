"""Exhaustive parity and incremental efficiency tests for `IncrementalWorkspaceDiff`."""

from __future__ import annotations

import base64
import json
import math
import struct
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from ftd_cad.api import DiffBlockDetailResponse, DiffSceneResponse
from ftd_cad.blueprint import parse_blueprint_data
from ftd_cad.catalog import Catalog, load_or_build_catalog
from ftd_cad.config import Settings
from ftd_cad.diff import (
    STATUS_ADDED,
    STATUS_MODIFIED,
    STATUS_REMOVED,
    STATUS_UNCHANGED,
    DiffBlockDetail,
    LoadedDiff,
    diff_blueprints,
)
from ftd_cad.editor import BlueprintWorkspace, _WorkspaceBlock
from ftd_cad.incremental_diff import BlockSnap, IncrementalWorkspaceDiff
from ftd_cad.renderer import render_views_png
from ftd_cad.serializer import encode_block_data_records
from ftd_cad.spatial import query_slice

MESH_CUBE = "0351e648-f409-430d-b45f-ec58f7b1623f"
MESH_SLOPE_L = "9cf42e3c-1e19-4620-88a3-4e59dcd4959e"
MESH_SLOPE_R = "c7ce44f6-b0f0-42aa-977c-4f979dd9535a"
MESH_BEAM_4M = "44444444-4444-4444-8444-444444444444"

WOOD = "aaaaaaaa-1111-4111-8111-111111111111"
ALLOY = "bbbbbbbb-2222-4222-8222-222222222222"
METAL = "bbbbbbbb-2222-4222-8222-333333333333"
HEAVY = "bbbbbbbb-2222-4222-8222-444444444444"
WOOD_SLOPE_L = "aaaaaaaa-1111-4111-8111-111111111101"
WOOD_SLOPE_R = "aaaaaaaa-1111-4111-8111-111111111102"
ALLOY_SLOPE_L = "bbbbbbbb-2222-4222-8222-222222222201"
ALLOY_SLOPE_R = "bbbbbbbb-2222-4222-8222-222222222202"
ALLOY_BEAM_4M = "bbbbbbbb-2222-4222-8222-222222222204"
DECO_LAMP = "dddddddd-1111-4111-8111-111111111111"
AI_MAINFRAME = "cccccccc-3333-4333-8333-333333333333"
TURRET = "eeeeeeee-5555-4555-8555-555555555555"
UNMAPPED_GUID = "ffffffff-9999-4999-8999-999999999999"


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _make_record_body(payload_a: bytes, payload_b: bytes = b"") -> bytes:
    return struct.pack("<IH", len(payload_a), len(payload_b)) + payload_a + payload_b


def _item(
    guid: str,
    name: str,
    *,
    ac: float,
    cost: float = 5.0,
    weight: float = 10.0,
    class_name: str = "Block",
    structural: bool = True,
    mesh_guid: str | None = MESH_CUBE,
    size_pos: tuple[int, int, int] = (0, 0, 0),
    size_neg: tuple[int, int, int] = (0, 0, 0),
    local_center: str = "0,0,0",
    lat_mirror: str | None = None,
    vert_mirror: str | None = None,
    lod_color: str = "0.35,0.45,0.55,1",
) -> dict[str, Any]:
    sx = size_neg[0] + size_pos[0] + 1
    sy = size_neg[1] + size_pos[1] + 1
    sz = size_neg[2] + size_pos[2] + 1
    out: dict[str, Any] = {
        "ComponentId": {"Guid": guid, "Name": name},
        "DisplayName": name,
        "Code": {"ClassName": class_name},
        "Cost": {"Material": cost},
        "Weight": weight,
        "Health": 200.0,
        "ArmourClass": ac,
        "LowLevelOfDetailColor": lod_color,
        "SizeInfo": {
            "SizePos": {"x": size_pos[0], "y": size_pos[1], "z": size_pos[2]},
            "SizeNeg": {"x": size_neg[0], "y": size_neg[1], "z": size_neg[2]},
            "VolumeFactor": sx * sy * sz,
            "ArrayPositionsUsed": sx * sy * sz,
            "LocalCenter": local_center,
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
    if mesh_guid:
        out["MeshReference"] = {
            "IsValidReference": True,
            "Reference": {"Guid": mesh_guid, "Name": mesh_guid},
        }
    if lat_mirror:
        out["MirrorLaterialFlipReplacementReference"] = {
            "IsValidReference": True,
            "Reference": {"Guid": lat_mirror, "Name": lat_mirror},
        }
    if vert_mirror:
        out["MirrorVerticalFlipReplacementReference"] = {
            "IsValidReference": True,
            "Reference": {"Guid": vert_mirror, "Name": vert_mirror},
        }
    return out


def _make_mesh_meta(guid: str, obj_name: str) -> dict[str, Any]:
    return {
        "ComponentId": {"Guid": guid, "Name": obj_name},
        "FilenameOrUrl": obj_name,
    }


def _snap_from_blk(blk: _WorkspaceBlock) -> BlockSnap:
    return (
        blk.block_index,
        blk.block_id,
        blk.guid,
        blk.position,
        blk.rotation_index,
        blk.color_index,
        blk.orig_index,
    )


class _IncrementalDiffHarness:
    """Drives `BlueprintWorkspace` edits and forwards exact `BlockSnap` changes to `IncrementalWorkspaceDiff`."""

    def __init__(self, ws: BlueprintWorkspace, inc: IncrementalWorkspaceDiff | None = None) -> None:
        self.ws = ws
        self.inc = inc if inc is not None else IncrementalWorkspaceDiff(ws)

    def _snapshot_construct_slots(self, c_idx: int) -> dict[int, BlockSnap]:
        cs = self.ws._constructs[c_idx]
        return {
            idx: _snap_from_blk(blk)
            for idx, blk in enumerate(cs.slots)
            if blk is not None
        }

    def _emit_diff_from_snapshots(
        self,
        before_name: str,
        before_all: list[dict[int, BlockSnap]],
    ) -> None:
        name_changed = self.ws.name != before_name
        changed_constructs: list[tuple[int, list[tuple[int, BlockSnap]], list[tuple[int, BlockSnap]], list[tuple[int, BlockSnap, BlockSnap]]]] = []
        for c_idx in range(len(self.ws._constructs)):
            before_map = before_all[c_idx]
            after_map = self._snapshot_construct_slots(c_idx)
            removed: list[tuple[int, BlockSnap]] = []
            added: list[tuple[int, BlockSnap]] = []
            mutated: list[tuple[int, BlockSnap, BlockSnap]] = []

            for s_idx, b_snap in before_map.items():
                a_snap = after_map.get(s_idx)
                if a_snap is None:
                    removed.append((s_idx, b_snap))
                elif a_snap != b_snap:
                    mutated.append((s_idx, b_snap, a_snap))
            for s_idx, a_snap in after_map.items():
                if s_idx not in before_map:
                    added.append((s_idx, a_snap))

            if removed or added or mutated:
                changed_constructs.append((c_idx, removed, added, mutated))

        if changed_constructs:
            for c_idx, rem, add, mut in changed_constructs:
                self.inc.on_workspace_change(c_idx, rem, add, mut, name_changed=name_changed)
        elif name_changed:
            self.inc.on_workspace_change(None, [], [], [], name_changed=True)

    def apply(self, op: dict[str, Any]) -> dict[str, Any]:
        before_name = self.ws.name
        before_all = [self._snapshot_construct_slots(i) for i in range(len(self.ws._constructs))]
        res = self.ws.apply_operation(op)
        self._emit_diff_from_snapshots(before_name, before_all)
        return res

    def undo(self) -> dict[str, Any]:
        before_name = self.ws.name
        before_all = [self._snapshot_construct_slots(i) for i in range(len(self.ws._constructs))]
        res = self.ws.undo()
        self._emit_diff_from_snapshots(before_name, before_all)
        return res

    def redo(self) -> dict[str, Any]:
        before_name = self.ws.name
        before_all = [self._snapshot_construct_slots(i) for i in range(len(self.ws._constructs))]
        res = self.ws.redo()
        self._emit_diff_from_snapshots(before_name, before_all)
        return res

    def compute_and_verify(self, *, check_no_materialize: bool = True) -> tuple[LoadedDiff, LoadedDiff]:
        prev_mat_rev = self.ws._materialized_revision
        with self.ws._lock:
            inc_diff = self.inc.compute_diff()
        if check_no_materialize:
            assert self.ws._materialized_revision == prev_mat_rev, (
                "IncrementalWorkspaceDiff must not trigger _materialize_raw_locked()"
            )
        ref_diff = diff_blueprints(
            self.ws.original_loaded,
            self.ws.current_loaded,
            self.ws.catalog,
            align_origin=False,
        )
        _assert_full_diff_parity(inc_diff, ref_diff)
        return inc_diff, ref_diff


def _assert_float_list_close(a: list[float], b: list[float], label: str, tol: float = 1e-4) -> None:
    assert len(a) == len(b), f"{label} length mismatch: {len(a)} != {len(b)}"
    for i, (va, vb) in enumerate(zip(a, b)):
        assert math.isfinite(va) and math.isfinite(vb), f"Non-finite in {label}[{i}]"
        assert abs(va - vb) <= tol, f"{label}[{i}] mismatch: {va} != {vb}"


def _assert_full_diff_parity(inc: LoadedDiff, ref: LoadedDiff) -> None:
    assert inc.diff_id == ref.diff_id
    assert inc.scene["diff_id"] == ref.scene["diff_id"]
    assert inc.scene["base"] == ref.scene["base"]
    assert inc.scene["target"] == ref.scene["target"]
    assert inc.scene["alignment"] == ref.scene["alignment"]
    assert inc.scene["constructs"] == ref.scene["constructs"]

    # Summary parity (every single field)
    inc_sum = inc.scene["summary"]
    ref_sum = ref.scene["summary"]
    assert set(inc_sum.keys()) == set(ref_sum.keys())
    for key in (
        "added_blocks",
        "removed_blocks",
        "modified_blocks",
        "unchanged_blocks",
        "total_blocks_a",
        "total_blocks_b",
        "total_blocks_delta",
        "volume_voxels_a",
        "volume_voxels_b",
        "volume_voxels_delta",
        "category_deltas",
        "material_deltas",
        "item_deltas",
        "construct_diffs",
    ):
        assert inc_sum[key] == ref_sum[key], f"summary.{key} mismatch:\ninc={inc_sum[key]}\nref={ref_sum[key]}"

    for fkey in (
        "calculated_cost_a",
        "calculated_cost_b",
        "calculated_cost_delta",
        "saved_cost_a",
        "saved_cost_b",
        "saved_cost_delta",
        "contained_cost_a",
        "contained_cost_b",
        "contained_cost_delta",
        "weight_a",
        "weight_b",
        "weight_delta",
        "center_of_mass_shift_m",
    ):
        assert abs(inc_sum[fkey] - ref_sum[fkey]) <= 1e-4, f"summary.{fkey}: {inc_sum[fkey]} != {ref_sum[fkey]}"

    for vkey in (
        "center_of_mass_a",
        "center_of_mass_b",
        "center_of_mass_delta",
        "dimensions_a",
        "dimensions_b",
        "bounds_min",
        "bounds_max",
    ):
        _assert_float_list_close(inc_sum[vkey], ref_sum[vkey], f"summary.{vkey}", tol=1e-4)

    # Instances parity
    inc_inst = inc.scene["instances"]
    ref_inst = ref.scene["instances"]
    assert set(inc_inst.keys()) == set(ref_inst.keys())
    assert inc_inst["count"] == ref_inst["count"]
    assert inc_inst["diff_statuses"] == ref_inst["diff_statuses"]
    assert inc_inst["mesh_palette"] == ref_inst["mesh_palette"]
    assert inc_inst["mesh_indices"] == ref_inst["mesh_indices"]
    assert inc_inst["construct_indices"] == ref_inst["construct_indices"]
    assert inc_inst["block_indices"] == ref_inst["block_indices"]

    for arr_key in (
        "centers",
        "anchors",
        "extents",
        "quaternions",
        "paint_colors",
        "lod_colors",
        "category_colors",
        "armour_colors",
        "diff_colors",
    ):
        _assert_float_list_close(inc_inst[arr_key], ref_inst[arr_key], f"instances.{arr_key}", tol=1e-4)

    # Lazy block_details parity & sequence protocol
    count = ref_inst["count"]
    assert isinstance(inc.block_details, Sequence)
    assert len(inc.block_details) == count
    assert inc.get_block(-1) is None
    assert inc.get_block(count) is None

    for i in range(count):
        inc_d = inc.get_block(i)
        ref_d = ref.get_block(i)
        assert inc_d == ref_d, f"get_block({i}) mismatch:\ninc={inc_d}\nref={ref_d}"
        detail_obj = inc.block_details[i]
        assert isinstance(detail_obj, DiffBlockDetail)
        assert detail_obj.to_dict() == ref_d

    if count > 0:
        assert inc.block_details[-1].to_dict() == ref.block_details[-1].to_dict()
        sliced = inc.block_details[0 : min(3, count)]
        assert [d.to_dict() for d in sliced] == [d.to_dict() for d in ref.block_details[0 : min(3, count)]]

    # Pydantic response schema compatibility
    DiffSceneResponse.model_validate(inc.scene)
    if count > 0:
        DiffBlockDetailResponse.model_validate(inc.get_block(0))
        DiffBlockDetailResponse.model_validate(inc.get_block(count - 1))


@pytest.fixture
def synth_catalog(tmp_path: Path) -> Catalog:
    game_dir = tmp_path / "game"
    sa = game_dir / "From_The_Depths_Data" / "StreamingAssets" / "Mods"
    struct_mod = sa / "Core_Structural"
    deco_mod = sa / "Core_Decorations"
    ai_mod = sa / "Core_AI"
    construct_mod = sa / "Core_Constructs"

    # Meshes with minimal OBJ files so mesh_guid resolves into mesh_palette
    for m_guid, m_name in (
        (MESH_CUBE, "cube.obj"),
        (MESH_SLOPE_L, "slope_l.obj"),
        (MESH_SLOPE_R, "slope_r.obj"),
        (MESH_BEAM_4M, "beam_4m.obj"),
    ):
        _write_json(struct_mod / "Meshes" / f"{m_name}.mesh", _make_mesh_meta(m_guid, m_name))
        obj_path = struct_mod / "Meshes" / m_name
        obj_path.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="utf-8")

    _write_json(
        struct_mod / "Items" / "Wood_1.item",
        _item(WOOD, "Wood Block", ac=8.0, cost=1.0, weight=1.5, lod_color="0.6,0.4,0.2,1"),
    )
    _write_json(
        struct_mod / "Items" / "Alloy_1.item",
        _item(ALLOY, "Alloy Block", ac=35.0, cost=5.0, weight=2.0, lod_color="0.7,0.75,0.8,1"),
    )
    _write_json(
        struct_mod / "Items" / "Metal_1.item",
        _item(METAL, "Metal Block", ac=40.0, cost=5.0, weight=4.0, lod_color="0.3,0.35,0.4,1"),
    )
    _write_json(
        struct_mod / "Items" / "Heavy_1.item",
        _item(HEAVY, "Heavy Armour Block", ac=60.0, cost=25.0, weight=16.0, lod_color="0.15,0.15,0.18,1"),
    )
    _write_json(
        struct_mod / "Items" / "Wood_SlopeL.item",
        _item(
            WOOD_SLOPE_L,
            "Wood Slope Left",
            ac=8.0,
            cost=1.0,
            weight=0.75,
            mesh_guid=MESH_SLOPE_L,
            lat_mirror=WOOD_SLOPE_R,
            vert_mirror=WOOD_SLOPE_R,
        ),
    )
    _write_json(
        struct_mod / "Items" / "Wood_SlopeR.item",
        _item(
            WOOD_SLOPE_R,
            "Wood Slope Right",
            ac=8.0,
            cost=1.0,
            weight=0.75,
            mesh_guid=MESH_SLOPE_R,
            lat_mirror=WOOD_SLOPE_L,
            vert_mirror=WOOD_SLOPE_L,
        ),
    )
    _write_json(
        struct_mod / "Items" / "Alloy_SlopeL.item",
        _item(
            ALLOY_SLOPE_L,
            "Alloy Slope Left",
            ac=35.0,
            cost=5.0,
            weight=1.0,
            mesh_guid=MESH_SLOPE_L,
            lat_mirror=ALLOY_SLOPE_R,
            vert_mirror=ALLOY_SLOPE_R,
        ),
    )
    _write_json(
        struct_mod / "Items" / "Alloy_SlopeR.item",
        _item(
            ALLOY_SLOPE_R,
            "Alloy Slope Right",
            ac=35.0,
            cost=5.0,
            weight=1.0,
            mesh_guid=MESH_SLOPE_R,
            lat_mirror=ALLOY_SLOPE_L,
            vert_mirror=ALLOY_SLOPE_L,
        ),
    )
    _write_json(
        struct_mod / "Items" / "Alloy_Beam4m.item",
        _item(
            ALLOY_BEAM_4M,
            "Alloy Beam 4m",
            ac=35.0,
            cost=20.0,
            weight=8.0,
            mesh_guid=MESH_BEAM_4M,
            size_pos=(0, 0, 3),
            size_neg=(0, 0, 0),
            local_center="0,0,1.5",
        ),
    )
    _write_json(
        deco_mod / "Items" / "Deco_Lamp.item",
        _item(
            DECO_LAMP,
            "Hull Lamp Decoration",
            ac=5.0,
            cost=1.0,
            weight=0.1,
            class_name="Decoration",
            structural=False,
            mesh_guid=None,
            lod_color="0.95,0.9,0.4,1",
        ),
    )
    _write_json(
        ai_mod / "Items" / "AI_Mainframe.item",
        _item(
            AI_MAINFRAME,
            "AI Mainframe",
            ac=20.0,
            cost=50.0,
            weight=5.0,
            class_name="AIMainframe",
            structural=False,
            lod_color="0.2,0.8,0.9,1",
        ),
    )
    _write_json(
        construct_mod / "Items" / "Turret.item",
        _item(
            TURRET,
            "Two Axis Turret",
            ac=25.0,
            cost=100.0,
            weight=12.0,
            class_name="TurretBlock",
            structural=False,
        ),
    )

    settings = Settings(
        game_dir=game_dir,
        blueprint_dirs=(tmp_path,),
        catalog_cache_path=tmp_path / "catalog.json",
        frontend_dist_dir=tmp_path / "dist",
    )
    return load_or_build_catalog(settings)


def _base_blueprint_raw(
    blocks: list[tuple[int, tuple[int, int, int], int, int]],
    *,
    scs: list[dict[str, Any]] | None = None,
    name: str = "Test Vessel",
    saved_cost: float = 42.5,
    contained_cost: float = 12.25,
    item_dict: dict[str, str] | None = None,
    block_data: str = "",
    string_ids: list[int] | None = None,
    string_vals: list[str] | None = None,
) -> dict[str, Any]:
    sc_list = scs or []
    default_dict = {
        "1": WOOD,
        "2": ALLOY,
        "3": METAL,
        "4": WOOD_SLOPE_L,
        "5": WOOD_SLOPE_R,
        "6": ALLOY_BEAM_4M,
        "7": DECO_LAMP,
        "8": AI_MAINFRAME,
        "9": TURRET,
    }
    used_dict = item_dict if item_dict is not None else default_dict

    def _count_sc(node: dict[str, Any]) -> int:
        return len(node.get("BlockIds") or []) + sum(_count_sc(c) for c in (node.get("SCs") or []))

    total = len(blocks) + sum(_count_sc(s) for s in sc_list)
    bp_node: dict[str, Any] = {
        "GameVersion": "4.4.0",
        "blueprintName": name,
        "LocalPosition": "0,0,0",
        "LocalRotation": "0,0,0,1",
        "COL": [
            "0,0,0,0",
            "1,0,0,1",
            "0,1,0,0.5",
            "0,0,1,1",
        ] + ["0.5,0.5,0.5,1"] * 28,
        "BLP": [f"{p[0]},{p[1]},{p[2]}" for _, p, _, _ in blocks],
        "BLR": [r for _, _, r, _ in blocks],
        "BlockIds": [bid for bid, _, _, _ in blocks],
        "BCI": [bci for _, _, _, bci in blocks],
        "BlockData": block_data,
        "BlockState": f"=0,{len(blocks)}" if blocks else "",
        "BlockCount": len(blocks),
        "AliveCount": len(blocks),
        "TotalBlockCount": total,
        "SCs": sc_list,
    }
    if string_ids is not None and string_vals is not None:
        bp_node["BlockStringDataIds"] = string_ids
        bp_node["BlockStringData"] = string_vals

    return {
        "FileModelVersion": {"Major": 1, "Minor": 0},
        "Name": name,
        "Version": 1,
        "SavedTotalBlockCount": total,
        "SavedMaterialCost": saved_cost,
        "ContainedMaterialCost": contained_cost,
        "ItemDictionary": used_dict,
        "Blueprint": bp_node,
    }


def _make_sc(
    name: str,
    item_num: int,
    persistent_index: int,
    local_pos: str,
    blocks: list[tuple[int, tuple[int, int, int], int, int]],
    *,
    local_rot: str = "0,0,0,1",
    scs: list[dict[str, Any]] | None = None,
    col: list[str] | None = None,
) -> dict[str, Any]:
    sc_list = scs or []
    return {
        "blueprintName": name,
        "ItemNumber": item_num,
        "PersistentSubObjectIndex": persistent_index,
        "LocalPosition": local_pos,
        "LocalRotation": local_rot,
        "COL": col,
        "BLP": [f"{p[0]},{p[1]},{p[2]}" for _, p, _, _ in blocks],
        "BLR": [r for _, _, r, _ in blocks],
        "BlockIds": [bid for bid, _, _, _ in blocks],
        "BCI": [bci for _, _, _, bci in blocks],
        "BlockData": "",
        "BlockState": f"=0,{len(blocks)}" if blocks else "",
        "BlockCount": len(blocks),
        "AliveCount": len(blocks),
        "TotalBlockCount": len(blocks) + sum(len(c.get("BlockIds") or []) for c in sc_list),
        "SCs": sc_list,
    }


def test_clean_workspace_and_cache_hit(synth_catalog: Catalog) -> None:
    raw = _base_blueprint_raw([
        (1, (0, 0, 0), 0, 0),
        (2, (1, 0, 0), 1, 1),
        (6, (0, 0, 1), 0, 0),
        (8, (0, 1, 0), 0, 2),
    ])
    loaded = parse_blueprint_data(raw, synth_catalog, name="Clean Craft", blueprint_id="bp_clean")
    ws = BlueprintWorkspace.from_loaded(loaded, synth_catalog, workspace_id="w_clean")
    harness = _IncrementalDiffHarness(ws)

    inc1, _ = harness.compute_and_verify()
    assert harness.inc.last_diff_stats == {
        "mode": "initial",
        "dirty_positions": 0,
        "revision": 0,
    }

    # Repeat call at same revision hits O(1) cache
    with ws._lock:
        inc2 = harness.inc.compute_diff()
    assert inc2 is inc1
    assert harness.inc.last_diff_stats == {
        "mode": "cached",
        "dirty_positions": 0,
        "revision": 0,
    }

    # Out-of-range indexing on lazy sequence raises IndexError
    with pytest.raises(IndexError):
        _ = inc1.block_details[999]
    with pytest.raises(IndexError):
        _ = inc1.block_details[-999]


def test_blank_workspace_place_delete_and_new_item_ids(synth_catalog: Catalog) -> None:
    ws = BlueprintWorkspace.create_blank(synth_catalog, name="Blank Ship", workspace_id="w_blank")
    harness = _IncrementalDiffHarness(ws)

    # Empty craft at revision 0
    inc0, _ = harness.compute_and_verify()
    assert inc0.scene["instances"]["count"] == 0
    assert inc0.scene["summary"]["bounds_min"] == [0.0, 0.0, 0.0]
    assert inc0.scene["summary"]["bounds_max"] == [0.0, 0.0, 0.0]

    # Place two brand-new GUIDs not in empty ItemDictionary, then delete the first
    harness.apply({
        "type": "place_blocks",
        "blocks": [
            {"guid": WOOD, "position": [0, 0, 0], "rotation_index": 0, "color_index": 1},
            {"guid": HEAVY, "position": [2, 0, 0], "rotation_index": 3, "color_index": 2},
        ],
    })
    harness.compute_and_verify()

    # Delete WOOD so serializer reassigns HEAVY to block_id=1 on materialize
    harness.apply({"type": "delete_blocks", "block_indices": [0]})
    inc_after_del, _ = harness.compute_and_verify()
    assert inc_after_del.scene["summary"]["added_blocks"] == 1
    assert inc_after_del.get_block(0)["target_block"]["block_id"] == 1

    # Delete remaining block -> back to 0 instances
    harness.apply({"type": "delete_blocks", "block_indices": [1]})
    inc_empty, _ = harness.compute_and_verify()
    assert inc_empty.scene["instances"]["count"] == 0


def test_place_blocks_single_beam_overwrite_and_shared_voxel_decoration(synth_catalog: Catalog) -> None:
    # Base has Wood solid + Decoration Lamp sharing the EXACT same voxel (0,0,0)
    raw = _base_blueprint_raw([
        (1, (0, 0, 0), 0, 0),
        (7, (0, 0, 0), 0, 0),
        (1, (1, 0, 0), 0, 0),
    ])
    loaded = parse_blueprint_data(raw, synth_catalog, name="Deco Craft", blueprint_id="bp_deco")
    ws = BlueprintWorkspace.from_loaded(loaded, synth_catalog, workspace_id="w_deco")
    harness = _IncrementalDiffHarness(ws)
    harness.compute_and_verify()

    # Overwrite solid block at (0,0,0) with Alloy (deco at (0,0,0) remains!) + add rotated 4m beam
    harness.apply({
        "type": "place_blocks",
        "overwrite": True,
        "blocks": [
            {"guid": ALLOY, "position": [0, 0, 0], "rotation_index": 2, "color_index": 1},
            {"guid": ALLOY_BEAM_4M, "position": [5, 0, 0], "rotation_index": 1, "color_index": 0},
        ],
    })
    inc1, _ = harness.compute_and_verify()
    assert harness.inc.last_diff_stats["mode"] == "incremental"
    assert harness.inc.last_diff_stats["dirty_positions"] == 2
    assert inc1.scene["summary"]["modified_blocks"] == 1
    assert inc1.scene["summary"]["added_blocks"] == 1
    assert inc1.scene["summary"]["unchanged_blocks"] == 2

    # Place another decoration at (1,0,0) sharing voxel with existing Wood block
    harness.apply({
        "type": "place_blocks",
        "blocks": [
            {"guid": DECO_LAMP, "position": [1, 0, 0], "rotation_index": 0, "color_index": 3},
        ],
    })
    harness.compute_and_verify()

    # Delete the original decoration at (0,0,0) -> multi-block bucket shrinks back
    harness.apply({"type": "delete_blocks", "block_indices": [1]})
    harness.compute_and_verify()


def test_all_edit_operations_and_multi_step_undo_redo_parity(synth_catalog: Catalog) -> None:
    bd = encode_block_data_records({0: _make_record_body(b"hello_world", b"meta")})
    raw = _base_blueprint_raw(
        [
            (1, (0, 0, 0), 0, 0),
            (1, (1, 0, 0), 0, 0),
            (1, (2, 0, 0), 0, 0),
            (1, (0, 0, 1), 0, 0),
            (1, (1, 0, 1), 0, 0),
            (4, (2, 0, 1), 0, 0),
            (7, (0, 0, 0), 0, 0),  # decoration sharing (0,0,0)
            (8, (1, 1, 0), 0, 1),
        ],
        block_data=bd,
        string_ids=[0, 7],
        string_vals=["keel_tag", "ai_tag"],
    )
    loaded = parse_blueprint_data(raw, synth_catalog, name="AllOps Ship", blueprint_id="bp_allops")
    ws = BlueprintWorkspace.from_loaded(loaded, synth_catalog, workspace_id="w_allops")
    harness = _IncrementalDiffHarness(ws)

    # Initial clean diff
    harness.compute_and_verify()

    # 1. fill_box (solid)
    harness.apply({
        "type": "fill_box",
        "min_pos": [0, 2, 0],
        "max_pos": [2, 2, 1],
        "guid": WOOD,
        "rotation_index": 0,
        "color_index": 0,
        "overwrite": False,
        "hollow": False,
    })
    harness.compute_and_verify()

    # 2. fill_box (hollow)
    harness.apply({
        "type": "fill_box",
        "min_pos": [4, 0, 0],
        "max_pos": [6, 2, 2],
        "guid": ALLOY,
        "rotation_index": 0,
        "color_index": 1,
        "overwrite": True,
        "hollow": True,
    })
    harness.compute_and_verify()

    # 3. refit_material (Wood -> Alloy in region)
    harness.apply({
        "type": "refit_material",
        "from_material": "Wood",
        "to_material": "Alloy",
        "min_pos": [0, 0, 0],
        "max_pos": [2, 0, 1],
    })
    harness.compute_and_verify()

    # 4. paint_region (color-only change on matched unchanged & modified blocks)
    harness.apply({
        "type": "paint_region",
        "min_pos": [0, 0, 0],
        "max_pos": [2, 2, 1],
        "color_index": 3,
    })
    inc_painted, _ = harness.compute_and_verify()
    # Verify painted unchanged block (AI_MAINFRAME at (1,1,0)) stays UNCHANGED but has new color_index=3
    ai_details = [
        d for d in inc_painted.block_details
        if d.target_block is not None and d.target_block["guid"] == AI_MAINFRAME
    ]
    assert len(ai_details) == 1
    assert ai_details[0].status == "unchanged"
    assert ai_details[0].base_block["color_index"] == 1
    assert ai_details[0].target_block["color_index"] == 3

    # 5. move_region (overlapping shift by +1 on X + overwriting destination)
    harness.apply({
        "type": "move_region",
        "min_pos": [0, 0, 0],
        "max_pos": [1, 0, 0],
        "offset": [1, 0, 0],
        "overwrite": True,
    })
    harness.compute_and_verify()

    # 6. copy_paste_region (copies block with BlockData/StringData)
    harness.apply({
        "type": "copy_paste_region",
        "min_pos": [0, 0, 0],
        "max_pos": [2, 1, 1],
        "offset": [0, 0, 5],
        "overwrite": True,
    })
    harness.compute_and_verify()

    # 7. mirror_region (chiral slopes + blocks across X=-1)
    harness.apply({
        "type": "mirror_region",
        "min_pos": [0, 0, 0],
        "max_pos": [2, 1, 1],
        "axis": "x",
        "plane": -1.0,
        "overwrite": True,
    })
    harness.compute_and_verify()

    # 8. delete_region (partially removes original & added blocks)
    harness.apply({
        "type": "delete_region",
        "min_pos": [4, 0, 0],
        "max_pos": [5, 1, 1],
    })
    harness.compute_and_verify()

    # 9. delete_blocks (explicit slot index deletion)
    live_slots = [b.block_index for b in ws._constructs[0].slots if b is not None]
    harness.apply({"type": "delete_blocks", "block_indices": [live_slots[0], live_slots[-1]]})
    harness.compute_and_verify()

    # 10. rename (zero dirty positions!)
    harness.apply({"type": "rename", "name": "Renamed Dreadnought"})
    inc_renamed, _ = harness.compute_and_verify()
    assert harness.inc.last_diff_stats["mode"] == "incremental"
    assert harness.inc.last_diff_stats["dirty_positions"] == 0
    assert inc_renamed.scene["target"]["name"] == "Renamed Dreadnought"

    # Undo ALL 10 operations step-by-step back to clean state
    steps_undone = 0
    while ws.undo_stack:
        harness.undo()
        steps_undone += 1
        harness.compute_and_verify()
    assert steps_undone == 10
    assert not ws.dirty

    # Clean state after full undo has 0 added/removed/modified and empty deltas
    with ws._lock:
        clean_after_undo = harness.inc.compute_diff()
    s = clean_after_undo.scene["summary"]
    assert s["added_blocks"] == 0
    assert s["removed_blocks"] == 0
    assert s["modified_blocks"] == 0
    assert s["category_deltas"] == []
    assert s["material_deltas"] == []
    assert s["item_deltas"] == []

    # Redo ALL 10 operations step-by-step forward
    steps_redone = 0
    while ws.redo_stack:
        harness.redo()
        steps_redone += 1
        harness.compute_and_verify()
    assert steps_redone == 10


def test_rename_only_preserves_baseline_saved_cost(synth_catalog: Catalog) -> None:
    raw = _base_blueprint_raw(
        [(1, (0, 0, 0), 0, 0), (2, (1, 0, 0), 0, 0)],
        saved_cost=99.25,
    )
    loaded = parse_blueprint_data(raw, synth_catalog, name="Original Name", blueprint_id="bp_ren")
    ws = BlueprintWorkspace.from_loaded(loaded, synth_catalog, workspace_id="w_ren")
    harness = _IncrementalDiffHarness(ws)
    inc0, _ = harness.compute_and_verify()

    harness.apply({"type": "rename", "name": "New Name"})
    inc1, _ = harness.compute_and_verify()
    assert inc1.diff_id != inc0.diff_id
    assert inc1.scene["summary"]["saved_cost_b"] == 99.25
    assert inc1.block_details[0].diff_id == inc1.diff_id
    assert harness.inc.last_diff_stats["dirty_positions"] == 0


def test_nested_subconstructs_bfs_order_and_non_identity_transforms(synth_catalog: Catalog) -> None:
    # Nested tree where DFS != BFS:
    # 0 (Root) -> 1 (Turret A) -> 2 (Sub-Turret A1)
    #          -> 3 (Turret B)
    # DFS: [0, 1, 2, 3]; BFS: [0, 1, 3, 2]
    # 90-deg Y rotation quaternion: (0, sin(pi/4), 0, cos(pi/4))
    q90y = f"0,{math.sqrt(0.5):.6f},0,{math.sqrt(0.5):.6f}"
    q90x = f"{math.sqrt(0.5):.6f},0,0,{math.sqrt(0.5):.6f}"

    sc_a1 = _make_sc(
        "Sub-Turret A1",
        9,
        102,
        "0,2,0",
        [(2, (0, 0, 0), 0, 0), (6, (0, 0, 1), 1, 1)],
        local_rot=q90x,
    )
    sc_a = _make_sc(
        "Turret A",
        9,
        101,
        "3,1,2",
        [(1, (0, 0, 0), 0, 0), (2, (1, 0, 0), 2, 2)],
        local_rot=q90y,
        scs=[sc_a1],
        col=["0,0,0,0", "0.2,0.9,0.2,1", "0.9,0.2,0.9,0.8"] + ["0.5,0.5,0.5,1"] * 29,
    )
    sc_b = _make_sc(
        "Turret B",
        9,
        103,
        "-4,1,0",
        [(3, (0, 0, 0), 0, 0), (3, (0, 1, 0), 3, 1)],
        local_rot=q90y,
    )
    raw = _base_blueprint_raw(
        [(1, (0, 0, 0), 0, 0), (2, (1, 0, 0), 0, 1)],
        scs=[sc_a, sc_b],
        name="Multi-Turret Cruiser",
    )
    loaded = parse_blueprint_data(raw, synth_catalog, name="Multi-Turret Cruiser", blueprint_id="bp_sub")
    ws = BlueprintWorkspace.from_loaded(loaded, synth_catalog, workspace_id="w_sub")
    harness = _IncrementalDiffHarness(ws)

    inc0, _ = harness.compute_and_verify()
    # Confirm BFS order in constructs: 0, Turret A (c=1), Turret B (c=3), Sub-Turret A1 (c=2)
    assert [cd["construct_index_a"] for cd in inc0.scene["summary"]["construct_diffs"]] == [0, 1, 3, 2]

    # Edit Sub-Turret A1 (construct_index=2, which is diff_construct_index=3!)
    harness.apply({
        "type": "place_blocks",
        "construct_index": 2,
        "overwrite": True,
        "blocks": [
            {"guid": HEAVY, "position": [0, 0, 0], "rotation_index": 5, "color_index": 1},
            {"guid": ALLOY_BEAM_4M, "position": [2, 1, 0], "rotation_index": 2, "color_index": 0},
        ],
    })
    harness.compute_and_verify()

    # Edit Turret A (construct_index=1, custom COL palette): paint + delete + move
    harness.apply({
        "type": "paint_region",
        "construct_index": 1,
        "block_indices": [0, 1],
        "color_index": 2,
    })
    harness.compute_and_verify()

    harness.apply({
        "type": "move_region",
        "construct_index": 1,
        "min_pos": [1, 0, 0],
        "max_pos": [1, 0, 0],
        "offset": [0, 1, 0],
    })
    harness.compute_and_verify()

    # Edit Turret B (construct_index=3): delete all blocks -> construct B has only removed blocks!
    harness.apply({
        "type": "delete_region",
        "construct_index": 3,
        "min_pos": [-1, -1, -1],
        "max_pos": [5, 5, 5],
    })
    harness.compute_and_verify()

    # Undo & redo across sub-constructs
    for _ in range(4):
        harness.undo()
        harness.compute_and_verify()
    for _ in range(4):
        harness.redo()
        harness.compute_and_verify()


def test_late_initialization_after_edits_and_snapshot_immutability(synth_catalog: Catalog) -> None:
    raw = _base_blueprint_raw([
        (1, (0, 0, 0), 0, 0),
        (1, (1, 0, 0), 0, 0),
        (2, (2, 0, 0), 0, 1),
    ])
    loaded = parse_blueprint_data(raw, synth_catalog, name="Late Init Craft", blueprint_id="bp_late")
    ws = BlueprintWorkspace.from_loaded(loaded, synth_catalog, workspace_id="w_late")

    # Apply edits BEFORE creating IncrementalWorkspaceDiff
    ws.apply_operation({
        "type": "place_blocks",
        "overwrite": True,
        "blocks": [
            {"guid": ALLOY, "position": [0, 0, 0], "rotation_index": 1, "color_index": 2},
            {"guid": METAL, "position": [3, 0, 0], "rotation_index": 0, "color_index": 0},
        ],
    })
    ws.apply_operation({"type": "delete_blocks", "block_indices": [1]})

    harness = _IncrementalDiffHarness(ws)
    diff_r2, ref_r2 = harness.compute_and_verify()
    assert harness.inc.last_diff_stats["mode"] == "initial"
    assert harness.inc.last_diff_stats["revision"] == 2

    # Do NOT touch diff_r2.block_details yet; mutate workspace to revision 3 & 4 first!
    harness.apply({
        "type": "paint_region",
        "min_pos": [0, 0, 0],
        "max_pos": [5, 0, 0],
        "color_index": 3,
    })
    harness.apply({"type": "delete_region", "min_pos": [0, 0, 0], "max_pos": [5, 0, 0]})
    diff_r4, _ = harness.compute_and_verify()
    assert diff_r4.scene["summary"]["total_blocks_b"] == 0

    # Now inspect the EARLIER snapshot diff_r2 lazily: MUST still match ref_r2 verbatim!
    _assert_full_diff_parity(diff_r2, ref_r2)


def test_unmapped_blocks_and_missing_guid_parity(synth_catalog: Catalog) -> None:
    # Block ID 10 -> unmapped GUID; Block ID 99 -> missing from ItemDictionary (guid=None)
    raw = _base_blueprint_raw(
        [
            (1, (0, 0, 0), 0, 0),
            (10, (1, 0, 0), 0, 0),
            (99, (2, 0, 0), 0, 0),
        ],
        item_dict={
            "1": WOOD,
            "2": ALLOY,
            "10": UNMAPPED_GUID,
        },
    )
    loaded = parse_blueprint_data(raw, synth_catalog, name="Unmapped Craft", blueprint_id="bp_unmap")
    ws = BlueprintWorkspace.from_loaded(loaded, synth_catalog, workspace_id="w_unmap")
    harness = _IncrementalDiffHarness(ws)

    harness.compute_and_verify()

    # Paint, move, and delete unmapped blocks
    harness.apply({"type": "paint_region", "block_indices": [1, 2], "color_index": 1})
    harness.compute_and_verify()

    harness.apply({
        "type": "move_region",
        "min_pos": [1, 0, 0],
        "max_pos": [2, 0, 0],
        "offset": [0, 1, 0],
    })
    harness.compute_and_verify()

    harness.apply({"type": "delete_blocks", "block_indices": [1]})
    harness.compute_and_verify()

    harness.undo()
    harness.compute_and_verify()


def test_dirty_positions_scale_with_edit_not_craft_size(synth_catalog: Catalog) -> None:
    # Build a 2,000-block hull (20 x 10 x 10)
    blocks: list[tuple[int, tuple[int, int, int], int, int]] = []
    for x in range(20):
        for y in range(10):
            for z in range(10):
                blocks.append((1 if (x + y + z) % 2 == 0 else 2, (x, y, z), 0, 0))
    raw = _base_blueprint_raw(blocks, name="Large Hull")
    loaded = parse_blueprint_data(raw, synth_catalog, name="Large Hull", blueprint_id="bp_large")
    ws = BlueprintWorkspace.from_loaded(loaded, synth_catalog, workspace_id="w_large")
    harness = _IncrementalDiffHarness(ws)

    # Initial diff
    harness.compute_and_verify()
    assert harness.inc.last_diff_stats == {"mode": "initial", "dirty_positions": 0, "revision": 0}

    # Edit only 2 positions out of 2,000
    harness.apply({
        "type": "place_blocks",
        "overwrite": True,
        "blocks": [
            {"guid": HEAVY, "position": [0, 0, 0], "rotation_index": 1, "color_index": 1},
            {"guid": METAL, "position": [25, 0, 0], "rotation_index": 0, "color_index": 0},
        ],
    })
    inc_edit, _ = harness.compute_and_verify()
    assert harness.inc.last_diff_stats["mode"] == "incremental"
    assert harness.inc.last_diff_stats["dirty_positions"] == 2
    assert inc_edit.scene["summary"]["modified_blocks"] == 1
    assert inc_edit.scene["summary"]["added_blocks"] == 1
    assert inc_edit.scene["summary"]["unchanged_blocks"] == 1999

    # Move 1 block -> touches only 2 positions (old + new)
    harness.apply({
        "type": "move_region",
        "min_pos": [25, 0, 0],
        "max_pos": [25, 0, 0],
        "offset": [1, 0, 0],
    })
    harness.compute_and_verify()
    assert harness.inc.last_diff_stats["mode"] == "incremental"
    assert harness.inc.last_diff_stats["dirty_positions"] == 2


def test_renderer_and_spatial_compatibility_with_lazy_diff(synth_catalog: Catalog) -> None:
    raw = _base_blueprint_raw([
        (1, (0, 0, 0), 0, 0),
        (1, (1, 0, 0), 0, 0),
        (2, (2, 0, 0), 0, 1),
        (7, (1, 0, 0), 0, 0),
    ])
    loaded = parse_blueprint_data(raw, synth_catalog, name="RenderDiff Craft", blueprint_id="bp_rend")
    ws = BlueprintWorkspace.from_loaded(loaded, synth_catalog, workspace_id="w_rend")
    harness = _IncrementalDiffHarness(ws)

    harness.apply({
        "type": "place_blocks",
        "overwrite": True,
        "blocks": [
            {"guid": HEAVY, "position": [0, 0, 0], "rotation_index": 0, "color_index": 1},
            {"guid": ALLOY, "position": [3, 0, 0], "rotation_index": 0, "color_index": 0},
        ],
    })
    harness.apply({"type": "delete_blocks", "block_indices": [2]})
    inc_diff, ref_diff = harness.compute_and_verify()

    cur_loaded = ws.current_loaded
    # Spatial cross-section compatibility
    cs_inc = query_slice(
        cur_loaded,
        axis="y",
        coord=0,
        legend_mode="diff",
        loaded_diff=inc_diff,
    )
    cs_ref = query_slice(
        cur_loaded,
        axis="y",
        coord=0,
        legend_mode="diff",
        loaded_diff=ref_diff,
    )
    assert cs_inc == cs_ref

    # Renderer orthographic view compatibility
    png_inc = render_views_png(
        cur_loaded,
        views="top",
        overlay="diff",
        loaded_diff=inc_diff,
        width=256,
        height=256,
    )
    png_ref = render_views_png(
        cur_loaded,
        views="top",
        overlay="diff",
        loaded_diff=ref_diff,
        width=256,
        height=256,
    )
    assert png_inc == png_ref


def test_multi_block_removed_order_and_batched_edits_before_compute(synth_catalog: Catalog) -> None:
    # Interleaved positions in base: (0,0,0) at orig 0, (1,0,0) at orig 1, (0,0,0) deco at orig 2.
    # diff.py map_a.items() emits removed blocks grouped by first-appearance position order:
    # orig 0, orig 2 (both at (0,0,0)), then orig 1 (at (1,0,0)).
    raw = _base_blueprint_raw([
        (1, (0, 0, 0), 0, 0),
        (2, (1, 0, 0), 0, 0),
        (7, (0, 0, 0), 0, 0),
        (1, (2, 0, 0), 0, 0),
    ])
    loaded = parse_blueprint_data(raw, synth_catalog, name="Interleaved Craft", blueprint_id="bp_inter")
    ws = BlueprintWorkspace.from_loaded(loaded, synth_catalog, workspace_id="w_inter")
    harness = _IncrementalDiffHarness(ws)
    harness.compute_and_verify()

    # Batch several edits WITHOUT calling compute_diff() in between:
    # 1) Add and then delete a transient block at (9,9,9)
    # 2) Delete orig 0, 1, 2 so removed order is exercised across multi-block positions
    harness.apply({
        "type": "place_blocks",
        "blocks": [{"guid": HEAVY, "position": [9, 9, 9], "rotation_index": 0, "color_index": 0}],
    })
    harness.apply({"type": "delete_blocks", "block_indices": [4]})
    harness.apply({"type": "delete_blocks", "block_indices": [0, 1, 2]})

    inc_diff, _ = harness.compute_and_verify()
    assert inc_diff.scene["summary"]["removed_blocks"] == 3
    assert inc_diff.scene["summary"]["unchanged_blocks"] == 1
    # Verify exact removed base_block order: orig 0, orig 2, orig 1
    removed_orig_indices = [
        d.base_block["block_index"]
        for d in inc_diff.block_details
        if d.status == "removed"
    ]
    assert removed_orig_indices == [0, 2, 1]

