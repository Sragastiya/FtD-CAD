# FtD CAD Controls & UX Pass Contract (`D12`)

This document locks the frontend architecture, persistence schema, presets, camera modes, hold-and-drag continuous editing behavior, and DOM/CSS contract for **Configurable Keyboard & Mouse CAD Controls** (`D12`).

---

## 1. Goals & Compatibility Invariants

- All existing Tier 1, Tier 1.5, Tier 2, Tier 3, Tier 4, and Performance Pass (Phase 1 + Phase 2) functionality, API contracts, `0%` idle GPU on-demand rendering, `textContent`-only safe DOM rendering, and finite-number validation remain preserved.
- No backend API changes are required: continuous hold-and-drag editing batches a stroke into a single atomic `place_blocks`, `delete_blocks`, or `paint_region` operation on release (producing a single undo entry and a compact `"delta"` patch).
- All keyboard bindings use physical `KeyboardEvent.code` (`KeyW`, `Space`, `Digit1`, `BracketLeft`, etc.) plus explicit normalized modifiers (`ctrl`, `shift`, `alt`, `meta`) so bindings remain layout-independent across keyboard layouts.
- All mouse bindings use explicit button (`0` = LMB, `1` = MMB, `2` = RMB), gesture (`"click"` or `"drag"`), and modifiers (`ctrl`, `shift`, `alt`, `meta`).
- Keyboard shortcuts and fly-camera keys are strictly suppressed whenever focus is inside form controls (`INPUT`, `TEXTAREA`, `SELECT`, or `isContentEditable`) or while the Controls key-capture modal is actively recording a binding.

---

## 2. Persistence Schema (`localStorage`: `ftd_cad_controls_v1`)

```json
{
  "version": 1,
  "preset": "ftd",
  "settings": {
    "flySpeed": 24,
    "flyFastMultiplier": 3.0,
    "flySlowMultiplier": 0.25,
    "orbitSensitivity": 1.0,
    "panSensitivity": 1.0,
    "zoomSensitivity": 1.0,
    "fpsLookSensitivity": 1.0,
    "invertFpsY": false,
    "hudCollapsed": false
  },
  "bindings": {
    "camera.orbit": { "kind": "mouse", "gesture": "drag", "button": 2, "ctrl": false, "shift": false, "alt": false, "meta": false },
    "camera.fly_forward": { "kind": "key", "code": "KeyW", "ctrl": false, "shift": false, "alt": false, "meta": false }
  },
  "secondaryBindings": {
    "camera.pan": { "kind": "mouse", "gesture": "drag", "button": 2, "ctrl": false, "shift": true, "alt": false, "meta": false },
    "edit.redo": { "kind": "key", "code": "KeyZ", "ctrl": true, "shift": true, "alt": false, "meta": false }
  }
}
```

- Unbound actions store `null` in `bindings[actionId]`.
- Invalid, missing, or out-of-range fields on load or JSON import are sanitized against schema defaults and clamped to safe finite ranges.
- JSON Export outputs the schema above; JSON Import validates and merges cleanly with actionable error messages on malformed files.

---

## 3. Built-In Presets

### 3.1 `ftd` — FtD-Inspired (Default)
- **Camera Drag:** `RMB Drag` Orbit / Look, `MMB Drag` Pan (secondary: `Shift+RMB Drag` Pan).
- **Fly Camera:** `W` / `S` / `A` / `D` + `Space` (Up) / `C` (Down), Fast `ShiftLeft`, Slow `AltLeft`.
- **FPS Mouse-Look Toggle:** `L` (plus topbar toggle button).
- **Framing:** `Home` Frame Craft, `F` Frame Selected Block.
- **Edit Mouse Actions:** `LMB` Primary Tool (Click + Hold-and-Drag continuous editing), short `RMB Click` Quick Delete, short `MMB Click` Quick Eyedropper.
- **CAD Tools:** `1` Place, `2` Delete, `3` Eyedropper, `4` Box Fill, `5` Box Hollow, `6` Box Delete, `7` Paint, `8` Select / Inspect.
- **Orientation & Symmetry:** `R` Yaw CW, `Shift+R` Yaw CCW, `T` Pitch, `G` Roll, `Shift+G` Reset Rotation (`BLR 0`), `N` Toggle Mirror, `M` Cycle Mirror Axis (`X -> Y -> Z`).
- **History:** `Ctrl+Z` Undo, `Ctrl+Y` (secondary `Ctrl+Shift+Z`) Redo.
- **View & Slicer:** `V` Toggle Slicer, `[` Previous Slice, `]` Next Slice, `B` Toggle Mesh / Voxel Box View, `Shift+/` (`?`) Open Controls.

### 3.2 `cad` — CAD / Studio
- **Camera Drag:** `RMB Drag` Orbit / Look (secondary `Alt+LMB Drag` Orbit / Look), `MMB Drag` Pan (secondary `Shift+MMB Drag` Pan).
- **Fly Camera:** `W` / `S` / `A` / `D` + `E` (Up) / `Q` (Down), Fast `ShiftLeft`, Slow `AltLeft`.
- **Edit Mouse Actions:** `LMB` Primary Tool (Click + Hold-and-Drag), `RMB Click` Quick Delete, `MMB Click` Quick Eyedropper.
- Remaining tool, orientation, symmetry, history, and view shortcuts match `ftd`.

### 3.3 `blender` — Blender-Style
- **Camera Drag:** `MMB Drag` Orbit / Look, `Shift+MMB Drag` Pan.
- **Fly Camera:** `W` / `S` / `A` / `D` + `E` (Up) / `Q` (Down), Fast `ShiftLeft`, Slow `AltLeft`.
- **Edit Mouse Actions:** `LMB` Primary Tool (Click + Hold-and-Drag), `RMB Click` Quick Delete, `MMB Click` Quick Eyedropper.
- Remaining tool, orientation, symmetry, history, and view shortcuts match `ftd`.

### 3.4 `classic` — Classic Orbit
- **Camera Drag:** `LMB Drag` Orbit / Look, `RMB Drag` Pan (secondary `MMB Drag` Pan).
- **Fly Camera:** `W` / `S` / `A` / `D` + `Space` (Up) / `C` (Down), Fast `ShiftLeft`, Slow `AltLeft`.
- **Edit Mouse Actions:** `LMB Click` Primary Tool (single-click only because `LMB Drag` is bound to Orbit), `RMB Click` Quick Delete, `MMB Click` Quick Eyedropper.
- Remaining tool, orientation, symmetry, history, and view shortcuts match `ftd`.

---

## 4. Camera Modes & `0%` Idle GPU Loop (`viewport.js`)

### 4.1 Dynamic `OrbitControls` Modifier-Drag Routing
- `Viewport` registers a capture-phase `pointerdown` handler on `renderer.domElement` before `OrbitControls` runs.
- It resolves the pressed `(button, modifiers)` via `ControlSchemeManager.matchMouseDrag(event)`:
  - Accounts for Three.js `OrbitControls`'s internal `shiftKey || ctrlKey || metaKey` swap between `MOUSE.ROTATE` and `MOUSE.PAN` so modifier-drag bindings (such as `Shift+MMB Drag` Pan and `Shift+RMB Drag` Pan, in both perspective and `ortho2d`) always perform the exact configured action.
  - Unmapped buttons set `mouseButtons[slot] = null` so `OrbitControls` ignores them completely.
- Suppresses `contextmenu` on `renderer.domElement` (even when `OrbitControls` is disabled in FPS Look mode) and prevents browser middle-click auto-scroll on `mousedown` (`button === 1`).

### 4.2 Hybrid Orbit + `WASD`/`Space`/`C` Fly
- Tracks active fly keys in a `Set` of `event.code` values; clears all held keys on `window` `blur`, `visibilitychange` (hidden), or when the Controls modal opens.
- While any fly key is held, `_animate()` advances time (`dt = Math.min(0.1, (now - last) / 1000)`) and translates both `perspCamera.position` and `perspControls.target` together along:
  - Camera 3D forward vector (`W`/`S`),
  - Camera right vector (`A`/`D`, orthogonal to forward and world `+Y`),
  - World vertical axis `(0, 1, 0)` (`Up`/`Down`).
- In `ortho2d`, `WASD` pans both `orthoCamera.position` and `orthoControls.target` in the active slice plane.
- Once all fly keys are released (and damping/animation settles), `_animate()` stops scheduling `requestAnimationFrame` (`0%` idle GPU).

### 4.3 Toggleable FPS Mouse-Look Mode
- State: `cameraLookMode: "orbit" | "fps"` (automatically paused in `ortho2d` and restored when returning to perspective).
- Entering `"fps"`:
  - Extracts `(pitch, yaw)` from `perspCamera.quaternion` in `"YXZ"` Euler order (clamping pitch to `±89°`).
  - Disables `perspControls` so `OrbitControls` does not fight camera rotation.
  - Dragging with the `camera.orbit` mouse binding rotates the camera in place (`yaw`, `pitch`) scaled by `fpsLookSensitivity` and optional `invertFpsY`.
  - Dragging with the `camera.pan` mouse binding strafes the camera along its local right/up plane.
  - Mouse wheel dollies forward/back along the look direction scaled by `zoomSensitivity`.
  - `WASD` + `Up`/`Down` flies freely using the same on-demand loop.
- Leaving `"fps"` back to `"orbit"`:
  - Re-anchors `perspControls.target` along the camera's forward ray (at the center-screen voxel hit distance if hitting the craft, otherwise clamped distance to craft center / previous pivot distance) so there is zero camera jump.
  - Re-enables `perspControls` and syncs.

---

## 5. Hold-and-Drag Continuous Editing & Conflict Safety

### 5.1 Drag-vs-Click Conflict Rule
- Continuous hold-and-drag editing activates ONLY when:
  1. Edit mode is active with an open workspace,
  2. The active tool supports continuous strokes (`place`, `delete`, or `paint`),
  3. The pressed button+modifiers matches `edit.primary`, AND
  4. The same button+modifiers is **NOT** also bound to a camera drag action (`camera.orbit` or `camera.pan`).
- If the same button+modifiers IS bound to a camera drag action (e.g., `LMB` in `Classic Orbit`, or `RMB` Quick Delete vs `RMB Drag` Orbit in `FtD-Inspired`), drags `>= 5px` execute the camera drag and only short clicks (`< 5px`) execute the single-block edit action.

### 5.2 Plane-Locked Continuous Placement (`place`)
- On `pointerdown`, raycasts the starting edit target (`placePosition = P0`, `faceNormal = N`).
- Locks an editing plane passing through `P0` with normal `N` (or the active slice plane in `ortho2d` / empty-space `Y=0` plane).
- As the pointer drags across the locked plane, interpolates discrete grid steps (supercover line between previous and current plane voxel) so fast pointer motion leaves no gaps.
- Tracks rotated multi-voxel footprints (`size_neg`..`size_pos` rotated by active `BLR`) and skips candidates that overlap an already-queued placement in the current stroke, automatically tiling multi-voxel beams cleanly.
- Renders translucent cyan (and magenta mirror) preview boxes for all queued stroke placements at 0ms latency.
- On `pointerup`, emits one `onEditStroke({ tool: "place", constructIndex, positions: [...] })` callback, committing a single atomic `place_blocks` op (one undo step, one `"delta"` patch). Pressing `Escape` or `pointercancel`/`blur` aborts the stroke cleanly with zero backend mutations.

### 5.3 Continuous Deletion & Painting (`delete`, `paint`)
- As the pointer drags across blocks, raycasts via `VoxelRayIndex` (`< 0.01 ms`), collects unique `(constructIndex, blockIndex)` hits matching the active construct (or initial hit construct), and highlights targeted blocks in translucent red (`delete`) or amber (`paint`).
- On `pointerup`, emits one `onEditStroke({ tool, constructIndex, blockIndices: [...] })` callback, committing a single atomic `delete_blocks` or `paint_region` op.

### 5.4 Tool-Independent Quick Actions
- Short click matching `edit.quick_delete` (default `RMB Click`) deletes the block under the cursor in Edit mode regardless of the active tool.
- Short click matching `edit.quick_eyedropper` (default `MMB Click`) picks block, rotation, color, and construct under the cursor in Edit mode regardless of the active tool.

---

## 6. Frontend DOM & UI Contract

- **Topbar:**
  - `#btn-fps-look` (`button.button.button-secondary`, `aria-pressed="false"`): Toggles FPS Mouse-Look mode with clear active state and tooltip showing active shortcut.
  - `#btn-controls` (`button.button.button-secondary`): Opens the Controls configuration modal.
- **Viewport Bottom Controls HUD (`#controls-hud`):**
  - Compact collapsible translucent pill bar positioned cleanly above `#slicer-bar` (never overlapping `#slicer-bar` or clipping on `390px` viewports), displaying live formatted active bindings (Orbit, Pan, Fly, FPS Look, and in Edit mode: Primary/Drag, Quick Delete, Eyedropper, Rotate, Mirror) plus collapse/expand button `#btn-controls-hud-toggle`.
- **Controls Modal (`#controls-modal`):**
  - Accessible dialog overlay (`role="dialog"`, `aria-modal="true"`) with:
    - Preset selector (`#controls-preset-select`) and Reset to Preset (`#btn-controls-reset`).
    - Export JSON (`#btn-controls-export`) and Import JSON (`#btn-controls-import` + hidden file input `#controls-import-file`).
    - Sensitivity & fly-speed sliders (`flySpeed`, `flyFastMultiplier`, `flySlowMultiplier`, `orbitSensitivity`, `panSensitivity`, `zoomSensitivity`, `fpsLookSensitivity`, `invertFpsY`).
    - Categorized binding table (`Camera & Fly`, `Edit Mouse`, `CAD Tools`, `Orientation & Symmetry`, `View & Slicer`) with click-to-capture rebinding (`Escape` cancels capture, `Backspace` unbinds, mouse click/drag capture for mouse actions, key+modifier capture for keyboard actions) and live conflict badges.
    - Close button (`#btn-controls-close`) and backdrop click / `Escape` close.
