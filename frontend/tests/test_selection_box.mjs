import assert from "node:assert/strict";
import {
  SELECTION_BOX_FACES,
  SELECTION_BOX_MAX_COORD,
  extendBoxFace,
  normalizeBox,
  nudgeBoxByArrowKey,
  resolveDragAnchorFromTool,
  translateBox,
} from "../src/selection_box.js";

const tests = [];
function test(name, fn) {
  tests.push({ name, fn });
}

test("normalizeBox orders corners, computes size/volume, and clamps finite coordinates", () => {
  const b = normalizeBox([4, -2, 10], [1, 3, 10]);
  assert.deepEqual(b.min, [1, -2, 10]);
  assert.deepEqual(b.max, [4, 3, 10]);
  assert.deepEqual(b.size, [4, 6, 1]);
  assert.equal(b.volume, 24);

  const clamped = normalizeBox([-99999, Number.NaN, 5], [99999, 2, 5]);
  assert.deepEqual(clamped.min, [-SELECTION_BOX_MAX_COORD, 0, 5]);
  assert.deepEqual(clamped.max, [SELECTION_BOX_MAX_COORD, 2, 5]);
  assert.equal(normalizeBox(null), null);
});

test("extendBoxFace extends and shrinks all 6 faces without inverting below 1m thickness", () => {
  assert.equal(SELECTION_BOX_FACES.length, 6);
  const base = normalizeBox([0, 0, 0], [2, 2, 2]);

  const expPosX = extendBoxFace(base, "+x", 3);
  assert.deepEqual(expPosX.min, [0, 0, 0]);
  assert.deepEqual(expPosX.max, [5, 2, 2]);

  const expNegX = extendBoxFace(base, "-x", 2);
  assert.deepEqual(expNegX.min, [-2, 0, 0]);
  assert.deepEqual(expNegX.max, [2, 2, 2]);

  // Shrinking past opposite face clamps at 1m thickness
  const shrinkPosY = extendBoxFace(base, "+y", -10);
  assert.deepEqual(shrinkPosY.min, [0, 0, 0]);
  assert.deepEqual(shrinkPosY.max, [2, 0, 2]);
  assert.equal(shrinkPosY.size[1], 1);

  const shrinkNegZ = extendBoxFace(base, "-z", -10);
  assert.deepEqual(shrinkNegZ.min, [0, 0, 2]);
  assert.deepEqual(shrinkNegZ.max, [2, 2, 2]);
  assert.equal(shrinkNegZ.size[2], 1);
});

test("translateBox preserves exact box dimensions at coordinate boundaries", () => {
  const box = normalizeBox([1995, 0, -1998], [1998, 3, -1995]);
  const movedRight = translateBox(box, [10, 2, 0]);
  assert.deepEqual(movedRight.max, [2000, 5, -1995]);
  assert.deepEqual(movedRight.min, [1997, 2, -1998]);
  assert.deepEqual(movedRight.size, box.size);

  const movedNeg = translateBox(box, [0, 0, -10]);
  assert.deepEqual(movedNeg.min, [1995, 0, -2000]);
  assert.deepEqual(movedNeg.max, [1998, 3, -1997]);
  assert.deepEqual(movedNeg.size, box.size);
});

test("nudgeBoxByArrowKey supports 1m plain, 5m with Shift, and vertical Alt+Arrow / PageUp/PageDown", () => {
  const box = normalizeBox([0, 0, 0], [1, 1, 1]);
  const axes = { forward: [0, 0, 1], right: [1, 0, 0], up: [0, 1, 0] };

  assert.deepEqual(nudgeBoxByArrowKey(box, "ArrowRight", {}, axes).min, [1, 0, 0]);
  assert.deepEqual(nudgeBoxByArrowKey(box, "ArrowRight", { shift: true }, axes).min, [5, 0, 0]);
  assert.deepEqual(nudgeBoxByArrowKey(box, "ArrowLeft", { shift: true }, axes).min, [-5, 0, 0]);
  assert.deepEqual(nudgeBoxByArrowKey(box, "ArrowUp", {}, axes).min, [0, 0, 1]);
  assert.deepEqual(nudgeBoxByArrowKey(box, "ArrowDown", { shift: true }, axes).min, [0, 0, -5]);
  assert.deepEqual(nudgeBoxByArrowKey(box, "ArrowUp", { alt: true }, axes).min, [0, 1, 0]);
  assert.deepEqual(nudgeBoxByArrowKey(box, "ArrowDown", { alt: true, shift: true }, axes).min, [0, -5, 0]);
  assert.deepEqual(nudgeBoxByArrowKey(box, "PageUp", {}, axes).min, [0, 1, 0]);
  assert.deepEqual(nudgeBoxByArrowKey(box, "PageDown", { shift: true }, axes).min, [0, -5, 0]);
  assert.equal(nudgeBoxByArrowKey(box, "KeyW", {}, axes), null);
});

test("resolveDragAnchorFromTool anchors Place to adjacent voxel and Delete/Paint/Select to hit block", () => {
  const target = { hitPosition: [2, 3, 4], placePosition: [2, 4, 4] };
  assert.deepEqual(resolveDragAnchorFromTool("place", target), [2, 4, 4]);
  assert.deepEqual(resolveDragAnchorFromTool("box_fill", target), [2, 4, 4]);
  assert.deepEqual(resolveDragAnchorFromTool("box_hollow", target), [2, 4, 4]);
  assert.deepEqual(resolveDragAnchorFromTool("delete", target), [2, 3, 4]);
  assert.deepEqual(resolveDragAnchorFromTool("paint", target), [2, 3, 4]);
  assert.deepEqual(resolveDragAnchorFromTool("select", target), [2, 3, 4]);
  assert.deepEqual(resolveDragAnchorFromTool("box_select", target), [2, 3, 4]);
  assert.equal(resolveDragAnchorFromTool("place", null), null);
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
console.log(`\nSelection box tests: ${passed} passed, ${failed} failed.`);
if (failed > 0) {
  process.exit(1);
}
