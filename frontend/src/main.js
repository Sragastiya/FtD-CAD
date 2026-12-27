import "./styles.css";
import {
  clearMeshCache,
  fetchMeshBatch,
  getBlockDetail,
  getCatalogStatus,
  getDiffBlockDetail,
  getLintBlockDetail,
  listBlueprints,
  loadBlueprintByPath,
  rebuildCatalog,
  runBlueprintDiff,
  runBlueprintLint,
  uploadBlueprintFile,
} from "./api.js";
import { Slicer } from "./slicer.js";
import { UIController } from "./ui.js";
import { Viewport } from "./viewport.js";

function $(id) {
  return document.getElementById(id);
}

const dom = {
  appModeInspect: $("app-mode-inspect"),
  appModeDiff: $("app-mode-diff"),
  appModeLint: $("app-mode-lint"),
  activeBlueprintName: $("active-blueprint-name"),
  catalogBadge: $("catalog-badge"),
  btnRebuildCatalog: $("btn-rebuild-catalog"),
  renderModeSelect: $("render-mode-select"),
  colorModeSelect: $("color-mode-select"),
  armourLegend: $("armour-legend"),
  diffLegend: $("diff-legend"),
  lintLegend: $("lint-legend"),
  toggleCom: $("toggle-com"),
  toggleGrid: $("toggle-grid"),
  btnResetCamera: $("btn-reset-camera"),
  diffPanel: $("diff-panel"),
  diffBaseSelect: $("diff-base-select"),
  diffTargetSelect: $("diff-target-select"),
  btnDiffSwap: $("btn-diff-swap"),
  diffAlignOrigin: $("diff-align-origin"),
  btnRunDiff: $("btn-run-diff"),
  diffShowAdded: $("diff-show-added"),
  diffShowRemoved: $("diff-show-removed"),
  diffShowModified: $("diff-show-modified"),
  diffShowUnchanged: $("diff-show-unchanged"),
  diffGhostUnchanged: $("diff-ghost-unchanged"),
  diffSummary: $("diff-summary"),
  diffBreakdown: $("diff-breakdown"),
  lintPanel: $("lint-panel"),
  lintTargetSelect: $("lint-target-select"),
  btnRunLint: $("btn-run-lint"),
  lintIncludeSurrounding: $("lint-include-surrounding"),
  lintCatHeart: $("lint-cat-heart"),
  lintCatVolatile: $("lint-cat-volatile"),
  lintCatWeapons: $("lint-cat-weapons"),
  lintCatEngines: $("lint-cat-engines"),
  lintRuleArmor: $("lint-rule-armor"),
  lintRuleVolatility: $("lint-rule-volatility"),
  lintRuleStructure: $("lint-rule-structure"),
  lintClickBehavior: $("lint-click-behavior"),
  lintShowCritical: $("lint-show-critical"),
  lintShowWarning: $("lint-show-warning"),
  lintShowInfo: $("lint-show-info"),
  lintShowHealthy: $("lint-show-healthy"),
  lintGhostHealthy: $("lint-ghost-healthy"),
  lintSummary: $("lint-summary"),
  lintGroupFilter: $("lint-group-filter"),
  lintSearch: $("lint-search"),
  lintFindingsList: $("lint-findings-list"),
  dropZone: $("drop-zone"),
  fileInput: $("file-input"),
  blueprintSearch: $("blueprint-search"),
  blueprintList: $("blueprint-list"),
  constructTree: $("construct-tree"),
  statsSummary: $("stats-summary"),
  categoryBreakdown: $("category-breakdown"),
  viewportWrap: $("viewport-canvas-wrap"),
  viewportOverlayEmpty: $("viewport-overlay-empty"),
  sliceEnabled: $("slice-enabled"),
  sliceAxisSelect: $("slice-axis-select"),
  sliceModeSelect: $("slice-mode-select"),
  sliceSlider: $("slice-slider"),
  sliceValue: $("slice-value"),
  btnSlicePrev: $("btn-slice-prev"),
  btnSliceNext: $("btn-slice-next"),
  inspectorEmpty: $("inspector-empty"),
  inspectorContent: $("inspector-content"),
  inspectorPane: document.querySelector(".sidebar-right"),
  btnCloseInspector: $("btn-close-inspector"),
  statusText: $("status-text"),
  statusMetrics: $("status-metrics"),
};

const initialColorVal =
  dom.colorModeSelect?.value &&
  dom.colorModeSelect.value !== "diff" &&
  dom.colorModeSelect.value !== "lint"
    ? dom.colorModeSelect.value
    : "paint";

const state = {
  appMode: "inspect", // "inspect" | "diff" | "lint"
  blueprintFiles: [],
  uploadedBlueprints: [], // [{ blueprint_id, name }]
  activeScene: null,
  activeDiff: null,
  activeLint: null,
  lastLoadPath: null,
  lastUploadFile: null,
  hiddenConstructs: new Set(),
  hiddenDiffConstructs: new Set(),
  hiddenLintConstructs: new Set(),
  renderMode: dom.renderModeSelect?.value === "box" ? "box" : "mesh",
  inspectColorMode: initialColorVal,
  diffColorMode: "diff",
  lintColorMode: "lint",
  colorMode: initialColorVal,
  diffFilters: {
    0: dom.diffShowUnchanged ? Boolean(dom.diffShowUnchanged.checked) : true,
    1: dom.diffShowAdded ? Boolean(dom.diffShowAdded.checked) : true,
    2: dom.diffShowRemoved ? Boolean(dom.diffShowRemoved.checked) : true,
    3: dom.diffShowModified ? Boolean(dom.diffShowModified.checked) : true,
  },
  lintFilters: {
    0: dom.lintShowHealthy ? Boolean(dom.lintShowHealthy.checked) : true,
    1: dom.lintShowInfo ? Boolean(dom.lintShowInfo.checked) : true,
    2: dom.lintShowWarning ? Boolean(dom.lintShowWarning.checked) : true,
    3: dom.lintShowCritical ? Boolean(dom.lintShowCritical.checked) : true,
  },
  ghostUnchanged: dom.diffGhostUnchanged
    ? Boolean(dom.diffGhostUnchanged.checked)
    : true,
  ghostHealthy: dom.lintGhostHealthy
    ? Boolean(dom.lintGhostHealthy.checked)
    : true,
  diffBaseKey: "",
  diffTargetKey: "",
  diffSelectorsTouched: false,
  lintTargetKey: "",
  lintTargetTouched: false,
  lintGroupFilter: dom.lintGroupFilter?.value || "all",
  lintSearchQuery: dom.lintSearch?.value || "",
  lintClickBehavior: dom.lintClickBehavior?.value || "focus3d",
  selectedLintFindingId: null,
  selectedLintFinding: null,
  lintAutoRerunTimer: null,
  inspectReloadPending: false,
  catalogEpoch: 0,
  sceneLoadSeq: 0,
  diffLoadSeq: 0,
  lintLoadSeq: 0,
  activeSceneSeq: 0,
  activeMeshGuids: [],
  detailLoadSeq: 0,
};

const ui = new UIController(dom);

const viewport = new Viewport(dom.viewportWrap, {
  onSelectBlock: handleSelectBlock,
});

const slicer = new Slicer(
  {
    enabled: dom.sliceEnabled,
    axis: dom.sliceAxisSelect,
    mode: dom.sliceModeSelect,
    slider: dom.sliceSlider,
    valueLabel: dom.sliceValue,
    prevBtn: dom.btnSlicePrev,
    nextBtn: dom.btnSliceNext,
  },
  handleSliceChange
);

function getDiffColorOption() {
  if (!dom.colorModeSelect) return null;
  let opt = dom.colorModeSelect.querySelector('option[value="diff"]');
  if (!opt) {
    opt = document.createElement("option");
    opt.value = "diff";
    opt.textContent = "Diff Status";
    opt.hidden = true;
    dom.colorModeSelect.appendChild(opt);
  }
  return opt;
}

function getLintColorOption() {
  if (!dom.colorModeSelect) return null;
  let opt = dom.colorModeSelect.querySelector('option[value="lint"]');
  if (!opt) {
    opt = document.createElement("option");
    opt.value = "lint";
    opt.textContent = "Lint Severity";
    opt.hidden = true;
    dom.colorModeSelect.appendChild(opt);
  }
  return opt;
}

function syncColorModeControl() {
  const isDiff = state.appMode === "diff";
  const isLint = state.appMode === "lint";
  const diffOpt = getDiffColorOption();
  if (diffOpt) {
    diffOpt.hidden = !isDiff;
    diffOpt.disabled = !isDiff;
  }
  const lintOpt = getLintColorOption();
  if (lintOpt) {
    lintOpt.hidden = !isLint;
    lintOpt.disabled = !isLint;
  }

  if (isDiff) {
    state.colorMode = state.diffColorMode === "lint" ? "diff" : state.diffColorMode;
    state.diffColorMode = state.colorMode;
  } else if (isLint) {
    state.colorMode = state.lintColorMode === "diff" ? "lint" : state.lintColorMode;
    state.lintColorMode = state.colorMode;
  } else {
    state.colorMode =
      state.inspectColorMode === "diff" || state.inspectColorMode === "lint"
        ? "paint"
        : state.inspectColorMode;
    state.inspectColorMode = state.colorMode;
  }

  if (dom.colorModeSelect && dom.colorModeSelect.value !== state.colorMode) {
    dom.colorModeSelect.value = state.colorMode;
  }
  syncLegends();
}

function syncLegends() {
  const hasScene =
    state.appMode === "diff"
      ? Boolean(state.activeDiff)
      : state.appMode === "lint"
        ? Boolean(state.activeLint)
        : Boolean(state.activeScene);
  const showArmour = hasScene && state.colorMode === "armour";
  const showDiff =
    state.appMode === "diff" &&
    Boolean(state.activeDiff) &&
    state.colorMode === "diff";
  const showLint =
    state.appMode === "lint" &&
    Boolean(state.activeLint) &&
    state.colorMode === "lint";
  ui.setArmourLegendVisible(showArmour);
  ui.setDiffLegendVisible(showDiff);
  ui.setLintLegendVisible(showLint);
}

function syncEmptyOverlayCopy() {
  const overlay = dom.viewportOverlayEmpty;
  if (!overlay) return;
  const heading = overlay.querySelector("h2");
  const desc = overlay.querySelector("p");
  if (state.appMode === "diff") {
    if (heading) heading.textContent = "Ready to compare";
    if (desc) {
      desc.textContent =
        "Pick Base (A) and Target (B) in the left panel, then click Compare A -> B.";
    }
  } else if (state.appMode === "lint") {
    if (heading) heading.textContent = "Ready to audit";
    if (desc) {
      desc.textContent =
        "Pick a blueprint in the left panel, configure rules, and click Run Vulnerability Lint.";
    }
  } else {
    if (heading) heading.textContent = "Ready to inspect";
    if (desc) {
      desc.textContent =
        "Choose a blueprint from the library or drop a file to begin.";
    }
  }
}

function syncModeChrome() {
  const isInspect = state.appMode === "inspect";
  const isDiff = state.appMode === "diff";
  const isLint = state.appMode === "lint";

  if (dom.appModeInspect) {
    dom.appModeInspect.classList.toggle("active", isInspect);
    dom.appModeInspect.setAttribute("aria-selected", String(isInspect));
  }
  if (dom.appModeDiff) {
    dom.appModeDiff.classList.toggle("active", isDiff);
    dom.appModeDiff.setAttribute("aria-selected", String(isDiff));
  }
  if (dom.appModeLint) {
    dom.appModeLint.classList.toggle("active", isLint);
    dom.appModeLint.setAttribute("aria-selected", String(isLint));
  }

  dom.diffPanel?.classList.toggle("hidden", !isDiff);
  dom.lintPanel?.classList.toggle("hidden", !isLint);

  const inspectSections = document.querySelectorAll(".inspect-section");
  for (const sec of inspectSections) {
    if (dom.constructTree && sec.contains(dom.constructTree)) {
      sec.classList.remove("hidden");
    } else {
      sec.classList.toggle("hidden", !isInspect);
    }
  }

  syncColorModeControl();
  syncEmptyOverlayCopy();
}

function extractMeshGuids(sceneData) {
  const rawPalette = Array.isArray(sceneData?.instances?.mesh_palette)
    ? sceneData.instances.mesh_palette
    : [];
  const meshGuids = [];
  const seenGuids = new Set();
  for (const guid of rawPalette) {
    if (typeof guid === "string" && guid && !seenGuids.has(guid)) {
      seenGuids.add(guid);
      meshGuids.push(guid);
    }
  }
  return meshGuids;
}

function parseDiffSelection(key) {
  if (typeof key !== "string" || !key) return null;
  if (key.startsWith("path:")) {
    return { path: key.slice(5), blueprint_id: null };
  }
  if (key.startsWith("id:")) {
    return { path: null, blueprint_id: key.slice(3) };
  }
  return null;
}

function getActiveInspectSelectionKey() {
  if (!state.activeScene) return null;
  const isUploaded = state.uploadedBlueprints.some(
    (u) => u.blueprint_id === state.activeScene.blueprint_id
  );
  if (isUploaded && state.activeScene.blueprint_id) {
    return `id:${state.activeScene.blueprint_id}`;
  }
  if (state.activeScene.source_path) {
    return `path:${state.activeScene.source_path}`;
  }
  if (state.activeScene.blueprint_id) {
    return `id:${state.activeScene.blueprint_id}`;
  }
  return null;
}

function refreshDiffSelectors(preferredBaseKey = null, preferredTargetKey = null) {
  const baseCandidate =
    preferredBaseKey !== null
      ? preferredBaseKey
      : dom.diffBaseSelect?.value || state.diffBaseKey;
  const targetCandidate =
    preferredTargetKey !== null
      ? preferredTargetKey
      : dom.diffTargetSelect?.value || state.diffTargetKey;

  const resolved = ui.populateDiffSelectors(
    state.blueprintFiles,
    state.uploadedBlueprints,
    baseCandidate,
    targetCandidate
  );
  state.diffBaseKey = resolved.baseKey;
  state.diffTargetKey = resolved.targetKey;
}

function refreshLintSelector(preferredKey = null) {
  const candidate =
    preferredKey !== null
      ? preferredKey
      : dom.lintTargetSelect?.value || state.lintTargetKey;
  state.lintTargetKey = ui.populateLintSelector(
    state.blueprintFiles,
    state.uploadedBlueprints,
    candidate
  );
}

function recordUploadedBlueprint(sceneData, fallbackName = null) {
  if (!sceneData?.blueprint_id) return;
  const entry = {
    blueprint_id: sceneData.blueprint_id,
    name: sceneData.name || fallbackName || sceneData.blueprint_id,
  };
  const existingIdx = state.uploadedBlueprints.findIndex(
    (item) => item.blueprint_id === entry.blueprint_id
  );
  if (existingIdx >= 0) {
    state.uploadedBlueprints[existingIdx] = entry;
  } else {
    state.uploadedBlueprints.unshift(entry);
  }
}

function refreshVisibilityAndMetrics() {
  const sliceState = slicer.getState();
  viewport.setSliceCameraMode(sliceState);
  const hiddenSet =
    state.appMode === "diff"
      ? state.hiddenDiffConstructs
      : state.appMode === "lint"
        ? state.hiddenLintConstructs
        : state.hiddenConstructs;
  const statusFilter =
    state.appMode === "diff"
      ? state.diffFilters
      : state.appMode === "lint"
        ? state.lintFilters
        : null;
  const { visibleCount, totalCount } = viewport.applyVisibility(
    hiddenSet,
    slicer.getPredicate(),
    statusFilter
  );
  ui.setStatusMetrics(visibleCount, totalCount, viewport.getCameraMode(), sliceState);
}

function handleSliceChange() {
  refreshVisibilityAndMetrics();
}

function getLintInstanceWorldCenter(instanceIndex) {
  const centers = state.activeLint?.instances?.centers;
  if (
    !centers ||
    !Number.isInteger(instanceIndex) ||
    instanceIndex < 0 ||
    instanceIndex * 3 + 2 >= centers.length
  ) {
    return null;
  }
  const i3 = instanceIndex * 3;
  return [centers[i3], centers[i3 + 1], centers[i3 + 2]];
}

function sliceToLintInstance(instanceIndex, worldCenter = null) {
  const center =
    Array.isArray(worldCenter) && worldCenter.length >= 3
      ? worldCenter
      : getLintInstanceWorldCenter(instanceIndex);
  if (!center) return;
  const axis = dom.sliceAxisSelect?.value || slicer.getState().axis || "y";
  const axisIdx = axis === "x" ? 0 : axis === "z" ? 2 : 1;
  const coord = Math.round(Number(center[axisIdx]) || 0);
  slicer.sliceToCoordinate(axis, coord, "ortho2d");
  viewport.focusOnInstance(instanceIndex);
}

function focusLintInstanceIn3D(instanceIndex) {
  const sliceState = slicer.getState();
  const slicePred = slicer.getPredicate();
  const isHiddenBySlice =
    sliceState.enabled &&
    (sliceState.mode === "ortho2d" || (slicePred && !slicePred(instanceIndex)));
  if (isHiddenBySlice) {
    slicer.setEnabled(false);
  }
  viewport.focusOnInstance(instanceIndex);
}

function collectRelatedIndices(activeFinding, findingsList) {
  if (
    Array.isArray(activeFinding?.related_instance_indices) &&
    activeFinding.related_instance_indices.length > 0
  ) {
    return activeFinding.related_instance_indices;
  }
  const merged = [];
  const seen = new Set();
  for (const f of Array.isArray(findingsList) ? findingsList : []) {
    if (!Array.isArray(f?.related_instance_indices)) continue;
    for (const idx of f.related_instance_indices) {
      if (!seen.has(idx)) {
        seen.add(idx);
        merged.push(idx);
      }
    }
  }
  return merged;
}

function renderLintFindingsList() {
  if (!state.activeLint) {
    ui.renderLintFindings(null);
    return;
  }
  ui.renderLintFindings(state.activeLint.findings || [], {
    groupFilter: state.lintGroupFilter,
    searchQuery: state.lintSearchQuery,
    selectedFindingId: state.selectedLintFindingId,
    onSelectFinding: handleSelectLintFinding,
  });
}

async function loadLintBlockDetail(instanceIndex, activeFinding = null) {
  state.detailLoadSeq += 1;
  const seq = state.detailLoadSeq;

  if (
    instanceIndex === null ||
    instanceIndex === undefined ||
    !state.activeLint?.lint_id
  ) {
    ui.clearInspector();
    dom.inspectorPane?.classList.remove("inspector-open");
    viewport.clearRelatedHighlights();
    viewport.clearArmorRayIndicators();
    return;
  }

  if (!activeFinding) {
    viewport.clearRelatedHighlights();
    viewport.clearArmorRayIndicators();
  }

  dom.inspectorPane?.classList.add("inspector-open");
  ui.renderInspectorLoading();

  try {
    const detail = await getLintBlockDetail(
      state.activeLint.lint_id,
      instanceIndex
    );
    if (seq !== state.detailLoadSeq || state.appMode !== "lint") return;

    const armorProfile =
      detail.armor_profile || activeFinding?.armor_profile || null;
    const worldCenter =
      detail.block?.world_center ||
      activeFinding?.world_center ||
      getLintInstanceWorldCenter(instanceIndex);

    if (armorProfile && worldCenter) {
      viewport.setArmorRayIndicators(
        worldCenter,
        armorProfile,
        state.activeLint?.options
      );
    } else {
      viewport.clearArmorRayIndicators();
    }

    const relatedIndices = collectRelatedIndices(activeFinding, detail.findings);
    if (relatedIndices.length > 0) {
      viewport.setRelatedHighlights(relatedIndices);
    } else {
      viewport.clearRelatedHighlights();
    }

    ui.renderLintBlockDetail(detail, {
      activeFinding,
      options: state.activeLint?.options || null,
      onFocus3D: (d) => focusLintInstanceIn3D(d.instance_index),
      onSliceToLayer: (d) =>
        sliceToLintInstance(d.instance_index, d.block?.world_center),
    });
  } catch (err) {
    if (seq !== state.detailLoadSeq || state.appMode !== "lint") return;
    viewport.clearRelatedHighlights();
    viewport.clearArmorRayIndicators();
    ui.renderInspectorError(err?.message || "Failed to load lint block details.");
    ui.setStatus(`Inspector error: ${err?.message || err}`, "error");
  }
}

function handleSelectLintFinding(finding) {
  if (!finding || !state.activeLint) return;
  const instanceIndex = Number(finding.instance_index);
  if (!Number.isInteger(instanceIndex) || instanceIndex < 0) return;

  state.selectedLintFindingId = finding.finding_id || null;
  state.selectedLintFinding = finding;
  renderLintFindingsList();

  const clickBehavior =
    dom.lintClickBehavior?.value || state.lintClickBehavior || "focus3d";
  state.lintClickBehavior = clickBehavior;

  if (clickBehavior === "autoslice") {
    sliceToLintInstance(instanceIndex, finding.world_center);
  } else {
    focusLintInstanceIn3D(instanceIndex);
  }

  if (
    Array.isArray(finding.related_instance_indices) &&
    finding.related_instance_indices.length > 0
  ) {
    viewport.setRelatedHighlights(finding.related_instance_indices);
  } else {
    viewport.clearRelatedHighlights();
  }

  const worldCenter =
    finding.world_center || getLintInstanceWorldCenter(instanceIndex);
  if (finding.armor_profile && worldCenter) {
    viewport.setArmorRayIndicators(
      worldCenter,
      finding.armor_profile,
      state.activeLint?.options
    );
  } else {
    viewport.clearArmorRayIndicators();
  }

  loadLintBlockDetail(instanceIndex, finding);
}

async function handleSelectBlock(constructIndex, blockIndex, globalIdx) {
  if (state.appMode === "lint") {
    const instanceIdx =
      globalIdx !== null && globalIdx !== undefined ? globalIdx : blockIndex;
    if (
      instanceIdx === null ||
      instanceIdx === undefined ||
      !state.activeLint?.lint_id
    ) {
      state.detailLoadSeq += 1;
      state.selectedLintFindingId = null;
      state.selectedLintFinding = null;
      renderLintFindingsList();
      viewport.clearRelatedHighlights();
      viewport.clearArmorRayIndicators();
      ui.clearInspector();
      dom.inspectorPane?.classList.remove("inspector-open");
      return;
    }

    const matchedFinding =
      (state.activeLint.findings || []).find(
        (f) => Number(f.instance_index) === Number(instanceIdx)
      ) || null;
    state.selectedLintFindingId = matchedFinding?.finding_id || null;
    state.selectedLintFinding = matchedFinding;
    renderLintFindingsList();
    await loadLintBlockDetail(instanceIdx, matchedFinding);
    return;
  }

  state.detailLoadSeq += 1;
  const seq = state.detailLoadSeq;

  if (state.appMode === "diff") {
    const instanceIdx = blockIndex !== null && blockIndex !== undefined ? blockIndex : globalIdx;
    if (
      instanceIdx === null ||
      instanceIdx === undefined ||
      !state.activeDiff?.diff_id
    ) {
      ui.clearInspector();
      dom.inspectorPane?.classList.remove("inspector-open");
      return;
    }

    dom.inspectorPane?.classList.add("inspector-open");
    ui.renderInspectorLoading();
    try {
      const detail = await getDiffBlockDetail(state.activeDiff.diff_id, instanceIdx);
      if (seq !== state.detailLoadSeq) return;
      ui.renderDiffBlockDetail(detail);
    } catch (err) {
      if (seq !== state.detailLoadSeq) return;
      ui.renderInspectorError(err?.message || "Failed to load diff block details.");
      ui.setStatus(`Inspector error: ${err?.message || err}`, "error");
    }
    return;
  }

  if (
    constructIndex === null ||
    blockIndex === null ||
    !state.activeScene?.blueprint_id
  ) {
    ui.clearInspector();
    dom.inspectorPane?.classList.remove("inspector-open");
    return;
  }

  dom.inspectorPane?.classList.add("inspector-open");
  ui.renderInspectorLoading();
  try {
    const detail = await getBlockDetail(
      state.activeScene.blueprint_id,
      constructIndex,
      blockIndex
    );
    if (seq !== state.detailLoadSeq) return;
    ui.renderBlockDetail(detail);
  } catch (err) {
    if (seq !== state.detailLoadSeq) return;
    ui.renderInspectorError(err?.message || "Failed to load block metadata.");
    ui.setStatus(`Inspector error: ${err?.message || err}`, "error");
  }
}

async function loadMeshesForScene(
  sceneData,
  meshGuids,
  activeSeq,
  sceneLabel = null,
  customStatus = null
) {
  const displayName = sceneLabel || sceneData.name || "Scene";
  const blockCountNum =
    sceneData.instances?.count ?? sceneData.summary?.total_blocks ?? 0;
  const totalBlocks = blockCountNum.toLocaleString();
  const requestedCount = meshGuids.length;

  try {
    const result = await fetchMeshBatch(meshGuids);
    if (activeSeq !== state.activeSceneSeq) return;

    const meshes = result?.meshes || {};
    const resolvedCount = Object.keys(meshes).length;
    const missingCount = Array.isArray(result?.missing)
      ? result.missing.length
      : 0;

    viewport.setMeshes(meshes);
    refreshVisibilityAndMetrics();

    if (customStatus && customStatus.text) {
      const meshNote =
        missingCount > 0
          ? `${resolvedCount}/${requestedCount} meshes; ${missingCount} box fallback`
          : `${resolvedCount}/${requestedCount} meshes`;
      ui.setStatus(
        `${customStatus.text} · ${meshNote}`,
        customStatus.tone || "ok"
      );
    } else if (missingCount > 0) {
      ui.setStatus(
        `Loaded "${displayName}" (${totalBlocks} blocks, ${resolvedCount}/${requestedCount} meshes; ${missingCount} box fallback)`,
        "ok"
      );
    } else {
      ui.setStatus(
        `Loaded "${displayName}" (${totalBlocks} blocks, ${resolvedCount}/${requestedCount} meshes)`,
        "ok"
      );
    }
  } catch (err) {
    if (activeSeq !== state.activeSceneSeq) return;
    ui.setStatus(
      `Loaded "${displayName}" (${totalBlocks} blocks) · Mesh fetch unavailable (showing box view): ${err?.message || err}`,
      "warn"
    );
  }
}

function displayInspectScene(sceneData, resetHidden = false) {
  state.activeSceneSeq += 1;
  const activeSeq = state.activeSceneSeq;
  state.detailLoadSeq += 1;

  if (resetHidden) {
    state.hiddenConstructs = new Set();
  }

  ui.clearInspector();
  dom.inspectorPane?.classList.remove("inspector-open");

  if (!sceneData) {
    state.activeMeshGuids = [];
    slicer.setSceneData(null, null, null);
    viewport.setSliceCameraMode({ enabled: false });
    viewport.clearScene();
    syncLegends();
    ui.setActiveBlueprintName(null);
    ui.renderConstructTree([], state.hiddenConstructs, handleToggleConstruct);
    ui.renderStatsSummary(null);
    ui.renderCategoryBreakdown(null);
    ui.setStatusMetrics(0, 0, viewport.getCameraMode(), slicer.getState());
    return;
  }

  ui.setActiveBlueprintName(sceneData.name, sceneData.game_version);
  ui.renderStatsSummary(sceneData.summary);
  ui.renderCategoryBreakdown(sceneData.summary);
  ui.renderConstructTree(
    sceneData.constructs,
    state.hiddenConstructs,
    handleToggleConstruct
  );
  ui.renderBlueprintList(
    state.blueprintFiles,
    dom.blueprintSearch?.value || "",
    sceneData.source_path,
    handleSelectBlueprintFile
  );

  slicer.setSceneData(
    sceneData.summary?.bounds_min,
    sceneData.summary?.bounds_max,
    sceneData.instances
  );

  syncColorModeControl();

  viewport.loadScene(sceneData, {
    renderMode: state.renderMode,
    colorMode: state.colorMode,
    gridVisible: dom.toggleGrid ? dom.toggleGrid.checked : true,
    comVisible: dom.toggleCom ? dom.toggleCom.checked : false,
  });

  refreshVisibilityAndMetrics();

  const totalBlocks = sceneData.summary?.total_blocks?.toLocaleString() ?? "0";
  const meshGuids = extractMeshGuids(sceneData);
  state.activeMeshGuids = meshGuids;

  if (meshGuids.length > 0) {
    ui.setStatus(
      `Loaded "${sceneData.name}" (${totalBlocks} blocks) · Loading ${meshGuids.length.toLocaleString()} meshes...`,
      "info"
    );
    loadMeshesForScene(sceneData, meshGuids, activeSeq, sceneData.name);
  } else {
    ui.setStatus(`Loaded "${sceneData.name}" (${totalBlocks} blocks)`, "ok");
  }
}

function displayDiffScene(diffData, resetHidden = false) {
  state.activeSceneSeq += 1;
  const activeSeq = state.activeSceneSeq;
  state.detailLoadSeq += 1;

  if (resetHidden) {
    state.hiddenDiffConstructs = new Set();
  }

  ui.clearInspector();
  dom.inspectorPane?.classList.remove("inspector-open");

  if (!diffData) {
    state.activeMeshGuids = [];
    slicer.setSceneData(null, null, null);
    viewport.setSliceCameraMode({ enabled: false });
    viewport.clearScene();
    syncLegends();
    ui.setActiveBlueprintName(null);
    ui.renderConstructTree([], state.hiddenDiffConstructs, handleToggleConstruct);
    ui.renderDiffSummary(null);
    ui.renderDiffBreakdown(null);
    ui.setStatusMetrics(0, 0, viewport.getCameraMode(), slicer.getState());
    return;
  }

  const baseName = diffData.base?.name || "Base";
  const targetName = diffData.target?.name || "Target";
  const diffTitle = `${baseName} → ${targetName}`;

  ui.setActiveBlueprintName(diffTitle, null);
  ui.renderDiffSummary(diffData);
  ui.renderDiffBreakdown(diffData);
  ui.renderConstructTree(
    diffData.constructs,
    state.hiddenDiffConstructs,
    handleToggleConstruct
  );

  slicer.setSceneData(
    diffData.summary?.bounds_min,
    diffData.summary?.bounds_max,
    diffData.instances
  );

  syncColorModeControl();

  viewport.loadScene(diffData, {
    renderMode: state.renderMode,
    colorMode: state.colorMode,
    ghostUnchanged: state.ghostUnchanged,
    gridVisible: dom.toggleGrid ? dom.toggleGrid.checked : true,
    comVisible: dom.toggleCom ? dom.toggleCom.checked : false,
  });

  refreshVisibilityAndMetrics();

  const s = diffData.summary || {};
  const deltaSummary = `+${(s.added_blocks ?? 0).toLocaleString()} / -${(s.removed_blocks ?? 0).toLocaleString()} / ~${(s.modified_blocks ?? 0).toLocaleString()}`;
  const meshGuids = extractMeshGuids(diffData);
  state.activeMeshGuids = meshGuids;

  if (meshGuids.length > 0) {
    ui.setStatus(
      `Diff "${diffTitle}" (${deltaSummary}) · Loading ${meshGuids.length.toLocaleString()} meshes...`,
      "info"
    );
    loadMeshesForScene(diffData, meshGuids, activeSeq, diffTitle);
  } else {
    ui.setStatus(`Diff "${diffTitle}" (${deltaSummary})`, "ok");
  }
}

function displayLintScene(lintData, resetHidden = false) {
  state.activeSceneSeq += 1;
  const activeSeq = state.activeSceneSeq;
  state.detailLoadSeq += 1;

  if (resetHidden) {
    state.hiddenLintConstructs = new Set();
  }
  state.selectedLintFindingId = null;
  state.selectedLintFinding = null;

  ui.clearInspector();
  dom.inspectorPane?.classList.remove("inspector-open");
  viewport.clearRelatedHighlights();
  viewport.clearArmorRayIndicators();

  if (!lintData) {
    state.activeMeshGuids = [];
    slicer.setSceneData(null, null, null);
    viewport.setSliceCameraMode({ enabled: false });
    viewport.clearScene();
    syncLegends();
    ui.setActiveBlueprintName(null);
    ui.renderConstructTree([], state.hiddenLintConstructs, handleToggleConstruct);
    ui.renderLintSummary(null);
    ui.renderLintFindings(null);
    ui.setStatusMetrics(0, 0, viewport.getCameraMode(), slicer.getState());
    return;
  }

  const lintTitle = lintData.name || "Lint Audit";
  ui.setActiveBlueprintName(lintTitle, lintData.game_version || null);
  ui.renderLintSummary(lintData);
  renderLintFindingsList();
  ui.renderConstructTree(
    lintData.constructs,
    state.hiddenLintConstructs,
    handleToggleConstruct
  );

  slicer.setSceneData(
    lintData.summary?.bounds_min,
    lintData.summary?.bounds_max,
    lintData.instances
  );

  syncColorModeControl();

  viewport.loadScene(lintData, {
    renderMode: state.renderMode,
    colorMode: state.colorMode,
    ghostHealthy: state.ghostHealthy,
    gridVisible: dom.toggleGrid ? dom.toggleGrid.checked : true,
    comVisible: dom.toggleCom ? dom.toggleCom.checked : false,
  });

  refreshVisibilityAndMetrics();

  const s = lintData.summary || {};
  const lintSummaryText = `${(s.critical_count ?? 0).toLocaleString()} crit / ${(s.warning_count ?? 0).toLocaleString()} warn / ${(s.info_count ?? 0).toLocaleString()} info`;
  const meshGuids = extractMeshGuids(lintData);
  state.activeMeshGuids = meshGuids;

  const lintTone = (s.critical_count ?? 0) > 0 ? "warn" : "ok";
  const lintStatusBase = `Lint "${lintTitle}" (${lintSummaryText})`;

  if (meshGuids.length > 0) {
    ui.setStatus(
      `${lintStatusBase} · Loading ${meshGuids.length.toLocaleString()} meshes...`,
      "info"
    );
    loadMeshesForScene(lintData, meshGuids, activeSeq, lintTitle, {
      text: lintStatusBase,
      tone: lintTone,
    });
  } else {
    ui.setStatus(lintStatusBase, lintTone);
  }
}

function applyLoadedScene(sceneData) {
  state.activeScene = sceneData;
  if (state.appMode === "inspect") {
    displayInspectScene(sceneData, true);
  }
}

function setAppMode(mode) {
  const nextMode =
    mode === "diff" ? "diff" : mode === "lint" ? "lint" : "inspect";
  if (state.appMode === nextMode) return;

  if (state.lintAutoRerunTimer !== null) {
    clearTimeout(state.lintAutoRerunTimer);
    state.lintAutoRerunTimer = null;
  }

  state.appMode = nextMode;
  syncModeChrome();

  if (nextMode === "diff") {
    let preferredBase = state.diffBaseKey || null;
    if (
      (!preferredBase || (!state.activeDiff && !state.diffSelectorsTouched)) &&
      state.activeScene
    ) {
      preferredBase = getActiveInspectSelectionKey() || preferredBase;
    }
    refreshDiffSelectors(preferredBase, state.diffTargetKey || null);
    if (state.activeDiff) {
      displayDiffScene(state.activeDiff, false);
    } else {
      displayDiffScene(null, false);
      ui.setStatus(
        "Compare mode: choose Base (A) and Target (B), then click Compare.",
        "info"
      );
    }
  } else if (nextMode === "lint") {
    let preferredTarget = state.lintTargetKey || null;
    if (
      (!preferredTarget || (!state.activeLint && !state.lintTargetTouched)) &&
      state.activeScene
    ) {
      preferredTarget = getActiveInspectSelectionKey() || preferredTarget;
    }
    refreshLintSelector(preferredTarget);
    if (state.activeLint) {
      displayLintScene(state.activeLint, false);
    } else {
      displayLintScene(null, false);
      ui.setStatus(
        "Lint mode: choose a blueprint and click Run Vulnerability Lint.",
        "info"
      );
    }
  } else {
    if (state.inspectReloadPending && state.lastLoadPath) {
      state.inspectReloadPending = false;
      displayInspectScene(null, false);
      const fallbackName = state.lastLoadPath.split(/[\\/]/).pop() || "blueprint";
      handleSelectBlueprintFile({ path: state.lastLoadPath, name: fallbackName });
    } else {
      displayInspectScene(state.activeScene, false);
      if (!state.activeScene) {
        ui.setStatus(
          "Inspect mode: choose a blueprint from the library or drop a file.",
          "info"
        );
      }
    }
  }
}

function handleToggleConstruct(constructIndex, visible) {
  const hiddenSet =
    state.appMode === "diff"
      ? state.hiddenDiffConstructs
      : state.appMode === "lint"
        ? state.hiddenLintConstructs
        : state.hiddenConstructs;
  if (visible) {
    hiddenSet.delete(constructIndex);
  } else {
    hiddenSet.add(constructIndex);
  }
  ui.updateConstructRow(constructIndex, visible);
  refreshVisibilityAndMetrics();
}

async function handleSelectBlueprintFile(file) {
  if (!file?.path) return;
  state.sceneLoadSeq += 1;
  const seq = state.sceneLoadSeq;

  ui.setStatus(`Loading "${file.name}"...`, "info");
  try {
    const sceneData = await loadBlueprintByPath(file.path);
    if (seq !== state.sceneLoadSeq) return;
    state.lastLoadPath = file.path;
    state.lastUploadFile = null;
    applyLoadedScene(sceneData);
  } catch (err) {
    if (seq !== state.sceneLoadSeq) return;
    ui.setStatus(`Failed to load "${file.name}": ${err?.message || err}`, "error");
  }
}

async function handleUploadFile(file) {
  if (!file) return;
  state.sceneLoadSeq += 1;
  const seq = state.sceneLoadSeq;
  const epoch = state.catalogEpoch;

  ui.setStatus(`Uploading "${file.name}"...`, "info");
  try {
    const sceneData = await uploadBlueprintFile(file);
    if (epoch !== state.catalogEpoch) return;
    // Always record completed uploads so rapid multi-file drops stay selectable in Compare mode.
    recordUploadedBlueprint(sceneData, file.name);
    const uploadedKey = `id:${sceneData.blueprint_id}`;

    if (state.appMode === "diff") {
      if (!state.diffBaseKey) {
        refreshDiffSelectors(uploadedKey, state.diffTargetKey || null);
      } else {
        refreshDiffSelectors(state.diffBaseKey, uploadedKey);
      }
      refreshLintSelector();
      state.diffSelectorsTouched = true;
      ui.setStatus(
        `Uploaded "${sceneData.name || file.name}" - available in Compare selectors.`,
        "ok"
      );
      return;
    }

    if (state.appMode === "lint") {
      refreshLintSelector(uploadedKey);
      refreshDiffSelectors();
      state.lintTargetTouched = true;
      ui.setStatus(
        `Uploaded "${sceneData.name || file.name}" - selected in Lint target selector.`,
        "ok"
      );
      return;
    }

    refreshDiffSelectors();
    refreshLintSelector();
    if (seq !== state.sceneLoadSeq) return;
    state.lastLoadPath = null;
    state.lastUploadFile = file;
    state.inspectReloadPending = false;
    applyLoadedScene(sceneData);
  } catch (err) {
    if (seq !== state.sceneLoadSeq) return;
    ui.setStatus(`Upload failed for "${file.name}": ${err?.message || err}`, "error");
  }
}

async function handleRunDiff() {
  const baseKey = dom.diffBaseSelect?.value || state.diffBaseKey;
  const targetKey = dom.diffTargetSelect?.value || state.diffTargetKey;
  state.diffBaseKey = baseKey;
  state.diffTargetKey = targetKey;

  const baseSel = parseDiffSelection(baseKey);
  const targetSel = parseDiffSelection(targetKey);
  if (!baseSel || !targetSel) {
    ui.setStatus(
      "Select both Base (A) and Target (B) blueprints to compare.",
      "warn"
    );
    return;
  }

  state.diffLoadSeq += 1;
  const seq = state.diffLoadSeq;
  const btn = dom.btnRunDiff;
  if (btn) btn.disabled = true;

  ui.setStatus("Running blueprint comparison...", "info");
  try {
    const diffData = await runBlueprintDiff({
      base_path: baseSel.path,
      base_blueprint_id: baseSel.blueprint_id,
      target_path: targetSel.path,
      target_blueprint_id: targetSel.blueprint_id,
      align_origin: dom.diffAlignOrigin ? Boolean(dom.diffAlignOrigin.checked) : true,
    });
    if (seq !== state.diffLoadSeq) return;

    state.activeDiff = diffData;
    state.hiddenDiffConstructs = new Set();
    state.diffColorMode = "diff";
    if (state.appMode === "diff") {
      displayDiffScene(diffData, true);
    }
  } catch (err) {
    if (seq !== state.diffLoadSeq) return;
    ui.setStatus(`Comparison failed: ${err?.message || err}`, "error");
  } finally {
    if (btn && seq === state.diffLoadSeq) {
      btn.disabled = false;
    }
  }
}

function collectLintRequestOptions() {
  const armorTargets = [];
  if (dom.lintCatHeart ? dom.lintCatHeart.checked : true) {
    armorTargets.push("heart");
  }
  if (dom.lintCatVolatile ? dom.lintCatVolatile.checked : true) {
    armorTargets.push("volatile");
  }
  if (dom.lintCatWeapons?.checked) {
    armorTargets.push("weapons");
  }
  if (dom.lintCatEngines?.checked) {
    armorTargets.push("engines");
  }

  return {
    include_surrounding_armor: dom.lintIncludeSurrounding
      ? Boolean(dom.lintIncludeSurrounding.checked)
      : true,
    armor_targets: armorTargets,
    enable_armor_rules: dom.lintRuleArmor
      ? Boolean(dom.lintRuleArmor.checked)
      : true,
    enable_volatility_rules: dom.lintRuleVolatility
      ? Boolean(dom.lintRuleVolatility.checked)
      : true,
    enable_structural_rules: dom.lintRuleStructure
      ? Boolean(dom.lintRuleStructure.checked)
      : true,
  };
}

function scheduleLintAutoRerun() {
  if (state.appMode !== "lint" || !state.activeLint) return;
  if (state.lintAutoRerunTimer !== null) {
    clearTimeout(state.lintAutoRerunTimer);
  }
  state.lintAutoRerunTimer = setTimeout(() => {
    state.lintAutoRerunTimer = null;
    if (state.appMode === "lint" && state.activeLint) {
      handleRunLint();
    }
  }, 160);
}

async function handleRunLint() {
  if (state.lintAutoRerunTimer !== null) {
    clearTimeout(state.lintAutoRerunTimer);
    state.lintAutoRerunTimer = null;
  }

  const targetKey = dom.lintTargetSelect?.value || state.lintTargetKey;
  state.lintTargetKey = targetKey;

  const targetSel = parseDiffSelection(targetKey);
  if (!targetSel) {
    ui.setStatus("Select a blueprint to run vulnerability lint.", "warn");
    return;
  }

  state.lintLoadSeq += 1;
  const seq = state.lintLoadSeq;
  const btn = dom.btnRunLint;
  if (btn) btn.disabled = true;

  ui.setStatus("Running vulnerability lint...", "info");
  try {
    const lintData = await runBlueprintLint({
      path: targetSel.path,
      blueprint_id: targetSel.blueprint_id,
      ...collectLintRequestOptions(),
    });
    if (seq !== state.lintLoadSeq) return;

    state.activeLint = lintData;
    state.hiddenLintConstructs = new Set();
    state.lintColorMode = "lint";
    state.selectedLintFindingId = null;
    state.selectedLintFinding = null;
    if (state.appMode === "lint") {
      displayLintScene(lintData, true);
    }
  } catch (err) {
    if (seq !== state.lintLoadSeq) return;
    ui.setStatus(`Vulnerability lint failed: ${err?.message || err}`, "error");
  } finally {
    if (btn && seq === state.lintLoadSeq) {
      btn.disabled = false;
    }
  }
}

async function handleRebuildCatalog() {
  const btn = dom.btnRebuildCatalog;
  if (btn) btn.disabled = true;
  ui.renderCatalogStatus(null, "loading");
  ui.setStatus("Rebuilding From The Depths item catalog...", "info");

  try {
    const status = await rebuildCatalog();
    clearMeshCache();
    // Invalidate in-flight requests and backend-evicted scene/diff/lint caches.
    if (state.lintAutoRerunTimer !== null) {
      clearTimeout(state.lintAutoRerunTimer);
      state.lintAutoRerunTimer = null;
    }
    state.catalogEpoch += 1;
    state.sceneLoadSeq += 1;
    state.diffLoadSeq += 1;
    state.lintLoadSeq += 1;
    state.detailLoadSeq += 1;
    if (dom.btnRunDiff) dom.btnRunDiff.disabled = false;
    if (dom.btnRunLint) dom.btnRunLint.disabled = false;
    ui.renderCatalogStatus(status, "ready");
    const wasDiffMode = state.appMode === "diff";
    const wasLintMode = state.appMode === "lint";
    const hadActiveDiff = Boolean(state.activeDiff);
    const hadActiveLint = Boolean(state.activeLint);
    const canRerunDiffByPath =
      wasDiffMode &&
      hadActiveDiff &&
      state.diffBaseKey.startsWith("path:") &&
      state.diffTargetKey.startsWith("path:");
    const canRerunLintByPath =
      wasLintMode &&
      hadActiveLint &&
      state.lintTargetKey.startsWith("path:");
    const savedLastLoadPath = state.lastLoadPath;
    const savedLastUploadFile = state.lastUploadFile;

    state.uploadedBlueprints = [];
    state.activeDiff = null;
    state.activeLint = null;
    state.activeScene = null;
    state.selectedLintFindingId = null;
    state.selectedLintFinding = null;
    state.inspectReloadPending =
      (wasDiffMode || wasLintMode) && Boolean(savedLastLoadPath);
    if (wasDiffMode || wasLintMode) {
      state.lastUploadFile = null;
    }
    refreshDiffSelectors();
    refreshLintSelector();

    if (canRerunDiffByPath) {
      await handleRunDiff();
    } else if (wasDiffMode) {
      displayDiffScene(null, true);
      ui.setStatus(
        hadActiveDiff
          ? `Catalog rebuilt (${status.item_count?.toLocaleString() ?? 0} items). Re-select or re-upload blueprints to compare.`
          : `Catalog rebuilt (${status.item_count?.toLocaleString() ?? 0} items).`,
        "ok"
      );
    } else if (canRerunLintByPath) {
      await handleRunLint();
    } else if (wasLintMode) {
      displayLintScene(null, true);
      ui.setStatus(
        hadActiveLint
          ? `Catalog rebuilt (${status.item_count?.toLocaleString() ?? 0} items). Re-select or re-upload a blueprint to lint.`
          : `Catalog rebuilt (${status.item_count?.toLocaleString() ?? 0} items).`,
        "ok"
      );
    } else if (savedLastLoadPath) {
      const name = savedLastLoadPath.split(/[\\/]/).pop() || "active blueprint";
      await handleSelectBlueprintFile({ path: savedLastLoadPath, name });
    } else if (savedLastUploadFile) {
      await handleUploadFile(savedLastUploadFile);
    } else {
      ui.setStatus(
        `Catalog rebuilt (${status.item_count?.toLocaleString() ?? 0} items).`,
        "ok"
      );
    }
  } catch (err) {
    ui.renderCatalogStatus(null, "error");
    ui.setStatus(`Catalog rebuild failed: ${err?.message || err}`, "error");
  } finally {
    if (btn) btn.disabled = false;
  }
}

function wireControls() {
  dom.appModeInspect?.addEventListener("click", () => setAppMode("inspect"));
  dom.appModeDiff?.addEventListener("click", () => setAppMode("diff"));
  dom.appModeLint?.addEventListener("click", () => setAppMode("lint"));

  dom.btnRebuildCatalog?.addEventListener("click", handleRebuildCatalog);

  dom.renderModeSelect?.addEventListener("change", () => {
    state.renderMode = dom.renderModeSelect.value === "box" ? "box" : "mesh";
    viewport.setRenderMode(state.renderMode);
    refreshVisibilityAndMetrics();
    const currentScene =
      state.appMode === "diff"
        ? state.activeDiff
        : state.appMode === "lint"
          ? state.activeLint
          : state.activeScene;
    if (
      state.renderMode === "mesh" &&
      !viewport.hasMeshGroup() &&
      currentScene &&
      state.activeMeshGuids.length > 0
    ) {
      const label =
        state.appMode === "diff"
          ? `${currentScene.base?.name || "Base"} → ${currentScene.target?.name || "Target"}`
          : currentScene.name;
      loadMeshesForScene(
        currentScene,
        state.activeMeshGuids,
        state.activeSceneSeq,
        label
      );
    }
  });

  dom.colorModeSelect?.addEventListener("change", () => {
    const nextColor = dom.colorModeSelect.value;
    state.colorMode = nextColor;
    if (state.appMode === "diff") {
      state.diffColorMode = nextColor;
    } else if (state.appMode === "lint") {
      state.lintColorMode = nextColor;
    } else {
      state.inspectColorMode = nextColor;
    }
    viewport.setColorMode(state.colorMode);
    syncLegends();
  });

  dom.toggleCom?.addEventListener("change", () => {
    viewport.setComVisible(dom.toggleCom.checked);
  });

  dom.toggleGrid?.addEventListener("change", () => {
    viewport.setGridVisible(dom.toggleGrid.checked);
  });

  dom.btnResetCamera?.addEventListener("click", () => {
    viewport.resetCamera();
  });

  dom.btnCloseInspector?.addEventListener("click", () => {
    viewport.clearRelatedHighlights();
    viewport.clearArmorRayIndicators();
    viewport.clearSelection(true);
    dom.inspectorPane?.classList.remove("inspector-open");
  });

  // Diff mode controls
  dom.diffBaseSelect?.addEventListener("change", () => {
    state.diffBaseKey = dom.diffBaseSelect.value;
    state.diffSelectorsTouched = true;
  });

  dom.diffTargetSelect?.addEventListener("change", () => {
    state.diffTargetKey = dom.diffTargetSelect.value;
    state.diffSelectorsTouched = true;
  });

  dom.btnDiffSwap?.addEventListener("click", () => {
    const baseVal = dom.diffBaseSelect?.value || state.diffBaseKey;
    const targetVal = dom.diffTargetSelect?.value || state.diffTargetKey;
    if (dom.diffBaseSelect) dom.diffBaseSelect.value = targetVal;
    if (dom.diffTargetSelect) dom.diffTargetSelect.value = baseVal;
    state.diffBaseKey = targetVal;
    state.diffTargetKey = baseVal;
    state.diffSelectorsTouched = true;
  });

  dom.btnRunDiff?.addEventListener("click", handleRunDiff);

  dom.diffAlignOrigin?.addEventListener("change", () => {
    if (state.appMode === "diff" && state.activeDiff) {
      handleRunDiff();
    }
  });

  dom.diffShowAdded?.addEventListener("change", () => {
    state.diffFilters[1] = Boolean(dom.diffShowAdded.checked);
    refreshVisibilityAndMetrics();
  });

  dom.diffShowRemoved?.addEventListener("change", () => {
    state.diffFilters[2] = Boolean(dom.diffShowRemoved.checked);
    refreshVisibilityAndMetrics();
  });

  dom.diffShowModified?.addEventListener("change", () => {
    state.diffFilters[3] = Boolean(dom.diffShowModified.checked);
    refreshVisibilityAndMetrics();
  });

  dom.diffShowUnchanged?.addEventListener("change", () => {
    state.diffFilters[0] = Boolean(dom.diffShowUnchanged.checked);
    refreshVisibilityAndMetrics();
  });

  dom.diffGhostUnchanged?.addEventListener("change", () => {
    state.ghostUnchanged = Boolean(dom.diffGhostUnchanged.checked);
    viewport.setGhostUnchanged(state.ghostUnchanged);
  });

  // Lint mode controls
  dom.lintTargetSelect?.addEventListener("change", () => {
    state.lintTargetKey = dom.lintTargetSelect.value;
    state.lintTargetTouched = true;
  });

  dom.btnRunLint?.addEventListener("click", handleRunLint);

  const lintRuleControls = [
    dom.lintIncludeSurrounding,
    dom.lintCatHeart,
    dom.lintCatVolatile,
    dom.lintCatWeapons,
    dom.lintCatEngines,
    dom.lintRuleArmor,
    dom.lintRuleVolatility,
    dom.lintRuleStructure,
  ];
  for (const ctrl of lintRuleControls) {
    ctrl?.addEventListener("change", scheduleLintAutoRerun);
  }

  dom.lintClickBehavior?.addEventListener("change", () => {
    state.lintClickBehavior = dom.lintClickBehavior.value || "focus3d";
  });

  dom.lintShowCritical?.addEventListener("change", () => {
    state.lintFilters[3] = Boolean(dom.lintShowCritical.checked);
    refreshVisibilityAndMetrics();
  });

  dom.lintShowWarning?.addEventListener("change", () => {
    state.lintFilters[2] = Boolean(dom.lintShowWarning.checked);
    refreshVisibilityAndMetrics();
  });

  dom.lintShowInfo?.addEventListener("change", () => {
    state.lintFilters[1] = Boolean(dom.lintShowInfo.checked);
    refreshVisibilityAndMetrics();
  });

  dom.lintShowHealthy?.addEventListener("change", () => {
    state.lintFilters[0] = Boolean(dom.lintShowHealthy.checked);
    refreshVisibilityAndMetrics();
  });

  dom.lintGhostHealthy?.addEventListener("change", () => {
    state.ghostHealthy = Boolean(dom.lintGhostHealthy.checked);
    viewport.setGhostHealthy(state.ghostHealthy);
  });

  dom.lintGroupFilter?.addEventListener("change", () => {
    state.lintGroupFilter = dom.lintGroupFilter.value || "all";
    renderLintFindingsList();
  });

  dom.lintSearch?.addEventListener("input", () => {
    state.lintSearchQuery = dom.lintSearch.value || "";
    renderLintFindingsList();
  });

  dom.blueprintSearch?.addEventListener("input", () => {
    ui.renderBlueprintList(
      state.blueprintFiles,
      dom.blueprintSearch.value,
      state.activeScene?.source_path || null,
      handleSelectBlueprintFile
    );
  });

  dom.fileInput?.addEventListener("change", () => {
    const file = dom.fileInput.files?.[0];
    if (file) {
      handleUploadFile(file);
      dom.fileInput.value = "";
    }
  });

  dom.dropZone?.addEventListener("click", (event) => {
    if (event.target.closest("label, input")) return;
    dom.fileInput?.click();
  });

  // Drag-and-drop on #drop-zone AND full viewport fallback
  const dropTargets = [dom.dropZone, dom.viewportWrap].filter(Boolean);
  for (const target of dropTargets) {
    let dragDepth = 0;

    target.addEventListener("dragenter", (event) => {
      event.preventDefault();
      dragDepth += 1;
      target.classList.add("drag-over");
    });

    target.addEventListener("dragover", (event) => {
      event.preventDefault();
      if (event.dataTransfer) {
        event.dataTransfer.dropEffect = "copy";
      }
    });

    target.addEventListener("dragleave", (event) => {
      event.preventDefault();
      dragDepth = Math.max(0, dragDepth - 1);
      if (dragDepth === 0) {
        target.classList.remove("drag-over");
      }
    });

    target.addEventListener("drop", (event) => {
      event.preventDefault();
      dragDepth = 0;
      target.classList.remove("drag-over");
      const file = event.dataTransfer?.files?.[0];
      if (file) {
        handleUploadFile(file);
      }
    });
  }

  // Prevent browser from navigating away if file is dropped outside drop targets
  window.addEventListener("dragover", (event) => event.preventDefault());
  window.addEventListener("drop", (event) => event.preventDefault());
}

async function init() {
  wireControls();
  syncModeChrome();
  ui.setActiveBlueprintName(null);
  ui.clearInspector();
  ui.renderDiffSummary(null);
  ui.renderDiffBreakdown(null);
  ui.renderLintSummary(null);
  ui.renderLintFindings(null);
  ui.setStatusMetrics(0, 0, viewport.getCameraMode(), slicer.getState());
  ui.setStatus("Connecting to FtD CAD backend...", "info");

  const [catalogResult, listResult] = await Promise.allSettled([
    getCatalogStatus(),
    listBlueprints(),
  ]);

  let anyError = null;

  if (catalogResult.status === "fulfilled") {
    ui.renderCatalogStatus(catalogResult.value, "ready");
  } else {
    ui.renderCatalogStatus(null, "error");
    anyError = catalogResult.reason?.message || "Backend unavailable";
  }

  if (listResult.status === "fulfilled") {
    state.blueprintFiles = listResult.value?.files || [];
    ui.renderBlueprintList(
      state.blueprintFiles,
      dom.blueprintSearch?.value || "",
      null,
      handleSelectBlueprintFile
    );
    refreshDiffSelectors();
    refreshLintSelector();
  } else {
    ui.renderBlueprintList([], "", null, handleSelectBlueprintFile);
    refreshDiffSelectors();
    refreshLintSelector();
    anyError = anyError || listResult.reason?.message || "Failed to list blueprints";
  }

  if (anyError) {
    ui.setStatus(`Backend notice: ${anyError}`, "error");
  } else {
    ui.setStatus(
      `Ready. ${state.blueprintFiles.length} local blueprint${state.blueprintFiles.length === 1 ? "" : "s"} discovered.`,
      "ok"
    );
  }
}

init();
