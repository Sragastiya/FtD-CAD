import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  auditSymmetryBlueprint,
  auditSymmetryWorkspace,
  createPrefab,
  deletePrefab,
  getPrefabDownloadUrl,
  inspectPrefab,
  listPrefabs,
  loadBlueprintByPrefabId,
  optimizeBeamsBlueprint,
  optimizeBeamsWorkspace,
  placePrefab,
  syncSymmetryWorkspace,
  uploadPrefab,
} from "../src/api.js";
import { Slicer, computeCutawayAxisRange } from "../src/slicer.js";
import {
  filterPrefabEntries,
  normalizePrefabCatalogResponse,
} from "../src/ui.js";
import { Viewport } from "../src/viewport.js";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const FRONTEND_DIR = path.resolve(__dirname, "..");
const SRC_DIR = path.join(FRONTEND_DIR, "src");
const INDEX_HTML_PATH = path.join(FRONTEND_DIR, "index.html");
const MAIN_JS_PATH = path.join(SRC_DIR, "main.js");

const tests = [];

function test(name, fn) {
  tests.push({ name, fn });
}

test("DOM ID parity: every $('id') / getElementById('id') across frontend/src/*.js exists in index.html", () => {
  const html = fs.readFileSync(INDEX_HTML_PATH, "utf8");
  const files = fs
    .readdirSync(SRC_DIR)
    .filter((name) => name.endsWith(".js") || name.endsWith(".mjs"));

  const htmlIds = new Set();
  for (const match of html.matchAll(/\bid\s*=\s*["']([^"']+)["']/g)) {
    htmlIds.add(match[1]);
  }
  assert.ok(htmlIds.size > 50, `Expected > 50 DOM IDs in index.html, found ${htmlIds.size}`);

  const referencedIds = new Set();
  const mainSrc = fs.readFileSync(MAIN_JS_PATH, "utf8");
  for (const match of mainSrc.matchAll(/\$\(\s*["']([^"']+)["']\s*\)/g)) {
    referencedIds.add(match[1]);
  }
  for (const file of files) {
    const src = fs.readFileSync(path.join(SRC_DIR, file), "utf8");
    for (const match of src.matchAll(/document\.getElementById\(\s*["']([^"']+)["']\s*\)/g)) {
      referencedIds.add(match[1]);
    }
  }
  assert.ok(referencedIds.size > 50, `Expected > 50 DOM ID refs in frontend/src, found ${referencedIds.size}`);

  const missing = [...referencedIds].filter((id) => !htmlIds.has(id)).sort();
  assert.deepEqual(
    missing,
    [],
    `DOM IDs referenced in frontend/src/*.js but missing in index.html: ${missing.join(", ")}`
  );
});

test("Security guard: zero unsafe HTML sinks across all frontend/src/*.js files", () => {
  const files = fs
    .readdirSync(SRC_DIR)
    .filter((name) => name.endsWith(".js") || name.endsWith(".mjs"));
  assert.ok(files.length > 0, "Expected JS files in frontend/src");

  const forbidden = /\b(innerHTML|outerHTML|insertAdjacentHTML)\b/g;
  const violations = [];
  for (const file of files) {
    const src = fs.readFileSync(path.join(SRC_DIR, file), "utf8");
    const lines = src.split(/\r?\n/);
    lines.forEach((line, idx) => {
      const m = line.match(forbidden);
      if (m) {
        violations.push(`${file}:${idx + 1}: ${m.join(", ")}`);
      }
    });
  }
  assert.deepEqual(
    violations,
    [],
    `Unsafe HTML sink(s) detected:\n${violations.join("\n")}`
  );
});

test("D20 Part 4 & D21 required controls and options exist in index.html", () => {
  const html = fs.readFileSync(INDEX_HTML_PATH, "utf8");
  assert.match(
    html,
    /<option\s+value="stamp"\s*>/,
    'Expected <option value="stamp"> in #edit-tool-select'
  );

  const requiredIds = [
    // D20 Part 4
    "btn-open-prefab-library",
    "prefab-stamp-controls",
    "stamp-prefab-name",
    "stamp-yaw-select",
    "btn-stamp-yaw-ccw",
    "btn-stamp-yaw-cw",
    "stamp-mirror-x",
    "stamp-mode-select",
    "stamp-collision-select",
    "btn-stamp-change-prefab",
    "btn-stamp-exit",
    "prefab-library-modal",
    "prefab-library-tabs",
    "prefab-library-search",
    "btn-prefab-upload",
    "prefab-upload-input",
    "prefab-library-list",
    "btn-sel-box-save-prefab",
    "btn-export-subobject",
    "prefab-save-modal",
    "prefab-save-name",
    "prefab-save-target",
    "prefab-save-color-mode",
    "prefab-save-include-children",
    "btn-prefab-save-confirm",
    // D21 Cutaway
    "cutaway-enabled",
    "cutaway-axis-select",
    "btn-cutaway-flip",
    "cutaway-slider",
    "cutaway-value-input",
    "btn-cutaway-reset",
    // D21 Beam Consolidator
    "opt-beams-preserve-paint",
    "opt-beams-use-box",
    "btn-sel-box-optimize",
    "btn-opt-beams-preview",
    "btn-opt-beams-apply",
    "opt-beams-summary",
    // D21 Symmetry Audit & Mirror Sync
    "sym-plane-x",
    "btn-sym-auto-plane",
    "sym-source-side",
    "sym-check-color",
    "sym-use-box",
    "btn-sym-audit",
    "btn-sym-sync",
    "btn-sym-clear-overlay",
    "sym-audit-summary",
    "sym-findings-list",
  ];

  for (const id of requiredIds) {
    assert.ok(
      html.includes(`id="${id}"`),
      `Missing required D20/D21 element id="${id}" in index.html`
    );
  }
});

test("computeCutawayAxisRange handles finite bounds, half-meter snapping, and fallback", () => {
  assert.deepEqual(computeCutawayAxisRange(null, null, "x"), {
    min: -50,
    max: 50,
    center: 0,
  });
  assert.deepEqual(computeCutawayAxisRange([NaN, 0, 0], [10, 10, 10], "x"), {
    min: -50,
    max: 50,
    center: 0,
  });

  const rx = computeCutawayAxisRange([-10, -2, -20], [10, 8, 30], "x");
  assert.equal(rx.min <= -10, true);
  assert.equal(rx.max >= 10, true);
  assert.equal(Object.is(rx.center, 0), true);

  const ry = computeCutawayAxisRange([-10, -2, -20], [10, 8, 30], "y");
  assert.equal(ry.min, -2.5);
  assert.equal(ry.max, 8.5);
  assert.equal(ry.center, 3);

  const rz = computeCutawayAxisRange([-10, -2, -20], [10, 8, 30], "z");
  assert.equal(rz.min, -20.5);
  assert.equal(rz.max, 30.5);
  assert.equal(rz.center, 5);
});

test("Slicer.isOrtho2D reflects enabled + ortho2d state cleanly", () => {
  const slicer = new Slicer({}, () => {});
  assert.equal(slicer.isOrtho2D(), false);
  slicer.sliceToCoordinate("y", 2, "ortho2d", { silent: true });
  assert.equal(slicer.isOrtho2D(), true);
  slicer.setEnabled(false);
  assert.equal(slicer.isOrtho2D(), false);
  slicer.dispose();
});

test("normalizePrefabCatalogResponse and filterPrefabEntries handle files+session and unified prefabs", () => {
  const backendPayload = {
    files: [
      {
        id: "f1",
        name: "APS_Turret",
        path: "D:/Prefabs/APS_Turret.blueprint",
        folder: "SubObjectsVersion2",
        kind: "subobject",
        read_only: false,
        size_bytes: 4096,
      },
      {
        id: "f2",
        name: "Default_Bulkhead",
        path: "D:/Game/Prefabs/Default_Bulkhead.blueprint",
        folder: "Prefabs",
        kind: "default_prefab",
        read_only: true,
        size_bytes: 2048,
      },
      {
        id: "f3",
        name: "Mod_Engine",
        path: "D:/Mods/M1/Mod_Engine.blueprint",
        folder: "M1",
        kind: "mod_prefab",
        mod: "SuperEngines",
        read_only: true,
        size_bytes: 8192,
      },
    ],
    session: [
      {
        id: "pf_abc123",
        name: "My_Session_Hull",
        source_kind: "session",
        size_bytes: 1024,
        summary: { root_block_count: 18, total_block_count: 24, subconstruct_count: 1 },
      },
    ],
  };

  const normalized = normalizePrefabCatalogResponse(backendPayload);
  assert.equal(normalized.length, 4);
  assert.equal(filterPrefabEntries(normalized, "all", "").length, 4);
  assert.equal(filterPrefabEntries(normalized, "session", "").length, 1);
  assert.equal(filterPrefabEntries(normalized, "session", "")[0].prefab_id, "pf_abc123");
  assert.equal(filterPrefabEntries(normalized, "session", "")[0].total_block_count, 24);
  assert.equal(filterPrefabEntries(normalized, "subobject", "").length, 1);
  assert.equal(filterPrefabEntries(normalized, "default_prefab", "")[0].read_only, true);
  assert.equal(filterPrefabEntries(normalized, "mod_prefab", "superengines").length, 1);
  assert.equal(filterPrefabEntries(normalized, "all", "bulkhead").length, 1);

  // Unified `{ prefabs: [...] }` response shape is also normalized cleanly
  const unified = normalizePrefabCatalogResponse({
    prefabs: [
      {
        name: "UnifiedPrefab",
        path: "D:/Prefabs/UnifiedPrefab.blueprint",
        kind: "prefab",
        read_only: false,
        total_block_count: 12,
      },
      {
        name: "UnifiedSession",
        prefab_id: "pf_999",
        kind: "session",
        read_only: false,
        total_block_count: 5,
      },
    ],
  });
  assert.equal(unified.length, 2);
  assert.equal(filterPrefabEntries(unified, "prefab", "").length, 1);
  assert.equal(filterPrefabEntries(unified, "session", "")[0].prefab_id, "pf_999");
});

test("api.js D20/D21 REST helpers send exact contract endpoints and payloads", async () => {
  const calls = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (url, options = {}) => {
    calls.push({ url, options });
    if (String(url) === "/api/prefabs/create") {
      const parsed = JSON.parse(options.body);
      if (parsed.save_target === "download") {
        return {
          ok: true,
          status: 200,
          headers: new Headers({
            "content-type": "application/json",
            "content-disposition": 'attachment; filename="Turret_A.blueprint"',
          }),
          blob: async () => new Blob(['{"Blueprint":{}}'], { type: "application/json" }),
        };
      }
    }
    return {
      ok: true,
      status: 200,
      headers: new Headers({ "content-type": "application/json" }),
      json: async () => ({ ok: true }),
    };
  };

  try {
    await listPrefabs("subobject");
    assert.equal(calls.at(-1).url, "/api/prefabs?kind=subobject");
    assert.equal(calls.at(-1).options.method, "GET");

    await inspectPrefab({ prefab_id: "pf_1", include_preview: true });
    assert.equal(calls.at(-1).url, "/api/prefabs/inspect");
    assert.deepEqual(JSON.parse(calls.at(-1).options.body), {
      path: null,
      prefab_id: "pf_1",
      include_preview: true,
    });

    await loadBlueprintByPrefabId("pf_1");
    assert.equal(calls.at(-1).url, "/api/blueprints/load");
    assert.deepEqual(JSON.parse(calls.at(-1).options.body), { prefab_id: "pf_1" });

    assert.equal(getPrefabDownloadUrl("pf_1"), "/api/prefabs/pf_1/download");

    await deletePrefab("pf_1");
    assert.equal(calls.at(-1).url, "/api/prefabs/pf_1");
    assert.equal(calls.at(-1).options.method, "DELETE");

    const dl = await createPrefab({
      workspace_id: "ws_1",
      name: "Turret_A",
      mode: "subconstruct",
      construct_index: 2,
      min_pos: [0, 0, 0], // must be stripped to null in subconstruct mode!
      max_pos: [1, 1, 1],
      color_mode: "reset_slot_0",
      save_target: "download",
    });
    assert.equal(dl.save_target, "download");
    assert.equal(dl.filename, "Turret_A.blueprint");
    const createSent = JSON.parse(calls.at(-1).options.body);
    assert.equal(createSent.min_pos, null);
    assert.equal(createSent.max_pos, null);
    assert.equal(createSent.color_mode, "reset_slot_0");

    await placePrefab("ws_1", {
      prefab_id: "pf_1",
      construct_index: 0,
      position: [1, 2, 3],
      yaw: 5,
      mirror_x: true,
      mode: "stamp_blocks",
      collision_mode: "skip",
    });
    assert.equal(calls.at(-1).url, "/api/editor/ws_1/place-prefab");
    assert.deepEqual(JSON.parse(calls.at(-1).options.body), {
      prefab_id: "pf_1",
      path: null,
      construct_index: 0,
      position: [1, 2, 3],
      yaw: 1,
      mirror_x: true,
      mode: "stamp_blocks",
      collision_mode: "skip",
      preserve_block_data: true,
      include_instances: true,
      response_mode: "delta",
    });

    await optimizeBeamsBlueprint("bp_1", {
      construct_index: 0,
      region: { min_pos: [0, 0, 0], max_pos: [4, 4, 4] },
      preserve_paint: true,
    });
    assert.equal(calls.at(-1).url, "/api/blueprints/bp_1/optimize-beams");

    await optimizeBeamsWorkspace("ws_1", {
      construct_index: 0,
      preserve_paint: false,
      apply: true,
    });
    assert.equal(calls.at(-1).url, "/api/editor/ws_1/optimize-beams");
    assert.deepEqual(JSON.parse(calls.at(-1).options.body), {
      construct_index: 0,
      region: null,
      preserve_paint: false,
      apply: true,
      include_instances: true,
      response_mode: "delta",
    });

    await auditSymmetryBlueprint("bp_1", { construct_index: 0, plane_x: 0.5 });
    assert.equal(calls.at(-1).url, "/api/blueprints/bp_1/symmetry/audit");

    await auditSymmetryWorkspace("ws_1", {
      construct_index: 0,
      plane_x: -1.5,
      check_color: true,
      generate_sync_plan: true,
      source_side: "negative",
    });
    assert.equal(calls.at(-1).url, "/api/editor/ws_1/symmetry/audit");
    assert.equal(JSON.parse(calls.at(-1).options.body).plane_x, -1.5);
    assert.equal(JSON.parse(calls.at(-1).options.body).source_side, "negative");

    await syncSymmetryWorkspace("ws_1", {
      construct_index: 0,
      plane_x: 0,
      source_side: "positive",
      include_color: true,
    });
    assert.equal(calls.at(-1).url, "/api/editor/ws_1/symmetry/sync");
    assert.deepEqual(JSON.parse(calls.at(-1).options.body), {
      construct_index: 0,
      plane_x: 0,
      source_side: "positive",
      region: null,
      include_color: true,
      include_decorations: false,
      include_instances: true,
      response_mode: "delta",
    });

    assert.equal(typeof uploadPrefab, "function");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("api.js rejects non-finite or malformed coordinates before calling fetch", async () => {
  let fetchCalls = 0;
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => {
    fetchCalls += 1;
    return {
      ok: true,
      status: 200,
      headers: new Headers({ "content-type": "application/json" }),
      json: async () => ({ ok: true }),
    };
  };

  try {
    // placePrefab rejects non-finite or short position vectors
    for (const badPos of [
      [Number.NaN, 0, 0],
      [0, Infinity, 0],
      [0, 0, -Infinity],
      ["", 0, 0],
      [null, 0, 0],
      [true, 0, 0],
      [1, 2],
      "0,0,0",
    ]) {
      assert.throws(
        () => placePrefab("ws_1", { prefab_id: "pf_1", position: badPos }),
        /finite|3-element/i,
        `Expected placePrefab to reject position=${JSON.stringify(badPos)}`
      );
    }

    // createPrefab rejects non-finite min_pos / max_pos in region mode
    await assert.rejects(
      () =>
        createPrefab({
          workspace_id: "ws_1",
          name: "BadRegion",
          mode: "region",
          min_pos: [Number.NaN, 0, 0],
          max_pos: [1, 1, 1],
        }),
      /finite/i
    );
    await assert.rejects(
      () =>
        createPrefab({
          workspace_id: "ws_1",
          name: "BadRegionMax",
          mode: "region",
          min_pos: [0, 0, 0],
          max_pos: [1, Infinity, 1],
        }),
      /finite/i
    );

    // Beam optimizer & symmetry endpoints reject non-finite region coordinates
    const badRegion = { min_pos: [0, -Infinity, 0], max_pos: [2, 2, 2] };
    assert.throws(
      () => optimizeBeamsBlueprint("bp_1", { region: badRegion }),
      /finite/i
    );
    assert.throws(
      () => optimizeBeamsWorkspace("ws_1", { region: badRegion }),
      /finite/i
    );
    assert.throws(
      () => auditSymmetryBlueprint("bp_1", { region: badRegion }),
      /finite/i
    );
    assert.throws(
      () => auditSymmetryWorkspace("ws_1", { region: badRegion }),
      /finite/i
    );
    assert.throws(
      () => syncSymmetryWorkspace("ws_1", { region: badRegion }),
      /finite/i
    );

    assert.equal(fetchCalls, 0, "fetch must never be invoked on invalid coordinates");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("Viewport._getTransformedPrefabBounds normalizes half-voxel bounds and matches fallback block bounds with zero flush gap", () => {
  const getBounds = (prefabData, { stampYaw = 0, stampMirrorX = false } = {}) =>
    Viewport.prototype._getTransformedPrefabBounds.call({
      _prefabGhostData: prefabData,
      editConfig: { stampYaw, stampMirrorX },
    });

  // 1. Single 1x1x1 block at (0,0,0): backend emits [-0.5, 0.5]
  const unitFromSummary = getBounds({
    bounds_min: [-0.5, -0.5, -0.5],
    bounds_max: [0.5, 0.5, 0.5],
    blocks: [{ position: [0, 0, 0], rotation_index: 0 }],
  });
  const unitFromFallback = getBounds({
    blocks: [{ position: [0, 0, 0], rotation_index: 0 }],
  });
  assert.deepEqual(unitFromSummary, { min: [0, 0, 0], max: [0, 0, 0] });
  assert.deepEqual(unitFromFallback, unitFromSummary);

  // Flush placement on all 6 faces of hit voxel (10, 20, 30) must sit immediately adjacent (no 1m gap)
  const hit = [10, 20, 30];
  const faces = [
    [1, 0, 0],
    [-1, 0, 0],
    [0, 1, 0],
    [0, -1, 0],
    [0, 0, 1],
    [0, 0, -1],
  ];
  for (const n of faces) {
    const place = [hit[0] + n[0], hit[1] + n[1], hit[2] + n[2]];
    for (let k = 0; k < 3; k += 1) {
      if (n[k] > 0) place[k] -= Math.round(unitFromSummary.min[k]);
      else if (n[k] < 0) place[k] -= Math.round(unitFromSummary.max[k]);
    }
    assert.deepEqual(place, [hit[0] + n[0], hit[1] + n[1], hit[2] + n[2]]);
  }

  // 2. Asymmetric 4m beam along +Z (voxels z=0..3, backend outer bounds [-0.5, -0.5, -0.5]..[0.5, 0.5, 3.5])
  const beamSummary = {
    bounds_min: [-0.5, -0.5, -0.5],
    bounds_max: [0.5, 0.5, 3.5],
  };
  const beamFallback = {
    blocks: [
      {
        position: [0, 0, 0],
        rotation_index: 0,
        local_center: [0, 0, 1.5],
        size_info: [1, 1, 4],
      },
    ],
  };
  for (const stampMirrorX of [false, true]) {
    for (const stampYaw of [0, 1, 2, 3]) {
      const a = getBounds(beamSummary, { stampYaw, stampMirrorX });
      const b = getBounds(beamFallback, { stampYaw, stampMirrorX });
      assert.deepEqual(a, b, `Mismatch for yaw=${stampYaw}, mirrorX=${stampMirrorX}`);
    }
  }

  const beamYaw0 = getBounds(beamSummary, { stampYaw: 0 });
  assert.deepEqual(beamYaw0, { min: [0, 0, 0], max: [0, 0, 3] });
  // Wireframe extent = max - min + 1 = [1, 1, 4]
  assert.deepEqual(
    [0, 1, 2].map((k) => beamYaw0.max[k] - beamYaw0.min[k] + 1),
    [1, 1, 4]
  );

  // Flush placement of 4m beam on -Z face of hit (0,0,10): placeZ = 10 - 1 - 3 = 6 => occupies z=6..9, flush against 10!
  const placeNegZ = 10 - 1 - beamYaw0.max[2];
  assert.equal(placeNegZ, 6);
  assert.equal(placeNegZ + beamYaw0.max[2], 9);

  // Yaw 1 (90° CW): Z=0..3 rotates to +X=0..3
  const beamYaw1 = getBounds(beamSummary, { stampYaw: 1 });
  assert.deepEqual(beamYaw1, { min: [0, 0, 0], max: [3, 0, 0] });

  // Degenerate zero-width bounds stay guarded so max >= min
  const degen = getBounds({
    bounds_min: [0.5, -2.5, 0],
    bounds_max: [0.5, -1.5, 0],
  });
  for (let k = 0; k < 3; k += 1) {
    assert.ok(degen.max[k] >= degen.min[k]);
  }
  assert.equal(degen.min[1], -2);
  assert.equal(degen.max[1], -2);
});

test("Viewport.getConstructLocalXBounds computes exact local X bounds for root beams and rotated sub-constructs", () => {
  const s = Math.SQRT1_2;
  const mockVp = {
    slotCapacity: 2,
    aliveFlags: new Uint8Array([1, 1]),
    constructIndices: new Int32Array([0, 1]),
    // Slot 0: construct 0 asymmetric 4m beam spanning x=0..3 (center x=1.5, bounds [-0.5, 3.5])
    instanceBounds: new Float32Array([
      -0.5, 3.5, -0.5, 0.5, -0.5, 0.5,
      9.5, 10.5, 4.5, 5.5, 16.5, 20.5,
    ]),
    // Slot 1: construct 1 at world (10, 5, 20) rotated +90° Y (local +X -> world -Z),
    // with 4m beam along local X spanning local x=0..3 (local center [1.5, 0, 0] -> world [10, 5, 18.5])
    centers: new Float32Array([1.5, 0, 0, 10, 5, 18.5]),
    extents: new Float32Array([4, 1, 1, 4, 1, 1]),
    quaternions: new Float32Array([0, 0, 0, 1, 0, s, 0, s]),
    constructTransforms: new Map([
      [
        0,
        {
          worldPos: [0, 0, 0],
          worldQuat: [0, 0, 0, 1],
          invWorldQuat: [0, 0, 0, 1],
        },
      ],
      [
        1,
        {
          worldPos: [10, 5, 20],
          worldQuat: [0, s, 0, s],
          invWorldQuat: [0, -s, 0, s],
        },
      ],
    ]),
    _getConstructTransform(ci) {
      return this.constructTransforms.get(ci);
    },
  };

  const b0 = Viewport.prototype.getConstructLocalXBounds.call(mockVp, 0);
  assert.ok(b0);
  assert.ok(Math.abs((b0.minX + b0.maxX) * 0.5 - 1.5) < 1e-6);

  const b1 = Viewport.prototype.getConstructLocalXBounds.call(mockVp, 1);
  assert.ok(b1);
  assert.ok(Math.abs(b1.minX - -0.5) < 1e-5, `Expected minX=-0.5, got ${b1.minX}`);
  assert.ok(Math.abs(b1.maxX - 3.5) < 1e-5, `Expected maxX=3.5, got ${b1.maxX}`);
  assert.ok(Math.abs((b1.minX + b1.maxX) * 0.5 - 1.5) < 1e-5);
});

let passed = 0;
let failed = 0;
for (const { name, fn } of tests) {
  try {
    await fn();
    passed += 1;
    console.log(`PASS  ${name}`);
  } catch (err) {
    failed += 1;
    console.error(`FAIL  ${name}`);
    console.error(err);
  }
}

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) {
  process.exit(1);
}
