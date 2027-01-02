# FtD CAD

FtD CAD is a local blueprint inspector and viewer for *From The Depths*. Tier 1 indexes your local game installation into a fast block catalog, parses `.blueprint` files (including recursive sub-constructs like turrets), renders colored multi-voxel 3D blocks and 2D X/Y/Z cross-section slices, and lets you click any block to inspect its ID, GUID, stats, flags, and attachment faces.

Tier 1.5 adds Mesh View for real FtD `.obj` slopes, wedges, and transitions, with box fallback for unavailable meshes; Voxel Box View remains available. The Armor Class color mode displays an armor heatmap. Tier 2 adds blueprint diffing and visual comparison. Tier 3 adds voxel connectivity analysis and vulnerability linting. Tier 4 adds structural CAD editing and safe blueprint export, while preserving untouched blueprint data and protecting existing saves.

## Prerequisites

- Python 3.11 or newer (`uv` or standard `python3 -m venv`)
- Node.js and npm
- A local Steam installation of *From The Depths* (auto-discovered via Steam `libraryfolders.vdf`, or set via `FTD_GAME_DIR`)

## First-time setup

Open a terminal in the cloned repository root.

### 1. Backend (Python with uv, recommended)

```bash
uv venv .venv
uv pip install --python .venv/bin/python -e "backend[dev]"
```

### 1 (Alternative). Backend with standard python3 + pip

```bash
python3 -m venv .venv
# bash/zsh: source .venv/bin/activate
# fish:     source .venv/bin/activate.fish
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e "backend[dev]"
```

### 2. Frontend (Three.js + Vite)

```bash
cd frontend
npm install
npm run build
cd ..
```

## Startup and usage

Launch the local server with one command (no shell activation required when calling `.venv/bin/python` directly):

```bash
.venv/bin/python -m ftd_cad
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) in your browser.

- Pick any discovered blueprint from the left sidebar, or drag and drop a `.blueprint` file into the drop zone.
- Choose **Mesh View** for real FtD `.obj` slopes, wedges, and transitions with box fallback, or **Voxel Box** for box geometry. Toggle **Paint / LOD / Category / Armor Class** color modes; Armor Class shows a color heatmap. **Center of mass**, **Grid**, and individual sub-construct visibility are also available.
- Use the bottom **Slicer** bar to switch between **3D Clip**, **1m Single Layer**, and **2D Orthographic Slice** along X, Y, or Z.
- Click any block in 3D or 2D slice view to inspect its stats and attachment faces on the right.

### Tier 2: Blueprint Diff & Visual Comparison

- Switch from **Inspect** to **Compare (Diff)**, then choose Base (A) and Target (B) from the blueprint selectors and run the comparison. **Auto-align origin** is enabled by default to align builds that use different blueprint origins.
- Use the **Added**, **Removed**, **Modified**, and **Unchanged** filters to control which changes appear in the 3D view and 2D slice. **Ghost unchanged hull** makes unchanged blocks translucent so edits stand out.
- Inspect the diff in the 3D viewport or with the existing slicer in 2D Orthographic Slice mode. Click a changed block to view its Before (A) and After (B) details side by side in the block inspector.

### Tier 3: Voxel Connectivity & Vulnerability Linter

- Switch to **Lint** to audit a blueprint with toggleable armor targets and rule groups. Cardinal armor profiles identify exposed, thin, and no-air-gap protection; the surrounding hull/barbette option projects armor at saved rest orientation.
- Volatility checks report explosive storage near AI cores or engines. Structural analysis uses iterative Tarjan articulation detection for chokepoints and finds floating hull components; decorative blocks are excluded.
- Select **Frame in 3D** or **Auto-Slice (2D)** as the finding click behavior. The inspector also offers **Focus 3D** and **Slice to layer** actions.
- REST endpoints: `POST /api/lint` runs an audit by `path` or `blueprint_id`; `GET /api/lint/{lint_id}/block/{instance_index}` returns block details, findings, and its armor profile.

### Tier 4: Structural CAD Editor & Safe Export

- Open a working copy of a library or uploaded blueprint, or start a blank craft. Edit the Main Hull and Sub-Constructs independently with placement, deletion, box fill, painting, and rotation controls in the 3D viewport and 2D slices.
- Blueprint serialization preserves opaque `BlockData` payloads through block-index changes. Palette search, X/Y/Z symmetry, bulk material refit, and undo/redo support structural edits; material refit matches the same structural shape across materials.
- Preview edits with a live Diff against the original and run the vulnerability Linter before export. Download a `.blueprint` in the browser or save a copy in a configured blueprint directory. Save Copy rejects unsafe paths and never overwrites an existing file.
- REST endpoints: `GET /api/catalog/palette` searches the block palette. `POST /api/editor/open`, `POST /api/editor/{id}/ops`, `/place-prefab`, `/optimize-beams`, `/symmetry/audit`, `/symmetry/sync`, `/undo`, `/redo`, `/diff`, and `/lint` manage a workspace; `POST /api/blueprints/{id}/optimize-beams` and `/symmetry/audit` preview optimizations and symmetry on loaded blueprints; `POST /api/prefabs/inspect` (with optional `include_preview=true`), `POST /api/prefabs/upload`, and `POST /api/prefabs/create` manage prefabs/subobjects; `GET /api/editor/{id}/export` downloads a workspace; `POST /api/editor/{id}/save-copy` creates a safe copy.

### Tier 5: AI Agent & MCP Interface

- **Compact Responses:** Pass `include_instances=false` on blueprint load/upload, `/api/diff`, `/api/lint`, `/api/editor/{id}/diff`, and `/api/editor/{id}/lint` to omit large per-instance rendering arrays while keeping full summaries, construct lists, findings, and bounds.
- **Spatial Queries:** `GET /api/blueprints/{blueprint_id}/region` queries bounded 3D voxel boxes (with category, material, role, and construct filters); `GET /api/blueprints/{blueprint_id}/slice` returns compact 2D cross-section ASCII grids with optional `diff_id` or `lint_id` overlays.
- **Headless Pillow PNG Renderer (Real `.obj` Mesh Mode + 2D Slices):** `GET /api/blueprints/{blueprint_id}/render/slice.png` renders labeled 2D cross-section PNGs (lower-slab + cut-plane mesh cross-sections by default via `render_mode="auto"`, plus optional `min_x..max_z` cropping); `GET /api/blueprints/{blueprint_id}/render/views.png` renders multi-view orthographic + shaded isometric (`4view`, `top`, `bottom`, `side`, `left`, `front`, `back`, `iso`, `iso_all`, with 4 `iso_corner` angles and optional `min_x..max_z` close-up region crops) PNGs using real rotated `.obj` meshes with crease edges by default (`render_mode="auto"` -> `"mesh"`, falling back to `"voxel"` when `.obj` files are absent) across `paint`, `armour`, `category`, `diff`, and `lint` overlays without requiring a browser or WebGL.
- **Mesh Geometry Inspector, Deterministic `BLR` Solver & Seam Lint (`D19`):** `GET /api/catalog/block/{guid}/geometry?rotation_index=0` inspects `.obj`-derived cardinal face coverages, per-voxel outer coverages, and sloped normals; `POST /api/catalog/block/find-rotation` deterministically solves across all 24 `BLR` matrices (with automatic chiral mirror-twin lookup); and the Linter's `"geometry"` rule group (`enable_geometry_rules=true`) flags reversed exterior slopes (`SLOPE_REVERSED_EXTERIOR` Warning with suggested `BLR`) and exterior slope seam mismatches (`SLOPE_SEAM_MISMATCH` Info) while excluding enclosed internal HESH/HEAT air-gap spall liners.
- **Local MCP Server (`ftd-cad-mcp`):** Runs over newline-delimited JSON-RPC 2.0 stdio directly in-process with the same path allowlists (`403`), `64 MB` file caps, and non-overwriting Save Copy (`409`) safeguards. Launch with:

```bash
# Linux / macOS
.venv/bin/ftd-cad-mcp
# or: .venv/bin/python -m ftd_cad.mcp_server

# Windows
.venv\Scripts\ftd-cad-mcp.exe
# or: .venv\Scripts\python.exe -m ftd_cad.mcp_server
```

Exposes 22 typed MCP tools covering blueprint and prefab/subobject discovery (`list_blueprints`, `list_prefabs`), loading (`load_blueprint` by `path` or `prefab_id`), catalog palette search, mesh geometry inspection (`inspect_block_geometry`) and deterministic `BLR` rotation solving (`find_block_rotation`), 3D region and 2D ASCII slice queries, blueprint diffing and vulnerability/seam linting, headless `.obj`-mesh PNG slice/multi-view renders (returned as native MCP `image/png` + text metadata), prefab/subobject extraction and placement (`create_prefab`, `place_prefab`), beam consolidation (`optimize_beams`), bilateral symmetry auditing and atomic mirror sync (`audit_symmetry`, `mirror_sync`), and Tier 4 workspace editing, undo/redo, and safe export. See `docs/tier5-contract.md` and `docs/tier55-mesh-render-blr-contract.md` for full schemas and safety caps.

### Configurable CAD Controls & Camera Navigation

- Click **Controls** (or press `?`) to switch presets (**FtD-Inspired** default, **CAD / Studio**, **Blender-Style**, **Classic Orbit**), tune fly/orbit/pan/zoom/FPS sensitivities, rebind keyboard (`event.code`) and mouse click/drag actions with conflict detection, or export/import control profiles as JSON (persisted locally in `localStorage` under `ftd_cad_controls_v1`).
- **Hybrid Orbit + Fly & FPS Mouse-Look:** Fly with `WASD` + `Space`/`C` (`Shift` fast, `Alt` slow) while preserving `0%` idle GPU usage, or toggle **FPS Look** from the topbar (or `L`) to rotate the camera in place on drag.
- **Continuous Hold-and-Drag Editing & Quick Actions:** In Edit mode, hold-and-drag with the primary tool (`LMB` in FtD-Inspired, CAD/Studio, and Blender-Style) to place blocks continuously along the active surface/slice plane or sweep-delete/paint multiple blocks in a single undoable delta batch. Short `RMB Click` quick-deletes and short `MMB Click` quick-eyedroppers regardless of the active tool. A collapsible live HUD hint bar above the slicer shows your active bindings.

### Optional environment variables

- `FTD_GAME_DIR`: Override the *From The Depths* install directory.
- `FTD_BLUEPRINT_DIRS`: Override blueprint discovery directories (colon-separated on Linux).
- `FTD_EXTRA_MOD_DIRS`: Add custom or Workshop mod directories (colon-separated on Linux). The app also discovers `<blueprint_dir>/Mods` folders alongside `Core_*` game mods.
- `FTD_CATALOG_CACHE`: Override the generated catalog cache path (default: `data/catalog.json`).

### Frontend development mode (hot reload)

Run the backend in one terminal (`.venv/bin/python -m ftd_cad`), and in a second terminal run:

```bash
cd frontend
npm run dev
```

Open the Vite URL printed in the terminal (default `http://127.0.0.1:5173`); `/api/*` requests proxy automatically to `http://127.0.0.1:8000`.

## Shutdown

Press `Ctrl+C` in the terminal running the server.

## Running tests

```bash
.venv/bin/pytest -v backend/tests
```

The suite includes synthetic Tier 3 linter and API security coverage in `backend/tests/test_tier3_linter.py`, Tier 4 editor, serialization, and safe-export coverage in `backend/tests/test_tier4_editor.py`, Tier 5 spatial query, headless PNG renderer, REST API, and MCP stdio server coverage in `backend/tests/test_tier5_*.py`, alongside earlier tier contracts and real game-data verification.
