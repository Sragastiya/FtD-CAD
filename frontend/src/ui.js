import {
  ACTION_META_BY_ID,
  CONTROL_ACTIONS,
  CONTROL_CATEGORIES,
  PRESET_DEFINITIONS,
  PRESET_ORDER,
  SETTING_LIMITS,
  formatBinding,
} from "./controls.js";
import { applyBlockThumbnailToImg, getCachedThumbnail } from "./block_thumbnails.js";
import { HOTBAR_SLOT_COUNT } from "./hotbar.js";

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === undefined || value === null) continue;
    if (key === "className") {
      node.className = value;
    } else if (key === "text") {
      node.textContent = String(value);
    } else if (key === "style" && typeof value === "object") {
      Object.assign(node.style, value);
    } else if (key === "dataset" && typeof value === "object") {
      for (const [dk, dv] of Object.entries(value)) {
        node.dataset[dk] = String(dv);
      }
    } else if (key.startsWith("on") && typeof value === "function") {
      node.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (key in node) {
      node[key] = value;
    } else {
      node.setAttribute(key, String(value));
    }
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    if (child instanceof Node) {
      node.appendChild(child);
    } else {
      node.appendChild(document.createTextNode(String(child)));
    }
  }
  return node;
}

function clear(node) {
  if (!node) return;
  while (node.firstChild) {
    node.removeChild(node.firstChild);
  }
}

function fmtInt(value) {
  if (!Number.isFinite(value)) return "—";
  return Math.round(value).toLocaleString();
}

function fmtSignedInt(value) {
  if (!Number.isFinite(value)) return "—";
  const rounded = Math.round(value);
  return rounded > 0 ? `+${rounded.toLocaleString()}` : rounded.toLocaleString();
}

function fmtFloat(value, digits = 1) {
  if (!Number.isFinite(value)) return "—";
  return value.toLocaleString(undefined, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

function fmtSignedFloat(value, digits = 1) {
  if (!Number.isFinite(value)) return "—";
  const formatted = fmtFloat(value, digits);
  return value > 0 ? `+${formatted}` : formatted;
}

function deltaTone(value) {
  if (!Number.isFinite(value) || value === 0) {
    return { className: "", color: "var(--muted)" };
  }
  if (value > 0) {
    return { className: "diff-delta-pos", color: "#5ee69c" };
  }
  return { className: "diff-delta-neg", color: "#ff8085" };
}

const DIFF_STATUS_META = {
  added: {
    label: "ADDED",
    className: "badge diff-delta-pos",
    style: { color: "#5ee69c", background: "#10291f", borderColor: "#1c5038" },
  },
  removed: {
    label: "REMOVED",
    className: "badge diff-delta-neg",
    style: { color: "#ff8085", background: "#301a1d", borderColor: "#633037" },
  },
  modified: {
    label: "MODIFIED",
    className: "badge diff-delta-mod",
    style: { color: "#fbc95c", background: "#2c2414", borderColor: "#5b4720" },
  },
  unchanged: {
    label: "UNCHANGED",
    className: "badge",
    style: { color: "#9eb0c7", background: "#17202c", borderColor: "#334257" },
  },
};

const CHANGE_REASON_LABELS = {
  material_or_block_changed: "Block / Material Changed",
  rotation_changed: "Rotation Changed",
  color_changed: "Paint Color Changed",
};

const LINT_SEVERITY_META = {
  critical: {
    label: "CRITICAL",
    short: "CRIT",
    color: "#ff8085",
    bg: "#301a1d",
    border: "#633037",
    accent: "#f2474d",
  },
  warning: {
    label: "WARNING",
    short: "WARN",
    color: "#fbc95c",
    bg: "#2c2414",
    border: "#5b4720",
    accent: "#fab829",
  },
  info: {
    label: "INFO",
    short: "INFO",
    color: "#5fd3fa",
    bg: "#102635",
    border: "#24516a",
    accent: "#38c7f5",
  },
  ok: {
    label: "HEALTHY",
    short: "OK",
    color: "#7ee0ae",
    bg: "#10291f",
    border: "#1c5038",
    accent: "#2ed973",
  },
};

const LINT_GROUP_LABELS = {
  armor: "Armor",
  volatility: "Volatility",
  structure: "Structure",
};

const ARMOR_AXIS_ORDER = [
  { key: "pos_x", fallbackLabel: "Starboard (+X)" },
  { key: "neg_x", fallbackLabel: "Port (-X)" },
  { key: "pos_y", fallbackLabel: "Top (+Y)" },
  { key: "neg_y", fallbackLabel: "Bottom (-Y)" },
  { key: "pos_z", fallbackLabel: "Bow (+Z)" },
  { key: "neg_z", fallbackLabel: "Stern (-Z)" },
];

function getLintSeverityMeta(severity) {
  const key = String(severity || "ok").toLowerCase();
  return LINT_SEVERITY_META[key] || LINT_SEVERITY_META.ok;
}

function formatChangeReason(reason) {
  if (typeof reason !== "string" || !reason.trim()) return "Changed";
  if (CHANGE_REASON_LABELS[reason]) return CHANGE_REASON_LABELS[reason];
  return reason
    .replace(/_/g, " ")
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
}

function fmtBytes(bytes) {
  if (!Number.isFinite(bytes) || bytes < 0) return "";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function fmtVec3(vec, digits = 2) {
  if (!Array.isArray(vec) || vec.length < 3) return "—";
  return `(${fmtFloat(vec[0], digits)}, ${fmtFloat(vec[1], digits)}, ${fmtFloat(vec[2], digits)})`;
}

function fmtIntVec3(vec) {
  if (!Array.isArray(vec) || vec.length < 3) return "—";
  return `(${Math.round(vec[0])}, ${Math.round(vec[1])}, ${Math.round(vec[2])})`;
}

const PREFAB_KIND_LABELS = {
  prefab: "My Prefab",
  subobject: "My Subobject",
  default_prefab: "Default",
  mod_prefab: "Mod",
  session: "Session",
  upload: "Session",
};

const SYMMETRY_STATUS_META = {
  symmetric: { label: "Symmetric", short: "OK", tone: "ok" },
  missing_counterpart: { label: "Missing", short: "MISS", tone: "danger" },
  mismatched_item: { label: "Item Mismatch", short: "ITEM", tone: "warn" },
  mismatched_rotation: { label: "Rotation", short: "ROT", tone: "warn" },
  mismatched_color: { label: "Color", short: "COL", tone: "info" },
  straddling_asymmetric: { label: "Straddling", short: "STRAD", tone: "danger" },
};

/**
 * Normalize backend `GET /api/prefabs` responses across both `{ files, session }`
 * and unified `{ prefabs }` shapes into a consistent list for the Prefab Library modal.
 */
export function normalizePrefabCatalogResponse(raw) {
  if (!raw || typeof raw !== "object") return [];
  const out = [];
  const seenKeys = new Set();

  const pushEntry = (entry) => {
    if (!entry || !entry.key || seenKeys.has(entry.key)) return;
    seenKeys.add(entry.key);
    out.push(entry);
  };

  if (Array.isArray(raw.prefabs)) {
    for (const item of raw.prefabs) {
      if (!item || typeof item !== "object") continue;
      const prefabId =
        typeof item.prefab_id === "string" && item.prefab_id.trim()
          ? item.prefab_id.trim()
          : typeof item.id === "string" && !item.path
            ? item.id.trim()
            : null;
      const path =
        typeof item.path === "string" && item.path.trim() ? item.path.trim() : null;
      const isSession = Boolean(prefabId && !path);
      const kind = isSession
        ? "session"
        : String(item.kind || item.source_kind || "prefab").toLowerCase();
      const summary = item.summary && typeof item.summary === "object" ? item.summary : null;
      pushEntry({
        key: isSession ? `session:${prefabId}` : `path:${path || item.name || out.length}`,
        name: String(item.name || "Untitled Prefab"),
        kind,
        source_kind: String(item.source_kind || kind).toLowerCase(),
        read_only: Boolean(item.read_only),
        path,
        prefab_id: prefabId,
        folder: typeof item.folder === "string" ? item.folder : "",
        profile: typeof item.profile === "string" ? item.profile : "",
        mod: typeof item.mod === "string" ? item.mod : "",
        size_bytes: Number.isFinite(Number(item.size_bytes)) ? Number(item.size_bytes) : 0,
        root_block_count: Number.isFinite(Number(item.root_block_count))
          ? Number(item.root_block_count)
          : Number.isFinite(Number(summary?.root_block_count))
            ? Number(summary.root_block_count)
            : null,
        total_block_count: Number.isFinite(Number(item.total_block_count))
          ? Number(item.total_block_count)
          : Number.isFinite(Number(summary?.total_block_count))
            ? Number(summary.total_block_count)
            : null,
        subconstruct_count: Number.isFinite(Number(item.subconstruct_count))
          ? Number(item.subconstruct_count)
          : Number.isFinite(Number(summary?.subconstruct_count))
            ? Number(summary.subconstruct_count)
            : null,
      });
    }
  }

  if (Array.isArray(raw.session)) {
    for (const s of raw.session) {
      if (!s || typeof s !== "object") continue;
      const prefabId = String(s.prefab_id || s.id || "").trim();
      if (!prefabId) continue;
      const summary = s.summary && typeof s.summary === "object" ? s.summary : null;
      pushEntry({
        key: `session:${prefabId}`,
        name: String(s.name || summary?.name || prefabId),
        kind: "session",
        source_kind: String(s.source_kind || "session").toLowerCase(),
        read_only: false,
        path: null,
        prefab_id: prefabId,
        folder: "Session",
        profile: "",
        mod: "",
        size_bytes: Number.isFinite(Number(s.size_bytes)) ? Number(s.size_bytes) : 0,
        root_block_count: Number.isFinite(Number(summary?.root_block_count))
          ? Number(summary.root_block_count)
          : null,
        total_block_count: Number.isFinite(Number(summary?.total_block_count))
          ? Number(summary.total_block_count)
          : null,
        subconstruct_count: Number.isFinite(Number(summary?.subconstruct_count))
          ? Number(summary.subconstruct_count)
          : null,
      });
    }
  }

  if (Array.isArray(raw.files)) {
    for (const f of raw.files) {
      if (!f || typeof f !== "object") continue;
      const path = typeof f.path === "string" && f.path.trim() ? f.path.trim() : null;
      if (!path) continue;
      const kind = String(f.kind || "prefab").toLowerCase();
      pushEntry({
        key: `path:${path}`,
        name: String(f.name || "Untitled Prefab"),
        kind,
        source_kind: String(f.source_kind || kind).toLowerCase(),
        read_only: Boolean(f.read_only),
        path,
        prefab_id: null,
        folder: typeof f.folder === "string" ? f.folder : "",
        profile: typeof f.profile === "string" ? f.profile : "",
        mod: typeof f.mod === "string" ? f.mod : "",
        size_bytes: Number.isFinite(Number(f.size_bytes)) ? Number(f.size_bytes) : 0,
        root_block_count: Number.isFinite(Number(f.root_block_count))
          ? Number(f.root_block_count)
          : null,
        total_block_count: Number.isFinite(Number(f.total_block_count))
          ? Number(f.total_block_count)
          : null,
        subconstruct_count: Number.isFinite(Number(f.subconstruct_count))
          ? Number(f.subconstruct_count)
          : null,
      });
    }
  }

  return out;
}

/**
 * Filter normalized prefab entries by category tab and search query.
 */
export function filterPrefabEntries(entries, tab = "all", query = "") {
  const list = Array.isArray(entries) ? entries : [];
  const normTab = typeof tab === "string" ? tab.trim().toLowerCase() : "all";
  const q = typeof query === "string" ? query.trim().toLowerCase() : "";

  return list.filter((entry) => {
    if (!entry) return false;
    if (normTab && normTab !== "all") {
      if (normTab === "session") {
        if (!entry.prefab_id && entry.kind !== "session") return false;
      } else if (entry.kind !== normTab) {
        return false;
      }
    }
    if (!q) return true;
    const hay = [
      entry.name,
      entry.folder,
      entry.mod,
      entry.profile,
      entry.kind,
      entry.source_kind,
    ]
      .filter(Boolean)
      .join(" ")
      .toLowerCase();
    return hay.includes(q);
  });
}

export class UIController {
  constructor(dom) {
    this.dom = dom;
    this.breakdownTab = "category"; // "category" | "material"
    this._lastSummary = null;
    this.diffBreakdownTab = "items"; // "items" | "categories" | "materials" | "constructs"
    this._lastDiffData = null;
  }

  renderCatalogStatus(status, state = "ready") {
    const badge = this.dom.catalogBadge;
    if (!badge) return;

    badge.className = "badge";
    badge.title = "";

    if (state === "loading") {
      badge.textContent = "Catalog: Rebuilding…";
      badge.classList.add("badge-warn");
      return;
    }

    if (!status) {
      badge.textContent = "Catalog unavailable";
      badge.classList.add("badge-danger");
      return;
    }

    if (status.loaded) {
      const extraModCount = Number(status.extra_mod_item_count ?? 0);
      const moddedSuffix =
        extraModCount > 0 ? ` (+${fmtInt(extraModCount)} modded)` : "";
      badge.textContent = `Catalog: ${fmtInt(status.item_count)} items${moddedSuffix}`;

      const meshText = Number.isFinite(status.resolved_mesh_count)
        ? `Meshes: ${fmtInt(status.resolved_mesh_count)} / ${fmtInt(status.mesh_count)} resolved`
        : `Meshes: ${fmtInt(status.mesh_count)}`;

      badge.title = [
        `Base items: ${fmtInt(status.base_item_count)}`,
        `Duplicate items: ${fmtInt(status.dup_item_count)}`,
        meshText,
        Number.isFinite(status.mod_count)
          ? `Mods: ${fmtInt(status.mod_count)}`
          : null,
        extraModCount > 0 ? `Modded items: ${fmtInt(extraModCount)}` : null,
        status.built_at ? `Built: ${status.built_at}` : null,
      ]
        .filter(Boolean)
        .join(" | ");
      badge.classList.add("badge-ok");
    } else {
      badge.textContent = "Catalog not built";
      badge.classList.add("badge-warn");
    }
  }

  setArmourLegendVisible(visible) {
    if (this.dom.armourLegend) {
      this.dom.armourLegend.classList.toggle("hidden", !visible);
    }
  }

  setDiffLegendVisible(visible) {
    if (this.dom.diffLegend) {
      this.dom.diffLegend.classList.toggle("hidden", !visible);
    }
  }

  setLintLegendVisible(visible) {
    if (this.dom.lintLegend) {
      this.dom.lintLegend.classList.toggle("hidden", !visible);
    }
  }

  populateLintSelector(files, uploadedBlueprints, preferredKey = "") {
    const selectEl = this.dom.lintTargetSelect;
    if (!selectEl) return "";

    const options = [];
    const seen = new Set();

    for (const entry of Array.isArray(uploadedBlueprints)
      ? uploadedBlueprints
      : []) {
      if (!entry?.blueprint_id) continue;
      const value = `id:${entry.blueprint_id}`;
      if (seen.has(value)) continue;
      seen.add(value);
      options.push({
        value,
        label: `[Uploaded] ${entry.name || entry.blueprint_id}`,
      });
    }

    for (const file of Array.isArray(files) ? files : []) {
      if (!file?.path) continue;
      const value = `path:${file.path}`;
      if (seen.has(value)) continue;
      seen.add(value);
      const folderSuffix = file.folder ? ` (${file.folder})` : "";
      options.push({
        value,
        label: `${file.name || "Unnamed"}${folderSuffix}`,
      });
    }

    const validValues = new Set(options.map((o) => o.value));
    const resolvedKey = validValues.has(preferredKey)
      ? preferredKey
      : options[0]?.value || "";

    clear(selectEl);
    if (options.length === 0) {
      selectEl.appendChild(
        el("option", {
          value: "",
          disabled: true,
          selected: true,
          text: "No blueprints available",
        })
      );
      return "";
    }

    const frag = document.createDocumentFragment();
    for (const opt of options) {
      frag.appendChild(
        el("option", {
          value: opt.value,
          selected: opt.value === resolvedKey,
          text: opt.label,
        })
      );
    }
    selectEl.appendChild(frag);
    selectEl.value = resolvedKey;
    return selectEl.value;
  }

  populateDiffSelectors(
    libraryFiles,
    uploadedEntries,
    currentBaseKey = "",
    currentTargetKey = ""
  ) {
    const baseSelect = this.dom.diffBaseSelect;
    const targetSelect = this.dom.diffTargetSelect;
    if (!baseSelect && !targetSelect) {
      return { baseKey: "", targetKey: "" };
    }

    const options = [];
    const seen = new Set();

    for (const entry of Array.isArray(uploadedEntries) ? uploadedEntries : []) {
      if (!entry?.blueprint_id) continue;
      const value = `id:${entry.blueprint_id}`;
      if (seen.has(value)) continue;
      seen.add(value);
      options.push({
        value,
        label: `[Uploaded] ${entry.name || entry.blueprint_id}`,
      });
    }

    for (const file of Array.isArray(libraryFiles) ? libraryFiles : []) {
      if (!file?.path) continue;
      const value = `path:${file.path}`;
      if (seen.has(value)) continue;
      seen.add(value);
      const folderSuffix = file.folder ? ` (${file.folder})` : "";
      options.push({
        value,
        label: `${file.name || "Unnamed"}${folderSuffix}`,
      });
    }

    const validValues = new Set(options.map((o) => o.value));

    const resolvedBase = validValues.has(currentBaseKey)
      ? currentBaseKey
      : options[0]?.value || "";
    let resolvedTarget = validValues.has(currentTargetKey)
      ? currentTargetKey
      : "";
    if (!resolvedTarget && options.length > 0) {
      const differentOption = options.find((o) => o.value !== resolvedBase);
      resolvedTarget = differentOption ? differentOption.value : options[0].value;
    }

    const fillSelect = (selectEl, selectedValue) => {
      if (!selectEl) return "";
      clear(selectEl);
      if (options.length === 0) {
        selectEl.appendChild(
          el("option", {
            value: "",
            disabled: true,
            selected: true,
            text: "No blueprints available",
          })
        );
        return "";
      }
      const frag = document.createDocumentFragment();
      for (const opt of options) {
        frag.appendChild(
          el("option", {
            value: opt.value,
            selected: opt.value === selectedValue,
            text: opt.label,
          })
        );
      }
      selectEl.appendChild(frag);
      selectEl.value = selectedValue;
      return selectEl.value;
    };

    const baseKey = fillSelect(baseSelect, resolvedBase);
    const targetKey = fillSelect(targetSelect, resolvedTarget);
    return { baseKey, targetKey };
  }

  setActiveBlueprintName(name, gameVersion = null) {
    if (this.dom.activeBlueprintName) {
      this.dom.activeBlueprintName.textContent = name
        ? gameVersion
          ? `${name} (v${gameVersion})`
          : name
        : "No blueprint loaded";
    }
    if (this.dom.viewportOverlayEmpty) {
      this.dom.viewportOverlayEmpty.classList.toggle("hidden", Boolean(name));
    }
  }

  renderBlueprintList(files, query, activePath, onSelect) {
    const container = this.dom.blueprintList;
    if (!container) return;
    clear(container);

    const q = (query || "").trim().toLowerCase();
    const list = Array.isArray(files) ? files : [];
    const filtered = q
      ? list.filter((f) => {
          const hay = `${f.name || ""} ${f.folder || ""}`.toLowerCase();
          return hay.includes(q);
        })
      : list;

    if (filtered.length === 0) {
      container.appendChild(
        el("div", {
          style: { color: "var(--muted)", fontSize: "12px", padding: "4px 2px" },
          text:
            list.length === 0
              ? "No local .blueprint files found. Drop or choose a file above."
              : "No blueprints match your search.",
        })
      );
      return;
    }

    const frag = document.createDocumentFragment();
    for (const file of filtered) {
      const isActive = Boolean(activePath && file.path === activePath);
      const metaText = [file.folder, fmtBytes(file.size_bytes)]
        .filter(Boolean)
        .join(" · ");

      const item = el(
        "div",
        {
          role: "button",
          tabIndex: 0,
          className: isActive ? "bp-item active" : "bp-item",
          title: file.path || file.name || "",
          onClick: () => onSelect(file),
          onKeydown: (event) => {
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              onSelect(file);
            }
          },
        },
        el(
          "div",
          { style: { minWidth: "0", flex: "1" } },
          el("div", {
            style: {
              overflow: "hidden",
              textOverflow: "ellipsis",
              whiteSpace: "nowrap",
              fontWeight: isActive ? "600" : "500",
            },
            text: file.name || "Unnamed",
          }),
          metaText
            ? el("div", {
                style: {
                  fontSize: "10px",
                  color: "var(--muted)",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                },
                text: metaText,
              })
            : null
        )
      );
      frag.appendChild(item);
    }
    container.appendChild(frag);
  }

  renderConstructTree(constructs, hiddenConstructs, onToggle) {
    const container = this.dom.constructTree;
    if (!container) return;
    clear(container);

    const list = Array.isArray(constructs) ? constructs : [];
    if (list.length === 0) {
      container.appendChild(
        el("div", {
          style: { color: "var(--muted)", fontSize: "12px", padding: "4px 2px" },
          text: "Load a blueprint to toggle constructs.",
        })
      );
      return;
    }

    const byIndex = new Map();
    for (const c of list) {
      byIndex.set(c.index, c);
    }

    const depthOf = (c) => {
      let depth = 0;
      let curr = c;
      const seen = new Set();
      while (
        curr &&
        curr.parent_index !== null &&
        curr.parent_index !== undefined &&
        !seen.has(curr.index)
      ) {
        seen.add(curr.index);
        curr = byIndex.get(curr.parent_index);
        depth += 1;
      }
      return depth;
    };

    const frag = document.createDocumentFragment();
    for (const c of list) {
      const depth = depthOf(c);
      const isVisible = !hiddenConstructs.has(c.index);

      const checkbox = el("input", {
        type: "checkbox",
        checked: isVisible,
        onChange: () => onToggle(c.index, checkbox.checked),
      });

      const statusTag =
        c.diff_status === "added"
          ? el("span", {
              className: "diff-delta-pos",
              style: {
                fontSize: "9px",
                fontWeight: "700",
                padding: "1px 4px",
                borderRadius: "4px",
                border: "1px solid #1c5038",
                background: "#10291f",
                color: "#5ee69c",
                flex: "0 0 auto",
              },
              text: "ADD",
            })
          : c.diff_status === "removed"
            ? el("span", {
                className: "diff-delta-neg",
                style: {
                  fontSize: "9px",
                  fontWeight: "700",
                  padding: "1px 4px",
                  borderRadius: "4px",
                  border: "1px solid #633037",
                  background: "#301a1d",
                  color: "#ff8085",
                  flex: "0 0 auto",
                },
                text: "REM",
              })
            : null;

      const row = el(
        "label",
        {
          className: "construct-row",
          style: {
            paddingLeft: `${7 + depth * 14}px`,
            opacity: isVisible ? "1" : "0.55",
            cursor: "pointer",
          },
          dataset: { depth, constructIndex: c.index },
        },
        checkbox,
        el("span", {
          style: {
            flex: "1",
            minWidth: "0",
            overflow: "hidden",
            textOverflow: "ellipsis",
            whiteSpace: "nowrap",
          },
          text: c.name || `Construct #${c.index}`,
        }),
        statusTag,
        el("span", {
          style: {
            color: "var(--muted)",
            fontSize: "11px",
            fontVariantNumeric: "tabular-nums",
          },
          text: fmtInt(c.block_count),
        })
      );
      frag.appendChild(row);
    }
    container.appendChild(frag);
  }

  updateConstructRow(constructIndex, visible) {
    const container = this.dom.constructTree;
    if (!container) return;
    const row = container.querySelector(
      `.construct-row[data-construct-index="${constructIndex}"]`
    );
    if (!row) return;
    row.style.opacity = visible ? "1" : "0.55";
    const checkbox = row.querySelector('input[type="checkbox"]');
    if (checkbox && checkbox.checked !== visible) {
      checkbox.checked = visible;
    }
  }

  renderStatsSummary(summary) {
    const container = this.dom.statsSummary;
    if (!container) return;
    clear(container);

    if (!summary) {
      container.appendChild(
        el("div", {
          style: { gridColumn: "1 / -1", color: "var(--muted)", fontSize: "12px" },
          text: "No statistics yet.",
        })
      );
      return;
    }

    const cards = [];
    const addCard = (value, label, extraStyle = null) => {
      cards.push(
        el(
          "div",
          { className: "stat-card", style: extraStyle || undefined },
          el("strong", { text: value, title: value }),
          el("span", { text: label })
        )
      );
    };

    const blockLabel =
      summary.saved_total_block_count !== undefined &&
      summary.saved_total_block_count !== summary.total_blocks
        ? `Blocks (saved ${fmtInt(summary.saved_total_block_count)})`
        : "Blocks";
    addCard(fmtInt(summary.total_blocks), blockLabel);

    const delta = Number(summary.cost_delta ?? 0);
    const deltaPrefix = delta > 0 ? "+" : "";
    addCard(
      fmtFloat(summary.calculated_block_cost, 1),
      `Calc Cost (saved ${fmtFloat(summary.saved_material_cost, 1)}, Δ ${deltaPrefix}${fmtFloat(delta, 1)})`
    );

    addCard(fmtFloat(summary.contained_material_cost, 1), "Contained Cost");
    addCard(fmtFloat(summary.total_weight, 1), "Total Weight");
    addCard(`${fmtInt(summary.total_volume_voxels)} m³`, "Voxel Volume");

    const dims = Array.isArray(summary.dimensions) ? summary.dimensions : null;
    const dimText = dims
      ? `${fmtFloat(dims[0], 0)} × ${fmtFloat(dims[1], 0)} × ${fmtFloat(dims[2], 0)} m`
      : "—";
    addCard(dimText, "Dimensions (W × H × L)");

    addCard(fmtVec3(summary.center_of_mass, 2), "Center of Mass (FtD X, Y, Z)", {
      gridColumn: "1 / -1",
    });

    const unmappedCount = Number(summary.unmapped_guid_count ?? 0);
    if (unmappedCount > 0) {
      const guids = Array.isArray(summary.unmapped_guids) ? summary.unmapped_guids : [];
      const uniqueCount = guids.length;
      const sample = guids.slice(0, 2).join(", ");
      const suffix = uniqueCount > 2 ? ` (+${uniqueCount - 2})` : "";
      const titleText =
        uniqueCount > 0
          ? `${fmtInt(unmappedCount)} Unmapped Block${unmappedCount === 1 ? "" : "s"} (${fmtInt(uniqueCount)} GUID${uniqueCount === 1 ? "" : "s"})`
          : `${fmtInt(unmappedCount)} Unmapped Block${unmappedCount === 1 ? "" : "s"}`;
      addCard(
        titleText,
        sample ? `${sample}${suffix}` : "Rebuild catalog to map unknown blocks.",
        {
          gridColumn: "1 / -1",
          borderColor: "#5b4720",
          background: "#2c2414",
        }
      );
    }

    const frag = document.createDocumentFragment();
    cards.forEach((c) => frag.appendChild(c));
    container.appendChild(frag);
  }

  renderCategoryBreakdown(summary) {
    this._lastSummary = summary || null;
    const container = this.dom.categoryBreakdown;
    if (!container) return;
    clear(container);

    if (!summary) {
      container.appendChild(
        el("div", {
          style: { color: "var(--muted)", fontSize: "12px" },
          text: "No breakdown data.",
        })
      );
      return;
    }

    const makeTab = (id, label) => {
      const active = this.breakdownTab === id;
      return el("button", {
        type: "button",
        className: "button button-secondary",
        style: {
          flex: "1",
          padding: "4px 8px",
          fontSize: "11px",
          borderColor: active ? "#24516a" : undefined,
          background: active ? "#102635" : undefined,
          color: active ? "#dff6ff" : undefined,
        },
        text: label,
        onClick: () => {
          this.breakdownTab = id;
          this.renderCategoryBreakdown(this._lastSummary);
        },
      });
    };

    const tabBar = el(
      "div",
      { style: { display: "flex", gap: "6px", marginBottom: "6px" } },
      makeTab("category", "By Category"),
      makeTab("material", "By Material")
    );
    container.appendChild(tabBar);

    const rowsData =
      this.breakdownTab === "material"
        ? summary.by_material || []
        : summary.by_category || [];

    if (rowsData.length === 0) {
      container.appendChild(
        el("div", { style: { color: "var(--muted)", fontSize: "12px" }, text: "None" })
      );
      return;
    }

    const frag = document.createDocumentFragment();
    for (const row of rowsData) {
      const label = row.label || row.name || "Unknown";
      const statsText = `${fmtInt(row.block_count)} · ${fmtFloat(row.cost, 0)} mat`;
      const rowNode = el(
        "div",
        {
          className: "breakdown-row",
          title: `${label}: ${fmtInt(row.block_count)} blocks, cost ${fmtFloat(row.cost, 1)}, weight ${fmtFloat(row.weight, 1)}`,
        },
        el("span", {
          style: {
            overflow: "hidden",
            textOverflow: "ellipsis",
            whiteSpace: "nowrap",
          },
          text: label,
        }),
        el("span", { text: statsText })
      );
      frag.appendChild(rowNode);
    }
    container.appendChild(frag);
  }

  renderDiffSummary(diffData) {
    const container = this.dom.diffSummary;
    if (!container) return;
    clear(container);

    const summary = diffData?.summary;
    if (!summary) {
      container.appendChild(
        el("div", {
          style: { gridColumn: "1 / -1", color: "var(--muted)", fontSize: "12px" },
          text: "Select Base (A) and Target (B), then click Compare.",
        })
      );
      return;
    }

    const cards = [];
    const addCard = (value, label, opts = {}) => {
      cards.push(
        el(
          "div",
          { className: "stat-card", style: opts.cardStyle || undefined },
          el("strong", {
            className: opts.valueClass || undefined,
            style: opts.valueColor ? { color: opts.valueColor } : undefined,
            text: value,
            title: value,
          }),
          el("span", { text: label, title: label })
        )
      );
    };

    // Origin alignment banner/card
    const alignment = diffData.alignment;
    if (alignment) {
      const offset = Array.isArray(alignment.applied_offset)
        ? alignment.applied_offset
        : [0, 0, 0];
      const isShifted = offset[0] !== 0 || offset[1] !== 0 || offset[2] !== 0;
      if (alignment.enabled && isShifted) {
        const offsetText = `Aligned (${fmtSignedInt(offset[0])}, ${fmtSignedInt(offset[1])}, ${fmtSignedInt(offset[2])} m)`;
        const matchText = `Matches: ${fmtInt(alignment.match_count_unaligned)} → ${fmtInt(alignment.match_count_aligned)}`;
        addCard(offsetText, matchText, {
          cardStyle: {
            gridColumn: "1 / -1",
            borderColor: "#1c5038",
            background: "#10291f",
          },
          valueColor: "#7ee0ae",
        });
      } else if (alignment.enabled) {
        addCard(
          "Origin unshifted (0, 0, 0 m)",
          `Exact matches: ${fmtInt(alignment.match_count_aligned)}`,
          {
            cardStyle: { gridColumn: "1 / -1" },
          }
        );
      } else {
        addCard("Origin alignment disabled", "Direct coordinate comparison", {
          cardStyle: { gridColumn: "1 / -1" },
        });
      }
    }

    // Core diff status counts
    addCard(`+${fmtInt(summary.added_blocks)}`, "Added", {
      valueClass: "diff-delta-pos",
      valueColor: "#5ee69c",
    });
    addCard(`-${fmtInt(summary.removed_blocks)}`, "Removed", {
      valueClass: "diff-delta-neg",
      valueColor: "#ff8085",
    });
    addCard(`~${fmtInt(summary.modified_blocks)}`, "Modified", {
      valueClass: "diff-delta-mod",
      valueColor: "#fbc95c",
    });
    addCard(fmtInt(summary.unchanged_blocks), "Unchanged");

    // Quantitative deltas
    const costTone = deltaTone(summary.calculated_cost_delta);
    addCard(
      fmtSignedFloat(summary.calculated_cost_delta, 1),
      `Cost (${fmtFloat(summary.calculated_cost_a, 0)} → ${fmtFloat(summary.calculated_cost_b, 0)})`,
      { valueClass: costTone.className, valueColor: costTone.color }
    );

    const weightTone = deltaTone(summary.weight_delta);
    addCard(
      fmtSignedFloat(summary.weight_delta, 1),
      `Weight (${fmtFloat(summary.weight_a, 1)} → ${fmtFloat(summary.weight_b, 1)})`,
      { valueClass: weightTone.className, valueColor: weightTone.color }
    );

    const volTone = deltaTone(summary.volume_voxels_delta);
    addCard(
      `${fmtSignedInt(summary.volume_voxels_delta)} m³`,
      `Volume (${fmtInt(summary.volume_voxels_a)} → ${fmtInt(summary.volume_voxels_b)})`,
      { valueClass: volTone.className, valueColor: volTone.color }
    );

    const blocksTone = deltaTone(summary.total_blocks_delta);
    addCard(
      fmtSignedInt(summary.total_blocks_delta),
      `Net Blocks (${fmtInt(summary.total_blocks_a)} → ${fmtInt(summary.total_blocks_b)})`,
      { valueClass: blocksTone.className, valueColor: blocksTone.color }
    );

    // Center of Mass shift
    const dCom = Array.isArray(summary.center_of_mass_delta)
      ? summary.center_of_mass_delta
      : [0, 0, 0];
    const comShift = Number(summary.center_of_mass_shift_m ?? 0);
    addCard(
      `${fmtFloat(comShift, 2)} m`,
      `CoM Shift · Δ(${fmtSignedFloat(dCom[0], 2)}, ${fmtSignedFloat(dCom[1], 2)}, ${fmtSignedFloat(dCom[2], 2)})`,
      {
        cardStyle: { gridColumn: "1 / -1" },
        valueClass: comShift > 0.01 ? "diff-delta-mod" : "",
        valueColor: comShift > 0.01 ? "#fbc95c" : undefined,
      }
    );

    const frag = document.createDocumentFragment();
    cards.forEach((card) => frag.appendChild(card));
    container.appendChild(frag);
  }

  renderDiffBreakdown(diffData) {
    this._lastDiffData = diffData || null;
    const container = this.dom.diffBreakdown;
    if (!container) return;
    clear(container);

    const summary = diffData?.summary;
    if (!summary) {
      container.appendChild(
        el("div", {
          style: { color: "var(--muted)", fontSize: "12px" },
          text: "No diff breakdown yet.",
        })
      );
      return;
    }

    const tabs = [
      { id: "items", label: "Items" },
      { id: "categories", label: "Categories" },
      { id: "materials", label: "Materials" },
      { id: "constructs", label: "Constructs" },
    ];

    const tabBar = el(
      "div",
      {
        style: {
          display: "grid",
          gridTemplateColumns: "repeat(2, minmax(0, 1fr))",
          gap: "5px",
          marginBottom: "8px",
        },
      },
      ...tabs.map(({ id, label }) => {
        const active = this.diffBreakdownTab === id;
        return el("button", {
          type: "button",
          className: "button button-secondary",
          style: {
            padding: "4px 6px",
            fontSize: "11px",
            borderColor: active ? "#24516a" : undefined,
            background: active ? "#102635" : undefined,
            color: active ? "#dff6ff" : undefined,
          },
          text: label,
          onClick: () => {
            this.diffBreakdownTab = id;
            this.renderDiffBreakdown(this._lastDiffData);
          },
        });
      })
    );
    container.appendChild(tabBar);

    const frag = document.createDocumentFragment();

    if (this.diffBreakdownTab === "constructs") {
      const rows = Array.isArray(summary.construct_diffs)
        ? summary.construct_diffs
        : [];
      if (rows.length === 0) {
        container.appendChild(
          el("div", {
            style: { color: "var(--muted)", fontSize: "12px" },
            text: "No construct differences.",
          })
        );
        return;
      }

      for (const row of rows) {
        const name =
          row.name_b ||
          row.name_a ||
          `Construct #${row.diff_construct_index}`;
        const status = row.status || "matched";
        const netTone = deltaTone(row.block_count_delta);
        const shift = Array.isArray(row.mount_shift) ? row.mount_shift : null;
        const hasShift =
          shift &&
          (Math.abs(shift[0]) > 1e-3 ||
            Math.abs(shift[1]) > 1e-3 ||
            Math.abs(shift[2]) > 1e-3);
        const tooltip = [
          `${name} (${status})`,
          `Blocks: ${fmtInt(row.block_count_a)} → ${fmtInt(row.block_count_b)} (${fmtSignedInt(row.block_count_delta)})`,
          `+${fmtInt(row.added_blocks)} / -${fmtInt(row.removed_blocks)} / ~${fmtInt(row.modified_blocks)} / =${fmtInt(row.unchanged_blocks)}`,
          hasShift ? `Mount shift: ${fmtVec3(shift, 2)}` : null,
        ]
          .filter(Boolean)
          .join(" | ");

        const rightMeta = el(
          "div",
          {
            style: {
              display: "inline-flex",
              alignItems: "center",
              gap: "5px",
              whiteSpace: "nowrap",
              fontSize: "11px",
              fontVariantNumeric: "tabular-nums",
            },
          },
          row.added_blocks > 0
            ? el("span", {
                className: "diff-delta-pos",
                style: { color: "#5ee69c" },
                text: `+${fmtInt(row.added_blocks)}`,
              })
            : null,
          row.removed_blocks > 0
            ? el("span", {
                className: "diff-delta-neg",
                style: { color: "#ff8085" },
                text: `-${fmtInt(row.removed_blocks)}`,
              })
            : null,
          row.modified_blocks > 0
            ? el("span", {
                className: "diff-delta-mod",
                style: { color: "#fbc95c" },
                text: `~${fmtInt(row.modified_blocks)}`,
              })
            : null,
          row.added_blocks === 0 &&
            row.removed_blocks === 0 &&
            row.modified_blocks === 0
            ? el("span", {
                className: netTone.className || undefined,
                style: { color: "var(--muted)" },
                text: "unchanged",
              })
            : null
        );

        frag.appendChild(
          el(
            "div",
            { className: "breakdown-row", title: tooltip },
            el("span", {
              style: {
                overflow: "hidden",
                textOverflow: "ellipsis",
                whiteSpace: "nowrap",
              },
              text:
                status === "added"
                  ? `${name} [Added]`
                  : status === "removed"
                    ? `${name} [Removed]`
                    : name,
            }),
            rightMeta
          )
        );
      }

      container.appendChild(frag);
      return;
    }

    const rowsData =
      this.diffBreakdownTab === "categories"
        ? summary.category_deltas || []
        : this.diffBreakdownTab === "materials"
          ? summary.material_deltas || []
          : summary.item_deltas || [];

    if (rowsData.length === 0) {
      container.appendChild(
        el("div", {
          style: { color: "var(--muted)", fontSize: "12px" },
          text: "No differences in this group.",
        })
      );
      return;
    }

    for (const row of rowsData) {
      const label =
        row.display_name || row.label || row.name || row.guid || "Unknown";
      const countTone = deltaTone(row.count_delta);
      const costTone = deltaTone(row.cost_delta);
      const tooltip = [
        label,
        row.category_label ? `[${row.category_label}]` : null,
        `Count: ${fmtInt(row.count_a)} → ${fmtInt(row.count_b)} (${fmtSignedInt(row.count_delta)})`,
        `Cost Δ: ${fmtSignedFloat(row.cost_delta, 1)}`,
        Number.isFinite(row.weight_delta)
          ? `Weight Δ: ${fmtSignedFloat(row.weight_delta, 1)}`
          : null,
      ]
        .filter(Boolean)
        .join(" | ");

      const rightBlock = el(
        "div",
        {
          style: {
            display: "inline-flex",
            alignItems: "center",
            gap: "6px",
            whiteSpace: "nowrap",
            fontSize: "11px",
            fontVariantNumeric: "tabular-nums",
          },
        },
        el("span", {
          className: countTone.className || undefined,
          style: { color: countTone.color, fontWeight: "600" },
          text: fmtSignedInt(row.count_delta),
        }),
        el("span", {
          className: costTone.className || undefined,
          style: { color: costTone.color },
          text: `${fmtSignedFloat(row.cost_delta, 0)} mat`,
        })
      );

      frag.appendChild(
        el(
          "div",
          { className: "breakdown-row", title: tooltip },
          el("span", {
            style: {
              overflow: "hidden",
              textOverflow: "ellipsis",
              whiteSpace: "nowrap",
            },
            text: label,
          }),
          rightBlock
        )
      );
    }

    container.appendChild(frag);
  }

  renderLintSummary(lintData) {
    const container = this.dom.lintSummary;
    if (!container) return;
    clear(container);

    const summary = lintData?.summary;
    if (!summary) {
      container.appendChild(
        el("div", {
          style: { gridColumn: "1 / -1", color: "var(--muted)", fontSize: "12px" },
          text: "Select a blueprint and click Run Vulnerability Lint.",
        })
      );
      return;
    }

    const cards = [];
    const addCard = (value, label, opts = {}) => {
      cards.push(
        el(
          "div",
          { className: "stat-card", style: opts.cardStyle || undefined },
          el("strong", {
            style: opts.valueColor ? { color: opts.valueColor } : undefined,
            text: value,
            title: value,
          }),
          el("span", { text: label, title: label })
        )
      );
    };

    const critCount = Number(summary.critical_count ?? 0);
    const warnCount = Number(summary.warning_count ?? 0);
    const infoCount = Number(summary.info_count ?? 0);
    const flaggedBlocks = Number(summary.flagged_blocks ?? 0);
    const healthyBlocks = Number(summary.healthy_blocks ?? 0);
    const mainCompBlocks = Number(summary.main_component_blocks ?? 0);
    const floatingIslands = Number(summary.floating_island_count ?? 0);
    const chokepoints = Number(summary.chokepoint_count ?? 0);

    addCard(fmtInt(critCount), "Critical", {
      valueColor: critCount > 0 ? "#ff8085" : "#7ee0ae",
      cardStyle:
        critCount > 0
          ? { borderColor: "#633037", background: "#241418" }
          : undefined,
    });
    addCard(fmtInt(warnCount), "Warning", {
      valueColor: warnCount > 0 ? "#fbc95c" : "#7ee0ae",
      cardStyle:
        warnCount > 0
          ? { borderColor: "#5b4720", background: "#231d12" }
          : undefined,
    });
    addCard(fmtInt(infoCount), "Info", {
      valueColor: infoCount > 0 ? "#5fd3fa" : undefined,
    });
    addCard(
      `${fmtInt(flaggedBlocks)} / ${fmtInt(healthyBlocks)}`,
      "Flagged / Healthy blocks"
    );

    addCard(
      fmtInt(mainCompBlocks),
      chokepoints > 0
        ? `Main Component (${fmtInt(chokepoints)} chokepoint${chokepoints === 1 ? "" : "s"})`
        : "Main Component"
    );
    addCard(fmtInt(floatingIslands), "Floating Islands", {
      valueColor: floatingIslands > 0 ? "#fbc95c" : "#7ee0ae",
    });

    const audited = summary.audited_counts || {};
    const auditedText = [
      `Heart ${fmtInt(audited.heart ?? 0)}`,
      `Volatile ${fmtInt(audited.volatile ?? 0)}`,
      `Weapons ${fmtInt(audited.weapons ?? 0)}`,
      `Engines ${fmtInt(audited.engines ?? 0)}`,
    ].join(" · ");
    addCard(auditedText, "Audited Vital Blocks", {
      cardStyle: { gridColumn: "1 / -1" },
    });

    const truncated = Number(summary.truncated_findings_count ?? 0);
    if (truncated > 0) {
      addCard(
        `${fmtInt(summary.returned_findings)} / ${fmtInt(summary.total_findings)} findings shown`,
        `${fmtInt(truncated)} truncated in list (all blocks colored in viewport)`,
        {
          cardStyle: {
            gridColumn: "1 / -1",
            borderColor: "#5b4720",
            background: "#2c2414",
          },
          valueColor: "#fbc95c",
        }
      );
    }

    const frag = document.createDocumentFragment();
    cards.forEach((card) => frag.appendChild(card));
    container.appendChild(frag);
  }

  renderLintFindings(
    findings,
    {
      groupFilter = "all",
      searchQuery = "",
      selectedFindingId = null,
      onSelectFinding = null,
    } = {}
  ) {
    const container = this.dom.lintFindingsList;
    if (!container) return;
    clear(container);

    if (!Array.isArray(findings)) {
      container.appendChild(
        el("div", {
          style: { color: "var(--muted)", fontSize: "12px", padding: "4px 2px" },
          text: "Run a vulnerability lint to inspect findings.",
        })
      );
      return;
    }

    const group = String(groupFilter || "all").toLowerCase();
    const q = String(searchQuery || "").trim().toLowerCase();

    const filtered = findings.filter((f) => {
      if (!f) return false;
      if (group !== "all" && String(f.rule_group || "").toLowerCase() !== group) {
        return false;
      }
      if (q) {
        const hay = [
          f.title,
          f.rule_id,
          f.rule_group,
          f.severity,
          f.block_name,
          f.construct_name,
          f.category_label,
          f.message,
        ]
          .filter(Boolean)
          .join(" ")
          .toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    if (filtered.length === 0) {
      container.appendChild(
        el("div", {
          style: { color: "var(--muted)", fontSize: "12px", padding: "4px 2px" },
          text:
            findings.length === 0
              ? "No vulnerabilities detected with the active rules."
              : "No findings match the current filter.",
        })
      );
      return;
    }

    const frag = document.createDocumentFragment();
    for (const finding of filtered) {
      const meta = getLintSeverityMeta(finding.severity);
      const isSelected = Boolean(
        selectedFindingId && finding.finding_id === selectedFindingId
      );
      const groupLabel =
        LINT_GROUP_LABELS[finding.rule_group] || finding.rule_group || "";

      const metaParts = [
        finding.block_name || "Block",
        finding.construct_name || null,
        Array.isArray(finding.local_position)
          ? fmtIntVec3(finding.local_position)
          : null,
      ].filter(Boolean);

      if (Number.isFinite(finding.detached_count)) {
        metaParts.push(
          `severs ${fmtInt(finding.detached_count)} (${fmtFloat(finding.detached_pct, 1)}%)`
        );
      }

      const handleActivate = () => {
        if (typeof onSelectFinding === "function") {
          onSelectFinding(finding);
        }
      };

      const card = el(
        "div",
        {
          role: "button",
          tabIndex: 0,
          className: isSelected ? "lint-finding active" : "lint-finding",
          "aria-current": isSelected ? "true" : null,
          dataset: {
            findingId: finding.finding_id || "",
            severity: finding.severity || "info",
          },
          style: {
            display: "flex",
            flexDirection: "column",
            gap: "4px",
            borderLeft: `3px solid ${meta.accent}`,
          },
          title: finding.message || finding.title || finding.rule_id || "",
          onClick: handleActivate,
          onKeydown: (event) => {
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              handleActivate();
            }
          },
        },
        el(
          "div",
          {
            style: {
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "6px",
            },
          },
          el(
            "div",
            {
              style: {
                display: "inline-flex",
                alignItems: "center",
                gap: "5px",
                minWidth: "0",
              },
            },
            el("span", {
              className: "badge",
              style: {
                padding: "1px 6px",
                fontSize: "9px",
                color: meta.color,
                background: meta.bg,
                borderColor: meta.border,
              },
              text: meta.short,
            }),
            el("span", {
              style: {
                fontSize: "10px",
                color: "var(--muted)",
                fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace",
                overflow: "hidden",
                textOverflow: "ellipsis",
                whiteSpace: "nowrap",
              },
              text: finding.rule_id || "",
            })
          ),
          groupLabel
            ? el("span", {
                style: {
                  fontSize: "9px",
                  color: "#7e90a8",
                  textTransform: "uppercase",
                  letterSpacing: "0.06em",
                  flex: "0 0 auto",
                },
                text: groupLabel,
              })
            : null
        ),
        el("div", {
          className: "lint-finding-title",
          style: {
            fontSize: "12px",
            fontWeight: isSelected ? "650" : "550",
            color: "var(--text)",
            lineHeight: "1.3",
          },
          text: finding.title || finding.rule_id || "Vulnerability finding",
        }),
        el("div", {
          style: {
            fontSize: "10px",
            color: "var(--muted)",
            overflow: "hidden",
            textOverflow: "ellipsis",
            whiteSpace: "nowrap",
          },
          text: metaParts.join(" · "),
        })
      );

      frag.appendChild(card);
    }

    container.appendChild(frag);
  }

  clearInspector() {
    if (this.dom.inspectorEmpty) {
      this.dom.inspectorEmpty.classList.remove("hidden");
    }
    if (this.dom.inspectorContent) {
      this.dom.inspectorContent.classList.add("hidden");
      clear(this.dom.inspectorContent);
    }
  }

  renderInspectorLoading() {
    if (this.dom.inspectorEmpty) {
      this.dom.inspectorEmpty.classList.add("hidden");
    }
    if (this.dom.inspectorContent) {
      this.dom.inspectorContent.classList.remove("hidden");
      clear(this.dom.inspectorContent);
      this.dom.inspectorContent.appendChild(
        el("div", {
          style: { color: "var(--muted)", fontSize: "12px" },
          text: "Loading block details…",
        })
      );
    }
  }

  renderInspectorError(message) {
    if (this.dom.inspectorEmpty) {
      this.dom.inspectorEmpty.classList.add("hidden");
    }
    if (this.dom.inspectorContent) {
      this.dom.inspectorContent.classList.remove("hidden");
      clear(this.dom.inspectorContent);
      this.dom.inspectorContent.appendChild(
        el("div", {
          className: "badge badge-danger",
          style: { whiteSpace: "normal", borderRadius: "6px", padding: "8px 10px" },
          text: message || "Failed to load block details.",
        })
      );
    }
  }

  _buildBlockDetailSections(detail) {
    const gridItem = (label, value, fullWidth = false) =>
      el(
        "div",
        { style: fullWidth ? { gridColumn: "1 / -1" } : undefined },
        label,
        el("strong", { text: value })
      );

    // 1. Block Header & Badges
    const titleSection = el(
      "section",
      { className: "inspector-section" },
      el("div", {
        style: { fontSize: "15px", fontWeight: "650", color: "var(--text)" },
        text: detail.display_name || detail.raw_name || "Unknown Block",
      }),
      detail.raw_name && detail.raw_name !== detail.display_name
        ? el("div", {
            style: { color: "var(--muted)", fontSize: "11px", marginTop: "2px" },
            text: detail.raw_name,
          })
        : null,
      el(
        "div",
        {
          style: {
            display: "flex",
            flexWrap: "wrap",
            gap: "6px",
            marginTop: "8px",
          },
        },
        el("span", {
          className: "badge badge-ok",
          text: detail.category_label || detail.category || "Uncategorized",
        }),
        detail.material_group
          ? el("span", {
              className: "badge",
              style: {
                color: "#c5d1df",
                background: "#1a2433",
                borderColor: "#32445c",
              },
              text: detail.material_group,
            })
          : null,
        detail.mapped === false
          ? el("span", { className: "badge badge-warn", text: "Unmapped GUID" })
          : null,
        detail.has_block_data === true
          ? el("span", {
              className: "badge badge-warn",
              title: "Block carries binary BlockData",
              text:
                Number.isFinite(Number(detail.block_data_bytes)) &&
                Number(detail.block_data_bytes) >= 0
                  ? `BlockData: ${fmtBytes(Number(detail.block_data_bytes))}`
                  : "BlockData",
            })
          : null
      )
    );

    // 2. Metrics
    const metricsSection = el(
      "section",
      { className: "inspector-section" },
      el("h3", { text: "Metrics" }),
      el(
        "div",
        { className: "inspector-grid" },
        gridItem("Cost", fmtFloat(detail.cost, 1)),
        gridItem("Weight", fmtFloat(detail.weight, 2)),
        gridItem("Health (HP)", fmtFloat(detail.health, 0)),
        gridItem("Armour (AC)", fmtFloat(detail.armour_class, 1))
      )
    );

    // 3. Identity & Transform
    const identitySection = el(
      "section",
      { className: "inspector-section" },
      el("h3", { text: "Identity & Coordinates" }),
      el(
        "div",
        { className: "inspector-grid" },
        gridItem(
          "Construct",
          `${detail.construct_name || "Construct"} (#${detail.construct_index})`,
          true
        ),
        gridItem("Block ID", String(detail.block_id ?? "—")),
        gridItem("Block Index", String(detail.block_index)),
        gridItem("Local Coords", fmtIntVec3(detail.local_position)),
        gridItem("World Center", fmtVec3(detail.world_center, 2)),
        gridItem("Rotation Index", String(detail.rotation_index ?? "—")),
        gridItem("Color Index", String(detail.color_index ?? "—")),
        gridItem(
          "Size Footprint",
          `${fmtIntVec3(detail.size_neg)} .. ${fmtIntVec3(detail.size_pos)}`
        ),
        gridItem("Voxels", `${fmtInt(detail.voxel_count)} m³`),
        gridItem("GUID", detail.guid || "—", true),
        gridItem(
          "Mesh GUID",
          detail.mesh_guid || "None (box fallback)",
          true
        ),
        detail.has_block_data === true
          ? gridItem(
              "Binary BlockData",
              Number.isFinite(Number(detail.block_data_bytes)) &&
                Number(detail.block_data_bytes) >= 0
                ? fmtBytes(Number(detail.block_data_bytes))
                : "Present",
              true
            )
          : null,
        Array.isArray(detail.string_data) && detail.string_data.length > 0
          ? gridItem(
              "String Data",
              `${fmtInt(detail.string_data.length)} ${detail.string_data.length === 1 ? "entry" : "entries"}`,
              true
            )
          : null
      )
    );

    // 4. Flags
    const flags = detail.flags || {};
    const explosionVal = Number(flags.explosion_on_death ?? 0);
    const flamVal = Number(flags.flammability ?? 0);

    const flagBadge = (label, active, warn = false) =>
      el("span", {
        className: active
          ? warn
            ? "badge badge-warn"
            : "badge badge-ok"
          : "badge",
        style: active
          ? undefined
          : {
              color: "#6b7c93",
              background: "#111821",
              borderColor: "var(--border)",
            },
        text: label,
      });

    const flagsSection = el(
      "section",
      { className: "inspector-section" },
      el("h3", { text: "Flags" }),
      el(
        "div",
        { style: { display: "flex", flexWrap: "wrap", gap: "6px" } },
        flagBadge("WaterTight", Boolean(flags.water_tight)),
        flagBadge("Structural", Boolean(flags.structural_component)),
        flagBadge(
          explosionVal > 0 ? `Explosion: ${explosionVal}` : "Explosion: 0",
          explosionVal > 0,
          true
        ),
        flagBadge(
          `Flammability: ${fmtFloat(flamVal, 2)}`,
          flamVal > 0,
          true
        ),
        flagBadge("HEAT/HESH", Boolean(flags.armour_for_heat_and_hesh))
      )
    );

    // 5. 6-face AttachDirections Grid
    const attach = detail.attach_directions || {};
    const faces = [
      { key: "up", short: "Up", label: "Up" },
      { key: "forwards", short: "Fwd", label: "Forwards" },
      { key: "right", short: "R", label: "Right" },
      { key: "down", short: "Dn", label: "Down" },
      { key: "back", short: "Bk", label: "Back" },
      { key: "left", short: "L", label: "Left" },
    ];

    const attachSection = el(
      "section",
      { className: "inspector-section", style: { borderBottom: "0" } },
      el("h3", { text: "Attach Directions" }),
      el(
        "div",
        { className: "attach-grid" },
        ...faces.map(({ key, short, label }) => {
          const ok = Boolean(attach[key]);
          return el("div", {
            className: ok ? "attach-face active" : "attach-face",
            title: `${label}: ${ok ? "Attachable" : "Not attachable"}`,
            "aria-label": `${label}: ${ok ? "Attachable" : "Not attachable"}`,
            text: short,
          });
        })
      )
    );

    return [
      titleSection,
      metricsSection,
      identitySection,
      flagsSection,
      attachSection,
    ];
  }

  renderBlockDetail(detail) {
    const content = this.dom.inspectorContent;
    if (!content) return;

    if (this.dom.inspectorEmpty) {
      this.dom.inspectorEmpty.classList.add("hidden");
    }
    content.classList.remove("hidden");
    clear(content);

    for (const sec of this._buildBlockDetailSections(detail)) {
      content.appendChild(sec);
    }
  }

  renderDiffBlockDetail(detail) {
    const content = this.dom.inspectorContent;
    if (!content) return;

    if (this.dom.inspectorEmpty) {
      this.dom.inspectorEmpty.classList.add("hidden");
    }
    content.classList.remove("hidden");
    clear(content);

    const statusKey = String(detail?.status || "unchanged").toLowerCase();
    const statusMeta =
      DIFF_STATUS_META[statusKey] || DIFF_STATUS_META.unchanged;
    const reasons = Array.isArray(detail?.change_reasons)
      ? detail.change_reasons
      : [];

    // 1. Diff Status Header
    const diffHeaderSection = el(
      "section",
      { className: "inspector-section" },
      el(
        "div",
        {
          style: {
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "8px",
            flexWrap: "wrap",
          },
        },
        el("span", {
          className: statusMeta.className,
          style: statusMeta.style,
          text: statusMeta.label,
        }),
        el("span", {
          style: {
            color: "var(--muted)",
            fontSize: "11px",
            fontVariantNumeric: "tabular-nums",
          },
          text: `Instance #${detail?.instance_index ?? "—"}`,
        })
      ),
      el(
        "div",
        {
          className: "inspector-grid",
          style: { marginTop: "10px" },
        },
        el(
          "div",
          {},
          "Construct",
          el("strong", { text: detail?.construct_name || "Main Hull" })
        ),
        el(
          "div",
          {},
          "Aligned Coords",
          el("strong", { text: fmtIntVec3(detail?.aligned_position) })
        )
      ),
      statusKey === "modified" && reasons.length > 0
        ? el(
            "div",
            {
              style: {
                display: "flex",
                flexWrap: "wrap",
                gap: "5px",
                marginTop: "9px",
              },
            },
            ...reasons.map((reason) =>
              el("span", {
                className: "badge badge-warn",
                text: formatChangeReason(reason),
              })
            )
          )
        : null
    );
    content.appendChild(diffHeaderSection);

    const baseBlock = detail?.base_block || null;
    const targetBlock = detail?.target_block || null;

    if (statusKey === "modified" && baseBlock && targetBlock) {
      const fields = [
        {
          label: "Display Name",
          a: baseBlock.display_name || baseBlock.raw_name || "Unknown",
          b: targetBlock.display_name || targetBlock.raw_name || "Unknown",
        },
        {
          label: "Material",
          a: baseBlock.material_group || "—",
          b: targetBlock.material_group || "—",
        },
        {
          label: "Rotation (BLR)",
          a: String(baseBlock.rotation_index ?? "—"),
          b: String(targetBlock.rotation_index ?? "—"),
        },
        {
          label: "Cost",
          a: fmtFloat(baseBlock.cost, 1),
          b: fmtFloat(targetBlock.cost, 1),
        },
        {
          label: "Weight",
          a: fmtFloat(baseBlock.weight, 2),
          b: fmtFloat(targetBlock.weight, 2),
        },
        {
          label: "Health (HP)",
          a: fmtFloat(baseBlock.health, 0),
          b: fmtFloat(targetBlock.health, 0),
        },
        {
          label: "Armor Class (AC)",
          a: fmtFloat(baseBlock.armour_class, 1),
          b: fmtFloat(targetBlock.armour_class, 1),
        },
        {
          label: "GUID",
          a: baseBlock.guid || "—",
          b: targetBlock.guid || "—",
        },
        {
          label: "Mesh GUID",
          a: baseBlock.mesh_guid || "None (box fallback)",
          b: targetBlock.mesh_guid || "None (box fallback)",
        },
      ];

      const buildColumn = (title, headerClass, headerColor, sideKey) =>
        el(
          "div",
          {},
          el("div", {
            className: headerClass,
            style: {
              fontSize: "11px",
              fontWeight: "700",
              marginBottom: "8px",
              paddingBottom: "5px",
              borderBottom: "1px solid var(--border)",
              color: headerColor,
            },
            text: title,
          }),
          ...fields.map((field) => {
            const changed = field.a !== field.b;
            const val = field[sideKey];
            return el(
              "div",
              {
                style: {
                  marginBottom: "7px",
                  padding: changed ? "3px 5px" : "0",
                  borderRadius: changed ? "4px" : undefined,
                  background: changed ? "#1c2432" : undefined,
                },
              },
              el("div", {
                style: { color: "var(--muted)", fontSize: "9px" },
                text: field.label,
              }),
              el("strong", {
                style: {
                  display: "block",
                  fontSize: "11px",
                  fontWeight: changed ? "650" : "500",
                  color: changed
                    ? sideKey === "a"
                      ? "#ff8085"
                      : "#5ee69c"
                    : "var(--text)",
                  overflowWrap: "anywhere",
                },
                text: val,
              })
            );
          })
        );

      const compareSection = el(
        "section",
        { className: "inspector-section", style: { borderBottom: "0" } },
        el("h3", { text: "Base (A) vs Target (B)" }),
        el(
          "div",
          { className: "diff-compare-grid" },
          buildColumn("Base (A)", "diff-delta-neg", "#ff8085", "a"),
          buildColumn("Target (B)", "diff-delta-pos", "#5ee69c", "b")
        )
      );
      content.appendChild(compareSection);
      return;
    }

    const singleBlock = targetBlock || baseBlock;
    if (singleBlock) {
      for (const sec of this._buildBlockDetailSections(singleBlock)) {
        content.appendChild(sec);
      }
    }
  }

  _buildArmorLayerPill(layer) {
    const kind = String(layer?.kind || "internal").toLowerCase();
    const thickness = fmtInt(layer?.thickness_m ?? 0);
    const label = layer?.label || (kind === "air" ? "Air Gap" : "Internal");

    if (kind === "armor") {
      const ac = Number(layer?.max_ac ?? 0);
      const pillStyle =
        ac >= 48
          ? {
              color: "#d8b4fe",
              background: "#26183b",
              borderColor: "#58348a",
            }
          : ac >= 30
            ? {
                color: "#7ee0ae",
                background: "#10291f",
                borderColor: "#1c5038",
              }
            : {
                color: "#fbc95c",
                background: "#2c2414",
                borderColor: "#5b4720",
              };
      return el("span", {
        className: "armor-layer-pill armor",
        style: {
          display: "inline-flex",
          alignItems: "center",
          borderColor: pillStyle.borderColor,
          background: pillStyle.background,
          color: pillStyle.color,
          fontSize: "10px",
          fontWeight: "600",
        },
        title: `${label} (${thickness}m, AC ${fmtFloat(ac, 0)})`,
        text: `${label} ${thickness}m`,
      });
    }

    if (kind === "air") {
      return el("span", {
        className: "armor-layer-pill air",
        style: {
          display: "inline-flex",
          alignItems: "center",
          borderStyle: "dashed",
          fontSize: "10px",
          fontWeight: "600",
        },
        title: `Internal air gap (${thickness}m)`,
        text: `Air Gap ${thickness}m`,
      });
    }

    return el("span", {
      className: "armor-layer-pill internal",
      style: {
        display: "inline-flex",
        alignItems: "center",
        fontSize: "10px",
      },
      title: `${label} (${thickness}m)`,
      text: `${label} ${thickness}m`,
    });
  }

  renderLintBlockDetail(
    detail,
    { activeFinding = null, options = null, onFocus3D = null, onSliceToLayer = null } = {}
  ) {
    const content = this.dom.inspectorContent;
    if (!content) return;

    if (this.dom.inspectorEmpty) {
      this.dom.inspectorEmpty.classList.add("hidden");
    }
    content.classList.remove("hidden");
    clear(content);

    if (!detail) return;

    const sevMeta = getLintSeverityMeta(detail.severity);
    const block = detail.block || null;
    const findings = Array.isArray(detail.findings) ? detail.findings : [];
    const armorProfile =
      detail.armor_profile || activeFinding?.armor_profile || null;
    const roles = Array.isArray(block?.roles) ? block.roles : [];

    // 1. Lint Status Header + Quick Actions
    const headerSection = el(
      "section",
      { className: "inspector-section" },
      el(
        "div",
        {
          style: {
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "8px",
            flexWrap: "wrap",
          },
        },
        el("span", {
          className: "badge",
          style: {
            color: sevMeta.color,
            background: sevMeta.bg,
            borderColor: sevMeta.border,
          },
          text: sevMeta.label,
        }),
        el("span", {
          style: {
            color: "var(--muted)",
            fontSize: "11px",
            fontVariantNumeric: "tabular-nums",
          },
          text: `Instance #${detail.instance_index ?? "—"}`,
        })
      ),
      el(
        "div",
        {
          className: "lint-inspector-actions",
        },
        el("button", {
          type: "button",
          className: "button button-secondary",
          style: { fontSize: "11px", padding: "5px 8px" },
          text: "Focus 3D",
          onClick: () => {
            if (typeof onFocus3D === "function") {
              onFocus3D(detail);
            }
          },
        }),
        el("button", {
          type: "button",
          className: "button button-primary",
          style: { fontSize: "11px", padding: "5px 8px" },
          text: "Slice to layer",
          onClick: () => {
            if (typeof onSliceToLayer === "function") {
              onSliceToLayer(detail);
            }
          },
        })
      ),
      roles.length > 0 || block?.class_name
        ? el(
            "div",
            {
              style: {
                display: "flex",
                flexWrap: "wrap",
                gap: "5px",
                marginTop: "8px",
              },
            },
            ...roles.map((role) =>
              el("span", {
                className: "badge",
                style: {
                  color: "#c5d1df",
                  background: "#182330",
                  borderColor: "#32445c",
                  fontSize: "10px",
                },
                text: `role:${role}`,
              })
            ),
            block?.class_name
              ? el("span", {
                  className: "badge",
                  style: {
                    color: "#8b9bb4",
                    background: "#111821",
                    borderColor: "var(--border)",
                    fontSize: "10px",
                  },
                  text: block.class_name,
                })
              : null
          )
        : null
    );
    content.appendChild(headerSection);

    // 2. Lint Findings on This Block
    const findingsSection = el(
      "section",
      { className: "inspector-section" },
      el("h3", {
        text:
          findings.length > 0
            ? `Findings (${fmtInt(findings.length)})`
            : "Findings",
      })
    );

    if (findings.length === 0) {
      findingsSection.appendChild(
        el("div", {
          style: { color: "var(--muted)", fontSize: "12px" },
          text: "No lint findings flagged on this block.",
        })
      );
    } else {
      const listWrap = el("div", {
        style: { display: "flex", flexDirection: "column", gap: "8px" },
      });
      for (const f of findings) {
        const fMeta = getLintSeverityMeta(f.severity);
        const isActive = Boolean(
          activeFinding?.finding_id && f.finding_id === activeFinding.finding_id
        );
        const relatedCount = Array.isArray(f.related_instance_indices)
          ? f.related_instance_indices.length
          : 0;

        listWrap.appendChild(
          el(
            "div",
            {
              className: isActive
                ? "lint-detail-finding active"
                : "lint-detail-finding",
              style: {
                padding: "8px 9px",
                borderRadius: "6px",
                border: `1px solid ${isActive ? "#38bdf8" : "var(--border)"}`,
                borderLeft: `3px solid ${fMeta.accent}`,
                background: isActive ? "#102331" : "#111821",
                display: "flex",
                flexDirection: "column",
                gap: "5px",
              },
            },
            el(
              "div",
              {
                style: {
                  display: "flex",
                  alignItems: "center",
                  gap: "6px",
                  flexWrap: "wrap",
                },
              },
              el("span", {
                className: "badge",
                style: {
                  padding: "1px 6px",
                  fontSize: "9px",
                  color: fMeta.color,
                  background: fMeta.bg,
                  borderColor: fMeta.border,
                },
                text: fMeta.label,
              }),
              el("span", {
                style: {
                  fontSize: "10px",
                  color: "var(--muted)",
                  fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace",
                },
                text: f.rule_id || "",
              })
            ),
            f.title
              ? el("div", {
                  style: {
                    fontSize: "12px",
                    fontWeight: "650",
                    color: "var(--text)",
                  },
                  text: f.title,
                })
              : null,
            f.message
              ? el("div", {
                  style: {
                    fontSize: "11px",
                    color: "#cbd7e5",
                    lineHeight: "1.4",
                  },
                  text: f.message,
                })
              : null,
            Number.isFinite(f.detached_count)
              ? el("div", {
                  style: {
                    fontSize: "11px",
                    fontWeight: "600",
                    color: "#fbc95c",
                    padding: "4px 6px",
                    borderRadius: "4px",
                    background: "#261f12",
                    border: "1px solid #5b4720",
                  },
                  text: `Chokepoint impact: severs ${fmtInt(f.detached_count)} blocks (${fmtFloat(f.detached_pct, 1)}% of main hull)`,
                })
              : null,
            relatedCount > 0
              ? el("div", {
                  style: { fontSize: "10px", color: "#9eb0c7" },
                  text: `${fmtInt(relatedCount)} related block${relatedCount === 1 ? "" : "s"} highlighted in viewport`,
                })
              : null,
            f.caveat
              ? el("div", {
                  className: "lint-caveat",
                  text: `Note: ${f.caveat}`,
                })
              : null
          )
        );
      }
      findingsSection.appendChild(listWrap);
    }
    content.appendChild(findingsSection);

    // 3. 6-Axis Cardinal Armor Profile
    if (armorProfile && typeof armorProfile === "object") {
      const minArmorM = Number.isFinite(Number(options?.min_armor_m))
        ? Number(options.min_armor_m)
        : 2;
      const minArmorAc = Number.isFinite(Number(options?.min_armor_ac))
        ? Number(options.min_armor_ac)
        : 30;
      const axisRows = [];
      for (const { key, fallbackLabel } of ARMOR_AXIS_ORDER) {
        const ray = armorProfile[key];
        if (!ray || typeof ray !== "object") continue;

        const solidM = Number(ray.solid_armor_m ?? 0);
        const airM = Number(ray.air_gap_m ?? 0);
        const maxAc = Number(ray.max_ac ?? 0);
        const isExposed = Boolean(ray.exposed) || solidM <= 0;
        const isThin =
          !isExposed &&
          (solidM < minArmorM || (key !== "neg_y" && maxAc < minArmorAc));

        const statusStyle = isExposed
          ? { color: "#ff8085", bg: "#301a1d", border: "#633037" }
          : isThin
            ? { color: "#fbc95c", bg: "#2c2414", border: "#5b4720" }
            : { color: "#7ee0ae", bg: "#10291f", border: "#1c5038" };

        const summaryText = isExposed
          ? "Exposed (0m)"
          : `${fmtInt(solidM)}m · AC ${fmtFloat(maxAc, 0)}${airM > 0 ? ` · ${fmtInt(airM)}m air` : ""}`;

        const layers = Array.isArray(ray.layers) ? ray.layers : [];
        const pills =
          layers.length > 0
            ? layers.map((layer) => this._buildArmorLayerPill(layer))
            : [
                el("span", {
                  className: "armor-layer-pill exposed",
                  style: {
                    display: "inline-flex",
                    alignItems: "center",
                    fontSize: "10px",
                    fontWeight: "600",
                  },
                  text: "Exposed",
                }),
              ];

        axisRows.push(
          el(
            "div",
            {
              className: "armor-axis-row",
              style: {
                padding: "7px 8px",
                borderRadius: "5px",
                border: "1px solid var(--border)",
                background: "#111821",
                display: "flex",
                flexDirection: "column",
                gap: "5px",
              },
              title: ray.profile_text || "",
            },
            el(
              "div",
              {
                style: {
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: "6px",
                },
              },
              el("span", {
                style: {
                  fontSize: "11px",
                  fontWeight: "600",
                  color: "var(--text)",
                },
                text: ray.label || fallbackLabel,
              }),
              el("span", {
                className: "badge",
                style: {
                  padding: "1px 6px",
                  fontSize: "10px",
                  color: statusStyle.color,
                  background: statusStyle.bg,
                  borderColor: statusStyle.border,
                },
                text: summaryText,
              })
            ),
            el(
              "div",
              {
                style: {
                  display: "flex",
                  flexWrap: "wrap",
                  gap: "4px",
                },
              },
              ...pills
            )
          )
        );
      }

      if (axisRows.length > 0) {
        const armorSection = el(
          "section",
          { className: "inspector-section" },
          el("h3", { text: "6-Axis Armor Profile" }),
          el(
            "div",
            {
              className: "armor-profile-list",
              style: { display: "flex", flexDirection: "column", gap: "6px" },
            },
            ...axisRows
          )
        );
        content.appendChild(armorSection);
      }
    }

    // 4. Full Block Metadata
    if (block) {
      for (const sec of this._buildBlockDetailSections(block)) {
        content.appendChild(sec);
      }
    }
  }

  setStatus(message, level = "info") {
    const node = this.dom.statusText;
    if (!node) return;
    node.textContent = message;
    if (level === "error") {
      node.style.color = "#ff9292";
    } else if (level === "warn") {
      node.style.color = "#fbbf24";
    } else if (level === "ok") {
      node.style.color = "#7ee0ae";
    } else {
      node.style.color = "";
    }
  }

  setStatusMetrics(
    visibleCount,
    totalCount,
    cameraMode,
    sliceState = null,
    cameraLookMode = "orbit"
  ) {
    const node = this.dom.statusMetrics;
    if (!node) return;
    clear(node);

    const countText =
      totalCount > 0
        ? `${fmtInt(visibleCount)} / ${fmtInt(totalCount)} blocks`
        : "0 blocks";

    const lookSuffix = cameraLookMode === "fps" ? " (FPS Look)" : "";
    let modeText = `Camera: perspective${lookSuffix}`;
    if (cameraMode === "ortho2d" && sliceState) {
      modeText = `Camera: 2D ortho (${sliceState.axis.toUpperCase()} = ${sliceState.value} m)`;
    } else if (sliceState?.enabled) {
      const modeLabel = sliceState.mode === "layer" ? "1m layer" : "3D clip";
      modeText = `Camera: perspective${lookSuffix} · ${modeLabel} (${sliceState.axis.toUpperCase()} = ${sliceState.value} m)`;
    }

    node.appendChild(document.createTextNode(countText));
    node.appendChild(el("span", { className: "status-divider", text: "/" }));
    node.appendChild(document.createTextNode(modeText));
  }

  updateFpsLookButton(lookMode, controlsManager = null) {
    const btn = this.dom.btnFpsLook;
    if (!btn) return;
    const isFps = lookMode === "fps";
    btn.classList.toggle("button-toggle-active", isFps);
    btn.setAttribute("aria-pressed", String(isFps));
    const shortcut = controlsManager
      ? controlsManager.formatAction("camera.toggle_fps_look")
      : "L";
    const keyHint = shortcut && shortcut !== "Unbound" ? ` (${shortcut})` : "";
    btn.textContent = isFps ? "FPS Look: ON" : "FPS Look";
    btn.title = isFps
      ? `FPS mouse-look active — click or press${keyHint} to return to Orbit`
      : `Toggle FPS mouse-look mode${keyHint}`;
  }

  renderControlsHud(
    controlsManager,
    { appMode = "inspect", cameraLookMode = "orbit", editTool = "place" } = {}
  ) {
    const hud = this.dom.controlsHud;
    const itemsEl = this.dom.controlsHudItems;
    const toggleBtn = this.dom.btnControlsHudToggle;
    if (!hud || !itemsEl || !controlsManager) return;

    const collapsed = Boolean(controlsManager.getSetting("hudCollapsed"));
    hud.classList.toggle("collapsed", collapsed);
    if (toggleBtn) {
      toggleBtn.textContent = collapsed ? "Show hints" : "Hide hints";
      toggleBtn.setAttribute("aria-expanded", String(!collapsed));
    }

    clear(itemsEl);
    const chips = [];
    const addChip = (keyText, desc, extraClass = "") => {
      if (!keyText || keyText === "Unbound") return;
      chips.push(
        el(
          "span",
          { className: extraClass ? `hud-chip ${extraClass}` : "hud-chip" },
          el("kbd", { text: keyText }),
          el("span", { text: desc })
        )
      );
    };

    const orbitLabel = controlsManager.formatAction("camera.orbit");
    const panLabel = controlsManager.formatAction("camera.pan");
    addChip(orbitLabel, cameraLookMode === "fps" ? "Look" : "Orbit");
    addChip(panLabel, cameraLookMode === "fps" ? "Strafe" : "Pan");

    const fW = controlsManager.formatAction("camera.fly_forward");
    const fA = controlsManager.formatAction("camera.fly_left");
    const fS = controlsManager.formatAction("camera.fly_backward");
    const fD = controlsManager.formatAction("camera.fly_right");
    const fU = controlsManager.formatAction("camera.fly_up");
    const fDn = controlsManager.formatAction("camera.fly_down");
    const wasdCombo = [fW, fA, fS, fD].filter((k) => k && k !== "Unbound").join("");
    const vertCombo = [fU, fDn].filter((k) => k && k !== "Unbound").join("/");
    const flyText = [wasdCombo, vertCombo].filter(Boolean).join(" + ");
    if (flyText) addChip(flyText, "Fly");

    const fpsKey = controlsManager.formatAction("camera.toggle_fps_look");
    addChip(
      fpsKey,
      cameraLookMode === "fps" ? "FPS ON" : "FPS Look",
      cameraLookMode === "fps" ? "hud-chip-fps" : ""
    );

    if (appMode === "edit") {
      const primaryBind = controlsManager.getBinding("edit.primary");
      const canDrag =
        primaryBind &&
        (editTool === "place" || editTool === "delete" || editTool === "paint") &&
        controlsManager.canStartContinuousEditDrag({
          button: primaryBind.button,
          ctrlKey: primaryBind.ctrl,
          shiftKey: primaryBind.shift,
          altKey: primaryBind.alt,
          metaKey: primaryBind.meta,
        });
      const primaryKey = controlsManager.formatAction("edit.primary", {
        compact: true,
      });
      const toolActionLabel =
        editTool === "place"
          ? canDrag
            ? "Place / Box"
            : "Place"
          : editTool === "delete"
            ? canDrag
              ? "Delete / Box"
              : "Delete"
            : editTool === "paint"
              ? canDrag
                ? "Paint / Box"
                : "Paint"
              : editTool === "select"
                ? canDrag
                  ? "Select / Box"
                  : "Select"
                : editTool === "box_select"
                  ? "Box Select"
                  : "Tool";
      addChip(primaryKey, toolActionLabel);
      addChip(
        controlsManager.formatAction("edit.quick_delete"),
        "Quick Del"
      );
      addChip(
        controlsManager.formatAction("edit.quick_eyedropper"),
        "Eyedrop"
      );
      const rotKeys = [
        controlsManager.formatAction("edit.rotate_yaw_cw"),
        controlsManager.formatAction("edit.rotate_pitch"),
        controlsManager.formatAction("edit.rotate_roll"),
      ]
        .filter((k) => k && k !== "Unbound")
        .join("/");
      if (rotKeys) addChip(rotKeys, "Rotate");
      addChip(controlsManager.formatAction("edit.toggle_mirror"), "Mirror");
      addChip(controlsManager.formatAction("edit.open_block_picker"), "Blocks");
      const slot1Key = controlsManager.formatAction("hotbar.slot_1");
      const slot10Key = controlsManager.formatAction("hotbar.slot_10");
      if (slot1Key !== "Unbound" && slot10Key !== "Unbound") {
        addChip(`${slot1Key}-${slot10Key}`, "Hotbar");
      }
    } else {
      addChip(controlsManager.formatAction("camera.frame_craft"), "Frame");
      addChip(controlsManager.formatAction("view.toggle_slicer"), "Slice");
      addChip(controlsManager.formatAction("view.toggle_render_mode"), "Mesh/Box");
    }

    const frag = document.createDocumentFragment();
    for (const chip of chips) {
      frag.appendChild(chip);
    }
    itemsEl.appendChild(frag);
  }

  setControlsModalStatus(message, level = "info") {
    const node = this.dom.controlsModalStatus;
    if (!node) return;
    node.textContent = message || "";
    if (level === "error") {
      node.style.color = "#ff9292";
    } else if (level === "warn") {
      node.style.color = "#fbbf24";
    } else if (level === "ok") {
      node.style.color = "#7ee0ae";
    } else {
      node.style.color = "var(--muted)";
    }
  }

  renderControlsModal(
    controlsManager,
    {
      capturingActionId = null,
      onStartCapture = null,
      onUnbindAction = null,
      onSettingChange = null,
    } = {}
  ) {
    if (!controlsManager) return;

    // 1. Preset select & description
    const presetSelect = this.dom.controlsPresetSelect;
    if (presetSelect) {
      if (presetSelect.options.length !== PRESET_ORDER.length) {
        clear(presetSelect);
        for (const id of PRESET_ORDER) {
          const def = PRESET_DEFINITIONS[id];
          presetSelect.appendChild(
            el("option", { value: def.id, text: def.label })
          );
        }
      }
      presetSelect.value = controlsManager.preset;
    }
    if (this.dom.controlsPresetDesc) {
      const def =
        PRESET_DEFINITIONS[controlsManager.preset] || PRESET_DEFINITIONS.ftd;
      this.dom.controlsPresetDesc.textContent = def.description;
    }

    // 2. Settings sliders & checkbox
    const settingsGrid = this.dom.controlsSettingsGrid;
    if (settingsGrid) {
      clear(settingsGrid);
      const frag = document.createDocumentFragment();
      for (const [key, spec] of Object.entries(SETTING_LIMITS)) {
        const val = Number(controlsManager.getSetting(key));
        const valSpan = el("span", {
          className: "controls-setting-val",
          text:
            key === "flySpeed"
              ? `${Math.round(val)} m/s`
              : `${val.toFixed(spec.step < 0.1 ? 2 : 1)}×`,
        });
        const slider = el("input", {
          type: "range",
          min: String(spec.min),
          max: String(spec.max),
          step: String(spec.step),
          value: String(val),
          "aria-label": spec.label,
          onInput: () => {
            const next = Number(slider.value);
            if (!Number.isFinite(next)) return;
            valSpan.textContent =
              key === "flySpeed"
                ? `${Math.round(next)} m/s`
                : `${next.toFixed(spec.step < 0.1 ? 2 : 1)}×`;
            if (typeof onSettingChange === "function") {
              onSettingChange(key, next);
            }
          },
        });
        frag.appendChild(
          el(
            "div",
            { className: "controls-setting-card" },
            el(
              "div",
              { className: "controls-setting-head" },
              el("span", { text: spec.label }),
              valSpan
            ),
            slider
          )
        );
      }

      const invertCheck = el("input", {
        type: "checkbox",
        checked: Boolean(controlsManager.getSetting("invertFpsY")),
        onChange: () => {
          if (typeof onSettingChange === "function") {
            onSettingChange("invertFpsY", invertCheck.checked);
          }
        },
      });
      frag.appendChild(
        el(
          "label",
          { className: "controls-setting-card controls-setting-check" },
          el("span", { text: "Invert FPS mouse-look Y axis" }),
          invertCheck
        )
      );
      settingsGrid.appendChild(frag);
    }

    // 3. Categorized bindings list with conflict detection
    const listEl = this.dom.controlsBindingsList;
    if (listEl) {
      clear(listEl);
      const conflicts = controlsManager.getConflicts();
      const frag = document.createDocumentFragment();

      for (const cat of CONTROL_CATEGORIES) {
        const actions = CONTROL_ACTIONS.filter((a) => a.category === cat.id);
        if (actions.length === 0) continue;

        const block = el(
          "div",
          { className: "controls-category-block" },
          el("div", { className: "controls-category-title", text: cat.label })
        );

        for (const action of actions) {
          const primary = controlsManager.getBinding(action.id);
          const secondary = controlsManager.getSecondaryBinding(action.id);
          const isCapturing = capturingActionId === action.id;
          const conflictIds = conflicts.get(action.id) || [];
          const conflictNames = conflictIds
            .map((id) => ACTION_META_BY_ID.get(id)?.label || id)
            .join(", ");

          const primaryText = formatBinding(primary);
          const btnText = isCapturing
            ? action.inputType === "mouse_drag" ||
              action.inputType === "mouse_click"
              ? "Click LMB/MMB/RMB…"
              : "Press key…"
            : secondary
              ? `${primaryText} / ${formatBinding(secondary)}`
              : primaryText;

          const captureBtn = el("button", {
            type: "button",
            className: [
              "controls-capture-btn",
              !primary && !isCapturing ? "unbound" : "",
              isCapturing ? "capturing" : "",
            ]
              .filter(Boolean)
              .join(" "),
            text: btnText,
            title: isCapturing
              ? "Press Esc to cancel or Backspace to unbind"
              : `Rebind "${action.label}"`,
            onClick: (ev) => {
              ev.stopPropagation();
              if (typeof onStartCapture === "function") {
                onStartCapture(action.id);
              }
            },
          });

          const unbindBtn = el("button", {
            type: "button",
            className: "controls-unbind-btn",
            text: "×",
            title: `Unbind "${action.label}"`,
            "aria-label": `Unbind ${action.label}`,
            disabled: !primary && !secondary,
            onClick: (ev) => {
              ev.stopPropagation();
              if (typeof onUnbindAction === "function") {
                onUnbindAction(action.id);
              }
            },
          });

          block.appendChild(
            el(
              "div",
              {
                className:
                  conflictIds.length > 0
                    ? "controls-bind-row conflict"
                    : "controls-bind-row",
              },
              el(
                "div",
                { className: "controls-bind-info" },
                el("span", {
                  className: "controls-bind-label",
                  text: action.label,
                }),
                conflictIds.length > 0
                  ? el("span", {
                      className: "controls-bind-conflict",
                      text: `Conflict with: ${conflictNames}`,
                    })
                  : null
              ),
              el("div", { className: "controls-bind-actions" }, captureBtn, unbindBtn)
            )
          );
        }

        frag.appendChild(block);
      }

      listEl.appendChild(frag);
    }
  }

  populateEditSourceSelector(files, uploadedBlueprints, preferredKey = "") {
    const selectEl = this.dom.editSourceSelect;
    if (!selectEl) return "";

    const options = [];
    const seen = new Set();

    for (const entry of Array.isArray(uploadedBlueprints)
      ? uploadedBlueprints
      : []) {
      if (!entry?.blueprint_id) continue;
      const value = `id:${entry.blueprint_id}`;
      if (seen.has(value)) continue;
      seen.add(value);
      options.push({
        value,
        label: `[Uploaded] ${entry.name || entry.blueprint_id}`,
      });
    }

    for (const file of Array.isArray(files) ? files : []) {
      if (!file?.path) continue;
      const value = `path:${file.path}`;
      if (seen.has(value)) continue;
      seen.add(value);
      const folderSuffix = file.folder ? ` (${file.folder})` : "";
      options.push({
        value,
        label: `${file.name || "Unnamed"}${folderSuffix}`,
      });
    }

    const validValues = new Set(options.map((o) => o.value));
    const resolvedKey = validValues.has(preferredKey)
      ? preferredKey
      : options[0]?.value || "";

    clear(selectEl);
    if (options.length === 0) {
      selectEl.appendChild(
        el("option", {
          value: "",
          disabled: true,
          selected: true,
          text: "No blueprints available",
        })
      );
      return "";
    }

    const frag = document.createDocumentFragment();
    for (const opt of options) {
      frag.appendChild(
        el("option", {
          value: opt.value,
          selected: opt.value === resolvedKey,
          text: opt.label,
        })
      );
    }
    selectEl.appendChild(frag);
    selectEl.value = resolvedKey;
    return selectEl.value;
  }

  populateEditConstructSelector(constructs, activeConstructIndex = 0) {
    const selectEl = this.dom.editConstructSelect;
    if (!selectEl) return 0;

    const list = Array.isArray(constructs) ? constructs : [];
    clear(selectEl);

    if (list.length === 0) {
      selectEl.appendChild(
        el("option", {
          value: "0",
          selected: true,
          text: "Main Hull (0)",
        })
      );
      selectEl.value = "0";
      return 0;
    }

    const byIndex = new Map();
    for (const c of list) {
      byIndex.set(c.index, c);
    }

    const depthOf = (c) => {
      let depth = 0;
      let curr = c;
      const seen = new Set();
      while (
        curr &&
        curr.parent_index !== null &&
        curr.parent_index !== undefined &&
        !seen.has(curr.index)
      ) {
        seen.add(curr.index);
        curr = byIndex.get(curr.parent_index);
        depth += 1;
      }
      return depth;
    };

    const targetIdx = byIndex.has(activeConstructIndex)
      ? activeConstructIndex
      : list[0].index;

    const frag = document.createDocumentFragment();
    for (const c of list) {
      const depth = depthOf(c);
      const prefix = depth > 0 ? `${"· ".repeat(Math.min(depth, 4))}↳ ` : "";
      const label = `${prefix}${c.name || `Construct #${c.index}`} (${fmtInt(c.block_count ?? 0)})`;
      frag.appendChild(
        el("option", {
          value: String(c.index),
          selected: c.index === targetIdx,
          text: label,
        })
      );
    }
    selectEl.appendChild(frag);
    selectEl.value = String(targetIdx);
    return targetIdx;
  }

  populateEditColorSelector(palette, selectedColorIndex = 0) {
    const selectEl = this.dom.editColorSelect;
    if (!selectEl) return 0;

    const entries =
      Array.isArray(palette) && palette.length > 0 ? palette : null;
    const count = entries ? Math.max(entries.length, 32) : 32;
    const clampedIdx = Math.max(
      0,
      Math.min(count - 1, Number.isInteger(selectedColorIndex) ? selectedColorIndex : 0)
    );

    const toHex = (rgb) => {
      if (!Array.isArray(rgb) || rgb.length < 3) return null;
      const r = Math.round(Math.max(0, Math.min(1, Number(rgb[0]) || 0)) * 255);
      const g = Math.round(Math.max(0, Math.min(1, Number(rgb[1]) || 0)) * 255);
      const b = Math.round(Math.max(0, Math.min(1, Number(rgb[2]) || 0)) * 255);
      return `#${[r, g, b].map((v) => v.toString(16).padStart(2, "0")).join("")}`;
    };

    clear(selectEl);
    const frag = document.createDocumentFragment();
    let activeHex = null;
    for (let i = 0; i < count; i += 1) {
      const rgba = entries && i < entries.length ? entries[i] : null;
      const hex = toHex(rgba);
      const alpha = rgba && rgba.length >= 4 ? Number(rgba[3]) : 1;
      if (i === clampedIdx && hex) {
        activeHex = hex;
      }
      const suffix =
        hex && alpha > 0.01 ? ` (${hex.toUpperCase()})` : " (Default)";
      frag.appendChild(
        el("option", {
          value: String(i),
          selected: i === clampedIdx,
          text: `Color #${i}${suffix}`,
        })
      );
    }
    selectEl.appendChild(frag);
    selectEl.value = String(clampedIdx);
    if (activeHex) {
      selectEl.style.borderLeft = `6px solid ${activeHex}`;
    } else {
      selectEl.style.borderLeft = "";
    }
    return clampedIdx;
  }

  populateEditPaletteCategories(categories) {
    const selectEl = this.dom.editBlockCategory;
    if (!selectEl) return "";

    const prev = selectEl.value || "";
    const list = Array.isArray(categories) ? categories : [];
    const valid = new Set(list.map((c) => c?.name).filter(Boolean));
    const resolved = valid.has(prev) ? prev : "";

    clear(selectEl);
    const frag = document.createDocumentFragment();
    frag.appendChild(
      el("option", {
        value: "",
        selected: resolved === "",
        text: "All Categories",
      })
    );
    for (const cat of list) {
      if (!cat?.name) continue;
      frag.appendChild(
        el("option", {
          value: cat.name,
          selected: cat.name === resolved,
          text: cat.label || cat.name,
        })
      );
    }
    selectEl.appendChild(frag);
    selectEl.value = resolved;
    return selectEl.value;
  }

  populateEditRefitMaterials(materials) {
    const fromEl = this.dom.editRefitFrom;
    const toEl = this.dom.editRefitTo;
    const list = Array.isArray(materials) ? materials.filter(Boolean) : [];
    if (!fromEl && !toEl) return { from: "", to: "" };

    const valid = new Set(list);
    const defaultFrom = list.includes("Wood") ? "Wood" : list[0] || "";
    const defaultTo = list.includes("Metal")
      ? "Metal"
      : list.find((m) => m !== defaultFrom) || defaultFrom;

    const prevFrom = fromEl?.value || "";
    const prevTo = toEl?.value || "";
    const resolvedFrom = valid.has(prevFrom) ? prevFrom : defaultFrom;
    const resolvedTo = valid.has(prevTo) ? prevTo : defaultTo;

    const fill = (selectEl, selected) => {
      if (!selectEl) return "";
      clear(selectEl);
      if (list.length === 0) {
        selectEl.appendChild(
          el("option", {
            value: "",
            disabled: true,
            selected: true,
            text: "No materials",
          })
        );
        return "";
      }
      const frag = document.createDocumentFragment();
      for (const mat of list) {
        frag.appendChild(
          el("option", {
            value: mat,
            selected: mat === selected,
            text: mat,
          })
        );
      }
      selectEl.appendChild(frag);
      selectEl.value = selected;
      return selectEl.value;
    };

    return {
      from: fill(fromEl, resolvedFrom),
      to: fill(toEl, resolvedTo),
    };
  }

  renderEditBlockPalette(items, { selectedGuid = null, onSelectItem = null } = {}) {
    const container = this.dom.editBlockList;
    if (!container) return;
    if (this._sidebarThumbObserver) {
      this._sidebarThumbObserver.disconnect();
      this._sidebarThumbObserver = null;
    }
    clear(container);

    const list = Array.isArray(items) ? items : [];
    if (list.length === 0) {
      container.appendChild(
        el("div", {
          style: { color: "var(--muted)", fontSize: "12px", padding: "6px 4px" },
          text: "No blocks match your search.",
        })
      );
      return;
    }

    let observer = null;
    if (typeof IntersectionObserver !== "undefined") {
      observer = new IntersectionObserver(
        (entries) => {
          for (const entry of entries) {
            if (!entry.isIntersecting) continue;
            const imgEl = entry.target;
            observer.unobserve(imgEl);
            if (imgEl._thumbItem) {
              applyBlockThumbnailToImg(imgEl, imgEl._thumbItem);
            }
          }
        },
        { root: container, rootMargin: "80px 0px" }
      );
      this._sidebarThumbObserver = observer;
    }

    const frag = document.createDocumentFragment();
    for (const item of list) {
      if (!item?.guid) continue;
      const isSelected = Boolean(selectedGuid && item.guid === selectedGuid);
      const ex = Array.isArray(item.extents) && item.extents.length >= 3
        ? item.extents
        : [1, 1, 1];
      const sizeText = `${Math.round(ex[0])}×${Math.round(ex[1])}×${Math.round(ex[2])}m`;
      const metaParts = [
        item.material_group || item.category_label || item.category || "",
        Number.isFinite(Number(item.armour_class)) && Number(item.armour_class) > 0
          ? `AC ${fmtFloat(Number(item.armour_class), 0)}`
          : null,
        sizeText,
        Number.isFinite(Number(item.cost))
          ? `${fmtFloat(Number(item.cost), 0)} mat`
          : null,
      ].filter(Boolean);

      const { img: thumbImg, fallback: thumbFallback } = this._buildThumbNode(item, {
        lazy: Boolean(observer),
        observer,
      });
      thumbFallback.style.width = "12px";
      thumbFallback.style.height = "12px";

      const row = el(
        "div",
        {
          role: "button",
          tabIndex: 0,
          className: isSelected ? "edit-palette-item active" : "edit-palette-item",
          dataset: { guid: item.guid },
          title: `${item.display_name || item.guid} (${item.guid})`,
          onClick: () => {
            if (typeof onSelectItem === "function") {
              onSelectItem(item);
            }
          },
          onKeydown: (event) => {
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              if (typeof onSelectItem === "function") {
                onSelectItem(item);
              }
            }
          },
        },
        el(
          "span",
          { className: "edit-palette-thumb-box", style: { position: "relative" } },
          thumbImg,
          thumbFallback
        ),
        el(
          "div",
          { style: { minWidth: "0", flex: "1" } },
          el("div", {
            className: "edit-palette-name",
            style: {
              overflow: "hidden",
              textOverflow: "ellipsis",
              whiteSpace: "nowrap",
              fontWeight: isSelected ? "650" : "500",
              fontSize: "12px",
            },
            text: item.display_name || item.guid,
          }),
          el("div", {
            className: "edit-palette-meta",
            style: {
              fontSize: "10px",
              color: "var(--muted)",
              overflow: "hidden",
              textOverflow: "ellipsis",
              whiteSpace: "nowrap",
            },
            text: metaParts.join(" · "),
          })
        )
      );
      frag.appendChild(row);
    }
    container.appendChild(frag);
  }

  updateEditBlockPaletteSelection(selectedGuid) {
    const container = this.dom.editBlockList;
    if (!container) return;
    for (const row of container.querySelectorAll(".edit-palette-item")) {
      const isSelected = Boolean(selectedGuid && row.dataset.guid === selectedGuid);
      row.classList.toggle("active", isSelected);
      const nameEl = row.querySelector(".edit-palette-name");
      if (nameEl) {
        nameEl.style.fontWeight = isSelected ? "650" : "500";
      }
    }
  }

  _itemSwatchCss(item) {
    const lod =
      Array.isArray(item?.lod_color) && item.lod_color.length >= 3
        ? item.lod_color
        : [0.46, 0.54, 0.64];
    const r = Math.round(Math.max(0, Math.min(1, Number(lod[0]) || 0)) * 255);
    const g = Math.round(Math.max(0, Math.min(1, Number(lod[1]) || 0)) * 255);
    const b = Math.round(Math.max(0, Math.min(1, Number(lod[2]) || 0)) * 255);
    return `rgb(${r}, ${g}, ${b})`;
  }

  _buildThumbNode(item, { lazy = false, observer = null } = {}) {
    const img = el("img", {
      className: "block-thumb-img",
      alt: item?.display_name || item?.guid || "Block",
      decoding: "async",
    });
    const fallback = el("span", {
      className: "block-thumb-fallback",
      style: { background: this._itemSwatchCss(item) },
    });

    if (!item) {
      return { img, fallback };
    }

    const cached = getCachedThumbnail(item);
    if (cached) {
      img.src = cached;
      img.classList.add("loaded");
    } else if (lazy && observer) {
      img._thumbItem = item;
      observer.observe(img);
    } else {
      applyBlockThumbnailToImg(img, item);
    }

    return { img, fallback };
  }

  _shortHotbarLabel(name) {
    if (typeof name !== "string" || !name.trim()) return "";
    return name
      .replace(/\bHeavy Armour\b/gi, "HA")
      .replace(/\bHeavy Armor\b/gi, "HA")
      .replace(/\bReinforced\b/gi, "Reinf.")
      .replace(/\bInverted\b/gi, "Inv.")
      .replace(/\bTriangle\b/gi, "Tri")
      .replace(/\bCorner\b/gi, "Crn")
      .replace(/\bTransition\b/gi, "Trans")
      .trim();
  }

  renderActiveBlockCard(item, controlsManager) {
    const card = this.dom.editActiveBlockCard;
    const openBtn = this.dom.btnOpenBlockPicker;
    const pickerKey = controlsManager
      ? controlsManager.formatAction("edit.open_block_picker")
      : "E";
    if (openBtn) {
      openBtn.textContent =
        pickerKey && pickerKey !== "Unbound"
          ? `Browse (${pickerKey})`
          : "Browse…";
      openBtn.title =
        pickerKey && pickerKey !== "Unbound"
          ? `Open pop-up block selector (${pickerKey})`
          : "Open pop-up block selector";
    }
    if (!card) return;
    clear(card);

    if (!item) {
      card.appendChild(
        el(
          "div",
          { className: "edit-active-block-info" },
          el("div", {
            className: "edit-active-block-name",
            text: "No block selected",
          }),
          el("div", {
            className: "edit-active-block-hint",
            text: `Click to open Block Selector (${pickerKey})`,
          })
        )
      );
      return;
    }

    const ex =
      Array.isArray(item.extents) && item.extents.length >= 3
        ? item.extents
        : [1, 1, 1];
    const sizeText = `${Math.round(ex[0])}×${Math.round(ex[1])}×${Math.round(ex[2])}m`;
    const meta = [
      item.material_group || item.category_label || "",
      Number(item.armour_class) > 0
        ? `AC ${fmtFloat(Number(item.armour_class), 0)}`
        : null,
      sizeText,
      Number.isFinite(Number(item.cost))
        ? `${fmtFloat(Number(item.cost), 0)} mat`
        : null,
    ]
      .filter(Boolean)
      .join(" · ");

    const { img, fallback } = this._buildThumbNode(item);
    card.appendChild(
      el("div", { className: "edit-active-thumb-wrap" }, img, fallback)
    );
    card.appendChild(
      el(
        "div",
        { className: "edit-active-block-info" },
        el("div", {
          className: "edit-active-block-name",
          text: item.display_name || item.guid,
        }),
        el("div", { className: "edit-active-block-meta", text: meta }),
        el("div", {
          className: "edit-active-block-hint",
          text:
            pickerKey && pickerKey !== "Unbound"
              ? `Click or press ${pickerKey} to browse blocks`
              : "Click to browse blocks",
        })
      )
    );
  }

  _buildHotbarSlotElement(
    slotIndex,
    item,
    keyLabel,
    {
      isActive = false,
      isArmed = false,
      inPickerModal = false,
      onSlotClick = null,
      onSlotClear = null,
      onDropBlockOnSlot = null,
      onSwapSlots = null,
    } = {}
  ) {
    const isEmpty = !item;
    const classes = ["cad-hotbar-slot"];
    if (isEmpty) classes.push("empty");
    if (isActive) classes.push("active");
    if (isArmed) classes.push("target-armed");

    const titleText = isEmpty
      ? inPickerModal
        ? `Slot ${slotIndex + 1} (${keyLabel}) — Click to assign selected block here`
        : `Slot ${slotIndex + 1} (${keyLabel}) — Empty (click to pick a block)`
      : `${item.display_name || item.guid} · ${item.material_group || item.category_label || ""} · AC ${fmtFloat(Number(item.armour_class || 0), 0)} · Slot ${slotIndex + 1} (${keyLabel})${inPickerModal ? " — Click to replace, drag to reorder, right-click to clear" : " — Drag to reorder, right-click to clear"}`;

    const children = [
      el("span", { className: "cad-hotbar-key", text: keyLabel }),
    ];

    if (isEmpty) {
      children.push(
        el("span", { className: "cad-hotbar-empty-plus", text: "+" })
      );
      children.push(el("span", { className: "cad-hotbar-name", text: "Empty" }));
    } else {
      const { img, fallback } = this._buildThumbNode(item);
      children.push(
        el("div", { className: "cad-hotbar-thumb-box" }, img, fallback)
      );
      children.push(
        el("span", {
          className: "cad-hotbar-name",
          text: this._shortHotbarLabel(item.display_name || item.guid),
        })
      );
      children.push(
        el("button", {
          type: "button",
          className: "cad-hotbar-clear",
          title: `Clear slot ${slotIndex + 1}`,
          "aria-label": `Clear hotbar slot ${slotIndex + 1}`,
          text: "×",
          onClick: (ev) => {
            ev.stopPropagation();
            if (typeof onSlotClear === "function") {
              onSlotClear(slotIndex);
            }
          },
        })
      );
    }

    const slotEl = el(
      "div",
      {
        role: "button",
        tabIndex: 0,
        className: classes.join(" "),
        title: titleText,
        draggable: !isEmpty,
        dataset: { slotIndex: String(slotIndex) },
        onClick: () => {
          if (typeof onSlotClick === "function") {
            onSlotClick(slotIndex);
          }
        },
        onKeydown: (ev) => {
          if (ev.key === "Enter" || ev.key === " ") {
            ev.preventDefault();
            if (typeof onSlotClick === "function") {
              onSlotClick(slotIndex);
            }
          } else if (ev.key === "Delete" || ev.key === "Backspace") {
            if (!isEmpty && typeof onSlotClear === "function") {
              ev.preventDefault();
              onSlotClear(slotIndex);
            }
          }
        },
        onContextmenu: (ev) => {
          ev.preventDefault();
          if (!isEmpty && typeof onSlotClear === "function") {
            onSlotClear(slotIndex);
          }
        },
        onDragstart: (ev) => {
          if (isEmpty || !ev.dataTransfer) return;
          ev.dataTransfer.effectAllowed = "move";
          ev.dataTransfer.setData("application/x-ftd-hotbar-slot", String(slotIndex));
        },
        onDragover: (ev) => {
          const types = ev.dataTransfer?.types;
          if (
            types &&
            (types.includes("application/x-ftd-block-guid") ||
              types.includes("application/x-ftd-hotbar-slot"))
          ) {
            ev.preventDefault();
            if (ev.dataTransfer) {
              ev.dataTransfer.dropEffect = types.includes(
                "application/x-ftd-hotbar-slot"
              )
                ? "move"
                : "copy";
            }
            slotEl.classList.add("drag-over");
          }
        },
        onDragleave: () => {
          slotEl.classList.remove("drag-over");
        },
        onDrop: (ev) => {
          slotEl.classList.remove("drag-over");
          if (!ev.dataTransfer) return;
          const fromSlotStr = ev.dataTransfer.getData(
            "application/x-ftd-hotbar-slot"
          );
          if (fromSlotStr !== "") {
            ev.preventDefault();
            const fromIdx = Number.parseInt(fromSlotStr, 10);
            if (Number.isInteger(fromIdx) && typeof onSwapSlots === "function") {
              onSwapSlots(fromIdx, slotIndex);
            }
            return;
          }
          const blockGuid = ev.dataTransfer.getData(
            "application/x-ftd-block-guid"
          );
          if (blockGuid) {
            ev.preventDefault();
            if (typeof onDropBlockOnSlot === "function") {
              onDropBlockOnSlot(slotIndex, blockGuid);
            }
          }
        },
      },
      ...children
    );

    return slotEl;
  }

  renderCadHotbar(
    hotbarManager,
    controlsManager,
    {
      visible = false,
      selectedBlockGuid = null,
      onSelectSlot = null,
      onClearSlot = null,
      onSwapSlots = null,
      onDropBlockOnSlot = null,
    } = {}
  ) {
    const bar = this.dom.cadHotbar;
    const slotsWrap = this.dom.cadHotbarSlots;
    if (!bar || !slotsWrap) return;

    bar.classList.toggle("hidden", !visible);

    const pickerKey = controlsManager
      ? controlsManager.formatAction("edit.open_block_picker")
      : "E";
    if (this.dom.hotbarPickerKey) {
      this.dom.hotbarPickerKey.textContent =
        pickerKey && pickerKey !== "Unbound" ? pickerKey : "…";
    }
    if (this.dom.btnHotbarOpenPicker) {
      this.dom.btnHotbarOpenPicker.title =
        pickerKey && pickerKey !== "Unbound"
          ? `Open Block Selector Menu (${pickerKey})`
          : "Open Block Selector Menu";
    }

    if (!visible || !hotbarManager) return;

    clear(slotsWrap);
    const frag = document.createDocumentFragment();
    for (let i = 0; i < HOTBAR_SLOT_COUNT; i += 1) {
      const item = hotbarManager.getSlotItem(i);
      const keyLabel = controlsManager
        ? controlsManager.formatAction(`hotbar.slot_${i + 1}`)
        : i === 9
          ? "0"
          : String(i + 1);
      const displayKey = keyLabel === "Unbound" ? `#${i + 1}` : keyLabel;
      const isActive =
        Boolean(item?.guid && selectedBlockGuid && item.guid === selectedBlockGuid) &&
        hotbarManager.activeSlot === i;
      frag.appendChild(
        this._buildHotbarSlotElement(i, item, displayKey, {
          isActive,
          inPickerModal: false,
          onSlotClick: onSelectSlot,
          onSlotClear: onClearSlot,
          onSwapSlots,
          onDropBlockOnSlot,
        })
      );
    }
    slotsWrap.appendChild(frag);
  }

  disposeBlockPickerObserver() {
    if (this._pickerThumbObserver) {
      this._pickerThumbObserver.disconnect();
      this._pickerThumbObserver = null;
    }
  }

  _ensurePickerObserver(grid) {
    if (this._pickerThumbObserver) return this._pickerThumbObserver;
    if (typeof IntersectionObserver === "undefined" || !grid) return null;
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          const imgEl = entry.target;
          observer.unobserve(imgEl);
          const itemData = imgEl._thumbItem;
          if (itemData) {
            applyBlockThumbnailToImg(imgEl, itemData);
          }
        }
      },
      {
        root: grid.parentElement || null,
        rootMargin: "160px 0px",
      }
    );
    this._pickerThumbObserver = observer;
    return observer;
  }

  _buildBlockPickerTile(
    item,
    {
      selectedItem = null,
      slotByGuid = new Map(),
      controlsManager = null,
      observer = null,
      onHoverTile = null,
      onSelectTile = null,
      onConfirmTile = null,
    } = {}
  ) {
    const isSelected = Boolean(selectedItem?.guid && selectedItem.guid === item.guid);
    const pinnedIdx = slotByGuid.has(item.guid) ? slotByGuid.get(item.guid) : -1;
    const pinnedKey =
      pinnedIdx >= 0
        ? controlsManager
          ? controlsManager.formatAction(`hotbar.slot_${pinnedIdx + 1}`)
          : pinnedIdx === 9
            ? "0"
            : String(pinnedIdx + 1)
        : null;

    const ex =
      Array.isArray(item.extents) && item.extents.length >= 3
        ? item.extents
        : [1, 1, 1];
    const sizeText = `${Math.round(ex[0])}×${Math.round(ex[1])}×${Math.round(ex[2])}m`;
    const acVal = Number(item.armour_class);
    const costVal = Number(item.cost);

    const { img, fallback } = this._buildThumbNode(item, {
      lazy: Boolean(observer),
      observer,
    });

    return el(
      "div",
      {
        role: "option",
        tabIndex: 0,
        "aria-selected": String(isSelected),
        className: isSelected ? "block-tile selected" : "block-tile",
        title: `${item.display_name || item.guid}\n${item.category_label || item.category} · ${item.material_group || ""}\nAC ${fmtFloat(acVal, 0)} · HP ${fmtFloat(Number(item.health || 0), 0)} · ${fmtFloat(costVal, 0)} mat`,
        draggable: true,
        dataset: { guid: item.guid },
        onMouseenter: () => {
          if (typeof onHoverTile === "function") onHoverTile(item);
        },
        onFocus: () => {
          if (typeof onHoverTile === "function") onHoverTile(item);
        },
        onClick: () => {
          if (typeof onSelectTile === "function") onSelectTile(item);
        },
        onDblclick: () => {
          if (typeof onConfirmTile === "function") onConfirmTile(item);
        },
        onKeydown: (ev) => {
          if (ev.key === "Enter" || ev.key === " ") {
            ev.preventDefault();
            if (typeof onConfirmTile === "function") {
              onConfirmTile(item);
            }
          }
        },
        onDragstart: (ev) => {
          if (!ev.dataTransfer) return;
          ev.dataTransfer.effectAllowed = "copy";
          ev.dataTransfer.setData("application/x-ftd-block-guid", item.guid);
        },
      },
      el(
        "div",
        { className: "block-tile-stage" },
        img,
        fallback,
        pinnedKey && pinnedKey !== "Unbound"
          ? el("span", {
              className: "block-tile-hotbar-badge",
              title: `Pinned to Hotbar Slot ${pinnedIdx + 1} (${pinnedKey})`,
              text: pinnedKey,
            })
          : null,
        el("span", { className: "block-tile-size-badge", text: sizeText })
      ),
      el("div", {
        className: "block-tile-name",
        text: item.display_name || item.guid,
      }),
      el(
        "div",
        { className: "block-tile-meta" },
        el("span", {
          className: acVal > 0 ? "block-tile-ac" : "",
          text: acVal > 0 ? `AC ${fmtFloat(acVal, 0)}` : item.material_group || "",
        }),
        el("span", {
          text: Number.isFinite(costVal) ? `${fmtFloat(costVal, 0)}m` : "",
        })
      )
    );
  }

  updateBlockPickerSelection(selectedGuid) {
    const grid = this.dom.blockPickerGrid;
    if (!grid) return;
    for (const tile of grid.querySelectorAll(".block-tile")) {
      const isSelected = Boolean(selectedGuid && tile.dataset.guid === selectedGuid);
      tile.classList.toggle("selected", isSelected);
      tile.setAttribute("aria-selected", String(isSelected));
    }
  }

  updateBlockPickerHotbarBadges(hotbarManager, controlsManager) {
    const grid = this.dom.blockPickerGrid;
    if (!grid) return;
    const slotByGuid = hotbarManager ? hotbarManager.getSlotMapByGuid() : new Map();
    for (const tile of grid.querySelectorAll(".block-tile")) {
      const guid = tile.dataset.guid;
      const stage = tile.querySelector(".block-tile-stage");
      if (!stage) continue;
      let badge = stage.querySelector(".block-tile-hotbar-badge");
      const pinnedIdx = guid && slotByGuid.has(guid) ? slotByGuid.get(guid) : -1;
      const pinnedKey =
        pinnedIdx >= 0
          ? controlsManager
            ? controlsManager.formatAction(`hotbar.slot_${pinnedIdx + 1}`)
            : pinnedIdx === 9
              ? "0"
              : String(pinnedIdx + 1)
          : null;
      if (pinnedKey && pinnedKey !== "Unbound") {
        if (!badge) {
          badge = el("span", { className: "block-tile-hotbar-badge" });
          stage.appendChild(badge);
        }
        badge.textContent = pinnedKey;
        badge.title = `Pinned to Hotbar Slot ${pinnedIdx + 1} (${pinnedKey})`;
      } else if (badge) {
        badge.remove();
      }
    }
  }

  renderBlockPickerModal({
    items = [],
    appendItems = null,
    totalMatched = 0,
    categories = [],
    materials = [],
    activeCategory = "",
    activeMaterial = "",
    selectedItem = null,
    hoveredItem = null,
    armedSlotIndex = null,
    hotbarManager = null,
    controlsManager = null,
    hasMore = false,
    loading = false,
    onSelectCategory = null,
    onSelectMaterial = null,
    onSelectTile = null,
    onConfirmTile = null,
    onHoverTile = null,
    onAssignHotbarSlot = null,
    onClearHotbarSlot = null,
    onSwapHotbarSlots = null,
    onDropBlockOnSlot = null,
  } = {}) {
    // 1. Count badge
    if (this.dom.blockPickerCount) {
      if (loading && items.length === 0) {
        this.dom.blockPickerCount.textContent = "Loading…";
      } else if (totalMatched > items.length) {
        this.dom.blockPickerCount.textContent = `${fmtInt(items.length)} / ${fmtInt(totalMatched)} blocks`;
      } else {
        this.dom.blockPickerCount.textContent = `${fmtInt(totalMatched)} block${totalMatched === 1 ? "" : "s"}`;
      }
    }

    // 2. Material filter pills
    const matBar = this.dom.blockPickerMaterials;
    if (matBar && !appendItems) {
      clear(matBar);
      const frag = document.createDocumentFragment();
      const allBtn = el("button", {
        type: "button",
        role: "tab",
        "aria-selected": String(activeMaterial === ""),
        className: activeMaterial === "" ? "picker-mat-pill active" : "picker-mat-pill",
        text: "All Materials",
        onClick: () => {
          if (typeof onSelectMaterial === "function") onSelectMaterial("");
        },
      });
      frag.appendChild(allBtn);
      for (const mat of Array.isArray(materials) ? materials : []) {
        if (!mat) continue;
        const isActive = activeMaterial.toLowerCase() === mat.toLowerCase();
        frag.appendChild(
          el("button", {
            type: "button",
            role: "tab",
            "aria-selected": String(isActive),
            className: isActive ? "picker-mat-pill active" : "picker-mat-pill",
            text: mat,
            onClick: () => {
              if (typeof onSelectMaterial === "function") {
                onSelectMaterial(isActive ? "" : mat);
              }
            },
          })
        );
      }
      matBar.appendChild(frag);
    }

    // 3. Left Category Rail
    const catRail = this.dom.blockPickerCategories;
    if (catRail && !appendItems) {
      clear(catRail);
      const frag = document.createDocumentFragment();
      const totalCatalog = (Array.isArray(categories) ? categories : []).reduce(
        (acc, c) => acc + (Number(c?.count) || 0),
        0
      );
      frag.appendChild(
        el(
          "button",
          {
            type: "button",
            className: activeCategory === "" ? "picker-cat-btn active" : "picker-cat-btn",
            onClick: () => {
              if (typeof onSelectCategory === "function") onSelectCategory("");
            },
          },
          el("span", { text: "All Blocks" }),
          totalCatalog > 0
            ? el("span", { className: "picker-cat-count", text: fmtInt(totalCatalog) })
            : null
        )
      );
      for (const cat of Array.isArray(categories) ? categories : []) {
        if (!cat?.name) continue;
        const isActive = activeCategory === cat.name;
        frag.appendChild(
          el(
            "button",
            {
              type: "button",
              className: isActive ? "picker-cat-btn active" : "picker-cat-btn",
              onClick: () => {
                if (typeof onSelectCategory === "function") onSelectCategory(cat.name);
              },
            },
            el("span", { text: cat.label || cat.name }),
            Number(cat.count) > 0
              ? el("span", { className: "picker-cat-count", text: fmtInt(cat.count) })
              : null
          )
        );
      }
      catRail.appendChild(frag);
    }

    // 4. Visual Tile Grid with IntersectionObserver lazy 3D thumbnails
    const grid = this.dom.blockPickerGrid;
    if (grid) {
      const slotByGuid = hotbarManager
        ? hotbarManager.getSlotMapByGuid()
        : new Map();

      if (Array.isArray(appendItems)) {
        if (appendItems.length > 0) {
          const observer = this._ensurePickerObserver(grid);
          const frag = document.createDocumentFragment();
          for (const item of appendItems) {
            if (!item?.guid) continue;
            frag.appendChild(
              this._buildBlockPickerTile(item, {
                selectedItem,
                slotByGuid,
                controlsManager,
                observer,
                onHoverTile,
                onSelectTile,
                onConfirmTile,
              })
            );
          }
          grid.appendChild(frag);
        }
      } else {
        this.disposeBlockPickerObserver();
        clear(grid);

        if (loading && items.length === 0) {
          grid.appendChild(
            el("div", { className: "block-picker-empty", text: "Loading catalog blocks…" })
          );
        } else if (items.length === 0) {
          grid.appendChild(
            el("div", {
              className: "block-picker-empty",
              text: "No blocks match the current search and filters.",
            })
          );
        } else {
          const observer = this._ensurePickerObserver(grid);
          const frag = document.createDocumentFragment();
          for (const item of items) {
            if (!item?.guid) continue;
            frag.appendChild(
              this._buildBlockPickerTile(item, {
                selectedItem,
                slotByGuid,
                controlsManager,
                observer,
                onHoverTile,
                onSelectTile,
                onConfirmTile,
              })
            );
          }
          grid.appendChild(frag);
        }
      }
    }

    if (this.dom.blockPickerMoreWrap) {
      this.dom.blockPickerMoreWrap.classList.toggle("hidden", !hasMore);
    }
    if (this.dom.btnBlockPickerMore) {
      this.dom.btnBlockPickerMore.disabled = Boolean(loading);
      this.dom.btnBlockPickerMore.textContent = loading
        ? "Loading…"
        : "Load more blocks";
    }

    // 5. Preview Bar + Modal Hotbar Dock
    if (!appendItems) {
      this.renderBlockPickerFooter({
        previewItem: hoveredItem || selectedItem,
        selectedItem,
        armedSlotIndex,
        hotbarManager,
        controlsManager,
        onAssignHotbarSlot,
        onClearHotbarSlot,
        onSwapHotbarSlots,
        onDropBlockOnSlot,
      });
    }
  }

  updateBlockPickerPreview(previewItem, selectedItem = null) {
    const previewEl = this.dom.blockPickerPreview;
    if (previewEl) {
      clear(previewEl);
      if (previewItem) {
        const ex =
          Array.isArray(previewItem.extents) && previewItem.extents.length >= 3
            ? previewItem.extents
            : [1, 1, 1];
        const sizeText = `${Math.round(ex[0])}×${Math.round(ex[1])}×${Math.round(ex[2])}m`;
        const stats = [
          `AC ${fmtFloat(Number(previewItem.armour_class || 0), 0)}`,
          `HP ${fmtFloat(Number(previewItem.health || 0), 0)}`,
          `Wt ${fmtFloat(Number(previewItem.weight || 0), 1)}`,
          `${fmtFloat(Number(previewItem.cost || 0), 0)} mat`,
          sizeText,
        ].join(" · ");
        const { img, fallback } = this._buildThumbNode(previewItem);
        previewEl.appendChild(
          el("div", { className: "block-picker-preview-thumb" }, img, fallback)
        );
        previewEl.appendChild(
          el(
            "div",
            { className: "block-picker-preview-info" },
            el("div", {
              className: "block-picker-preview-name",
              text: previewItem.display_name || previewItem.guid,
            }),
            el("div", { className: "block-picker-preview-stats", text: stats }),
            el("div", {
              className: "block-picker-preview-cat",
              text: `${previewItem.category_label || previewItem.category || ""} · ${previewItem.material_group || ""}`,
            })
          )
        );
      } else {
        previewEl.appendChild(
          el("div", {
            className: "block-picker-preview-stats",
            text: "Select a block to preview stats or pin to a hotbar slot.",
          })
        );
      }
    }

    if (this.dom.btnBlockPickerUse) {
      this.dom.btnBlockPickerUse.disabled = !selectedItem;
    }
  }

  renderBlockPickerFooter({
    previewItem = null,
    selectedItem = null,
    armedSlotIndex = null,
    hotbarManager = null,
    controlsManager = null,
    onAssignHotbarSlot = null,
    onClearHotbarSlot = null,
    onSwapHotbarSlots = null,
    onDropBlockOnSlot = null,
  } = {}) {
    this.updateBlockPickerPreview(previewItem, selectedItem);

    if (this.dom.blockPickerHotbarHint) {
      if (armedSlotIndex !== null && armedSlotIndex >= 0) {
        const keyLabel = controlsManager
          ? controlsManager.formatAction(`hotbar.slot_${armedSlotIndex + 1}`)
          : String(armedSlotIndex + 1);
        this.dom.blockPickerHotbarHint.textContent = `Assigning Hotbar Slot ${armedSlotIndex + 1} (${keyLabel}) — click any block above to pin it`;
      } else {
        this.dom.blockPickerHotbarHint.textContent =
          "Click a slot to pin selected block · Drag cards onto slots · Hover card + press 1–0 · Right-click clears";
      }
    }

    const hotbarWrap = this.dom.blockPickerHotbar;
    if (hotbarWrap && hotbarManager) {
      clear(hotbarWrap);
      const frag = document.createDocumentFragment();
      for (let i = 0; i < HOTBAR_SLOT_COUNT; i += 1) {
        const slotItem = hotbarManager.getSlotItem(i);
        const keyLabel = controlsManager
          ? controlsManager.formatAction(`hotbar.slot_${i + 1}`)
          : i === 9
            ? "0"
            : String(i + 1);
        const displayKey = keyLabel === "Unbound" ? `#${i + 1}` : keyLabel;
        const isActive =
          Boolean(
            slotItem?.guid &&
              selectedItem?.guid &&
              slotItem.guid === selectedItem.guid
          ) && hotbarManager.activeSlot === i;
        frag.appendChild(
          this._buildHotbarSlotElement(i, slotItem, displayKey, {
            isActive,
            isArmed: armedSlotIndex === i,
            inPickerModal: true,
            onSlotClick: onAssignHotbarSlot,
            onSlotClear: onClearHotbarSlot,
            onSwapSlots: onSwapHotbarSlots,
            onDropBlockOnSlot,
          })
        );
      }
      hotbarWrap.appendChild(frag);
    }
  }

  updateEditWorkspaceChrome(
    wsData,
    {
      rotationIndex = 0,
      boxCornerA = null,
      boxCornerB = null,
      forceFilename = false,
    } = {}
  ) {
    const pill = this.dom.editStatusPill;
    if (pill) {
      pill.className = "badge edit-status-pill";
      if (!wsData) {
        pill.textContent = "No workspace";
      } else if (wsData.dirty) {
        const edits = Number(wsData.undo_depth ?? wsData.revision ?? 1);
        pill.textContent =
          edits === 1 ? "1 edit" : `${fmtInt(edits)} edits`;
        pill.classList.add("badge-warn");
      } else {
        pill.textContent = "Clean";
        pill.classList.add("badge-ok");
      }
    }

    if (this.dom.btnEditUndo) {
      this.dom.btnEditUndo.disabled = !wsData?.can_undo;
    }
    if (this.dom.btnEditRedo) {
      this.dom.btnEditRedo.disabled = !wsData?.can_redo;
    }

    const hasWs = Boolean(wsData);
    if (this.dom.btnEditMoveRegion) {
      this.dom.btnEditMoveRegion.disabled = !hasWs;
    }
    if (this.dom.btnEditCopyRegion) {
      this.dom.btnEditCopyRegion.disabled = !hasWs;
    }
    if (this.dom.btnEditRefit) this.dom.btnEditRefit.disabled = !hasWs;
    if (this.dom.btnOptBeamsPreview) {
      this.dom.btnOptBeamsPreview.disabled = !hasWs;
    }
    if (this.dom.btnOptBeamsApply) {
      this.dom.btnOptBeamsApply.disabled = !hasWs;
    }
    if (this.dom.btnSymAutoPlane) {
      this.dom.btnSymAutoPlane.disabled = !hasWs;
    }
    if (this.dom.btnSymAudit) {
      this.dom.btnSymAudit.disabled = !hasWs;
    }
    if (this.dom.btnSymSync) {
      this.dom.btnSymSync.disabled = !hasWs;
    }
    if (this.dom.btnEditPreviewDiff) {
      this.dom.btnEditPreviewDiff.disabled = !hasWs;
    }
    if (this.dom.btnEditPreviewLint) {
      this.dom.btnEditPreviewLint.disabled = !hasWs;
    }
    if (this.dom.btnEditDownload) this.dom.btnEditDownload.disabled = !hasWs;
    if (this.dom.btnEditSaveCopy) this.dom.btnEditSaveCopy.disabled = !hasWs;

    if (this.dom.editRegionBoxLabel) {
      if (boxCornerA && boxCornerB) {
        const minX = Math.min(boxCornerA[0], boxCornerB[0]);
        const minY = Math.min(boxCornerA[1], boxCornerB[1]);
        const minZ = Math.min(boxCornerA[2], boxCornerB[2]);
        const maxX = Math.max(boxCornerA[0], boxCornerB[0]);
        const maxY = Math.max(boxCornerA[1], boxCornerB[1]);
        const maxZ = Math.max(boxCornerA[2], boxCornerB[2]);
        const dx = maxX - minX + 1;
        const dy = maxY - minY + 1;
        const dz = maxZ - minZ + 1;
        this.dom.editRegionBoxLabel.textContent = `Box: (${minX}, ${minY}, ${minZ}) .. (${maxX}, ${maxY}, ${maxZ}) (${dx}×${dy}×${dz}m)`;
      } else if (boxCornerA) {
        this.dom.editRegionBoxLabel.textContent = `Corner A: ${fmtIntVec3(boxCornerA)} — pick Corner B`;
      } else {
        this.dom.editRegionBoxLabel.textContent = "Box: none (use Box Select)";
      }
    }
    if (this.dom.btnEditRegionClear) {
      this.dom.btnEditRegionClear.hidden = !(boxCornerA || boxCornerB);
    }

    if (this.dom.editRotationLabel) {
      const boxSuffix = boxCornerA
        ? boxCornerB
          ? ` · Box ${fmtIntVec3(boxCornerA)}..${fmtIntVec3(boxCornerB)}`
          : ` · Corner A ${fmtIntVec3(boxCornerA)}`
        : "";
      this.dom.editRotationLabel.textContent = `BLR ${rotationIndex}${boxSuffix}`;
      this.dom.editRotationLabel.title = `Active rotation index BLR ${rotationIndex}${boxSuffix}`;
    }

    if (this.dom.editExportFilename && wsData) {
      if (forceFilename || !this.dom.editExportFilename.value.trim()) {
        const rawName = String(wsData.name || "blueprint").trim();
        const safeBase =
          rawName.replace(/[\\/:*?"<>|]+/g, "_").replace(/\.blueprint$/i, "") ||
          "blueprint";
        this.dom.editExportFilename.value = `${safeBase}_edited.blueprint`;
      }
    }
  }

  setEditRegionFeedback(message, level = "info") {
    const node = this.dom.editRegionFeedback;
    if (!node) return;
    const text = typeof message === "string" ? message.trim() : "";
    node.className = "edit-region-feedback";
    if (!text) {
      node.textContent = "";
      node.classList.add("hidden");
      return;
    }
    node.textContent = text;
    if (level === "ok" || level === "warn" || level === "error") {
      node.classList.add(level);
    }
  }

  setEditTabDirty(dirty, editCount = 0) {
    const dot = this.dom.editTabDirtyDot;
    if (dot) {
      dot.classList.toggle("hidden", !dirty);
    }
    if (this.dom.appModeEdit) {
      if (dirty) {
        const countLabel =
          editCount > 0
            ? `${fmtInt(editCount)} unsaved edit${editCount === 1 ? "" : "s"}`
            : "unsaved edits";
        this.dom.appModeEdit.title = `Edit (CAD) · ${countLabel}`;
      } else {
        this.dom.appModeEdit.title = "Edit (CAD)";
      }
    }
  }

  renderInspectSessionBanner({
    visible = false,
    name = null,
    editCount = 0,
    isBlank = false,
    canDiff = false,
  } = {}) {
    const banner = this.dom.inspectSessionBanner;
    if (!banner) return;
    if (!visible) {
      banner.classList.add("hidden");
      return;
    }
    banner.classList.remove("hidden");
    if (this.dom.inspectSessionTitle) {
      this.dom.inspectSessionTitle.textContent = isBlank
        ? "Inspecting New CAD Craft"
        : "Inspecting Live CAD Edits";
    }
    if (this.dom.inspectSessionSub) {
      const label = name || "Active craft";
      const countText =
        editCount > 0
          ? `${fmtInt(editCount)} unsaved edit${editCount === 1 ? "" : "s"}`
          : "unsaved CAD session";
      this.dom.inspectSessionSub.textContent = `${label} (${countText}). Stats and block details reflect your live workspace.`;
    }
    if (this.dom.btnInspectLiveDiff) {
      this.dom.btnInspectLiveDiff.classList.toggle("hidden", !canDiff);
    }
  }

  renderDiffSessionBanner({
    mode = "manual_ab",
    canReturnToLiveDiff = false,
    name = null,
    editCount = 0,
  } = {}) {
    const banner = this.dom.diffSessionBanner;
    const manualWrap = this.dom.diffManualControls;
    const titleEl = this.dom.diffSessionTitle;
    const subEl = this.dom.diffSessionSub;
    const btn = this.dom.btnDiffToggleMode;

    const isAutoLive = mode === "auto_workspace" && canReturnToLiveDiff;

    if (manualWrap) {
      manualWrap.classList.toggle("hidden", isAutoLive);
    }
    if (!banner) return;

    if (isAutoLive) {
      banner.classList.remove("hidden", "is-override");
      banner.classList.add("is-edited");
      if (titleEl) titleEl.textContent = "Live CAD Diff";
      if (subEl) {
        const countText =
          editCount > 0
            ? `${fmtInt(editCount)} edit${editCount === 1 ? "" : "s"}`
            : "unsaved edits";
        subEl.textContent = `Original → ${name || "Workspace"} (${countText}). Auto-synced with your CAD workspace.`;
      }
      if (btn) {
        btn.textContent = "Manual A/B";
        btn.title = "Switch to manual two-blueprint comparison";
      }
      return;
    }

    if (canReturnToLiveDiff) {
      banner.classList.remove("hidden", "is-edited");
      banner.classList.add("is-override");
      if (titleEl) titleEl.textContent = "Manual A/B Compare";
      if (subEl) {
        subEl.textContent = `Unsaved CAD edits are active on "${name || "Workspace"}".`;
      }
      if (btn) {
        btn.textContent = "Live CAD Diff";
        btn.title = "Return to automatic Original → CAD Edits diff";
      }
      return;
    }

    banner.classList.add("hidden");
  }

  renderLintSessionBanner({
    visible = false,
    isEdited = false,
    isManualOverride = false,
    name = null,
    editCount = 0,
  } = {}) {
    const banner = this.dom.lintSessionBanner;
    const titleEl = this.dom.lintSessionTitle;
    const subEl = this.dom.lintSessionSub;
    const resetBtn = this.dom.btnLintUseActive;
    if (!banner) return;

    if (!visible) {
      banner.classList.add("hidden");
      return;
    }

    banner.classList.remove("hidden", "is-edited", "is-override");
    if (isManualOverride) {
      banner.classList.add("is-override");
      if (titleEl) titleEl.textContent = "Manual Lint Target";
      if (subEl) {
        subEl.textContent = `Auditing selected blueprint instead of active session "${name || "craft"}".`;
      }
      if (resetBtn) resetBtn.classList.remove("hidden");
    } else if (isEdited) {
      banner.classList.add("is-edited");
      if (titleEl) titleEl.textContent = "Live CAD Lint";
      if (subEl) {
        const countText =
          editCount > 0
            ? `${fmtInt(editCount)} unsaved edit${editCount === 1 ? "" : "s"}`
            : "live CAD session";
        subEl.textContent = `Auto-auditing "${name || "Workspace"}" (${countText}) with incremental workspace checks.`;
      }
      if (resetBtn) resetBtn.classList.add("hidden");
    } else {
      if (titleEl) titleEl.textContent = "Active Craft Lint";
      if (subEl) {
        subEl.textContent = `Synced with "${name || "Active blueprint"}". Pick another blueprint below to override.`;
      }
      if (resetBtn) resetBtn.classList.add("hidden");
    }
  }

  setPrefabLibraryStatus(message, level = "info") {
    const node = this.dom.prefabLibraryStatus;
    if (!node) return;
    const text = typeof message === "string" ? message.trim() : "";
    node.className = "prefab-library-status";
    if (!text) {
      node.textContent = "";
      node.classList.add("hidden");
      return;
    }
    node.textContent = text;
    if (level === "ok" || level === "warn" || level === "error") {
      node.classList.add(level);
    }
  }

  setPrefabSaveFeedback(message, level = "info") {
    const node = this.dom.prefabSaveFeedback;
    if (!node) return;
    const text = typeof message === "string" ? message.trim() : "";
    node.className = "edit-region-feedback";
    if (!text) {
      node.textContent = "";
      node.classList.add("hidden");
      return;
    }
    node.textContent = text;
    if (level === "ok" || level === "warn" || level === "error") {
      node.classList.add(level);
    }
  }

  renderPrefabLibrary({
    entries = [],
    tab = "all",
    query = "",
    loading = false,
    canStamp = false,
    onStamp = null,
    onOpen = null,
    onDownload = null,
    onDelete = null,
  } = {}) {
    const tabsWrap = this.dom.prefabLibraryTabs;
    if (tabsWrap) {
      for (const btn of tabsWrap.querySelectorAll("[data-prefab-tab]")) {
        const isActive = btn.dataset.prefabTab === tab;
        btn.classList.toggle("active", isActive);
        btn.setAttribute("aria-selected", String(isActive));
      }
    }

    const filtered = filterPrefabEntries(entries, tab, query);

    if (this.dom.prefabLibraryCount) {
      if (loading && filtered.length === 0) {
        this.dom.prefabLibraryCount.textContent = "Loading…";
      } else {
        this.dom.prefabLibraryCount.textContent = `${fmtInt(filtered.length)} prefab${filtered.length === 1 ? "" : "s"}`;
      }
    }

    const container = this.dom.prefabLibraryList;
    if (!container) return;
    clear(container);

    if (loading && entries.length === 0) {
      container.appendChild(
        el("div", {
          className: "prefab-library-empty",
          text: "Loading prefabs and subobjects…",
        })
      );
      return;
    }

    if (filtered.length === 0) {
      container.appendChild(
        el("div", {
          className: "prefab-library-empty",
          text:
            entries.length === 0
              ? "No prefabs found. Upload a .blueprint file or save a selection box as a prefab."
              : "No prefabs match this category and search filter.",
        })
      );
      return;
    }

    const frag = document.createDocumentFragment();
    for (const entry of filtered) {
      const kindLabel = PREFAB_KIND_LABELS[entry.kind] || entry.kind || "Prefab";
      const metaParts = [];
      if (Number.isFinite(entry.total_block_count)) {
        metaParts.push(`${fmtInt(entry.total_block_count)} blocks`);
      } else if (Number.isFinite(entry.root_block_count)) {
        metaParts.push(`${fmtInt(entry.root_block_count)} blocks`);
      }
      if (Number.isFinite(entry.subconstruct_count) && entry.subconstruct_count > 0) {
        metaParts.push(`${fmtInt(entry.subconstruct_count)} SC`);
      }
      if (entry.mod) {
        metaParts.push(`Mod: ${entry.mod}`);
      } else if (entry.profile) {
        metaParts.push(entry.profile);
      } else if (entry.folder && entry.kind !== "session") {
        metaParts.push(entry.folder);
      }
      if (entry.size_bytes > 0) {
        metaParts.push(fmtBytes(entry.size_bytes));
      }

      const actions = [];
      if (canStamp && typeof onStamp === "function") {
        actions.push(
          el("button", {
            type: "button",
            className: "button button-primary prefab-action-btn",
            text: "Stamp",
            title: "Load preview ghost and enter Stamp Prefab tool",
            onClick: () => onStamp(entry),
          })
        );
      }
      if (typeof onOpen === "function") {
        actions.push(
          el("button", {
            type: "button",
            className: "button button-secondary prefab-action-btn",
            text: "Open",
            title: "Open standalone in Inspect mode",
            onClick: () => onOpen(entry),
          })
        );
      }
      if (entry.prefab_id && typeof onDownload === "function") {
        actions.push(
          el("button", {
            type: "button",
            className: "button button-secondary prefab-action-btn",
            text: "Download",
            title: "Download session prefab .blueprint",
            onClick: () => onDownload(entry),
          })
        );
      }
      if (entry.prefab_id && typeof onDelete === "function") {
        actions.push(
          el("button", {
            type: "button",
            className: "button button-danger prefab-action-btn",
            text: "Delete",
            title: "Remove from session library",
            onClick: () => onDelete(entry),
          })
        );
      }

      const row = el(
        "div",
        { className: "prefab-row" },
        el(
          "div",
          { className: "prefab-row-main" },
          el(
            "div",
            { className: "prefab-row-head" },
            el("strong", {
              className: "prefab-row-name",
              text: entry.name,
              title: entry.path || entry.name,
            }),
            el("span", {
              className: `badge prefab-kind-badge prefab-kind-${entry.kind}`,
              text: kindLabel,
            }),
            entry.read_only
              ? el("span", {
                  className: "badge prefab-ro-badge",
                  text: "Read-only",
                })
              : null
          ),
          metaParts.length > 0
            ? el("div", {
                className: "prefab-row-meta",
                text: metaParts.join(" · "),
              })
            : null
        ),
        el("div", { className: "prefab-row-actions" }, ...actions)
      );
      frag.appendChild(row);
    }
    container.appendChild(frag);
  }

  renderBeamOptimizeSummary(plan, { applied = false } = {}) {
    const node = this.dom.optBeamsSummary;
    if (!node) return;
    clear(node);
    if (!plan || typeof plan !== "object") {
      node.classList.add("hidden");
      return;
    }
    node.classList.remove("hidden");

    const removedUnits = Number(plan.removed_unit_count ?? 0);
    const placedBeams = Number(plan.placed_beam_count ?? 0);
    const netSaved = Math.max(0, removedUnits - placedBeams);
    const blocksBefore = Number(plan.blocks_before ?? 0);
    const blocksAfter = Number.isFinite(Number(plan.blocks_after_delta))
      ? blocksBefore + Number(plan.blocks_after_delta)
      : Math.max(0, blocksBefore - netSaved);
    const byLen = plan.by_length || {};
    const c4 = Number(byLen["4"] ?? byLen[4] ?? 0);
    const c3 = Number(byLen["3"] ?? byLen[3] ?? 0);
    const c2 = Number(byLen["2"] ?? byLen[2] ?? 0);
    const skipBd = Number(plan.skipped_block_data_count ?? 0);
    const skipMount = Number(plan.skipped_mount_count ?? 0);
    const skipUnmapped = Number(plan.skipped_unmapped_count ?? 0);

    const headline =
      netSaved > 0
        ? `${applied ? "Applied" : "Preview"}: ${fmtInt(blocksBefore)} -> ${fmtInt(blocksAfter)} blocks (-${fmtInt(netSaved)})`
        : `${applied ? "Applied" : "Preview"}: No 1m runs to consolidate (${fmtInt(blocksBefore)} blocks)`;

    node.appendChild(
      el("div", {
        className:
          netSaved > 0
            ? "tool-summary-headline tool-summary-ok"
            : "tool-summary-headline",
        text: headline,
      })
    );

    if (placedBeams > 0 || removedUnits > 0) {
      node.appendChild(
        el("div", {
          className: "tool-summary-line",
          text: `${fmtInt(removedUnits)} 1m -> ${fmtInt(placedBeams)} beams (4m: ${fmtInt(c4)} · 3m: ${fmtInt(c3)} · 2m: ${fmtInt(c2)})`,
        })
      );
    }

    const skips = [];
    if (skipBd > 0) skips.push(`BlockData: ${fmtInt(skipBd)}`);
    if (skipMount > 0) skips.push(`Mounts: ${fmtInt(skipMount)}`);
    if (skipUnmapped > 0) skips.push(`Unmapped: ${fmtInt(skipUnmapped)}`);
    if (skips.length > 0) {
      node.appendChild(
        el("div", {
          className: "tool-summary-line tool-summary-muted",
          text: `Skipped: ${skips.join(" · ")}`,
        })
      );
    }
  }

  renderSymmetryAuditResults(audit, { onSelectFinding = null } = {}) {
    const summaryEl = this.dom.symAuditSummary;
    const listEl = this.dom.symFindingsList;
    if (!summaryEl || !listEl) return;
    clear(summaryEl);
    clear(listEl);

    if (!audit || typeof audit !== "object") {
      summaryEl.classList.add("hidden");
      listEl.classList.add("hidden");
      return;
    }

    summaryEl.classList.remove("hidden");
    const pct = Number(audit.symmetry_pct ?? 0);
    const symBlocks = Number(audit.symmetric_blocks ?? 0);
    const auditedBlocks = Number(audit.audited_blocks ?? 0);
    const counts = audit.counts_by_status || {};
    const findings = Array.isArray(audit.findings) ? audit.findings : [];
    const totalFindings = Number(audit.total_findings ?? findings.length);

    const pctTone =
      pct >= 99.99 ? "badge-ok" : pct >= 80 ? "badge-warn" : "badge-danger";

    summaryEl.appendChild(
      el(
        "div",
        { className: "sym-summary-head" },
        el("span", {
          className: `badge ${pctTone}`,
          text: `${fmtFloat(pct, 1)}% Symmetric`,
        }),
        el("span", {
          className: "tool-summary-muted",
          text: `${fmtInt(symBlocks)} / ${fmtInt(auditedBlocks)} blocks`,
        })
      )
    );

    const statusOrder = [
      "missing_counterpart",
      "mismatched_item",
      "mismatched_rotation",
      "mismatched_color",
      "straddling_asymmetric",
    ];
    const parts = [];
    for (const key of statusOrder) {
      const val = Number(counts[key] ?? 0);
      if (val > 0) {
        const meta = SYMMETRY_STATUS_META[key] || { label: key };
        parts.push(`${meta.label}: ${fmtInt(val)}`);
      }
    }
    if (parts.length > 0) {
      summaryEl.appendChild(
        el("div", {
          className: "tool-summary-line",
          text: parts.join(" · "),
        })
      );
    } else {
      summaryEl.appendChild(
        el("div", {
          className: "tool-summary-line tool-summary-ok",
          text: "No asymmetric blocks found on this plane.",
        })
      );
    }

    const syncPlan = audit.sync_plan || null;
    const bdWarnCount = Number(
      syncPlan?.block_data_warning_count ?? audit.block_data_warning_count ?? 0
    );
    if (bdWarnCount > 0) {
      summaryEl.appendChild(
        el("div", {
          className: "tool-summary-line tool-summary-warn",
          text: `BlockData warning: ${fmtInt(bdWarnCount)} affected block${bdWarnCount === 1 ? "" : "s"} carry binary BlockData.`,
        })
      );
    }

    if (findings.length === 0) {
      listEl.classList.add("hidden");
      return;
    }

    listEl.classList.remove("hidden");
    const cap = 60;
    const shown = findings.slice(0, cap);
    const frag = document.createDocumentFragment();
    for (const f of shown) {
      const meta = SYMMETRY_STATUS_META[f.status] || {
        short: String(f.status || "?").slice(0, 6).toUpperCase(),
        tone: "warn",
      };
      const row = el(
        "button",
        {
          type: "button",
          className: "sym-finding-row",
          title: `${f.display_name || f.guid || "Block"} @ ${fmtIntVec3(f.position)} (${meta.label || f.status})`,
          onClick: () => {
            if (typeof onSelectFinding === "function") onSelectFinding(f);
          },
        },
        el("span", {
          className: `sym-finding-pill sym-tone-${meta.tone}`,
          text: meta.short,
        }),
        el("span", {
          className: "sym-finding-name",
          text: f.display_name || f.guid || "Block",
        }),
        el("span", {
          className: "sym-finding-pos",
          text: fmtIntVec3(f.position),
        })
      );
      frag.appendChild(row);
    }
    if (totalFindings > shown.length) {
      frag.appendChild(
        el("div", {
          className: "sym-findings-more",
          text: `+${fmtInt(totalFindings - shown.length)} more asymmetric blocks (highlighted in 3D)`,
        })
      );
    }
    listEl.appendChild(frag);
  }
}
