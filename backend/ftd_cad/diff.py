"""Tier 2 blueprint diff engine with origin alignment and sub-construct matching."""

from __future__ import annotations

import hashlib
import math
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from typing import Any

from .blueprint import BlockRecord, IDENTITY_POS, IDENTITY_ROT, LoadedBlueprint
from .catalog import Catalog
from .rotations import (
    Quat,
    Vec3,
    blr_matrix,
    blr_quaternion,
    combine_transform,
    mat_apply,
    quat_mul,
    quat_rotate,
)

STATUS_UNCHANGED = 0
STATUS_ADDED = 1
STATUS_REMOVED = 2
STATUS_MODIFIED = 3

STATUS_NAMES: dict[int, str] = {
    STATUS_UNCHANGED: "unchanged",
    STATUS_ADDED: "added",
    STATUS_REMOVED: "removed",
    STATUS_MODIFIED: "modified",
}

DIFF_COLORS: dict[int, tuple[float, float, float]] = {
    STATUS_UNCHANGED: (0.36, 0.42, 0.50),
    STATUS_ADDED: (0.18, 0.85, 0.45),
    STATUS_REMOVED: (0.95, 0.28, 0.30),
    STATUS_MODIFIED: (0.98, 0.72, 0.16),
}

MAX_CANDIDATE_OFFSETS = 12
MAX_ITEM_DELTAS = 100
RARE_GUID_MIN = 1
RARE_GUID_MAX = 8
TOP_VOTED_OFFSETS = 8
MATCH_RADIUS_GUID_M = 2.0
MATCH_RADIUS_POS_M = 0.5


def _round4(value: float) -> float:
    return round(float(value), 4) if math.isfinite(value) else 0.0


def _vec3_dist(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    dx = a[0] - b[0]
    dy = a[1] - b[1]
    dz = a[2] - b[2]
    return math.sqrt(dx * dx + dy * dy + dz * dz)


def _quat_close(a: Quat, b: Quat, tol: float = 1e-5) -> bool:
    dot = abs(a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3])
    return dot >= 1.0 - tol


@dataclass(slots=True)
class DiffBlockDetail:
    """Stored metadata for instant diff block inspector lookups."""

    diff_id: str
    instance_index: int
    status: str
    construct_name: str
    aligned_position: list[int]
    change_reasons: list[str]
    base_block: dict[str, Any] | None
    target_block: dict[str, Any] | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "diff_id": self.diff_id,
            "instance_index": self.instance_index,
            "status": self.status,
            "construct_name": self.construct_name,
            "aligned_position": self.aligned_position,
            "change_reasons": self.change_reasons,
            "base_block": self.base_block,
            "target_block": self.target_block,
        }


@dataclass(slots=True)
class LoadedDiff:
    """Computed diff scene paired with per-instance block comparison records."""

    diff_id: str
    scene: dict[str, Any]
    block_details: list[DiffBlockDetail]

    def get_block(self, instance_index: int) -> dict[str, Any] | None:
        if instance_index < 0 or instance_index >= len(self.block_details):
            return None
        return self.block_details[instance_index].to_dict()


def _index_flat_instances(bp: LoadedBlueprint) -> dict[tuple[int, int], int]:
    inst = bp.scene["instances"]
    c_indices = inst["construct_indices"]
    b_indices = inst["block_indices"]
    return {(c_indices[i], b_indices[i]): i for i in range(len(c_indices))}


def _compute_world_transforms(constructs: list[dict[str, Any]]) -> list[tuple[Vec3, Quat]]:
    """Compute world (pos, rot) for every construct in parent-first order."""
    transforms: list[tuple[Vec3, Quat]] = [(IDENTITY_POS, IDENTITY_ROT)] * len(constructs)
    for c in constructs:
        idx = c["index"]
        parent_idx = c["parent_index"]
        if parent_idx is None:
            transforms[idx] = (IDENTITY_POS, IDENTITY_ROT)
        else:
            p_pos, p_rot = transforms[parent_idx]
            lp_raw = c["local_position"]
            lr_raw = c["local_rotation"]
            lp: Vec3 = (float(lp_raw[0]), float(lp_raw[1]), float(lp_raw[2]))
            lr: Quat = (float(lr_raw[0]), float(lr_raw[1]), float(lr_raw[2]), float(lr_raw[3]))
            transforms[idx] = combine_transform(p_pos, p_rot, lp, lr)
    return transforms


def _detect_origin_offset(
    root_a: list[BlockRecord],
    root_b: list[BlockRecord],
    *,
    align_origin: bool,
) -> tuple[tuple[int, int, int], int, int]:
    """Return `(applied_offset, match_count_unaligned, match_count_aligned)`."""
    a_key_counts: Counter[tuple[str, int, int, int]] = Counter()
    b_key_counts: Counter[tuple[str, int, int, int]] = Counter()
    a_guid_pos: dict[str, list[tuple[int, int, int]]] = defaultdict(list)
    b_guid_pos: dict[str, list[tuple[int, int, int]]] = defaultdict(list)

    for rec in root_a:
        if rec.guid is None:
            continue
        pos = (int(rec.local_position[0]), int(rec.local_position[1]), int(rec.local_position[2]))
        a_key_counts[(rec.guid, pos[0], pos[1], pos[2])] += 1
        a_guid_pos[rec.guid].append(pos)

    for rec in root_b:
        if rec.guid is None:
            continue
        pos = (int(rec.local_position[0]), int(rec.local_position[1]), int(rec.local_position[2]))
        b_key_counts[(rec.guid, pos[0], pos[1], pos[2])] += 1
        b_guid_pos[rec.guid].append(pos)

    def score_offset(offset: tuple[int, int, int]) -> int:
        ox, oy, oz = offset
        total = 0
        for (guid, ax, ay, az), cnt_a in a_key_counts.items():
            cnt_b = b_key_counts.get((guid, ax + ox, ay + oy, az + oz), 0)
            if cnt_b:
                total += cnt_a if cnt_a < cnt_b else cnt_b
        return total

    zero = (0, 0, 0)
    score_zero = score_offset(zero)
    if not align_origin or not root_a or not root_b:
        return zero, score_zero, score_zero

    candidates: list[tuple[int, int, int]] = [zero]
    seen: set[tuple[int, int, int]] = {zero}

    def add_candidate(off: tuple[int, int, int]) -> None:
        if off not in seen and len(candidates) < MAX_CANDIDATE_OFFSETS:
            seen.add(off)
            candidates.append(off)

    # Rare anchor GUID offset voting
    votes: Counter[tuple[int, int, int]] = Counter()
    for guid, pos_a_list in a_guid_pos.items():
        if not (RARE_GUID_MIN <= len(pos_a_list) <= RARE_GUID_MAX):
            continue
        pos_b_list = b_guid_pos.get(guid)
        if not pos_b_list or not (RARE_GUID_MIN <= len(pos_b_list) <= RARE_GUID_MAX):
            continue
        for pa in pos_a_list:
            for pb in pos_b_list:
                votes[(pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2])] += 1

    for off, _count in votes.most_common(TOP_VOTED_OFFSETS):
        add_candidate(off)

    # Rounded mean-position difference
    sum_ax = sum(r.local_position[0] for r in root_a)
    sum_ay = sum(r.local_position[1] for r in root_a)
    sum_az = sum(r.local_position[2] for r in root_a)
    na = len(root_a)
    sum_bx = sum(r.local_position[0] for r in root_b)
    sum_by = sum(r.local_position[1] for r in root_b)
    sum_bz = sum(r.local_position[2] for r in root_b)
    nb = len(root_b)
    add_candidate(
        (
            int(round(sum_bx / nb - sum_ax / na)),
            int(round(sum_by / nb - sum_ay / na)),
            int(round(sum_bz / nb - sum_az / na)),
        )
    )

    # Min-coordinate difference
    min_ax = min(r.local_position[0] for r in root_a)
    min_ay = min(r.local_position[1] for r in root_a)
    min_az = min(r.local_position[2] for r in root_a)
    min_bx = min(r.local_position[0] for r in root_b)
    min_by = min(r.local_position[1] for r in root_b)
    min_bz = min(r.local_position[2] for r in root_b)
    add_candidate((int(min_bx - min_ax), int(min_by - min_ay), int(min_bz - min_az)))

    best_offset = zero
    best_score = score_zero
    best_key = (best_score, 0, 0, zero)

    for off in candidates:
        sc = score_zero if off == zero else score_offset(off)
        # Prefer highest score, then (0, 0, 0), then smallest L1 norm.
        l1 = abs(off[0]) + abs(off[1]) + abs(off[2])
        key = (sc, 1 if off == zero else 0, -l1, (-off[0], -off[1], -off[2]))
        if key > best_key:
            best_key = key
            best_offset = off
            best_score = sc

    return best_offset, score_zero, best_score


def _aggregate_stats(
    bp: LoadedBlueprint,
) -> tuple[
    dict[str, dict[str, Any]],
    dict[str, dict[str, Any]],
    dict[str, dict[str, Any]],
]:
    by_cat: dict[str, dict[str, Any]] = {}
    by_mat: dict[str, dict[str, Any]] = {}
    by_item: dict[str, dict[str, Any]] = {}

    for block_list in bp.construct_blocks:
        for rec in block_list:
            cat_row = by_cat.get(rec.category)
            if cat_row is None:
                by_cat[rec.category] = {
                    "label": rec.category_label,
                    "count": 1,
                    "cost": rec.cost,
                    "weight": rec.weight,
                }
            else:
                cat_row["count"] += 1
                cat_row["cost"] += rec.cost
                cat_row["weight"] += rec.weight

            mat_row = by_mat.get(rec.material_group)
            if mat_row is None:
                by_mat[rec.material_group] = {
                    "count": 1,
                    "cost": rec.cost,
                    "weight": rec.weight,
                }
            else:
                mat_row["count"] += 1
                mat_row["cost"] += rec.cost
                mat_row["weight"] += rec.weight

            item_key = rec.guid or rec.raw_name
            item_row = by_item.get(item_key)
            if item_row is None:
                by_item[item_key] = {
                    "guid": item_key,
                    "display_name": rec.display_name,
                    "category_label": rec.category_label,
                    "count": 1,
                    "cost": rec.cost,
                    "weight": rec.weight,
                }
            else:
                item_row["count"] += 1
                item_row["cost"] += rec.cost
                item_row["weight"] += rec.weight

    return by_cat, by_mat, by_item


def _build_deltas(
    base: LoadedBlueprint,
    target: LoadedBlueprint,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    cat_a, mat_a, item_a = _aggregate_stats(base)
    cat_b, mat_b, item_b = _aggregate_stats(target)

    category_deltas: list[dict[str, Any]] = []
    for key in set(cat_a) | set(cat_b):
        ra = cat_a.get(key)
        rb = cat_b.get(key)
        cnt_a = ra["count"] if ra else 0
        cnt_b = rb["count"] if rb else 0
        cnt_d = cnt_b - cnt_a
        cost_d = (rb["cost"] if rb else 0.0) - (ra["cost"] if ra else 0.0)
        weight_d = (rb["weight"] if rb else 0.0) - (ra["weight"] if ra else 0.0)
        if cnt_d == 0 and abs(cost_d) <= 1e-6 and abs(weight_d) <= 1e-6:
            continue
        category_deltas.append(
            {
                "name": key,
                "label": (rb or ra)["label"],  # type: ignore[index]
                "count_a": cnt_a,
                "count_b": cnt_b,
                "count_delta": cnt_d,
                "cost_delta": _round4(cost_d),
                "weight_delta": _round4(weight_d),
            }
        )
    category_deltas.sort(key=lambda r: (-abs(r["cost_delta"]), -abs(r["count_delta"]), r["name"]))

    material_deltas: list[dict[str, Any]] = []
    for key in set(mat_a) | set(mat_b):
        ra = mat_a.get(key)
        rb = mat_b.get(key)
        cnt_a = ra["count"] if ra else 0
        cnt_b = rb["count"] if rb else 0
        cnt_d = cnt_b - cnt_a
        cost_d = (rb["cost"] if rb else 0.0) - (ra["cost"] if ra else 0.0)
        weight_d = (rb["weight"] if rb else 0.0) - (ra["weight"] if ra else 0.0)
        if cnt_d == 0 and abs(cost_d) <= 1e-6 and abs(weight_d) <= 1e-6:
            continue
        material_deltas.append(
            {
                "name": key,
                "count_a": cnt_a,
                "count_b": cnt_b,
                "count_delta": cnt_d,
                "cost_delta": _round4(cost_d),
                "weight_delta": _round4(weight_d),
            }
        )
    material_deltas.sort(key=lambda r: (-abs(r["cost_delta"]), -abs(r["count_delta"]), r["name"]))

    item_deltas: list[dict[str, Any]] = []
    for key in set(item_a) | set(item_b):
        ra = item_a.get(key)
        rb = item_b.get(key)
        cnt_a = ra["count"] if ra else 0
        cnt_b = rb["count"] if rb else 0
        cnt_d = cnt_b - cnt_a
        cost_d = (rb["cost"] if rb else 0.0) - (ra["cost"] if ra else 0.0)
        weight_d = (rb["weight"] if rb else 0.0) - (ra["weight"] if ra else 0.0)
        if cnt_d == 0 and abs(cost_d) <= 1e-6 and abs(weight_d) <= 1e-6:
            continue
        ref = rb or ra
        item_deltas.append(
            {
                "guid": key,
                "display_name": ref["display_name"],  # type: ignore[index]
                "category_label": ref["category_label"],  # type: ignore[index]
                "count_a": cnt_a,
                "count_b": cnt_b,
                "count_delta": cnt_d,
                "cost_delta": _round4(cost_d),
                "weight_delta": _round4(weight_d),
            }
        )
    item_deltas.sort(key=lambda r: (-abs(r["cost_delta"]), -abs(r["count_delta"]), r["display_name"], r["guid"]))
    return category_deltas, material_deltas, item_deltas[:MAX_ITEM_DELTAS]


def _blocks_modified(rec_a: BlockRecord, rec_b: BlockRecord) -> list[str]:
    reasons: list[str] = []
    if rec_a.guid != rec_b.guid or (rec_a.guid is None and rec_a.raw_name != rec_b.raw_name):
        reasons.append("material_or_block_changed")
    if rec_a.rotation_index != rec_b.rotation_index:
        reasons.append("rotation_changed")
    return reasons


def diff_blueprints(
    base: LoadedBlueprint,
    target: LoadedBlueprint,
    catalog: Catalog,
    *,
    align_origin: bool = True,
) -> LoadedDiff:
    """Compute a structural and spatial diff placing Base A into Target B's frame."""
    seed = f"{base.blueprint_id}:{target.blueprint_id}:{int(align_origin)}"
    diff_id = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:12]

    constructs_a: list[dict[str, Any]] = base.scene["constructs"]
    constructs_b: list[dict[str, Any]] = target.scene["constructs"]
    root_blocks_a = base.construct_blocks[0] if base.construct_blocks else []
    root_blocks_b = target.construct_blocks[0] if target.construct_blocks else []

    applied_offset, score_zero, best_score = _detect_origin_offset(
        root_blocks_a, root_blocks_b, align_origin=align_origin
    )
    ox, oy, oz = applied_offset

    # Precompute world transforms for A and B constructs
    world_a = _compute_world_transforms(constructs_a)
    world_b = _compute_world_transforms(constructs_b)

    children_a: dict[int, list[dict[str, Any]]] = defaultdict(list)
    children_b: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for c in constructs_a:
        if c["parent_index"] is not None:
            children_a[c["parent_index"]].append(c)
    for c in constructs_b:
        if c["parent_index"] is not None:
            children_b[c["parent_index"]].append(c)

    # Hierarchical BFS construct matching
    @dataclass(slots=True)
    class _ConstructNode:
        diff_idx: int
        parent_diff_idx: int | None
        status: str  # "matched" | "added" | "removed"
        ca_idx: int | None
        cb_idx: int | None
        mount_shift: list[float]
        diff_world_pos: Vec3
        diff_world_rot: Quat

    nodes: list[_ConstructNode] = []

    def expected_pos_in_b(ca: dict[str, Any], parent_a_idx: int) -> tuple[float, float, float]:
        lp = ca["local_position"]
        if parent_a_idx == 0:
            return (float(lp[0]) + ox, float(lp[1]) + oy, float(lp[2]) + oz)
        return (float(lp[0]), float(lp[1]), float(lp[2]))

    def add_removed_subtree(ca: dict[str, Any], parent_node: _ConstructNode) -> None:
        lp_raw = ca["local_position"]
        lr_raw = ca["local_rotation"]
        if parent_node.diff_idx == 0:
            lp: Vec3 = (float(lp_raw[0]) + ox, float(lp_raw[1]) + oy, float(lp_raw[2]) + oz)
        else:
            lp = (float(lp_raw[0]), float(lp_raw[1]), float(lp_raw[2]))
        lr: Quat = (float(lr_raw[0]), float(lr_raw[1]), float(lr_raw[2]), float(lr_raw[3]))
        dw_pos, dw_rot = combine_transform(parent_node.diff_world_pos, parent_node.diff_world_rot, lp, lr)
        node = _ConstructNode(
            diff_idx=len(nodes),
            parent_diff_idx=parent_node.diff_idx,
            status="removed",
            ca_idx=ca["index"],
            cb_idx=None,
            mount_shift=[0.0, 0.0, 0.0],
            diff_world_pos=dw_pos,
            diff_world_rot=dw_rot,
        )
        nodes.append(node)
        for child_a in children_a.get(ca["index"], []):
            add_removed_subtree(child_a, node)

    def add_added_subtree(cb: dict[str, Any], parent_node: _ConstructNode) -> None:
        dw_pos, dw_rot = world_b[cb["index"]]
        node = _ConstructNode(
            diff_idx=len(nodes),
            parent_diff_idx=parent_node.diff_idx,
            status="added",
            ca_idx=None,
            cb_idx=cb["index"],
            mount_shift=[0.0, 0.0, 0.0],
            diff_world_pos=dw_pos,
            diff_world_rot=dw_rot,
        )
        nodes.append(node)
        for child_b in children_b.get(cb["index"], []):
            add_added_subtree(child_b, node)

    root_node = _ConstructNode(
        diff_idx=0,
        parent_diff_idx=None,
        status="matched",
        ca_idx=0 if constructs_a else None,
        cb_idx=0 if constructs_b else None,
        mount_shift=[0.0, 0.0, 0.0],
        diff_world_pos=IDENTITY_POS,
        diff_world_rot=IDENTITY_ROT,
    )
    nodes.append(root_node)

    queue: deque[_ConstructNode] = deque([root_node])
    while queue:
        parent = queue.popleft()
        if parent.ca_idx is None or parent.cb_idx is None:
            continue
        list_a = children_a.get(parent.ca_idx, [])
        list_b = children_b.get(parent.cb_idx, [])
        matched_a: set[int] = set()
        matched_b: set[int] = set()
        matched_pairs: list[tuple[dict[str, Any], dict[str, Any], list[float]]] = []

        expected_a = {ca["index"]: expected_pos_in_b(ca, parent.ca_idx) for ca in list_a}

        def pos_b(cb: dict[str, Any]) -> tuple[float, float, float]:
            lp = cb["local_position"]
            return (float(lp[0]), float(lp[1]), float(lp[2]))

        # Pass 1: exact persistent_index > 0
        p1_cands: list[tuple[float, int, int, dict[str, Any], dict[str, Any]]] = []
        for ca in list_a:
            pidx = int(ca.get("persistent_index") or 0)
            if pidx <= 0:
                continue
            ep = expected_a[ca["index"]]
            for cb in list_b:
                if int(cb.get("persistent_index") or 0) == pidx:
                    p1_cands.append((_vec3_dist(ep, pos_b(cb)), ca["index"], cb["index"], ca, cb))
        p1_cands.sort(key=lambda t: (t[0], t[1], t[2]))
        for _d, ia, ib, ca, cb in p1_cands:
            if ia in matched_a or ib in matched_b:
                continue
            matched_a.add(ia)
            matched_b.add(ib)
            ep = expected_a[ia]
            bp = pos_b(cb)
            matched_pairs.append((ca, cb, [_round4(bp[0] - ep[0]), _round4(bp[1] - ep[1]), _round4(bp[2] - ep[2])]))

        # Pass 2: same non-null item_guid + distance <= 2.0m
        p2_cands: list[tuple[float, int, int, dict[str, Any], dict[str, Any]]] = []
        for ca in list_a:
            if ca["index"] in matched_a or not ca.get("item_guid"):
                continue
            ep = expected_a[ca["index"]]
            for cb in list_b:
                if cb["index"] in matched_b or cb.get("item_guid") != ca["item_guid"]:
                    continue
                d = _vec3_dist(ep, pos_b(cb))
                if d <= MATCH_RADIUS_GUID_M:
                    p2_cands.append((d, ca["index"], cb["index"], ca, cb))
        p2_cands.sort(key=lambda t: (t[0], t[1], t[2]))
        for _d, ia, ib, ca, cb in p2_cands:
            if ia in matched_a or ib in matched_b:
                continue
            matched_a.add(ia)
            matched_b.add(ib)
            ep = expected_a[ia]
            bp = pos_b(cb)
            matched_pairs.append((ca, cb, [_round4(bp[0] - ep[0]), _round4(bp[1] - ep[1]), _round4(bp[2] - ep[2])]))

        # Pass 3: closest Euclidean distance <= 0.5m
        p3_cands: list[tuple[float, int, int, dict[str, Any], dict[str, Any]]] = []
        for ca in list_a:
            if ca["index"] in matched_a:
                continue
            ep = expected_a[ca["index"]]
            for cb in list_b:
                if cb["index"] in matched_b:
                    continue
                d = _vec3_dist(ep, pos_b(cb))
                if d <= MATCH_RADIUS_POS_M:
                    p3_cands.append((d, ca["index"], cb["index"], ca, cb))
        p3_cands.sort(key=lambda t: (t[0], t[1], t[2]))
        for _d, ia, ib, ca, cb in p3_cands:
            if ia in matched_a or ib in matched_b:
                continue
            matched_a.add(ia)
            matched_b.add(ib)
            ep = expected_a[ia]
            bp = pos_b(cb)
            matched_pairs.append((ca, cb, [_round4(bp[0] - ep[0]), _round4(bp[1] - ep[1]), _round4(bp[2] - ep[2])]))

        matched_pairs.sort(key=lambda t: (t[1]["index"], t[0]["index"]))
        for ca, cb, shift in matched_pairs:
            dw_pos, dw_rot = world_b[cb["index"]]
            child_node = _ConstructNode(
                diff_idx=len(nodes),
                parent_diff_idx=parent.diff_idx,
                status="matched",
                ca_idx=ca["index"],
                cb_idx=cb["index"],
                mount_shift=shift,
                diff_world_pos=dw_pos,
                diff_world_rot=dw_rot,
            )
            nodes.append(child_node)
            queue.append(child_node)

        for cb in list_b:
            if cb["index"] not in matched_b:
                add_added_subtree(cb, parent)

        for ca in list_a:
            if ca["index"] not in matched_a:
                add_removed_subtree(ca, parent)

    # Flat instance indexing for fast geometry copy
    inst_a = base.scene["instances"]
    inst_b = target.scene["instances"]
    flat_a = _index_flat_instances(base)
    flat_b = _index_flat_instances(target)

    # Unified output arrays
    centers: list[float] = []
    anchors: list[float] = []
    extents: list[float] = []
    quaternions: list[float] = []
    paint_colors: list[float] = []
    lod_colors: list[float] = []
    category_colors: list[float] = []
    armour_colors: list[float] = []
    diff_colors: list[float] = []
    diff_statuses: list[int] = []
    mesh_palette: list[str | None] = [None]
    mesh_palette_map: dict[str, int] = {}
    mesh_indices: list[int] = []
    construct_indices: list[int] = []
    block_indices: list[int] = []
    block_details: list[DiffBlockDetail] = []

    min_x = math.inf
    min_y = math.inf
    min_z = math.inf
    max_x = -math.inf
    max_y = -math.inf
    max_z = -math.inf

    total_added = 0
    total_removed = 0
    total_modified = 0
    total_unchanged = 0

    def map_mesh(src_inst: dict[str, Any], src_flat: int) -> int:
        raw_idx = src_inst["mesh_indices"][src_flat]
        palette = src_inst["mesh_palette"]
        if 0 < raw_idx < len(palette):
            m_guid = palette[raw_idx]
            if m_guid is not None:
                mapped = mesh_palette_map.get(m_guid)
                if mapped is None:
                    mapped = len(mesh_palette)
                    mesh_palette.append(m_guid)
                    mesh_palette_map[m_guid] = mapped
                return mapped
        return 0

    def update_bounds(wx: float, wy: float, wz: float, ext_x: float, ext_y: float, ext_z: float, q: tuple[float, float, float, float]) -> None:
        nonlocal min_x, min_y, min_z, max_x, max_y, max_z
        hx, hy, hz = ext_x * 0.5, ext_y * 0.5, ext_z * 0.5
        qx, qy, qz, qw = q
        xx, yy, zz = qx * qx, qy * qy, qz * qz
        xy, xz, yz = qx * qy, qx * qz, qy * qz
        xw, yw, zw = qx * qw, qy * qw, qz * qw
        ax = abs(1.0 - 2.0 * (yy + zz)) * hx + abs(2.0 * (xy - zw)) * hy + abs(2.0 * (xz + yw)) * hz
        ay = abs(2.0 * (xy + zw)) * hx + abs(1.0 - 2.0 * (xx + zz)) * hy + abs(2.0 * (yz - xw)) * hz
        az = abs(2.0 * (xz - yw)) * hx + abs(2.0 * (yz + xw)) * hy + abs(1.0 - 2.0 * (xx + yy)) * hz
        if wx - ax < min_x:
            min_x = wx - ax
        if wy - ay < min_y:
            min_y = wy - ay
        if wz - az < min_z:
            min_z = wz - az
        if wx + ax > max_x:
            max_x = wx + ax
        if wy + ay > max_y:
            max_y = wy + ay
        if wz + az > max_z:
            max_z = wz + az

    def emit_instance(
        *,
        status_code: int,
        diff_c_idx: int,
        construct_name: str,
        aligned_pos: list[int],
        change_reasons: list[str],
        src_inst: dict[str, Any],
        src_flat: int,
        center_override: tuple[float, float, float] | None,
        anchor_override: tuple[float, float, float] | None,
        quat_override: Quat | None,
        rec_a: BlockRecord | None,
        rec_b: BlockRecord | None,
    ) -> None:
        i3 = src_flat * 3
        i4 = src_flat * 4
        if center_override is not None:
            cx, cy, cz = center_override
        else:
            cx, cy, cz = src_inst["centers"][i3], src_inst["centers"][i3 + 1], src_inst["centers"][i3 + 2]
        if anchor_override is not None:
            ax, ay, az = anchor_override
        else:
            ax, ay, az = src_inst["anchors"][i3], src_inst["anchors"][i3 + 1], src_inst["anchors"][i3 + 2]
        ex, ey, ez = src_inst["extents"][i3], src_inst["extents"][i3 + 1], src_inst["extents"][i3 + 2]
        if quat_override is not None:
            q = quat_override
        else:
            q = (
                src_inst["quaternions"][i4],
                src_inst["quaternions"][i4 + 1],
                src_inst["quaternions"][i4 + 2],
                src_inst["quaternions"][i4 + 3],
            )
        dr, dg, db = DIFF_COLORS[status_code]
        out_idx = len(block_details)

        centers.extend((cx, cy, cz))
        anchors.extend((ax, ay, az))
        extents.extend((ex, ey, ez))
        quaternions.extend(q)
        paint_colors.extend(src_inst["paint_colors"][i3 : i3 + 3])
        lod_colors.extend(src_inst["lod_colors"][i3 : i3 + 3])
        category_colors.extend(src_inst["category_colors"][i3 : i3 + 3])
        armour_colors.extend(src_inst["armour_colors"][i3 : i3 + 3])
        diff_colors.extend((dr, dg, db))
        diff_statuses.append(status_code)
        mesh_indices.append(map_mesh(src_inst, src_flat))
        construct_indices.append(diff_c_idx)
        block_indices.append(out_idx)
        update_bounds(cx, cy, cz, ex, ey, ez, q)

        block_details.append(
            DiffBlockDetail(
                diff_id=diff_id,
                instance_index=out_idx,
                status=STATUS_NAMES[status_code],
                construct_name=construct_name,
                aligned_position=aligned_pos,
                change_reasons=change_reasons,
                base_block=rec_a.to_dict() if rec_a is not None else None,
                target_block=rec_b.to_dict() if rec_b is not None else None,
            )
        )

    def removed_geometry_override(
        node: _ConstructNode,
        rec_a: BlockRecord,
        src_flat: int,
    ) -> tuple[tuple[float, float, float], tuple[float, float, float], Quat]:
        i3 = src_flat * 3
        i4 = src_flat * 4
        assert node.ca_idx is not None
        if node.ca_idx == 0:
            c_x = inst_a["centers"][i3] + ox
            c_y = inst_a["centers"][i3 + 1] + oy
            c_z = inst_a["centers"][i3 + 2] + oz
            a_x = inst_a["anchors"][i3] + ox
            a_y = inst_a["anchors"][i3 + 1] + oy
            a_z = inst_a["anchors"][i3 + 2] + oz
            q = (
                inst_a["quaternions"][i4],
                inst_a["quaternions"][i4 + 1],
                inst_a["quaternions"][i4 + 2],
                inst_a["quaternions"][i4 + 3],
            )
            return (c_x, c_y, c_z), (a_x, a_y, a_z), q

        wa_pos, wa_rot = world_a[node.ca_idx]
        dw_pos, dw_rot = node.diff_world_pos, node.diff_world_rot
        shifted_a_pos = (wa_pos[0] + ox, wa_pos[1] + oy, wa_pos[2] + oz)
        if _vec3_dist(shifted_a_pos, dw_pos) <= 1e-4 and _quat_close(wa_rot, dw_rot):
            c_x = inst_a["centers"][i3] + ox
            c_y = inst_a["centers"][i3 + 1] + oy
            c_z = inst_a["centers"][i3 + 2] + oz
            a_x = inst_a["anchors"][i3] + ox
            a_y = inst_a["anchors"][i3 + 1] + oy
            a_z = inst_a["anchors"][i3 + 2] + oz
            q = (
                inst_a["quaternions"][i4],
                inst_a["quaternions"][i4 + 1],
                inst_a["quaternions"][i4 + 2],
                inst_a["quaternions"][i4 + 3],
            )
            return (c_x, c_y, c_z), (a_x, a_y, a_z), q

        # Transform removed block from sub-construct local grid into aligned Target B world space
        lx, ly, lz = float(rec_a.local_position[0]), float(rec_a.local_position[1]), float(rec_a.local_position[2])
        item = catalog.get(rec_a.guid) if rec_a.guid else None
        local_center_offset = item.local_center if item is not None else [0.0, 0.0, 0.0]
        rotated_offset = mat_apply(blr_matrix(rec_a.rotation_index), local_center_offset)
        local_anchor = (lx, ly, lz)
        local_center = (lx + rotated_offset[0], ly + rotated_offset[1], lz + rotated_offset[2])
        rot_anchor = quat_rotate(dw_rot, local_anchor)
        rot_center = quat_rotate(dw_rot, local_center)
        w_anchor = (dw_pos[0] + rot_anchor[0], dw_pos[1] + rot_anchor[1], dw_pos[2] + rot_anchor[2])
        w_center = (dw_pos[0] + rot_center[0], dw_pos[1] + rot_center[1], dw_pos[2] + rot_center[2])
        w_quat = quat_mul(dw_rot, blr_quaternion(rec_a.rotation_index))
        return w_center, w_anchor, w_quat

    construct_diffs: list[dict[str, Any]] = []
    out_constructs: list[dict[str, Any]] = []

    for node in nodes:
        blocks_a = base.construct_blocks[node.ca_idx] if node.ca_idx is not None else []
        blocks_b = target.construct_blocks[node.cb_idx] if node.cb_idx is not None else []
        meta_a = constructs_a[node.ca_idx] if node.ca_idx is not None else None
        meta_b = constructs_b[node.cb_idx] if node.cb_idx is not None else None
        name_a = meta_a["name"] if meta_a is not None else None
        name_b = meta_b["name"] if meta_b is not None else None
        c_name = name_b if name_b is not None else (name_a or f"Sub-Construct {node.diff_idx}")

        c_added = 0
        c_removed = 0
        c_modified = 0
        c_unchanged = 0

        is_root = node.diff_idx == 0
        if node.status == "matched":
            map_a: dict[tuple[int, int, int], deque[BlockRecord]] = defaultdict(deque)
            for rec in blocks_a:
                px, py, pz = rec.local_position
                key = (px + ox, py + oy, pz + oz) if is_root else (px, py, pz)
                map_a[key].append(rec)

            for rec_b in blocks_b:
                px, py, pz = rec_b.local_position
                key = (px, py, pz)
                bucket = map_a.get(key)
                flat_idx_b = flat_b[(rec_b.construct_index, rec_b.block_index)]
                if bucket:
                    if len(bucket) > 1:
                        match_idx = next(
                            (idx for idx, cand in enumerate(bucket) if not _blocks_modified(cand, rec_b)),
                            0,
                        )
                        if match_idx == 0:
                            rec_a = bucket.popleft()
                        else:
                            rec_a = bucket[match_idx]
                            del bucket[match_idx]
                    else:
                        rec_a = bucket.popleft()
                    reasons = _blocks_modified(rec_a, rec_b)
                    if reasons:
                        status_code = STATUS_MODIFIED
                        c_modified += 1
                    else:
                        status_code = STATUS_UNCHANGED
                        c_unchanged += 1
                    emit_instance(
                        status_code=status_code,
                        diff_c_idx=node.diff_idx,
                        construct_name=c_name,
                        aligned_pos=[px, py, pz],
                        change_reasons=reasons,
                        src_inst=inst_b,
                        src_flat=flat_idx_b,
                        center_override=None,
                        anchor_override=None,
                        quat_override=None,
                        rec_a=rec_a,
                        rec_b=rec_b,
                    )
                else:
                    c_added += 1
                    emit_instance(
                        status_code=STATUS_ADDED,
                        diff_c_idx=node.diff_idx,
                        construct_name=c_name,
                        aligned_pos=[px, py, pz],
                        change_reasons=["added_in_target"],
                        src_inst=inst_b,
                        src_flat=flat_idx_b,
                        center_override=None,
                        anchor_override=None,
                        quat_override=None,
                        rec_a=None,
                        rec_b=rec_b,
                    )

            # Remaining unmatched blocks in A are removed
            for key, bucket in map_a.items():
                while bucket:
                    rec_a = bucket.popleft()
                    c_removed += 1
                    flat_idx_a = flat_a[(rec_a.construct_index, rec_a.block_index)]
                    center_ovr, anchor_ovr, quat_ovr = removed_geometry_override(node, rec_a, flat_idx_a)
                    emit_instance(
                        status_code=STATUS_REMOVED,
                        diff_c_idx=node.diff_idx,
                        construct_name=c_name,
                        aligned_pos=[key[0], key[1], key[2]],
                        change_reasons=["removed_from_base"],
                        src_inst=inst_a,
                        src_flat=flat_idx_a,
                        center_override=center_ovr,
                        anchor_override=anchor_ovr,
                        quat_override=quat_ovr,
                        rec_a=rec_a,
                        rec_b=None,
                    )

        elif node.status == "added":
            for rec_b in blocks_b:
                c_added += 1
                px, py, pz = rec_b.local_position
                flat_idx_b = flat_b[(rec_b.construct_index, rec_b.block_index)]
                emit_instance(
                    status_code=STATUS_ADDED,
                    diff_c_idx=node.diff_idx,
                    construct_name=c_name,
                    aligned_pos=[px, py, pz],
                    change_reasons=["added_in_target"],
                    src_inst=inst_b,
                    src_flat=flat_idx_b,
                    center_override=None,
                    anchor_override=None,
                    quat_override=None,
                    rec_a=None,
                    rec_b=rec_b,
                )

        else:  # "removed"
            for rec_a in blocks_a:
                c_removed += 1
                px, py, pz = rec_a.local_position
                flat_idx_a = flat_a[(rec_a.construct_index, rec_a.block_index)]
                center_ovr, anchor_ovr, quat_ovr = removed_geometry_override(node, rec_a, flat_idx_a)
                emit_instance(
                    status_code=STATUS_REMOVED,
                    diff_c_idx=node.diff_idx,
                    construct_name=c_name,
                    aligned_pos=[px, py, pz],
                    change_reasons=["removed_from_base"],
                    src_inst=inst_a,
                    src_flat=flat_idx_a,
                    center_override=center_ovr,
                    anchor_override=anchor_ovr,
                    quat_override=quat_ovr,
                    rec_a=rec_a,
                    rec_b=None,
                )

        total_added += c_added
        total_removed += c_removed
        total_modified += c_modified
        total_unchanged += c_unchanged

        block_count_a = len(blocks_a)
        block_count_b = len(blocks_b)
        diff_block_count = c_added + c_removed + c_modified + c_unchanged

        construct_diffs.append(
            {
                "diff_construct_index": node.diff_idx,
                "parent_diff_construct_index": node.parent_diff_idx,
                "status": node.status,
                "name_a": name_a,
                "name_b": name_b,
                "construct_index_a": node.ca_idx,
                "construct_index_b": node.cb_idx,
                "block_count_a": block_count_a,
                "block_count_b": block_count_b,
                "block_count_delta": block_count_b - block_count_a,
                "added_blocks": c_added,
                "removed_blocks": c_removed,
                "modified_blocks": c_modified,
                "unchanged_blocks": c_unchanged,
                "mount_shift": node.mount_shift,
            }
        )
        out_constructs.append(
            {
                "index": node.diff_idx,
                "parent_index": node.parent_diff_idx,
                "name": c_name,
                "diff_status": node.status,
                "block_count": diff_block_count,
                "world_position": [_round4(v) for v in node.diff_world_pos],
                "world_rotation": [_round4(v) for v in node.diff_world_rot],
            }
        )

    instance_count = len(block_details)
    if instance_count == 0:
        bounds_min = [0.0, 0.0, 0.0]
        bounds_max = [0.0, 0.0, 0.0]
    else:
        bounds_min = [_round4(min_x), _round4(min_y), _round4(min_z)]
        bounds_max = [_round4(max_x), _round4(max_y), _round4(max_z)]

    sum_a = base.scene["summary"]
    sum_b = target.scene["summary"]
    com_a = sum_a["center_of_mass"]
    com_b = sum_b["center_of_mass"]
    com_delta = [
        _round4(com_b[0] - (com_a[0] + ox)),
        _round4(com_b[1] - (com_a[1] + oy)),
        _round4(com_b[2] - (com_a[2] + oz)),
    ]
    com_shift = _round4(math.sqrt(com_delta[0] ** 2 + com_delta[1] ** 2 + com_delta[2] ** 2))

    category_deltas, material_deltas, item_deltas = _build_deltas(base, target)

    scene: dict[str, Any] = {
        "diff_id": diff_id,
        "base": {
            "blueprint_id": base.blueprint_id,
            "name": base.scene["name"],
            "source_path": base.scene["source_path"],
            "game_version": base.scene["game_version"],
        },
        "target": {
            "blueprint_id": target.blueprint_id,
            "name": target.scene["name"],
            "source_path": target.scene["source_path"],
            "game_version": target.scene["game_version"],
        },
        "alignment": {
            "enabled": align_origin,
            "applied_offset": [ox, oy, oz],
            "match_count_unaligned": score_zero,
            "match_count_aligned": best_score,
        },
        "summary": {
            "added_blocks": total_added,
            "removed_blocks": total_removed,
            "modified_blocks": total_modified,
            "unchanged_blocks": total_unchanged,
            "total_blocks_a": sum_a["total_blocks"],
            "total_blocks_b": sum_b["total_blocks"],
            "total_blocks_delta": sum_b["total_blocks"] - sum_a["total_blocks"],
            "calculated_cost_a": sum_a["calculated_block_cost"],
            "calculated_cost_b": sum_b["calculated_block_cost"],
            "calculated_cost_delta": _round4(sum_b["calculated_block_cost"] - sum_a["calculated_block_cost"]),
            "saved_cost_a": sum_a["saved_material_cost"],
            "saved_cost_b": sum_b["saved_material_cost"],
            "saved_cost_delta": _round4(sum_b["saved_material_cost"] - sum_a["saved_material_cost"]),
            "contained_cost_a": sum_a["contained_material_cost"],
            "contained_cost_b": sum_b["contained_material_cost"],
            "contained_cost_delta": _round4(sum_b["contained_material_cost"] - sum_a["contained_material_cost"]),
            "weight_a": sum_a["total_weight"],
            "weight_b": sum_b["total_weight"],
            "weight_delta": _round4(sum_b["total_weight"] - sum_a["total_weight"]),
            "volume_voxels_a": sum_a["total_volume_voxels"],
            "volume_voxels_b": sum_b["total_volume_voxels"],
            "volume_voxels_delta": sum_b["total_volume_voxels"] - sum_a["total_volume_voxels"],
            "center_of_mass_a": com_a,
            "center_of_mass_b": com_b,
            "center_of_mass_delta": com_delta,
            "center_of_mass_shift_m": com_shift,
            "dimensions_a": sum_a["dimensions"],
            "dimensions_b": sum_b["dimensions"],
            "bounds_min": bounds_min,
            "bounds_max": bounds_max,
            "category_deltas": category_deltas,
            "material_deltas": material_deltas,
            "item_deltas": item_deltas,
            "construct_diffs": construct_diffs,
        },
        "constructs": out_constructs,
        "instances": {
            "count": instance_count,
            "centers": centers,
            "anchors": anchors,
            "extents": extents,
            "quaternions": quaternions,
            "paint_colors": paint_colors,
            "lod_colors": lod_colors,
            "category_colors": category_colors,
            "armour_colors": armour_colors,
            "diff_colors": diff_colors,
            "diff_statuses": diff_statuses,
            "mesh_palette": mesh_palette,
            "mesh_indices": mesh_indices,
            "construct_indices": construct_indices,
            "block_indices": block_indices,
        },
    }
    return LoadedDiff(diff_id=diff_id, scene=scene, block_details=block_details)
