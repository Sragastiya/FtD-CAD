import assert from "node:assert/strict";
import {
  DEFAULT_CUTAWAY_STATE,
  clipRayIntervalAgainstPlanes,
  cutawayToFtdClipPlane,
  cutawayToThreeClipPlane,
  normalizeCutawayConfig,
} from "../src/cutaway.js";
import { VoxelRayIndex } from "../src/voxel_dda.js";

const tests = [];

function test(name, fn) {
  tests.push({ name, fn });
}

function dot3(a, b) {
  return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
}

function ftdToThreePoint(p) {
  return [-p[0], p[1], p[2]];
}

function evalPlane(plane, pt) {
  return dot3(plane.normal, pt) + plane.constant;
}

test("normalizeCutawayConfig handles defaults, valid configs, and invalid inputs", () => {
  assert.deepEqual(DEFAULT_CUTAWAY_STATE, {
    enabled: false,
    axis: "x",
    value: 0,
    flip: false,
  });

  assert.deepEqual(normalizeCutawayConfig(null), DEFAULT_CUTAWAY_STATE);
  assert.deepEqual(normalizeCutawayConfig(undefined), DEFAULT_CUTAWAY_STATE);
  assert.deepEqual(normalizeCutawayConfig("invalid"), DEFAULT_CUTAWAY_STATE);

  assert.deepEqual(
    normalizeCutawayConfig({
      enabled: true,
      axis: " Y ",
      value: 12.5,
      flip: true,
    }),
    { enabled: true, axis: "y", value: 12.5, flip: true }
  );

  // Invalid axis, non-finite/boolean/blank values fall back cleanly
  assert.deepEqual(
    normalizeCutawayConfig({
      enabled: 1,
      axis: "w",
      value: Number.NaN,
      flip: 0,
    }),
    { enabled: true, axis: "x", value: 0, flip: false }
  );
  assert.equal(normalizeCutawayConfig({ value: Infinity }).value, 0);
  assert.equal(normalizeCutawayConfig({ value: -Infinity }).value, 0);
  assert.equal(normalizeCutawayConfig({ value: true }).value, 0);
  assert.equal(normalizeCutawayConfig({ value: "" }).value, 0);
  assert.equal(normalizeCutawayConfig({ value: "   " }).value, 0);
  assert.equal(Object.is(normalizeCutawayConfig({ value: -0 }).value, 0), true);
  assert.equal(normalizeCutawayConfig({ value: "-7.25" }).value, -7.25);
});

test("cutawayToFtdClipPlane and cutawayToThreeClipPlane return null when disabled", () => {
  assert.equal(cutawayToFtdClipPlane({ enabled: false, axis: "x", value: 5 }), null);
  assert.equal(cutawayToThreeClipPlane({ enabled: false, axis: "x", value: 5 }), null);
  assert.equal(cutawayToFtdClipPlane(null), null);
  assert.equal(cutawayToThreeClipPlane(undefined), null);
});

test("cutawayToFtdClipPlane & cutawayToThreeClipPlane exact normals, constants, and X-handedness flip", () => {
  // Expected exact planes across all 3 axes and both flip directions
  const cases = [
    {
      cfg: { enabled: true, axis: "x", value: 5, flip: false },
      ftd: { normal: [-1, 0, 0], constant: 5 },
      three: { normal: [1, 0, 0], constant: 5 },
    },
    {
      cfg: { enabled: true, axis: "x", value: 5, flip: true },
      ftd: { normal: [1, 0, 0], constant: -5 },
      three: { normal: [-1, 0, 0], constant: -5 },
    },
    {
      cfg: { enabled: true, axis: "y", value: -3.5, flip: false },
      ftd: { normal: [0, -1, 0], constant: -3.5 },
      three: { normal: [0, -1, 0], constant: -3.5 },
    },
    {
      cfg: { enabled: true, axis: "y", value: -3.5, flip: true },
      ftd: { normal: [0, 1, 0], constant: 3.5 },
      three: { normal: [0, 1, 0], constant: 3.5 },
    },
    {
      cfg: { enabled: true, axis: "z", value: 10, flip: false },
      ftd: { normal: [0, 0, -1], constant: 10 },
      three: { normal: [0, 0, -1], constant: 10 },
    },
    {
      cfg: { enabled: true, axis: "z", value: 10, flip: true },
      ftd: { normal: [0, 0, 1], constant: -10 },
      three: { normal: [0, 0, 1], constant: -10 },
    },
  ];

  const sampleFtdPoints = [
    [0, 0, 0],
    [4, 2, -1],
    [5, -3.5, 10],
    [6, -5, 12],
    [-8, 9, -15],
  ];

  for (const c of cases) {
    const ftdPlane = cutawayToFtdClipPlane(c.cfg);
    const threePlane = cutawayToThreeClipPlane(c.cfg);
    assert.deepEqual(ftdPlane, c.ftd);
    assert.deepEqual(threePlane, c.three);

    // Every concrete FtD point and its X-flipped Three.js image must have identical signed distance!
    const axIdx = c.cfg.axis === "x" ? 0 : c.cfg.axis === "y" ? 1 : 2;
    for (const pFtd of sampleFtdPoints) {
      const pThree = ftdToThreePoint(pFtd);
      const dFtd = evalPlane(ftdPlane, pFtd);
      const dThree = evalPlane(threePlane, pThree);
      assert.ok(
        Math.abs(dFtd - dThree) < 1e-12,
        `Signed distance mismatch for ${JSON.stringify(c.cfg)} at ${pFtd}: ftd=${dFtd}, three=${dThree}`
      );
      const expectedKept = c.cfg.flip
        ? pFtd[axIdx] >= c.cfg.value
        : pFtd[axIdx] <= c.cfg.value;
      assert.equal(dFtd >= 0, expectedKept);
      assert.equal(dThree >= 0, expectedKept);
    }
  }
});

test("clipRayIntervalAgainstPlanes handles intersecting, kept, clipped, multi-plane, and parallel rays", () => {
  // Keep x <= 2  =>  -x + 2 >= 0
  const planeKeepLe2 = { normal: [-1, 0, 0], constant: 2 };

  // 1. Intersecting ray entering kept half-space from x = 10 moving -x
  const enter = clipRayIntervalAgainstPlanes([10, 0, 0], [-1, 0, 0], 0, 20, [planeKeepLe2]);
  assert.deepEqual(enter, [8, 20]);

  // 2. Intersecting ray leaving kept half-space from x = -5 moving +x
  const exit = clipRayIntervalAgainstPlanes([-5, 0, 0], [1, 0, 0], 0, 20, [planeKeepLe2]);
  assert.deepEqual(exit, [0, 7]);

  // 3. Completely kept ray
  const kept = clipRayIntervalAgainstPlanes([-10, 0, 0], [1, 0, 0], 0, 5, [planeKeepLe2]);
  assert.deepEqual(kept, [0, 5]);

  // 4. Completely clipped ray
  const clipped = clipRayIntervalAgainstPlanes([5, 0, 0], [1, 0, 0], 0, 10, [planeKeepLe2]);
  assert.equal(clipped, null);

  // 5. Parallel ray strictly on kept side (x = 1, moving along +Y)
  const parKept = clipRayIntervalAgainstPlanes([1, 0, 0], [0, 1, 0], 0, 10, [planeKeepLe2]);
  assert.deepEqual(parKept, [0, 10]);

  // 6. Parallel ray right on boundary (x = 2, dist0 === 0, moving along +Z)
  const parBoundary = clipRayIntervalAgainstPlanes([2, 0, 0], [0, 0, 1], 1, 8, [planeKeepLe2]);
  assert.deepEqual(parBoundary, [1, 8]);

  // 7. Parallel ray strictly on clipped side (x = 2.001, moving along +Y)
  const parClipped = clipRayIntervalAgainstPlanes([2.001, 0, 0], [0, 1, 0], 0, 10, [planeKeepLe2]);
  assert.equal(parClipped, null);

  // 8. Two planes bracketing a slab: -2 <= x <= 2
  const planeKeepGeNeg2 = { normal: [1, 0, 0], constant: 2 };
  const slab = clipRayIntervalAgainstPlanes(
    [-10, 0, 0],
    [1, 0, 0],
    0,
    30,
    [planeKeepLe2, planeKeepGeNeg2]
  );
  assert.deepEqual(slab, [8, 12]);

  // 9. Empty/null planes and inverted/NaN intervals
  assert.deepEqual(clipRayIntervalAgainstPlanes([0, 0, 0], [1, 0, 0], 2, 5, []), [2, 5]);
  assert.deepEqual(clipRayIntervalAgainstPlanes([0, 0, 0], [1, 0, 0], 2, 5, null), [2, 5]);
  assert.equal(clipRayIntervalAgainstPlanes([0, 0, 0], [1, 0, 0], 5, 2, [planeKeepLe2]), null);
  assert.equal(clipRayIntervalAgainstPlanes([0, 0, 0], [1, 0, 0], Number.NaN, 2, [planeKeepLe2]), null);
});

test("VoxelRayIndex.raycast with clipPlanes skips clipped front wall and hits exposed interior block", () => {
  const index = new VoxelRayIndex();
  index.setConstructs([
    { index: 0, local_position: [0, 0, 0], local_rotation: [0, 0, 0, 1] },
  ]);

  // Slot 0: front armor wall at FtD x = 4 (Three.js x = -4)
  // Slot 1: interior engine block at FtD x = 0 (Three.js x = 0)
  index.addInstance(0, 0, [4, 0, 0], [1, 1, 1], [0, 0, 0, 1]);
  index.addInstance(1, 0, [0, 0, 0], [1, 1, 1], [0, 0, 0, 1]);

  // Camera at FtD x = 10 -> Three.js x = -10, looking in FtD -X -> Three.js +X
  const rayOriginThree = [-10, 0, 0];
  const rayDirThree = [1, 0, 0];

  // Without clipping: hits front wall (slot 0) at x = 4
  const unclipped = index.raycast(rayOriginThree, rayDirThree);
  assert.ok(unclipped);
  assert.equal(unclipped.slotId, 0);
  assert.deepEqual(unclipped.hitVoxel, [4, 0, 0]);
  assert.deepEqual(unclipped.faceNormal, [1, 0, 0]);

  // Cutaway at FtD x = 2 (flip: false => keep x_ftd <= 2): front wall at x=4 is clipped away!
  const plane = cutawayToFtdClipPlane({ enabled: true, axis: "x", value: 2, flip: false });
  const clipped = index.raycast(rayOriginThree, rayDirThree, { clipPlanes: [plane] });
  assert.ok(clipped);
  assert.equal(clipped.slotId, 1);
  assert.deepEqual(clipped.hitVoxel, [0, 0, 0]);
  assert.deepEqual(clipped.faceNormal, [1, 0, 0]);
  assert.ok(Math.abs(clipped.distance - 9.5) < 1e-6);

  // Flip = true (keep x_ftd >= 2): looking from FtD x = -10 (Three x = +10) in FtD +X (Three -X)
  // interior block at x=0 is clipped away, so ray hits front wall at x=4!
  const planeFlipped = cutawayToFtdClipPlane({ enabled: true, axis: "x", value: 2, flip: true });
  const hitFlipped = index.raycast([10, 0, 0], [-1, 0, 0], { clipPlanes: [planeFlipped] });
  assert.ok(hitFlipped);
  assert.equal(hitFlipped.slotId, 0);
  assert.deepEqual(hitFlipped.hitVoxel, [4, 0, 0]);
  assert.deepEqual(hitFlipped.faceNormal, [-1, 0, 0]);
});

test("VoxelRayIndex.raycast with clipPlanes hits straddling multi-voxel beam at cut plane, not clipped front voxel", () => {
  const index = new VoxelRayIndex();
  index.setConstructs([
    { index: 0, local_position: [0, 0, 0], local_rotation: [0, 0, 0, 1] },
  ]);

  // 4m beam along FtD X spanning voxels x = 0, 1, 2, 3 (world bounds [-0.5, 3.5], center x = 1.5, extents [4, 1, 1])
  index.addInstance(0, 0, [1.5, 0, 0], [4, 1, 1], [0, 0, 0, 1]);

  // Camera at FtD x = 10 (Three x = -10), looking in FtD -X (Three +X)
  const rayOriginThree = [-10, 0, 0];
  const rayDirThree = [1, 0, 0];

  // Unclipped hits front voxel [3, 0, 0] at t = 6.5
  const unclipped = index.raycast(rayOriginThree, rayDirThree);
  assert.ok(unclipped);
  assert.equal(unclipped.slotId, 0);
  assert.deepEqual(unclipped.hitVoxel, [3, 0, 0]);
  assert.ok(Math.abs(unclipped.distance - 6.5) < 1e-6);

  // Cutaway keeps x_ftd <= 1.2 => voxels x=2,3 are clipped; ray hits beam AT x = 1.2 (voxel [1, 0, 0], t = 8.8)
  const plane = cutawayToFtdClipPlane({ enabled: true, axis: "x", value: 1.2, flip: false });
  const clipped = index.raycast(rayOriginThree, rayDirThree, { clipPlanes: [plane] });
  assert.ok(clipped);
  assert.equal(clipped.slotId, 0);
  assert.deepEqual(clipped.hitVoxel, [1, 0, 0]);
  assert.deepEqual(clipped.faceNormal, [1, 0, 0]);
  assert.ok(Math.abs(clipped.distance - 8.8) < 1e-5);

  // Cutaway at exact voxel boundary x_ftd <= 1.5 => hits voxel [1, 0, 0] at t = 8.5 (never [2, 0, 0])
  const planeBoundary = cutawayToFtdClipPlane({ enabled: true, axis: "x", value: 1.5, flip: false });
  const clippedBoundary = index.raycast(rayOriginThree, rayDirThree, { clipPlanes: [planeBoundary] });
  assert.ok(clippedBoundary);
  assert.deepEqual(clippedBoundary.hitVoxel, [1, 0, 0]);
  assert.ok(Math.abs(clippedBoundary.distance - 8.5) < 1e-5);
});

test("VoxelRayIndex.raycast never hits blocks strictly on the clipped-away side (including boundary grazing)", () => {
  const index = new VoxelRayIndex();
  index.setConstructs([
    { index: 0, local_position: [0, 0, 0], local_rotation: [0, 0, 0, 1] },
  ]);

  // Block at y = 2 (spans y in [1.5, 2.5])
  index.addInstance(0, 0, [0, 2, 0], [1, 1, 1], [0, 0, 0, 1]);

  // Keep y <= 1.5 (block at y=2 is completely clipped, touching plane at y=1.5 with zero volume)
  const plane = cutawayToFtdClipPlane({ enabled: true, axis: "y", value: 1.5, flip: false });

  // Ray from below (y = -5 looking +Y)
  assert.equal(index.raycast([0, -5, 0], [0, 1, 0], { clipPlanes: [plane] }), null);
  // Ray from above (y = 10 looking -Y)
  assert.equal(index.raycast([0, 10, 0], [0, -1, 0], { clipPlanes: [plane] }), null);

  // Add a kept block at y = 0; ray from below hits y = 0, ray from above also skips y=2 and hits y = 0
  index.addInstance(1, 0, [0, 0, 0], [1, 1, 1], [0, 0, 0, 1]);
  const fromAbove = index.raycast([0, 10, 0], [0, -1, 0], { clipPlanes: [plane] });
  assert.ok(fromAbove);
  assert.equal(fromAbove.slotId, 1);
  assert.deepEqual(fromAbove.hitVoxel, [0, 0, 0]);
});

test("VoxelRayIndex.raycast with clipPlanes works on rotated & translated sub-constructs", () => {
  const index = new VoxelRayIndex();
  // Sub-construct 1 translated to FtD (0, 0, 10), rotated +90 deg around Y (local +X -> world -Z, local +Z -> world +X)
  const s = Math.SQRT1_2;
  index.setConstructs([
    { index: 0, local_position: [0, 0, 0], local_rotation: [0, 0, 0, 1] },
    { index: 1, parent_index: 0, local_position: [0, 0, 10], local_rotation: [0, s, 0, s] },
  ]);

  // Block A on sub-construct 1 at local (0, 0, 3) => world FtD (3, 0, 10)
  // Block B on sub-construct 1 at local (0, 0, 0) => world FtD (0, 0, 10)
  index.addInstance(0, 1, [3, 0, 10], [1, 1, 1], [0, s, 0, s]);
  index.addInstance(1, 1, [0, 0, 10], [1, 1, 1], [0, s, 0, s]);

  // Ray from FtD (10, 0, 10) (Three (-10, 0, 10)) toward FtD -X (Three +X)
  const plane = cutawayToFtdClipPlane({ enabled: true, axis: "x", value: 1.5, flip: false });
  const hit = index.raycast([-10, 0, 10], [1, 0, 0], { clipPlanes: [plane] });
  assert.ok(hit);
  assert.equal(hit.constructIndex, 1);
  assert.equal(hit.slotId, 1);
  assert.deepEqual(hit.hitVoxel, [0, 0, 0]);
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
console.log(`\nCutaway tests: ${passed} passed, ${failed} failed.`);
if (failed > 0) {
  process.exit(1);
}
