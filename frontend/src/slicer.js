const AXIS_INDEX = { x: 0, y: 1, z: 2 };
const SLICE_EPS = 1e-3;

/**
 * Precomputes oriented world-space AABBs in native FtD coordinates for every
 * block instance. Returns a Float32Array of length `6 * count` packed as:
 * [minX, maxX, minY, maxY, minZ, maxZ, ...]
 */
export function computeInstanceBounds(instances) {
  const count = instances?.count ?? 0;
  const bounds = new Float32Array(count * 6);
  if (count === 0) return bounds;

  const { centers, extents, quaternions } = instances;

  for (let i = 0; i < count; i += 1) {
    const i3 = i * 3;
    const i4 = i * 4;
    const i6 = i * 6;

    const cx = centers[i3];
    const cy = centers[i3 + 1];
    const cz = centers[i3 + 2];

    const hx = Math.abs(extents[i3]) * 0.5;
    const hy = Math.abs(extents[i3 + 1]) * 0.5;
    const hz = Math.abs(extents[i3 + 2]) * 0.5;

    let qx = quaternions[i4];
    let qy = quaternions[i4 + 1];
    let qz = quaternions[i4 + 2];
    let qw = quaternions[i4 + 3];
    const qLen = Math.hypot(qx, qy, qz, qw);
    if (qLen > 0) {
      qx /= qLen;
      qy /= qLen;
      qz /= qLen;
      qw /= qLen;
    } else {
      qx = 0;
      qy = 0;
      qz = 0;
      qw = 1;
    }

    const m00 = 1 - 2 * (qy * qy + qz * qz);
    const m01 = 2 * (qx * qy - qz * qw);
    const m02 = 2 * (qx * qz + qy * qw);

    const m10 = 2 * (qx * qy + qz * qw);
    const m11 = 1 - 2 * (qx * qx + qz * qz);
    const m12 = 2 * (qy * qz - qx * qw);

    const m20 = 2 * (qx * qz - qy * qw);
    const m21 = 2 * (qy * qz + qx * qw);
    const m22 = 1 - 2 * (qx * qx + qy * qy);

    const wx = Math.abs(m00) * hx + Math.abs(m01) * hy + Math.abs(m02) * hz;
    const wy = Math.abs(m10) * hx + Math.abs(m11) * hy + Math.abs(m12) * hz;
    const wz = Math.abs(m20) * hx + Math.abs(m21) * hy + Math.abs(m22) * hz;

    bounds[i6] = cx - wx;
    bounds[i6 + 1] = cx + wx;
    bounds[i6 + 2] = cy - wy;
    bounds[i6 + 3] = cy + wy;
    bounds[i6 + 4] = cz - wz;
    bounds[i6 + 5] = cz + wz;
  }

  return bounds;
}

function axisIntegerRange(boundsMin, boundsMax, axis) {
  const idx = AXIS_INDEX[axis] ?? 1;
  const rawMin = boundsMin?.[idx];
  const rawMax = boundsMax?.[idx];
  if (!Number.isFinite(rawMin) || !Number.isFinite(rawMax)) {
    return { min: -50, max: 50 };
  }
  const min = Math.floor(rawMin + 0.5 + 1e-4);
  const max = Math.max(min, Math.ceil(rawMax - 0.5 - 1e-4));
  return { min, max };
}

/**
 * Compute finite 0.5m-aligned min/max/center bounds for the 3D Live Section Cutaway
 * slider along a given axis (`"x" | "y" | "z"`).
 */
export function computeCutawayAxisRange(boundsMin, boundsMax, axis = "x") {
  const idx = AXIS_INDEX[axis] ?? 0;
  const rawMin = boundsMin?.[idx];
  const rawMax = boundsMax?.[idx];
  if (!Number.isFinite(rawMin) || !Number.isFinite(rawMax)) {
    return { min: -50, max: 50, center: 0 };
  }
  const min = Math.floor((rawMin - 0.5) * 2) / 2;
  const max = Math.max(min + 1, Math.ceil((rawMax + 0.5) * 2) / 2);
  const rawCenter = Math.round(((min + max) * 0.5) * 2) / 2;
  const center = rawCenter === 0 ? 0 : rawCenter;
  return { min, max, center };
}

export class Slicer {
  constructor(elements, onChange) {
    this.els = elements;
    this.onChange = typeof onChange === "function" ? onChange : () => {};

    this.state = {
      enabled: Boolean(elements.enabled?.checked),
      axis: elements.axis?.value || "y",
      mode: elements.mode?.value || "clip",
      value: Number.parseInt(elements.slider?.value ?? "0", 10) || 0,
    };

    this.boundsMin = null;
    this.boundsMax = null;
    this.instanceBounds = null;
    this.range = { min: -50, max: 50 };
    this._pendingSliceRaf = null;

    this._bindEvents();
    this._syncUI();
  }

  _cancelPendingEmit() {
    if (this._pendingSliceRaf !== null) {
      cancelAnimationFrame(this._pendingSliceRaf);
      this._pendingSliceRaf = null;
    }
  }

  _bindEvents() {
    const { enabled, axis, mode, slider, prevBtn, nextBtn } = this.els;

    enabled?.addEventListener("change", () => {
      this._cancelPendingEmit();
      this.state.enabled = Boolean(enabled.checked);
      this._syncUI();
      this._emit();
    });

    axis?.addEventListener("change", () => {
      const nextAxis = axis.value;
      if (!(nextAxis in AXIS_INDEX)) return;
      this._cancelPendingEmit();
      this.state.axis = nextAxis;
      this._updateRangeForAxis(true);
      this._syncUI();
      this._emit();
    });

    mode?.addEventListener("change", () => {
      const nextMode = mode.value;
      this._cancelPendingEmit();
      this.state.mode = nextMode;
      if (this.boundsMin && !this.state.enabled) {
        this.state.enabled = true;
      }
      this._syncUI();
      this._emit();
    });

    slider?.addEventListener("input", () => {
      const nextVal = Number.parseInt(slider.value, 10);
      if (!Number.isFinite(nextVal)) return;
      this.state.value = this._clamp(nextVal);
      if (this.boundsMin && !this.state.enabled) {
        this.state.enabled = true;
      }
      // Update numeric label & button disabled states immediately for crisp feedback
      this._syncUI();
      // Coalesce heavy scene visibility/GPU updates to animation frames
      if (this._pendingSliceRaf === null) {
        this._pendingSliceRaf = requestAnimationFrame(() => {
          this._pendingSliceRaf = null;
          this._emit();
        });
      }
    });

    prevBtn?.addEventListener("click", () => {
      this.step(-1);
    });

    nextBtn?.addEventListener("click", () => {
      this.step(1);
    });
  }

  _clamp(value) {
    return Math.max(this.range.min, Math.min(this.range.max, Math.round(value)));
  }

  _updateRangeForAxis(recenter = false) {
    this.range = axisIntegerRange(this.boundsMin, this.boundsMax, this.state.axis);
    if (recenter) {
      this.state.value = Math.round((this.range.min + this.range.max) / 2);
    } else {
      this.state.value = this._clamp(this.state.value);
    }
  }

  _syncUI() {
    const { enabled, axis, mode, slider, valueLabel, prevBtn, nextBtn } = this.els;
    if (enabled) enabled.checked = this.state.enabled;
    if (axis) axis.value = this.state.axis;
    if (mode) mode.value = this.state.mode;
    if (slider) {
      slider.min = String(this.range.min);
      slider.max = String(this.range.max);
      slider.step = "1";
      slider.value = String(this.state.value);
    }
    if (valueLabel) {
      const axisUpper = this.state.axis.toUpperCase();
      valueLabel.textContent = `${axisUpper} = ${this.state.value} m`;
    }
    if (prevBtn) prevBtn.disabled = this.state.value <= this.range.min;
    if (nextBtn) nextBtn.disabled = this.state.value >= this.range.max;
  }

  _emit() {
    this.onChange(this.getState());
  }

  step(delta) {
    const nextVal = this._clamp(this.state.value + delta);
    const autoEnabled = Boolean(this.boundsMin && !this.state.enabled);
    if (nextVal === this.state.value && !autoEnabled) return;
    this._cancelPendingEmit();
    this.state.value = nextVal;
    if (autoEnabled) {
      this.state.enabled = true;
    }
    this._syncUI();
    this._emit();
  }

  setEnabled(enabled) {
    const nextEnabled = Boolean(enabled);
    if (this.state.enabled === nextEnabled) return this.getState();
    this._cancelPendingEmit();
    this.state.enabled = nextEnabled;
    this._syncUI();
    this._emit();
    return this.getState();
  }

  sliceToCoordinate(axis, coordinate, mode = "ortho2d", { silent = false } = {}) {
    this._cancelPendingEmit();
    const validAxis = axis in AXIS_INDEX ? axis : this.state.axis;
    const validMode =
      mode === "ortho2d" || mode === "layer" || mode === "clip"
        ? mode
        : "ortho2d";
    this.state.enabled = true;
    this.state.axis = validAxis;
    this.state.mode = validMode;
    this.range = axisIntegerRange(this.boundsMin, this.boundsMax, validAxis);
    const numericCoord = Number(coordinate);
    this.state.value = Number.isFinite(numericCoord)
      ? this._clamp(numericCoord)
      : this._clamp(this.state.value);
    this._syncUI();
    if (!silent) {
      this._emit();
    }
    return this.getState();
  }

  setSceneData(boundsMin, boundsMax, instances) {
    this._cancelPendingEmit();
    this.boundsMin = Array.isArray(boundsMin) ? boundsMin.slice(0, 3) : null;
    this.boundsMax = Array.isArray(boundsMax) ? boundsMax.slice(0, 3) : null;
    this.instanceBounds = computeInstanceBounds(instances);
    this._updateRangeForAxis(true);
    this._syncUI();
  }

  updateBoundsOnly(boundsMin, boundsMax) {
    const prevValue = this.state.value;
    this.boundsMin = Array.isArray(boundsMin) ? boundsMin.slice(0, 3) : this.boundsMin;
    this.boundsMax = Array.isArray(boundsMax) ? boundsMax.slice(0, 3) : this.boundsMax;
    this._updateRangeForAxis(false);
    this._syncUI();
    return this.state.value !== prevValue;
  }

  dispose() {
    this._cancelPendingEmit();
  }

  isOrtho2D() {
    return Boolean(this.state.enabled && this.state.mode === "ortho2d");
  }

  getState() {
    return {
      enabled: this.state.enabled,
      axis: this.state.axis,
      mode: this.state.mode,
      value: this.state.value,
      min: this.range.min,
      max: this.range.max,
    };
  }

  /**
   * Returns a fast per-instance visibility predicate `(instanceIndex) => boolean`
   * in native FtD coordinates, or `null` when slicing is disabled.
   */
  getPredicate() {
    if (!this.state.enabled || !this.instanceBounds) {
      return null;
    }

    const axisOffset = (AXIS_INDEX[this.state.axis] ?? 1) * 2;
    const bounds = this.instanceBounds;
    const upper = this.state.value + 0.5 - SLICE_EPS;

    if (this.state.mode === "clip") {
      return (index) => bounds[index * 6 + axisOffset] <= upper;
    }

    const lower = this.state.value - 0.5 + SLICE_EPS;
    return (index) => {
      const off = index * 6 + axisOffset;
      return bounds[off] <= upper && bounds[off + 1] >= lower;
    };
  }
}
