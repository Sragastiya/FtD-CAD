# FtD CAD Tier 1 Interface Contract

Single source of truth for Tier 1 parallel implementation across backend (`backend/ftd_cad`), frontend logic (`frontend/src/*.js`), frontend shell/CSS (`frontend/index.html`, `frontend/src/styles.css`), and tests (`backend/tests`).

## 1. Coordinate System & Handedness

- **FtD native space (Unity left-handed):** `+X` = Right (Starboard), `+Y` = Up, `+Z` = Forward (Bow). All backend math, `BLP`, `centers`, `bounds_min`, `bounds_max`, `center_of_mass`, and `quaternions` stay strictly in native FtD coordinates.
- **Three.js viewport space (right-handed):** Convert at the renderer boundary via reflection `S = diag(-1, 1, 1)`:
  - Point/center conversion: `(x, y, z)_three = (-x, y, z)_ftd`.
  - Quaternion conversion for rotation `R_three = S * R_ftd * S`: given FtD quaternion `(qx, qy, qz, qw)`, the Three.js quaternion is `(qx, -qy, -qz, qw)` (which preserves `det(R_three) = +1` while flipping the handedness consistently).
  - Extents `(dx, dy, dz)` are positive lengths and remain `(dx, dy, dz)`.

## 2. Backend REST API (`http://127.0.0.1:8000`)

### `GET /api/health`
```json
{"status": "ok", "version": "0.1.0"}
```

### `GET /api/catalog/status` and `POST /api/catalog/rebuild`
```json
{
  "loaded": true,
  "item_count": 2065,
  "base_item_count": 1083,
  "dup_item_count": 982,
  "mesh_count": 1565,
  "game_dir": "/path/to/SteamLibrary/steamapps/common/From The Depths",
  "cache_path": "/path/to/FtD-CAD/data/catalog.json",
  "built_at": "2026-12-27T05:15:00Z"
}
```

### `GET /api/blueprints`
Lists `.blueprint` files discovered from configured blueprint directories.
```json
{
  "blueprint_dirs": ["~/From The Depths"],
  "files": [
    {
      "id": "stable-id",
      "name": "test",
      "path": "/abs/path/to/test.blueprint",
      "folder": "Constructables",
      "size_bytes": 12345,
      "modified_at": "2026-12-26T12:00:00Z"
    }
  ]
}
```

### `POST /api/blueprints/load` (JSON `{"path": "/abs/path/file.blueprint"}`)
### `POST /api/blueprints/upload` (`multipart/form-data`, field name `file`)
Both endpoints return `BlueprintSceneResponse`:
```json
{
  "blueprint_id": "sha1-prefix",
  "name": "test",
  "source_path": "/abs/path/to/test.blueprint",
  "game_version": "4.3.4.1",
  "summary": {
    "total_blocks": 2024,
    "saved_total_block_count": 2024,
    "calculated_block_cost": 227233.85,
    "contained_material_cost": 2896.5,
    "saved_material_cost": 227233.8,
    "cost_delta": 0.05,
    "total_weight": 512.4,
    "total_volume_voxels": 3450,
    "center_of_mass": [0.0, 2.3, 31.4],
    "bounds_min": [-7.5, -20.5, -0.5],
    "bounds_max": [7.5, 20.5, 66.5],
    "dimensions": [15.0, 41.0, 67.0],
    "unmapped_guid_count": 0,
    "unmapped_guids": [],
    "by_category": [
      {"name": "Core_Structural", "label": "Structural", "block_count": 1200, "cost": 15000.0, "weight": 300.0}
    ],
    "by_material": [
      {"name": "Metal", "block_count": 800, "cost": 10000.0, "weight": 200.0}
    ]
  },
  "palette": [[0.01, 0.0, 0.0, 0.0]],
  "constructs": [
    {
      "index": 0,
      "parent_index": null,
      "name": "Main Hull",
      "item_guid": null,
      "persistent_index": 0,
      "block_count": 936,
      "local_position": [0.0, 0.0, 0.0],
      "local_rotation": [0.0, 0.0, 0.0, 1.0]
    }
  ],
  "instances": {
    "count": 2024,
    "centers": [0.0, 0.0, 0.0],
    "extents": [1.0, 1.0, 4.0],
    "quaternions": [0.0, 0.0, 0.0, 1.0],
    "paint_colors": [0.5, 0.5, 0.5],
    "lod_colors": [0.18, 0.21, 0.21],
    "category_colors": [0.35, 0.55, 0.78],
    "construct_indices": [0],
    "block_indices": [0]
  }
}
```
Note on `instances` arrays:
- `centers`, `extents`, `paint_colors`, `lod_colors`, `category_colors` each have length `3 * count`.
- `quaternions` has length `4 * count` (`[qx, qy, qz, qw]`).
- `construct_indices` and `block_indices` each have length `count`.

### `GET /api/blueprints/{blueprint_id}/block/{construct_index}/{block_index}`
Returns `BlockDetailResponse`:
```json
{
  "construct_index": 0,
  "construct_name": "Main Hull",
  "block_index": 42,
  "block_id": 1191,
  "guid": "9af822b3-80d9-46bd-9ce0-e6e5c2e61da4",
  "display_name": "Metal Beam (4m)",
  "raw_name": "Metal beam (4m)",
  "category": "Core_Structural",
  "category_label": "Structural",
  "material_group": "Metal",
  "local_position": [-5, 3, 6],
  "world_center": [-5.0, 3.0, 7.5],
  "rotation_index": 14,
  "color_index": 0,
  "size_neg": [0, 0, 0],
  "size_pos": [0, 0, 3],
  "voxel_count": 4,
  "cost": 20.0,
  "weight": 1.6,
  "health": 1680.0,
  "armour_class": 40.0,
  "flags": {
    "water_tight": true,
    "structural_component": true,
    "explosion_on_death": 0,
    "flammability": 0.0,
    "armour_for_heat_and_hesh": false
  },
  "attach_directions": {
    "up": true,
    "down": true,
    "left": true,
    "right": true,
    "forwards": true,
    "back": true
  },
  "mapped": true
}
```

## 3. Frontend DOM Contract (`frontend/index.html` + `frontend/src/styles.css`)

`frontend/index.html` loads `<script type="module" src="/src/main.js"></script>` and provides this exact 3-pane CAD shell and element IDs:

- **Top bar (`<header class="topbar">`)**:
  - `#app-title`: Title text ("FtD CAD")
  - `#active-blueprint-name`: Active blueprint name badge
  - `#catalog-badge`: Catalog count/status pill
  - `#btn-rebuild-catalog`: Button to trigger catalog rebuild
  - `#color-mode-select`: `<select>` with options `paint`, `lod`, `category`
  - `#toggle-com`: `<input type="checkbox">` (show Center of Mass marker)
  - `#toggle-grid`: `<input type="checkbox" checked>` (show reference grid)
  - `#btn-reset-camera`: Button to reset/frame camera
- **Left sidebar (`<aside class="sidebar sidebar-left">`)**:
  - `#drop-zone`: Drag-and-drop area for `.blueprint` files + button/label triggering `#file-input`
  - `#file-input`: `<input type="file" accept=".blueprint,.json" hidden>`
  - `#blueprint-search`: `<input type="search">` to filter local blueprint list
  - `#blueprint-list`: `<div>` container for clickable `.bp-item` rows
  - `#construct-tree`: `<div>` container for sub-construct visibility toggles (`.construct-row`)
  - `#stats-summary`: `<div>` container for key metrics grid (`.stat-card`)
  - `#category-breakdown`: `<div>` container for category/material breakdown rows (`.breakdown-row`)
- **Center viewport (`<main class="viewport-pane">`)**:
  - `#viewport-canvas-wrap`: Full-size relative container where Three.js mounts its `<canvas>`
  - `#viewport-overlay-empty`: Centered prompt shown before any blueprint is loaded (hidden via `.hidden` class once loaded)
  - `#slicer-bar`: Bottom floating/docked control bar inside `.viewport-pane`:
    - `#slice-enabled`: `<input type="checkbox">` (enable slicing)
    - `#slice-axis-select`: `<select>` with options `y` (Y / Deck), `x` (X / Width), `z` (Z / Length)
    - `#slice-mode-select`: `<select>` with options `clip` (3D Clip Below/Up To), `layer` (1m Single Layer), `ortho2d` (2D Orthographic Slice)
    - `#slice-slider`: `<input type="range" min="-50" max="50" step="1" value="0">`
    - `#slice-value`: `<span>` displaying current coordinate (e.g. `Y = 0 m`)
    - `#btn-slice-prev` / `#btn-slice-next`: Step `-1` / `+1` meter buttons
- **Right inspector (`<aside class="sidebar sidebar-right">`)**:
  - `#inspector-empty`: Placeholder text ("Click any block in 3D or 2D slice view to inspect.")
  - `#inspector-content`: Container (starts `.hidden`) populated with inspected block metadata, stats, flags, and attachment face indicator grid
- **Bottom status bar (`<footer id="status-bar" class="status-bar">`)**:
  - `#status-text`: Status / loading / error text
  - `#status-metrics`: Render count & camera mode text
