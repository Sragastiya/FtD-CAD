/**
 * Pure 3D Live Section Cutaway math & FtD <-> Three.js clip-plane conversions (D21).
 *
 * Coordinate conventions (locked to tier1-contract.md & viewport.js):
 *   FtD -> Three: x_three = -x_ftd, y_three = y_ftd, z_three = z_ftd
 *   Three -> FtD: x_ftd = -x_three, y_ftd = y_three, z_ftd = z_three
 *
 * Half-space convention (matching Three.js THREE.Plane clippingPlanes):
 *   A point p is KEPT iff dot(normal, p) + constant >= 0.
 *   Points with dot(normal, p) + constant < 0 are CLIPPED away.
 */

export const DEFAULT_CUTAWAY_STATE = Object.freeze({
  enabled: false,
  axis: "x",
  value: 0,
  flip: false,
});

const VALID_AXES = new Set(["x", "y", "z"]);
const AXIS_INDEX = { x: 0, y: 1, z: 2 };
const PARALLEL_EPS = 1e-12;

function normalizeZero(n) {
  return n === 0 ? 0 : n;
}

function parseFiniteNumber(raw, fallback) {
  if (typeof raw === "boolean" || raw === null || raw === undefined) {
    return fallback;
  }
  if (typeof raw === "string" && raw.trim() === "") {
    return fallback;
  }
  const num = Number(raw);
  if (!Number.isFinite(num)) {
    return fallback;
  }
  return normalizeZero(num);
}

/**
 * Normalize and validate a cutaway configuration object.
 *
 * @param {object | null | undefined} cfg
 * @returns {{ enabled: boolean, axis: "x"|"y"|"z", value: number, flip: boolean }}
 */
export function normalizeCutawayConfig(cfg) {
  if (!cfg || typeof cfg !== "object") {
    return { ...DEFAULT_CUTAWAY_STATE };
  }
  const rawAxis =
    typeof cfg.axis === "string" ? cfg.axis.trim().toLowerCase() : "";
  const axis = VALID_AXES.has(rawAxis) ? rawAxis : DEFAULT_CUTAWAY_STATE.axis;
  const value = parseFiniteNumber(cfg.value, DEFAULT_CUTAWAY_STATE.value);
  return {
    enabled: Boolean(cfg.enabled),
    axis,
    value,
    flip: Boolean(cfg.flip),
  };
}

/**
 * Convert a cutaway configuration into an FtD world-space clipping plane
 * `{ normal: [nx, ny, nz], constant }` where `dot(normal, p_ftd) + constant >= 0` is KEPT.
 * Returns `null` when cutaway is disabled.
 *
 * - `flip === false`: keep `coord_ftd <= value`  <=>  `-coord_ftd + value >= 0`
 * - `flip === true`:  keep `coord_ftd >= value`  <=>  `+coord_ftd - value >= 0`
 *
 * @param {object | null | undefined} cfg
 * @returns {{ normal: [number, number, number], constant: number } | null}
 */
export function cutawayToFtdClipPlane(cfg) {
  const norm = normalizeCutawayConfig(cfg);
  if (!norm.enabled) return null;

  const axIdx = AXIS_INDEX[norm.axis];
  const normal = [0, 0, 0];
  if (norm.flip) {
    normal[axIdx] = 1;
    return {
      normal,
      constant: normalizeZero(-norm.value),
    };
  }
  normal[axIdx] = -1;
  return {
    normal,
    constant: normalizeZero(norm.value),
  };
}

/**
 * Convert a cutaway configuration into a Three.js world-space clipping plane
 * `{ normal: [nx, ny, nz], constant }` where `dot(normal, p_three) + constant >= 0` is KEPT.
 * Accounts for the X-axis handedness flip (`x_three = -x_ftd`, `y_three = y_ftd`, `z_three = z_ftd`).
 * Returns `null` when cutaway is disabled.
 *
 * @param {object | null | undefined} cfg
 * @returns {{ normal: [number, number, number], constant: number } | null}
 */
export function cutawayToThreeClipPlane(cfg) {
  const ftdPlane = cutawayToFtdClipPlane(cfg);
  if (!ftdPlane) return null;

  return {
    normal: [
      normalizeZero(-ftdPlane.normal[0]),
      normalizeZero(ftdPlane.normal[1]),
      normalizeZero(ftdPlane.normal[2]),
    ],
    constant: ftdPlane.constant,
  };
}

/**
 * Clip a ray interval `[tMin, tMax]` in FtD world coordinates against an array of
 * FtD world-space half-space clip planes `{ normal: [nx, ny, nz], constant }`.
 * Keeps the sub-interval where `dot(normal, origin + t * dir) + constant >= 0` for all planes.
 *
 * @param {number[] | ArrayLike<number>} originFtd
 * @param {number[] | ArrayLike<number>} dirFtd
 * @param {number} tMin
 * @param {number} tMax
 * @param {Array<{ normal: number[], constant: number }> | null | undefined} ftdPlanes
 * @returns {[number, number] | null}
 */
export function clipRayIntervalAgainstPlanes(
  originFtd,
  dirFtd,
  tMin,
  tMax,
  ftdPlanes
) {
  let lo = Number(tMin);
  let hi = Number(tMax);
  if (Number.isNaN(lo) || Number.isNaN(hi) || lo > hi) {
    return null;
  }
  if (!Array.isArray(ftdPlanes) || ftdPlanes.length === 0) {
    return [lo, hi];
  }

  const ox = Number(originFtd?.[0]) || 0;
  const oy = Number(originFtd?.[1]) || 0;
  const oz = Number(originFtd?.[2]) || 0;
  const dx = Number(dirFtd?.[0]) || 0;
  const dy = Number(dirFtd?.[1]) || 0;
  const dz = Number(dirFtd?.[2]) || 0;

  for (let i = 0; i < ftdPlanes.length; i += 1) {
    const plane = ftdPlanes[i];
    if (!plane || !Array.isArray(plane.normal) || plane.normal.length < 3) {
      continue;
    }
    const nx = Number(plane.normal[0]);
    const ny = Number(plane.normal[1]);
    const nz = Number(plane.normal[2]);
    const d = Number(plane.constant);
    if (
      !Number.isFinite(nx) ||
      !Number.isFinite(ny) ||
      !Number.isFinite(nz) ||
      !Number.isFinite(d)
    ) {
      continue;
    }

    const dist0 = nx * ox + ny * oy + nz * oz + d;
    const denom = nx * dx + ny * dy + nz * dz;

    if (Math.abs(denom) < PARALLEL_EPS) {
      if (dist0 < 0) {
        return null;
      }
      continue;
    }

    const tHit = -dist0 / denom;
    if (denom > 0) {
      if (tHit > lo) lo = tHit;
    } else if (tHit < hi) {
      hi = tHit;
    }

    if (lo > hi) {
      return null;
    }
  }

  return [lo, hi];
}
