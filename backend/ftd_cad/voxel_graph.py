"""Tier 3 voxel connectivity graph, iterative structural analysis, and armor raycasting."""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from .blueprint import BlockRecord, IDENTITY_POS, IDENTITY_ROT, LoadedBlueprint
from .rotations import Quat, Vec3, blr_matrix, combine_transform, parse_quat, parse_vec3, quat_normalize, quat_rotate

CARDINAL_AXES: tuple[tuple[str, str, tuple[int, int, int]], ...] = (
    ("pos_x", "Starboard (+X)", (1, 0, 0)),
    ("neg_x", "Port (-X)", (-1, 0, 0)),
    ("pos_y", "Top (+Y)", (0, 1, 0)),
    ("neg_y", "Bottom (-Y)", (0, -1, 0)),
    ("pos_z", "Bow (+Z)", (0, 0, 1)),
    ("neg_z", "Stern (-Z)", (0, 0, -1)),
)

_LOCAL_FACE_VECTORS: tuple[tuple[str, tuple[int, int, int]], ...] = (
    ("right", (1, 0, 0)),
    ("left", (-1, 0, 0)),
    ("up", (0, 1, 0)),
    ("down", (0, -1, 0)),
    ("forwards", (0, 0, 1)),
    ("back", (0, 0, -1)),
)

_CARDINAL_BIT_VECS: tuple[tuple[int, int, int], ...] = (
    (1, 0, 0),   # bit 0: +X (opposite: bit 1, -X)
    (-1, 0, 0),  # bit 1: -X (opposite: bit 0, +X)
    (0, 1, 0),   # bit 2: +Y (opposite: bit 3, -Y)
    (0, -1, 0),  # bit 3: -Y (opposite: bit 2, +Y)
    (0, 0, 1),   # bit 4: +Z (opposite: bit 5, -Z)
    (0, 0, -1),  # bit 5: -Z (opposite: bit 4, +Z)
)

_VEC_TO_BIT: dict[tuple[int, int, int], int] = {vec: 1 << idx for idx, vec in enumerate(_CARDINAL_BIT_VECS)}
_MAX_DETACHED_BLOCKS = 512

# Precomputed local-face-key -> rotated-cardinal-bit mappings for all 24 BLR states.
_BLR_FACE_TO_BIT: tuple[tuple[tuple[str, int], ...], ...] = tuple(
    tuple(
        (
            face_name,
            _VEC_TO_BIT[
                (
                    m[0][0] * fv[0] + m[0][1] * fv[1] + m[0][2] * fv[2],
                    m[1][0] * fv[0] + m[1][1] * fv[1] + m[1][2] * fv[2],
                    m[2][0] * fv[0] + m[2][1] * fv[1] + m[2][2] * fv[2],
                )
            ],
        )
        for face_name, fv in _LOCAL_FACE_VECTORS
    )
    for m in (blr_matrix(i) for i in range(24))
)


def _finite_float(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if math.isfinite(parsed) else default


def _is_decoration(block: BlockRecord) -> bool:
    return "decoration" in block.roles


def _attach_mask(attach_directions: dict[str, bool], rotation_index: int) -> int:
    if not attach_directions:
        return 0
    mapping = _BLR_FACE_TO_BIT[rotation_index if 0 <= rotation_index < 24 else 0]
    mask = 0
    for face_name, bit in mapping:
        if attach_directions.get(face_name, False):
            mask |= bit
    return mask


def rotated_attach_faces(
    attach_directions: dict[str, bool],
    rotation_index: int,
) -> dict[tuple[int, int, int], bool]:
    """Rotate FtD local `AttachDirections` into construct-local cardinal direction vectors."""
    m = blr_matrix(rotation_index)
    result: dict[tuple[int, int, int], bool] = {}
    for face_name, fv in _LOCAL_FACE_VECTORS:
        rotated = (
            m[0][0] * fv[0] + m[0][1] * fv[1] + m[0][2] * fv[2],
            m[1][0] * fv[0] + m[1][1] * fv[1] + m[1][2] * fv[2],
            m[2][0] * fv[0] + m[2][1] * fv[1] + m[2][2] * fv[2],
        )
        result[rotated] = bool(attach_directions.get(face_name, False))
    return result


def block_local_voxels(block: BlockRecord) -> list[tuple[int, int, int]]:
    """Return all construct-local integer voxels occupied by `block`."""
    bx = int(block.local_position[0])
    by = int(block.local_position[1])
    bz = int(block.local_position[2])
    snx = max(0, int(block.size_neg[0]))
    sny = max(0, int(block.size_neg[1]))
    snz = max(0, int(block.size_neg[2]))
    spx = max(0, int(block.size_pos[0]))
    spy = max(0, int(block.size_pos[1]))
    spz = max(0, int(block.size_pos[2]))

    if snx == 0 and sny == 0 and snz == 0 and spx == 0 and spy == 0 and spz == 0:
        return [(bx, by, bz)]

    m = blr_matrix(block.rotation_index)
    m00, m01, m02 = m[0]
    m10, m11, m12 = m[1]
    m20, m21, m22 = m[2]

    voxels: list[tuple[int, int, int]] = []
    for ox in range(-snx, spx + 1):
        mx0 = bx + m00 * ox
        my0 = by + m10 * ox
        mz0 = bz + m20 * ox
        for oy in range(-sny, spy + 1):
            mx1 = mx0 + m01 * oy
            my1 = my0 + m11 * oy
            mz1 = mz0 + m21 * oy
            for oz in range(-snz, spz + 1):
                voxels.append((mx1 + m02 * oz, my1 + m12 * oz, mz1 + m22 * oz))
    return voxels


def _get_construct_world_transforms(loaded: LoadedBlueprint) -> list[tuple[Vec3, Quat]]:
    """Return validated `(world_pos, world_rot)` per construct, reconstructing from scene if absent."""
    num_constructs = len(loaded.construct_blocks)
    if num_constructs == 0:
        return []

    existing = loaded.construct_world_transforms
    if len(existing) == num_constructs:
        validated: list[tuple[Vec3, Quat]] = []
        all_valid = True
        for pos, rot in existing:
            if (
                len(pos) == 3
                and len(rot) == 4
                and all(math.isfinite(float(v)) for v in pos)
                and all(math.isfinite(float(v)) for v in rot)
            ):
                validated.append(
                    (
                        (float(pos[0]), float(pos[1]), float(pos[2])),
                        quat_normalize(rot),
                    )
                )
            else:
                all_valid = False
                break
        if all_valid:
            return validated

    constructs = loaded.scene.get("constructs") or []
    by_idx: dict[int, dict[str, Any]] = {}
    for entry in constructs:
        if isinstance(entry, dict) and "index" in entry:
            by_idx[int(entry["index"])] = entry

    resolved: dict[int, tuple[Vec3, Quat]] = {}
    for c_idx in range(num_constructs):
        if c_idx in resolved:
            continue
        chain: list[int] = []
        seen: set[int] = set()
        curr: int | None = c_idx
        while curr is not None and curr not in resolved and curr not in seen:
            seen.add(curr)
            chain.append(curr)
            entry = by_idx.get(curr)
            if entry is None or curr == 0:
                curr = None
            else:
                parent_raw = entry.get("parent_index")
                curr = int(parent_raw) if parent_raw is not None else None

        for node_idx in reversed(chain):
            entry = by_idx.get(node_idx)
            if entry is None or node_idx == 0:
                resolved[node_idx] = (IDENTITY_POS, IDENTITY_ROT)
                continue
            parent_raw = entry.get("parent_index")
            p_idx = int(parent_raw) if parent_raw is not None else None
            p_pos, p_rot = (
                resolved.get(p_idx, (IDENTITY_POS, IDENTITY_ROT))
                if p_idx is not None
                else (IDENTITY_POS, IDENTITY_ROT)
            )
            l_pos = parse_vec3(entry.get("local_position"), default=IDENTITY_POS)
            l_rot = parse_quat(entry.get("local_rotation"), default=IDENTITY_ROT)
            resolved[node_idx] = combine_transform(p_pos, p_rot, l_pos, l_rot)

    return [resolved.get(i, (IDENTITY_POS, IDENTITY_ROT)) for i in range(num_constructs)]


def get_construct_world_transforms(loaded: LoadedBlueprint) -> list[tuple[Vec3, Quat]]:
    return _get_construct_world_transforms(loaded)


def block_world_voxels(block: BlockRecord, world_pos: Vec3, world_rot: Quat) -> list[tuple[int, int, int]]:
    return _block_world_voxels(block, world_pos, world_rot)


def _block_world_voxels(block: BlockRecord, world_pos: Vec3, world_rot: Quat) -> list[tuple[int, int, int]]:
    """Project `block`'s local voxels into translation-equivariant integer world voxel coordinates."""
    wx0, wy0, wz0 = world_pos
    if not (math.isfinite(wx0) and math.isfinite(wy0) and math.isfinite(wz0)):
        return []

    local_voxels = block_local_voxels(block)
    if len(local_voxels) == 1:
        lx, ly, lz = local_voxels[0]
        rx, ry, rz = quat_rotate(world_rot, (float(lx), float(ly), float(lz)))
        wx, wy, wz = wx0 + rx, wy0 + ry, wz0 + rz
        if not (math.isfinite(wx) and math.isfinite(wy) and math.isfinite(wz)):
            return []
        return [(math.floor(wx + 0.5), math.floor(wy + 0.5), math.floor(wz + 0.5))]

    result: list[tuple[int, int, int]] = []
    seen: set[tuple[int, int, int]] = set()
    for lx, ly, lz in local_voxels:
        rx, ry, rz = quat_rotate(world_rot, (float(lx), float(ly), float(lz)))
        wx, wy, wz = wx0 + rx, wy0 + ry, wz0 + rz
        if not (math.isfinite(wx) and math.isfinite(wy) and math.isfinite(wz)):
            continue
        coord = (math.floor(wx + 0.5), math.floor(wy + 0.5), math.floor(wz + 0.5))
        if coord not in seen:
            seen.add(coord)
            result.append(coord)
    return result


def _global_index_map_for_construct(loaded: LoadedBlueprint, construct_index: int) -> dict[int, int]:
    instances = loaded.scene.get("instances") or {}
    c_indices = instances.get("construct_indices") or []
    b_indices = instances.get("block_indices") or []
    limit = min(len(c_indices), len(b_indices))
    mapping: dict[int, int] = {}
    for g_idx in range(limit):
        if c_indices[g_idx] == construct_index:
            mapping[int(b_indices[g_idx])] = g_idx
    return mapping


def _global_index_lookup(loaded: LoadedBlueprint) -> dict[tuple[int, int], int]:
    instances = loaded.scene.get("instances") or {}
    c_indices = instances.get("construct_indices") or []
    b_indices = instances.get("block_indices") or []
    limit = min(len(c_indices), len(b_indices))
    return {(int(c_indices[g_idx]), int(b_indices[g_idx])): g_idx for g_idx in range(limit)}


@dataclass(slots=True)
class ConstructGraph:
    """Physical and mutual-attachment voxel adjacency graph for a single construct."""

    construct_index: int
    voxel_to_block: dict[tuple[int, int, int], int]
    block_voxels: dict[int, list[tuple[int, int, int]]]
    adjacency: dict[int, set[int]]
    attach_adjacency: dict[int, set[int]]
    global_index_map: dict[int, int]


@dataclass(slots=True)
class StructuralAnalysis:
    """Connected-component and iterative articulation-point analysis for a construct."""

    main_component: set[int]
    floating_islands: list[list[int]]
    articulation_impacts: dict[int, dict[str, Any]]


@dataclass(slots=True)
class ArmorVoxel:
    """Single occupied voxel stored in an `ArmorGrid`."""

    global_index: int
    construct_index: int
    block_index: int
    is_armor: bool
    armour_class: float
    material_group: str
    display_name: str


@dataclass(slots=True)
class ArmorGrid:
    """Sparse voxel occupancy grid used for cardinal armor raycasting."""

    voxels: dict[tuple[int, int, int], ArmorVoxel]
    bounds_min: tuple[int, int, int]
    bounds_max: tuple[int, int, int]
    x_bounds_by_yz: dict[tuple[int, int], tuple[int, int]] = field(default_factory=dict)
    y_bounds_by_xz: dict[tuple[int, int], tuple[int, int]] = field(default_factory=dict)
    z_bounds_by_xy: dict[tuple[int, int], tuple[int, int]] = field(default_factory=dict)


def build_construct_graph(loaded: LoadedBlueprint, construct_index: int) -> ConstructGraph:
    """Build physical 6-neighbor and mutual `AttachDirections` graphs for `construct_index`."""
    if construct_index < 0 or construct_index >= len(loaded.construct_blocks):
        raise IndexError(f"Construct index out of range: {construct_index}")

    blocks = loaded.construct_blocks[construct_index]
    voxel_to_block: dict[tuple[int, int, int], int] = {}
    block_voxels: dict[int, list[tuple[int, int, int]]] = {}
    adjacency: dict[int, set[int]] = {}
    attach_adjacency: dict[int, set[int]] = {}
    attach_masks: dict[int, int] = {}

    for b_idx, block in enumerate(blocks):
        if _is_decoration(block):
            continue
        voxels = block_local_voxels(block)
        block_voxels[b_idx] = voxels
        adjacency[b_idx] = set()
        attach_adjacency[b_idx] = set()
        attach_masks[b_idx] = _attach_mask(block.attach_directions, block.rotation_index)
        for coord in voxels:
            if coord not in voxel_to_block:
                voxel_to_block[coord] = b_idx

    # Check only the 3 positive cardinal neighbors per occupied voxel so every shared face
    # between distinct blocks is inspected exactly once.
    for (vx, vy, vz), b_idx in voxel_to_block.items():
        mask_b = attach_masks[b_idx]
        adj_b = adjacency[b_idx]
        att_b = attach_adjacency[b_idx]

        nx_idx = voxel_to_block.get((vx + 1, vy, vz))
        if nx_idx is not None and nx_idx != b_idx:
            adj_b.add(nx_idx)
            adjacency[nx_idx].add(b_idx)
            if (mask_b & 1) and (attach_masks[nx_idx] & 2):
                att_b.add(nx_idx)
                attach_adjacency[nx_idx].add(b_idx)

        ny_idx = voxel_to_block.get((vx, vy + 1, vz))
        if ny_idx is not None and ny_idx != b_idx:
            adj_b.add(ny_idx)
            adjacency[ny_idx].add(b_idx)
            if (mask_b & 4) and (attach_masks[ny_idx] & 8):
                att_b.add(ny_idx)
                attach_adjacency[ny_idx].add(b_idx)

        nz_idx = voxel_to_block.get((vx, vy, vz + 1))
        if nz_idx is not None and nz_idx != b_idx:
            adj_b.add(nz_idx)
            adjacency[nz_idx].add(b_idx)
            if (mask_b & 16) and (attach_masks[nz_idx] & 32):
                att_b.add(nz_idx)
                attach_adjacency[nz_idx].add(b_idx)

    return ConstructGraph(
        construct_index=construct_index,
        voxel_to_block=voxel_to_block,
        block_voxels=block_voxels,
        adjacency=adjacency,
        attach_adjacency=attach_adjacency,
        global_index_map=_global_index_map_for_construct(loaded, construct_index),
    )


def analyze_structure(graph: ConstructGraph, blocks: list[BlockRecord]) -> StructuralAnalysis:
    """Find connected components and articulation-point severance impacts iteratively."""
    all_nodes = set(graph.block_voxels.keys()) | set(graph.attach_adjacency.keys())
    if not all_nodes:
        return StructuralAnalysis(main_component=set(), floating_islands=[], articulation_impacts={})

    # 1. Iterative connected components over mutual attach adjacency.
    visited: set[int] = set()
    components: list[list[int]] = []
    attach_adj = graph.attach_adjacency

    for start in sorted(all_nodes):
        if start in visited:
            continue
        comp: list[int] = []
        queue: deque[int] = deque((start,))
        visited.add(start)
        while queue:
            curr = queue.popleft()
            comp.append(curr)
            neighbors = attach_adj.get(curr)
            if not neighbors:
                continue
            for nxt in neighbors:
                if nxt not in visited and nxt in all_nodes:
                    visited.add(nxt)
                    queue.append(nxt)
        components.append(comp)

    components.sort(key=lambda c: (-len(c), min(c)))
    main_nodes = sorted(components[0])
    main_component = set(main_nodes)
    floating_islands = [sorted(c) for c in components[1:]]

    n = len(main_nodes)
    if n <= 2:
        return StructuralAnalysis(
            main_component=main_component,
            floating_islands=floating_islands,
            articulation_impacts={},
        )

    # 2. Compact dense indexing for iterative Tarjan DFS on main_component.
    node_to_id = {b_idx: i for i, b_idx in enumerate(main_nodes)}
    adj: list[list[int]] = [[] for _ in range(n)]
    is_heart = [False] * n
    heart_ids: list[int] = []
    num_blocks = len(blocks)

    for i, b_idx in enumerate(main_nodes):
        if 0 <= b_idx < num_blocks and "heart" in blocks[b_idx].roles:
            is_heart[i] = True
            heart_ids.append(i)
        raw_neighbors = attach_adj.get(b_idx)
        if raw_neighbors:
            adj[i] = [node_to_id[nb] for nb in sorted(raw_neighbors) if nb != b_idx and nb in node_to_id]

    total_hearts = len(heart_ids)

    # Iterative Tarjan DFS tracking Euler tour `order[tin[u]:tout[u]]`, subtree sizes, and hearts.
    order = [0] * n
    tin = [-1] * n
    tout = [0] * n
    low = [0] * n
    parent = [-1] * n
    next_edge = [0] * n
    subtree_size = [1] * n
    subtree_hearts = [1 if is_heart[i] else 0 for i in range(n)]
    subtree_min_block = list(main_nodes)
    root_children: list[int] = []
    cut_children: dict[int, list[int]] = {}

    timer = 0
    tin[0] = 0
    low[0] = 0
    order[0] = 0
    timer = 1
    stack = [0]

    while stack:
        u = stack[-1]
        edges = adj[u]
        ei = next_edge[u]
        if ei < len(edges):
            next_edge[u] = ei + 1
            v = edges[ei]
            if tin[v] == -1:
                parent[v] = u
                tin[v] = timer
                low[v] = timer
                order[timer] = v
                timer += 1
                if u == 0:
                    root_children.append(v)
                stack.append(v)
            elif v != parent[u]:
                tv = tin[v]
                if tv < low[u]:
                    low[u] = tv
        else:
            stack.pop()
            tout[u] = timer
            p = parent[u]
            if p != -1:
                subtree_size[p] += subtree_size[u]
                subtree_hearts[p] += subtree_hearts[u]
                if subtree_min_block[u] < subtree_min_block[p]:
                    subtree_min_block[p] = subtree_min_block[u]
                if low[u] < low[p]:
                    low[p] = low[u]
                if p != 0 and low[u] >= tin[p]:
                    cc = cut_children.get(p)
                    if cc is None:
                        cut_children[p] = [u]
                    else:
                        cc.append(u)

    # 3. Compute exact severance impacts by removing the single largest surviving component.
    articulation_impacts: dict[int, dict[str, Any]] = {}
    inv_n_pct = 100.0 / float(max(1, n))

    def _collect_outside_subtree(u_id: int, main_child: int) -> list[int]:
        start_skip = tin[main_child]
        end_skip = tout[main_child]
        collected: list[int] = []
        for idx in range(start_skip):
            node = order[idx]
            if node != u_id:
                collected.append(main_nodes[node])
                if len(collected) >= _MAX_DETACHED_BLOCKS:
                    collected.sort()
                    return collected
        for idx in range(end_skip, n):
            node = order[idx]
            if node != u_id:
                collected.append(main_nodes[node])
                if len(collected) >= _MAX_DETACHED_BLOCKS:
                    collected.sort()
                    return collected
        collected.sort()
        return collected

    def _collect_subtrees(children: list[int]) -> list[int]:
        collected: list[int] = []
        for child in children:
            for idx in range(tin[child], tout[child]):
                collected.append(main_nodes[order[idx]])
                if len(collected) >= _MAX_DETACHED_BLOCKS:
                    collected.sort()
                    return collected
        collected.sort()
        return collected

    def _min_block_outside(u_id: int, spans: list[tuple[int, int]]) -> int:
        # `main_nodes` is sorted ascending, so the first node outside `u_id` and `spans`
        # has the exact global minimum `block_index` of the parent-side component.
        for i in range(n):
            if i == u_id:
                continue
            ti = tin[i]
            in_span = False
            for start, end in spans:
                if start <= ti < end:
                    in_span = True
                    break
            if not in_span:
                return main_nodes[i]
        return main_nodes[u_id]

    # Handle root articulation point separately (root-invariant tie-break: size, hearts, -min_block_idx).
    if len(root_children) >= 2:
        largest_child = max(
            root_children,
            key=lambda c: (subtree_size[c], subtree_hearts[c], -subtree_min_block[c]),
        )
        largest_size = subtree_size[largest_child]
        detached_count = (n - 1) - largest_size
        detached_pct = float(detached_count) * inv_n_pct
        main_hearts = subtree_hearts[largest_child]
        u_heart = 1 if is_heart[0] else 0
        severed_heart_count = total_hearts - u_heart - main_hearts
        severed_hearts: list[int] = []
        if severed_heart_count > 0:
            ls = tin[largest_child]
            le = tout[largest_child]
            severed_hearts = [
                main_nodes[h]
                for h in heart_ids
                if h != 0 and not (ls <= tin[h] < le)
            ]
        detached_blocks = (
            _collect_subtrees([c for c in root_children if c != largest_child])
            if detached_count <= _MAX_DETACHED_BLOCKS
            else _collect_outside_subtree(0, largest_child)
        )
        articulation_impacts[main_nodes[0]] = {
            "detached_count": detached_count,
            "detached_pct": detached_pct,
            "detached_blocks": detached_blocks,
            "severs_heart": bool(severed_hearts),
            "severed_heart_blocks": severed_hearts,
        }

    # Handle non-root articulation points (root-invariant key: size, hearts, -min_block_idx).
    for u, cc in cut_children.items():
        cut_size_sum = 0
        cut_heart_sum = 0
        best_child = -1
        best_child_key = (-1, -1, 0)
        for v in cc:
            sv = subtree_size[v]
            hv = subtree_hearts[v]
            cut_size_sum += sv
            cut_heart_sum += hv
            key = (sv, hv, -subtree_min_block[v])
            if key > best_child_key:
                best_child_key = key
                best_child = v

        parent_side_size = (n - 1) - cut_size_sum
        u_heart = 1 if is_heart[u] else 0
        parent_side_hearts = total_hearts - u_heart - cut_heart_sum

        child_wins = False
        if best_child != -1:
            if best_child_key[0] > parent_side_size:
                child_wins = True
            elif best_child_key[0] == parent_side_size:
                if best_child_key[1] > parent_side_hearts:
                    child_wins = True
                elif best_child_key[1] == parent_side_hearts:
                    spans = [(tin[v], tout[v]) for v in cc]
                    parent_min_block = _min_block_outside(u, spans)
                    child_wins = best_child_key[2] > -parent_min_block

        if child_wins:
            largest_size = best_child_key[0]
            detached_count = (n - 1) - largest_size
            severed_heart_count = total_hearts - u_heart - subtree_hearts[best_child]
            severed_hearts = []
            if severed_heart_count > 0:
                ls = tin[best_child]
                le = tout[best_child]
                severed_hearts = [
                    main_nodes[h]
                    for h in heart_ids
                    if h != u and not (ls <= tin[h] < le)
                ]
            detached_blocks = _collect_outside_subtree(u, best_child)
        else:
            largest_size = parent_side_size
            detached_count = cut_size_sum
            severed_hearts = []
            if cut_heart_sum > 0:
                spans = [(tin[v], tout[v]) for v in cc]
                severed_hearts = [
                    main_nodes[h]
                    for h in heart_ids
                    if any(start <= tin[h] < end for start, end in spans)
                ]
            detached_blocks = _collect_subtrees(cc)

        articulation_impacts[main_nodes[u]] = {
            "detached_count": detached_count,
            "detached_pct": float(detached_count) * inv_n_pct,
            "detached_blocks": detached_blocks,
            "severs_heart": bool(severed_hearts),
            "severed_heart_blocks": severed_hearts,
        }

    return StructuralAnalysis(
        main_component=main_component,
        floating_islands=floating_islands,
        articulation_impacts=articulation_impacts,
    )


def build_armor_grid(
    loaded: LoadedBlueprint,
    *,
    include_surrounding_armor: bool,
    construct_index: int | None = None,
) -> ArmorGrid:
    """Build either a world-space composite armor grid or an isolated construct-local grid."""
    voxels: dict[tuple[int, int, int], ArmorVoxel] = {}
    min_x = min_y = min_z = 0
    max_x = max_y = max_z = 0
    has_voxel = False

    global_lookup = _global_index_lookup(loaded)

    def _insert_voxel(coord: tuple[int, int, int], entry: ArmorVoxel) -> None:
        nonlocal has_voxel, min_x, min_y, min_z, max_x, max_y, max_z
        prev = voxels.get(coord)
        if prev is None or (entry.is_armor, entry.armour_class) > (prev.is_armor, prev.armour_class):
            voxels[coord] = entry
        if not has_voxel:
            min_x = max_x = coord[0]
            min_y = max_y = coord[1]
            min_z = max_z = coord[2]
            has_voxel = True
        else:
            cx, cy, cz = coord
            if cx < min_x:
                min_x = cx
            elif cx > max_x:
                max_x = cx
            if cy < min_y:
                min_y = cy
            elif cy > max_y:
                max_y = cy
            if cz < min_z:
                min_z = cz
            elif cz > max_z:
                max_z = cz

    if include_surrounding_armor:
        transforms = _get_construct_world_transforms(loaded)
        for c_idx, blocks in enumerate(loaded.construct_blocks):
            world_pos, world_rot = transforms[c_idx]
            for b_idx, block in enumerate(blocks):
                if _is_decoration(block):
                    continue
                g_idx = global_lookup.get((c_idx, b_idx), -1)
                entry = ArmorVoxel(
                    global_index=g_idx,
                    construct_index=c_idx,
                    block_index=b_idx,
                    is_armor="armor" in block.roles,
                    armour_class=_finite_float(block.armour_class, 0.0),
                    material_group=block.material_group or "",
                    display_name=block.display_name or "",
                )
                for coord in _block_world_voxels(block, world_pos, world_rot):
                    _insert_voxel(coord, entry)
    else:
        target_c_idx = 0 if construct_index is None else construct_index
        if target_c_idx < 0 or target_c_idx >= len(loaded.construct_blocks):
            if not loaded.construct_blocks and construct_index is None:
                return ArmorGrid(voxels={}, bounds_min=(0, 0, 0), bounds_max=(0, 0, 0))
            raise IndexError(f"Construct index out of range: {target_c_idx}")

        blocks = loaded.construct_blocks[target_c_idx]
        for b_idx, block in enumerate(blocks):
            if _is_decoration(block):
                continue
            g_idx = global_lookup.get((target_c_idx, b_idx), -1)
            entry = ArmorVoxel(
                global_index=g_idx,
                construct_index=target_c_idx,
                block_index=b_idx,
                is_armor="armor" in block.roles,
                armour_class=_finite_float(block.armour_class, 0.0),
                material_group=block.material_group or "",
                display_name=block.display_name or "",
            )
            for coord in block_local_voxels(block):
                _insert_voxel(coord, entry)

    if not has_voxel:
        return ArmorGrid(voxels={}, bounds_min=(0, 0, 0), bounds_max=(0, 0, 0))

    # Build per-lane min/max bounds so cardinal rays skip empty exterior space in O(1).
    x_bounds_by_yz: dict[tuple[int, int], tuple[int, int]] = {}
    y_bounds_by_xz: dict[tuple[int, int], tuple[int, int]] = {}
    z_bounds_by_xy: dict[tuple[int, int], tuple[int, int]] = {}
    for cx, cy, cz in voxels:
        yz = (cy, cz)
        xb = x_bounds_by_yz.get(yz)
        if xb is None:
            x_bounds_by_yz[yz] = (cx, cx)
        elif cx < xb[0]:
            x_bounds_by_yz[yz] = (cx, xb[1])
        elif cx > xb[1]:
            x_bounds_by_yz[yz] = (xb[0], cx)

        xz = (cx, cz)
        yb = y_bounds_by_xz.get(xz)
        if yb is None:
            y_bounds_by_xz[xz] = (cy, cy)
        elif cy < yb[0]:
            y_bounds_by_xz[xz] = (cy, yb[1])
        elif cy > yb[1]:
            y_bounds_by_xz[xz] = (yb[0], cy)

        xy = (cx, cy)
        zb = z_bounds_by_xy.get(xy)
        if zb is None:
            z_bounds_by_xy[xy] = (cz, cz)
        elif cz < zb[0]:
            z_bounds_by_xy[xy] = (cz, zb[1])
        elif cz > zb[1]:
            z_bounds_by_xy[xy] = (zb[0], cz)

    return ArmorGrid(
        voxels=voxels,
        bounds_min=(min_x, min_y, min_z),
        bounds_max=(max_x, max_y, max_z),
        x_bounds_by_yz=x_bounds_by_yz,
        y_bounds_by_xz=y_bounds_by_xz,
        z_bounds_by_xy=z_bounds_by_xy,
    )


def _outermost_surface_voxels(
    coords: list[tuple[int, int, int]],
    direction: tuple[int, int, int],
) -> list[tuple[int, int, int]]:
    """Return the outermost voxel in each perpendicular lane along `direction`."""
    if len(coords) <= 1:
        return coords

    dx, dy, dz = direction
    lanes: dict[tuple[int, int], tuple[int, int, int]] = {}
    if dx != 0:
        for coord in coords:
            key = (coord[1], coord[2])
            prev = lanes.get(key)
            if prev is None or (dx > 0 and coord[0] > prev[0]) or (dx < 0 and coord[0] < prev[0]):
                lanes[key] = coord
    elif dy != 0:
        for coord in coords:
            key = (coord[0], coord[2])
            prev = lanes.get(key)
            if prev is None or (dy > 0 and coord[1] > prev[1]) or (dy < 0 and coord[1] < prev[1]):
                lanes[key] = coord
    else:
        for coord in coords:
            key = (coord[0], coord[1])
            prev = lanes.get(key)
            if prev is None or (dz > 0 and coord[2] > prev[2]) or (dz < 0 and coord[2] < prev[2]):
                lanes[key] = coord

    return [lanes[k] for k in sorted(lanes)]


def _cast_single_ray(
    start: tuple[int, int, int],
    direction: tuple[int, int, int],
    global_index: int,
    grid: ArmorGrid,
) -> dict[str, Any]:
    dx, dy, dz = direction
    sx, sy, sz = start
    cx = sx + dx
    cy = sy + dy
    cz = sz + dz
    voxels = grid.voxels

    raw_steps: list[tuple[str, str, float]] = []

    if dx != 0:
        lane = grid.x_bounds_by_yz.get((cy, cz))
        if lane is not None:
            lane_min, lane_max = lane
            if dx > 0:
                if cx < lane_min:
                    cx = lane_min
                end_x = lane_max
                while cx <= end_x:
                    v = voxels.get((cx, cy, cz))
                    if v is None:
                        raw_steps.append(("air", "Air", 0.0))
                    elif global_index >= 0 and v.global_index == global_index:
                        pass
                    elif v.is_armor:
                        label = v.material_group if v.material_group else (v.display_name or "Armor")
                        raw_steps.append(("armor", label, _finite_float(v.armour_class, 0.0)))
                    else:
                        raw_steps.append(("internal", "Internal", _finite_float(v.armour_class, 0.0)))
                    cx += 1
            else:
                if cx > lane_max:
                    cx = lane_max
                end_x = lane_min
                while cx >= end_x:
                    v = voxels.get((cx, cy, cz))
                    if v is None:
                        raw_steps.append(("air", "Air", 0.0))
                    elif global_index >= 0 and v.global_index == global_index:
                        pass
                    elif v.is_armor:
                        label = v.material_group if v.material_group else (v.display_name or "Armor")
                        raw_steps.append(("armor", label, _finite_float(v.armour_class, 0.0)))
                    else:
                        raw_steps.append(("internal", "Internal", _finite_float(v.armour_class, 0.0)))
                    cx -= 1
    elif dy != 0:
        lane = grid.y_bounds_by_xz.get((cx, cz))
        if lane is not None:
            lane_min, lane_max = lane
            if dy > 0:
                if cy < lane_min:
                    cy = lane_min
                end_y = lane_max
                while cy <= end_y:
                    v = voxels.get((cx, cy, cz))
                    if v is None:
                        raw_steps.append(("air", "Air", 0.0))
                    elif global_index >= 0 and v.global_index == global_index:
                        pass
                    elif v.is_armor:
                        label = v.material_group if v.material_group else (v.display_name or "Armor")
                        raw_steps.append(("armor", label, _finite_float(v.armour_class, 0.0)))
                    else:
                        raw_steps.append(("internal", "Internal", _finite_float(v.armour_class, 0.0)))
                    cy += 1
            else:
                if cy > lane_max:
                    cy = lane_max
                end_y = lane_min
                while cy >= end_y:
                    v = voxels.get((cx, cy, cz))
                    if v is None:
                        raw_steps.append(("air", "Air", 0.0))
                    elif global_index >= 0 and v.global_index == global_index:
                        pass
                    elif v.is_armor:
                        label = v.material_group if v.material_group else (v.display_name or "Armor")
                        raw_steps.append(("armor", label, _finite_float(v.armour_class, 0.0)))
                    else:
                        raw_steps.append(("internal", "Internal", _finite_float(v.armour_class, 0.0)))
                    cy -= 1
    else:
        lane = grid.z_bounds_by_xy.get((cx, cy))
        if lane is not None:
            lane_min, lane_max = lane
            if dz > 0:
                if cz < lane_min:
                    cz = lane_min
                end_z = lane_max
                while cz <= end_z:
                    v = voxels.get((cx, cy, cz))
                    if v is None:
                        raw_steps.append(("air", "Air", 0.0))
                    elif global_index >= 0 and v.global_index == global_index:
                        pass
                    elif v.is_armor:
                        label = v.material_group if v.material_group else (v.display_name or "Armor")
                        raw_steps.append(("armor", label, _finite_float(v.armour_class, 0.0)))
                    else:
                        raw_steps.append(("internal", "Internal", _finite_float(v.armour_class, 0.0)))
                    cz += 1
            else:
                if cz > lane_max:
                    cz = lane_max
                end_z = lane_min
                while cz >= end_z:
                    v = voxels.get((cx, cy, cz))
                    if v is None:
                        raw_steps.append(("air", "Air", 0.0))
                    elif global_index >= 0 and v.global_index == global_index:
                        pass
                    elif v.is_armor:
                        label = v.material_group if v.material_group else (v.display_name or "Armor")
                        raw_steps.append(("armor", label, _finite_float(v.armour_class, 0.0)))
                    else:
                        raw_steps.append(("internal", "Internal", _finite_float(v.armour_class, 0.0)))
                    cz -= 1

    # Strip trailing exterior air so "air" layers strictly represent internal gaps.
    while raw_steps and raw_steps[-1][0] == "air":
        raw_steps.pop()

    layers: list[dict[str, Any]] = []
    solid_armor_m = 0
    internal_blocks_m = 0
    air_gap_m = 0
    max_ac = 0.0

    for kind, label, ac in raw_steps:
        if kind == "armor":
            solid_armor_m += 1
            if ac > max_ac:
                max_ac = ac
        elif kind == "internal":
            internal_blocks_m += 1
        else:
            air_gap_m += 1

        if layers and layers[-1]["kind"] == kind and layers[-1]["label"] == label:
            layers[-1]["thickness_m"] += 1
            if ac > layers[-1]["max_ac"]:
                layers[-1]["max_ac"] = ac
        else:
            layers.append(
                {
                    "kind": kind,
                    "label": label,
                    "thickness_m": 1,
                    "max_ac": ac,
                }
            )

    if solid_armor_m == 0:
        if layers:
            tail = " | ".join(f"{layer['label']} {layer['thickness_m']}m" for layer in layers)
            profile_text = f"Exposed (0m armor) | {tail}"
        else:
            profile_text = "Exposed (0m armor)"
    else:
        profile_text = " | ".join(f"{layer['label']} {layer['thickness_m']}m" for layer in layers)

    return {
        "solid_armor_m": solid_armor_m,
        "internal_blocks_m": internal_blocks_m,
        "air_gap_m": air_gap_m,
        "max_ac": round(_finite_float(max_ac, 0.0), 4),
        "exposed": solid_armor_m == 0,
        "layers": layers,
        "profile_text": profile_text,
    }


def cast_cardinal_armor_rays(
    loaded: LoadedBlueprint,
    block: BlockRecord,
    global_index: int,
    grid: ArmorGrid,
    *,
    include_surrounding_armor: bool,
    transforms: list[tuple[Vec3, Quat]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Cast cardinal armor rays from `block` along all 6 axes and keep the weakest lane per axis."""
    if include_surrounding_armor:
        resolved_transforms = transforms if transforms is not None else _get_construct_world_transforms(loaded)
        if 0 <= block.construct_index < len(resolved_transforms):
            world_pos, world_rot = resolved_transforms[block.construct_index]
            source_voxels = _block_world_voxels(block, world_pos, world_rot)
        else:
            source_voxels = []
    else:
        source_voxels = block_local_voxels(block)

    result: dict[str, dict[str, Any]] = {}
    for axis_key, axis_label, direction in CARDINAL_AXES:
        if not source_voxels or not grid.voxels:
            best = {
                "solid_armor_m": 0,
                "internal_blocks_m": 0,
                "air_gap_m": 0,
                "max_ac": 0.0,
                "exposed": True,
                "layers": [],
                "profile_text": "Exposed (0m armor)",
            }
        else:
            surface = _outermost_surface_voxels(source_voxels, direction)
            candidates = [_cast_single_ray(start, direction, global_index, grid) for start in surface]
            best = min(
                candidates,
                key=lambda r: (
                    r["solid_armor_m"],
                    r["max_ac"],
                    r["air_gap_m"],
                    r["internal_blocks_m"],
                ),
            )
        result[axis_key] = {
            "axis": axis_key,
            "label": axis_label,
            "direction": [direction[0], direction[1], direction[2]],
            **best,
        }
    return result
