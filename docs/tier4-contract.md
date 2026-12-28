# FtD CAD Tier 4 Contract: Structural CAD Editor & Safe Export

This document locks the shared backend/frontend contract for **Tier 4 (Structural CAD Editor & Safe Export)** of **FtD CAD**, extending Tiers 1, 1.5, 2, and 3, and keeping the Python mutation engine cleanly UI-agnostic for **Tier 5 (AI Agent & MCP Interface)**.

---

## 1. Catalog Schema v5 (`backend/ftd_cad/catalog.py`) & Rotation Mirror Helpers (`rotations.py`)

### 1.1 `rotations.py`
- `mirror_blr(blr: int, world_axis: str, local_mirror_axis: str = "x") -> int`
  - Returns the exact `BLR` index (`0..23`) of `M_world @ blr_matrix(blr) @ M_local` where `M_x = diag(-1, 1, 1)`, `M_y = diag(1, -1, 1)`, `M_z = diag(1, 1, -1)`.
- `rotate_blr_90(blr: int, axis: str, steps: int = 1) -> int`
  - Rotates `blr` by `steps * 90` degrees around world `"x"`, `"y"`, or `"z"` and returns the exact `BLR` index (`0..23`).

### 1.2 `catalog.py` (Schema v5)
- Bump `CATALOG_SCHEMA_VERSION = 5`.
- `CatalogItem` adds:
  - `mirror_lateral_guid: str | None = None` — extracted from `MirrorLaterialFlipReplacementReference` (note FtD's JSON spelling `Laterial`) on both base `.item` and `ItemDup` files (inherited from parent if absent on `ItemDup`).
  - `mirror_vertical_guid: str | None = None` — extracted from `MirrorVerticalFlipReplacementReference` (inherited from parent if absent on `ItemDup`).
  - `shape_key: str | None = None` — for `Core_Structural` items with a `mesh_guid`, `f"{mesh_guid}:{size_neg[0]},{size_neg[1]},{size_neg[2]}:{size_pos[0]},{size_pos[1]},{size_pos[2]}"`.
- `Catalog` adds:
  - `find_refit_target(source_guid: str, target_material: str) -> CatalogItem | None`: looks up `(source.shape_key, target_material.lower())`, excluding non-canonical targets (`Morph wood block`, `Light Block`, `Wood Block Variant`).
  - `refit_materials() -> list[str]`: sorted canonical structural materials available for bulk refit (`Alloy`, `Glass`, `Heavy Armour`, `Lead`, `Metal`, `Rubber`, `Stone`, `Wood`).
  - `list_palette_items(*, query: str = "", category: str = "", material: str = "", limit: int = 120) -> list[dict[str, Any]]`: returns compact searchable block entries (`guid`, `display_name`, `category`, `category_label`, `material_group`, `cost`, `weight`, `health`, `armour_class`, `size_neg`, `size_pos`, `extents`, `mesh_guid`, `lod_color`, `mirror_lateral_guid`, `mirror_vertical_guid`, `roles`).

### 1.3 `blueprint.py`
- `LoadedBlueprint` adds `raw_data: dict[str, Any] | None = None` storing a deep copy of the raw parsed `.blueprint` JSON dict so both disk-loaded and uploaded blueprints can be opened losslessly in Tier 4 workspaces.
- `LoadedBlueprint` provides lazy cached `get_block_data_map(construct_index)` and `get_block_string_data_map(construct_index)` helpers without inflating `ConstructBlockList` memory.
- Construct summary dicts in both `blueprint.py` (`scene["constructs"]`) and `BlueprintWorkspace` (`_get_constructs_summary_locked`) include a compact catalog-derived `"subsystems"` dict (`{"counts": {bucket: count}, "top_components": [{"display_name", "class_name", "count"}]}` up to top 12 non-structural, non-decoration components).

---

## 2. Lossless Blueprint Serializer (`backend/ftd_cad/serializer.py`)

Verified across `687 / 687` real `BlockData` streams in FtD saves:
- Each Base64 `BlockData` string decodes to a packed sequence of records:
  - `bytes[0:3]`: 24-bit unsigned little-endian `block_index` (`idx = b[0] | (b[1] << 8) | (b[2] << 16)`)
  - `bytes[3:7]`: 32-bit unsigned little-endian `len_a`
  - `bytes[7:9]`: 16-bit unsigned little-endian `len_b`
  - `bytes[9 : 9 + len_a + len_b]`: opaque raw payload bytes

Exact public functions in `serializer.py`:
- `decode_block_data_records(b64_str: str | None) -> dict[int, bytes]`
  - Decodes `BlockData` into `{block_index: raw_body_bytes}` where `raw_body_bytes = bytes[3 : 9 + len_a + len_b]` (preserving `len_a`, `len_b`, and payload bit-for-bit!). If `b64_str` is empty/None, returns `{}`. Raises `ValueError` on corrupted framing.
- `encode_block_data_records(records: dict[int, bytes]) -> str`
  - Encodes `{block_index: raw_body_bytes}` sorted by ascending `block_index` back into Base64, writing each 3-byte little-endian `block_index` header followed verbatim by `raw_body_bytes`. Returns `""` if empty.
- `parse_block_data_tlv(body: bytes) -> dict[str, Any]`
  - Pure, read-only lossless TLV inspector for one `BlockData` record body (`bytes[3 : 9 + len_a + len_b]`). Validates header lengths, 7-byte directory alignment (`tag_id: uint24 LE`, `reserved: uint16 LE`, `pb_offset: uint16 LE`), monotonic offsets starting at `0`, and exact `<HB` TLV field consumption per section. Returns `format: "ftd_tlv_v1"` with neutral decoded previews (`int32_le`/`float32_le` for 4B, `int64_le`/`float64_le` for 8B, `vec3_i32`/`vec3_f32` for 12B, finite floats only, plus `ascii_preview` capped at 120 chars when a >=3-char printable substring exists), or `format: "raw_hex_fallback"` (first 1024 bytes hex + `truncated` + `note`) on unknown/corrupt framing without ever raising.
- `decode_block_states(raw_state: str | None, count: int) -> list[str]`
  - Decodes either FtD RLE `"=0,154"` or per-block string `"000..."` into a length-`count` list of single-char state codes (default `"0"`).
- `encode_block_states(states: list[str]) -> str`
  - Encodes all-zero states as `f"=0,{len(states)}"` (or `""` if empty); otherwise joins characters verbatim.
- `make_blank_blueprint_raw(name: str = "New Blueprint") -> dict[str, Any]`
  - Returns a minimal valid FtD `.blueprint` JSON root dict with a 32-color default `COL` palette, empty `ItemDictionary`, and empty root `Blueprint`.
- `get_construct_node(raw: dict[str, Any], construct_index: int) -> dict[str, Any]`
  - Pre-order DFS lookup matching `blueprint.py`'s exact construct indexing (`0` = root `raw["Blueprint"]`, then recursive `SCs`). Raises `IndexError` if out of range.
- `apply_construct_mutations_to_raw(raw: dict[str, Any], construct_index: int, *, catalog: Catalog, new_blocks: list[dict[str, Any]], old_to_new_index: dict[int, int]) -> dict[str, Any]`
  - Updates `ItemDictionary` (allocating fresh integer IDs for newly introduced GUIDs without altering existing IDs), rewrites `BlockIds`, `BLP`, `BLR`, `BCI`, remaps `BlockData` records via `old_to_new_index` (dropping deleted indices, keeping surviving payload bytes bit-for-bit identical!), remaps `BlockState` and `BlockStringDataIds`/`BlockStringData` if present, and recalculates `BlockCount`, `AliveCount`, `MaxCords`, `MinCords`, `TotalBlockCount`, `SavedTotalBlockCount`, and `SavedMaterialCost` cleanly.
  - Preserves all untouched fields (`COL`, `CSI`, `VehicleData`, `SerialisedInfo`, `CarriedShells`, `AuthorDetails`, `SaveNotes`, `DesignFrame`, `SCs`, etc.) verbatim.
- `serialize_blueprint_json(raw: dict[str, Any]) -> bytes`
  - Serializes `raw` to clean UTF-8 JSON bytes ready for download or safe copy export.

---

## 3. Command-Driven CAD Workspace Engine (`backend/ftd_cad/editor.py`)

Exact public types & methods:
- `MAX_UNDO_DEPTH = 50`
- `MAX_OPS_BLOCKS_PER_CALL = 20000` (safety cap on single `fill_box` / `hollow_box` / `copy_paste` batch)
- `@dataclass(slots=True) class MirrorConfig`:
  - `enabled: bool = False`
  - `axis: str = "x"` (`"x" | "y" | "z"`)
  - `plane: float = 0.0` (integer or `.5` half-integer mirror plane in construct-local coordinates, e.g. `0.0` mirrors `x -> -x`, `0.5` mirrors `x -> 1 - x`)
- `compute_mirrored_placement(catalog: Catalog, guid: str, position: tuple[int, int, int], rotation_index: int, mirror: MirrorConfig) -> tuple[str, tuple[int, int, int], int]`:
  - Empirically verified against all 24 real structural `.obj` shapes and all 636 `MirrorVerticalFlipReplacementReference` items: every FtD bilateral structural mesh is symmetric across **local X**, and every chiral replacement mesh reflects across **local X** (`M_x`). Therefore all three world mirror axes use `local_mirror_axis="x"`:
    - X-mirror (`axis == "x"`): `new_guid = item.mirror_lateral_guid or guid`; `new_blr = mirror_blr(rotation_index, "x", "x")`.
    - Y-mirror (`axis == "y"`): `new_guid = item.mirror_vertical_guid or item.mirror_lateral_guid or guid`; `new_blr = mirror_blr(rotation_index, "y", "x")`.
    - Z-mirror (`axis == "z"`): `new_guid = item.mirror_lateral_guid or guid`; `new_blr = mirror_blr(rotation_index, "z", "x")`.
  - Computes exact mirrored anchor position from reflected oriented `local_center` so multi-voxel blocks land on the exact reflected voxel set!
- `class BlueprintWorkspace`:
  - Fields: `workspace_id: str`, `name: str`, `source_path: str | None`, `catalog: Catalog`, `original_raw: dict[str, Any]`, `original_loaded: LoadedBlueprint`, `current_raw: dict[str, Any]`, `current_loaded: LoadedBlueprint`, `undo_stack: list[tuple[str, dict[str, Any]]]`, `redo_stack: list[tuple[str, dict[str, Any]]]`, `revision: int`.
  - Thread-safe via `threading.Lock`.
  - Supports editing **any construct (`construct_index >= 0`)** — both Main Hull (`0`) and any Sub-Construct (`SCs`).
  - Methods:
    - `apply_operation(op: dict[str, Any]) -> dict[str, Any]` supporting `op["type"]` in:
      - `"place_blocks"`: `{construct_index, blocks: [{guid, position: [x,y,z], rotation_index, color_index}], overwrite: bool, mirror: MirrorConfig | None}` — checks multi-voxel `SizeInfo` collisions against construct occupancy (if `overwrite=True`, removes colliding blocks first; if `overwrite=False`, skips/reports collisions without corrupting occupancy!). Automatically mirrors each placed block when `mirror.enabled` is true (skipping self-overlap on the mirror plane).
      - `"delete_blocks"`: `{construct_index, block_indices: list[int], mirror: MirrorConfig | None}` — deletes specified block indices (and their mirrored counterparts if `mirror.enabled` is true).
      - `"delete_region"`: `{construct_index, min_pos: [x,y,z], max_pos: [x,y,z], mirror: MirrorConfig | None}` — deletes all blocks whose anchor or occupied voxels intersect `[min_pos..max_pos]`.
      - `"fill_box"`: `{construct_index, min_pos: [x,y,z], max_pos: [x,y,z], guid, rotation_index, color_index, overwrite: bool, hollow: bool, mirror: MirrorConfig | None}` — fills solid box or 1m outer shell (stepping by block extents or 1m grid with collision guard, capped at `MAX_OPS_BLOCKS_PER_CALL`).
      - `"refit_material"`: `{construct_index, from_material: str, to_material: str, min_pos: [x,y,z] | None, max_pos: [x,y,z] | None}` — swaps every matching block via `catalog.find_refit_target(guid, to_material)` (preserving exact `BLP`, `BLR`, `BCI`, and `BlockData`!), returning `changed_count` and `skipped_count`.
      - `"paint_region"`: `{construct_index, color_index: int, block_indices: list[int] | None, min_pos: [x,y,z] | None, max_pos: [x,y,z] | None, mirror: MirrorConfig | None}` — updates `BCI` on targeted blocks.
      - `"copy_paste_region"`: `{construct_index, min_pos: [x,y,z], max_pos: [x,y,z], offset: [dx,dy,dz], overwrite: bool}` — duplicates blocks inside `[min_pos..max_pos]` shifted by `offset` (preserving relative `BLR`, `BCI`, and `BlockData`!). Reports `copied_with_block_data` and includes an optional `warning` when `> 0`.
      - `"move_region"`: `{construct_index, min_pos: [x,y,z], max_pos: [x,y,z], offset: [dx,dy,dz], overwrite: bool = false, include_decorations: bool = true}` — atomically relocates matching blocks in place via `_UndoDelta.mutated`, supporting overlapping source/destination regions (including empty cutouts) and preserving `orig_index`, `BlockData`, `BlockStringData`, `BP1`/`BP2`, and `BlockState`. Validates all destinations before mutating (`overwrite=False` aborts atomically with `ValueError` on external collision); reports `moved_with_block_data` and includes an optional `warning` when `> 0`.
      - `"mirror_region"`: `{construct_index, min_pos: [x,y,z], max_pos: [x,y,z], axis: "x"|"y"|"z", plane: float, overwrite: bool}` — mirrors all blocks inside `[min_pos..max_pos]` across `plane`.
      - `"rename"`: `{name: str}` — updates workspace export name.
    - `undo() -> dict[str, Any]` / `redo() -> dict[str, Any]`
    - `to_response(*, include_instances: bool = True, last_op: dict[str, Any] | None = None) -> dict[str, Any]`
    - `diff_against_original(*, align_origin: bool = False) -> LoadedDiff`
    - `lint_current(options: LintOptions | None = None) -> LoadedLint`
    - `export_bytes() -> bytes`

---

## 4. REST API Endpoints (`backend/ftd_cad/api.py`)

- `MAX_CACHED_WORKSPACES = 8` LRU cache in `AppState`, invalidated on `/api/catalog/rebuild` (fenced by `_catalog_generation`).
- `GET /api/catalog/palette?q=&category=&material=&limit=120` -> `{items: list[PaletteItem], categories: list[{name, label}], refit_materials: list[str]}`
- `POST /api/editor/open` (`{path, blueprint_id, blank: bool = False, name: str | None = None, include_instances: bool = True}`) -> `EditorWorkspaceResponse`
  - Exactly one of `path`, `blueprint_id`, or `blank=True` must be provided (`400` otherwise). Enforces `403`/`404`/`413`/`400` via `_load_blueprint_from_path`.
- `POST /api/editor/{workspace_id}/ops` (`{op: dict, include_instances: bool = True}`) -> `EditorWorkspaceResponse`
- `POST /api/editor/{workspace_id}/undo` (`{include_instances: bool = True}`) -> `EditorWorkspaceResponse`
- `POST /api/editor/{workspace_id}/redo` (`{include_instances: bool = True}`) -> `EditorWorkspaceResponse`
- `POST /api/editor/{workspace_id}/diff` (`{align_origin: bool = False}`) -> `DiffSceneResponse` (cached in `AppState._diffs` so block inspection works immediately!)
- `POST /api/editor/{workspace_id}/lint` (accepts `LintRequest` rule toggles without requiring `path`/`blueprint_id`) -> `LintSceneResponse` (cached in `AppState._lints` so block inspection works immediately!)
- `GET /api/editor/{workspace_id}/export` -> streams UTF-8 `.blueprint` JSON with `Content-Disposition: attachment; filename="<sanitized_name>.blueprint"` and `Content-Type: application/json`.
- `POST /api/editor/{workspace_id}/save-copy` (`{filename: str, target_dir: str | None = None}`) -> `{saved_path: str, size_bytes: int, name: str}`
  - **Strict safety invariants:**
    - Sanitizes `filename` (rejects path separators `/`, `\`, `..`, NUL bytes -> `400`; ensures `.blueprint` suffix).
    - Resolves `target_dir` (defaults to the first existing writable configured `blueprint_dirs` directory, or validates supplied `target_dir` is strictly inside `settings.blueprint_dirs` via `os.path.realpath` + `os.path.commonpath` -> `403` otherwise).
    - **NEVER overwrites an existing file:** uses atomic exclusive creation (`os.open(..., os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)`) and returns **`409 Conflict`** if the destination already exists!

`EditorWorkspaceResponse`:
```json
{
  "workspace_id": "w_abc123",
  "name": "My Craft",
  "source_path": "/path/to/craft.blueprint",
  "revision": 3,
  "dirty": true,
  "can_undo": true,
  "can_redo": false,
  "undo_depth": 3,
  "redo_depth": 0,
  "last_op": {"type": "place_blocks", "label": "Placed 2 blocks", "placed": 2, "deleted": 0, "changed": 0, "skipped": 0},
  "scene": { ...BlueprintSceneResponse (with instances omitted/empty if include_instances=false)... }
}
```

---

## 5. Frontend DOM & UX Contract (`frontend/`)

### Topbar & Mode Tabs
- `#app-mode-edit` (`button.mode-tab`, text `"Edit (CAD)"`) alongside `#app-mode-inspect`, `#app-mode-diff`, `#app-mode-lint`.

### Left Sidebar Edit Panel (`#edit-panel.edit-panel.hidden`)
1. **Workspace & Target Construct:**
   - `#edit-source-select` (library + uploaded blueprints)
   - `#btn-edit-open` (`"Open Copy"`) and `#btn-edit-blank` (`"New Blank"`)
   - `#edit-construct-select` (select active construct: Main Hull or any Sub-Construct!)
   - `#edit-status-pill` (shows revision / dirty badge, e.g. `"Clean"` / `"3 edits"`)
   - `#btn-edit-undo` (`"Undo"`) and `#btn-edit-redo` (`"Redo"`)
2. **CAD Tool Mode:**
   - `#edit-tool-select` (`<option value="select">Select / Inspect</option>`, `<option value="place" selected>Place Block</option>`, `<option value="delete">Delete Block</option>`, `<option value="eyedropper">Eyedropper</option>`, `<option value="box_fill">Box Fill (2-click)</option>`, `<option value="box_hollow">Box Hollow (2-click)</option>`, `<option value="box_delete">Box Delete (2-click)</option>`, `<option value="paint">Paint Block</option>`)
   - `#edit-overwrite` (checkbox, unchecked): `"Overwrite colliding"`
   - `#edit-rotation-label` + `#btn-rot-yaw-ccw`, `#btn-rot-yaw-cw`, `#btn-rot-pitch`, `#btn-rot-roll` (plus keyboard `R`/`Shift+R`/`Q`/`E`/`T`, `Ctrl+Z`/`Ctrl+Y`)
   - `#edit-color-select` (paint palette index `0..31` with color preview)
3. **Block Palette Picker:**
   - `#edit-block-search` (search input)
   - `#edit-block-category` (category filter select)
   - `#edit-block-list` (compact clickable palette list showing selected block name, material, AC, size)
4. **Symmetry Mirror Plane:**
   - `#edit-mirror-enabled` (checkbox, unchecked): `"Mirror symmetry"`
   - `#edit-mirror-axis` (`x`, `y`, `z`)
   - `#edit-mirror-plane` (number input, step `0.5`, default `0`)
5. **Bulk Material Refit:**
   - `#edit-refit-from` (material select)
   - `#edit-refit-to` (material select)
   - `#edit-refit-use-box` (checkbox, unchecked): `"Selected box only"`
   - `#btn-edit-refit` (`"Refit Material"`)
6. **Verify & Safe Export:**
   - `#btn-edit-preview-diff` (`"Diff vs Original"`) — computes live workspace diff and opens it directly in Compare (Diff) mode!
   - `#btn-edit-preview-lint` (`"Lint Edits"`) — computes live workspace lint and opens it directly in Lint mode!
   - `#edit-export-filename` (text input for copy filename, e.g. `MyCraft_edited.blueprint`)
   - `#btn-edit-download` (`"Download .blueprint"`)
   - `#btn-edit-save-copy` (`"Save Copy to Blueprints"`)

### Viewport Interactive Editing (`viewport.js`)
- Face-normal raycast snapping for `place` / `box_*` tools (returns clicked block's construct-local voxel + integer face normal so clicking a block's top face snaps the ghost preview right on top of it; in 2D slice / empty space snaps to the active slice plane or `Y=0` grid!).
- Translucent cyan ghost preview box (plus mirrored ghost preview box when mirror symmetry is enabled!), translucent symmetry mirror plane gizmo, and 2-corner wireframe selection box gizmo — ALL cleanly disposed on clear/mode switch/dispose!
- Strict `textContent` rendering (zero `innerHTML`) and responsive layout across desktop and `390px` viewports.
