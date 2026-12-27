# FtD CAD Performance Pass (Phase 1 + Phase 2) Contract

Locked contract for the Phase 1 + Phase 2 megaship optimization pass (`D11`), grounded in measured profiling from `PERFORMANCE_RESEARCH.md`.

---

## 1. Backward Compatibility Invariants

- All existing Tier 1, Tier 1.5, Tier 2, Tier 3, and Tier 4 API endpoints, response schemas, error codes (`400`, `403`, `404`, `409`, `413`), and tests remain 100% backward-compatible.
- Default `response_mode` for `/api/editor/{workspace_id}/ops`, `/undo`, and `/redo` stays `"full"` unless the client explicitly sends `"response_mode": "delta"`.
- Exported `.blueprint` JSON (`GET /api/editor/{workspace_id}/export` and `POST /api/editor/{workspace_id}/save-copy`) remains bit-for-bit lossless for untouched `BlockData`, `BlockState`, `BlockStringDataIds`/`BlockStringData`, `BP1`/`BP2`/`BEI`, `VehicleData`, `CSI`, `COL`, and `ContainedMaterialCost`.

---

## 2. Catalog Schema v6 & Mesh Manifold Metadata

### 2.1 `meshes.py`
- `parse_obj_text(...)` adds `"is_closed_manifold": bool` to its returned geometry dict:
  - True iff the triangulated mesh has `>= 4` triangles, strictly positive signed volume (`> 1e-5`, outward CCW winding in Three.js coordinates), and every directed half-edge (matched by quantized vertex coordinates `round(c * 10000)`) appears once with a matching opposite half-edge `(b, a)`.
  - `GET /api/meshes/{mesh_guid}` and `POST /api/meshes/batch` include `"is_closed_manifold": bool` on every mesh geometry entry (defaulting to `False` if unavailable).
- Helper `check_mesh_full_opaque_box(mesh: MeshRecord, size_neg: Sequence[int], size_pos: Sequence[int]) -> bool`:
  - Checks whether the `.obj` triangles cover at least `98%` of the geometric area of all 6 outer faces of the block's Three.js local bounding box:
    - `x in [-size_pos[0] - 0.5, size_neg[0] + 0.5]` (since `x_three = -x_ftd`)
    - `y in [-size_neg[1] - 0.5, size_pos[1] + 0.5]`
    - `z in [-size_neg[2] - 0.5, size_pos[2] + 0.5]`
  - Returns `False` if the mesh has no `.obj` or fails to parse.

### 2.2 `catalog.py` (`CATALOG_SCHEMA_VERSION = 6`)
- Add `is_full_opaque_box: bool = False` to `CatalogItem` (serialized to/from `data/catalog.json`, default `False` on older dicts).
- Computed once during catalog build:
  - False if `"decoration"` in `roles`, or `material_group == "Glass"`, or `class_name in ("LightBlock", "EraArmour", "Glass")`, or `"glass"` / `"window"` / `"porthole"` / `"mimic"` / `"hologram"` in lowercased display/raw name, or `voxel_count != sx * sy * sz`.
  - Otherwise, if the item has a resolved `.obj` mesh, set `is_full_opaque_box = check_mesh_full_opaque_box(mesh, size_neg, size_pos)`.
  - Fallback for synthetic test items with no `.obj` file on disk: true only when `category == "Core_Structural"` and `flags.get("structural_component")` is True and `"slope"`/`"wedge"`/`"corner"`/`"triangle"`/`"offset"`/`"transition"`/`"beam slope"`/`"pole"`/`"duct"`/`"glass"` are not in lowercased display/raw name.

---

## 3. Fast Blueprint Parsing, Compact SoA Storage & Conservative Occlusion

### 3.1 `rotations.py`
- Inline `_finite_vec3` and `_finite_quat` using direct `math.isfinite(x) and math.isfinite(y) and math.isfinite(z)` (no generator expressions).

### 3.2 `blueprint.py`
- **Per-GUID parse cache:** Inside `parse_blueprint_data`, cache item-constant derived tuples (`display_name`, `category`, `material_group`, `extents`, `local_center`, `lod_rgb`, `cat_rgb`, `armour_rgb`, `cost`, `weight`, `health`, `armour_class`, `voxel_count`, `mesh_guid`, `is_full_opaque_box`, `is_decoration`, etc.) keyed by `block_id` / `guid` so per-block work avoids repeating property/rounding/dict lookups `136k` times.
- **Compact SoA `ConstructBlockList`:** Implements `Sequence[BlockRecord]` (`__len__`, `__getitem__`, `__iter__`) backed by compact flat arrays (`block_ids`, `local_positions`, `world_centers`, `rotation_indices`, `color_indices`, `item_refs`) so `LoadedBlueprint` uses ~10x less RAM while staying 100% compatible with `diff.py`, `linter.py`, `voxel_graph.py`, and tests. `LoadedBlueprint.get_block(c_idx, b_idx)` materializes the dict directly for the requested block.
- **Conservative 6-Neighbor Opaque-Box Occlusion (`occluded_flags`):**
  - Computed per construct in `O(N)` during `parse_blueprint_data`:
    - Build `opaque_voxels: set[tuple[int, int, int]]` containing all local occupied voxels of blocks with `item.is_full_opaque_box == True`.
    - For each block in the construct: `occluded = 1` iff the block is NOT a decoration/mimic, has `>= 1` local occupied voxel, AND every occupied voxel `(x, y, z)` has all 6 neighbors `(x+1,y,z)`, `(x-1,y,z)`, `(x,y+1,z)`, `(x,y-1,z)`, `(x,y,z+1)`, `(x,y,z-1)` present in `opaque_voxels`.
    - Otherwise `occluded = 0`.
  - Added to `scene["instances"]["occluded_flags"]: list[int]` (`0` or `1`, length `count`, optional in legacy consumers).
  - Also added to `diff.py` and `linter.py` instance payloads? Optional (default `0` if omitted; frontend treats missing `occluded_flags` as all `0`).

---

## 4. Incremental In-Memory `BlueprintWorkspace` & Delta Patch API

### 4.1 Persistent Workspace State (`editor.py`)
- Eliminate `BlueprintWorkspace.from_loaded()` double-parse and redundant `copy.deepcopy(raw_data)`:
  - When `name` is unchanged (or blank), reuse `loaded` directly as `original_loaded` without calling `parse_blueprint_data` a second time.
  - Keep per-construct persistent runtime structures in memory across edits:
    - **Stable slot table** per construct (`slots: list[_WorkspaceBlock | None]`, where deleted entries become `None` tombstones and new placements append to `slots` or reuse freed tombstone indices — wait: to keep `block_index` and `instance_index` 100% deterministic and monotonic within a session without stale-index confusion, **deleting sets `slots[slot_idx] = None` (tombstone), and adding appends a new slot** (`slot_idx = len(slots)`), while undo of a delete restores `slots[slot_idx] = block` and undo of an add sets `slots[slot_idx] = None`!).
    - Each live `_WorkspaceBlock` holds: `instance_index` (unique stable global int `0, 1, 2, ...` matching frontend slot map), `construct_index`, `block_index` (= its construct `slot_idx`), `block_id`, `guid`, `position: tuple[int, int, int]`, `rotation_index`, `color_index`, `state`, `block_data`, `string_data_entries`, `bp1`, `bp2`, `orig_index` (for `BEI`), `occluded: int`.
    - Persistent `_ConstructOccupancy` map per construct (`solid_voxels`, `deco_voxels`, `opaque_voxels`, `block_voxels`) updated incrementally in `O(k)` per op (no full re-extraction or rebuild!).
    - Running incremental craft aggregates (`total_blocks`, `calculated_cost`, `total_weight`, `total_volume_voxels`, weighted CoM sum `(wx, wy, wz)`, `by_category`, `by_material`, `mapped_blocks`, `unmapped_blocks`, per-construct `block_count` and local bounds) updated in `O(k)`.
    - **Command-delta undo/redo stack (`MAX_UNDO_DEPTH = 50`):** Stores only the compact reversible delta (`construct_index`, `removed_blocks`, `added_blocks`, `mutated_blocks` with before/after `(guid, block_id, color_index, rotation_index, position)`, `prev_name`/`new_name`, `label`) instead of copying 136k-block construct arrays!
    - **Lazy raw JSON materialization:** `materialize_raw()` compacts live slots (`slot is not None`) in slot order and calls `serializer.apply_construct_mutations_to_raw(...)` ONLY when needed (`export_bytes()`, `save_copy()`, `diff_against_original()`, `lint_current()`), cached by `self.revision`!
    - **Direct block detail lookup:** `ws.get_block(construct_index, block_index)` looks up `slots[block_index]` directly in `O(1)` (returning `None` if tombstone or out of bounds), so `GET /api/blueprints/{ws_bp_id}/block/{c}/{b}` is `O(1)` and matches the exact `block_index` sent in both `"full"` scenes and `"delta"` patches!

### 4.2 Delta Patch Response Schema (`api.py` & `editor.py`)
- Request models `EditorOpRequest`, `EditorUndoRedoRequest`:
  - Existing fields preserved (`op`, `include_instances: bool = True`).
  - Add optional `response_mode: Literal["full", "delta"] = "full"`.
- Response fields on `EditorWorkspaceResponse`:
  - Existing fields preserved (`workspace_id`, `name`, `source_path`, `revision`, `dirty`, `can_undo`, `can_redo`, `undo_depth`, `redo_depth`, `last_op`, `scene`).
  - Add optional fields:
    - `response_mode: Literal["full", "delta"] = "full"`
    - `summary: dict[str, Any] | None = None` (populated in `"delta"` mode with exact `BlueprintSummary` schema)
    - `constructs: list[dict[str, Any]] | None = None` (populated in `"delta"` mode with exact `ConstructSummary` list)
    - `patch: dict[str, Any] | None = None` (populated when `response_mode == "delta"`):
      ```json
      {
        "construct_index": 0,
        "total_count": 136647,
        "slot_capacity": 136648,
        "removed_instance_indices": [42],
        "added": {
          "instance_indices": [136646],
          "construct_indices": [0],
          "block_indices": [125976],
          "centers": [x, y, z],
          "anchors": [x, y, z],
          "extents": [sx, sy, sz],
          "quaternions": [qx, qy, qz, qw],
          "paint_colors": [r, g, b],
          "lod_colors": [r, g, b],
          "category_colors": [r, g, b],
          "armour_colors": [r, g, b],
          "mesh_guids": ["guid-or-null"],
          "occluded_flags": [0]
        },
        "updated": {
          "instance_indices": [10],
          "centers": [x, y, z],
          "anchors": [x, y, z],
          "extents": [sx, sy, sz],
          "quaternions": [qx, qy, qz, qw],
          "paint_colors": [r, g, b],
          "lod_colors": [r, g, b],
          "category_colors": [r, g, b],
          "armour_colors": [r, g, b],
          "mesh_guids": ["guid-or-null"],
          "occluded_flags": [0]
        },
        "occlusion_updates": [[123, 0], [124, 1]],
        "new_mesh_guids": ["guid-if-new"]
      }
      ```
  - **Automatic fallback to `"full"`:** If an op touches more than `MAX_DELTA_PATCH_BLOCKS = 20_000` blocks (e.g. a 100,000-block hull-wide material refit), backend automatically falls back to `response_mode = "full"` with `scene` populated and `patch = None`. Frontend handles both cleanly!
  - **Initial `"full"` scene from `BlueprintWorkspace`:** `scene["instances"]` also includes `"instance_indices": list[int]` (optional; when absent, defaults to `0..count-1`) and `"occluded_flags": list[int]` so workspace tombstones map cleanly if a full scene is ever re-fetched mid-session.

---

## 5. Frontend Phase 1 + Phase 2 WebGL & CAD Architecture

### 5.1 On-Demand Rendering (`viewport.js`)
- Replace continuous 60 FPS `renderer.render()` with `requestRender()` / `this._needsRender = true`.
- `_animate()` runs only while `this._needsRender || this._cameraAnim || controlsChanged` (using Three.js r172's `OrbitControls.update()` boolean return value!).
- Every camera interaction (`controls.addEventListener("change", ...)`), pointer hover that moves the ghost, selection change, slice change, color/view toggle, mesh upload, delta patch, and resize calls `requestRender()`.

### 5.2 Fast Material, Buffer & Color Pipeline (`viewport.js`, `main.js`)
- **`FrontSide` / `DoubleSide` split:** Create `solidClosedMeshMaterial` (`side: THREE.FrontSide`) for meshes with `meshGeo.is_closed_manifold === true`, and keep `solidOpenMeshMaterial` (`side: THREE.DoubleSide`) for open/non-manifold meshes (`is_closed_manifold !== true`).
- **Lazy `boxGroup` construction:** When `renderMode === "mesh"`, do NOT allocate/populate `boxGroup` matrices during `loadScene()`. Only build `boxGroup` on demand if the user switches to Voxel Box View (or while waiting for initial meshes to stream, optional lightweight placeholder or build only for missing/fallback meshes). Even cleaner: keep box fallback per missing mesh in `meshGroup`, and build full `boxGroup` lazily when `setRenderMode("box")` is called (or immediately when initial `renderMode === "box"`).
- **Drop duplicate visibility pass on load:** Remove the redundant `refreshVisibilityAndMetrics()` re-upload right after `loadScene()` when visibility is already applied once.
- **256-entry sRGB-to-Linear LUT:** Precompute `SRGB_TO_LINEAR_LUT = new Float32Array(256)` once at module load and replace `THREE.Color.setRGB(..., SRGBColorSpace)` inside 136k-element loops.
- **Active-Count Compaction + Swap-With-Last (`InstancedMesh`):**
  - Allocate `InstancedMesh` buffers with capacity headroom (`count + Math.max(256, Math.ceil(count * 0.15))`) in CAD-capable scenes.
  - Maintain `mesh.count = activeCount` (packing visible instances at `[0 .. activeCount - 1]` and hidden/occluded/sliced instances at `[activeCount .. totalSlotCount - 1]`, or swapping removed slots out).
  - Eliminates GPU vertex shader work on hidden/occluded/sliced instances!
  - For single-block delta patches (`applyScenePatch(patch)`): add/remove/update only the touched instance slots using `instanceMatrix.addUpdateRange(...)` and `instanceColor.addUpdateRange(...)` (Three.js r172).

### 5.3 Conservative Interior Occlusion & Slice Cut-Face Reveal (`viewport.js`, `slicer.js`)
- Store `this.occludedFlags` (`Uint8Array`) from `instances.occluded_flags` (default all `0`).
- Visibility rule for instance `i` when construct & filter flags pass:
  - If `occlusionCullingEnabled` (default `true` in Inspect/Mesh/Box/Edit; in Diff/Lint ghosted mode, ONLY cull unchanged/healthy blocks with `occluded === 1`, NEVER added/removed/modified/flagged blocks!):
    - If `occludedFlags[i] === 1`:
      - When slicer is **OFF**: hide instance `i`.
      - When slicer is **ON (`layer` or `ortho2d`)**: reveal instance `i` (any block intersecting the 1m slice layer is exposed on the cut!).
      - When slicer is **ON (`clip` mode, keeping `<= sliceVal` or `>= sliceVal`)**: reveal instance `i` if its oriented bounding box reaches the cut face (`maxAxis >= sliceVal - 0.5` for `<=` clip, or `minAxis <= sliceVal + 0.5` for `>=` clip); keep deeper buried blocks culled!
- Coalesce slicer slider `input` events via `requestAnimationFrame` so rapid dragging never stalls the main thread.

### 5.4 Amanatides-Woo 3D Voxel DDA Raymarcher (`frontend/src/voxel_dda.js`)
- Pure ES module implementing per-construct sparse chunked voxel occupancy (`16^3` chunks of `Int32Array(4096)` storing `globalSlot + 1`, plus a small `Map<voxelKey, number[]>` for decorations sharing a voxel) and **Amanatides-Woo 3D DDA traversal**.
- Supports:
  - World-space ray transformed into each visible construct's local FtD integer grid (`pos_three -> ftd`, inverse construct transform).
  - Construct local AABB clipping before marching.
  - Returning `{ globalIndex, constructIndex, blockIndex, hitPosition, faceNormal, placePosition, distance, isGhost }` in `< 0.05 ms`.
  - **Ghost passthrough:** In Diff/Lint ghosted mode, skips ghosted blocks while recording the first ghost hit as fallback so clicking through translucent hulls selects internal changed/flagged blocks identically to before!
  - **Active construct filtering** for Edit tools (`place`, `box_fill`, `box_hollow`, `box_delete`).
  - **O(1) incremental updates** (`addBlock`, `removeBlock`, `updateBlock`) when `applyScenePatch()` runs!
- Coalesce `_handlePointerMove` in `viewport.js` via `requestAnimationFrame` and skip ghost updates if the hovered voxel coordinate did not change.
