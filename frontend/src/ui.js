function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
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

function fmtFloat(value, digits = 1) {
  if (!Number.isFinite(value)) return "—";
  return value.toLocaleString(undefined, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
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

export class UIController {
  constructor(dom) {
    this.dom = dom;
    this.breakdownTab = "category"; // "category" | "material"
    this._lastSummary = null;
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

  renderBlockDetail(detail) {
    const content = this.dom.inspectorContent;
    if (!content) return;

    if (this.dom.inspectorEmpty) {
      this.dom.inspectorEmpty.classList.add("hidden");
    }
    content.classList.remove("hidden");
    clear(content);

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
        )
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

    content.appendChild(titleSection);
    content.appendChild(metricsSection);
    content.appendChild(identitySection);
    content.appendChild(flagsSection);
    content.appendChild(attachSection);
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

  setStatusMetrics(visibleCount, totalCount, cameraMode, sliceState = null) {
    const node = this.dom.statusMetrics;
    if (!node) return;
    clear(node);

    const countText =
      totalCount > 0
        ? `${fmtInt(visibleCount)} / ${fmtInt(totalCount)} blocks`
        : "0 blocks";

    let modeText = "Camera: perspective";
    if (cameraMode === "ortho2d" && sliceState) {
      modeText = `Camera: 2D ortho (${sliceState.axis.toUpperCase()} = ${sliceState.value} m)`;
    } else if (sliceState?.enabled) {
      const modeLabel = sliceState.mode === "layer" ? "1m layer" : "3D clip";
      modeText = `Camera: perspective · ${modeLabel} (${sliceState.axis.toUpperCase()} = ${sliceState.value} m)`;
    }

    node.appendChild(document.createTextNode(countText));
    node.appendChild(el("span", { className: "status-divider", text: "/" }));
    node.appendChild(document.createTextNode(modeText));
  }
}
