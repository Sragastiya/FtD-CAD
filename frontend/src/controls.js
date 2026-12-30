export const CONTROLS_STORAGE_KEY = "ftd_cad_controls_v1";
export const CONTROLS_SCHEMA_VERSION = 3;

export const SETTING_LIMITS = {
  flySpeed: { min: 4, max: 120, step: 1, default: 24, label: "Fly speed (m/s)" },
  flyFastMultiplier: { min: 1.5, max: 6.0, step: 0.25, default: 3.0, label: "Fast fly multiplier" },
  flySlowMultiplier: { min: 0.1, max: 0.75, step: 0.05, default: 0.25, label: "Slow fly multiplier" },
  orbitSensitivity: { min: 0.2, max: 3.0, step: 0.1, default: 1.0, label: "Orbit sensitivity" },
  panSensitivity: { min: 0.2, max: 3.0, step: 0.1, default: 1.0, label: "Pan sensitivity" },
  zoomSensitivity: { min: 0.2, max: 3.0, step: 0.1, default: 1.0, label: "Zoom sensitivity" },
  fpsLookSensitivity: { min: 0.2, max: 3.0, step: 0.1, default: 1.0, label: "FPS look sensitivity" },
};

export const DEFAULT_SETTINGS = {
  flySpeed: SETTING_LIMITS.flySpeed.default,
  flyFastMultiplier: SETTING_LIMITS.flyFastMultiplier.default,
  flySlowMultiplier: SETTING_LIMITS.flySlowMultiplier.default,
  orbitSensitivity: SETTING_LIMITS.orbitSensitivity.default,
  panSensitivity: SETTING_LIMITS.panSensitivity.default,
  zoomSensitivity: SETTING_LIMITS.zoomSensitivity.default,
  fpsLookSensitivity: SETTING_LIMITS.fpsLookSensitivity.default,
  invertFpsY: false,
  hudCollapsed: false,
};

export const CONTROL_CATEGORIES = [
  { id: "camera", label: "Camera & Fly" },
  { id: "edit_mouse", label: "Edit Mouse" },
  { id: "hotbar", label: "Block Picker & Hotbar" },
  { id: "tools", label: "CAD Tools" },
  { id: "orientation", label: "Orientation, Mirror & History" },
  { id: "view", label: "View & Slicer" },
];

export const CONTROL_ACTIONS = [
  // Camera & Fly
  { id: "camera.orbit", category: "camera", label: "Orbit / FPS Look", inputType: "mouse_drag", scope: "global" },
  { id: "camera.pan", category: "camera", label: "Pan / Strafe", inputType: "mouse_drag", scope: "global" },
  { id: "camera.fly_forward", category: "camera", label: "Fly Forward", inputType: "key_hold", scope: "global" },
  { id: "camera.fly_backward", category: "camera", label: "Fly Backward", inputType: "key_hold", scope: "global" },
  { id: "camera.fly_left", category: "camera", label: "Fly Left", inputType: "key_hold", scope: "global" },
  { id: "camera.fly_right", category: "camera", label: "Fly Right", inputType: "key_hold", scope: "global" },
  { id: "camera.fly_up", category: "camera", label: "Fly Up", inputType: "key_hold", scope: "global" },
  { id: "camera.fly_down", category: "camera", label: "Fly Down", inputType: "key_hold", scope: "global" },
  { id: "camera.fly_fast", category: "camera", label: "Fast Fly (Hold)", inputType: "key_hold", scope: "global" },
  { id: "camera.fly_slow", category: "camera", label: "Slow Fly (Hold)", inputType: "key_hold", scope: "global" },
  { id: "camera.toggle_fps_look", category: "camera", label: "Toggle FPS Mouse-Look", inputType: "key", scope: "global" },
  { id: "camera.frame_craft", category: "camera", label: "Frame Craft", inputType: "key", scope: "global" },
  { id: "camera.frame_selected", category: "camera", label: "Frame Selected Block", inputType: "key", scope: "global" },

  // Edit Mouse
  { id: "edit.primary", category: "edit_mouse", label: "Primary Tool (Click / Hold-Drag)", inputType: "mouse_click", scope: "edit" },
  { id: "edit.quick_delete", category: "edit_mouse", label: "Quick Delete Block", inputType: "mouse_click", scope: "edit" },
  { id: "edit.quick_eyedropper", category: "edit_mouse", label: "Quick Eyedropper", inputType: "mouse_click", scope: "edit" },
  { id: "edit.locked_eyedropper", category: "tools", label: "Quick Eyedropper (Key)", inputType: "key", scope: "edit" },
  { id: "edit.toggle_build_targeting", category: "tools", label: "Toggle Mouse / Keyboard Build", inputType: "key", scope: "edit" },

  // Block Picker & Hotbar
  { id: "edit.open_block_picker", category: "hotbar", label: "Open Block Picker Menu", inputType: "key", scope: "edit" },
  { id: "hotbar.slot_1", category: "hotbar", label: "Hotbar Slot 1", inputType: "key", scope: "edit" },
  { id: "hotbar.slot_2", category: "hotbar", label: "Hotbar Slot 2", inputType: "key", scope: "edit" },
  { id: "hotbar.slot_3", category: "hotbar", label: "Hotbar Slot 3", inputType: "key", scope: "edit" },
  { id: "hotbar.slot_4", category: "hotbar", label: "Hotbar Slot 4", inputType: "key", scope: "edit" },
  { id: "hotbar.slot_5", category: "hotbar", label: "Hotbar Slot 5", inputType: "key", scope: "edit" },
  { id: "hotbar.slot_6", category: "hotbar", label: "Hotbar Slot 6", inputType: "key", scope: "edit" },
  { id: "hotbar.slot_7", category: "hotbar", label: "Hotbar Slot 7", inputType: "key", scope: "edit" },
  { id: "hotbar.slot_8", category: "hotbar", label: "Hotbar Slot 8", inputType: "key", scope: "edit" },
  { id: "hotbar.slot_9", category: "hotbar", label: "Hotbar Slot 9", inputType: "key", scope: "edit" },
  { id: "hotbar.slot_10", category: "hotbar", label: "Hotbar Slot 10", inputType: "key", scope: "edit" },

  // CAD Tools
  { id: "tool.place", category: "tools", label: "Tool: Place Block", inputType: "key", scope: "edit" },
  { id: "tool.delete", category: "tools", label: "Tool: Delete Block", inputType: "key", scope: "edit" },
  { id: "tool.eyedropper", category: "tools", label: "Tool: Eyedropper", inputType: "key", scope: "edit" },
  { id: "tool.box_fill", category: "tools", label: "Tool: Box Fill", inputType: "key", scope: "edit" },
  { id: "tool.box_hollow", category: "tools", label: "Tool: Box Hollow", inputType: "key", scope: "edit" },
  { id: "tool.box_delete", category: "tools", label: "Tool: Box Delete", inputType: "key", scope: "edit" },
  { id: "tool.paint", category: "tools", label: "Tool: Paint Block", inputType: "key", scope: "edit" },
  { id: "tool.select", category: "tools", label: "Tool: Select / Inspect", inputType: "key", scope: "edit" },

  // Orientation, Mirror & History
  { id: "edit.rotate_yaw_cw", category: "orientation", label: "Rotate Yaw CW", inputType: "key", scope: "edit" },
  { id: "edit.rotate_yaw_ccw", category: "orientation", label: "Rotate Yaw CCW", inputType: "key", scope: "edit" },
  { id: "edit.rotate_pitch", category: "orientation", label: "Rotate Pitch", inputType: "key", scope: "edit" },
  { id: "edit.rotate_roll", category: "orientation", label: "Rotate Roll", inputType: "key", scope: "edit" },
  { id: "edit.rotate_reset", category: "orientation", label: "Reset Rotation (BLR 0)", inputType: "key", scope: "edit" },
  { id: "edit.toggle_mirror", category: "orientation", label: "Toggle Mirror Symmetry", inputType: "key", scope: "edit" },
  { id: "edit.cycle_mirror_axis", category: "orientation", label: "Cycle Mirror Axis (X/Y/Z)", inputType: "key", scope: "edit" },
  { id: "edit.undo", category: "orientation", label: "Undo", inputType: "key", scope: "edit" },
  { id: "edit.redo", category: "orientation", label: "Redo", inputType: "key", scope: "edit" },

  // View & Slicer
  { id: "view.toggle_slicer", category: "view", label: "Toggle Slicer", inputType: "key", scope: "global" },
  { id: "view.slice_prev", category: "view", label: "Previous Slice Layer", inputType: "key", scope: "global" },
  { id: "view.slice_next", category: "view", label: "Next Slice Layer", inputType: "key", scope: "global" },
  { id: "view.toggle_render_mode", category: "view", label: "Toggle Mesh / Voxel Box", inputType: "key", scope: "global" },
  { id: "view.toggle_movable_lamp", category: "view", label: "Toggle Movable Lamp", inputType: "key", scope: "global" },
  { id: "ui.open_controls", category: "view", label: "Open Controls Modal", inputType: "key", scope: "global" },
];

export const ACTION_META_BY_ID = new Map(CONTROL_ACTIONS.map((a) => [a.id, a]));

export function keyBind(code, { ctrl = false, shift = false, alt = false, meta = false } = {}) {
  return {
    kind: "key",
    code: String(code),
    ctrl: Boolean(ctrl),
    shift: Boolean(shift),
    alt: Boolean(alt),
    meta: Boolean(meta),
  };
}

export function mouseBind(button, gesture = "click", { ctrl = false, shift = false, alt = false, meta = false } = {}) {
  return {
    kind: "mouse",
    gesture: gesture === "drag" ? "drag" : "click",
    button: Number(button),
    ctrl: Boolean(ctrl),
    shift: Boolean(shift),
    alt: Boolean(alt),
    meta: Boolean(meta),
  };
}

const SHARED_COMMON_BINDINGS = {
  "camera.fly_forward": keyBind("KeyW"),
  "camera.fly_backward": keyBind("KeyS"),
  "camera.fly_left": keyBind("KeyA"),
  "camera.fly_right": keyBind("KeyD"),
  "camera.fly_up": keyBind("Space"),
  "camera.fly_down": keyBind("KeyC"),
  "camera.fly_fast": keyBind("ShiftLeft"),
  "camera.fly_slow": keyBind("AltLeft"),
  "camera.toggle_fps_look": keyBind("KeyL"),
  "camera.frame_craft": keyBind("Home"),
  "camera.frame_selected": keyBind("KeyF"),

  "edit.primary": mouseBind(0, "click"),
  "edit.quick_delete": mouseBind(2, "click"),
  "edit.quick_eyedropper": mouseBind(1, "click"),

  "edit.open_block_picker": keyBind("KeyE"),
  "hotbar.slot_1": keyBind("Digit1"),
  "hotbar.slot_2": keyBind("Digit2"),
  "hotbar.slot_3": keyBind("Digit3"),
  "hotbar.slot_4": keyBind("Digit4"),
  "hotbar.slot_5": keyBind("Digit5"),
  "hotbar.slot_6": keyBind("Digit6"),
  "hotbar.slot_7": keyBind("Digit7"),
  "hotbar.slot_8": keyBind("Digit8"),
  "hotbar.slot_9": keyBind("Digit9"),
  "hotbar.slot_10": keyBind("Digit0"),

  "tool.place": keyBind("Digit1", { shift: true }),
  "tool.delete": keyBind("Digit2", { shift: true }),
  "tool.eyedropper": keyBind("Digit3", { shift: true }),
  "tool.box_fill": keyBind("Digit4", { shift: true }),
  "tool.box_hollow": keyBind("Digit5", { shift: true }),
  "tool.box_delete": keyBind("Digit6", { shift: true }),
  "tool.paint": keyBind("Digit7", { shift: true }),
  "tool.select": keyBind("Digit8", { shift: true }),

  "edit.locked_eyedropper": keyBind("KeyR"),
  "edit.toggle_build_targeting": keyBind("F3"),

  "edit.rotate_yaw_cw": keyBind("KeyP"),
  "edit.rotate_yaw_ccw": keyBind("KeyP", { shift: true }),
  "edit.rotate_pitch": keyBind("KeyT"),
  "edit.rotate_roll": keyBind("KeyG"),
  "edit.rotate_reset": keyBind("KeyG", { shift: true }),
  "edit.toggle_mirror": keyBind("KeyN"),
  "edit.cycle_mirror_axis": keyBind("KeyM"),
  "edit.undo": keyBind("KeyZ", { ctrl: true }),
  "edit.redo": keyBind("KeyY", { ctrl: true }),

  "view.toggle_slicer": keyBind("KeyV"),
  "view.slice_prev": keyBind("BracketLeft"),
  "view.slice_next": keyBind("BracketRight"),
  "view.toggle_render_mode": keyBind("KeyB"),
  "view.toggle_movable_lamp": keyBind("KeyL", { alt: true }),
  "ui.open_controls": keyBind("Slash", { shift: true }),
};

export const PRESET_DEFINITIONS = {
  ftd: {
    id: "ftd",
    label: "FtD-Inspired (Default)",
    description: "RMB orbit/look, MMB pan, WASD + Space/C fly, LMB place/drag, RMB click quick-delete, MMB click eyedropper.",
    bindings: {
      ...SHARED_COMMON_BINDINGS,
      "camera.orbit": mouseBind(2, "drag"),
      "camera.pan": mouseBind(1, "drag"),
    },
    secondaryBindings: {
      "camera.pan": mouseBind(2, "drag", { shift: true }),
      "edit.open_block_picker": keyBind("KeyI"),
      "edit.redo": keyBind("KeyZ", { ctrl: true, shift: true }),
    },
  },
  cad: {
    id: "cad",
    label: "CAD / Studio",
    description: "RMB or Alt+LMB orbit, MMB pan, WASD + E/Q fly, LMB place/drag, I block picker.",
    bindings: {
      ...SHARED_COMMON_BINDINGS,
      "camera.orbit": mouseBind(2, "drag"),
      "camera.pan": mouseBind(1, "drag"),
      "camera.fly_up": keyBind("KeyE"),
      "camera.fly_down": keyBind("KeyQ"),
      "edit.open_block_picker": keyBind("KeyI"),
    },
    secondaryBindings: {
      "camera.orbit": mouseBind(0, "drag", { alt: true }),
      "camera.pan": mouseBind(1, "drag", { shift: true }),
      "edit.redo": keyBind("KeyZ", { ctrl: true, shift: true }),
    },
  },
  blender: {
    id: "blender",
    label: "Blender-Style",
    description: "MMB orbit, Shift+MMB pan, WASD + E/Q fly, LMB place/drag, RMB click quick-delete, I block picker.",
    bindings: {
      ...SHARED_COMMON_BINDINGS,
      "camera.orbit": mouseBind(1, "drag"),
      "camera.pan": mouseBind(1, "drag", { shift: true }),
      "camera.fly_up": keyBind("KeyE"),
      "camera.fly_down": keyBind("KeyQ"),
      "edit.open_block_picker": keyBind("KeyI"),
    },
    secondaryBindings: {
      "edit.redo": keyBind("KeyZ", { ctrl: true, shift: true }),
    },
  },
  classic: {
    id: "classic",
    label: "Classic Orbit",
    description: "LMB orbit, RMB pan, WASD + Space/C fly, LMB single-click edit.",
    bindings: {
      ...SHARED_COMMON_BINDINGS,
      "camera.orbit": mouseBind(0, "drag"),
      "camera.pan": mouseBind(2, "drag"),
    },
    secondaryBindings: {
      "camera.pan": mouseBind(1, "drag"),
      "edit.open_block_picker": keyBind("KeyI"),
      "edit.redo": keyBind("KeyZ", { ctrl: true, shift: true }),
    },
  },
};

export const PRESET_ORDER = ["ftd", "cad", "blender", "classic"];

const MODIFIER_CODES = new Set([
  "ShiftLeft",
  "ShiftRight",
  "ControlLeft",
  "ControlRight",
  "AltLeft",
  "AltRight",
  "MetaLeft",
  "MetaRight",
]);

const MODIFIER_CODE_EQUIV = {
  ShiftLeft: "ShiftRight",
  ShiftRight: "ShiftLeft",
  ControlLeft: "ControlRight",
  ControlRight: "ControlLeft",
  AltLeft: "AltRight",
  AltRight: "AltLeft",
  MetaLeft: "MetaRight",
  MetaRight: "MetaLeft",
};

const CODE_DISPLAY_MAP = {
  Space: "Space",
  Escape: "Esc",
  Backspace: "Backspace",
  Delete: "Del",
  Enter: "Enter",
  Tab: "Tab",
  Home: "Home",
  End: "End",
  PageUp: "PgUp",
  PageDown: "PgDn",
  ArrowUp: "Up",
  ArrowDown: "Down",
  ArrowLeft: "Left",
  ArrowRight: "Right",
  BracketLeft: "[",
  BracketRight: "]",
  Backslash: "\\",
  Slash: "/",
  Backquote: "`",
  Minus: "-",
  Equal: "=",
  Semicolon: ";",
  Quote: "'",
  Comma: ",",
  Period: ".",
  ShiftLeft: "Shift",
  ShiftRight: "RShift",
  ControlLeft: "Ctrl",
  ControlRight: "RCtrl",
  AltLeft: "Alt",
  AltRight: "RAlt",
  MetaLeft: "Meta",
  MetaRight: "RMeta",
};

const MOUSE_BUTTON_LABELS = {
  0: "LMB",
  1: "MMB",
  2: "RMB",
};

export function isModifierCode(code) {
  return MODIFIER_CODES.has(code);
}

export function isEditableTarget(target) {
  if (!target || typeof target !== "object") return false;
  const tag = typeof target.tagName === "string" ? target.tagName.toUpperCase() : "";
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") {
    return true;
  }
  if (target.isContentEditable) return true;
  if (typeof target.closest === "function" && target.closest('[contenteditable="true"]')) {
    return true;
  }
  return false;
}

export function cloneBinding(binding) {
  if (!binding || typeof binding !== "object") return null;
  if (binding.kind === "key") {
    return {
      kind: "key",
      code: String(binding.code),
      ctrl: Boolean(binding.ctrl),
      shift: Boolean(binding.shift),
      alt: Boolean(binding.alt),
      meta: Boolean(binding.meta),
    };
  }
  if (binding.kind === "mouse") {
    return {
      kind: "mouse",
      gesture: binding.gesture === "drag" ? "drag" : "click",
      button: Number(binding.button),
      ctrl: Boolean(binding.ctrl),
      shift: Boolean(binding.shift),
      alt: Boolean(binding.alt),
      meta: Boolean(binding.meta),
    };
  }
  return null;
}

export function sanitizeBinding(raw, expectedInputType) {
  if (raw === null || raw === undefined) return null;
  if (typeof raw !== "object") return null;

  const isMouseAction =
    expectedInputType === "mouse_drag" || expectedInputType === "mouse_click";

  if (isMouseAction) {
    if (raw.kind !== "mouse") return null;
    if (typeof raw.button !== "number" || !Number.isInteger(raw.button)) return null;
    const btn = raw.button;
    if (btn < 0 || btn > 2) return null;
    return {
      kind: "mouse",
      gesture: expectedInputType === "mouse_drag" ? "drag" : "click",
      button: btn,
      ctrl: Boolean(raw.ctrl),
      shift: Boolean(raw.shift),
      alt: Boolean(raw.alt),
      meta: Boolean(raw.meta),
    };
  }

  if (raw.kind !== "key") return null;
  if (typeof raw.code !== "string" || !raw.code.trim() || raw.code.length > 48) {
    return null;
  }
  const code = raw.code.trim();
  if (expectedInputType === "key_hold") {
    return {
      kind: "key",
      code,
      ctrl: false,
      shift: false,
      alt: false,
      meta: false,
    };
  }
  return {
    kind: "key",
    code,
    ctrl: Boolean(raw.ctrl),
    shift: Boolean(raw.shift),
    alt: Boolean(raw.alt),
    meta: Boolean(raw.meta),
  };
}

export function sanitizeSettings(raw) {
  const out = { ...DEFAULT_SETTINGS };
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return out;
  for (const [key, spec] of Object.entries(SETTING_LIMITS)) {
    const val = raw[key];
    if (typeof val === "number" && Number.isFinite(val)) {
      out[key] = Math.max(spec.min, Math.min(spec.max, val));
    }
  }
  if (typeof raw.invertFpsY === "boolean") {
    out.invertFpsY = raw.invertFpsY;
  }
  if (typeof raw.hudCollapsed === "boolean") {
    out.hudCollapsed = raw.hudCollapsed;
  }
  return out;
}

export function formatKeyCode(code) {
  if (typeof code !== "string" || !code) return "?";
  if (CODE_DISPLAY_MAP[code]) return CODE_DISPLAY_MAP[code];
  if (code.startsWith("Key") && code.length === 4) return code.slice(3);
  if (code.startsWith("Digit") && code.length === 6) return code.slice(5);
  if (code.startsWith("Numpad")) return `Num${code.slice(6)}`;
  return code;
}

export function formatBinding(binding, { compact = false } = {}) {
  if (!binding) return "Unbound";
  const mods = [];
  if (binding.ctrl) mods.push("Ctrl");
  if (binding.alt) mods.push("Alt");
  if (binding.shift) mods.push("Shift");
  if (binding.meta) mods.push("Meta");

  if (binding.kind === "mouse") {
    const btn = MOUSE_BUTTON_LABELS[binding.button] || `M${binding.button}`;
    const suffix =
      binding.gesture === "drag"
        ? " Drag"
        : compact
          ? ""
          : " Click";
    const prefix = mods.length > 0 ? `${mods.join("+")}+` : "";
    return `${prefix}${btn}${suffix}`;
  }

  if (binding.kind === "key") {
    if (
      binding.code === "Slash" &&
      binding.shift &&
      !binding.ctrl &&
      !binding.alt &&
      !binding.meta
    ) {
      return "?";
    }
    const keyLabel = formatKeyCode(binding.code);
    if (mods.length === 0) return keyLabel;
    return `${mods.join("+")}+${keyLabel}`;
  }

  return "Unbound";
}

export function bindingSignature(binding, inputType = null) {
  if (!binding) return null;
  if (binding.kind === "mouse") {
    const g =
      inputType === "mouse_drag"
        ? "drag"
        : inputType === "mouse_click"
          ? "click"
          : binding.gesture;
    return `mouse:${g}:${binding.button}:${binding.ctrl ? 1 : 0}:${binding.shift ? 1 : 0}:${binding.alt ? 1 : 0}:${binding.meta ? 1 : 0}`;
  }
  if (binding.kind === "key") {
    const code =
      inputType === "key_hold" && binding.code in MODIFIER_CODE_EQUIV
        ? binding.code.replace(/Right$/, "Left")
        : binding.code;
    if (inputType === "key_hold") {
      return `key:${code}:0:0:0:0`;
    }
    return `key:${code}:${binding.ctrl ? 1 : 0}:${binding.shift ? 1 : 0}:${binding.alt ? 1 : 0}:${binding.meta ? 1 : 0}`;
  }
  return null;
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

export class ControlSchemeManager {
  constructor({ storage = undefined } = {}) {
    this._storage = getStorageSafe(storage);
    this._listeners = new Set();
    this.preset = "ftd";
    this.settings = { ...DEFAULT_SETTINGS };
    this.bindings = {};
    this.secondaryBindings = {};
    this._applyPresetData("ftd");
    this.load();
  }

  _applyPresetData(presetId) {
    const def = PRESET_DEFINITIONS[presetId] || PRESET_DEFINITIONS.ftd;
    this.preset = def.id;
    this.bindings = {};
    this.secondaryBindings = {};
    for (const action of CONTROL_ACTIONS) {
      const b = def.bindings[action.id];
      this.bindings[action.id] = b ? cloneBinding(b) : null;
      const sb = def.secondaryBindings?.[action.id];
      if (sb) {
        this.secondaryBindings[action.id] = cloneBinding(sb);
      }
    }
  }

  subscribe(listener) {
    if (typeof listener !== "function") return () => {};
    this._listeners.add(listener);
    return () => {
      this._listeners.delete(listener);
    };
  }

  _emit(reason = "change") {
    for (const listener of this._listeners) {
      try {
        listener(this, reason);
      } catch (err) {
        console.error("ControlSchemeManager listener error:", err);
      }
    }
  }

  load() {
    if (!this._storage) return false;
    try {
      const rawText = this._storage.getItem(CONTROLS_STORAGE_KEY);
      if (!rawText) return false;
      const parsed = JSON.parse(rawText);
      const migrated = parsed?.version === 1 || parsed?.version === 2;
      this._hydrateFromObject(parsed, false);
      if (migrated) {
        this.save();
      }
      return true;
    } catch {
      return false;
    }
  }

  save() {
    if (!this._storage) return false;
    try {
      this._storage.setItem(CONTROLS_STORAGE_KEY, JSON.stringify(this.exportConfig()));
      return true;
    } catch {
      return false;
    }
  }

  exportConfig() {
    const bindingsOut = {};
    const secondaryOut = {};
    for (const action of CONTROL_ACTIONS) {
      bindingsOut[action.id] = cloneBinding(this.bindings[action.id]);
      if (this.secondaryBindings[action.id]) {
        secondaryOut[action.id] = cloneBinding(this.secondaryBindings[action.id]);
      }
    }
    return {
      version: CONTROLS_SCHEMA_VERSION,
      preset: this.preset,
      settings: { ...this.settings },
      bindings: bindingsOut,
      secondaryBindings: secondaryOut,
    };
  }

  _hydrateFromObject(raw, strict = false) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
      if (strict) throw new Error("Controls JSON must be an object.");
      return;
    }
    const isV1 = raw.version === 1;
    const isPreV3 = raw.version === 1 || raw.version === 2;
    const isSupportedVersion =
      raw.version === CONTROLS_SCHEMA_VERSION || isPreV3;

    if (strict) {
      if (!isSupportedVersion) {
        throw new Error(
          `Unsupported or missing controls schema version: ${String(raw.version)}`
        );
      }
      if (
        !raw.bindings ||
        typeof raw.bindings !== "object" ||
        Array.isArray(raw.bindings)
      ) {
        throw new Error("Controls JSON must include a 'bindings' object.");
      }
      if (
        raw.settings !== undefined &&
        (raw.settings === null ||
          typeof raw.settings !== "object" ||
          Array.isArray(raw.settings))
      ) {
        throw new Error("Controls JSON 'settings' must be an object.");
      }
      if (
        raw.secondaryBindings !== undefined &&
        (raw.secondaryBindings === null ||
          typeof raw.secondaryBindings !== "object" ||
          Array.isArray(raw.secondaryBindings))
      ) {
        throw new Error("Controls JSON 'secondaryBindings' must be an object.");
      }
    } else if (raw.version !== undefined && !isSupportedVersion) {
      return;
    }

    const presetId =
      typeof raw.preset === "string" && raw.preset in PRESET_DEFINITIONS
        ? raw.preset
        : "ftd";
    this._applyPresetData(presetId);
    this.settings = sanitizeSettings(raw.settings);

    const v1DefaultToolCodes = isV1
      ? {
          "tool.place": "Digit1",
          "tool.delete": "Digit2",
          "tool.eyedropper": "Digit3",
          "tool.box_fill": "Digit4",
          "tool.box_hollow": "Digit5",
          "tool.box_delete": "Digit6",
          "tool.paint": "Digit7",
          "tool.select": "Digit8",
        }
      : null;

    if (raw.bindings && typeof raw.bindings === "object" && !Array.isArray(raw.bindings)) {
      for (const action of CONTROL_ACTIONS) {
        if (Object.prototype.hasOwnProperty.call(raw.bindings, action.id)) {
          const val = raw.bindings[action.id];
          if (val === null) {
            this.bindings[action.id] = null;
          } else {
            const clean = sanitizeBinding(val, action.inputType);
            if (clean) {
              // Migrate unmodified v1 Digit1..Digit8 tool defaults cleanly to v2 Shift+Digit1..8
              // so returning users get zero conflicts with the new Digit1..0 hotbar bindings.
              if (
                v1DefaultToolCodes &&
                action.id in v1DefaultToolCodes &&
                clean.kind === "key" &&
                clean.code === v1DefaultToolCodes[action.id] &&
                !clean.ctrl &&
                !clean.shift &&
                !clean.alt &&
                !clean.meta
              ) {
                continue;
              }
              // Migrate unmodified v1/v2 R / Shift+R yaw rotation defaults cleanly to v3 P / Shift+P
              // so returning users get zero conflicts with R = Quick Eyedropper (FtD standard).
              if (
                isPreV3 &&
                ((action.id === "edit.rotate_yaw_cw" &&
                  clean.kind === "key" &&
                  clean.code === "KeyR" &&
                  !clean.ctrl &&
                  !clean.shift &&
                  !clean.alt &&
                  !clean.meta) ||
                  (action.id === "edit.rotate_yaw_ccw" &&
                    clean.kind === "key" &&
                    clean.code === "KeyR" &&
                    !clean.ctrl &&
                    clean.shift &&
                    !clean.alt &&
                    !clean.meta))
              ) {
                continue;
              }
              this.bindings[action.id] = clean;
            }
          }
        }
      }
    }

    if (
      raw.secondaryBindings &&
      typeof raw.secondaryBindings === "object" &&
      !Array.isArray(raw.secondaryBindings)
    ) {
      const nextSecondary = {};
      // For v1 configs, preserve preset secondary bindings ONLY for newly introduced
      // v2 actions that were absent from raw.bindings (never resurrect cleared v1 secondaries).
      if (isV1) {
        const rawBindingsObj =
          raw.bindings && typeof raw.bindings === "object" && !Array.isArray(raw.bindings)
            ? raw.bindings
            : {};
        for (const action of CONTROL_ACTIONS) {
          if (
            !Object.prototype.hasOwnProperty.call(rawBindingsObj, action.id) &&
            this.secondaryBindings[action.id]
          ) {
            nextSecondary[action.id] = cloneBinding(this.secondaryBindings[action.id]);
          }
        }
      }
      for (const action of CONTROL_ACTIONS) {
        if (Object.prototype.hasOwnProperty.call(raw.secondaryBindings, action.id)) {
          const clean = sanitizeBinding(
            raw.secondaryBindings[action.id],
            action.inputType
          );
          if (clean) {
            nextSecondary[action.id] = clean;
          } else {
            delete nextSecondary[action.id];
          }
        }
      }
      this.secondaryBindings = nextSecondary;
    }
  }

  importConfig(rawOrJson) {
    let obj = rawOrJson;
    if (typeof rawOrJson === "string") {
      try {
        obj = JSON.parse(rawOrJson);
      } catch (err) {
        throw new Error(`Invalid JSON: ${err?.message || err}`);
      }
    }
    this._hydrateFromObject(obj, true);
    this.save();
    this._emit("import");
  }

  applyPreset(presetId, { resetSettings = false } = {}) {
    if (!(presetId in PRESET_DEFINITIONS)) return false;
    this._applyPresetData(presetId);
    if (resetSettings) {
      this.settings = {
        ...DEFAULT_SETTINGS,
        hudCollapsed: this.settings.hudCollapsed,
      };
    }
    this.save();
    this._emit("preset");
    return true;
  }

  resetCurrentPreset() {
    this.applyPreset(this.preset, { resetSettings: true });
  }

  getBinding(actionId) {
    return this.bindings[actionId] || null;
  }

  getSecondaryBinding(actionId) {
    return this.secondaryBindings[actionId] || null;
  }

  getAllBindings(actionId) {
    const out = [];
    if (this.bindings[actionId]) out.push(this.bindings[actionId]);
    if (this.secondaryBindings[actionId]) out.push(this.secondaryBindings[actionId]);
    return out;
  }

  setBinding(actionId, rawBinding) {
    const meta = ACTION_META_BY_ID.get(actionId);
    if (!meta) return false;
    if (rawBinding === null) {
      this.bindings[actionId] = null;
      delete this.secondaryBindings[actionId];
    } else {
      const clean = sanitizeBinding(rawBinding, meta.inputType);
      if (!clean) return false;
      this.bindings[actionId] = clean;
      delete this.secondaryBindings[actionId];
    }
    this.save();
    this._emit("binding");
    return true;
  }

  setSetting(key, value) {
    if (key in SETTING_LIMITS) {
      if (value === null || value === "" || typeof value === "boolean") {
        return false;
      }
      const spec = SETTING_LIMITS[key];
      const num = Number(value);
      if (!Number.isFinite(num)) return false;
      this.settings[key] = Math.max(spec.min, Math.min(spec.max, num));
    } else if (key === "invertFpsY" || key === "hudCollapsed") {
      this.settings[key] = Boolean(value);
    } else {
      return false;
    }
    this.save();
    this._emit("setting");
    return true;
  }

  getSetting(key) {
    return this.settings[key];
  }

  formatAction(actionId, options = {}) {
    return formatBinding(this.bindings[actionId] || null, options);
  }

  getConflicts() {
    const sigToActions = new Map();
    for (const action of CONTROL_ACTIONS) {
      const all = this.getAllBindings(action.id);
      for (const b of all) {
        const sig = bindingSignature(b, action.inputType);
        if (!sig) continue;
        if (!sigToActions.has(sig)) {
          sigToActions.set(sig, new Set());
        }
        sigToActions.get(sig).add(action.id);
      }
    }

    const conflicts = new Map();
    for (const idSet of sigToActions.values()) {
      if (idSet.size < 2) continue;
      const ids = Array.from(idSet);
      for (const id of ids) {
        if (!conflicts.has(id)) {
          conflicts.set(id, new Set());
        }
        const bucket = conflicts.get(id);
        for (const other of ids) {
          if (other !== id) bucket.add(other);
        }
      }
    }

    const out = new Map();
    for (const [id, set] of conflicts.entries()) {
      if (set.size > 0) {
        out.set(id, Array.from(set));
      }
    }
    return out;
  }

  _matchesModifiers(binding, event, { allowCmdAsCtrl = false } = {}) {
    const eCtrl = Boolean(event.ctrlKey);
    const eShift = Boolean(event.shiftKey);
    const eAlt = Boolean(event.altKey);
    const eMeta = Boolean(event.metaKey);

    if (eShift !== Boolean(binding.shift) || eAlt !== Boolean(binding.alt)) {
      return false;
    }
    if (allowCmdAsCtrl && binding.ctrl && !binding.meta) {
      return (eCtrl || eMeta) && !(eCtrl && eMeta);
    }
    return eCtrl === Boolean(binding.ctrl) && eMeta === Boolean(binding.meta);
  }

  matchesMouseAction(actionId, event) {
    const meta = ACTION_META_BY_ID.get(actionId);
    if (!meta) return false;
    const all = this.getAllBindings(actionId);
    for (const b of all) {
      if (b.kind !== "mouse") continue;
      if (b.button !== event.button) continue;
      if (this._matchesModifiers(b, event)) {
        return true;
      }
    }
    return false;
  }

  matchMouseDrag(event) {
    // Check more-specific modifier bindings first so Shift+RMB beats bare RMB
    const candidates = ["camera.orbit", "camera.pan"];
    let bestAction = null;
    let bestSpecificity = -1;

    for (const actionId of candidates) {
      const all = this.getAllBindings(actionId);
      for (const b of all) {
        if (b.kind !== "mouse" || b.gesture !== "drag") continue;
        if (b.button !== event.button) continue;
        if (!this._matchesModifiers(b, event)) continue;
        const spec =
          (b.ctrl ? 1 : 0) +
          (b.shift ? 1 : 0) +
          (b.alt ? 1 : 0) +
          (b.meta ? 1 : 0);
        if (spec > bestSpecificity) {
          bestSpecificity = spec;
          bestAction = actionId;
        }
      }
    }
    return bestAction;
  }

  matchMouseClick(event, { editMode = false } = {}) {
    if (!editMode) {
      return this.matchesMouseAction("edit.primary", event) ? "edit.primary" : null;
    }
    const candidates = [
      "edit.primary",
      "edit.quick_delete",
      "edit.quick_eyedropper",
    ];
    let bestAction = null;
    let bestSpecificity = -1;

    for (const actionId of candidates) {
      const all = this.getAllBindings(actionId);
      for (const b of all) {
        if (b.kind !== "mouse" || b.gesture !== "click") continue;
        if (b.button !== event.button) continue;
        if (!this._matchesModifiers(b, event)) continue;
        const spec =
          (b.ctrl ? 1 : 0) +
          (b.shift ? 1 : 0) +
          (b.alt ? 1 : 0) +
          (b.meta ? 1 : 0);
        if (spec > bestSpecificity) {
          bestSpecificity = spec;
          bestAction = actionId;
        }
      }
    }
    return bestAction;
  }

  /**
   * Returns true if `event` triggers `edit.primary` AND is NOT claimed by any
   * camera drag action on the same button + modifier combination.
   */
  canStartContinuousEditDrag(event) {
    if (!this.matchesMouseAction("edit.primary", event)) return false;
    return this.matchMouseDrag(event) === null;
  }

  matchesHoldAction(actionId, pressedCodes) {
    if (!pressedCodes || pressedCodes.size === 0) return false;
    const b = this.bindings[actionId];
    if (!b || b.kind !== "key") return false;
    if (pressedCodes.has(b.code)) return true;
    const equiv = MODIFIER_CODE_EQUIV[b.code];
    if (equiv && pressedCodes.has(equiv)) return true;
    return false;
  }

  isFlyKeyCode(code) {
    const holdActions = [
      "camera.fly_forward",
      "camera.fly_backward",
      "camera.fly_left",
      "camera.fly_right",
      "camera.fly_up",
      "camera.fly_down",
      "camera.fly_fast",
      "camera.fly_slow",
    ];
    for (const actionId of holdActions) {
      const b = this.bindings[actionId];
      if (!b || b.kind !== "key") continue;
      if (b.code === code || MODIFIER_CODE_EQUIV[b.code] === code) {
        return true;
      }
    }
    return false;
  }

  matchHotbarSlot(event) {
    const code = event?.code;
    if (!code) return -1;
    let bestIdx = -1;
    let bestSpec = -1;
    for (let i = 0; i < 10; i += 1) {
      const all = this.getAllBindings(`hotbar.slot_${i + 1}`);
      for (const b of all) {
        if (b.kind !== "key" || b.code !== code) continue;
        if (!this._matchesModifiers(b, event)) continue;
        const spec =
          (b.ctrl ? 1 : 0) +
          (b.shift ? 1 : 0) +
          (b.alt ? 1 : 0) +
          (b.meta ? 1 : 0);
        if (spec > bestSpec) {
          bestSpec = spec;
          bestIdx = i;
        }
      }
    }
    return bestIdx;
  }

  matchKeyAction(event, { appMode = "inspect" } = {}) {
    const isEdit = appMode === "edit";
    const code = event.code;
    if (!code) return null;

    let bestAction = null;
    let bestSpecificity = -1;

    for (const action of CONTROL_ACTIONS) {
      if (action.inputType !== "key") continue;
      if (action.scope === "edit" && !isEdit) continue;

      const allowCmdAsCtrl = action.id === "edit.undo" || action.id === "edit.redo";
      const all = this.getAllBindings(action.id);
      for (const b of all) {
        if (b.kind !== "key" || b.code !== code) continue;
        if (!this._matchesModifiers(b, event, { allowCmdAsCtrl })) continue;
        const spec =
          (b.ctrl ? 1 : 0) +
          (b.shift ? 1 : 0) +
          (b.alt ? 1 : 0) +
          (b.meta ? 1 : 0);
        if (spec > bestSpecificity) {
          bestSpecificity = spec;
          bestAction = action.id;
        }
      }
    }
    return bestAction;
  }
}
