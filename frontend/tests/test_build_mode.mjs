import assert from "node:assert/strict";
import {
  BUILD_MODE_LIMITS,
  BUILD_MODE_SCHEMA_VERSION,
  BUILD_MODE_STORAGE_KEY,
  BuildModeManager,
  clampPointerLockDelta,
  computeCameraRelativeStepAxes,
  sanitizeBuildModeState,
  stepKeyboardCursor,
} from "../src/build_mode.js";
import {
  CONTROLS_SCHEMA_VERSION,
  CONTROLS_STORAGE_KEY,
  ControlSchemeManager,
  PRESET_ORDER,
} from "../src/controls.js";
import { VoxelRayIndex } from "../src/voxel_dda.js";

const tests = [];
function test(name, fn) {
  tests.push({ name, fn });
}

function makeMemoryStorage(initial = {}) {
  const map = new Map(Object.entries(initial));
  return {
    getItem(key) {
      return map.has(key) ? map.get(key) : null;
    },
    setItem(key, val) {
      map.set(key, String(val));
    },
    removeItem(key) {
      map.delete(key);
    },
  };
}

function dot3(a, b) {
  return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
}

test("clampPointerLockDelta rejects NaN/Infinity and drops extreme acquisition spikes", () => {
  assert.deepEqual(clampPointerLockDelta(12, -8, 180), { dx: 12, dy: -8, spiked: false });
  assert.deepEqual(clampPointerLockDelta(Number.NaN, 5, 180), { dx: 0, dy: 0, spiked: true });
  assert.deepEqual(clampPointerLockDelta(Infinity, 0, 180), { dx: 0, dy: 0, spiked: true });
  assert.deepEqual(clampPointerLockDelta(900, 10, 180), { dx: 0, dy: 0, spiked: true });
  assert.deepEqual(clampPointerLockDelta(220, -50, 180), { dx: 180, dy: -50, spiked: true });
});

test("computeCameraRelativeStepAxes produces 3 orthogonal cardinal unit vectors across yaw, steep pitch, and rotated turret", () => {
  // Identity construct, camera looking along Three.js +Z (FtD +Z), right is Three.js -X (FtD +X)
  const axes1 = computeCameraRelativeStepAxes([0, 0, 1], [-1, 0, 0], [0, 1, 0], [0, 0, 0, 1]);
  assert.deepEqual(axes1.forward, [0, 0, 1]);
  assert.deepEqual(axes1.right, [1, 0, 0]);
  assert.deepEqual(axes1.up, [0, 1, 0]);

  // Steep pitch straight down (-Y in Three.js), camUp = [0, 0, 1] -> falls back cleanly
  const axesSteep = computeCameraRelativeStepAxes([0, -1, 0], [1, 0, 0], [0, 0, 1], [0, 0, 0, 1]);
  assert.equal(dot3(axesSteep.forward, axesSteep.right), 0);
  assert.equal(dot3(axesSteep.forward, axesSteep.up), 0);
  assert.equal(dot3(axesSteep.right, axesSteep.up), 0);

  // Near-zero horizontal right vector fallback (camera looking along Three.js -Z -> right is Three.js +X -> FtD -X)
  const axesRightFallback = computeCameraRelativeStepAxes([0, 0, -1], [1e-4, 0, 0], [0, 1, 0], [0, 0, 0, 1]);
  assert.deepEqual(axesRightFallback.forward, [0, 0, -1]);
  assert.deepEqual(axesRightFallback.right, [-1, 0, 0]);
  assert.deepEqual(axesRightFallback.up, [0, 1, 0]);

  // 90-degree Y-rotated sub-construct (invWorldQuat for +90 deg Y)
  const s = Math.SQRT1_2;
  const axesRot = computeCameraRelativeStepAxes([0.1, -0.2, 0.97], [-0.99, 0, 0.1], [0, 1, 0], [0, -s, 0, s]);
  assert.equal(dot3(axesRot.forward, axesRot.right), 0);
  assert.equal(dot3(axesRot.forward, axesRot.up), 0);
  assert.equal(dot3(axesRot.right, axesRot.up), 0);
  assert.deepEqual(axesRot.up, [0, 1, 0]);
});

test("stepKeyboardCursor applies 1m tap, Shift fast stride, and coordinate clamping", () => {
  const axes = { forward: [0, 0, 1], right: [1, 0, 0], up: [0, 1, 0] };
  assert.deepEqual(stepKeyboardCursor([1, 2, 3], axes, { forward: 1, right: -1, up: 0 }, 1), [0, 2, 4]);
  assert.deepEqual(stepKeyboardCursor([0, 0, 0], axes, { forward: 0, right: 1, up: 1 }, 4), [4, 4, 0]);
  assert.deepEqual(
    stepKeyboardCursor([BUILD_MODE_LIMITS.maxCoord, 0, 0], axes, { right: 1 }, 5),
    [BUILD_MODE_LIMITS.maxCoord, 0, 0]
  );
});

test("BuildModeManager persists targetingMode/orbitDistance but never loads pointerLocked=true", () => {
  const storage = makeMemoryStorage();
  const mgr1 = new BuildModeManager({ storage });
  assert.equal(mgr1.getState().targetingMode, "mouse");
  assert.equal(mgr1.toggleTargetingMode(), "keyboard");
  assert.equal(mgr1.setCursorOrbitDistance(22.5), true);
  assert.equal(mgr1.setPointerLocked(true), true);

  const saved = JSON.parse(storage.getItem(BUILD_MODE_STORAGE_KEY));
  assert.equal(saved.version, BUILD_MODE_SCHEMA_VERSION);
  assert.equal("pointerLocked" in saved, false);

  saved.pointerLocked = true;
  storage.setItem(BUILD_MODE_STORAGE_KEY, JSON.stringify(saved));

  const mgr2 = new BuildModeManager({ storage });
  const st2 = mgr2.getState();
  assert.equal(st2.targetingMode, "keyboard");
  assert.equal(st2.cursorOrbitDistance, 22.5);
  assert.equal(st2.pointerLocked, false);
  assert.equal(st2.buildLockActive, false);

  const bad = sanitizeBuildModeState({ targetingMode: "invalid", cursorOrbitDistance: -99 });
  assert.equal(bad.targetingMode, "mouse");
  assert.equal(bad.cursorOrbitDistance, BUILD_MODE_LIMITS.cursorOrbitDistance.min);
});

test("VoxelRayIndex.getSlotAtVoxel resolves multi-voxel beams, overflow, negative chunks, and rejects invalid coords", () => {
  const idx = new VoxelRayIndex();
  idx.buildFromScene(
    [{ index: 0, world_position: [0, 0, 0], world_rotation: [0, 0, 0, 1] }],
    {
      slotCapacity: 3,
      aliveFlags: new Uint8Array([1, 1, 1]),
      construct_indices: new Int32Array([0, 0, 0]),
      // Slot 0: 1x1x4 beam centered at (0, 0, 1.5) occupying z=0,1,2,3
      // Slot 1: overlapping block at (0, 0, 0) stored in overflow
      // Slot 2: block in negative chunk coordinates (-17, -1, -33)
      centers: new Float32Array([0, 0, 1.5, 0, 0, 0, -17, -1, -33]),
      extents: new Float32Array([1, 1, 4, 1, 1, 1, 1, 1, 1]),
      quaternions: new Float32Array([0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1]),
    }
  );

  assert.equal(idx.getSlotAtVoxel(0, 0, 0, 0), 0);
  assert.equal(idx.getSlotAtVoxel(0, 0, 0, 3), 0);
  assert.equal(idx.getSlotAtVoxel(0, -17, -1, -33), 2);
  assert.equal(idx.getSlotAtVoxel(0, 0, 0, 4), -1);

  // Overflow fallback when primary slot is hidden
  const visible = new Uint8Array([0, 1, 1]);
  assert.equal(idx.getSlotAtVoxel(0, 0, 0, 0, { visibleFlags: visible }), 1);
  assert.equal(idx.getSlotAtVoxel(0, 0, 0, 2, { visibleFlags: visible }), -1);

  // Non-numeric / null / boolean coords must return -1, not coerce to 0
  assert.equal(idx.getSlotAtVoxel(0, null, 0, 0), -1);
  assert.equal(idx.getSlotAtVoxel(0, "", 0, 0), -1);
  assert.equal(idx.getSlotAtVoxel(0, false, 0, 0), -1);
  assert.equal(idx.getSlotAtVoxel(0, Number.NaN, 0, 0), -1);
});

test("controls.js v3 maps R=Eyedropper, P/Shift+P=Rotate Yaw, F3=Build Targeting with clean v2->v3 migration and zero preset conflicts", () => {
  for (const presetId of PRESET_ORDER) {
    const cm = new ControlSchemeManager({ storage: makeMemoryStorage() });
    cm.applyPreset(presetId);
    assert.equal(cm.getBinding("edit.locked_eyedropper")?.code, "KeyR");
    assert.equal(cm.getBinding("edit.rotate_yaw_cw")?.code, "KeyP");
    assert.equal(cm.getBinding("edit.rotate_yaw_ccw")?.code, "KeyP");
    assert.equal(cm.getBinding("edit.rotate_yaw_ccw")?.shift, true);
    assert.equal(cm.getBinding("edit.toggle_build_targeting")?.code, "F3");
    assert.equal(cm.getBinding("view.toggle_movable_lamp")?.code, "KeyL");
    assert.equal(cm.getBinding("view.toggle_movable_lamp")?.alt, true);
    assert.equal(cm.getConflicts().size, 0, `Preset ${presetId} must have zero conflicts`);
  }

  // Saved v2 config with default R / Shift+R rotates migrates cleanly to P / Shift+P
  const v2Storage = makeMemoryStorage({
    [CONTROLS_STORAGE_KEY]: JSON.stringify({
      version: 2,
      preset: "ftd",
      settings: { flySpeed: 30 },
      bindings: {
        "edit.rotate_yaw_cw": { kind: "key", code: "KeyR", ctrl: false, shift: false, alt: false, meta: false },
        "edit.rotate_yaw_ccw": { kind: "key", code: "KeyR", ctrl: false, shift: true, alt: false, meta: false },
      },
      secondaryBindings: {},
    }),
  });
  const migrated = new ControlSchemeManager({ storage: v2Storage });
  assert.equal(migrated.exportConfig().version, CONTROLS_SCHEMA_VERSION);
  assert.equal(migrated.getBinding("edit.rotate_yaw_cw")?.code, "KeyP");
  assert.equal(migrated.getBinding("edit.rotate_yaw_ccw")?.code, "KeyP");
  assert.equal(migrated.getBinding("edit.locked_eyedropper")?.code, "KeyR");
  assert.equal(migrated.getConflicts().size, 0);

  // Saved v2 config with custom KeyU rotation preserves user customization
  const customStorage = makeMemoryStorage({
    [CONTROLS_STORAGE_KEY]: JSON.stringify({
      version: 2,
      preset: "ftd",
      settings: {},
      bindings: {
        "edit.rotate_yaw_cw": { kind: "key", code: "KeyU", ctrl: false, shift: false, alt: false, meta: false },
      },
      secondaryBindings: {},
    }),
  });
  const kept = new ControlSchemeManager({ storage: customStorage });
  assert.equal(kept.getBinding("edit.rotate_yaw_cw")?.code, "KeyU");
});

let passed = 0;
let failed = 0;
for (const t of tests) {
  try {
    t.fn();
    console.log(`PASS: ${t.name}`);
    passed += 1;
  } catch (err) {
    console.error(`FAIL: ${t.name}`);
    console.error(err);
    failed += 1;
  }
}
console.log(`\nBuild mode tests: ${passed} passed, ${failed} failed.`);
if (failed > 0) {
  process.exit(1);
}
