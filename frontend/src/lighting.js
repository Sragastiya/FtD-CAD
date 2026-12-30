export const LIGHTING_STORAGE_KEY = "ftd_cad_lighting_v1";
export const LIGHTING_SCHEMA_VERSION = 1;

export const BASE_LIGHT_RIG = Object.freeze({
  hemiSkyColor: 0xf8fafc,
  hemiGroundColor: 0x7b8da6,
  hemiIntensity: 1.85,
  keyColor: 0xffffff,
  keyIntensity: 1.55,
  keyPosition: Object.freeze([120, 180, 140]),
  fillColor: 0xc7dcff,
  fillIntensity: 0.95,
  fillPosition: Object.freeze([-130, -90, -110]),
});

export const BACKDROP_PRESETS = Object.freeze({
  dark: Object.freeze({ id: "dark", label: "Dark", hex: "#0d1117" }),
  slate: Object.freeze({ id: "slate", label: "Slate", hex: "#1b2432" }),
  bright: Object.freeze({ id: "bright", label: "Bright", hex: "#2d3a4b" }),
});

export const BACKDROP_PRESET_ORDER = Object.freeze(["dark", "slate", "bright"]);

export const LAMP_MODES = Object.freeze(["point", "sun", "headlamp"]);

export const LAMP_COLOR_SWATCHES = Object.freeze([
  Object.freeze({ id: "neutral", label: "Neutral", hex: "#ffffff" }),
  Object.freeze({ id: "warm", label: "Warm", hex: "#fff7e8" }),
  Object.freeze({ id: "cool", label: "Cool", hex: "#cfe4ff" }),
  Object.freeze({ id: "amber", label: "Amber", hex: "#ffd27d" }),
]);

export const LIGHTING_LIMITS = Object.freeze({
  sceneBrightness: Object.freeze({
    min: 0.4,
    max: 2.0,
    sliderStep: 0.05,
    inputStep: 0.01,
    default: 1.0,
  }),
  lampIntensity: Object.freeze({
    min: 0.2,
    max: 6.0,
    sliderStep: 0.1,
    inputStep: 0.05,
    default: 2.4,
  }),
  lampRange: Object.freeze({
    min: 10,
    max: 400,
    sliderStep: 5,
    inputStep: 1,
    default: 90,
  }),
});

export const DEFAULT_LIGHTING_STATE = Object.freeze({
  sceneBrightness: LIGHTING_LIMITS.sceneBrightness.default,
  backdrop: "dark",
  lamp: Object.freeze({
    enabled: false,
    mode: "point",
    intensity: LIGHTING_LIMITS.lampIntensity.default,
    range: LIGHTING_LIMITS.lampRange.default,
    color: "#fff7e8",
    showGizmo: true,
  }),
});

const HEX_COLOR_RE = /^#[0-9a-f]{6}$/i;

export function clampFiniteNumber(value, min, max, fallback) {
  if (typeof value === "boolean" || value === null || value === "") {
    return fallback;
  }
  const num = Number(value);
  if (!Number.isFinite(num)) {
    return fallback;
  }
  return Math.max(min, Math.min(max, num));
}

export function normalizeHexColor(value, fallback = "#fff7e8") {
  if (typeof value !== "string") return fallback;
  const trimmed = value.trim();
  if (!HEX_COLOR_RE.test(trimmed)) return fallback;
  return trimmed.toLowerCase();
}

export function resolveBackdropHex(backdrop) {
  if (typeof backdrop === "string" && backdrop in BACKDROP_PRESETS) {
    return BACKDROP_PRESETS[backdrop].hex;
  }
  return BACKDROP_PRESETS.dark.hex;
}

export function sanitizeLightingState(raw, { allowEnabled = false } = {}) {
  const src = raw && typeof raw === "object" && !Array.isArray(raw) ? raw : {};
  const rawLamp =
    src.lamp && typeof src.lamp === "object" && !Array.isArray(src.lamp)
      ? src.lamp
      : {};

  const sceneBrightness = Number(
    clampFiniteNumber(
      src.sceneBrightness,
      LIGHTING_LIMITS.sceneBrightness.min,
      LIGHTING_LIMITS.sceneBrightness.max,
      DEFAULT_LIGHTING_STATE.sceneBrightness
    ).toFixed(2)
  );

  const backdrop =
    typeof src.backdrop === "string" && src.backdrop in BACKDROP_PRESETS
      ? src.backdrop
      : DEFAULT_LIGHTING_STATE.backdrop;

  const mode =
    typeof rawLamp.mode === "string" && LAMP_MODES.includes(rawLamp.mode)
      ? rawLamp.mode
      : DEFAULT_LIGHTING_STATE.lamp.mode;

  const intensity = Number(
    clampFiniteNumber(
      rawLamp.intensity,
      LIGHTING_LIMITS.lampIntensity.min,
      LIGHTING_LIMITS.lampIntensity.max,
      DEFAULT_LIGHTING_STATE.lamp.intensity
    ).toFixed(2)
  );

  const range = Math.round(
    clampFiniteNumber(
      rawLamp.range,
      LIGHTING_LIMITS.lampRange.min,
      LIGHTING_LIMITS.lampRange.max,
      DEFAULT_LIGHTING_STATE.lamp.range
    )
  );

  const color = normalizeHexColor(rawLamp.color, DEFAULT_LIGHTING_STATE.lamp.color);
  const showGizmo =
    typeof rawLamp.showGizmo === "boolean"
      ? rawLamp.showGizmo
      : DEFAULT_LIGHTING_STATE.lamp.showGizmo;

  return {
    sceneBrightness,
    backdrop,
    lamp: {
      enabled: allowEnabled ? Boolean(rawLamp.enabled) : false,
      mode,
      intensity,
      range,
      color,
      showGizmo,
    },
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

export class LightingManager {
  constructor({ storage = undefined } = {}) {
    this._storage = getStorageSafe(storage);
    this._listeners = new Set();
    this._state = sanitizeLightingState(DEFAULT_LIGHTING_STATE, {
      allowEnabled: false,
    });
    this.load();
  }

  getState() {
    return {
      sceneBrightness: this._state.sceneBrightness,
      backdrop: this._state.backdrop,
      backdropHex: resolveBackdropHex(this._state.backdrop),
      lamp: { ...this._state.lamp },
    };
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
        console.error("LightingManager listener error:", err);
      }
    }
  }

  exportPersistedConfig() {
    return {
      version: LIGHTING_SCHEMA_VERSION,
      sceneBrightness: this._state.sceneBrightness,
      backdrop: this._state.backdrop,
      lamp: {
        mode: this._state.lamp.mode,
        intensity: this._state.lamp.intensity,
        range: this._state.lamp.range,
        color: this._state.lamp.color,
        showGizmo: this._state.lamp.showGizmo,
      },
    };
  }

  load() {
    if (!this._storage) return false;
    try {
      const rawText = this._storage.getItem(LIGHTING_STORAGE_KEY);
      if (!rawText) return false;
      const parsed = JSON.parse(rawText);
      if (
        !parsed ||
        typeof parsed !== "object" ||
        Array.isArray(parsed) ||
        (parsed.version !== undefined && parsed.version !== LIGHTING_SCHEMA_VERSION)
      ) {
        return false;
      }
      // Movable lamp is ALWAYS off/unspawned on fresh load regardless of stored fields.
      this._state = sanitizeLightingState(parsed, { allowEnabled: false });
      return true;
    } catch {
      return false;
    }
  }

  save() {
    if (!this._storage) return false;
    try {
      this._storage.setItem(
        LIGHTING_STORAGE_KEY,
        JSON.stringify(this.exportPersistedConfig())
      );
      return true;
    } catch {
      return false;
    }
  }

  setSceneBrightness(value) {
    const next = Number(
      clampFiniteNumber(
        value,
        LIGHTING_LIMITS.sceneBrightness.min,
        LIGHTING_LIMITS.sceneBrightness.max,
        this._state.sceneBrightness
      ).toFixed(2)
    );
    if (next === this._state.sceneBrightness) return false;
    this._state.sceneBrightness = next;
    this.save();
    this._emit("sceneBrightness");
    return true;
  }

  setBackdrop(backdropId) {
    if (typeof backdropId !== "string" || !(backdropId in BACKDROP_PRESETS)) {
      return false;
    }
    if (backdropId === this._state.backdrop) return false;
    this._state.backdrop = backdropId;
    this.save();
    this._emit("backdrop");
    return true;
  }

  setLampEnabled(enabled) {
    const next = Boolean(enabled);
    if (next === this._state.lamp.enabled) return false;
    this._state.lamp.enabled = next;
    this._emit("lampEnabled");
    return true;
  }

  toggleLamp() {
    this.setLampEnabled(!this._state.lamp.enabled);
    return this._state.lamp.enabled;
  }

  setLampMode(mode) {
    if (typeof mode !== "string" || !LAMP_MODES.includes(mode)) return false;
    if (mode === this._state.lamp.mode) return false;
    this._state.lamp.mode = mode;
    this.save();
    this._emit("lampMode");
    return true;
  }

  setLampIntensity(value) {
    const next = Number(
      clampFiniteNumber(
        value,
        LIGHTING_LIMITS.lampIntensity.min,
        LIGHTING_LIMITS.lampIntensity.max,
        this._state.lamp.intensity
      ).toFixed(2)
    );
    if (next === this._state.lamp.intensity) return false;
    this._state.lamp.intensity = next;
    this.save();
    this._emit("lampIntensity");
    return true;
  }

  setLampRange(value) {
    const next = Math.round(
      clampFiniteNumber(
        value,
        LIGHTING_LIMITS.lampRange.min,
        LIGHTING_LIMITS.lampRange.max,
        this._state.lamp.range
      )
    );
    if (next === this._state.lamp.range) return false;
    this._state.lamp.range = next;
    this.save();
    this._emit("lampRange");
    return true;
  }

  setLampColor(hex) {
    const next = normalizeHexColor(hex, null);
    if (!next || next === this._state.lamp.color) return false;
    this._state.lamp.color = next;
    this.save();
    this._emit("lampColor");
    return true;
  }

  setLampGizmoVisible(visible) {
    const next = Boolean(visible);
    if (next === this._state.lamp.showGizmo) return false;
    this._state.lamp.showGizmo = next;
    this.save();
    this._emit("lampGizmo");
    return true;
  }

  resetDefaults({ keepLampEnabled = false } = {}) {
    const wasEnabled = this._state.lamp.enabled;
    this._state = sanitizeLightingState(DEFAULT_LIGHTING_STATE, {
      allowEnabled: false,
    });
    if (keepLampEnabled) {
      this._state.lamp.enabled = wasEnabled;
    }
    this.save();
    this._emit("reset");
    return this.getState();
  }
}
