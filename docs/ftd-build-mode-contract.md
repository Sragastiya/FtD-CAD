# FtD CAD Pointer-Locked Build Mode & `F3` Dual Targeting Contract (`D17`)

This document locks the frontend architecture, persistence schema, Controls v3 migration (`R` Eyedropper / `P` Rotate Yaw / `F3` Build Targeting), and Pointer Lock invariants for **CAD UX Pass 3 Part 2 (`D17`)**.

---

## 1. Goals & Invariants

- Provide game-style locked-cursor CAD building via the browser **Pointer Lock API** (`requestPointerLock()` / `exitPointerLock()`):
  - Free first-person mouse look without holding `RMB`.
  - `LMB` primary action (place / active tool), `RMB` quick delete, `MMB` unlock/re-lock cursor, `R` quick eyedropper, and `F3` Mouse/Keyboard switch.
- Support both *From The Depths* build targeting modes:
  - **Mouse-Based (`mouse`):** Centered crosshair (`#viewport-crosshair`), free-fly camera (`WASD` + Up/Down), NDC `(0, 0)` raycast via `VoxelRayIndex`.
  - **Keyboard-Based (`keyboard`):** Persistent integer 3D voxel cursor on the active construct (including rotated turrets/sub-constructs) stepped with `WASD` + Up/Down (`Shift` = fast stride), while locked mouse orbits around the cursor and scroll wheel adjusts orbit distance.
- Preserve `0%` idle GPU rendering, safe `textContent` DOM updates, and zero-jump OrbitControls inertia drain on lock/unlock.

---

## 2. Persistence Schema (`localStorage`: `ftd_cad_build_mode_v1`)

```json
{
  "version": 1,
  "targetingMode": "mouse",
  "cursorOrbitDistance": 14,
  "keyboardFastStride": 4,
  "maxDeltaPx": 180
}
```

- `pointerLocked` and `buildLockActive` are runtime-only and are **never persisted** as `true`.
- When unlocked (`pointerLocked === false`), `WASD` always falls back to normal free-fly camera movement.

---

## 3. Controls v3 Keybinding Migration (`frontend/src/controls.js`)

- `CONTROLS_SCHEMA_VERSION` bumped to `3` (`v1`, `v2`, and `v3` supported on load/import):
  - `edit.locked_eyedropper`: `KeyR` (`R`) across all 4 presets.
  - `edit.rotate_yaw_cw`: moved from `KeyR` to `KeyP` (`P`).
  - `edit.rotate_yaw_ccw`: moved from `Shift+KeyR` to `Shift+KeyP` (`Shift+P`).
  - `edit.toggle_build_targeting`: `F3` (`event.preventDefault()` outside text inputs).
- Automatic `v1`/`v2` -> `v3` migration updates unmodified `KeyR` / `Shift+KeyR` yaw bindings to `KeyP` / `Shift+KeyP` while preserving any custom user bindings.

---

## 4. Technical Invariants

- **Multi-voxel occupancy (`voxel_dda.js`):** `VoxelRayIndex.getSlotAtVoxel(constructIndex, vx, vy, vz, { visibleFlags })` resolves any voxel of a multi-voxel block (including `overflow`) in O(1) for Keyboard-mode `LMB` (`delete`/`paint`/`eyedropper`/`select`), `RMB` (`delete`), and `R` (`eyedropper`).
- **Orthogonal construct-local stepping (`build_mode.js`):** `computeCameraRelativeStepAxes` maps Three.js camera vectors into the active construct's FtD frame via `S = diag(-1, 1, 1)` + `invWorldQuat`, snapping the dominant horizontal axis first, masking it for the second, and deriving the remaining axis for `up` (avoiding `det(S) = -1` sign inversion and steep-pitch collapse).
- **Pointer Lock event isolation (`viewport.js`):** `_handlePointerDown`, `_handlePointerMove`, `_handlePointerUp`, and `_handlePointerLeave` short-circuit on `isPointerLocked()` before `OrbitControls`, `_fpsDrag`, `_editStroke`, and hover previews. `requestPointerLock()` handles modern Chromium `Promise` rejections cleanly; `D16` `TransformControls` disconnects while locked and `#lighting-popover` auto-closes.
- **Zero wasted draws during repeat wait:** Keyboard cursor stepping deduplicates OS `event.repeat` and splits `keyboardLoopAlive` from `keyboardMoved` in `_animate()`, redrawing only on discrete cursor steps and stopping `rAF` immediately on key release.

---

## 5. DOM Contract

- Topbar toggle: `#btn-ftd-build-lock` (visible in Edit mode, hidden on coarse touch-only devices).
- Viewport overlays: `#viewport-crosshair` (`z-index: 4`, `pointer-events: none`), `#build-lock-banner` (`z-index: 5`, `pointer-events: none`) with `#build-lock-mode-label`, `#build-lock-cursor-label`, and `#build-lock-hint-label`.
