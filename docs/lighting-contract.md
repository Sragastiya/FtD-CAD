# FtD CAD Viewport Lighting & Movable Lamp Contract (`D16`)

This document locks the frontend lighting architecture, `localStorage` persistence schema, Three.js `0.172` attenuation/gizmo invariants, and DOM contract for **CAD UX Pass 3 Part 1 (`D16`)**.

---

## 1. Goals & Invariants

- Improve default 3D viewport legibility for Three.js `0.172` physical Lambert (`diffuse / π`) shading without clipping Diff, Lint, or Armor Class overlays under `THREE.NoToneMapping`.
- Provide a toggleable, movable Blender-style light source that is **off (not spawned) by default** on every fresh page load, even when its settings are persisted in `localStorage`.
- Support all three lighting modes (`point`, `sun`, `headlamp`) with shadowless `0%` idle GPU rendering, safe `textContent` DOM updates, and `390px` mobile responsive clearance.

---

## 2. Base Scene Lighting Rig (`frontend/src/lighting.js`)

| Light | Color | Base Intensity (`sceneBrightness = 1.0`) | Position |
| --- | --- | --- | --- |
| `HemisphereLight` | Sky `#f8fafc`, Ground `#7b8da6` | `1.85` | `(0, 100, 0)` |
| Key `DirectionalLight` | `#ffffff` | `1.55` | `(120, 180, 140)` |
| Fill `DirectionalLight` | `#c7dcff` | `0.95` | `(-130, -90, -110)` |

- **Scene Brightness multiplier (`sceneBrightness`):** `0.40` to `2.00` (slider step `0.05`, direct keyboard numeric input step `0.01`, default `1.00`), scaling all three base light intensities proportionally.
- **Backdrop presets (`backdrop`):**
  - `dark`: `#0d1117` (default)
  - `slate`: `#1b2432`
  - `bright`: `#2d3a4b`

---

## 3. Persistence Schema (`localStorage`: `ftd_cad_lighting_v1`)

```json
{
  "version": 1,
  "sceneBrightness": 1.0,
  "backdrop": "dark",
  "lamp": {
    "mode": "point",
    "intensity": 2.4,
    "range": 90,
    "color": "#fff7e8",
    "showGizmo": true
  }
}
```

- `lamp.enabled` is **never persisted** and is strictly forced to `false` on `load()`.
- All numeric inputs are validated with finite-number clamping (`sceneBrightness` `0.4–2.0`, `intensity` `0.2–6.0`, `range` `10–400` m); colors match `/^#[0-9a-f]{6}$/i`.

---

## 4. Three.js `0.172` Movable Lamp & Pointer Arbitration (`frontend/src/viewport.js`)

- **Lazy spawning:** Zero movable lights, markers, or `TransformControls` are attached to `scene` until `lamp.enabled === true`. Disabling the lamp detaches and removes all lamp objects from `scene`.
- **Attenuation:** `PointLight` uses `decay = 0` with `distance = range`, invoking Three.js `0.172`'s smooth windowing `pow2(saturate(1 - pow4(d / range)))` across 10m–400m craft without near-wall `1/0.01` blowout. In `2D Ortho Slice` (`ortho2d`), `headlamp` sets `distance = 0` because `orthoCamera` sits at `>= 120m`.
- **Three.js `0.172` `TransformControls`:** Uses `this.lightTransformControls.getHelper()` (not `this.scene.add(tc)`), disconnects when inactive/hidden/`headlamp`/`ortho2d`, and cleans up mid-drag state via `cancelLightDrag({ revert })` (`reset()`, `pointerUp(null)`, `disconnect()`).
- **Capture-phase priority:** On `LMB` `pointerdown`, `Viewport._tryStartLightInteraction` checks `TransformControls` hover first and the bulb hit sphere second, synchronously disabling `perspControls.enabled = false` before `OrbitControls`'s earlier-registered bubble listener fires, suppressing FPS drag, CAD edit strokes, and block clicks. Direct bulb drag supports `X`/`Y`/`Z` world axis locking and `Escape` cancel/revert.
- **On-demand rendering:** `headlamp` position and screen-space bulb scale update inside `_animate()`'s render-needed branch without triggering extra `requestRender()` calls (`0%` idle GPU).

---

## 5. Controls & DOM Contract

- **Control action (`controls.js`):** `view.toggle_movable_lamp` bound to `Alt+L` across all 4 presets (auto-hydrated onto saved configs without schema bump).
- **Topbar trigger:** `#btn-lighting` + `#lighting-active-dot`.
- **Non-blocking floating popover (`#lighting-popover`):** Inside `.viewport-pane` at `z-index: 12`, dynamically shifted below visible top-right legends (`--lighting-popover-top`) and clamped above `.viewport-bottom-dock` (`--viewport-dock-height` via `ResizeObserver`), switching to `left: 8px; right: 8px; width: auto` under `max-width: 600px`.
- **Fine numeric controls:** `#lighting-scene-brightness-num`, `#lighting-lamp-intensity-num`, `#lighting-lamp-range-num` pair bidirectionally with their sliders (select-on-focus, clamp on `change`/`Enter`, revert on `Escape`).
