# FtD CAD Persistent 3D Selection Box Contract (`D18`)

This document locks the frontend interaction model, 3D handle behavior, keyboard nudge rules, and right-hand panel DOM contract for **CAD UX Pass 3 Part 3 (`D18`)**.

---

## 1. Goals & Invariants

- Replace MS-Paint-style hold-and-drag brush strokes with a **persistent, directly manipulable 3D Selection Box** spawned exclusively by **`LMB` hold-and-drag** (`>= 5px`), keeping `RMB` hold free for camera orbit or future bindings.
- Short `LMB` click (`< 5px`) continues to perform instant single-block placement/deletion/paint/select.
- Default drag anchor follows the active tool: adjacent empty voxel (`placePosition`) on `place` / `box_fill` / `box_hollow`, and hit block (`hitPosition`) on `delete` / `paint` / `select` / `box_select` / `box_delete`.
- Releasing `LMB` commits **no mutation** and keeps the box visible until explicitly discarded (`Discard` button or `Esc`).

---

## 2. Direct 3D & Keyboard Manipulation

- **6 Construct-Aligned Face Handles (`+x/-x/+y/-y/+z/-z`):** Color-coded spheres (X coral-red, Y emerald, Z sky-blue) rendered outside each face center in the active construct's local frame (accounting for FtD->Three.js `S = diag(-1, 1, 1)` X-reflection). Dragging extends or shrinks that face in 1-meter integer steps, clamped so `min <= max` (minimum 1m thickness).
- **Center Whole-Box Move Handle:** Amber octahedron at the box center that translates both `min` and `max` together in integer construct-local steps without mutating blocks.
- **Arrow-Key Movement:**
  - `ArrowLeft` / `ArrowRight` / `ArrowUp` / `ArrowDown` nudge the whole selection box by **`1m`** normally or **`5m`** while holding **`Shift`**, using camera-relative cardinal snapping on the active construct's local grid (or slice-plane axes in `2D Ortho Slice`).
  - Vertical nudge (`+Y`/`-Y`) via `PageUp` / `PageDown` and `Alt + ArrowUp` / `Alt + ArrowDown` (`1m` plain, `5m` with `Shift`).
- **Capture-phase pointer priority:** Pointer Lock -> `D16` Light Gizmo/Bulb -> **`D18` Selection Box Face/Move Handles** -> `OrbitControls`/FPS -> `LMB` Box-Spawn Drag / Click.

---

## 3. Right-Hand Panel (`sidebar-right`) & Backend Op Wiring

- `#selection-box-panel` appears at the top of `aside.sidebar-right` whenever a 3D selection box is active in Edit mode (with a mobile `#btn-mobile-box-actions` chip under `<= 960px` to open the slide-over drawer).
- Displays live `W×H×L` (`#sel-box-dims`), voxel volume & intersecting block count (`#sel-box-summary`), and editable integer bounds (`#sel-box-min-x/y/z`, `#sel-box-max-x/y/z`).
- Actions invoke existing Tier 4 backend workspace endpoints with zero new backend routes:
  - **Fill Box** (`#btn-sel-box-fill`) -> `fill_box` (`hollow: false`)
  - **Hollow Box** (`#btn-sel-box-hollow`) -> `fill_box` (`hollow: true`)
  - **Delete Box** (`#btn-sel-box-delete`) -> `delete_region`
  - **Paint Box** (`#btn-sel-box-paint`) -> `paint_region` (`min_pos`/`max_pos`)
  - **Discard** (`#btn-sel-box-discard` / `Esc`) -> clears selection box
- The selection box stays active after Fill, Hollow, Delete, and Paint so multi-step edits (such as `Delete -> Fill -> Paint`) can chain cleanly on the same volume, and remains synced with left-sidebar Region Transform & Material Refit.
