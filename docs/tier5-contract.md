# FtD CAD Tier 5 Contract: AI Agent & MCP Interface

This document locks the backend API, spatial query, headless Pillow PNG renderer, and local MCP server contract for **Tier 5 (AI Agent & MCP Interface)** on branch `untested/tier5-ai-mcp`.

---

## 1. Backward Compatibility & Security Invariants

- All existing Tier 1, Tier 1.5, Tier 2, Tier 3, Tier 4, Performance Pass (Phase 1 + Phase 2), and D12 Controls endpoints, response schemas, and defaults remain 100% backward-compatible.
- `include_instances` defaults to `True` on all endpoints so existing WebGL frontend clients behave identically.
- All file-access and export security invariants remain strictly enforced across both REST and MCP tools:
  - Path-containment allowlists (`403`) inside configured `blueprint_dirs`.
  - `64 MB` file/upload size caps (`413`).
  - Atomic non-overwriting `save-copy` (`409 Conflict` if destination already exists).
  - Never mutate the user's *From The Depths* game install or real saved `.blueprint` files.
- All numeric inputs are finite-validated; spatial query boxes, slice grids, and PNG render dimensions are strictly bounded to prevent OOM/DoS attacks.

---

## 2. Compact `include_instances=false` Mode (`api.py`)

Extend `include_instances: bool = True` to:
- `POST /api/blueprints/upload?include_instances=true|false` (query param, default `True`).
- `POST /api/diff` (`DiffRequest.include_instances: bool = True`).
- `POST /api/editor/{workspace_id}/diff` (`EditorDiffRequest.include_instances: bool = True`).
- `POST /api/lint` (`LintRequest.include_instances: bool = True`).
- `POST /api/editor/{workspace_id}/lint` (`EditorLintRequest.include_instances: bool = True`).

When `include_instances=False`:
- The full `LoadedBlueprint`, `LoadedDiff`, or `LoadedLint` is still computed and cached in `AppState` (so follow-up block detail, region, slice, and PNG render calls work immediately using the returned `blueprint_id` / `diff_id` / `lint_id`!).
- The HTTP response strips heavy per-instance arrays while keeping the exact schema valid:
  - `strip_diff_instances(scene)`: sets `instances` to empty `InstancesPayload` + `diff_colors: []`, `diff_statuses: []`.
  - `strip_lint_instances(scene)`: sets `instances` to empty `InstancesPayload` + `lint_severities: []`, `lint_colors: []`.

---

## 3. Bounded 3D Region & 2D Cross-Section Queries (`backend/ftd_cad/spatial.py`)

### 3.1 Safety Caps
- `MAX_REGION_SPAN = 200` (max `max_c - min_c + 1` per axis).
- `MAX_REGION_VOLUME = 125_000` (max `dx * dy * dz`).
- `MAX_REGION_RETURNED_BLOCKS = 2000` (default `limit = 500`, clamped `1..2000`).
- `MAX_SLICE_GRID_DIM = 256` (max width or height in meters of a 2D slice grid; if auto-bounds exceed `256`, reject with `ValueError` asking caller to specify a crop window `min_u..max_u, min_v..max_v`).

### 3.2 `query_region(...) -> dict[str, Any]`
Exact signature:
```python
def query_region(
    loaded: LoadedBlueprint,
    *,
    min_pos: tuple[int, int, int],
    max_pos: tuple[int, int, int],
    construct_index: int | None = None,
    space: str = "world",  # "world" | "local"
    category: str = "",
    material: str = "",
    role: str = "",
    include_decorations: bool = True,
    limit: int = 500,
) -> dict[str, Any]
```
Behavior:
- Normalizes `lo = (min(min_x, max_x), ...)` and `hi = (max(min_x, max_x), ...)`.
- Validates `space in ("world", "local")` (`space="local"` requires a valid `construct_index`, otherwise raises `ValueError`).
- Validates `construct_index` (if provided) is in `0 .. len(loaded.construct_blocks) - 1`, else raises `IndexError`.
- Validates span `<= MAX_REGION_SPAN` per axis and volume `<= MAX_REGION_VOLUME`, else raises `ValueError`.
- A block matches the region iff any of its occupied integer voxels (via `block_local_voxels` in `"local"` space, or `block_world_voxels` in `"world"` space) falls within `lo <= v <= hi` (inclusive) AND passes optional case-insensitive `category`, `material`, `role`, and `include_decorations` filters.
- Deterministic sort order: `(construct_index, world_y, world_z, world_x, block_index)`.
- Returns:
```json
{
  "blueprint_id": "abc123def456",
  "name": "My Craft",
  "space": "world",
  "construct_index": null,
  "bounds": {"min": [-5, 0, -5], "max": [5, 4, 5]},
  "total_matched": 42,
  "returned_count": 42,
  "truncated": false,
  "summary": {
    "total_cost": 210.0,
    "total_weight": 168.0,
    "total_volume_voxels": 42,
    "by_material": [{"name": "Metal", "block_count": 30, "cost": 150.0, "weight": 120.0}],
    "by_category": [{"name": "Core_Structural", "label": "Structural", "block_count": 30, "cost": 150.0, "weight": 120.0}]
  },
  "blocks": [
    {
      "construct_index": 0,
      "construct_name": "Main Hull",
      "block_index": 0,
      "guid": "...",
      "display_name": "Metal Block",
      "category": "Core_Structural",
      "material_group": "Metal",
      "local_position": [0, 0, 0],
      "world_center": [0.0, 0.0, 0.0],
      "rotation_index": 0,
      "color_index": 0,
      "extents": [1.0, 1.0, 1.0],
      "armour_class": 40.0,
      "health": 1680.0,
      "cost": 5.0,
      "roles": ["armor"],
      "has_block_data": false
    }
  ]
}
```

### 3.3 `query_slice(...) -> dict[str, Any]`
Exact signature:
```python
def query_slice(
    loaded: LoadedBlueprint,
    *,
    axis: str = "y",  # "x" | "y" | "z"
    coord: int = 0,
    construct_index: int | None = None,
    min_u: int | None = None,
    max_u: int | None = None,
    min_v: int | None = None,
    max_v: int | None = None,
    legend_mode: str = "material",  # "material" | "armour" | "category" | "role" | "diff" | "lint"
    loaded_diff: LoadedDiff | None = None,
    loaded_lint: LoadedLint | None = None,
    include_decorations: bool = False,
) -> dict[str, Any]
```
2D plane orientation (matching native FtD axes and Tier 1 2D ortho views):
- `axis == "y"` (Deck / Top-Down plan at `Y = coord`): `u = X` (Port `-X` left -> Starboard `+X` right), `v = Z` (Bow `+Z` top row -> Stern `-Z` bottom row).
- `axis == "x"` (Side elevation at `X = coord`): `u = Z` (Stern `-Z` left -> Bow `+Z` right), `v = Y` (Top `+Y` top row -> Bottom `-Y` bottom row).
- `axis == "z"` (Front / Bow cross-section at `Z = coord`): `u = X` (Port `-X` left -> Starboard `+X` right), `v = Y` (Top `+Y` top row -> Bottom `-Y` bottom row).
- Rows are ordered from `max_v` down to `min_v` so visual reading matches Top-Up / Bow-Up orientation!
- Symbol priority when multiple blocks share a cell: non-decoration over decoration; in `lint` mode higher severity wins (`X` Critical > `!` Warning > `i` Info > `.`/`o` Healthy); in `diff` mode changed wins (`+` Added / `-` Removed / `~` Modified > `=` Unchanged); in `role` mode `@` Heart > `!` Volatile > `W` Weapon > `E` Engine > `#` Armor > `o` Other.
- Returns:
```json
{
  "blueprint_id": "abc123def456",
  "name": "My Craft",
  "axis": "y",
  "coord": 0,
  "construct_index": null,
  "legend_mode": "material",
  "u_axis": "x",
  "v_axis": "z",
  "u_range": [-4, 4],
  "v_range": [-10, 10],
  "width": 9,
  "height": 21,
  "occupied_cells": 65,
  "legend": {".": "Air / Empty", "M": "Metal", "H": "Heavy Armour"},
  "rows": [
    {"v": 10, "line": "....M...."}
  ],
  "ascii_grid": "....M....\n...",
  "counts": {"Metal": 50, "Heavy Armour": 15}
}
```

### 3.4 REST Endpoints (`api.py`)
- `GET /api/blueprints/{blueprint_id}/region`
- `GET /api/blueprints/{blueprint_id}/slice`
  - Accepts optional `diff_id` / `lint_id` query params (404 if referenced `diff_id`/`lint_id` is not cached).
- `GET /api/blueprints/{blueprint_id}/block/{construct_index}/{block_index}?include_block_data_tlv=false`
  - Extended `BlockDetailResponse` adds `has_block_data: bool = False`, `block_data_bytes: int = 0`, `string_data: list[str] = []`, and `block_data_tlv: dict | None = None` (populated when `include_block_data_tlv=true` and binary `BlockData` is present; bounded `ftd_tlv_v1` responses include `section_count` and `truncated`). Works for both cached blueprints and active workspace revisions.

---

## 4. Headless Pillow PNG Renderer (`backend/ftd_cad/renderer.py`)

### 4.1 Safety Caps & Defaults
- `MIN_IMAGE_DIM = 128`, `MAX_IMAGE_DIM = 2048`.
- `DEFAULT_SLICE_WIDTH = 960`, `DEFAULT_SLICE_HEIGHT = 720`.
- `DEFAULT_VIEWS_WIDTH = 1280`, `DEFAULT_VIEWS_HEIGHT = 960`.
- `VALID_OVERLAYS = ("paint", "armour", "category", "diff", "lint")`.
- `VALID_VIEW_MODES = ("4view", "top", "side", "front", "iso")`.
- If `overlay == "diff"` without `loaded_diff`, or `overlay == "lint"` without `loaded_lint`, raise `ValueError`.

### 4.2 Public Functions
```python
def render_slice_png(
    loaded: LoadedBlueprint,
    *,
    axis: str = "y",
    coord: int = 0,
    overlay: str = "paint",
    loaded_diff: LoadedDiff | None = None,
    loaded_lint: LoadedLint | None = None,
    construct_index: int | None = None,
    width: int = 960,
    height: int = 720,
    show_grid: bool = True,
    show_legend: bool = True,
    include_decorations: bool = True,
) -> bytes
```
```python
def render_views_png(
    loaded: LoadedBlueprint,
    *,
    views: str = "4view",  # "4view" | "top" | "side" | "front" | "iso"
    overlay: str = "paint",
    loaded_diff: LoadedDiff | None = None,
    loaded_lint: LoadedLint | None = None,
    construct_index: int | None = None,
    width: int = 1280,
    height: int = 960,
    show_legend: bool = True,
    include_decorations: bool = True,
) -> bytes
```

### 4.3 Rendering Details
- Dark CAD theme background (`#0d1117`), crisp header bar (craft name, view/slice axis & coordinate, overlay mode, block count), axis orientation indicators (`+Z Bow`, `+X Starboard`, `+Y Up`), coordinate ruler ticks, and optional color swatch legend bar (matching Tier 1.5 AC bands, Tier 2 Diff colors, Tier 3 Lint severities).
- **2D Slice:** Exact voxel cell grid aligned to `query_slice` orientation (`Y`: X right / Z up; `X`: Z right / Y up; `Z`: X right / Y up), with subtle 1m cell borders when cell size `>= 4px`, Center-of-Mass crosshair indicator when CoM lies near the slice, and high-visibility outline markers for Critical/Warning lint findings or Added/Removed/Modified diff cells.
- **Orthographic Top / Side / Front Projections:** Z-buffered orthographic depth projection (`Top` looks from `+Y` down with `+Z` up & `+X` right; `Side` looks from `+X` Starboard with `+Z` right & `+Y` up; `Front` looks from `+Z` Bow toward `-Z` Stern with `-X Port` right, `+X Stbd` left, and `+Y Up`, matching Three.js `_alignOrthoCamera("z")` and labeled on-canvas so vision models never misread port vs starboard). Skips `occluded_flags[i] == 1` buried blocks for fast megaship rendering. In `diff`/`lint` overlays, ghosts unchanged/healthy blocks at dimmed contrast so changed/flagged internal blocks stand out cleanly on top. When `construct_index` is supplied in `diff` mode, it filters using the diff construct mapping (`construct_diffs` target/base construct indices).
- **Shaded 3D Isometric Projection (`iso` / bottom-right quadrant of `4view`):** Orthographic isometric projection (`3/4` Bow-Starboard-Above vantage matching Three.js `frameScene`) with painter's-algorithm / depth-sorted visible surface cubes drawing shaded Top (`1.0x`), Right (`0.82x`), and Left (`0.65x`) diamond faces (automatically downsampling voxel step cleanly on ultra-large >100m megaships so render time stays `< 1.5s` even on 136k-block hulls!).
- Returns valid PNG bytes (`b"\x89PNG\r\n\x1a\n..."`).

### 4.4 REST Endpoints (`api.py`)
- `GET /api/blueprints/{blueprint_id}/render/slice.png` -> `Response(media_type="image/png")`
- `GET /api/blueprints/{blueprint_id}/render/views.png` -> `Response(media_type="image/png")`

---

## 5. Local MCP Server (`backend/ftd_cad/mcp_server.py`)

### 5.1 Architecture & Transport
- Pure Python stdlib JSON-RPC 2.0 over newline-delimited stdio (`sys.stdin` -> `sys.stdout`, diagnostic logs strictly to `sys.stderr` so stdout is never polluted!).
- Entrypoints:
  - `python -m ftd_cad.mcp_server`
  - Console script `ftd-cad-mcp` registered in `backend/pyproject.toml`.
- Runs directly against an in-process `AppState(Settings.from_env())` (zero HTTP server startup dependency, sharing the exact same catalog, path containment allowlists, `64 MB` cap, `409` non-overwriting Save Copy, and `BlueprintWorkspace` engine!).
- Supports MCP protocol methods:
  - `initialize` (echoes supported protocol version `"2024-11-05"` / `"2025-03-26"`, returns server info `{"name": "ftd-cad-mcp", "version": __version__}`, `capabilities: {"tools": {"listChanged": false}, "resources": {"subscribe": false, "listChanged": false}}`, and a concise `instructions` string covering coordinates, recommended workflow, `move_region` / `BlockData` / TLV / `save_copy` invariants, and pointer to `ftd-cad://guide/agent`).
  - `notifications/initialized` (no response)
  - `ping` -> `{}`
  - `tools/list` -> full JSON Schema definitions for all tools
  - `tools/call` -> dispatches tool, returns `{"content": [...], "isError": bool}` (returning structured JSON text + native `{"type": "image", "data": "<b64>", "mimeType": "image/png"}` blocks for PNG render tools!).
  - `resources/list` -> returns the on-demand MCP resource catalog (`[{"uri": "ftd-cad://guide/agent", "name": "FtD CAD Agent Guide", "description": "...", "mimeType": "text/markdown"}]`).
  - `resources/read` -> validates `params.uri` is a non-empty string (else JSON-RPC `-32602`), returns `{"contents": [{"uri": "ftd-cad://guide/agent", "mimeType": "text/markdown", "text": "..."}]}` for `ftd-cad://guide/agent`, or JSON-RPC `-32002` (`Resource not found: <uri>`) for any unknown URI.

### 5.2 On-Demand MCP Resources
- `ftd-cad://guide/agent` (`text/markdown`) — full agent guide covering:
  1. Coordinate system, sub-construct local space, `query_slice` `u/v` orientation, and `render_views_png` Front/ISO orientation note.
  2. End-to-end inspection -> workspace edit -> diff/lint -> non-overwriting `save_copy` workflow.
  3. Exact JSON examples, defaults, and caps for all 10 `apply_cad_ops` operations (`editor._SUPPORTED_OPS`).
  4. Verified `BLR` `0..23` rotation basis vectors matching `backend/ftd_cad/rotations.py`.
  5. Construct `subsystems`, `has_block_data`, `inspect_block(include_block_data_tlv=true)` (`ftd_tlv_v1` / `raw_hex_fallback`), and the `AdvCannonAmmoIntake` local-coordinate caveat.
  6. Undo/redo, atomic collision aborts, spatial/render bounds, and `400`/`403`/`404`/`409`/`413`/`-32002` error semantics.

### 5.3 Typed MCP Tool Catalog (14 Tools)
1. `list_blueprints` — list discovered `.blueprint` files in configured `blueprint_dirs` (optional `query` substring filter, `limit`).
2. `load_blueprint` — load a blueprint by `path`, returning compact `include_instances=false` summary, bounds, constructs (with catalog-derived `subsystems`), and `blueprint_id`.
3. `search_catalog_palette` — search block GUIDs, materials, armor classes, extents, and refit materials (`q`, `category`, `material`, `limit`).
4. `query_region` — bounded 3D spatial box query on a loaded `blueprint_id` (or `workspace_id`), including `has_block_data` per returned block.
5. `query_slice` — compact 2D cross-section ASCII grid + legend on a loaded `blueprint_id` (or `workspace_id`), with optional `diff_id`/`lint_id`.
6. `inspect_block` — inspect one block by `construct_index` + `block_index` on a loaded `blueprint_id` (or `workspace_id`), returning catalog metadata, `string_data`, `has_block_data`, `block_data_bytes`, and optional lossless `block_data_tlv` (`include_block_data_tlv: bool = false`).
7. `diff_blueprints` — compact `include_instances=false` diff between two blueprints (`base_path`/`base_blueprint_id`, `target_path`/`target_blueprint_id`, `align_origin`).
8. `lint_blueprint` — compact `include_instances=false` vulnerability lint (`path`/`blueprint_id`, all `LintOptions` toggles).
9. `render_slice_png` — headless Pillow labeled 2D slice PNG (`blueprint_id` or `workspace_id`, `axis`, `coord`, `overlay`, `diff_id`, `lint_id`, `width`, `height`) -> returns MCP `image/png` + text metadata.
10. `render_views_png` — headless Pillow 4-view or single-view (`4view|top|side|front|iso`) PNG -> returns MCP `image/png` + text metadata.
11. `open_workspace` — open an editable Tier 4 workspace from `path`, `blueprint_id`, or `blank=true`, returning compact workspace summary (`include_instances=false`).
12. `apply_cad_ops` — apply one op (`op`) or sequential batch (`ops`, capped at `50` ops per call) on `workspace_id`, returning compact revision/dirty/summary + per-op results. Supports all 10 ops (`place_blocks`, `delete_blocks`, `delete_region`, `fill_box`, `refit_material`, `paint_region`, `copy_paste_region`, `move_region`, `mirror_region`, `rename`); use `move_region` (not `copy_paste_region` + `delete_region`) to relocate blocks across overlapping regions.
13. `undo_redo_workspace` — run `action: "undo" | "redo"` on `workspace_id` (optional `steps` `1..20`).
14. `export_blueprint` — safe non-overwriting copy save (`save_copy` to `filename` + optional `target_dir` strictly inside `blueprint_dirs`, refusing overwrite with clear error) OR live `diff_workspace` / `lint_workspace` pre-export check (`mode: "save_copy" | "diff" | "lint"`).
