# FtD CAD

FtD CAD is a local blueprint inspector and viewer for *From The Depths*. Tier 1 indexes your local game installation into a fast block catalog, parses `.blueprint` files (including recursive sub-constructs like turrets), renders colored multi-voxel 3D blocks and 2D X/Y/Z cross-section slices, and lets you click any block to inspect its ID, GUID, stats, flags, and attachment faces.

Tier 1.5 adds Mesh View for real FtD `.obj` slopes, wedges, and transitions, with box fallback for unavailable meshes; Voxel Box View remains available. The Armor Class color mode displays an armor heatmap. Tier 2 adds blueprint diffing and visual comparison. Tier 3 adds voxel connectivity analysis and vulnerability linting. Tier 4 remains the roadmap tier for structural CAD editing and safe blueprint export.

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

The suite includes synthetic Tier 3 linter and API security coverage in `backend/tests/test_tier3_linter.py`, alongside earlier tier contracts and real game-data verification.
