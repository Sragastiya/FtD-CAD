# FtD CAD Tier 1.5 Interface Contract (Real `.obj` Meshes, Armor Heatmap & Mod Support)

Extends `docs/tier1-contract.md` in a 100% backwards-compatible way. All Tier 1 fields and endpoints remain intact.

## 1. `.obj` Mesh Geometry & Handedness (Verified Against Local Steam Install)

- `From_The_Depths_Data/StreamingAssets/Mods/Core_*/Meshes/*.mesh` maps `ComponentId.Guid` -> `FilenameOrUrl` (resolved recursively inside `<ModDir>/Assets/**/*.obj`, with cross-mod basename fallback) plus `XImportScaleFactor`, `YImportScaleFactor`, `ZImportScaleFactor`.
- **Origin:** FtD `.obj` vertices are authored relative to the block's integer anchor `BLP[i]` (for example, `WedgeBack4m.obj` spans `Z = [-0.5, 3.5]`), NOT centered at `LocalCenter`.
- **Handedness:** FtD `.obj` assets are right-handed (verified via `wood_1m_offset_slope_left.obj` having front tip at `X = +0.5` and `right` at `X = -0.5`). Unity negates `X` on import (`x_ftd = -x_obj`), and our Three.js boundary negates `X` back (`x_three = -x_ftd = +x_obj`). Therefore:
  - Keep `.obj` vertex coordinates `(x * sx, y * sy, z * sz)` directly in Three.js local space!
  - If `sx * sy * sz < 0` (negative mirror scale factor in `.mesh`), flip triangle winding `(i0, i1, i2) -> (i0, i2, i1)` and recompute/negate normals so front-face culling stays outward-facing.
  - Place each block's `.obj` instance at `(-anchor_x, anchor_y, anchor_z)` with quaternion `(qx, -qy, -qz, qw)` and scale `(1, 1, 1)`.
- **Fallback:** Any block whose `mesh_guid` is `null` or whose `.obj` cannot be resolved renders as its Tier 1 `SizeInfo` bounding box centered at `(-center_x, center_y, center_z)` scaled by `(dx * 0.985, dy * 0.985, dz * 0.985)`.

## 2. User Mod Directory Support

- `Settings` adds `extra_mod_dirs: tuple[Path, ...]` populated from:
  1. `FTD_EXTRA_MOD_DIRS` env var (OS path-separated, if set), PLUS
  2. Auto-discovered `<blueprint_dir>/Mods` folders (if they exist), PLUS
  3. Non-`Core_*` mod subfolders directly inside `StreamingAssets/Mods` (excluding `ExampleMod` and `UI`).
- Each mod directory containing `Items/`, `ItemDup/`, or `Meshes/` (or `.item`/`.itemduplicateandmodify`/`.mesh` files) is indexed with deduplication by `os.path.realpath`. Core items load first; user mods may add new GUIDs or override existing GUIDs.
- `GET /api/catalog/status` and `POST /api/catalog/rebuild` add two backwards-compatible fields:
  ```json
  {
    "loaded": true,
    "item_count": 2065,
    "base_item_count": 1083,
    "dup_item_count": 982,
    "mesh_count": 1565,
    "resolved_mesh_count": 1562,
    "mod_count": 30,
    "extra_mod_item_count": 0,
    "game_dir": "...",
    "cache_path": "...",
    "built_at": "..."
  }
  ```
- Bump `CATALOG_SCHEMA_VERSION` in `catalog.py` (from `1` to `2`) so stale Tier 1 caches automatically rebuild with mesh & mod metadata.

## 3. New Backend Mesh Geometry Endpoints

### `GET /api/meshes/{mesh_guid}`
Returns triangulated, scaled, Three.js-ready mesh geometry for a single `mesh_guid` (`404` if unknown or `.obj` file unavailable):
```json
{
  "mesh_guid": "47e229d2-773e-42f4-b125-348970ffec3c",
  "name": "Wedge Back 4m",
  "positions": [0.5, -0.5, -0.5],
  "normals": [0.0, 0.0, -1.0],
  "indices": [0, 1, 2],
  "vertex_count": 26,
  "triangle_count": 18
}
```
Note: `positions` and `normals` are flat `3 * vertex_count` float arrays (rounded to 4 decimal places to keep payload compact); `indices` is a flat `3 * triangle_count` int array. Compute flat/face normals cleanly when `.obj` omits `vn` or has per-face split normals (splitting shared vertices cleanly when face normals differ so sharp edges on wedges and slopes shade crisply like CAD geometry!).

### `POST /api/meshes/batch`
Request body:
```json
{"guids": ["47e229d2-773e-42f4-b125-348970ffec3c", "..."]}
```
Cap batch size (e.g., max 512 GUIDs per request -> `400` if exceeded). Response:
```json
{
  "meshes": {
    "47e229d2-773e-42f4-b125-348970ffec3c": {
      "mesh_guid": "47e229d2-773e-42f4-b125-348970ffec3c",
      "name": "Wedge Back 4m",
      "positions": [...],
      "normals": [...],
      "indices": [...],
      "vertex_count": 26,
      "triangle_count": 18
    }
  },
  "missing": []
}
```

## 4. Extended `BlueprintSceneResponse.instances` Fields

Keep all Tier 1 fields intact, and add:
- `anchors`: `3 * count` floats (`[ax0, ay0, az0, ...]`) — world-space block anchor `BLP[i]` in native FtD coordinates (transformed by parent `SCs`, without `LocalCenter` offset).
- `armour_colors`: `3 * count` floats (`[r0, g0, b0, ...]`, sRGB `0..1`) — continuous Armor Class heatmap:
  - `AC <= 0`: dark slate `[0.28, 0.32, 0.38]`
  - `AC 1..8` (Wood / Glass / Light): warm tan `[0.76, 0.58, 0.36]`
  - `AC 9..24` (Stone / Rubber / Internal): muted amber `[0.84, 0.72, 0.34]`
  - `AC 25..36` (Alloy / Light Armor): cool cyan-silver `[0.44, 0.78, 0.86]`
  - `AC 37..48` (Metal / Appliqué): steel blue `[0.28, 0.54, 0.88]`
  - `AC 49..60` (Heavy Armour): vivid crimson-magenta `[0.86, 0.26, 0.44]`
  - `AC > 60`: bright violet `[0.70, 0.30, 0.96]`
- `mesh_palette`: `list[str | null]` — index `0` is always `null` (box fallback); indices `1..M` are unique resolved `mesh_guid` strings used by this blueprint.
- `mesh_indices`: `count` ints — index into `mesh_palette` for each block instance (`0` if unmapped or no resolved `.obj` mesh).

Also add `mesh_guid: str | None` to `BlockDetailResponse`.

## 5. Frontend DOM Additions (`frontend/index.html` + `frontend/src/styles.css`)

Keep every Tier 1 DOM ID intact and add:
- In `.topbar-actions`:
  - `#render-mode-select`: `<select aria-label="Render mode">` with options:
    - `mesh` ("Mesh View", default selected)
    - `box` ("Voxel Box View")
- In `#color-mode-select`:
  - Add option `<option value="armour">Armor Class</option>` alongside `paint`, `lod`, `category`.
- In `#viewport-pane` (optional subtle legend pill shown only when `colorMode === "armour"`):
  - `#armour-legend` (starts `.hidden`): compact bottom-left/top-right legend bar showing AC color bands (`<=8 Wood`, `9-24 Stone`, `25-36 Alloy`, `37-48 Metal`, `49-60 HA`, `>60`).
