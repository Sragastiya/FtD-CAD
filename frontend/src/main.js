import "./styles.css";
import {
  clearMeshCache,
  fetchMeshBatch,
  getBlockDetail,
  getCatalogStatus,
  listBlueprints,
  loadBlueprintByPath,
  rebuildCatalog,
  uploadBlueprintFile,
} from "./api.js";
import { Slicer } from "./slicer.js";
import { UIController } from "./ui.js";
import { Viewport } from "./viewport.js";

function $(id) {
  return document.getElementById(id);
}

const dom = {
  activeBlueprintName: $("active-blueprint-name"),
  catalogBadge: $("catalog-badge"),
  btnRebuildCatalog: $("btn-rebuild-catalog"),
  renderModeSelect: $("render-mode-select"),
  colorModeSelect: $("color-mode-select"),
  armourLegend: $("armour-legend"),
  toggleCom: $("toggle-com"),
  toggleGrid: $("toggle-grid"),
  btnResetCamera: $("btn-reset-camera"),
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

const state = {
  blueprintFiles: [],
  activeScene: null,
  lastLoadPath: null,
  lastUploadFile: null,
  hiddenConstructs: new Set(),
  renderMode: dom.renderModeSelect?.value === "box" ? "box" : "mesh",
  colorMode: dom.colorModeSelect?.value || "paint",
  sceneLoadSeq: 0,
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

function refreshVisibilityAndMetrics() {
  const sliceState = slicer.getState();
  viewport.setSliceCameraMode(sliceState);
  const { visibleCount, totalCount } = viewport.applyVisibility(
    state.hiddenConstructs,
    slicer.getPredicate()
  );
  ui.setStatusMetrics(visibleCount, totalCount, viewport.getCameraMode(), sliceState);
}

function handleSliceChange() {
  refreshVisibilityAndMetrics();
}

async function handleSelectBlock(constructIndex, blockIndex) {
  state.detailLoadSeq += 1;
  const seq = state.detailLoadSeq;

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

async function loadMeshesForScene(sceneData, meshGuids, activeSeq) {
  const totalBlocks = sceneData.summary?.total_blocks?.toLocaleString() ?? "0";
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
        `Loaded "${sceneData.name}" (${totalBlocks} blocks, ${resolvedCount}/${requestedCount} meshes; ${missingCount} box fallback)`,
        "ok"
      );
    } else {
      ui.setStatus(
        `Loaded "${sceneData.name}" (${totalBlocks} blocks, ${resolvedCount}/${requestedCount} meshes)`,
        "ok"
      );
    }
  } catch (err) {
    if (activeSeq !== state.activeSceneSeq) return;
    ui.setStatus(
      `Loaded "${sceneData.name}" (${totalBlocks} blocks) · Mesh fetch unavailable (showing box view): ${err?.message || err}`,
      "warn"
    );
  }
}

function applyLoadedScene(sceneData) {
  state.activeSceneSeq += 1;
  const activeSeq = state.activeSceneSeq;
  state.activeScene = sceneData;
  state.hiddenConstructs = new Set();
  state.detailLoadSeq += 1;

  ui.clearInspector();
  dom.inspectorPane?.classList.remove("inspector-open");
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

  viewport.loadScene(sceneData, {
    renderMode: state.renderMode,
    colorMode: state.colorMode,
    gridVisible: dom.toggleGrid ? dom.toggleGrid.checked : true,
    comVisible: dom.toggleCom ? dom.toggleCom.checked : false,
  });

  refreshVisibilityAndMetrics();

  const totalBlocks = sceneData.summary?.total_blocks?.toLocaleString() ?? "0";
  const rawPalette = Array.isArray(sceneData.instances?.mesh_palette)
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

  state.activeMeshGuids = meshGuids;
  if (meshGuids.length > 0) {
    ui.setStatus(
      `Loaded "${sceneData.name}" (${totalBlocks} blocks) · Loading ${meshGuids.length.toLocaleString()} meshes...`,
      "info"
    );
    loadMeshesForScene(sceneData, meshGuids, activeSeq);
  } else {
    ui.setStatus(`Loaded "${sceneData.name}" (${totalBlocks} blocks)`, "ok");
  }
}

function handleToggleConstruct(constructIndex, visible) {
  if (visible) {
    state.hiddenConstructs.delete(constructIndex);
  } else {
    state.hiddenConstructs.add(constructIndex);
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
    if (seq !== state.sceneLoadSeq) return;
    state.lastLoadPath = null;
    state.lastUploadFile = file;
    applyLoadedScene(sceneData);
  } catch (err) {
    if (seq !== state.sceneLoadSeq) return;
    ui.setStatus(`Upload failed for "${file.name}": ${err?.message || err}`, "error");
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
    ui.renderCatalogStatus(status, "ready");
    if (state.lastLoadPath) {
      const name = state.activeScene?.name || "active blueprint";
      await handleSelectBlueprintFile({ path: state.lastLoadPath, name });
    } else if (state.lastUploadFile) {
      await handleUploadFile(state.lastUploadFile);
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
  dom.btnRebuildCatalog?.addEventListener("click", handleRebuildCatalog);

  dom.renderModeSelect?.addEventListener("change", () => {
    state.renderMode = dom.renderModeSelect.value === "box" ? "box" : "mesh";
    viewport.setRenderMode(state.renderMode);
    refreshVisibilityAndMetrics();
    if (
      state.renderMode === "mesh" &&
      !viewport.hasMeshGroup() &&
      state.activeScene &&
      state.activeMeshGuids.length > 0
    ) {
      loadMeshesForScene(
        state.activeScene,
        state.activeMeshGuids,
        state.activeSceneSeq
      );
    }
  });

  dom.colorModeSelect?.addEventListener("change", () => {
    state.colorMode = dom.colorModeSelect.value;
    viewport.setColorMode(state.colorMode);
    ui.setArmourLegendVisible(state.colorMode === "armour");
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
  ui.setArmourLegendVisible(state.colorMode === "armour");
  ui.setActiveBlueprintName(null);
  ui.clearInspector();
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
  } else {
    ui.renderBlueprintList([], "", null, handleSelectBlueprintFile);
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
