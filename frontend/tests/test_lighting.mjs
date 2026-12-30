import assert from "node:assert/strict";
import {
  BACKDROP_PRESETS,
  BASE_LIGHT_RIG,
  DEFAULT_LIGHTING_STATE,
  LAMP_MODES,
  LIGHTING_LIMITS,
  LIGHTING_SCHEMA_VERSION,
  LIGHTING_STORAGE_KEY,
  LightingManager,
  clampFiniteNumber,
  normalizeHexColor,
  resolveBackdropHex,
  sanitizeLightingState,
} from "../src/lighting.js";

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
    dump() {
      return Object.fromEntries(map.entries());
    },
  };
}

test("defaults start with movable lamp disabled and valid base rig constants", () => {
  const storage = makeMemoryStorage();
  const mgr = new LightingManager({ storage });
  const st = mgr.getState();

  assert.equal(st.sceneBrightness, 1.0);
  assert.equal(st.backdrop, "dark");
  assert.equal(st.backdropHex, BACKDROP_PRESETS.dark.hex);
  assert.equal(st.lamp.enabled, false);
  assert.equal(st.lamp.mode, "point");
  assert.equal(st.lamp.intensity, 2.4);
  assert.equal(st.lamp.range, 90);
  assert.equal(st.lamp.color, "#fff7e8");
  assert.equal(st.lamp.showGizmo, true);
  assert.ok(BASE_LIGHT_RIG.hemiIntensity > 1.15);
  assert.ok(BASE_LIGHT_RIG.keyIntensity > 0.95);
  assert.ok(BASE_LIGHT_RIG.fillIntensity > 0.55);
});

test("sanitizeLightingState clamps numeric ranges, rejects non-finite values and bad hex", () => {
  const clean = sanitizeLightingState(
    {
      sceneBrightness: 99,
      backdrop: "neon",
      lamp: {
        enabled: true,
        mode: "laser",
        intensity: -5,
        range: Number.NaN,
        color: "not-a-hex",
        showGizmo: "yes",
      },
    },
    { allowEnabled: false }
  );

  assert.equal(clean.sceneBrightness, LIGHTING_LIMITS.sceneBrightness.max);
  assert.equal(clean.backdrop, "dark");
  assert.equal(clean.lamp.enabled, false);
  assert.equal(clean.lamp.mode, "point");
  assert.equal(clean.lamp.intensity, LIGHTING_LIMITS.lampIntensity.min);
  assert.equal(clean.lamp.range, DEFAULT_LIGHTING_STATE.lamp.range);
  assert.equal(clean.lamp.color, "#fff7e8");
  assert.equal(clean.lamp.showGizmo, true);

  assert.equal(clampFiniteNumber(Infinity, 0, 10, 5), 5);
  assert.equal(clampFiniteNumber(true, 0, 10, 5), 5);
  assert.equal(clampFiniteNumber("", 0, 10, 5), 5);
  assert.equal(normalizeHexColor(" #AbCdEf "), "#abcdef");
  assert.equal(normalizeHexColor("#fff", "#112233"), "#112233");
  assert.equal(resolveBackdropHex("bright"), "#2d3a4b");
  assert.equal(resolveBackdropHex("invalid"), "#0d1117");
});

test("localStorage persistence remembers settings but ALWAYS loads lamp disabled", () => {
  const storage = makeMemoryStorage();
  const mgr1 = new LightingManager({ storage });

  assert.equal(mgr1.setSceneBrightness(1.37), true);
  assert.equal(mgr1.setBackdrop("slate"), true);
  assert.equal(mgr1.setLampEnabled(true), true);
  assert.equal(mgr1.setLampMode("sun"), true);
  assert.equal(mgr1.setLampIntensity(3.75), true);
  assert.equal(mgr1.setLampRange(215), true);
  assert.equal(mgr1.setLampColor("#CFE4FF"), true);
  assert.equal(mgr1.setLampGizmoVisible(false), true);

  const persisted = JSON.parse(storage.getItem(LIGHTING_STORAGE_KEY));
  assert.equal(persisted.version, LIGHTING_SCHEMA_VERSION);
  assert.equal("enabled" in persisted.lamp, false);

  // Even if someone manually injects enabled: true into localStorage, reload must start OFF
  persisted.lamp.enabled = true;
  storage.setItem(LIGHTING_STORAGE_KEY, JSON.stringify(persisted));

  const mgr2 = new LightingManager({ storage });
  const st2 = mgr2.getState();
  assert.equal(st2.lamp.enabled, false);
  assert.equal(st2.sceneBrightness, 1.37);
  assert.equal(st2.backdrop, "slate");
  assert.equal(st2.lamp.mode, "sun");
  assert.equal(st2.lamp.intensity, 3.75);
  assert.equal(st2.lamp.range, 215);
  assert.equal(st2.lamp.color, "#cfe4ff");
  assert.equal(st2.lamp.showGizmo, false);
});

test("all 3 lamp modes, toggleLamp, subscribers, and resetDefaults work cleanly", () => {
  const storage = makeMemoryStorage();
  const mgr = new LightingManager({ storage });
  const events = [];
  const unsub = mgr.subscribe((snap, reason) => {
    events.push({ reason, enabled: snap.lamp.enabled, mode: snap.lamp.mode });
  });

  assert.equal(mgr.toggleLamp(), true);
  for (const mode of LAMP_MODES) {
    mgr.setLampMode(mode);
  }
  assert.equal(mgr.setLampMode("invalid"), false);
  assert.equal(mgr.setBackdrop("unknown"), false);
  assert.equal(mgr.setLampColor("bad"), false);

  const resetSnap = mgr.resetDefaults();
  assert.equal(resetSnap.lamp.enabled, false);
  assert.equal(resetSnap.lamp.mode, "point");
  assert.equal(resetSnap.sceneBrightness, 1.0);
  assert.equal(resetSnap.backdrop, "dark");

  unsub();
  mgr.toggleLamp();
  assert.ok(events.some((e) => e.reason === "lampEnabled" && e.enabled === true));
  assert.ok(events.some((e) => e.reason === "lampMode" && e.mode === "headlamp"));
  assert.equal(events[events.length - 1].reason, "reset");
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
console.log(`\nLighting tests: ${passed} passed, ${failed} failed.`);
if (failed > 0) {
  process.exit(1);
}
