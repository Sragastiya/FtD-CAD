export const BUILD_MODE_STORAGE_KEY = "ftd_cad_build_mode_v1";
export const BUILD_MODE_SCHEMA_VERSION = 1;

export const BUILD_TARGETING_MODES = Object.freeze(["mouse", "keyboard"]);

export const BUILD_MODE_LIMITS = Object.freeze({
  cursorOrbitDistance: Object.freeze({ min: 4, max: 80, default: 14 }),
  keyboardFastStride: Object.freeze({ min: 2, max: 10, default: 4 }),
  maxDeltaPx: Object.freeze({ min: 40, max: 600, default: 180 }),
  maxCoord: 2000,
});

export const DEFAULT_BUILD_MODE_STATE = Object.freeze({
  targetingMode: "mouse",
  cursorOrbitDistance: BUILD_MODE_LIMITS.cursorOrbitDistance.default,
  keyboardFastStride: BUILD_MODE_LIMITS.keyboardFastStride.default,
  maxDeltaPx: BUILD_MODE_LIMITS.maxDeltaPx.default,
});

function clampFinite(value, min, max, fallback) {
  if (typeof value === "boolean" || value === null || value === "") {
    return fallback;
  }
  const n = Number(value);
  if (!Number.isFinite(n)) return fallback;
  return Math.max(min, Math.min(max, n));
}

export function clampPointerLockDelta(dx, dy, maxDeltaPx = BUILD_MODE_LIMITS.maxDeltaPx.default) {
  const limit = clampFinite(
    maxDeltaPx,
    BUILD_MODE_LIMITS.maxDeltaPx.min,
    BUILD_MODE_LIMITS.maxDeltaPx.max,
    BUILD_MODE_LIMITS.maxDeltaPx.default
  );
  const rx = Number(dx);
  const ry = Number(dy);
  if (!Number.isFinite(rx) || !Number.isFinite(ry)) {
    return { dx: 0, dy: 0, spiked: true };
  }
  // Drop extreme Chromium/Linux pointer-lock acquisition jump spikes cleanly
  if (Math.abs(rx) > limit * 2.5 || Math.abs(ry) > limit * 2.5) {
    return { dx: 0, dy: 0, spiked: true };
  }
  return {
    dx: Math.max(-limit, Math.min(limit, rx)),
    dy: Math.max(-limit, Math.min(limit, ry)),
    spiked: Math.abs(rx) > limit || Math.abs(ry) > limit,
  };
}

function quatRotateVec(q, v) {
  const qx = Number(q?.[0]) || 0;
  const qy = Number(q?.[1]) || 0;
  const qz = Number(q?.[2]) || 0;
  const qw = Number.isFinite(Number(q?.[3])) ? Number(q[3]) : 1;
  const [vx, vy, vz] = v;
  const tx = 2 * (qy * vz - qz * vy);
  const ty = 2 * (qz * vx - qx * vz);
  const tz = 2 * (qx * vy - qy * vx);
  return [
    vx + qw * tx + (qy * tz - qz * ty),
    vy + qw * ty + (qz * tx - qx * tz),
    vz + qw * tz + (qx * ty - qy * tx),
  ];
}

function snapMaskedCardinal(dir, blockedAxisIndex = -1) {
  let bestIdx = -1;
  let bestMag = -1;
  for (let i = 0; i < 3; i += 1) {
    if (i === blockedAxisIndex) continue;
    const mag = Math.abs(dir[i]);
    if (mag > bestMag) {
      bestMag = mag;
      bestIdx = i;
    }
  }
  if (bestIdx < 0) {
    bestIdx = blockedAxisIndex === 0 ? 1 : 0;
  }
  const sign = dir[bestIdx] >= 0 ? 1 : -1;
  const out = [0, 0, 0];
  out[bestIdx] = sign;
  return { vec: out, axisIndex: bestIdx };
}

/**
 * Computes 3 mutually orthogonal unit cardinal axes (`forward`, `right`, `up`)
 * in the active construct's local FtD integer grid from Three.js camera vectors
 * and the construct's inverse world quaternion (FtD coordinates, S = diag(-1, 1, 1)).
 */
export function computeCameraRelativeStepAxes(
  camForwardThree,
  camRightThree,
  camUpThree = [0, 1, 0],
  constructInvWorldQuat = [0, 0, 0, 1]
) {
  const fx = Number(camForwardThree?.[0]) || 0;
  const fy = Number(camForwardThree?.[1]) || 0;
  const fz = Number(camForwardThree?.[2]) || -1;

  // Project camera forward horizontally; fall back to ±camUpThree near ±90° pitch
  let horizFwdThree = [fx, 0, fz];
  if (Math.hypot(horizFwdThree[0], horizFwdThree[2]) < 1e-3) {
    const ux = Number(camUpThree?.[0]) || 0;
    const uz = Number(camUpThree?.[2]) || 0;
    const sign = fy < 0 ? 1 : -1;
    horizFwdThree = [ux * sign, 0, uz * sign];
    if (Math.hypot(horizFwdThree[0], horizFwdThree[2]) < 1e-3) {
      horizFwdThree = [0, 0, 1];
    }
  }

  let rx = Number(camRightThree?.[0]) || 0;
  let rz = Number(camRightThree?.[2]) || 0;
  let horizRightThree = [rx, 0, rz];
  if (Math.hypot(horizRightThree[0], horizRightThree[2]) < 1e-3) {
    // Three.js right-handed forward x up(0,1,0) = (-fz, 0, fx)
    horizRightThree = [-horizFwdThree[2], 0, horizFwdThree[0]];
  }

  // Convert Three.js world directions to FtD world directions via S = diag(-1, 1, 1),
  // then rotate into active construct's local FtD grid.
  const fwdLocal = quatRotateVec(constructInvWorldQuat, [
    -horizFwdThree[0],
    horizFwdThree[1],
    horizFwdThree[2],
  ]);
  const rightLocal = quatRotateVec(constructInvWorldQuat, [
    -horizRightThree[0],
    horizRightThree[1],
    horizRightThree[2],
  ]);
  const upLocal = quatRotateVec(constructInvWorldQuat, [0, 1, 0]);

  // Snap dominant horizontal axis first, mask it for the second, then use remaining axis for up
  const fwdPeak = Math.max(Math.abs(fwdLocal[0]), Math.abs(fwdLocal[1]), Math.abs(fwdLocal[2]));
  const rightPeak = Math.max(
    Math.abs(rightLocal[0]),
    Math.abs(rightLocal[1]),
    Math.abs(rightLocal[2])
  );

  let fwdSnap;
  let rightSnap;
  if (fwdPeak >= rightPeak) {
    fwdSnap = snapMaskedCardinal(fwdLocal, -1);
    rightSnap = snapMaskedCardinal(rightLocal, fwdSnap.axisIndex);
  } else {
    rightSnap = snapMaskedCardinal(rightLocal, -1);
    fwdSnap = snapMaskedCardinal(fwdLocal, rightSnap.axisIndex);
  }

  const upAxisIdx = 3 - fwdSnap.axisIndex - rightSnap.axisIndex;
  const upSign = upLocal[upAxisIdx] >= 0 ? 1 : -1;
  const upVec = [0, 0, 0];
  upVec[upAxisIdx] = upSign;

  return {
    forward: fwdSnap.vec,
    right: rightSnap.vec,
    up: upVec,
  };
}

export function stepKeyboardCursor(cursor, axes, dirFlags, stride = 1) {
  const cx = Math.round(Number(cursor?.[0]) || 0);
  const cy = Math.round(Number(cursor?.[1]) || 0);
  const cz = Math.round(Number(cursor?.[2]) || 0);
  const s = Math.max(1, Math.min(20, Math.round(Number(stride) || 1)));
  const fwd = Number(dirFlags?.forward) || 0;
  const right = Number(dirFlags?.right) || 0;
  const up = Number(dirFlags?.up) || 0;

  let nx =
    cx +
    (axes.forward[0] * fwd + axes.right[0] * right + axes.up[0] * up) * s;
  let ny =
    cy +
    (axes.forward[1] * fwd + axes.right[1] * right + axes.up[1] * up) * s;
  let nz =
    cz +
    (axes.forward[2] * fwd + axes.right[2] * right + axes.up[2] * up) * s;

  const lim = BUILD_MODE_LIMITS.maxCoord;
  nx = Math.max(-lim, Math.min(lim, Math.round(nx)));
  ny = Math.max(-lim, Math.min(lim, Math.round(ny)));
  nz = Math.max(-lim, Math.min(lim, Math.round(nz)));
  return [nx, ny, nz];
}

export function sanitizeBuildModeState(raw) {
  const src = raw && typeof raw === "object" && !Array.isArray(raw) ? raw : {};
  const targetingMode =
    typeof src.targetingMode === "string" &&
    BUILD_TARGETING_MODES.includes(src.targetingMode)
      ? src.targetingMode
      : DEFAULT_BUILD_MODE_STATE.targetingMode;

  const cursorOrbitDistance = Number(
    clampFinite(
      src.cursorOrbitDistance,
      BUILD_MODE_LIMITS.cursorOrbitDistance.min,
      BUILD_MODE_LIMITS.cursorOrbitDistance.max,
      DEFAULT_BUILD_MODE_STATE.cursorOrbitDistance
    ).toFixed(1)
  );

  const keyboardFastStride = Math.round(
    clampFinite(
      src.keyboardFastStride,
      BUILD_MODE_LIMITS.keyboardFastStride.min,
      BUILD_MODE_LIMITS.keyboardFastStride.max,
      DEFAULT_BUILD_MODE_STATE.keyboardFastStride
    )
  );

  const maxDeltaPx = Math.round(
    clampFinite(
      src.maxDeltaPx,
      BUILD_MODE_LIMITS.maxDeltaPx.min,
      BUILD_MODE_LIMITS.maxDeltaPx.max,
      DEFAULT_BUILD_MODE_STATE.maxDeltaPx
    )
  );

  return {
    targetingMode,
    cursorOrbitDistance,
    keyboardFastStride,
    maxDeltaPx,
    pointerLocked: false,
    buildLockActive: false,
  };
}

function getStorageSafe(storageOverride = undefined) {
  if (storageOverride !== undefined) return storageOverride;
  try {
    if (typeof window !== "undefined" && window.localStorage) {
      return window.localStorage;
    }
  } catch {
    return null;
  }
  return null;
}

export class BuildModeManager {
  constructor({ storage = undefined } = {}) {
    this._storage = getStorageSafe(storage);
    this._listeners = new Set();
    this._state = sanitizeBuildModeState(DEFAULT_BUILD_MODE_STATE);
    this.load();
  }

  getState() {
    return { ...this._state };
  }

  subscribe(listener) {
    if (typeof listener !== "function") return () => {};
    this._listeners.add(listener);
    return () => {
      this._listeners.delete(listener);
    };
  }

  _emit(reason = "change") {
    const snap = this.getState();
    for (const listener of this._listeners) {
      try {
        listener(snap, reason);
      } catch (err) {
        console.error("BuildModeManager listener error:", err);
      }
    }
  }

  exportPersistedConfig() {
    return {
      version: BUILD_MODE_SCHEMA_VERSION,
      targetingMode: this._state.targetingMode,
      cursorOrbitDistance: this._state.cursorOrbitDistance,
      keyboardFastStride: this._state.keyboardFastStride,
      maxDeltaPx: this._state.maxDeltaPx,
    };
  }

  load() {
    if (!this._storage) return false;
    try {
      const rawText = this._storage.getItem(BUILD_MODE_STORAGE_KEY);
      if (!rawText) return false;
      const parsed = JSON.parse(rawText);
      if (
        !parsed ||
        typeof parsed !== "object" ||
        Array.isArray(parsed) ||
        (parsed.version !== undefined && parsed.version !== BUILD_MODE_SCHEMA_VERSION)
      ) {
        return false;
      }
      this._state = sanitizeBuildModeState(parsed);
      return true;
    } catch {
      return false;
    }
  }

  save() {
    if (!this._storage) return false;
    try {
      this._storage.setItem(
        BUILD_MODE_STORAGE_KEY,
        JSON.stringify(this.exportPersistedConfig())
      );
      return true;
    } catch {
      return false;
    }
  }

  setTargetingMode(mode) {
    if (typeof mode !== "string" || !BUILD_TARGETING_MODES.includes(mode)) {
      return false;
    }
    if (mode === this._state.targetingMode) return false;
    this._state.targetingMode = mode;
    this.save();
    this._emit("targetingMode");
    return true;
  }

  toggleTargetingMode() {
    const next = this._state.targetingMode === "mouse" ? "keyboard" : "mouse";
    this.setTargetingMode(next);
    return next;
  }

  setCursorOrbitDistance(distance) {
    const next = Number(
      clampFinite(
        distance,
        BUILD_MODE_LIMITS.cursorOrbitDistance.min,
        BUILD_MODE_LIMITS.cursorOrbitDistance.max,
        this._state.cursorOrbitDistance
      ).toFixed(1)
    );
    if (next === this._state.cursorOrbitDistance) return false;
    this._state.cursorOrbitDistance = next;
    this.save();
    this._emit("cursorOrbitDistance");
    return true;
  }

  setPointerLocked(locked) {
    const next = Boolean(locked);
    if (next === this._state.pointerLocked) return false;
    this._state.pointerLocked = next;
    if (next) {
      this._state.buildLockActive = true;
    }
    this._emit("pointerLocked");
    return true;
  }

  setBuildLockActive(active) {
    const next = Boolean(active);
    if (next === this._state.buildLockActive) return false;
    this._state.buildLockActive = next;
    this._emit("buildLockActive");
    return true;
  }
}
