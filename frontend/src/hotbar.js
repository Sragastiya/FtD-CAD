export const HOTBAR_STORAGE_KEY = "ftd_cad_hotbar_v1";
export const HOTBAR_SCHEMA_VERSION = 1;
export const HOTBAR_SLOT_COUNT = 10;

export const HOTBAR_ACTION_IDS = Array.from(
  { length: HOTBAR_SLOT_COUNT },
  (_, idx) => `hotbar.slot_${idx + 1}`
);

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

function normalizeSlotIndex(index) {
  const n = Number(index);
  if (!Number.isInteger(n) || n < 0 || n >= HOTBAR_SLOT_COUNT) {
    return -1;
  }
  return n;
}

function sanitizeGuid(value) {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  if (!trimmed || trimmed.length > 128) return null;
  return trimmed;
}

const STARTER_SLOT_MATCHERS = [
  (it) =>
    it.category === "Core_Structural" &&
    it.material_group === "Metal" &&
    /^metal\s+block$/i.test((it.display_name || "").trim()) &&
    isUnitCube(it),
  (it) =>
    it.category === "Core_Structural" &&
    it.material_group === "Metal" &&
    /^metal\s+beam\s*\(?4m\)?$/i.test((it.display_name || "").trim()),
  (it) =>
    it.category === "Core_Structural" &&
    it.material_group === "Metal" &&
    /^metal\s+slope(\s*\(?1m\)?)?$/i.test((it.display_name || "").trim()),
  (it) =>
    it.category === "Core_Structural" &&
    it.material_group === "Alloy" &&
    /(^|[\s-])alloy\s+block$/i.test((it.display_name || "").trim()) &&
    isUnitCube(it),
  (it) =>
    it.category === "Core_Structural" &&
    /heavy\s+armo/i.test(it.material_group || "") &&
    /^heavy\s+armo(u)?r(\s+block)?$/i.test((it.display_name || "").trim()) &&
    isUnitCube(it),
  (it) =>
    it.category === "Core_Structural" &&
    it.material_group === "Wood" &&
    /^wood\s+block$/i.test((it.display_name || "").trim()) &&
    isUnitCube(it),
];

function isUnitCube(item) {
  const ex = item?.extents;
  return (
    Array.isArray(ex) &&
    ex.length >= 3 &&
    Math.round(Number(ex[0])) === 1 &&
    Math.round(Number(ex[1])) === 1 &&
    Math.round(Number(ex[2])) === 1
  );
}

/**
 * Manages the 10-slot CAD placement hotbar, persistence, and catalog item hydration.
 */
export class HotbarManager {
  constructor({ storage = undefined } = {}) {
    this._storage = getStorageSafe(storage);
    this._listeners = new Set();
    this._itemByGuid = new Map();
    this.slots = new Array(HOTBAR_SLOT_COUNT).fill(null);
    this.activeSlot = 0;
    this.hasSavedState = false;
    this.load();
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
        console.error("HotbarManager listener error:", err);
      }
    }
  }

  load() {
    if (!this._storage) return false;
    try {
      const rawText = this._storage.getItem(HOTBAR_STORAGE_KEY);
      if (!rawText) return false;
      const parsed = JSON.parse(rawText);
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        return false;
      }
      if (parsed.version !== HOTBAR_SCHEMA_VERSION) {
        return false;
      }
      const nextSlots = new Array(HOTBAR_SLOT_COUNT).fill(null);
      if (Array.isArray(parsed.slots)) {
        for (let i = 0; i < HOTBAR_SLOT_COUNT; i += 1) {
          nextSlots[i] = sanitizeGuid(parsed.slots[i]);
        }
      }
      this.slots = nextSlots;
      const active = normalizeSlotIndex(parsed.activeSlot);
      this.activeSlot = active >= 0 ? active : 0;
      this.hasSavedState = true;
      return true;
    } catch {
      return false;
    }
  }

  save() {
    this.hasSavedState = true;
    if (!this._storage) return false;
    try {
      this._storage.setItem(
        HOTBAR_STORAGE_KEY,
        JSON.stringify({
          version: HOTBAR_SCHEMA_VERSION,
          activeSlot: this.activeSlot,
          slots: [...this.slots],
        })
      );
      return true;
    } catch {
      return false;
    }
  }

  registerItems(items) {
    if (!Array.isArray(items)) return;
    for (const item of items) {
      if (item && typeof item.guid === "string" && item.guid.trim()) {
        this._itemByGuid.set(item.guid.trim(), item);
      }
    }
  }

  clearItemCache() {
    this._itemByGuid.clear();
  }

  getItemByGuid(guid) {
    const clean = sanitizeGuid(guid);
    return clean ? this._itemByGuid.get(clean) || null : null;
  }

  getSlotGuid(index) {
    const idx = normalizeSlotIndex(index);
    return idx >= 0 ? this.slots[idx] : null;
  }

  getSlotItem(index) {
    const guid = this.getSlotGuid(index);
    return guid ? this._itemByGuid.get(guid) || null : null;
  }

  getMissingGuids() {
    const missing = [];
    const seen = new Set();
    for (const guid of this.slots) {
      if (!guid || seen.has(guid)) continue;
      if (!this._itemByGuid.has(guid)) {
        seen.add(guid);
        missing.push(guid);
      }
    }
    return missing;
  }

  findSlotByGuid(guid) {
    const clean = sanitizeGuid(guid);
    if (!clean) return -1;
    return this.slots.indexOf(clean);
  }

  getSlotMapByGuid() {
    const map = new Map();
    for (let i = 0; i < HOTBAR_SLOT_COUNT; i += 1) {
      const guid = this.slots[i];
      if (guid && !map.has(guid)) {
        map.set(guid, i);
      }
    }
    return map;
  }

  setActiveSlot(index) {
    const idx = normalizeSlotIndex(index);
    if (idx < 0) return false;
    if (this.activeSlot === idx) return true;
    this.activeSlot = idx;
    this.save();
    this._emit("active");
    return true;
  }

  setSlot(index, itemOrGuid) {
    const idx = normalizeSlotIndex(index);
    if (idx < 0) return false;
    if (itemOrGuid === null || itemOrGuid === undefined) {
      return this.clearSlot(idx);
    }
    let guid = null;
    if (typeof itemOrGuid === "string") {
      guid = sanitizeGuid(itemOrGuid);
    } else if (typeof itemOrGuid === "object") {
      guid = sanitizeGuid(itemOrGuid.guid);
      if (guid) {
        this._itemByGuid.set(guid, itemOrGuid);
      }
    }
    if (!guid) return false;
    this.slots[idx] = guid;
    this.save();
    this._emit("slot");
    return true;
  }

  clearSlot(index) {
    const idx = normalizeSlotIndex(index);
    if (idx < 0) return false;
    if (this.slots[idx] === null) return false;
    this.slots[idx] = null;
    this.save();
    this._emit("slot");
    return true;
  }

  swapSlots(fromIndex, toIndex) {
    const a = normalizeSlotIndex(fromIndex);
    const b = normalizeSlotIndex(toIndex);
    if (a < 0 || b < 0 || a === b) return false;
    const tmp = this.slots[a];
    this.slots[a] = this.slots[b];
    this.slots[b] = tmp;
    if (this.activeSlot === a) {
      this.activeSlot = b;
    } else if (this.activeSlot === b) {
      this.activeSlot = a;
    }
    this.save();
    this._emit("swap");
    return true;
  }

  /**
   * Populate starter slots on first launch (only when no saved hotbar exists
   * and all slots are empty). Returns true if any slot was seeded.
   */
  seedDefaultSlots(catalogItems, { force = false } = {}) {
    if (!Array.isArray(catalogItems) || catalogItems.length === 0) return false;
    this.registerItems(catalogItems);
    const allEmpty = this.slots.every((g) => g === null);
    if (!force && (this.hasSavedState || !allEmpty)) {
      return false;
    }

    const picked = [];
    const usedGuids = new Set();

    for (const matcher of STARTER_SLOT_MATCHERS) {
      const found = catalogItems.find(
        (it) => it?.guid && !usedGuids.has(it.guid) && matcher(it)
      );
      if (found) {
        picked.push(found.guid);
        usedGuids.add(found.guid);
      }
    }

    // Fallback: fill up to 6 slots with distinct structural / catalog items
    if (picked.length < 6) {
      for (const it of catalogItems) {
        if (picked.length >= 6) break;
        if (!it?.guid || usedGuids.has(it.guid)) continue;
        picked.push(it.guid);
        usedGuids.add(it.guid);
      }
    }

    if (picked.length === 0) return false;
    const nextSlots = new Array(HOTBAR_SLOT_COUNT).fill(null);
    for (let i = 0; i < Math.min(picked.length, HOTBAR_SLOT_COUNT); i += 1) {
      nextSlots[i] = picked[i];
    }
    this.slots = nextSlots;
    this.activeSlot = 0;
    this.save();
    this._emit("seed");
    return true;
  }

  clearAll() {
    this.slots = new Array(HOTBAR_SLOT_COUNT).fill(null);
    this.save();
    this._emit("clear");
  }
}
