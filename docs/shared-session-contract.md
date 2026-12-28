# Shared Blueprint Session, Auto-Diff & Incremental Workspace Engine Contract

This contract specifies **CAD UX Pass 2 (Part 2)**:

1. **Backend Incremental Workspace Diff & Lint Engine** (`backend/ftd_cad/incremental_diff.py`, `backend/ftd_cad/incremental_lint.py`, wired into `BlueprintWorkspace` in `backend/ftd_cad/editor.py`).
2. **Frontend Shared Blueprint Session & Auto-Diff** (`frontend/src/session.js`, wired into `frontend/src/main.js`, `frontend/src/ui.js`, `frontend/index.html`, `frontend/src/styles.css`).

All existing Tier 1–5 REST API response schemas, security invariants (`403` path allowlist, `413` size caps, `409` non-overwrite save-copy, safe `textContent` DOM rendering, finite-float validation), and MCP tool schemas remain **100% backward-compatible**.

---

## 1. Backend Incremental Workspace Change Hook (`editor.py`)

`BlueprintWorkspace` emits a lightweight `_WorkspaceChangeRecord` whenever a mutation completes under `self._lock` in `_finalize_block_op_locked`, `_apply_delta_locked`, or `_op_rename_locked`:

```python
@dataclass(slots=True)
class WorkspaceBlockChange:
    construct_index: int | None          # None for rename-only operations
    is_block_edit: bool
    is_paint_only: bool                  # True if only color_index changed on mutated blocks
    removed: list[tuple[int, BlockSnapshot]]           # (slot_idx, old_snapshot)
    added: list[tuple[int, BlockSnapshot]]             # (slot_idx, new_snapshot)
    mutated: list[tuple[int, BlockSnapshot, BlockSnapshot]]  # (slot_idx, old_snap, new_snap)
    name_changed: bool
```

- If no incremental diff or lint engine has been instantiated yet on a workspace, recording a change has **zero** graph/grid overhead.
- Once instantiated (lazily on the first `diff_against_original(align_origin=False)` or `lint_current(options)` call), the engine subscribes to workspace changes and updates its persistent internal structures incrementally on every forward op, `undo`, and `redo`.

---

## 2. Backend Incremental Workspace Diff (`incremental_diff.py`)

### Scope & Exact Parity Guarantee
- Applies to `BlueprintWorkspace.diff_against_original(align_origin=False)` (the default for workspace diffing; `align_origin=True` delegates to `diff_blueprints(orig, cur, cat, align_origin=True)`).
- Must produce **100% schema and value parity** with `diff_blueprints(ws.original_loaded, ws.current_loaded, ws.catalog, align_origin=False)`:
  - Identical `diff_id`, `base`, `target`, `alignment` (including `match_count_unaligned` / `match_count_aligned`), `summary` counts, costs, weights, volumes, CoM delta/shift, bounds, `category_deltas`, `material_deltas`, `item_deltas`, `construct_diffs`, and `constructs`.
  - Identical `instances` arrays (`count`, `centers`, `anchors`, `extents`, `quaternions`, `paint_colors`, `lod_colors`, `category_colors`, `armour_colors`, `diff_colors`, `diff_statuses`, `mesh_palette`, `mesh_indices`, `construct_indices`, `block_indices`).
  - Identical `LoadedDiff.get_block(instance_index)` and duck-type compatible `LoadedDiff.block_details` (supporting `len(...)` and `__getitem__(i) -> DiffBlockDetail` lazily for `spatial.py` and `renderer.py` without allocating `DiffBlockDetail` dicts eagerly for every unchanged block).
  - Compacted `target_block["block_index"]` matches `ws.current_loaded` live dense order (`0..live_count-1` per construct).

### Incremental Mechanism
- **No raw re-materialization or JSON re-parse:** Reads directly from `ws.original_loaded` (immutable baseline) and live `ws._constructs[c].slots`.
- **Per-construct dirty-position tracking:**
  - Maintains baseline position buckets `orig_by_pos[c_idx][pos]` once at initialization, plus live position buckets `live_by_pos[c_idx][pos]` updated in O(changed blocks) on every edit/undo/redo.
  - Only `(c_idx, pos)` buckets touched since the last diff sync are re-matched (`unchanged` / `modified` / `added` / `removed`), updating per-construct diff counts, root alignment match count, and item/category/material deltas incrementally.
- **Revision caching:** Calling `diff_against_original(align_origin=False)` again at the same `ws.revision` returns the cached `LoadedDiff` in O(1).
- **Telemetry:** `last_diff_stats` reports `{mode: "cached" | "initial" | "incremental", dirty_positions: int, revision: int}`.

---

## 3. Backend Incremental Workspace Lint (`incremental_lint.py`)

### Scope & Exact Parity Guarantee
- Applies to `BlueprintWorkspace.lint_current(options)`.
- Must produce **100% exact parity** with `lint_blueprint(ws.current_loaded, ws.catalog, options)`:
  - Identical `lint_id`, `summary` (`total_blocks`, `total_findings`, `critical_count`, `warning_count`, `info_count`, `healthy_blocks`, `flagged_blocks`, `by_rule`, `audited_counts`, `main_component_blocks`, `floating_island_count`, `chokepoint_count`, `bounds_min`, `bounds_max`, `center_of_mass`, `dimensions`).
  - Identical sorted `findings` list (same `finding_id`, `rule_id`, `severity`, `instance_index`, `construct_index`, compacted `block_index`, `related_instance_indices`, `armor_profile`, `detached_count`, `detached_pct`).
  - Identical `instances` arrays (`lint_severities`, `lint_colors`, geometry/color arrays) and `LoadedLint.instance_to_cb` (using compacted `(c_idx, dense_b_idx)` matching `ws.current_loaded` for `spatial.py` and `renderer.py`).
  - Identical `LoadedLint.get_block(instance_index)` and `LoadedLint.get_armor_profile(instance_index)` without invoking `_materialize_raw_locked()` or `parse_blueprint_data()`.

### Incremental Mechanism by Rule Group
1. **Live Block Records (no JSON re-parse):** Maintains per-construct slot `BlockRecord` cache seeded from `ws.original_loaded.construct_blocks` and patched only for added/mutated/removed slots.
2. **Persistent `ArmorGrid` + Lane-Indexed Armor Ray Invalidation:**
   - Global (`include_surrounding_armor=True`) and per-construct local (`include_surrounding_armor=False`) grids maintain a sparse voxel collision stack (preserving exact `(is_armor, armour_class)` tie-breaking when overlapping voxels exist) and per-lane coordinate sets (`lane_xs[(y, z)]`, `lane_ys[(x, z)]`, `lane_zs[(x, y)]`) so adding/removing voxels updates `x_bounds_by_yz`, `y_bounds_by_xz`, and `z_bounds_by_xy` exactly in O(1) / O(lane occupancy).
   - Audited blocks (hearts, volatiles, weapons, engines) are indexed by their source voxels' three cardinal lanes `(y, z)`, `(x, z)`, `(x, y)`.
   - On edits, ONLY blocks whose source voxels share a cardinal lane with a modified voxel (plus newly added/mutated blocks) have their cached armor profiles invalidated and re-cast.
3. **Incremental Volatility Re-Check:**
   - Removes stale volatility findings for deleted/mutated slots.
   - Re-evaluates ONLY: (a) newly added/mutated volatile blocks, (b) existing volatile blocks within 6-neighbor local or `<= 1.5m` cross-construct world-voxel distance of any changed voxel, and (c) existing volatile blocks whose armor profile was invalidated (for `VOLATILE_EXPOSED`).
4. **Persistent `ConstructGraph` + Selective Structural Re-Analysis:**
   - Construct 6-neighbor `voxel_to_block`, `adjacency`, and mutual `attach_adjacency` are maintained incrementally by patching only the voxels and 6-neighbors of changed blocks (no full `build_construct_graph` rebuild).
   - `analyze_structure` (iterative connected components + Tarjan articulation points on main hull `construct_index == 0`) is **skipped completely (0 ms)** for paint-only edits, rename-only edits, decoration-only edits, and sub-construct (`construct_index > 0`) edits.
   - When main-hull non-decoration geometry/attachment topology changes, `analyze_structure` runs on the already-updated persistent `attach_adjacency` graph and caches the result.
5. **Revision + Options Cache:** Repeat `lint_current(options)` at the same `(ws.revision, canonical_options)` returns the cached `LoadedLint` in O(1).
6. **Telemetry:** `last_lint_stats` reports `{mode: "cached" | "initial" | "incremental" | "paint_or_rename_fastpath", rays_recast: int, volatility_rechecked: int, structure_recomputed: bool, armor_voxels_patched: int, graph_blocks_patched: int, revision: int}`.

---

## 4. Frontend Shared Blueprint Session & Auto-Diff (`frontend/src/session.js`)

### Core State (`BlueprintSessionManager`)
One active craft session is shared across **Inspect**, **Compare (Diff)**, **Lint**, and **Edit (CAD)**:
- `sourceKind`: `"none" | "path" | "upload" | "blank"`
- `sourceKey`: `"path:<path>" | "id:<blueprint_id>" | "blank:<workspace_id>" | null`
- `sourceName`: display name
- `baseScene`: original loaded scene (null for `blank`)
- `workspace`: active `EditorWorkspace` state (or `null` until opened in Edit)
- `diffMode`: `"auto_workspace" | "manual_ab"`
- `lintManualOverride`: `boolean`
- `diffCache`: `{ key, data }`
- `lintCache`: `{ key, data }`

### Mode Transition Rules
| Transition | Behavior |
| --- | --- |
| **Load / Select / New Blank** | If `workspace.dirty === true` and target craft differs from `sourceKey`, prompt via `#session-confirm-modal` before discarding unsaved edits. On confirm (or clean), reset caches, load craft, and reset camera/slicer. |
| **Inspect -> Edit** | If `workspace` already exists for active craft, display immediately (preserving camera & slice). Otherwise auto-open workspace from `baseScene.blueprint_id` (falling back to `baseScene.source_path` on 404). |
| **Edit -> Inspect** | Flush delta viewport snapshot if dirty. If `workspace.dirty` or `sourceKind === "blank"`, render live edited craft in Inspect with `[Edited]` badge, updated Overview/Breakdown stats, live O(1) block inspector lookup, and compact `#inspect-session-banner` (links to Edit and Compare). Preserve camera & slice. |
| **Inspect / Edit -> Lint** | If not manually overridden, auto-audit active craft (calling `POST /api/editor/{id}/lint` when workspace exists, or `POST /api/lint` with `blueprint_id` / `path` fallback when unedited). Cached by `(sourceKey, workspaceId, revision, canonicalLintOptions)` so tab bouncing never re-runs redundant audits. Manual blueprint pick in `#lint-target-select` sets `lintManualOverride = true` and shows `#lint-session-banner` with **"Audit Active Craft"** reset button. |
| **Inspect / Edit -> Compare (Diff)** | When `workspace.dirty === true` and `diffMode === "auto_workspace"`, automatically run `POST /api/editor/{id}/diff` (`align_origin=false`, cached by `(workspaceId, revision, alignOrigin)`) and display `#diff-session-banner` (`Live CAD Diff: Original -> Unsaved Edits`) with a **"Manual A/B"** toggle. In Manual A/B mode, show Base (A) / Target (B) selectors and a **"Back to Live CAD Diff"** button whenever unsaved edits exist. When clean (`!workspace?.dirty`), pre-fill Base (A) with active craft and show Manual A/B selectors. |
| **Same-craft tab switch** | Preserve camera position/target/lookMode and slicer axis/mode/value across `Inspect <-> Edit <-> Lint <-> Live CAD Diff` on the same craft. Reset camera only when loading a different craft or running an unrelated manual A/B diff. |
