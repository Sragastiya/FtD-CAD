# FtD CAD Block Picker Popup & Hotbar Contract (CAD UX Pass 2 — Part 1)

This document locks the backend palette extensions, 3D thumbnail renderer, 10-slot CAD hotbar persistence, `D12` v2 keybind migration, and DOM/CSS layout contract for the **Pop-Up Block Selection Menu** and **Configurable CAD Block Hotbar**.

---

## 1. Backend Palette API Extension (`GET /api/catalog/palette`)

Fully backward-compatible with `docs/tier4-contract.md` and `docs/tier5-contract.md`:

- **Query parameters:**
  - `q: str = ""` (substring search across display name, raw name, category label, material group, class name, and GUID)
  - `category: str = ""` (exact category key filter)
  - `material: str = ""` (case-insensitive material group filter)
  - `limit: int = 120` (clamped to `1..500`)
  - `offset: int = 0` (clamped to `>= 0`; paginates sorted matches)
  - `guids: str = ""` (optional comma-separated list of up to `64` exact block GUIDs; when provided, returns matching catalog items in requested order for hydrating pinned hotbar slots without scanning the whole catalog)
- **Response (`PaletteResponse`):**
  - `items: list[PaletteItem]` (existing shape unchanged)
  - `total_matched: int` (total matching items before `offset`/`limit` slicing)
  - `categories: list[{ name: str, label: str, count: int }]` (all catalog categories with item counts)
  - `materials: list[str]` (sorted distinct non-empty `material_group` labels across the catalog for picker filter pills)
  - `refit_materials: list[str]` (existing field unchanged)

---

## 2. 3D Block Thumbnail Renderer (`frontend/src/block_thumbnails.js`)

- Renders crisp `84×84` PNG data URLs for any `PaletteItem` on demand — zero background `requestAnimationFrame` loop (`0%` idle GPU).
- **Visual fidelity:**
  - Uses actual FtD `.obj` geometry fetched via `fetchMeshBatch` (reusing `api.js`'s shared `meshGeometryCache`) when `item.mesh_guid` is available.
  - Applies `item.lod_color` (with subtle material-aware sheen for Alloy/Metal/Heavy Armour/Glass) under balanced 3-point CAD studio lighting (hemisphere + key directional + rim fill) from a classic 3/4 isometric vantage (`+X/+Y/+Z` framing auto-fitted to mesh bounding box).
  - Overlays subtle `EdgesGeometry(geom, 28)` crease lines so slopes, wedges, triangles, beams, and inverted corners read cleanly at thumbnail size.
  - Falls back to a proportioned `BoxGeometry(sx, sy, sz)` with edge outlines when a block has no `.obj` mesh.
  - Falls back automatically to a pure 2D `<canvas>` shaded isometric cube/prism renderer if offscreen WebGL context creation fails.
- **Caching & Performance:**
  - Deduplicates rendered PNG data URLs by visual key (`mesh_guid|extents|lodColor|materialGroup`) inside an in-memory `Map` (capped at `2500` entries; cleared via `clearThumbnailCache()` on catalog rebuild).
  - Processes visible tile requests in batched micro-chunks (`10` thumbnails per animation frame) driven by `IntersectionObserver` in the Block Picker modal so browsing `2,065` blocks opens instantaneously.

---

## 3. Configurable 10-Slot CAD Hotbar (`frontend/src/hotbar.js`)

- **Persistence (`localStorage` key `ftd_cad_hotbar_v1`):**
  ```json
  {
    "version": 1,
    "activeSlot": 0,
    "slots": ["guid-1", "guid-2", null, "... (10 entries total)"]
  }
  ```
- **Slot Count:** `HOTBAR_SLOT_COUNT = 10` (slots `0..9`, default keys `1`..`9`, `0`).
- **Starter Defaults:** On first launch (when no saved hotbar exists), seeds slots `0..5` with canonical FtD structural blocks (Metal Block, Metal Beam 4m, Metal Slope, Alloy Block, Heavy Armour Block, Wood Block — gracefully matching available catalog items) and leaves slots `6..9` empty for user customization.
- **Operations:** `setSlot(index, item)`, `clearSlot(index)`, `swapSlots(fromIndex, toIndex)`, `setActiveSlot(index)`, `findSlotByGuid(guid)`, `registerItems(items)`, `clearItemCache()`, `clearAll()`, `seedDefaultSlots(catalogItems, { force })`.

---

## 4. Controls Schema v2 Migration (`frontend/src/controls.js`)

- Bumps `CONTROLS_SCHEMA_VERSION` from `1` to `2` (keeping `CONTROLS_STORAGE_KEY = "ftd_cad_controls_v1"`).
- Adds `"hotbar"` category (`"Block Picker & Hotbar"`) with `11` edit-scoped actions:
  - `edit.open_block_picker`: `KeyE` (secondary `KeyI`) in `ftd` and `classic` presets; `KeyI` in `cad` and `blender` presets (avoiding `KeyE` = `camera.fly_up` conflict).
  - `hotbar.slot_1` .. `hotbar.slot_9` -> `Digit1` .. `Digit9`; `hotbar.slot_10` -> `Digit0` across all 4 presets.
- Moves default CAD tool shortcuts (`tool.place` .. `tool.select`) from `Digit1`..`Digit8` to `Shift+Digit1`..`Shift+Digit8` (zero browser tab-switching conflicts on Windows, Linux, or macOS).
- **Automatic v1 -> v2 Migration:** When loading or importing a `version: 1` config, any `tool.*` action that still holds its unmodified v1 default (`Digit1`..`Digit8`) is migrated to `Shift+Digit1`..`Shift+Digit8` so returning users get zero keybind conflicts; user-customized v1 bindings and all sensitivity settings are preserved intact.

---

## 5. DOM & Responsive Layout Contract

- **Unified Bottom Dock (`.viewport-bottom-dock`):**
  - Replaces absolute-offset stacking of `#controls-hud` and `#slicer-bar` with a single flex-column container at the bottom of `.viewport-pane`, stacking:
    1. `#cad-hotbar` (visible only in Edit mode; centered 10-slot bar with keycap badges, 3D thumbnails, active highlight, drag-to-reorder, right-click clear, and `#btn-hotbar-open-picker` button; scrolls horizontally cleanly on `390px` mobile without overflowing the viewport).
    2. `#controls-hud` (shows live `Blocks` picker key and `1–0` hotbar hint in Edit mode).
    3. `#slicer-bar`.
- **Pop-Up Block Selection Modal (`#block-picker-modal`):**
  - Accessible dialog (`role="dialog"`, `aria-modal="true"`) with:
    - Category rail (`#block-picker-categories`) showing `All Blocks` + every catalog category with counts.
    - Search input (`#block-picker-search`), Material filter pills (`#block-picker-materials`), count badge (`#block-picker-count`), and close button (`#btn-block-picker-close`).
    - Lazy 3D-thumbnail tile grid (`#block-picker-grid`) with optional Load More (`#btn-block-picker-more`).
    - Hover/focus card + configured hotbar key (`1`–`9`/`0`, when search input is unfocused) pins directly to that slot; drag card onto hotbar dock slot pins it; double-click selects and closes; `Escape` closes from anywhere.
    - Bottom detail + hotbar assignment dock (`#block-picker-preview`, `#block-picker-hotbar`, `#btn-block-picker-use`).
- **Edit Sidebar Active Block Card (`#edit-active-block-card`, `#btn-open-block-picker`):**
  - Displays the active block's 3D thumbnail, name, material, AC, extents, and cost with a prominent **Browse Blocks** button; preserves `#edit-block-search`, `#edit-block-category`, and `#edit-block-list` inside a collapsible `<details>` ("Quick sidebar filter") for backward compatibility.
