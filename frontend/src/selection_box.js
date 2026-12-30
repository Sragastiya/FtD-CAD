export const SELECTION_BOX_MAX_COORD = 2000;

export const SELECTION_BOX_FACES = Object.freeze([
  Object.freeze({ id: "+x", axis: 0, sign: 1, color: 0xf87171, label: "+X" }),
  Object.freeze({ id: "-x", axis: 0, sign: -1, color: 0xf87171, label: "-X" }),
  Object.freeze({ id: "+y", axis: 1, sign: 1, color: 0x4ade80, label: "+Y" }),
  Object.freeze({ id: "-y", axis: 1, sign: -1, color: 0x4ade80, label: "-Y" }),
  Object.freeze({ id: "+z", axis: 2, sign: 1, color: 0x60a5fa, label: "+Z" }),
  Object.freeze({ id: "-z", axis: 2, sign: -1, color: 0x60a5fa, label: "-Z" }),
]);

export const SELECTION_BOX_FACE_BY_ID = new Map(
  SELECTION_BOX_FACES.map((f) => [f.id, f])
);

function clampIntCoord(v, fallback = 0) {
  if (typeof v === "boolean" || v === null || v === "") return fallback;
  const n = Number(v);
  if (!Number.isFinite(n)) return fallback;
  return Math.max(
    -SELECTION_BOX_MAX_COORD,
    Math.min(SELECTION_BOX_MAX_COORD, Math.round(n))
  );
}

export function normalizeBox(cornerA, cornerB = null) {
  if (!Array.isArray(cornerA) || cornerA.length < 3) return null;
  const cB = Array.isArray(cornerB) && cornerB.length >= 3 ? cornerB : cornerA;
  const ax = clampIntCoord(cornerA[0]);
  const ay = clampIntCoord(cornerA[1]);
  const az = clampIntCoord(cornerA[2]);
  const bx = clampIntCoord(cB[0], ax);
  const by = clampIntCoord(cB[1], ay);
  const bz = clampIntCoord(cB[2], az);

  const min = [Math.min(ax, bx), Math.min(ay, by), Math.min(az, bz)];
  const max = [Math.max(ax, bx), Math.max(ay, by), Math.max(az, bz)];
  const size = [
    max[0] - min[0] + 1,
    max[1] - min[1] + 1,
    max[2] - min[2] + 1,
  ];
  const volume = size[0] * size[1] * size[2];
  return { min, max, size, volume };
}

/**
 * Moves a single face (+x/-x/+y/-y/+z/-z) along its signed outward normal by `outwardDelta`
 * integer meters (positive expands outward, negative shrinks inward).
 * Clamps so min[axis] <= max[axis] (minimum 1m thickness, never inverting).
 */
export function extendBoxFace(box, faceId, outwardDelta) {
  const norm = normalizeBox(box?.min || box?.cornerA, box?.max || box?.cornerB);
  const face = SELECTION_BOX_FACE_BY_ID.get(faceId);
  if (!norm || !face) return norm;
  const step = Number.isFinite(Number(outwardDelta))
    ? Math.round(Number(outwardDelta))
    : 0;
  if (step === 0) return norm;

  const min = norm.min.slice();
  const max = norm.max.slice();
  const ax = face.axis;

  if (face.sign > 0) {
    max[ax] = Math.max(
      min[ax],
      Math.min(SELECTION_BOX_MAX_COORD, max[ax] + step)
    );
  } else {
    min[ax] = Math.min(
      max[ax],
      Math.max(-SELECTION_BOX_MAX_COORD, min[ax] - step)
    );
  }
  return normalizeBox(min, max);
}

/**
 * Translates both min and max together by integer [dx, dy, dz] while preserving
 * exact box dimensions when hitting coordinate bounds.
 */
export function translateBox(box, deltaVec) {
  const norm = normalizeBox(box?.min || box?.cornerA, box?.max || box?.cornerB);
  if (!norm || !Array.isArray(deltaVec) || deltaVec.length < 3) return norm;

  const min = norm.min.slice();
  const max = norm.max.slice();
  const lim = SELECTION_BOX_MAX_COORD;

  for (let i = 0; i < 3; i += 1) {
    let d = Number.isFinite(Number(deltaVec[i])) ? Math.round(Number(deltaVec[i])) : 0;
    if (d > 0 && max[i] + d > lim) {
      d = lim - max[i];
    } else if (d < 0 && min[i] + d < -lim) {
      d = -lim - min[i];
    }
    min[i] += d;
    max[i] += d;
  }

  return normalizeBox(min, max);
}

/**
 * Nudges the selection box by 1m (plain) or 5m (Shift) in response to Arrow / Page keys.
 * - ArrowLeft / ArrowRight -> ±axes.right
 * - ArrowUp / ArrowDown -> ±axes.forward (or ±axes.up when `alt` is held)
 * - PageUp / PageDown -> ±axes.up
 */
export function nudgeBoxByArrowKey(
  box,
  code,
  { shift = false, alt = false } = {},
  axes = { forward: [0, 0, 1], right: [1, 0, 0], up: [0, 1, 0] }
) {
  const norm = normalizeBox(box?.min || box?.cornerA, box?.max || box?.cornerB);
  if (!norm || !code) return null;
  const step = shift ? 5 : 1;

  let dirVec = null;
  let sign = 0;

  if (code === "ArrowRight") {
    dirVec = axes.right;
    sign = 1;
  } else if (code === "ArrowLeft") {
    dirVec = axes.right;
    sign = -1;
  } else if (code === "ArrowUp") {
    dirVec = alt ? axes.up : axes.forward;
    sign = 1;
  } else if (code === "ArrowDown") {
    dirVec = alt ? axes.up : axes.forward;
    sign = -1;
  } else if (code === "PageUp") {
    dirVec = axes.up;
    sign = 1;
  } else if (code === "PageDown") {
    dirVec = axes.up;
    sign = -1;
  } else {
    return null;
  }

  if (!Array.isArray(dirVec) || dirVec.length < 3) return null;
  return translateBox(norm, [
    dirVec[0] * sign * step,
    dirVec[1] * sign * step,
    dirVec[2] * sign * step,
  ]);
}

/**
 * Picks the initial LMB hold-drag anchor voxel based on the active CAD tool:
 * - Place: adjacent empty voxel (`placePosition`) for layering new armor/hull.
 * - Delete / Paint / Select / Box Delete / Box Select: existing hit block (`hitPosition`).
 */
export function resolveDragAnchorFromTool(tool, target) {
  if (!target || typeof target !== "object") return null;
  const useAdjacent = tool === "place" || tool === "box_fill" || tool === "box_hollow";
  const picked = useAdjacent
    ? target.placePosition || target.hitPosition
    : target.hitPosition || target.placePosition;
  if (!Array.isArray(picked) || picked.length < 3) return null;
  return [
    clampIntCoord(picked[0]),
    clampIntCoord(picked[1]),
    clampIntCoord(picked[2]),
  ];
}
