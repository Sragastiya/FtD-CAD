# FtD CAD Tier 2 Interface Contract (Blueprint Diff Engine & Visual Comparison)

Extends `docs/tier1-contract.md` and `docs/tier15-contract.md` in a 100% backwards-compatible way.

## 1. Diff Semantics & Status Codes

Every block instance in a Diff Scene carries an integer status in `instances.diff_statuses`:
- `0` = `unchanged` (neutral slate `[0.36, 0.42, 0.50]`)
- `1` = `added` (present in Target B only, vivid green `[0.18, 0.85, 0.45]`)
- `2` = `removed` (present in Base A only, vivid red `[0.95, 0.28, 0.30]`)
- `3` = `modified` (same aligned coordinate in A and B, different GUID or different `BLR` rotation, vivid amber `[0.98, 0.72, 0.16]`)

## 2. Origin-Shift Alignment & Sub-Construct Matching

- **Main hull alignment (`align_origin: bool = True`):**
  - When enabled, detect integer translation `(ox, oy, oz)` shifting Base A coordinates into Target B's frame (`pos_a + offset == pos_b`) by voting across rare shared GUIDs (1..8 occurrences in both A and B), plus `(0, 0, 0)`, rounded centroid difference, and min-bounds difference.
  - Score top candidates (up to 12) by exact `(guid, pos_a + offset)` overlap count; choose the highest-scoring offset (ties prefer `(0, 0, 0)`, then smallest L1 norm).
  - Visual coordinates are placed in Target B's coordinate frame (so removed Base A blocks appear shifted by `+applied_offset` right alongside Target B's hull).
- **Sub-construct matching (`SCs`):**
  - Root construct `0` always matches root construct `0`.
  - Child constructs match hierarchically by:
    1. Same matched parent + matching `persistent_index > 0`, else
    2. Same matched parent + matching `item_guid` + closest adjusted `local_position` (within `<= 2.0m`), else
    3. Same matched parent + closest adjusted `local_position` (within `<= 0.5m`).
  - Within matched sub-constructs, blocks are compared in their own local `(x, y, z)` grid coordinates (sub-construct rotation differences are captured on the construct diff metadata).

## 3. Backend REST API

### `POST /api/diff`
Compare two blueprints by local path (must pass `is_allowed_blueprint_path`) or already-loaded `blueprint_id` (from `/api/blueprints/load` or `/api/blueprints/upload`):
```json
{
  "base_path": "/abs/path/v1.blueprint",
  "target_path": "/abs/path/v2.blueprint",
  "base_blueprint_id": null,
  "target_blueprint_id": null,
  "align_origin": true
}
```
Validation rules:
- Must provide exactly one of `base_path` or `base_blueprint_id` for Base A, and one of `target_path` or `target_blueprint_id` for Target B (otherwise `400`).
- Any `*_path` must pass the existing path allowlist (`403`), exist (`404`), and stay within `MAX_BLUEPRINT_BYTES` (`413`).
- Unknown `*_blueprint_id` returns `404`.

Response (`DiffSceneResponse`):
```json
{
  "diff_id": "sha1-prefix",
  "base": {
    "blueprint_id": "id_a",
    "name": "Ship v1",
    "source_path": "/abs/path/v1.blueprint",
    "game_version": "4.3.4.1"
  },
  "target": {
    "blueprint_id": "id_b",
    "name": "Ship v2",
    "source_path": "/abs/path/v2.blueprint",
    "game_version": "4.3.4.1"
  },
  "alignment": {
    "enabled": true,
    "applied_offset": [0, 0, 4],
    "match_count_unaligned": 12,
    "match_count_aligned": 1840
  },
  "summary": {
    "added_blocks": 120,
    "removed_blocks": 45,
    "modified_blocks": 18,
    "unchanged_blocks": 1840,
    "total_blocks_a": 1903,
    "total_blocks_b": 1978,
    "total_blocks_delta": 75,
    "calculated_cost_a": 120000.0,
    "calculated_cost_b": 135400.0,
    "calculated_cost_delta": 15400.0,
    "saved_cost_a": 120000.0,
    "saved_cost_b": 135400.0,
    "saved_cost_delta": 15400.0,
    "contained_cost_a": 1500.0,
    "contained_cost_b": 1800.0,
    "contained_cost_delta": 300.0,
    "weight_a": 420.5,
    "weight_b": 465.2,
    "weight_delta": 44.7,
    "volume_voxels_a": 3100,
    "volume_voxels_b": 3290,
    "volume_voxels_delta": 190,
    "center_of_mass_a": [0.0, 2.0, 20.0],
    "center_of_mass_b": [0.0, 2.1, 24.5],
    "center_of_mass_delta": [0.0, 0.1, 0.5],
    "center_of_mass_shift_m": 0.5099,
    "dimensions_a": [15.0, 12.0, 60.0],
    "dimensions_b": [15.0, 12.0, 64.0],
    "bounds_min": [-7.5, -4.5, -0.5],
    "bounds_max": [7.5, 7.5, 63.5],
    "category_deltas": [
      {
        "name": "Core_Structural",
        "label": "Structural",
        "count_a": 1200,
        "count_b": 1260,
        "count_delta": 60,
        "cost_delta": 3200.0,
        "weight_delta": 24.0
      }
    ],
    "material_deltas": [
      {
        "name": "Heavy Armour",
        "count_a": 100,
        "count_b": 140,
        "count_delta": 40,
        "cost_delta": 6400.0,
        "weight_delta": 32.0
      }
    ],
    "item_deltas": [
      {
        "guid": "...",
        "display_name": "Heavy armour beam (4m)",
        "category_label": "Structural",
        "count_a": 10,
        "count_b": 20,
        "count_delta": 10,
        "cost_delta": 1000.0,
        "weight_delta": 16.0
      }
    ],
    "construct_diffs": [
      {
        "diff_construct_index": 0,
        "parent_diff_construct_index": null,
        "status": "matched",
        "name_a": "Main Hull",
        "name_b": "Main Hull",
        "construct_index_a": 0,
        "construct_index_b": 0,
        "block_count_a": 936,
        "block_count_b": 980,
        "block_count_delta": 44,
        "added_blocks": 50,
        "removed_blocks": 6,
        "modified_blocks": 4,
        "unchanged_blocks": 926,
        "mount_shift": [0.0, 0.0, 0.0]
      }
    ]
  },
  "constructs": [
    {
      "index": 0,
      "parent_index": null,
      "name": "Main Hull",
      "diff_status": "matched",
      "block_count": 986
    }
  ],
  "instances": {
    "count": 2023,
    "centers": [...],
    "anchors": [...],
    "extents": [...],
    "quaternions": [...],
    "paint_colors": [...],
    "lod_colors": [...],
    "category_colors": [...],
    "armour_colors": [...],
    "diff_colors": [...],
    "diff_statuses": [0, 1, 2, 3],
    "mesh_palette": [null, "..."],
    "mesh_indices": [0, 1],
    "construct_indices": [0, 0],
    "block_indices": [0, 1]
  }
}
```
Note: `block_indices[i]` in `DiffSceneResponse.instances` equals the instance index `i` itself (0..count-1) so picking instance `i` fetches `GET /api/diff/{diff_id}/block/{i}`.

### `GET /api/diff/{diff_id}/block/{instance_index}`
Returns `DiffBlockDetailResponse`:
```json
{
  "diff_id": "sha1-prefix",
  "instance_index": 42,
  "status": "modified",
  "construct_name": "Main Hull",
  "aligned_position": [0, 2, 10],
  "change_reasons": ["material_or_block_changed", "rotation_changed"],
  "base_block": { "...BlockDetailResponse or null..." },
  "target_block": { "...BlockDetailResponse or null..." }
}
```

## 4. Frontend DOM Additions (`frontend/index.html` + `frontend/src/styles.css`)

Keep all Tier 1 & Tier 1.5 DOM IDs intact and add:
- **Mode switcher in `.topbar`:**
  - `#app-mode-inspect` (`<button type="button" class="mode-tab active">Inspect</button>`)
  - `#app-mode-diff` (`<button type="button" class="mode-tab">Compare (Diff)</button>`)
- **Diff setup & summary section in `.sidebar-left` (`#diff-panel`, starts `.hidden`, shown when in Diff mode while `#inspect-only-sections` or normal library picker stays available):**
  - `#diff-base-select`: `<select aria-label="Base blueprint A">` (populated from discovered library + any uploaded blueprints)
  - `#diff-target-select`: `<select aria-label="Target blueprint B">`
  - `#btn-diff-swap`: Button swapping A and B
  - `#diff-align-origin`: `<input type="checkbox" checked>` ("Auto-align origin")
  - `#btn-run-diff`: Primary button ("Compare A -> B")
  - `#diff-filter-bar`: Checkboxes to toggle visibility of each diff class in 3D/2D view:
    - `#diff-show-added` (`checked`)
    - `#diff-show-removed` (`checked`)
    - `#diff-show-modified` (`checked`)
    - `#diff-show-unchanged` (`checked`)
    - `#diff-ghost-unchanged` (`checked` — renders unchanged blocks translucent/ghosted so changes stand out clearly!)
  - `#diff-summary`: Container for delta stat cards (Added / Removed / Modified / Unchanged, Cost delta, Weight delta, CoM shift, Origin alignment badge)
  - `#diff-breakdown`: Container for Category / Material / Top Items / Constructs diff rows
- **Floating Diff Legend in `.viewport-pane`:**
  - `#diff-legend` (starts `.hidden`, visible in Diff mode): swatches for Added (`#2ed973`), Removed (`#f2474d`), Modified (`#fab829`), Unchanged (`#5c6b80`).
