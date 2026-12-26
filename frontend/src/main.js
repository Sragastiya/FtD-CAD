import "./styles.css";
import {
  clearMeshCache,
  fetchMeshBatch,
  getBlockDetail,
  getCatalogStatus,
  getDiffBlockDetail,
  listBlueprints,
  loadBlueprintByPath,
  rebuildCatalog,
  runBlueprintDiff,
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
  activeBlueprintName: $("active-blueprint-name"),
  catalogBadge: $("catalog-badge"),
  btnRebuildCatalog: $("btn-rebuild-catalog"),
  renderModeSelect: $("render-mode-select"),
  colorModeSelect: $("color-mode-select"),
  armourLegend: $("armour-legend"),
  diffLegend: $("diff-legend"),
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
  dom.colorModeSelect?.value && dom.colorModeSelect.value !== "diff"
    ? dom.colorModeSelect.value
    : "paint";

const state = {
  appMode: "inspect", // "inspect" | "diff"
  blueprintFiles: [],
  uploadedBlueprints: [], // [{ blueprint_id, name }]
  activeScene: null,
  activeDiff: null,
  lastLoadPath: null,
  lastUploadFile: null,
  hiddenConstructs: new Set(),
  hiddenDiffConstructs: new Set(),
  renderMode: dom.renderModeSelect?.value === "box" ? "box" : "mesh",
  inspectColorMode: initialColorVal,
  diffColorMode: "diff",
  colorMode: initialColorVal,
  diffFilters: {
    0: dom.diffShowUnchanged ? Boolean(dom.diffShowUnchanged.checked) : true,
    1: dom.diffShowAdded ? Boolean(dom.diffShowAdded.checked) : true,
    2: dom.diffShowRemoved ? Boolean(dom.diffShowRemoved.checked) : true,
    3: dom.diffShowModified ? Boolean(dom.diffShowModified.checked) : true,
  },
  ghostUnchanged: dom.diffGhostUnchanged
    ? Boolean(dom.diffGhostUnchanged.checked)
    : true,
  diffBaseKey: "",
  diffTargetKey: "",
  diffSelectorsTouched: false,
  inspectReloadPending: false,
  sceneLoadSeq: 0,
  diffLoadSeq: 0,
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

function syncColorModeControl() {
  const isDiff = state.appMode === "diff";
  const diffOpt = getDiffColorOption();
  if (diffOpt) {
    diffOpt.hidden = !isDiff;
    diffOpt.disabled = !isDiff;
  }

  state.colorMode = isDiff ? state.diffColorMode : state.inspectColorMode;
  if (!isDiff && state.colorMode === "diff") {
    state.colorMode = "paint";
    state.inspectColorMode = "paint";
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
      : Boolean(state.activeScene);
  const showArmour = hasScene && state.colorMode === "armour";
  const showDiff =
    state.appMode === "diff" &&
    Boolean(state.activeDiff) &&
    state.colorMode === "diff";
  ui.setArmourLegendVisible(showArmour);
  ui.setDiffLegendVisible(showDiff);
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
  } else {
    if (heading) heading.textContent = "Ready to inspect";
    if (desc) {
      desc.textContent =
        "Choose a blueprint from the library or drop a file to begin.";
    }
  }
}

function syncModeChrome() {
  const isDiff = state.appMode === "diff";
  if (dom.appModeInspect) {
    dom.appModeInspect.classList.toggle("active", !isDiff);
    dom.appModeInspect.setAttribute("aria-selected", String(!isDiff));
  }
  if (dom.appModeDiff) {
    dom.appModeDiff.classList.toggle("active", isDiff);
    dom.appModeDiff.setAttribute("aria-selected", String(isDiff));
  }
  dom.diffPanel?.classList.toggle("hidden", !isDiff);

  const inspectSections = document.querySelectorAll(".inspect-section");
  for (const sec of inspectSections) {
    if (dom.constructTree && sec.contains(dom.constructTree)) {
      sec.classList.remove("hidden");
    } else {
      sec.classList.toggle("hidden", isDiff);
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
      : state.hiddenConstructs;
  const diffFilter = state.appMode === "diff" ? state.diffFilters : null;
  const { visibleCount, totalCount } = viewport.applyVisibility(
    hiddenSet,
    slicer.getPredicate(),
    diffFilter
  );
  ui.setStatusMetrics(visibleCount, totalCount, viewport.getCameraMode(), sliceState);
}

function handleSliceChange() {
  refreshVisibilityAndMetrics();
}

async function handleSelectBlock(constructIndex, blockIndex, globalIdx) {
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

async function loadMeshesForScene(sceneData, meshGuids, activeSeq, sceneLabel = null) {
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

    if (missingCount > 0) {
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

function applyLoadedScene(sceneData) {
  state.activeScene = sceneData;
  if (state.appMode === "inspect") {
    displayInspectScene(sceneData, true);
  }
}

function setAppMode(mode) {
  const nextMode = mode === "diff" ? "diff" : "inspect";
  if (state.appMode === nextMode) return;

  state.appMode = nextMode;
  syncModeChrome();

  if (nextMode === "diff") {
    let preferredBase = state.diffBaseKey || null;
    if ((!preferredBase || (!state.activeDiff && !state.diffSelectorsTouched)) && state.activeScene) {
      const isUploaded = state.uploadedBlueprints.some(
        (u) => u.blueprint_id === state.activeScene.blueprint_id
      );
      if (isUploaded && state.activeScene.blueprint_id) {
        preferredBase = `id:${state.activeScene.blueprint_id}`;
      } else if (state.activeScene.source_path) {
        preferredBase = `path:${state.activeScene.source_path}`;
      } else if (state.activeScene.blueprint_id) {
        preferredBase = `id:${state.activeScene.blueprint_id}`;
      }
    }
    refreshDiffSelectors(preferredBase, state.diffTargetKey || null);
    if (state.activeDiff) {
      displayDiffScene(state.activeDiff, false);
    } else {
      displayDiffScene(null, false);
      ui.setStatus("Compare mode: choose Base (A) and Target (B), then click Compare.", "info");
    }
  } else {
    if (state.inspectReloadPending && state.lastLoadPath) {
      state.inspectReloadPending = false;
      const fallbackName = state.lastLoadPath.split(/[\\/]/).pop() || "blueprint";
      handleSelectBlueprintFile({ path: state.lastLoadPath, name: fallbackName });
    } else {
      displayInspectScene(state.activeScene, false);
      if (!state.activeScene) {
        ui.setStatus("Inspect mode: choose a blueprint from the library or drop a file.", "info");
      }
    }
  }
}

function handleToggleConstruct(constructIndex, visible) {
  const hiddenSet =
    state.appMode === "diff"
      ? state.hiddenDiffConstructs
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

  ui.setStatus(`Uploading "${file.name}"...`, "info");
  try {
    const sceneData = await uploadBlueprintFile(file);
    // Always record completed uploads so rapid multi-file drops stay selectable in Compare mode.
    recordUploadedBlueprint(sceneData, file.name);
    const uploadedKey = `id:${sceneData.blueprint_id}`;

    if (state.appMode === "diff") {
      if (!state.diffBaseKey) {
        refreshDiffSelectors(uploadedKey, state.diffTargetKey || null);
      } else {
        refreshDiffSelectors(state.diffBaseKey, uploadedKey);
      }
      state.diffSelectorsTouched = true;
      ui.setStatus(
        `Uploaded "${sceneData.name || file.name}" - available in Compare selectors.`,
        "ok"
      );
      return;
    }

    refreshDiffSelectors();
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

async function handleRebuildCatalog() {
  const btn = dom.btnRebuildCatalog;
  if (btn) btn.disabled = true;
  ui.renderCatalogStatus(null, "loading");
  ui.setStatus("Rebuilding From The Depths item catalog...", "info");

  try {
    const status = await rebuildCatalog();
    clearMeshCache();
    // Invalidate in-flight requests and backend-evicted scene/diff caches.
    state.sceneLoadSeq += 1;
    state.diffLoadSeq += 1;
    ui.renderCatalogStatus(status, "ready");
    const wasDiffMode = state.appMode === "diff";
    const hadActiveDiff = Boolean(state.activeDiff);
    const canRerunDiffByPath =
      wasDiffMode &&
      hadActiveDiff &&
      state.diffBaseKey.startsWith("path:") &&
      state.diffTargetKey.startsWith("path:");
    const savedLastLoadPath = state.lastLoadPath;
    const savedLastUploadFile = state.lastUploadFile;

    state.uploadedBlueprints = [];
    state.activeDiff = null;
    state.activeScene = null;
    state.inspectReloadPending = wasDiffMode && Boolean(savedLastLoadPath);
    if (wasDiffMode) {
      state.lastUploadFile = null;
    }
    refreshDiffSelectors();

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

  dom.btnRebuildCatalog?.addEventListener("click", handleRebuildCatalog);

  dom.renderModeSelect?.addEventListener("change", () => {
    state.renderMode = dom.renderModeSelect.value === "box" ? "box" : "mesh";
    viewport.setRenderMode(state.renderMode);
    refreshVisibilityAndMetrics();
    const currentScene =
      state.appMode === "diff" ? state.activeDiff : state.activeScene;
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
  } else {
    ui.renderBlueprintList([], "", null, handleSelectBlueprintFile);
    refreshDiffSelectors();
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
