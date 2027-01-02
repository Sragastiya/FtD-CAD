import "./styles.css";
import {
  applyEditorOp,
  auditSymmetryWorkspace,
  clearMeshCache,
  createPrefab,
  deletePrefab,
  diffEditorWorkspace,
  fetchMeshBatch,
  getBlockDetail,
  getCatalogPalette,
  getCatalogStatus,
  getDiffBlockDetail,
  getEditorExportUrl,
  getEditorWorkspace,
  getLintBlockDetail,
  getPrefabDownloadUrl,
  inspectPrefab,
  lintEditorWorkspace,
  listBlueprints,
  listPrefabs,
  loadBlueprintByPath,
  loadBlueprintByPrefabId,
  openEditorWorkspace,
  optimizeBeamsWorkspace,
  placePrefab,
  rebuildCatalog,
  redoEditorWorkspace,
  runBlueprintDiff,
  runBlueprintLint,
  saveEditorCopy,
  syncSymmetryWorkspace,
  undoEditorWorkspace,
  uploadBlueprintFile,
  uploadPrefab,
} from "./api.js";
import { DEFAULT_CUTAWAY_STATE, normalizeCutawayConfig } from "./cutaway.js";
import {
  ACTION_META_BY_ID,
  ControlSchemeManager,
  isEditableTarget,
  isModifierCode,
} from "./controls.js";
import { clearThumbnailCache } from "./block_thumbnails.js";
import { HOTBAR_SLOT_COUNT, HotbarManager } from "./hotbar.js";
import { LIGHTING_LIMITS, LightingManager } from "./lighting.js";
import { BuildModeManager } from "./build_mode.js";
import { normalizeBox } from "./selection_box.js";
import {
  BlueprintSessionManager,
  buildBlueprintLintCacheKey,
  buildManualDiffCacheKey,
  buildSourceKeyFromScene,
  buildWorkspaceDiffCacheKey,
  buildWorkspaceLintCacheKey,
} from "./session.js";
import { Slicer, computeCutawayAxisRange } from "./slicer.js";
import { UIController, normalizePrefabCatalogResponse } from "./ui.js";
import { Viewport, rotateBlr90 } from "./viewport.js";

function $(id) {
  return document.getElementById(id);
}

const dom = {
  appModeInspect: $("app-mode-inspect"),
  appModeDiff: $("app-mode-diff"),
  appModeLint: $("app-mode-lint"),
  appModeEdit: $("app-mode-edit"),
  editTabDirtyDot: $("edit-tab-dirty-dot"),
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
  btnLighting: $("btn-lighting"),
  lightingActiveDot: $("lighting-active-dot"),
  lightingPopover: $("lighting-popover"),
  btnLightingClose: $("btn-lighting-close"),
  lightingSceneBrightness: $("lighting-scene-brightness"),
  lightingSceneBrightnessNum: $("lighting-scene-brightness-num"),
  lightingBackdropDark: $("lighting-backdrop-dark"),
  lightingBackdropSlate: $("lighting-backdrop-slate"),
  lightingBackdropBright: $("lighting-backdrop-bright"),
  toggleMovableLamp: $("toggle-movable-lamp"),
  lightingLampShortcutKbd: $("lighting-lamp-shortcut-kbd"),
  lightingLampControls: $("lighting-lamp-controls"),
  lightingModePoint: $("lighting-mode-point"),
  lightingModeSun: $("lighting-mode-sun"),
  lightingModeHeadlamp: $("lighting-mode-headlamp"),
  lightingLampIntensity: $("lighting-lamp-intensity"),
  lightingLampIntensityNum: $("lighting-lamp-intensity-num"),
  lightingLampRangeRow: $("lighting-lamp-range-row"),
  lightingLampRange: $("lighting-lamp-range"),
  lightingLampRangeNum: $("lighting-lamp-range-num"),
  lightingSwatchNeutral: $("lighting-swatch-neutral"),
  lightingSwatchWarm: $("lighting-swatch-warm"),
  lightingSwatchCool: $("lighting-swatch-cool"),
  lightingSwatchAmber: $("lighting-swatch-amber"),
  lightingLampColor: $("lighting-lamp-color"),
  toggleLampGizmo: $("toggle-lamp-gizmo"),
  btnLampToCamera: $("btn-lamp-to-camera"),
  btnLampToSelection: $("btn-lamp-to-selection"),
  btnLampResetPos: $("btn-lamp-reset-pos"),
  lightingLampHint: $("lighting-lamp-hint"),
  btnLightingReset: $("btn-lighting-reset"),
  btnFtdBuildLock: $("btn-ftd-build-lock"),
  viewportCrosshair: $("viewport-crosshair"),
  buildLockBanner: $("build-lock-banner"),
  buildLockModeLabel: $("build-lock-mode-label"),
  buildLockCursorLabel: $("build-lock-cursor-label"),
  buildLockHintLabel: $("build-lock-hint-label"),
  btnMobileBoxActions: $("btn-mobile-box-actions"),
  selectionBoxPanel: $("selection-box-panel"),
  selBoxDims: $("sel-box-dims"),
  selBoxSummary: $("sel-box-summary"),
  selBoxMinX: $("sel-box-min-x"),
  selBoxMinY: $("sel-box-min-y"),
  selBoxMinZ: $("sel-box-min-z"),
  selBoxMaxX: $("sel-box-max-x"),
  selBoxMaxY: $("sel-box-max-y"),
  selBoxMaxZ: $("sel-box-max-z"),
  btnSelBoxFill: $("btn-sel-box-fill"),
  btnSelBoxHollow: $("btn-sel-box-hollow"),
  btnSelBoxDelete: $("btn-sel-box-delete"),
  btnSelBoxPaint: $("btn-sel-box-paint"),
  btnSelBoxSavePrefab: $("btn-sel-box-save-prefab"),
  btnSelBoxOptimize: $("btn-sel-box-optimize"),
  btnSelBoxDiscard: $("btn-sel-box-discard"),
  btnFpsLook: $("btn-fps-look"),
  btnControls: $("btn-controls"),
  btnResetCamera: $("btn-reset-camera"),
  controlsHud: $("controls-hud"),
  controlsHudItems: $("controls-hud-items"),
  btnControlsHudToggle: $("btn-controls-hud-toggle"),
  controlsModal: $("controls-modal"),
  controlsModalBackdrop: $("controls-modal-backdrop"),
  btnControlsClose: $("btn-controls-close"),
  controlsPresetSelect: $("controls-preset-select"),
  controlsPresetDesc: $("controls-preset-desc"),
  controlsModalStatus: $("controls-modal-status"),
  btnControlsReset: $("btn-controls-reset"),
  btnControlsExport: $("btn-controls-export"),
  btnControlsImport: $("btn-controls-import"),
  controlsImportFile: $("controls-import-file"),
  controlsSettingsGrid: $("controls-settings-grid"),
  controlsBindingsList: $("controls-bindings-list"),
  diffPanel: $("diff-panel"),
  diffSessionBanner: $("diff-session-banner"),
  diffSessionTitle: $("diff-session-title"),
  diffSessionSub: $("diff-session-sub"),
  btnDiffToggleMode: $("btn-diff-toggle-mode"),
  diffManualControls: $("diff-manual-controls"),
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
  lintSessionBanner: $("lint-session-banner"),
  lintSessionTitle: $("lint-session-title"),
  lintSessionSub: $("lint-session-sub"),
  btnLintUseActive: $("btn-lint-use-active"),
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
  editPanel: $("edit-panel"),
  editSourceSelect: $("edit-source-select"),
  btnEditOpen: $("btn-edit-open"),
  btnEditBlank: $("btn-edit-blank"),
  editConstructSelect: $("edit-construct-select"),
  btnExportSubobject: $("btn-export-subobject"),
  btnOpenPrefabLibrary: $("btn-open-prefab-library"),
  btnInspectPrefabLibrary: $("btn-inspect-prefab-library"),
  editStatusPill: $("edit-status-pill"),
  btnEditUndo: $("btn-edit-undo"),
  btnEditRedo: $("btn-edit-redo"),
  editToolSelect: $("edit-tool-select"),
  prefabStampControls: $("prefab-stamp-controls"),
  stampPrefabName: $("stamp-prefab-name"),
  stampYawSelect: $("stamp-yaw-select"),
  btnStampYawCcw: $("btn-stamp-yaw-ccw"),
  btnStampYawCw: $("btn-stamp-yaw-cw"),
  stampMirrorX: $("stamp-mirror-x"),
  stampModeSelect: $("stamp-mode-select"),
  stampCollisionSelect: $("stamp-collision-select"),
  btnStampChangePrefab: $("btn-stamp-change-prefab"),
  btnStampExit: $("btn-stamp-exit"),
  editOverwrite: $("edit-overwrite"),
  editRotationLabel: $("edit-rotation-label"),
  btnRotYawCcw: $("btn-rot-yaw-ccw"),
  btnRotYawCw: $("btn-rot-yaw-cw"),
  btnRotPitch: $("btn-rot-pitch"),
  btnRotRoll: $("btn-rot-roll"),
  editColorSelect: $("edit-color-select"),
  btnOpenBlockPicker: $("btn-open-block-picker"),
  editActiveBlockCard: $("edit-active-block-card"),
  editQuickPalette: $("edit-quick-palette"),
  editBlockSearch: $("edit-block-search"),
  editBlockCategory: $("edit-block-category"),
  editBlockList: $("edit-block-list"),
  cadHotbar: $("cad-hotbar"),
  cadHotbarSlots: $("cad-hotbar-slots"),
  btnHotbarOpenPicker: $("btn-hotbar-open-picker"),
  hotbarPickerKey: $("hotbar-picker-key"),
  blockPickerModal: $("block-picker-modal"),
  blockPickerBackdrop: $("block-picker-backdrop"),
  btnBlockPickerClose: $("btn-block-picker-close"),
  blockPickerSearch: $("block-picker-search"),
  blockPickerCount: $("block-picker-count"),
  blockPickerMaterials: $("block-picker-materials"),
  blockPickerCategories: $("block-picker-categories"),
  blockPickerGrid: $("block-picker-grid"),
  blockPickerMoreWrap: $("block-picker-more-wrap"),
  btnBlockPickerMore: $("btn-block-picker-more"),
  blockPickerPreview: $("block-picker-preview"),
  blockPickerHotbarHint: $("block-picker-hotbar-hint"),
  blockPickerHotbar: $("block-picker-hotbar"),
  btnBlockPickerUse: $("btn-block-picker-use"),
  editMirrorEnabled: $("edit-mirror-enabled"),
  editMirrorAxis: $("edit-mirror-axis"),
  editMirrorPlane: $("edit-mirror-plane"),
  editRegionBoxLabel: $("edit-region-box-label"),
  btnEditRegionClear: $("btn-edit-region-clear"),
  editRegionDx: $("edit-region-dx"),
  editRegionDy: $("edit-region-dy"),
  editRegionDz: $("edit-region-dz"),
  editRegionIncludeDecos: $("edit-region-include-decos"),
  btnEditMoveRegion: $("btn-edit-move-region"),
  btnEditCopyRegion: $("btn-edit-copy-region"),
  editRegionFeedback: $("edit-region-feedback"),
  editRefitFrom: $("edit-refit-from"),
  editRefitTo: $("edit-refit-to"),
  editRefitUseBox: $("edit-refit-use-box"),
  btnEditRefit: $("btn-edit-refit"),
  optBeamsSection: $("opt-beams-section"),
  optBeamsPreservePaint: $("opt-beams-preserve-paint"),
  optBeamsUseBox: $("opt-beams-use-box"),
  optBeamsUseBoxLabel: $("opt-beams-use-box-label"),
  btnOptBeamsPreview: $("btn-opt-beams-preview"),
  btnOptBeamsApply: $("btn-opt-beams-apply"),
  optBeamsSummary: $("opt-beams-summary"),
  symAuditSection: $("sym-audit-section"),
  symPlaneX: $("sym-plane-x"),
  btnSymAutoPlane: $("btn-sym-auto-plane"),
  symSourceSide: $("sym-source-side"),
  symCheckColor: $("sym-check-color"),
  symUseBox: $("sym-use-box"),
  btnSymAudit: $("btn-sym-audit"),
  btnSymSync: $("btn-sym-sync"),
  btnSymClearOverlay: $("btn-sym-clear-overlay"),
  symAuditSummary: $("sym-audit-summary"),
  symFindingsList: $("sym-findings-list"),
  btnEditPreviewDiff: $("btn-edit-preview-diff"),
  btnEditPreviewLint: $("btn-edit-preview-lint"),
  editExportFilename: $("edit-export-filename"),
  btnEditDownload: $("btn-edit-download"),
  btnEditSaveCopy: $("btn-edit-save-copy"),
  inspectSessionBanner: $("inspect-session-banner"),
  inspectSessionTitle: $("inspect-session-title"),
  inspectSessionSub: $("inspect-session-sub"),
  btnInspectBackEdit: $("btn-inspect-back-edit"),
  btnInspectLiveDiff: $("btn-inspect-live-diff"),
  sessionConfirmModal: $("session-confirm-modal"),
  sessionConfirmBackdrop: $("session-confirm-backdrop"),
  sessionConfirmTitle: $("session-confirm-title"),
  sessionConfirmMessage: $("session-confirm-message"),
  btnSessionConfirmCancel: $("btn-session-confirm-cancel"),
  btnSessionConfirmDiscard: $("btn-session-confirm-discard"),
  prefabLibraryModal: $("prefab-library-modal"),
  prefabLibraryBackdrop: $("prefab-library-backdrop"),
  btnPrefabLibraryClose: $("btn-prefab-library-close"),
  prefabLibrarySearch: $("prefab-library-search"),
  btnPrefabUpload: $("btn-prefab-upload"),
  prefabUploadInput: $("prefab-upload-input"),
  prefabLibraryCount: $("prefab-library-count"),
  prefabLibraryTabs: $("prefab-library-tabs"),
  prefabLibraryStatus: $("prefab-library-status"),
  prefabLibraryList: $("prefab-library-list"),
  prefabSaveModal: $("prefab-save-modal"),
  prefabSaveBackdrop: $("prefab-save-backdrop"),
  prefabSaveKicker: $("prefab-save-kicker"),
  prefabSaveTitle: $("prefab-save-title"),
  btnPrefabSaveClose: $("btn-prefab-save-close"),
  prefabSaveContext: $("prefab-save-context"),
  prefabSaveName: $("prefab-save-name"),
  prefabSaveTarget: $("prefab-save-target"),
  prefabSaveColorMode: $("prefab-save-color-mode"),
  prefabSaveChildrenRow: $("prefab-save-children-row"),
  prefabSaveIncludeChildren: $("prefab-save-include-children"),
  prefabSaveFeedback: $("prefab-save-feedback"),
  btnPrefabSaveCancel: $("btn-prefab-save-cancel"),
  btnPrefabSaveConfirm: $("btn-prefab-save-confirm"),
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
  cutawayRow: document.querySelector(".cutaway-row"),
  cutawayEnabled: $("cutaway-enabled"),
  cutawayAxisSelect: $("cutaway-axis-select"),
  btnCutawayFlip: $("btn-cutaway-flip"),
  cutawaySlider: $("cutaway-slider"),
  cutawayValueInput: $("cutaway-value-input"),
  btnCutawayReset: $("btn-cutaway-reset"),
  inspectorEmpty: $("inspector-empty"),
  inspectorContent: $("inspector-content"),
  sidebarLeft: document.querySelector(".sidebar-left"),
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
  appMode: "inspect", // "inspect" | "diff" | "lint" | "edit"
  blueprintFiles: [],
  uploadedBlueprints: [], // [{ blueprint_id, name }]
  activeScene: null,
  activeDiff: null,
  activeLint: null,
  activeWorkspace: null,
  lastLoadPath: null,
  lastUploadFile: null,
  hiddenConstructs: new Set(),
  hiddenDiffConstructs: new Set(),
  hiddenLintConstructs: new Set(),
  hiddenEditConstructs: new Set(),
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
  activeDiffSource: { kind: "blueprint", workspaceId: null },
  lintTargetKey: "",
  lintTargetTouched: false,
  activeLintSource: { kind: "blueprint", workspaceId: null },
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
  editSourceKey: "",
  editSourceTouched: false,
  editActiveConstructIndex: 0,
  editTool: dom.editToolSelect?.value || "place",
  editOverwrite: Boolean(dom.editOverwrite?.checked),
  editRotationIndex: 0,
  editColorIndex: 0,
  editMirror: {
    enabled: Boolean(dom.editMirrorEnabled?.checked),
    axis: dom.editMirrorAxis?.value || "x",
    plane: Number.isFinite(Number(dom.editMirrorPlane?.value))
      ? Number(dom.editMirrorPlane?.value)
      : 0,
  },
  editBoxCornerA: null,
  editBoxCornerB: null,
  editPaletteLoadedEpoch: -1,
  editPaletteItems: [],
  editPaletteCategories: [],
  editPaletteMaterials: [],
  editRefitMaterials: [],
  editSelectedBlock: null,
  editPaletteSearchTimer: null,
  editPaletteSeq: 0,
  editOpSeq: 0,
  editOpInFlight: false,
  controlsModalOpen: false,
  capturingActionId: null,
  blockPickerOpen: false,
  blockPickerQuery: "",
  blockPickerCategory: "",
  blockPickerMaterial: "",
  blockPickerItems: [],
  blockPickerTotalMatched: 0,
  blockPickerOffset: 0,
  blockPickerLoading: false,
  blockPickerSeq: 0,
  blockPickerSearchTimer: null,
  blockPickerSelectedItem: null,
  blockPickerHoveredItem: null,
  blockPickerArmedSlot: null,
  sessionConfirmOpen: false,
  sessionConfirmResolve: null,
  lightingPopoverOpen: false,
  // D21: 3D Live Section Cutaway
  cutaway: { ...DEFAULT_CUTAWAY_STATE },
  cutawayBoundsMin: null,
  cutawayBoundsMax: null,
  cutawayRange: { min: -50, max: 50, center: 0 },
  // D20 Part 4: Prefab Library, Stamp Mode & Save Modal
  prefabLibraryOpen: false,
  prefabLibraryEntries: [],
  prefabLibraryDirty: true,
  prefabLibraryLoading: false,
  prefabLibraryTab: "all",
  prefabLibraryQuery: "",
  prefabLibrarySeq: 0,
  stampSelectSeq: 0,
  activeStampPrefab: null, // { entry, preview, summary }
  stampYaw: 0,
  stampMirrorX: false,
  stampMode: dom.stampModeSelect?.value || "auto",
  stampCollisionMode: dom.stampCollisionSelect?.value || "error",
  prefabSaveOpen: false,
  prefabSaveContext: null,
  prefabSaveBusy: false,
  // D21: Beam Consolidator
  beamOptPlan: null,
  beamOptBusy: false,
  beamOptSeq: 0,
  // D21: Symmetry Audit & Mirror Sync
  symAuditResult: null,
  symOverlayActive: false,
  symBusy: false,
  symSeq: 0,
};

const controlsManager = new ControlSchemeManager();
const hotbarManager = new HotbarManager();
const lightingManager = new LightingManager();
const buildModeManager = new BuildModeManager();
const session = new BlueprintSessionManager();
const ui = new UIController(dom);

const viewport = new Viewport(dom.viewportWrap, {
  controlsManager,
  onSelectBlock: handleSelectBlock,
  onEditClick: handleEditClick,
  onEditStroke: handleEditStroke,
  onCameraLookModeChange: handleCameraLookModeChange,
  onLightDragStatusChange: handleLightDragStatusChange,
  onPointerLockChange: handlePointerLockChange,
  onPointerLockError: handlePointerLockError,
  onKeyboardCursorChange: handleKeyboardCursorChange,
  onCursorOrbitDistanceChange: (dist) => buildModeManager.setCursorOrbitDistance(dist),
  onSelectionBoxChange: handleSelectionBoxChange,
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
  const inspectView = session.getInspectViewState();
  const hasScene =
    state.appMode === "diff"
      ? Boolean(state.activeDiff)
      : state.appMode === "lint"
        ? Boolean(state.activeLint)
        : state.appMode === "edit"
          ? Boolean(state.activeWorkspace?.scene)
          : Boolean(inspectView.scene || state.activeScene);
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
  syncViewportOverlayOffsets();
}

function syncViewportOverlayOffsets() {
  const pane = dom.lightingPopover?.parentElement;
  if (!pane) return;
  const isNarrow =
    typeof window !== "undefined" &&
    typeof window.innerWidth === "number" &&
    window.innerWidth <= 600;
  const activeTopLegends = [dom.armourLegend, dom.lintLegend];
  if (isNarrow) {
    activeTopLegends.push(dom.diffLegend);
  }
  let topLegendHeight = 0;
  for (const el of activeTopLegends) {
    if (el && !el.classList.contains("hidden")) {
      topLegendHeight = Math.max(topLegendHeight, el.offsetHeight || 0);
    }
  }
  const allTopLegends = [dom.armourLegend, dom.lintLegend, dom.diffLegend];
  let anyTopLegendHeight = 0;
  for (const el of allTopLegends) {
    if (el && !el.classList.contains("hidden")) {
      anyTopLegendHeight = Math.max(anyTopLegendHeight, el.offsetHeight || 0);
    }
  }
  const topPx = topLegendHeight > 0 ? Math.max(48, topLegendHeight + 20) : 12;
  const bannerNeedsOffset =
    anyTopLegendHeight > 0 && (isNarrow || (pane.clientWidth || 0) < 760);
  pane.style.setProperty("--lighting-popover-top", `${topPx}px`);
  pane.style.setProperty(
    "--build-banner-top",
    `${bannerNeedsOffset ? Math.max(48, anyTopLegendHeight + 18) : 12}px`
  );

  const dock = pane.querySelector(".viewport-bottom-dock");
  if (dock) {
    const dockH = Math.ceil(dock.getBoundingClientRect().height || 0);
    if (dockH > 0) {
      pane.style.setProperty("--viewport-dock-height", `${dockH}px`);
    }
  }
}

function setLightingPopoverOpen(open) {
  const next = Boolean(open);
  state.lightingPopoverOpen = next;
  if (dom.lightingPopover) {
    dom.lightingPopover.classList.toggle("hidden", !next);
  }
  if (dom.btnLighting) {
    dom.btnLighting.setAttribute("aria-expanded", next ? "true" : "false");
  }
  if (next) {
    syncViewportOverlayOffsets();
  }
}

function syncLightingUi() {
  const lState = lightingManager.getState();
  const lamp = lState.lamp;
  const isOrtho = viewport.getCameraMode() === "ortho2d";
  const isHeadlamp = lamp.mode === "headlamp";
  const isSun = lamp.mode === "sun";
  const shortcutLabel = controlsManager.formatAction("view.toggle_movable_lamp", {
    compact: true,
  });

  if (dom.btnLighting) {
    dom.btnLighting.classList.toggle("active", lamp.enabled);
    dom.btnLighting.title = `Viewport lighting & movable lamp (${shortcutLabel})`;
  }
  if (dom.lightingActiveDot) {
    dom.lightingActiveDot.classList.toggle("hidden", !lamp.enabled);
  }
  if (dom.lightingLampShortcutKbd) {
    dom.lightingLampShortcutKbd.textContent = shortcutLabel;
  }

  if (dom.lightingSceneBrightness) {
    dom.lightingSceneBrightness.value = String(lState.sceneBrightness);
  }
  if (
    dom.lightingSceneBrightnessNum &&
    document.activeElement !== dom.lightingSceneBrightnessNum
  ) {
    dom.lightingSceneBrightnessNum.value = lState.sceneBrightness.toFixed(2);
  }

  const backdropBtns = [
    dom.lightingBackdropDark,
    dom.lightingBackdropSlate,
    dom.lightingBackdropBright,
  ];
  for (const btn of backdropBtns) {
    if (!btn) continue;
    const active = btn.dataset.backdrop === lState.backdrop;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", active ? "true" : "false");
  }

  if (dom.toggleMovableLamp) {
    dom.toggleMovableLamp.checked = lamp.enabled;
  }
  if (dom.lightingLampControls) {
    dom.lightingLampControls.classList.toggle("is-disabled", !lamp.enabled);
    dom.lightingLampControls.inert = !lamp.enabled;
  }

  const modeBtns = [
    dom.lightingModePoint,
    dom.lightingModeSun,
    dom.lightingModeHeadlamp,
  ];
  for (const btn of modeBtns) {
    if (!btn) continue;
    const active = btn.dataset.lampMode === lamp.mode;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", active ? "true" : "false");
  }

  if (dom.lightingLampIntensity) {
    dom.lightingLampIntensity.value = String(lamp.intensity);
  }
  if (
    dom.lightingLampIntensityNum &&
    document.activeElement !== dom.lightingLampIntensityNum
  ) {
    dom.lightingLampIntensityNum.value = lamp.intensity.toFixed(2);
  }

  if (dom.lightingLampRangeRow) {
    dom.lightingLampRangeRow.classList.toggle("hidden", isSun);
  }
  if (dom.lightingLampRange) {
    dom.lightingLampRange.value = String(lamp.range);
  }
  if (
    dom.lightingLampRangeNum &&
    document.activeElement !== dom.lightingLampRangeNum
  ) {
    dom.lightingLampRangeNum.value = String(lamp.range);
  }

  if (dom.lightingLampColor) {
    dom.lightingLampColor.value = lamp.color;
  }
  const swatchBtns = [
    dom.lightingSwatchNeutral,
    dom.lightingSwatchWarm,
    dom.lightingSwatchCool,
    dom.lightingSwatchAmber,
  ];
  for (const btn of swatchBtns) {
    if (!btn) continue;
    btn.classList.toggle(
      "active",
      String(btn.dataset.lampColor || "").toLowerCase() === lamp.color
    );
  }

  if (dom.toggleLampGizmo) {
    dom.toggleLampGizmo.checked = lamp.showGizmo;
    dom.toggleLampGizmo.disabled = !lamp.enabled || isHeadlamp || isOrtho;
  }

  const disablePosBtns = !lamp.enabled || isHeadlamp;
  if (dom.btnLampToCamera) dom.btnLampToCamera.disabled = disablePosBtns;
  if (dom.btnLampToSelection) dom.btnLampToSelection.disabled = disablePosBtns;
  if (dom.btnLampResetPos) dom.btnLampResetPos.disabled = disablePosBtns;

  if (dom.lightingLampHint) {
    if (!lamp.enabled) {
      dom.lightingLampHint.textContent =
        "Movable lamp is off. Toggle on to spawn a movable light.";
    } else if (isHeadlamp) {
      dom.lightingLampHint.textContent =
        "Headlamp follows the active camera automatically.";
    } else if (isOrtho) {
      dom.lightingLampHint.textContent =
        "3D gizmo is hidden in 2D Ortho Slice (light stays active).";
    } else if (!lamp.showGizmo) {
      dom.lightingLampHint.textContent =
        "3D gizmo hidden so CAD clicks pass straight through.";
    } else {
      dom.lightingLampHint.textContent =
        "Drag 3D arrows or bulb directly (press X/Y/Z while dragging bulb to lock axis).";
    }
  }
}

function syncBuildLockUi() {
  const bState = buildModeManager.getState();
  const isEdit = state.appMode === "edit";
  const isOrtho = viewport.getCameraMode() === "ortho2d";
  const locked = bState.pointerLocked;
  const active = bState.buildLockActive;
  const mode = bState.targetingMode;
  const f3Key = controlsManager.formatAction("edit.toggle_build_targeting", {
    compact: true,
  });
  const pickKey = controlsManager.formatAction("edit.locked_eyedropper", {
    compact: true,
  });

  if (dom.btnFtdBuildLock) {
    dom.btnFtdBuildLock.classList.toggle("hidden", !isEdit);
    dom.btnFtdBuildLock.disabled = !isEdit || isOrtho;
    dom.btnFtdBuildLock.classList.toggle("active", active);
    dom.btnFtdBuildLock.classList.toggle("is-locked", locked);
    dom.btnFtdBuildLock.setAttribute("aria-pressed", active ? "true" : "false");
    dom.btnFtdBuildLock.textContent = locked
      ? `Locked · ${mode === "keyboard" ? "KB" : "Mouse"}`
      : active
        ? `Build Lock (${mode === "keyboard" ? "KB" : "Mouse"})`
        : "Build Lock";
    dom.btnFtdBuildLock.title = locked
      ? `Pointer locked (${mode === "keyboard" ? "Keyboard 3D Cursor" : "Mouse Crosshair"}). MMB unlocks · ${f3Key} switches mode.`
      : `Enter FtD Pointer-Locked Build Mode (LMB place, RMB delete, ${pickKey} pick, ${f3Key} Mouse/Keyboard, MMB unlock/re-lock).`;
  }

  if (dom.viewportCrosshair) {
    dom.viewportCrosshair.classList.toggle(
      "hidden",
      !(isEdit && locked && mode === "mouse")
    );
  }

  if (dom.buildLockBanner) {
    dom.buildLockBanner.classList.toggle("hidden", !(isEdit && locked));
  }
  if (dom.buildLockModeLabel) {
    dom.buildLockModeLabel.textContent =
      mode === "keyboard" ? "Keyboard-Based (3D Cursor)" : "Mouse-Based (Crosshair)";
  }
  if (dom.buildLockCursorLabel) {
    const showCoords = mode === "keyboard";
    dom.buildLockCursorLabel.classList.toggle("hidden", !showCoords);
    if (showCoords) {
      const c = viewport.getKeyboardCursor();
      dom.buildLockCursorLabel.textContent = `(${c[0]}, ${c[1]}, ${c[2]})`;
    }
  }
  if (dom.buildLockHintLabel) {
    dom.buildLockHintLabel.textContent =
      mode === "keyboard"
        ? `WASD Move Cursor · LMB Place · RMB Delete · ${pickKey} Pick · ${f3Key} Mouse · MMB Unlock`
        : `LMB Place · RMB Delete · ${pickKey} Pick · ${f3Key} Keyboard · MMB Unlock`;
  }
}

function handlePointerLockChange({ locked, targetingMode }) {
  if (locked && state.lightingPopoverOpen) {
    setLightingPopoverOpen(false);
  }
  buildModeManager.setPointerLocked(locked);
  if (targetingMode === "mouse" || targetingMode === "keyboard") {
    buildModeManager.setTargetingMode(targetingMode);
  }
  syncBuildLockUi();
  syncSelectionBoxPanel();
  if (locked) {
    ui.setStatus(
      `FtD Build Lock active (${targetingMode === "keyboard" ? "Keyboard 3D Cursor" : "Mouse Crosshair"}). MMB or Esc unlocks.`,
      "info"
    );
  } else if (state.appMode === "edit" && buildModeManager.getState().buildLockActive) {
    ui.setStatus(
      "Cursor unlocked (click MMB on viewport to re-lock, or click Build Lock to exit).",
      "info"
    );
  }
}

function handlePointerLockError() {
  ui.setStatus(
    "Pointer lock was blocked by the browser (if you just pressed Esc, wait a moment and click again).",
    "error"
  );
}

function handleKeyboardCursorChange(cursor) {
  if (dom.buildLockCursorLabel && buildModeManager.getState().targetingMode === "keyboard") {
    dom.buildLockCursorLabel.textContent = `(${cursor[0]}, ${cursor[1]}, ${cursor[2]})`;
  }
}

function getActiveNormalizedSelectionBox() {
  if (
    state.appMode !== "edit" ||
    !Array.isArray(state.editBoxCornerA) ||
    !Array.isArray(state.editBoxCornerB)
  ) {
    return null;
  }
  return normalizeBox(state.editBoxCornerA, state.editBoxCornerB);
}

function syncSelectionBoxPanel() {
  const box = getActiveNormalizedSelectionBox();
  const visible = Boolean(box && state.activeWorkspace?.workspace_id);
  const pointerLocked = buildModeManager.getState().pointerLocked;
  if (dom.selectionBoxPanel) {
    dom.selectionBoxPanel.classList.toggle("hidden", !visible);
  }
  if (dom.btnMobileBoxActions) {
    dom.btnMobileBoxActions.classList.toggle("hidden", !visible || pointerLocked);
    if (visible) {
      dom.btnMobileBoxActions.textContent = `Box ${box.size[0]}×${box.size[1]}×${box.size[2]} · Actions`;
    }
  }
  if (!visible) {
    syncBoxDependentEditToggles();
    return;
  }
  syncBoxDependentEditToggles();

  if (dom.selBoxDims) {
    dom.selBoxDims.textContent = `${box.size[0]}×${box.size[1]}×${box.size[2]}`;
  }

  const blockCount = viewport.countBlocksInBox(
    state.editActiveConstructIndex,
    box.min,
    box.max
  );
  const constructs = state.activeWorkspace?.scene?.constructs || [];
  const activeConstruct = constructs.find(
    (c) => Number(c.construct_index) === Number(state.editActiveConstructIndex)
  );
  const cName = activeConstruct?.name || `Construct #${state.editActiveConstructIndex}`;
  if (dom.selBoxSummary) {
    dom.selBoxSummary.textContent = `${box.volume.toLocaleString()} voxel${box.volume === 1 ? "" : "s"} · ${blockCount.toLocaleString()} block${blockCount === 1 ? "" : "s"} inside · ${cName}`;
  }

  const coordPairs = [
    [dom.selBoxMinX, box.min[0]],
    [dom.selBoxMinY, box.min[1]],
    [dom.selBoxMinZ, box.min[2]],
    [dom.selBoxMaxX, box.max[0]],
    [dom.selBoxMaxY, box.max[1]],
    [dom.selBoxMaxZ, box.max[2]],
  ];
  for (const [el, val] of coordPairs) {
    if (el && document.activeElement !== el) {
      el.value = String(val);
    }
  }

  const hasBlock = Boolean(state.editSelectedBlock?.guid);
  if (dom.btnSelBoxFill) dom.btnSelBoxFill.disabled = !hasBlock;
  if (dom.btnSelBoxHollow) dom.btnSelBoxHollow.disabled = !hasBlock;
  if (dom.btnSelBoxDelete) dom.btnSelBoxDelete.disabled = blockCount === 0;
  if (dom.btnSelBoxPaint) dom.btnSelBoxPaint.disabled = blockCount === 0;
  if (dom.btnSelBoxSavePrefab) dom.btnSelBoxSavePrefab.disabled = blockCount === 0;
  if (dom.btnSelBoxOptimize) dom.btnSelBoxOptimize.disabled = blockCount === 0;

  if (dom.optBeamsUseBoxLabel) {
    dom.optBeamsUseBoxLabel.textContent = `Selection box only (${box.size[0]}×${box.size[1]}×${box.size[2]})`;
  }
}

function syncBoxDependentEditToggles() {
  const box = getActiveNormalizedSelectionBox();
  if (dom.optBeamsUseBox) {
    dom.optBeamsUseBox.disabled = !box;
    if (!box) {
      dom.optBeamsUseBox.checked = false;
    }
  }
  if (dom.optBeamsUseBoxLabel && !box) {
    dom.optBeamsUseBoxLabel.textContent = "Selection box only";
  }
  if (dom.symUseBox) {
    dom.symUseBox.disabled = !box;
    if (!box) {
      dom.symUseBox.checked = false;
    }
  }
}

function discardSelectionBox({ silent = false } = {}) {
  const hadBox = Boolean(state.editBoxCornerA || state.editBoxCornerB);
  state.editBoxCornerA = null;
  state.editBoxCornerB = null;
  ui.setEditRegionFeedback("");
  syncEditChrome(false);
  syncViewportEditConfig();
  syncSelectionBoxPanel();
  if (dom.inspectorContent?.classList.contains("hidden")) {
    dom.inspectorPane?.classList.remove("inspector-open");
  }
  if (hadBox && !silent) {
    ui.setStatus("Discarded selection box.", "info");
  }
  return hadBox;
}

function handleSelectionBoxChange({ cornerA, cornerB, source, finalized }) {
  state.editBoxCornerA = Array.isArray(cornerA) ? cornerA.slice(0, 3) : null;
  state.editBoxCornerB = Array.isArray(cornerB) ? cornerB.slice(0, 3) : null;
  syncEditChrome(false);
  syncSelectionBoxPanel();
  if (finalized && state.editBoxCornerA && state.editBoxCornerB) {
    const box = normalizeBox(state.editBoxCornerA, state.editBoxCornerB);
    if (box && source !== "cancel_revert") {
      ui.setStatus(
        `Selection box ${box.size[0]}×${box.size[1]}×${box.size[2]} (${box.min.join(", ")})..(${box.max.join(", ")}). Use right panel to Fill, Hollow, Delete, Paint, or Discard.`,
        "info"
      );
    }
  }
}

async function runSelectionBoxAction(kind) {
  if (state.appMode !== "edit") return;
  const ws = state.activeWorkspace;
  if (!ws?.workspace_id) {
    ui.setStatus("Open a blueprint copy or start a New Blank craft first.", "warn");
    return;
  }
  const box = getActiveNormalizedSelectionBox();
  if (!box) return;
  const mirror = getEditMirrorPayload();

  if (kind === "delete") {
    await executeEditorOp({
      type: "delete_region",
      construct_index: state.editActiveConstructIndex,
      min_pos: box.min,
      max_pos: box.max,
      mirror,
    });
    syncSelectionBoxPanel();
    return;
  }

  if (kind === "paint") {
    await executeEditorOp({
      type: "paint_region",
      construct_index: state.editActiveConstructIndex,
      min_pos: box.min,
      max_pos: box.max,
      color_index: state.editColorIndex,
      mirror,
    });
    syncSelectionBoxPanel();
    return;
  }

  if (kind === "fill" || kind === "hollow") {
    if (!state.editSelectedBlock?.guid) {
      ui.setStatus("Choose a block from the palette to fill the box.", "warn");
      return;
    }
    await executeEditorOp({
      type: "fill_box",
      construct_index: state.editActiveConstructIndex,
      min_pos: box.min,
      max_pos: box.max,
      guid: state.editSelectedBlock.guid,
      rotation_index: state.editRotationIndex,
      color_index: state.editColorIndex,
      overwrite: Boolean(state.editOverwrite),
      hollow: kind === "hollow",
      mirror,
    });
    syncSelectionBoxPanel();
  }
}

function handleLightDragStatusChange({ dragging, axisLock, source }) {
  if (!dragging) {
    return;
  }
  if (source === "bulb") {
    const axisText = axisLock ? `Axis lock: ${axisLock.toUpperCase()}` : "Free plane";
    ui.setStatus(
      `Moving lamp (${axisText} · press X/Y/Z to lock axis, Esc to cancel).`,
      "info"
    );
  }
}

function bindSliderAndNumberInput(rangeEl, numEl, { min, max, decimals, onCommit, getCurrent }) {
  if (rangeEl) {
    rangeEl.addEventListener("input", () => {
      onCommit(Number(rangeEl.value));
    });
  }
  if (numEl) {
    let preEditValue = getCurrent();
    let escapedEdit = false;
    numEl.addEventListener("focus", () => {
      preEditValue = getCurrent();
      escapedEdit = false;
      numEl.select();
    });
    numEl.addEventListener("input", () => {
      const raw = numEl.value.trim();
      if (!raw) return;
      const num = Number(raw);
      if (Number.isFinite(num) && num >= min && num <= max) {
        onCommit(num);
      }
    });
    const commitFormatted = () => {
      if (escapedEdit) {
        escapedEdit = false;
        return;
      }
      const raw = numEl.value.trim();
      const num = Number(raw);
      if (raw !== "" && Number.isFinite(num)) {
        onCommit(num);
      }
      const cur = getCurrent();
      numEl.value = decimals > 0 ? cur.toFixed(decimals) : String(cur);
    };
    numEl.addEventListener("change", commitFormatted);
    numEl.addEventListener("blur", commitFormatted);
    numEl.addEventListener("keydown", (event) => {
      if (event.code === "Enter") {
        event.preventDefault();
        commitFormatted();
        numEl.blur();
      } else if (event.code === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        escapedEdit = true;
        onCommit(preEditValue);
        const cur = getCurrent();
        numEl.value = decimals > 0 ? cur.toFixed(decimals) : String(cur);
        numEl.blur();
      }
    });
  }
}

function syncSessionChrome() {
  const inspectView = session.getInspectViewState();
  const dirty = session.hasDirtyWorkspace();
  const editCount = inspectView.editCount || 0;
  const activeName = session.getActiveCraftName();

  ui.setEditTabDirty(dirty, editCount);
  ui.renderInspectSessionBanner({
    visible: inspectView.isEdited,
    name: activeName,
    editCount,
    isBlank: session.sourceKind === "blank",
    canDiff: dirty,
  });
  ui.renderDiffSessionBanner({
    mode: session.diffMode,
    canReturnToLiveDiff: dirty,
    name: activeName,
    editCount,
  });
  ui.renderLintSessionBanner({
    visible: Boolean(session.getActiveCraftKey()),
    isEdited: dirty || session.sourceKind === "blank",
    isManualOverride: session.lintManualOverride,
    name: activeName,
    editCount,
  });
}

function closeSessionConfirmModal(confirmed = false) {
  const resolver = state.sessionConfirmResolve;
  state.sessionConfirmResolve = null;
  state.sessionConfirmOpen = false;
  dom.sessionConfirmModal?.classList.add("hidden");
  if (typeof resolver === "function") {
    resolver(Boolean(confirmed));
  }
}

function confirmDiscardDirtyIfNeeded(
  nextSourceKey,
  nextLabel = "another blueprint",
  { force = false } = {}
) {
  const needsConfirm = force
    ? session.hasDirtyWorkspace()
    : session.needsDirtySwitchConfirm(nextSourceKey);
  if (!needsConfirm) {
    return Promise.resolve(true);
  }
  if (state.sessionConfirmOpen) {
    closeSessionConfirmModal(false);
  }
  const currentName = session.getActiveCraftName() || "current craft";
  const editCount = session.getInspectViewState().editCount;
  const countText =
    editCount > 0
      ? `${editCount.toLocaleString()} unsaved CAD edit${editCount === 1 ? "" : "s"}`
      : "unsaved CAD edits";

  if (dom.sessionConfirmTitle) {
    dom.sessionConfirmTitle.textContent = "Discard unsaved edits?";
  }
  if (dom.sessionConfirmMessage) {
    dom.sessionConfirmMessage.textContent =
      `"${currentName}" has ${countText}. Switching to ${nextLabel} will discard your active CAD workspace. Export or save a copy first if you want to keep it.`;
  }
  if (dom.btnSessionConfirmDiscard) {
    dom.btnSessionConfirmDiscard.textContent = "Discard & Switch";
  }

  viewport.clearFlyKeys();
  viewport.cancelEditStroke();
  viewport.exitBuildPointerLock();
  state.sessionConfirmOpen = true;
  dom.sessionConfirmModal?.classList.remove("hidden");
  dom.btnSessionConfirmCancel?.focus();

  return new Promise((resolve) => {
    state.sessionConfirmResolve = resolve;
  });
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
  } else if (state.appMode === "edit") {
    if (heading) heading.textContent = "Ready to edit";
    if (desc) {
      desc.textContent =
        "Open a blueprint copy or start a New Blank craft in the left panel to begin editing.";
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
  const isEdit = state.appMode === "edit";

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
  if (dom.appModeEdit) {
    dom.appModeEdit.classList.toggle("active", isEdit);
    dom.appModeEdit.setAttribute("aria-selected", String(isEdit));
  }

  dom.diffPanel?.classList.toggle("hidden", !isDiff);
  dom.lintPanel?.classList.toggle("hidden", !isLint);
  dom.editPanel?.classList.toggle("hidden", !isEdit);
  if (!isEdit) {
    viewport.exitBuildPointerLock();
    buildModeManager.setBuildLockActive(false);
    viewport.applyBuildModeConfig({ buildLockActive: false });
    if (state.symOverlayActive) {
      clearSymmetryOverlayAndState();
    }
    if (state.prefabSaveOpen) {
      closePrefabSaveModal();
    }
  }
  syncBuildLockUi();
  syncSelectionBoxPanel();

  const inspectSections = document.querySelectorAll(".inspect-section");
  for (const sec of inspectSections) {
    if (dom.constructTree && sec.contains(dom.constructTree)) {
      sec.classList.remove("hidden");
    } else {
      sec.classList.toggle("hidden", !isInspect);
    }
  }

  if (!isEdit && state.blockPickerOpen) {
    closeBlockPickerModal();
  }
  syncColorModeControl();
  syncEmptyOverlayCopy();
  syncSessionChrome();
  refreshControlsUi();
  refreshHotbarAndActiveBlock();
}

function refreshControlsUi() {
  const lookMode = viewport.getCameraLookMode();
  ui.updateFpsLookButton(lookMode, controlsManager);
  ui.renderControlsHud(controlsManager, {
    appMode: state.appMode,
    cameraLookMode: lookMode,
    editTool: state.editTool,
  });
  if (dom.btnResetCamera) {
    const homeKey = controlsManager.formatAction("camera.frame_craft");
    dom.btnResetCamera.title =
      homeKey && homeKey !== "Unbound"
        ? `Reset / frame camera (${homeKey})`
        : "Reset / frame camera";
  }
  if (dom.btnControls) {
    const openKey = controlsManager.formatAction("ui.open_controls");
    dom.btnControls.title =
      openKey && openKey !== "Unbound"
        ? `Configure keyboard & mouse controls (${openKey})`
        : "Configure keyboard & mouse controls";
  }
  refreshHotbarAndActiveBlock();
  syncLightingUi();
  syncBuildLockUi();
  if (state.blockPickerOpen) {
    ui.updateBlockPickerHotbarBadges(hotbarManager, controlsManager);
    renderOpenBlockPickerFooter();
  }
}

function handleCameraLookModeChange(lookMode) {
  refreshControlsUi();
  ui.setStatusMetrics(
    viewport.visibleCount,
    viewport.totalCount,
    viewport.getCameraMode(),
    slicer.getState(),
    lookMode
  );
}

function setActiveEditTool(tool) {
  const validTools = new Set([
    "select",
    "place",
    "delete",
    "eyedropper",
    "box_select",
    "box_fill",
    "box_hollow",
    "box_delete",
    "paint",
    "stamp",
  ]);
  if (!validTools.has(tool)) return;
  const prevTool = state.editTool;
  state.editTool = tool;
  if (dom.editToolSelect) {
    dom.editToolSelect.value = tool;
  }
  const mutatingBoxTools = new Set(["box_fill", "box_hollow", "box_delete"]);
  const crossingBoxSelectAndMutate =
    (prevTool === "box_select" && mutatingBoxTools.has(tool)) ||
    (mutatingBoxTools.has(prevTool) && tool === "box_select");
  if (crossingBoxSelectAndMutate && state.editBoxCornerA && !state.editBoxCornerB) {
    state.editBoxCornerA = null;
    ui.setEditRegionFeedback("");
    syncEditChrome(false);
  }
  syncStampUi();
  syncViewportEditConfig();
  refreshControlsUi();
  if (tool === "stamp" && !state.activeStampPrefab && !state.prefabLibraryOpen) {
    openPrefabLibraryModal();
  }
}

function setEditMirrorState({ enabled = null, axis = null, plane = null } = {}) {
  if (enabled !== null) {
    state.editMirror.enabled = Boolean(enabled);
    if (dom.editMirrorEnabled) {
      dom.editMirrorEnabled.checked = state.editMirror.enabled;
    }
  }
  if (axis === "x" || axis === "y" || axis === "z") {
    state.editMirror.axis = axis;
    if (dom.editMirrorAxis) {
      dom.editMirrorAxis.value = axis;
    }
  }
  if (plane !== null && Number.isFinite(Number(plane))) {
    state.editMirror.plane = Number(plane);
    if (dom.editMirrorPlane) {
      dom.editMirrorPlane.value = String(state.editMirror.plane);
    }
  }
  syncViewportEditConfig();
}

function resetEditRotation() {
  if (state.editTool === "stamp") {
    state.stampYaw = 0;
    syncStampUi();
    syncViewportEditConfig();
    ui.setStatus("Stamp yaw reset to 0°.", "info");
    return;
  }
  state.editRotationIndex = 0;
  syncEditChrome(false);
  syncViewportEditConfig();
  ui.setStatus("Rotation reset to BLR 0.", "info");
}

function toggleRenderMode() {
  const next = state.renderMode === "box" ? "mesh" : "box";
  if (dom.renderModeSelect) {
    dom.renderModeSelect.value = next;
    dom.renderModeSelect.dispatchEvent(new Event("change"));
  } else {
    state.renderMode = next;
    viewport.setRenderMode(next);
  }
}

function renderOpenControlsModal() {
  if (!state.controlsModalOpen) return;
  ui.renderControlsModal(controlsManager, {
    capturingActionId: state.capturingActionId,
    onStartCapture: startBindingCapture,
    onUnbindAction: (actionId) => {
      cancelBindingCapture();
      controlsManager.setBinding(actionId, null);
      const label = ACTION_META_BY_ID.get(actionId)?.label || actionId;
      ui.setControlsModalStatus(`Unbound "${label}".`, "info");
      renderOpenControlsModal();
    },
    onSettingChange: (key, val) => {
      controlsManager.setSetting(key, val);
    },
  });
}

function openControlsModal() {
  if (state.blockPickerOpen) {
    closeBlockPickerModal();
  }
  state.controlsModalOpen = true;
  state.capturingActionId = null;
  viewport.clearFlyKeys();
  viewport.cancelEditStroke();
  viewport.exitBuildPointerLock();
  dom.controlsModal?.classList.remove("hidden");
  ui.setControlsModalStatus("", "info");
  renderOpenControlsModal();
  dom.btnControlsClose?.focus();
}

function closeControlsModal() {
  cancelBindingCapture();
  state.controlsModalOpen = false;
  dom.controlsModal?.classList.add("hidden");
}

let _suppressNextContextMenu = false;

function cancelBindingCapture() {
  if (!state.capturingActionId) return;
  state.capturingActionId = null;
  window.removeEventListener("keydown", _handleCaptureKeyDown, { capture: true });
  window.removeEventListener("mousedown", _handleCaptureMouseDown, { capture: true });
  renderOpenControlsModal();
}

function startBindingCapture(actionId) {
  if (!ACTION_META_BY_ID.has(actionId)) return;
  cancelBindingCapture();
  state.capturingActionId = actionId;
  const meta = ACTION_META_BY_ID.get(actionId);
  const isMouse =
    meta.inputType === "mouse_drag" || meta.inputType === "mouse_click";
  ui.setControlsModalStatus(
    isMouse
      ? `Capturing "${meta.label}": click LMB, MMB, or RMB (hold optional Shift/Alt/Ctrl). Esc cancels, Backspace unbinds.`
      : `Capturing "${meta.label}": press desired key${meta.inputType === "key" ? " (with optional modifiers)" : ""}. Esc cancels, Backspace unbinds.`,
    "info"
  );
  renderOpenControlsModal();
  window.addEventListener("keydown", _handleCaptureKeyDown, { capture: true });
  window.addEventListener("mousedown", _handleCaptureMouseDown, { capture: true });
}

function _handleCaptureKeyDown(event) {
  const actionId = state.capturingActionId;
  if (!actionId) return;
  const meta = ACTION_META_BY_ID.get(actionId);
  if (!meta) {
    cancelBindingCapture();
    return;
  }

  event.preventDefault();
  event.stopPropagation();

  if (event.code === "Escape") {
    cancelBindingCapture();
    ui.setControlsModalStatus("Rebind cancelled.", "info");
    return;
  }

  if (event.code === "Backspace") {
    cancelBindingCapture();
    controlsManager.setBinding(actionId, null);
    ui.setControlsModalStatus(`Unbound "${meta.label}".`, "info");
    renderOpenControlsModal();
    return;
  }

  if (meta.inputType === "mouse_drag" || meta.inputType === "mouse_click") {
    return;
  }

  if (meta.inputType === "key" && isModifierCode(event.code)) {
    return;
  }

  const binding =
    meta.inputType === "key_hold"
      ? {
          kind: "key",
          code: event.code,
          ctrl: false,
          shift: false,
          alt: false,
          meta: false,
        }
      : {
          kind: "key",
          code: event.code,
          ctrl: Boolean(event.ctrlKey),
          shift: Boolean(event.shiftKey),
          alt: Boolean(event.altKey),
          meta: Boolean(event.metaKey),
        };

  cancelBindingCapture();
  controlsManager.setBinding(actionId, binding);
  const conflicts = controlsManager.getConflicts().get(actionId);
  if (conflicts && conflicts.length > 0) {
    const names = conflicts
      .map((id) => ACTION_META_BY_ID.get(id)?.label || id)
      .join(", ");
    ui.setControlsModalStatus(
      `Bound "${meta.label}" to ${controlsManager.formatAction(actionId)} (conflict with ${names}).`,
      "warn"
    );
  } else {
    ui.setControlsModalStatus(
      `Bound "${meta.label}" to ${controlsManager.formatAction(actionId)}.`,
      "ok"
    );
  }
  renderOpenControlsModal();
}

function _handleCaptureMouseDown(event) {
  const actionId = state.capturingActionId;
  if (!actionId) return;
  const meta = ACTION_META_BY_ID.get(actionId);
  if (!meta) {
    cancelBindingCapture();
    return;
  }

  if (meta.inputType !== "mouse_drag" && meta.inputType !== "mouse_click") {
    return;
  }
  if (event.button < 0 || event.button > 2) {
    return;
  }

  event.preventDefault();
  event.stopPropagation();

  // Suppress the paired trailing click event so LMB capture cannot click buttons or backdrop underneath
  const suppressTrailingClick = (clickEv) => {
    clickEv.preventDefault();
    clickEv.stopPropagation();
  };
  window.addEventListener("click", suppressTrailingClick, {
    capture: true,
    once: true,
  });
  setTimeout(() => {
    window.removeEventListener("click", suppressTrailingClick, { capture: true });
  }, 1000);

  if (event.button === 2) {
    _suppressNextContextMenu = true;
    const clearCtxFlag = () => {
      setTimeout(() => {
        _suppressNextContextMenu = false;
      }, 60);
    };
    window.addEventListener("mouseup", clearCtxFlag, {
      capture: true,
      once: true,
    });
    setTimeout(() => {
      window.removeEventListener("mouseup", clearCtxFlag, { capture: true });
      _suppressNextContextMenu = false;
    }, 3000);
  }

  const binding = {
    kind: "mouse",
    gesture: meta.inputType === "mouse_drag" ? "drag" : "click",
    button: event.button,
    ctrl: Boolean(event.ctrlKey),
    shift: Boolean(event.shiftKey),
    alt: Boolean(event.altKey),
    meta: Boolean(event.metaKey),
  };

  cancelBindingCapture();
  controlsManager.setBinding(actionId, binding);
  const conflicts = controlsManager.getConflicts().get(actionId);
  if (conflicts && conflicts.length > 0) {
    const names = conflicts
      .map((id) => ACTION_META_BY_ID.get(id)?.label || id)
      .join(", ");
    ui.setControlsModalStatus(
      `Bound "${meta.label}" to ${controlsManager.formatAction(actionId)} (conflict with ${names}).`,
      "warn"
    );
  } else {
    ui.setControlsModalStatus(
      `Bound "${meta.label}" to ${controlsManager.formatAction(actionId)}.`,
      "ok"
    );
  }
  renderOpenControlsModal();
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
  if (session.sourceKind !== "blank" && session.sourceKey) {
    return session.sourceKey;
  }
  if (!state.activeScene) return null;
  return buildSourceKeyFromScene(state.activeScene, state.uploadedBlueprints);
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

function refreshEditSourceSelector(preferredKey = null) {
  const candidate =
    preferredKey !== null
      ? preferredKey
      : dom.editSourceSelect?.value || state.editSourceKey;
  state.editSourceKey = ui.populateEditSourceSelector(
    state.blueprintFiles,
    state.uploadedBlueprints,
    candidate
  );
}

function getEditMirrorPayload() {
  const axis =
    state.editMirror.axis === "y" || state.editMirror.axis === "z"
      ? state.editMirror.axis
      : "x";
  const rawPlane = Number(state.editMirror.plane);
  const plane = Number.isFinite(rawPlane) ? rawPlane : 0;
  return {
    enabled: Boolean(state.editMirror.enabled),
    axis,
    plane,
  };
}

function syncViewportEditConfig() {
  const active =
    state.appMode === "edit" && Boolean(state.activeWorkspace?.scene);
  viewport.setEditConfig({
    active,
    tool: state.editTool,
    activeConstructIndex: state.editActiveConstructIndex,
    constructs: state.activeWorkspace?.scene?.constructs || [],
    selectedBlock: state.editSelectedBlock,
    rotationIndex: state.editRotationIndex,
    overwrite: state.editOverwrite,
    mirror: getEditMirrorPayload(),
    boxCornerA: state.editBoxCornerA,
    boxCornerB: state.editBoxCornerB,
    activePrefab: state.activeStampPrefab?.preview || null,
    stampYaw: state.stampYaw,
    stampMirrorX: state.stampMirrorX,
  });
}

function syncExportSubobjectButton() {
  if (!dom.btnExportSubobject) return;
  const canExport =
    Boolean(state.activeWorkspace?.workspace_id) &&
    Number(state.editActiveConstructIndex) > 0;
  dom.btnExportSubobject.disabled = !canExport;
  dom.btnExportSubobject.title = canExport
    ? "Export the selected sub-construct as a reusable subobject"
    : "Select a sub-construct (construct index > 0) to export it as a subobject";
}

function syncStampUi() {
  const isStamp = state.editTool === "stamp";
  if (dom.prefabStampControls) {
    dom.prefabStampControls.classList.toggle("hidden", !isStamp);
  }
  if (dom.stampPrefabName) {
    const label =
      state.activeStampPrefab?.preview?.name ||
      state.activeStampPrefab?.entry?.name ||
      "None selected";
    dom.stampPrefabName.textContent = label;
    dom.stampPrefabName.title = label;
  }
  if (dom.stampYawSelect) {
    dom.stampYawSelect.value = String(state.stampYaw);
  }
  if (dom.stampMirrorX) {
    dom.stampMirrorX.checked = Boolean(state.stampMirrorX);
  }
  if (dom.stampModeSelect) {
    dom.stampModeSelect.value = state.stampMode;
  }
  if (dom.stampCollisionSelect) {
    dom.stampCollisionSelect.value = state.stampCollisionMode;
  }
}

function syncEditChrome(forceFilename = false) {
  ui.updateEditWorkspaceChrome(state.activeWorkspace, {
    rotationIndex: state.editRotationIndex,
    boxCornerA: state.editBoxCornerA,
    boxCornerB: state.editBoxCornerB,
    forceFilename,
  });
  syncExportSubobjectButton();
  syncStampUi();
  syncSelectionBoxPanel();
}

function refreshHotbarAndActiveBlock() {
  ui.renderActiveBlockCard(state.editSelectedBlock, controlsManager);
  ui.renderCadHotbar(hotbarManager, controlsManager, {
    visible: state.appMode === "edit",
    selectedBlockGuid: state.editSelectedBlock?.guid || null,
    onSelectSlot: (slotIndex) => activateHotbarSlot(slotIndex, { fromClick: true }),
    onClearSlot: handleHotbarSlotClear,
    onSwapSlots: handleHotbarSwapSlots,
    onDropBlockOnSlot: handleHotbarDropBlock,
  });
}

function syncQuickSidebarPalette({ rebuild = false } = {}) {
  if (!dom.editQuickPalette?.open) return;
  if (rebuild) {
    ui.renderEditBlockPalette(state.editPaletteItems, {
      selectedGuid: state.editSelectedBlock?.guid || null,
      onSelectItem: selectEditBlock,
    });
  } else {
    ui.updateEditBlockPaletteSelection(state.editSelectedBlock?.guid || null);
  }
}

function selectEditBlock(item, { syncHotbar = true } = {}) {
  if (!item?.guid) return;
  hotbarManager.registerItems([item]);
  state.editSelectedBlock = item;
  if (syncHotbar) {
    const existingSlot = hotbarManager.findSlotByGuid(item.guid);
    if (existingSlot >= 0) {
      hotbarManager.setActiveSlot(existingSlot);
    }
  }
  syncQuickSidebarPalette({ rebuild: false });
  refreshHotbarAndActiveBlock();
  syncViewportEditConfig();
  syncSelectionBoxPanel();
}

function activateHotbarSlot(slotIndex, { fromClick = false } = {}) {
  if (slotIndex < 0 || slotIndex >= HOTBAR_SLOT_COUNT) return;
  const item = hotbarManager.getSlotItem(slotIndex);
  const keyLabel = controlsManager.formatAction(`hotbar.slot_${slotIndex + 1}`);
  const keyBadge = keyLabel !== "Unbound" ? `[${keyLabel}]` : `#${slotIndex + 1}`;

  if (!item) {
    hotbarManager.setActiveSlot(slotIndex);
    refreshHotbarAndActiveBlock();
    if (fromClick) {
      openBlockPickerModal({ armedSlot: slotIndex });
    } else {
      const pickerKey = controlsManager.formatAction("edit.open_block_picker");
      ui.setStatus(
        `Hotbar slot ${slotIndex + 1} ${keyBadge} is empty. Press ${pickerKey} or click the slot to pin a block.`,
        "info"
      );
    }
    return;
  }

  hotbarManager.setActiveSlot(slotIndex);
  selectEditBlock(item, { syncHotbar: false });

  // Keep placement/box-fill tools active; switch out of delete/select/eyedropper/paint into place
  const blockUsingTools = new Set(["place", "box_fill", "box_hollow", "box_select"]);
  if (!blockUsingTools.has(state.editTool)) {
    setActiveEditTool("place");
  }

  const ex = Array.isArray(item.extents) && item.extents.length >= 3 ? item.extents : [1, 1, 1];
  const acText = Number(item.armour_class) > 0 ? `, AC ${Math.round(Number(item.armour_class))}` : "";
  ui.setStatus(
    `Hotbar ${keyBadge}: ${item.display_name || item.guid} (${Math.round(ex[0])}×${Math.round(ex[1])}×${Math.round(ex[2])}m${acText})`,
    "info"
  );
}

function handleHotbarSlotClear(slotIndex) {
  if (!hotbarManager.clearSlot(slotIndex)) return;
  refreshHotbarAndActiveBlock();
  syncLightingUi();
  syncBuildLockUi();
  if (state.blockPickerOpen) {
    ui.updateBlockPickerHotbarBadges(hotbarManager, controlsManager);
    renderOpenBlockPickerFooter();
  }
  ui.setStatus(`Cleared hotbar slot ${slotIndex + 1}.`, "info");
}

function handleHotbarSwapSlots(fromIndex, toIndex) {
  if (!hotbarManager.swapSlots(fromIndex, toIndex)) return;
  refreshHotbarAndActiveBlock();
  syncLightingUi();
  syncBuildLockUi();
  if (state.blockPickerOpen) {
    ui.updateBlockPickerHotbarBadges(hotbarManager, controlsManager);
    renderOpenBlockPickerFooter();
  }
}

function resolveBlockItemByGuid(guid) {
  if (!guid) return null;
  return (
    hotbarManager.getItemByGuid(guid) ||
    state.blockPickerItems.find((it) => it?.guid === guid) ||
    state.editPaletteItems.find((it) => it?.guid === guid) ||
    (state.editSelectedBlock?.guid === guid ? state.editSelectedBlock : null) ||
    null
  );
}

function pinBlockToHotbarSlot(slotIndex, item, { selectAfterPin = true } = {}) {
  if (!item?.guid || slotIndex < 0 || slotIndex >= HOTBAR_SLOT_COUNT) return;
  hotbarManager.setSlot(slotIndex, item);
  hotbarManager.setActiveSlot(slotIndex);
  if (selectAfterPin) {
    state.blockPickerSelectedItem = item;
    selectEditBlock(item, { syncHotbar: false });
  } else {
    refreshHotbarAndActiveBlock();
  }
  const keyLabel = controlsManager.formatAction(`hotbar.slot_${slotIndex + 1}`);
  ui.setStatus(
    `Pinned "${item.display_name || item.guid}" to hotbar slot ${slotIndex + 1}${keyLabel !== "Unbound" ? ` (${keyLabel})` : ""}.`,
    "ok"
  );
  if (state.blockPickerOpen) {
    ui.updateBlockPickerSelection(item.guid);
    ui.updateBlockPickerHotbarBadges(hotbarManager, controlsManager);
    renderOpenBlockPickerFooter();
  }
}

function handleHotbarDropBlock(slotIndex, guid) {
  const item = resolveBlockItemByGuid(guid);
  if (!item) return;
  state.blockPickerArmedSlot = null;
  pinBlockToHotbarSlot(slotIndex, item, { selectAfterPin: true });
}

async function hydrateHotbarSlots(seedCandidates = [], { allowSeeding = true } = {}) {
  const epoch = state.catalogEpoch;
  hotbarManager.registerItems(seedCandidates);

  if (allowSeeding && !hotbarManager.hasSavedState) {
    // Query core structural materials directly so Metal & Wood are always available
    // for starter seeding even when the initial sorted page only spans Alloy/Glass/HA.
    let starterPool = [...seedCandidates];
    try {
      const results = await Promise.allSettled([
        getCatalogPalette({ category: "Core_Structural", material: "Metal", limit: 60 }),
        getCatalogPalette({ category: "Core_Structural", material: "Alloy", limit: 40 }),
        getCatalogPalette({ category: "Core_Structural", material: "Heavy Armour", limit: 40 }),
        getCatalogPalette({ category: "Core_Structural", material: "Wood", limit: 40 }),
      ]);
      if (epoch !== state.catalogEpoch) return;
      const seen = new Set(starterPool.map((it) => it?.guid).filter(Boolean));
      for (const r of results) {
        if (r.status !== "fulfilled" || !Array.isArray(r.value?.items)) continue;
        for (const it of r.value.items) {
          if (it?.guid && !seen.has(it.guid)) {
            seen.add(it.guid);
            starterPool.push(it);
          }
        }
      }
    } catch {
      // Fallback to seedCandidates if targeted material queries fail
    }
    if (epoch !== state.catalogEpoch) return;
    hotbarManager.seedDefaultSlots(starterPool);
  }

  const missing = hotbarManager.getMissingGuids();
  if (missing.length > 0) {
    try {
      const res = await getCatalogPalette({ guids: missing });
      if (epoch !== state.catalogEpoch) return;
      if (Array.isArray(res?.items)) {
        hotbarManager.registerItems(res.items);
      }
    } catch {
      // Non-fatal; unresolved GUIDs simply render as empty until catalog is ready
    }
  }

  if (!state.editSelectedBlock) {
    const activeItem =
      hotbarManager.getSlotItem(hotbarManager.activeSlot) ||
      (() => {
        for (let i = 0; i < HOTBAR_SLOT_COUNT; i += 1) {
          const it = hotbarManager.getSlotItem(i);
          if (it) return it;
        }
        return null;
      })();
    if (activeItem) {
      state.editSelectedBlock = activeItem;
    }
  }

  refreshHotbarAndActiveBlock();
  syncViewportEditConfig();
  syncSelectionBoxPanel();
}

function renderOpenBlockPickerFooter() {
  if (!state.blockPickerOpen) return;
  const selected = state.blockPickerSelectedItem || state.editSelectedBlock;
  ui.renderBlockPickerFooter({
    previewItem: state.blockPickerHoveredItem || selected,
    selectedItem: selected,
    armedSlotIndex: state.blockPickerArmedSlot,
    hotbarManager,
    controlsManager,
    onAssignHotbarSlot: handlePickerHotbarSlotClick,
    onClearHotbarSlot: handleHotbarSlotClear,
    onSwapHotbarSlots: handleHotbarSwapSlots,
    onDropBlockOnSlot: handleHotbarDropBlock,
  });
}

function renderOpenBlockPickerModal({ appendItems = null } = {}) {
  if (!state.blockPickerOpen) return;
  const selected = state.blockPickerSelectedItem || state.editSelectedBlock;
  ui.renderBlockPickerModal({
    items: state.blockPickerItems,
    appendItems,
    totalMatched: state.blockPickerTotalMatched,
    categories: state.editPaletteCategories,
    materials: state.editPaletteMaterials,
    activeCategory: state.blockPickerCategory,
    activeMaterial: state.blockPickerMaterial,
    selectedItem: selected,
    hoveredItem: state.blockPickerHoveredItem,
    armedSlotIndex: state.blockPickerArmedSlot,
    hotbarManager,
    controlsManager,
    hasMore: state.blockPickerItems.length < state.blockPickerTotalMatched,
    loading: state.blockPickerLoading,
    onSelectCategory: (cat) => {
      state.blockPickerCategory = cat;
      loadBlockPickerItems({ reset: true });
    },
    onSelectMaterial: (mat) => {
      state.blockPickerMaterial = mat;
      loadBlockPickerItems({ reset: true });
    },
    onSelectTile: (item) => {
      state.blockPickerSelectedItem = item;
      state.blockPickerHoveredItem = null;
      if (state.blockPickerArmedSlot !== null && state.blockPickerArmedSlot >= 0) {
        const targetSlot = state.blockPickerArmedSlot;
        state.blockPickerArmedSlot = null;
        pinBlockToHotbarSlot(targetSlot, item, { selectAfterPin: true });
        return;
      }
      selectEditBlock(item);
      ui.updateBlockPickerSelection(item.guid);
      renderOpenBlockPickerFooter();
    },
    onConfirmTile: (item) => {
      state.blockPickerHoveredItem = null;
      if (state.blockPickerArmedSlot !== null && state.blockPickerArmedSlot >= 0) {
        const targetSlot = state.blockPickerArmedSlot;
        state.blockPickerArmedSlot = null;
        pinBlockToHotbarSlot(targetSlot, item, { selectAfterPin: true });
      } else {
        selectEditBlock(item);
      }
      closeBlockPickerModal();
    },
    onHoverTile: (item) => {
      state.blockPickerHoveredItem = item;
      ui.updateBlockPickerPreview(
        item,
        state.blockPickerSelectedItem || state.editSelectedBlock
      );
    },
    onAssignHotbarSlot: handlePickerHotbarSlotClick,
    onClearHotbarSlot: handleHotbarSlotClear,
    onSwapHotbarSlots: handleHotbarSwapSlots,
    onDropBlockOnSlot: handleHotbarDropBlock,
  });
}

function handlePickerHotbarSlotClick(slotIndex) {
  if (state.blockPickerArmedSlot === slotIndex) {
    state.blockPickerArmedSlot = null;
    renderOpenBlockPickerFooter();
    return;
  }
  const candidate = state.blockPickerSelectedItem || state.editSelectedBlock;
  if (candidate) {
    state.blockPickerArmedSlot = null;
    pinBlockToHotbarSlot(slotIndex, candidate, { selectAfterPin: true });
  } else {
    state.blockPickerArmedSlot = slotIndex;
    renderOpenBlockPickerFooter();
  }
}

async function loadBlockPickerItems({ reset = true } = {}) {
  state.blockPickerSeq += 1;
  const seq = state.blockPickerSeq;
  const epoch = state.catalogEpoch;
  const pageSize = 180;
  const offset = reset ? 0 : state.blockPickerOffset;

  state.blockPickerLoading = true;
  if (reset) {
    state.blockPickerItems = [];
    state.blockPickerOffset = 0;
    state.blockPickerHoveredItem = null;
    renderOpenBlockPickerModal();
  } else if (dom.btnBlockPickerMore) {
    dom.btnBlockPickerMore.disabled = true;
    dom.btnBlockPickerMore.textContent = "Loading…";
  }

  try {
    const data = await getCatalogPalette({
      q: state.blockPickerQuery,
      category: state.blockPickerCategory,
      material: state.blockPickerMaterial,
      limit: pageSize,
      offset,
    });
    if (seq !== state.blockPickerSeq || epoch !== state.catalogEpoch) return;

    const batch = Array.isArray(data?.items) ? data.items : [];
    hotbarManager.registerItems(batch);
    if (Array.isArray(data?.categories) && data.categories.length > 0) {
      state.editPaletteCategories = data.categories;
    }
    if (Array.isArray(data?.materials) && data.materials.length > 0) {
      state.editPaletteMaterials = data.materials;
    }

    state.blockPickerItems = reset ? batch : [...state.blockPickerItems, ...batch];
    state.blockPickerOffset = state.blockPickerItems.length;
    state.blockPickerTotalMatched = Number.isFinite(Number(data?.total_matched))
      ? Number(data.total_matched)
      : state.blockPickerItems.length;
    state.blockPickerLoading = false;
    renderOpenBlockPickerModal({ appendItems: reset ? null : batch });
  } catch (err) {
    if (seq !== state.blockPickerSeq || epoch !== state.catalogEpoch) return;
    state.blockPickerLoading = false;
    renderOpenBlockPickerModal({ appendItems: reset ? null : [] });
    ui.setStatus(`Block picker load failed: ${err?.message || err}`, "error");
  }
}

function openBlockPickerModal({ armedSlot = null } = {}) {
  if (state.controlsModalOpen) {
    closeControlsModal();
  }
  state.blockPickerOpen = true;
  state.blockPickerArmedSlot =
    Number.isInteger(armedSlot) && armedSlot >= 0 && armedSlot < HOTBAR_SLOT_COUNT
      ? armedSlot
      : null;
  state.blockPickerSelectedItem = state.editSelectedBlock;
  state.blockPickerHoveredItem = null;
  viewport.clearFlyKeys();
  viewport.cancelEditStroke();
  viewport.exitBuildPointerLock();
  dom.blockPickerModal?.classList.remove("hidden");
  if (dom.blockPickerSearch) {
    dom.blockPickerSearch.value = state.blockPickerQuery;
  }
  loadBlockPickerItems({ reset: true });
  setTimeout(() => {
    if (state.blockPickerOpen) {
      dom.blockPickerSearch?.focus();
    }
  }, 0);
}

function closeBlockPickerModal() {
  if (state.blockPickerSearchTimer !== null) {
    clearTimeout(state.blockPickerSearchTimer);
    state.blockPickerSearchTimer = null;
  }
  state.blockPickerOpen = false;
  state.blockPickerArmedSlot = null;
  state.blockPickerHoveredItem = null;
  dom.blockPickerModal?.classList.add("hidden");
  ui.disposeBlockPickerObserver();
}

function rotateEditSelection(axis, steps) {
  if (state.editTool === "stamp") {
    if (axis === "y") {
      state.stampYaw = (((state.stampYaw + steps) % 4) + 4) % 4;
      syncStampUi();
      syncViewportEditConfig();
      ui.setStatus(`Stamp yaw rotated to ${state.stampYaw * 90}°.`, "info");
    }
    return;
  }
  state.editRotationIndex = rotateBlr90(state.editRotationIndex, axis, steps);
  syncEditChrome(false);
  syncViewportEditConfig();
}

async function loadEditPalette({ q = null, category = null } = {}) {
  state.editPaletteSeq += 1;
  const seq = state.editPaletteSeq;
  const epoch = state.catalogEpoch;

  const query = q !== null ? q : dom.editBlockSearch?.value || "";
  const cat = category !== null ? category : dom.editBlockCategory?.value || "";
  const isUnfiltered = !query.trim() && !cat.trim();

  try {
    const isFirstLoad = state.editPaletteLoadedEpoch !== epoch;
    const data = await getCatalogPalette({
      q: query,
      category: cat,
      limit: isFirstLoad ? 240 : 120,
    });
    if (seq !== state.editPaletteSeq || epoch !== state.catalogEpoch) return;

    const items = Array.isArray(data?.items) ? data.items : [];
    state.editPaletteItems = items;
    hotbarManager.registerItems(items);

    if (isFirstLoad) {
      state.editPaletteLoadedEpoch = epoch;
      state.editPaletteCategories = Array.isArray(data?.categories)
        ? data.categories
        : [];
      state.editPaletteMaterials = Array.isArray(data?.materials)
        ? data.materials
        : [];
      state.editRefitMaterials = Array.isArray(data?.refit_materials)
        ? data.refit_materials
        : [];
      ui.populateEditPaletteCategories(state.editPaletteCategories);
      ui.populateEditRefitMaterials(state.editRefitMaterials);
      await hydrateHotbarSlots(items, { allowSeeding: isUnfiltered });
      if (seq !== state.editPaletteSeq || epoch !== state.catalogEpoch) return;
    }

    if (!state.editSelectedBlock && items.length > 0) {
      const preferred =
        items.find(
          (it) =>
            it.category === "Core_Structural" &&
            Array.isArray(it.extents) &&
            it.extents[0] === 1 &&
            it.extents[1] === 1 &&
            it.extents[2] === 1
        ) || items[0];
      state.editSelectedBlock = preferred;
    }

    syncQuickSidebarPalette({ rebuild: true });
    refreshHotbarAndActiveBlock();
    syncViewportEditConfig();
  } catch (err) {
    if (seq !== state.editPaletteSeq || epoch !== state.catalogEpoch) return;
    if (dom.editQuickPalette?.open) {
      ui.renderEditBlockPalette([]);
    }
    refreshHotbarAndActiveBlock();
    ui.setStatus(`Palette load failed: ${err?.message || err}`, "error");
  }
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
        : state.appMode === "edit"
          ? state.hiddenEditConstructs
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
  ui.setStatusMetrics(
    visibleCount,
    totalCount,
    viewport.getCameraMode(),
    sliceState,
    viewport.getCameraLookMode()
  );
}

function handleSliceChange() {
  if (slicer.isOrtho2D() && state.cutaway.enabled) {
    setCutawayState({ enabled: false }, { silentStatus: true });
  }
  refreshVisibilityAndMetrics();
  if (viewport.getCameraMode() === "ortho2d") {
    viewport.exitBuildPointerLock();
    buildModeManager.setBuildLockActive(false);
    viewport.applyBuildModeConfig({ buildLockActive: false });
  }
  syncLightingUi();
  syncBuildLockUi();
}

// --- D21: 3D Live Section Cutaway ---

function syncCutawayUi() {
  const cfg = state.cutaway;
  const range = state.cutawayRange;
  if (dom.cutawayEnabled) {
    dom.cutawayEnabled.checked = Boolean(cfg.enabled);
  }
  if (dom.cutawayAxisSelect) {
    dom.cutawayAxisSelect.value = cfg.axis;
  }
  if (dom.btnCutawayFlip) {
    dom.btnCutawayFlip.textContent = cfg.flip ? ">=" : "<=";
    dom.btnCutawayFlip.classList.toggle("active", Boolean(cfg.flip));
    dom.btnCutawayFlip.setAttribute("aria-pressed", cfg.flip ? "true" : "false");
    dom.btnCutawayFlip.title = cfg.flip
      ? `Keeping ${cfg.axis.toUpperCase()} >= ${cfg.value}m (click to flip)`
      : `Keeping ${cfg.axis.toUpperCase()} <= ${cfg.value}m (click to flip)`;
  }
  if (dom.cutawaySlider) {
    dom.cutawaySlider.min = String(range.min);
    dom.cutawaySlider.max = String(range.max);
    dom.cutawaySlider.step = "0.5";
    dom.cutawaySlider.value = String(cfg.value);
  }
  if (dom.cutawayValueInput && document.activeElement !== dom.cutawayValueInput) {
    dom.cutawayValueInput.value = String(cfg.value);
  }
  const cutawayRow =
    dom.cutawayRow || dom.cutawayEnabled?.closest?.(".cutaway-row") || null;
  if (cutawayRow) {
    cutawayRow.classList.toggle("cutaway-inactive", !cfg.enabled);
  }
  syncViewportOverlayOffsets();
}

function updateCutawayBounds(boundsMin, boundsMax, { recenter = false } = {}) {
  state.cutawayBoundsMin = Array.isArray(boundsMin) ? boundsMin.slice(0, 3) : null;
  state.cutawayBoundsMax = Array.isArray(boundsMax) ? boundsMax.slice(0, 3) : null;
  const range = computeCutawayAxisRange(
    state.cutawayBoundsMin,
    state.cutawayBoundsMax,
    state.cutaway.axis
  );
  state.cutawayRange = range;
  let nextVal = state.cutaway.value;
  if (recenter || !Number.isFinite(nextVal)) {
    nextVal = range.center;
  } else {
    nextVal = Math.max(range.min, Math.min(range.max, nextVal));
  }
  state.cutaway = normalizeCutawayConfig({
    ...state.cutaway,
    value: nextVal === 0 ? 0 : nextVal,
  });
  syncCutawayUi();
  viewport.setCutawayConfig(state.cutaway);
}

function setCutawayState(patch = {}, { recenter = false, silentStatus = false } = {}) {
  const prevAxis = state.cutaway.axis;
  const merged = normalizeCutawayConfig({ ...state.cutaway, ...patch });
  const axisChanged = merged.axis !== prevAxis;
  if (axisChanged) {
    state.cutawayRange = computeCutawayAxisRange(
      state.cutawayBoundsMin,
      state.cutawayBoundsMax,
      merged.axis
    );
  }
  const range = state.cutawayRange;
  let clampedVal = merged.value;
  if (recenter || axisChanged) {
    clampedVal = range.center;
  } else if (Number.isFinite(clampedVal)) {
    clampedVal = Math.max(range.min, Math.min(range.max, clampedVal));
  } else {
    clampedVal = range.center;
  }
  merged.value = clampedVal === 0 ? 0 : clampedVal;

  if (merged.enabled && slicer.isOrtho2D()) {
    slicer.setEnabled(false);
  }

  state.cutaway = merged;
  syncCutawayUi();
  viewport.setCutawayConfig(merged);
  if (!silentStatus) {
    if (merged.enabled) {
      ui.setStatus(
        `3D Cutaway: keep ${merged.axis.toUpperCase()} ${merged.flip ? ">=" : "<="} ${merged.value} m`,
        "info"
      );
    } else {
      ui.setStatus("3D Cutaway disabled.", "info");
    }
  }
}

function resetCutaway() {
  state.cutawayRange = computeCutawayAxisRange(
    state.cutawayBoundsMin,
    state.cutawayBoundsMax,
    DEFAULT_CUTAWAY_STATE.axis
  );
  state.cutaway = normalizeCutawayConfig({
    ...DEFAULT_CUTAWAY_STATE,
    value: state.cutawayRange.center,
  });
  syncCutawayUi();
  viewport.setCutawayConfig(state.cutaway);
  ui.setStatus("3D Cutaway reset.", "info");
}

// --- D20 Part 4: Prefab Library, Stamp Mode & Save Modal ---

function exitStampMode({ silent = false } = {}) {
  const wasStamp = state.editTool === "stamp" || Boolean(state.activeStampPrefab);
  state.activeStampPrefab = null;
  viewport.setPrefabGhostData(null);
  if (state.editTool === "stamp") {
    state.editTool = "place";
    if (dom.editToolSelect) dom.editToolSelect.value = "place";
  }
  syncStampUi();
  syncViewportEditConfig();
  refreshControlsUi();
  if (wasStamp && !silent) {
    ui.setStatus("Exited Stamp Prefab mode.", "info");
  }
}

function renderOpenPrefabLibrary() {
  if (!state.prefabLibraryOpen) return;
  const canStamp =
    state.appMode === "edit" && Boolean(state.activeWorkspace?.workspace_id);
  ui.renderPrefabLibrary({
    entries: state.prefabLibraryEntries,
    tab: state.prefabLibraryTab,
    query: state.prefabLibraryQuery,
    loading: state.prefabLibraryLoading,
    canStamp,
    onStamp: handleStampSelectFromLibrary,
    onOpen: handleOpenPrefabFromLibrary,
    onDownload: handleDownloadSessionPrefab,
    onDelete: handleDeleteSessionPrefab,
  });
}

async function loadPrefabLibrary({ force = false } = {}) {
  if (!force && !state.prefabLibraryDirty && state.prefabLibraryEntries.length > 0) {
    renderOpenPrefabLibrary();
    return;
  }
  state.prefabLibrarySeq += 1;
  const seq = state.prefabLibrarySeq;
  state.prefabLibraryLoading = true;
  renderOpenPrefabLibrary();
  try {
    const raw = await listPrefabs();
    if (seq !== state.prefabLibrarySeq) return;
    state.prefabLibraryEntries = normalizePrefabCatalogResponse(raw);
    state.prefabLibraryDirty = false;
    state.prefabLibraryLoading = false;
    renderOpenPrefabLibrary();
  } catch (err) {
    if (seq !== state.prefabLibrarySeq) return;
    state.prefabLibraryLoading = false;
    renderOpenPrefabLibrary();
    ui.setPrefabLibraryStatus(
      `Failed to load prefab library: ${err?.message || err}`,
      "error"
    );
  }
}

function openPrefabLibraryModal({ tab = null } = {}) {
  if (state.controlsModalOpen) closeControlsModal();
  if (state.blockPickerOpen) closeBlockPickerModal();
  if (state.prefabSaveOpen) closePrefabSaveModal();
  if (typeof tab === "string" && tab) {
    state.prefabLibraryTab = tab;
  }
  state.prefabLibraryOpen = true;
  viewport.clearFlyKeys();
  viewport.cancelEditStroke();
  viewport.exitBuildPointerLock();
  dom.prefabLibraryModal?.classList.remove("hidden");
  ui.setPrefabLibraryStatus("");
  if (dom.prefabLibrarySearch) {
    dom.prefabLibrarySearch.value = state.prefabLibraryQuery;
  }
  loadPrefabLibrary({ force: state.prefabLibraryDirty });
  setTimeout(() => {
    if (state.prefabLibraryOpen) {
      dom.prefabLibrarySearch?.focus();
    }
  }, 0);
}

function closePrefabLibraryModal() {
  state.prefabLibraryOpen = false;
  dom.prefabLibraryModal?.classList.add("hidden");
}

async function handleStampSelectFromLibrary(entry) {
  if (!entry) return;
  if (state.appMode !== "edit" || !state.activeWorkspace?.workspace_id) {
    ui.setPrefabLibraryStatus(
      "Open an editable workspace in Edit (CAD) mode before stamping a prefab.",
      "warn"
    );
    return;
  }
  state.stampSelectSeq += 1;
  const seq = state.stampSelectSeq;
  const epoch = state.catalogEpoch;
  const wsId = state.activeWorkspace.workspace_id;
  ui.setPrefabLibraryStatus(`Loading preview for "${entry.name}"...`, "info");
  try {
    const inspected = await inspectPrefab({
      path: entry.prefab_id ? null : entry.path,
      prefab_id: entry.prefab_id || null,
      include_preview: true,
    });
    if (
      seq !== state.stampSelectSeq ||
      epoch !== state.catalogEpoch ||
      state.appMode !== "edit" ||
      state.activeWorkspace?.workspace_id !== wsId
    ) {
      return;
    }
    const preview = inspected?.preview || null;
    if (!preview || !Array.isArray(preview.blocks)) {
      throw new Error("Backend did not return prefab preview geometry.");
    }
    const meshGuids = Array.isArray(preview.mesh_guids)
      ? preview.mesh_guids.filter((g) => typeof g === "string" && g.length > 0)
      : [];
    if (meshGuids.length > 0) {
      try {
        const meshRes = await fetchMeshBatch(meshGuids);
        if (
          seq !== state.stampSelectSeq ||
          epoch !== state.catalogEpoch ||
          state.appMode !== "edit" ||
          state.activeWorkspace?.workspace_id !== wsId
        ) {
          return;
        }
        if (meshRes?.meshes && Object.keys(meshRes.meshes).length > 0) {
          viewport.addMeshGeometries(meshRes.meshes);
        }
      } catch {
        // Non-fatal: prefab ghost falls back to boxes for uncached meshes.
      }
    }

    if (
      seq !== state.stampSelectSeq ||
      epoch !== state.catalogEpoch ||
      state.appMode !== "edit" ||
      state.activeWorkspace?.workspace_id !== wsId
    ) {
      return;
    }

    state.activeStampPrefab = {
      entry,
      preview,
      summary: inspected,
    };
    state.stampYaw = 0;
    state.stampMirrorX = false;
    state.stampMode = "auto";
    viewport.setPrefabGhostData(preview);
    setActiveEditTool("stamp");
    closePrefabLibraryModal();
    ui.setStatus(
      `Stamp Prefab ready: "${preview.name || entry.name}" (click to place, P/Shift+P rotates, Esc exits).`,
      "ok"
    );
  } catch (err) {
    if (seq !== state.stampSelectSeq || epoch !== state.catalogEpoch) return;
    ui.setPrefabLibraryStatus(
      `Failed to load prefab preview: ${err?.message || err}`,
      "error"
    );
  }
}

async function handleOpenPrefabFromLibrary(entry) {
  if (!entry) return;
  const nextKey = entry.prefab_id
    ? `prefab:${entry.prefab_id}`
    : `path:${entry.path}`;
  const confirmed = await confirmDiscardDirtyIfNeeded(
    nextKey,
    `prefab "${entry.name}"`
  );
  if (!confirmed) return;

  closePrefabLibraryModal();
  if (state.appMode !== "inspect") {
    setAppMode("inspect", { skipEnter: true });
  }

  state.sceneLoadSeq += 1;
  const seq = state.sceneLoadSeq;
  const epoch = state.catalogEpoch;
  ui.setStatus(`Opening prefab "${entry.name}"...`, "info");
  try {
    const sceneData = entry.prefab_id
      ? await loadBlueprintByPrefabId(entry.prefab_id)
      : await loadBlueprintByPath(entry.path);
    if (seq !== state.sceneLoadSeq || epoch !== state.catalogEpoch) return;
    if (entry.prefab_id) {
      recordUploadedBlueprint(sceneData, entry.name);
    }
    state.lastLoadPath = entry.prefab_id ? null : entry.path;
    state.lastUploadFile = null;
    applyLoadedScene(sceneData, {
      sourceKind: entry.prefab_id ? "upload" : "path",
      sourceKey: entry.prefab_id ? `id:${sceneData.blueprint_id}` : `path:${entry.path}`,
      discardWorkspace: true,
    });
  } catch (err) {
    if (seq !== state.sceneLoadSeq || epoch !== state.catalogEpoch) return;
    ui.setStatus(`Failed to open prefab "${entry.name}": ${err?.message || err}`, "error");
  }
}

function handleDownloadSessionPrefab(entry) {
  if (!entry?.prefab_id) return;
  const url = getPrefabDownloadUrl(entry.prefab_id);
  const rawName = String(entry.name || entry.prefab_id).trim();
  const filename = rawName.toLowerCase().endsWith(".blueprint")
    ? rawName
    : `${rawName}.blueprint`;
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.rel = "noopener";
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  ui.setStatus(`Downloading session prefab "${filename}"...`, "ok");
}

async function handleDeleteSessionPrefab(entry) {
  if (!entry?.prefab_id) return;
  ui.setPrefabLibraryStatus(`Deleting "${entry.name}"...`, "info");
  try {
    await deletePrefab(entry.prefab_id);
    if (state.activeStampPrefab?.entry?.prefab_id === entry.prefab_id) {
      exitStampMode({ silent: true });
    }
    state.prefabLibraryDirty = true;
    await loadPrefabLibrary({ force: true });
    ui.setPrefabLibraryStatus(`Deleted session prefab "${entry.name}".`, "ok");
  } catch (err) {
    ui.setPrefabLibraryStatus(
      `Delete failed: ${err?.message || err}`,
      "error"
    );
  }
}

async function handleUploadPrefabFile(file) {
  if (!file) return;
  ui.setPrefabLibraryStatus(`Uploading "${file.name}"...`, "info");
  try {
    const res = await uploadPrefab(file);
    const uploadedName = res?.summary?.name || res?.name || file.name;
    state.prefabLibraryTab = "session";
    state.prefabLibraryDirty = true;
    await loadPrefabLibrary({ force: true });
    ui.setPrefabLibraryStatus(
      `Uploaded "${uploadedName}" to Session library.`,
      "ok"
    );
  } catch (err) {
    ui.setPrefabLibraryStatus(
      `Prefab upload failed: ${err?.message || err}`,
      "error"
    );
  }
}

async function handleStampPrefabClick(info) {
  if (state.editOpInFlight) return;
  const ws = state.activeWorkspace;
  if (!ws?.workspace_id) {
    ui.setStatus("Open a blueprint copy or New Blank craft first.", "warn");
    return;
  }
  const active = state.activeStampPrefab;
  if (!active?.entry) {
    openPrefabLibraryModal();
    return;
  }
  const pos = Array.isArray(info?.placePosition)
    ? info.placePosition
    : info?.hitPosition;
  if (!Array.isArray(pos) || pos.length < 3) return;

  state.editOpSeq += 1;
  const seq = state.editOpSeq;
  const epoch = state.catalogEpoch;
  state.editOpInFlight = true;
  try {
    const wsData = await placePrefab(ws.workspace_id, {
      prefab_id: active.entry.prefab_id || null,
      path: active.entry.prefab_id ? null : active.entry.path,
      construct_index: state.editActiveConstructIndex,
      position: pos,
      yaw: state.stampYaw,
      mirror_x: state.stampMirrorX,
      mode: state.stampMode,
      collision_mode: state.stampCollisionMode,
      preserve_block_data: true,
      include_instances: true,
      response_mode: "delta",
    });
    if (seq !== state.editOpSeq || epoch !== state.catalogEpoch) return;
    clearBeamOptimizePreview();
    if (state.symOverlayActive) {
      clearSymmetryOverlayAndState();
    }
    if (wsData?.response_mode === "delta" && wsData.patch) {
      await applyWorkspaceDeltaResponse(wsData, seq, epoch);
    } else {
      applyWorkspaceResponse(wsData, {
        preserveCamera: true,
        resetHidden: false,
        forceFilename: false,
      });
    }
  } catch (err) {
    if (seq !== state.editOpSeq || epoch !== state.catalogEpoch) return;
    ui.setStatus(`Stamp prefab failed: ${err?.message || err}`, "error");
  } finally {
    if (seq === state.editOpSeq) {
      state.editOpInFlight = false;
    }
  }
}

function openPrefabSaveModal(mode) {
  const ws = state.activeWorkspace;
  if (!ws?.workspace_id) {
    ui.setStatus("Open a CAD workspace first.", "warn");
    return;
  }
  const isSubobject = mode === "subconstruct";
  let ctx = null;

  if (isSubobject) {
    const ci = Number(state.editActiveConstructIndex);
    if (!Number.isInteger(ci) || ci <= 0) {
      ui.setStatus("Select a sub-construct (index > 0) to export as a subobject.", "warn");
      return;
    }
    const constructs = ws.scene?.constructs || [];
    const entry = constructs.find((c) => Number(c.index) === ci);
    const cName = entry?.name || `Subconstruct_${ci}`;
    ctx = { mode: "subconstruct", constructIndex: ci, minPos: null, maxPos: null, defaultName: cName };
    if (dom.prefabSaveKicker) dom.prefabSaveKicker.textContent = "EXPORT SUBOBJECT";
    if (dom.prefabSaveTitle) dom.prefabSaveTitle.textContent = "Export Subobject";
    if (dom.prefabSaveContext) {
      dom.prefabSaveContext.textContent = `Construct #${ci}: ${cName} (${Number(entry?.block_count ?? 0).toLocaleString()} blocks)`;
    }
    if (dom.prefabSaveTarget) dom.prefabSaveTarget.value = "subobjects";
    if (dom.prefabSaveChildrenRow) dom.prefabSaveChildrenRow.classList.add("hidden");
  } else {
    const box = getActiveNormalizedSelectionBox();
    if (!box) {
      ui.setStatus("Select a 3D box region first to save as a prefab.", "warn");
      return;
    }
    const defaultName = `${ws.name || "Craft"}_prefab`;
    ctx = {
      mode: "region",
      constructIndex: state.editActiveConstructIndex,
      minPos: box.min.slice(),
      maxPos: box.max.slice(),
      defaultName,
    };
    if (dom.prefabSaveKicker) dom.prefabSaveKicker.textContent = "EXTRACT PREFAB";
    if (dom.prefabSaveTitle) dom.prefabSaveTitle.textContent = "Save as Prefab";
    if (dom.prefabSaveContext) {
      dom.prefabSaveContext.textContent = `Region (${box.min.join(", ")})..(${box.max.join(", ")}) · ${box.size[0]}×${box.size[1]}×${box.size[2]}m on Construct #${ctx.constructIndex}`;
    }
    if (dom.prefabSaveTarget) dom.prefabSaveTarget.value = "session";
    if (dom.prefabSaveChildrenRow) dom.prefabSaveChildrenRow.classList.remove("hidden");
  }

  state.prefabSaveContext = ctx;
  state.prefabSaveOpen = true;
  if (dom.prefabSaveName) dom.prefabSaveName.value = ctx.defaultName;
  if (dom.prefabSaveColorMode) dom.prefabSaveColorMode.value = "preserve_bci";
  if (dom.prefabSaveIncludeChildren) dom.prefabSaveIncludeChildren.checked = true;
  ui.setPrefabSaveFeedback("");
  viewport.clearFlyKeys();
  viewport.cancelEditStroke();
  viewport.exitBuildPointerLock();
  dom.prefabSaveModal?.classList.remove("hidden");
  setTimeout(() => {
    if (state.prefabSaveOpen) {
      dom.prefabSaveName?.focus();
      dom.prefabSaveName?.select();
    }
  }, 0);
}

function closePrefabSaveModal() {
  state.prefabSaveOpen = false;
  state.prefabSaveContext = null;
  dom.prefabSaveModal?.classList.add("hidden");
  ui.setPrefabSaveFeedback("");
}

async function handleConfirmPrefabSave() {
  if (state.prefabSaveBusy) return;
  const ws = state.activeWorkspace;
  const ctx = state.prefabSaveContext;
  if (!ws?.workspace_id || !ctx) return;

  const name = (dom.prefabSaveName?.value || "").trim();
  if (!name) {
    ui.setPrefabSaveFeedback("Enter a non-empty prefab name.", "warn");
    dom.prefabSaveName?.focus();
    return;
  }
  const saveTarget = dom.prefabSaveTarget?.value || "session";
  const colorMode = dom.prefabSaveColorMode?.value || "preserve_bci";
  const includeChildren =
    ctx.mode === "region"
      ? Boolean(dom.prefabSaveIncludeChildren?.checked)
      : true;

  state.prefabSaveBusy = true;
  if (dom.btnPrefabSaveConfirm) dom.btnPrefabSaveConfirm.disabled = true;
  ui.setPrefabSaveFeedback("Extracting prefab...", "info");
  try {
    const res = await createPrefab({
      workspace_id: ws.workspace_id,
      name,
      mode: ctx.mode,
      construct_index: ctx.constructIndex,
      min_pos: ctx.mode === "region" ? ctx.minPos : null,
      max_pos: ctx.mode === "region" ? ctx.maxPos : null,
      include_child_subconstructs: includeChildren,
      color_mode: colorMode,
      save_target: saveTarget,
    });

    if (saveTarget === "download") {
      if (res?.blob instanceof Blob) {
        const url = URL.createObjectURL(res.blob);
        const link = document.createElement("a");
        link.href = url;
        link.download = res.filename || `${name}.blueprint`;
        link.rel = "noopener";
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        ui.setStatus(`Downloaded "${link.download}".`, "ok");
      } else if (res?.prefab_id) {
        handleDownloadSessionPrefab({ prefab_id: res.prefab_id, name });
      }
      closePrefabSaveModal();
      return;
    }

    state.prefabLibraryDirty = true;
    const savedLabel =
      saveTarget === "session"
        ? `Saved "${name}" to Session Prefab Library.`
        : `Saved "${name}" -> ${res?.saved_path || saveTarget}.`;
    ui.setStatus(savedLabel, "ok");
    closePrefabSaveModal();
  } catch (err) {
    ui.setPrefabSaveFeedback(
      `Save failed: ${err?.message || err}`,
      err?.status === 409 ? "warn" : "error"
    );
  } finally {
    state.prefabSaveBusy = false;
    if (dom.btnPrefabSaveConfirm) dom.btnPrefabSaveConfirm.disabled = false;
  }
}

// --- D21: Automatic Beam Consolidator ---

function clearBeamOptimizePreview() {
  state.beamOptPlan = null;
  ui.renderBeamOptimizeSummary(null);
}

function getSelectedRegionPayload(useBoxCheckbox) {
  if (!useBoxCheckbox?.checked) return null;
  const box = getActiveNormalizedSelectionBox();
  if (!box) return null;
  return {
    min_pos: box.min.slice(),
    max_pos: box.max.slice(),
  };
}

async function handleOptimizeBeams(apply) {
  if (state.beamOptBusy || (apply && state.editOpInFlight)) return;
  const ws = state.activeWorkspace;
  if (!ws?.workspace_id) {
    ui.setStatus("Open a blueprint copy or New Blank craft first.", "warn");
    return;
  }
  const useBox = Boolean(dom.optBeamsUseBox?.checked);
  const region = getSelectedRegionPayload(dom.optBeamsUseBox);
  if (useBox && !region) {
    ui.setStatus(
      "Select a 3D box first or uncheck 'Selection box only'.",
      "warn"
    );
    return;
  }
  const preservePaint = dom.optBeamsPreservePaint
    ? Boolean(dom.optBeamsPreservePaint.checked)
    : true;

  state.beamOptSeq += 1;
  const seq = state.beamOptSeq;
  const epoch = state.catalogEpoch;
  state.beamOptBusy = true;
  if (apply) {
    state.editOpSeq += 1;
    state.editOpInFlight = true;
  }
  const opSeq = state.editOpSeq;
  if (dom.btnOptBeamsPreview) dom.btnOptBeamsPreview.disabled = true;
  if (dom.btnOptBeamsApply) dom.btnOptBeamsApply.disabled = true;

  ui.setStatus(
    apply ? "Consolidating 1m blocks into beams..." : "Previewing beam consolidation...",
    "info"
  );
  try {
    const resp = await optimizeBeamsWorkspace(ws.workspace_id, {
      construct_index: state.editActiveConstructIndex,
      region,
      preserve_paint: preservePaint,
      apply: Boolean(apply),
      include_instances: true,
      response_mode: "delta",
    });
    if (seq !== state.beamOptSeq || epoch !== state.catalogEpoch) return;

    const plan = resp?.plan || null;
    if (apply && resp?.workspace) {
      state.beamOptPlan = null;
      if (state.symOverlayActive) {
        clearSymmetryOverlayAndState();
      }
      if (resp.workspace.response_mode === "delta" && resp.workspace.patch) {
        await applyWorkspaceDeltaResponse(resp.workspace, opSeq, epoch);
      } else {
        applyWorkspaceResponse(resp.workspace, {
          preserveCamera: true,
          resetHidden: false,
          forceFilename: false,
        });
      }
      ui.renderBeamOptimizeSummary(plan, { applied: true });
      const saved = Math.max(
        0,
        Number(plan?.removed_unit_count ?? 0) - Number(plan?.placed_beam_count ?? 0)
      );
      ui.setStatus(
        saved > 0
          ? `Beam consolidation applied: saved ${saved.toLocaleString()} blocks (Ctrl+Z to undo).`
          : "Beam consolidation: no runs to merge.",
        saved > 0 ? "ok" : "info"
      );
    } else if (apply) {
      state.beamOptPlan = null;
      ui.renderBeamOptimizeSummary(plan, { applied: false });
      ui.setStatus("Beam consolidation: no runs to merge.", "info");
    } else {
      state.beamOptPlan = plan;
      ui.renderBeamOptimizeSummary(plan, { applied: false });
      const saved = Math.max(
        0,
        Number(plan?.removed_unit_count ?? 0) - Number(plan?.placed_beam_count ?? 0)
      );
      ui.setStatus(
        saved > 0
          ? `Beam preview: can save ${saved.toLocaleString()} blocks.`
          : "Beam preview: no 1m runs eligible for consolidation.",
        "info"
      );
    }
  } catch (err) {
    if (seq !== state.beamOptSeq || epoch !== state.catalogEpoch) return;
    ui.setStatus(`Beam consolidator failed: ${err?.message || err}`, "error");
  } finally {
    if (seq === state.beamOptSeq) {
      state.beamOptBusy = false;
    }
    if (apply && opSeq === state.editOpSeq) {
      state.editOpInFlight = false;
    }
    syncEditChrome(false);
  }
}

// --- D21: Symmetry Audit & One-Click Mirror Sync ---

function clearSymmetryOverlayAndState() {
  state.symAuditResult = null;
  state.symOverlayActive = false;
  viewport.setSymmetryOverlay(null);
  if (dom.btnSymClearOverlay) {
    dom.btnSymClearOverlay.classList.add("hidden");
  }
  ui.renderSymmetryAuditResults(null);
}

function parseSymmetryPlaneX() {
  const raw = String(dom.symPlaneX?.value ?? "").trim();
  if (!raw) return null;
  const val = Number(raw);
  if (!Number.isFinite(val)) return null;
  if (Math.abs(val * 2 - Math.round(val * 2)) > 1e-6) return null;
  const snapped = Math.round(val * 2) * 0.5;
  return snapped === 0 ? 0 : snapped;
}

function computeAutoSymmetryPlaneX() {
  const box = dom.symUseBox?.checked ? getActiveNormalizedSelectionBox() : null;
  if (box) {
    const mid = (box.min[0] + box.max[0]) * 0.5;
    const snapped = Math.round(mid * 2) * 0.5;
    return snapped === 0 ? 0 : snapped;
  }

  const ci = Number(state.editActiveConstructIndex) || 0;
  const localXBounds =
    typeof viewport.getConstructLocalXBounds === "function"
      ? viewport.getConstructLocalXBounds(ci)
      : null;
  if (
    localXBounds &&
    Number.isFinite(localXBounds.minX) &&
    Number.isFinite(localXBounds.maxX)
  ) {
    const snapped =
      Math.round(((localXBounds.minX + localXBounds.maxX) * 0.5) * 2) * 0.5;
    return snapped === 0 ? 0 : snapped;
  }

  const summary = state.activeWorkspace?.scene?.summary;
  if (
    ci === 0 &&
    Array.isArray(summary?.bounds_min) &&
    Array.isArray(summary?.bounds_max) &&
    Number.isFinite(summary.bounds_min[0]) &&
    Number.isFinite(summary.bounds_max[0])
  ) {
    const snapped =
      Math.round(((summary.bounds_min[0] + summary.bounds_max[0]) * 0.5) * 2) * 0.5;
    return snapped === 0 ? 0 : snapped;
  }
  return 0;
}

function focusSymmetryFinding(finding) {
  if (!finding || !viewport.aliveFlags || !viewport.constructIndices || !viewport.blockIndices) {
    return;
  }
  const targetCi = Number(state.editActiveConstructIndex) || 0;
  const targetBi = Number(finding.block_index);
  if (!Number.isInteger(targetBi) || targetBi < 0) return;
  const cap = viewport.slotCapacity || 0;
  for (let s = 0; s < cap; s += 1) {
    if (!viewport.aliveFlags[s]) continue;
    if (viewport.constructIndices[s] === targetCi && viewport.blockIndices[s] === targetBi) {
      viewport.focusOnInstance(s);
      return;
    }
  }
}

async function handleSymmetryAudit({ silentStatus = false } = {}) {
  if (state.symBusy) return;
  const ws = state.activeWorkspace;
  if (!ws?.workspace_id) {
    ui.setStatus("Open a blueprint copy or New Blank craft first.", "warn");
    return;
  }
  const planeX = parseSymmetryPlaneX();
  if (planeX === null) {
    ui.setStatus(
      "Mirror plane X must be a finite integer or .5 value (e.g. 0, 0.5, -2).",
      "warn"
    );
    return;
  }
  const useBox = Boolean(dom.symUseBox?.checked);
  const region = getSelectedRegionPayload(dom.symUseBox);
  if (useBox && !region) {
    ui.setStatus(
      "Select a 3D box first or uncheck 'Selection box only'.",
      "warn"
    );
    return;
  }

  state.symSeq += 1;
  const seq = state.symSeq;
  const epoch = state.catalogEpoch;
  state.symBusy = true;
  if (dom.btnSymAudit) dom.btnSymAudit.disabled = true;
  if (dom.btnSymSync) dom.btnSymSync.disabled = true;

  if (!silentStatus) {
    ui.setStatus(`Auditing symmetry across X = ${planeX}...`, "info");
  }
  try {
    const audit = await auditSymmetryWorkspace(ws.workspace_id, {
      construct_index: state.editActiveConstructIndex,
      plane_x: planeX,
      region,
      check_color: Boolean(dom.symCheckColor?.checked),
      include_decorations: false,
      generate_sync_plan: true,
      source_side: dom.symSourceSide?.value === "negative" ? "negative" : "positive",
      include_color: true,
    });
    if (seq !== state.symSeq || epoch !== state.catalogEpoch || state.appMode !== "edit") {
      return;
    }
    state.symAuditResult = audit;
    state.symOverlayActive = true;
    viewport.setSymmetryOverlay({
      enabled: true,
      planeX,
      constructIndex: state.editActiveConstructIndex,
      findings: audit?.findings || [],
    });
    if (dom.btnSymClearOverlay) {
      dom.btnSymClearOverlay.classList.remove("hidden");
    }
    ui.renderSymmetryAuditResults(audit, {
      onSelectFinding: focusSymmetryFinding,
    });
    if (!silentStatus) {
      const pct = Number(audit?.symmetry_pct ?? 0).toFixed(1);
      const asym = Number(audit?.asymmetric_blocks ?? 0);
      ui.setStatus(
        `Symmetry audit (X = ${planeX}): ${pct}% symmetric (${asym.toLocaleString()} asymmetric block${asym === 1 ? "" : "s"}).`,
        asym === 0 ? "ok" : "warn"
      );
    }
  } catch (err) {
    if (seq !== state.symSeq || epoch !== state.catalogEpoch) return;
    ui.setStatus(`Symmetry audit failed: ${err?.message || err}`, "error");
  } finally {
    if (seq === state.symSeq) {
      state.symBusy = false;
    }
    syncEditChrome(false);
  }
}

async function handleSymmetrySync() {
  if (state.symBusy || state.editOpInFlight) return;
  const ws = state.activeWorkspace;
  if (!ws?.workspace_id) {
    ui.setStatus("Open a blueprint copy or New Blank craft first.", "warn");
    return;
  }
  const planeX = parseSymmetryPlaneX();
  if (planeX === null) {
    ui.setStatus(
      "Mirror plane X must be a finite integer or .5 value (e.g. 0, 0.5, -2).",
      "warn"
    );
    return;
  }
  const useBox = Boolean(dom.symUseBox?.checked);
  const region = getSelectedRegionPayload(dom.symUseBox);
  if (useBox && !region) {
    ui.setStatus(
      "Select a 3D box first or uncheck 'Selection box only'.",
      "warn"
    );
    return;
  }
  const sourceSide =
    dom.symSourceSide?.value === "negative" ? "negative" : "positive";

  state.symSeq += 1;
  const seq = state.symSeq;
  const epoch = state.catalogEpoch;
  state.symBusy = true;
  state.editOpSeq += 1;
  const opSeq = state.editOpSeq;
  state.editOpInFlight = true;
  if (dom.btnSymAudit) dom.btnSymAudit.disabled = true;
  if (dom.btnSymSync) dom.btnSymSync.disabled = true;

  ui.setStatus(
    `Mirror syncing ${sourceSide === "positive" ? "+X -> -X" : "-X -> +X"} across X = ${planeX}...`,
    "info"
  );
  let synced = false;
  let syncNoop = false;
  let syncWarning = null;
  let syncStatsText = "";
  try {
    const resp = await syncSymmetryWorkspace(ws.workspace_id, {
      construct_index: state.editActiveConstructIndex,
      plane_x: planeX,
      source_side: sourceSide,
      region,
      include_color: true,
      include_decorations: false,
      include_instances: true,
      response_mode: "delta",
    });
    if (seq !== state.symSeq || epoch !== state.catalogEpoch) return;

    const plan = resp?.sync_plan || null;
    if (typeof plan?.block_data_note === "string" && plan.block_data_note.trim()) {
      syncWarning = plan.block_data_note.trim();
    }
    if (plan) {
      syncStatsText = ` (-${Number(plan.blocks_to_delete ?? 0)} / +${Number(plan.blocks_to_place ?? 0)} blocks)`;
    }

    if (resp?.applied === false || !resp?.workspace) {
      syncNoop = true;
    } else {
      clearBeamOptimizePreview();
      if (resp.workspace.response_mode === "delta" && resp.workspace.patch) {
        await applyWorkspaceDeltaResponse(resp.workspace, opSeq, epoch);
      } else {
        applyWorkspaceResponse(resp.workspace, {
          preserveCamera: true,
          resetHidden: false,
          forceFilename: false,
        });
      }
      synced = true;
    }
  } catch (err) {
    if (seq !== state.symSeq || epoch !== state.catalogEpoch) return;
    ui.setStatus(`Mirror sync failed: ${err?.message || err}`, "error");
  } finally {
    if (seq === state.symSeq) {
      state.symBusy = false;
    }
    if (opSeq === state.editOpSeq) {
      state.editOpInFlight = false;
    }
    syncEditChrome(false);
  }

  if (synced && state.appMode === "edit") {
    await handleSymmetryAudit({ silentStatus: true });
    const pct = Number(state.symAuditResult?.symmetry_pct ?? 100).toFixed(1);
    const warnPart = syncWarning ? ` · ${syncWarning}` : "";
    ui.setStatus(
      `Mirror sync complete${syncStatsText} · Now ${pct}% symmetric (Ctrl+Z to undo)${warnPart}`,
      syncWarning ? "warn" : "ok"
    );
  } else if (syncNoop && state.appMode === "edit") {
    ui.setStatus("Mirror sync: already symmetric (no changes needed).", "info");
  }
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

  const inspectScene = session.getInspectViewState().scene || state.activeScene;
  const targetScene =
    state.appMode === "edit" ? state.activeWorkspace?.scene : inspectScene;
  if (
    constructIndex === null ||
    blockIndex === null ||
    !targetScene?.blueprint_id
  ) {
    ui.clearInspector();
    dom.inspectorPane?.classList.remove("inspector-open");
    return;
  }

  dom.inspectorPane?.classList.add("inspector-open");
  ui.renderInspectorLoading();
  try {
    const detail = await getBlockDetail(
      targetScene.blueprint_id,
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
    sceneData.summary?.total_blocks ??
    viewport.totalCount ??
    sceneData.instances?.count ??
    0;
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
    ui.setStatusMetrics(
      viewport.visibleCount,
      viewport.totalCount,
      viewport.getCameraMode(),
      slicer.getState(),
      viewport.getCameraLookMode()
    );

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
    viewport.ensureBoxFallback();
    ui.setStatus(
      `Loaded "${displayName}" (${totalBlocks} blocks) · Mesh fetch unavailable (showing box view): ${err?.message || err}`,
      "warn"
    );
  }
}

function displayInspectScene(
  sceneData,
  resetHidden = false,
  { preserveCamera = false, isEdited = false, craftKey = null } = {}
) {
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
    session.markRenderedCraft(null);
    slicer.setSceneData(null, null, null);
    updateCutawayBounds(null, null, { recenter: true });
    viewport.setSliceCameraMode({ enabled: false });
    viewport.clearScene();
    syncLegends();
    syncSessionChrome();
    ui.setActiveBlueprintName(null);
    ui.renderConstructTree([], state.hiddenConstructs, handleToggleConstruct);
    ui.renderStatsSummary(null);
    ui.renderCategoryBreakdown(null);
    ui.setStatusMetrics(0, 0, viewport.getCameraMode(), slicer.getState());
    return;
  }

  const displayTitle = isEdited
    ? `${sceneData.name || "Workspace"} [Edited]`
    : sceneData.name;
  ui.setActiveBlueprintName(displayTitle, sceneData.game_version);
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
    session.baseScene?.source_path || sceneData.source_path,
    handleSelectBlueprintFile
  );

  const prevSlice = slicer.getState();
  slicer.setSceneData(
    sceneData.summary?.bounds_min,
    sceneData.summary?.bounds_max,
    sceneData.instances
  );
  updateCutawayBounds(
    sceneData.summary?.bounds_min,
    sceneData.summary?.bounds_max,
    { recenter: !preserveCamera }
  );
  if (preserveCamera && prevSlice.enabled) {
    slicer.sliceToCoordinate(prevSlice.axis, prevSlice.value, prevSlice.mode, {
      silent: true,
    });
  }

  syncColorModeControl();
  syncSessionChrome();

  const sliceState = slicer.getState();
  const loadMetrics = viewport.loadScene(sceneData, {
    renderMode: state.renderMode,
    colorMode: state.colorMode,
    gridVisible: dom.toggleGrid ? dom.toggleGrid.checked : true,
    comVisible: dom.toggleCom ? dom.toggleCom.checked : false,
    preserveCamera,
    hiddenConstructs: state.hiddenConstructs,
    sliceState,
  });

  session.markRenderedCraft(craftKey || session.getActiveCraftKey());

  ui.setStatusMetrics(
    loadMetrics.visibleCount,
    loadMetrics.totalCount,
    viewport.getCameraMode(),
    sliceState
  );

  const totalBlocks = sceneData.summary?.total_blocks?.toLocaleString() ?? "0";
  const meshGuids = extractMeshGuids(sceneData);
  state.activeMeshGuids = meshGuids;

  if (meshGuids.length > 0) {
    ui.setStatus(
      `Loaded "${displayTitle}" (${totalBlocks} blocks) · Loading ${meshGuids.length.toLocaleString()} meshes...`,
      "info"
    );
    loadMeshesForScene(sceneData, meshGuids, activeSeq, displayTitle);
  } else {
    ui.setStatus(`Loaded "${displayTitle}" (${totalBlocks} blocks)`, "ok");
  }
}

function displayDiffScene(
  diffData,
  resetHidden = false,
  { preserveCamera = false, craftKey = null } = {}
) {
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
    session.markRenderedCraft(null);
    slicer.setSceneData(null, null, null);
    updateCutawayBounds(null, null, { recenter: true });
    viewport.setSliceCameraMode({ enabled: false });
    viewport.clearScene();
    syncLegends();
    syncSessionChrome();
    ui.setActiveBlueprintName(null);
    ui.renderConstructTree([], state.hiddenDiffConstructs, handleToggleConstruct);
    ui.renderDiffSummary(null);
    ui.renderDiffBreakdown(null);
    ui.setStatusMetrics(0, 0, viewport.getCameraMode(), slicer.getState());
    return;
  }

  const baseName = diffData.base?.name || "Base";
  const targetName = diffData.target?.name || "Target";
  const isLiveEditedDiff =
    state.activeDiffSource?.kind === "workspace" && session.hasDirtyWorkspace();
  const diffTitle = isLiveEditedDiff
    ? `${baseName} → ${targetName} [Edited]`
    : `${baseName} → ${targetName}`;

  ui.setActiveBlueprintName(diffTitle, null);
  ui.renderDiffSummary(diffData);
  ui.renderDiffBreakdown(diffData);
  ui.renderConstructTree(
    diffData.constructs,
    state.hiddenDiffConstructs,
    handleToggleConstruct
  );

  const prevSlice = slicer.getState();
  slicer.setSceneData(
    diffData.summary?.bounds_min,
    diffData.summary?.bounds_max,
    diffData.instances
  );
  updateCutawayBounds(
    diffData.summary?.bounds_min,
    diffData.summary?.bounds_max,
    { recenter: !preserveCamera }
  );
  if (preserveCamera && prevSlice.enabled) {
    slicer.sliceToCoordinate(prevSlice.axis, prevSlice.value, prevSlice.mode, {
      silent: true,
    });
  }

  syncColorModeControl();
  syncSessionChrome();

  const sliceState = slicer.getState();
  const loadMetrics = viewport.loadScene(diffData, {
    renderMode: state.renderMode,
    colorMode: state.colorMode,
    ghostUnchanged: state.ghostUnchanged,
    gridVisible: dom.toggleGrid ? dom.toggleGrid.checked : true,
    comVisible: dom.toggleCom ? dom.toggleCom.checked : false,
    preserveCamera,
    hiddenConstructs: state.hiddenDiffConstructs,
    sliceState,
    statusFilter: state.diffFilters,
  });

  session.markRenderedCraft(craftKey || null);

  ui.setStatusMetrics(
    loadMetrics.visibleCount,
    loadMetrics.totalCount,
    viewport.getCameraMode(),
    sliceState
  );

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

function displayLintScene(
  lintData,
  resetHidden = false,
  { preserveCamera = false, craftKey = null } = {}
) {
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
    session.markRenderedCraft(null);
    slicer.setSceneData(null, null, null);
    updateCutawayBounds(null, null, { recenter: true });
    viewport.setSliceCameraMode({ enabled: false });
    viewport.clearScene();
    syncLegends();
    syncSessionChrome();
    ui.setActiveBlueprintName(null);
    ui.renderConstructTree([], state.hiddenLintConstructs, handleToggleConstruct);
    ui.renderLintSummary(null);
    ui.renderLintFindings(null);
    ui.setStatusMetrics(0, 0, viewport.getCameraMode(), slicer.getState());
    return;
  }

  const rawLintTitle = lintData.name || "Lint Audit";
  const isLiveEditedLint =
    state.activeLintSource?.kind === "workspace" &&
    (session.hasDirtyWorkspace() || session.sourceKind === "blank");
  const lintTitle = isLiveEditedLint ? `${rawLintTitle} [Edited]` : rawLintTitle;
  ui.setActiveBlueprintName(lintTitle, lintData.game_version || null);
  ui.renderLintSummary(lintData);
  renderLintFindingsList();
  ui.renderConstructTree(
    lintData.constructs,
    state.hiddenLintConstructs,
    handleToggleConstruct
  );

  const prevSlice = slicer.getState();
  slicer.setSceneData(
    lintData.summary?.bounds_min,
    lintData.summary?.bounds_max,
    lintData.instances
  );
  updateCutawayBounds(
    lintData.summary?.bounds_min,
    lintData.summary?.bounds_max,
    { recenter: !preserveCamera }
  );
  if (preserveCamera && prevSlice.enabled) {
    slicer.sliceToCoordinate(prevSlice.axis, prevSlice.value, prevSlice.mode, {
      silent: true,
    });
  }

  syncColorModeControl();
  syncSessionChrome();

  const sliceState = slicer.getState();
  const loadMetrics = viewport.loadScene(lintData, {
    renderMode: state.renderMode,
    colorMode: state.colorMode,
    ghostHealthy: state.ghostHealthy,
    gridVisible: dom.toggleGrid ? dom.toggleGrid.checked : true,
    comVisible: dom.toggleCom ? dom.toggleCom.checked : false,
    preserveCamera,
    hiddenConstructs: state.hiddenLintConstructs,
    sliceState,
    statusFilter: state.lintFilters,
  });

  session.markRenderedCraft(craftKey || null);

  ui.setStatusMetrics(
    loadMetrics.visibleCount,
    loadMetrics.totalCount,
    viewport.getCameraMode(),
    sliceState
  );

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

function displayEditScene(
  wsData,
  { preserveCamera = false, resetHidden = false, craftKey = null } = {}
) {
  state.activeSceneSeq += 1;
  const activeSeq = state.activeSceneSeq;
  state.detailLoadSeq += 1;

  if (resetHidden) {
    state.hiddenEditConstructs = new Set();
  }

  ui.clearInspector();
  dom.inspectorPane?.classList.remove("inspector-open");
  viewport.clearRelatedHighlights();
  viewport.clearArmorRayIndicators();

  const sceneData = wsData?.scene || null;
  if (!wsData || !sceneData) {
    state.activeMeshGuids = [];
    session.markRenderedCraft(null);
    slicer.setSceneData(null, null, null);
    updateCutawayBounds(null, null, { recenter: true });
    viewport.setSliceCameraMode({ enabled: false });
    viewport.setEditConfig({ active: false });
    viewport.clearScene();
    syncLegends();
    syncSessionChrome();
    ui.setActiveBlueprintName(null);
    ui.renderConstructTree([], state.hiddenEditConstructs, handleToggleConstruct);
    ui.setStatusMetrics(0, 0, viewport.getCameraMode(), slicer.getState());
    syncEditChrome(false);
    return;
  }

  const editTitle = `${wsData.name || sceneData.name || "Workspace"} [Edit]`;
  ui.setActiveBlueprintName(editTitle, sceneData.game_version || null);
  ui.renderConstructTree(
    sceneData.constructs,
    state.hiddenEditConstructs,
    handleToggleConstruct
  );

  const prevSlice = slicer.getState();
  slicer.setSceneData(
    sceneData.summary?.bounds_min,
    sceneData.summary?.bounds_max,
    sceneData.instances
  );
  updateCutawayBounds(
    sceneData.summary?.bounds_min,
    sceneData.summary?.bounds_max,
    { recenter: !preserveCamera }
  );
  if (preserveCamera && prevSlice.enabled) {
    slicer.sliceToCoordinate(prevSlice.axis, prevSlice.value, prevSlice.mode, {
      silent: true,
    });
  }

  syncColorModeControl();
  syncSessionChrome();

  const sliceState = slicer.getState();
  const loadMetrics = viewport.loadScene(sceneData, {
    renderMode: state.renderMode,
    colorMode: state.colorMode,
    gridVisible: dom.toggleGrid ? dom.toggleGrid.checked : true,
    comVisible: dom.toggleCom ? dom.toggleCom.checked : false,
    preserveCamera,
    hiddenConstructs: state.hiddenEditConstructs,
    sliceState,
  });

  session.markRenderedCraft(craftKey || session.getActiveCraftKey());

  syncViewportEditConfig();
  ui.setStatusMetrics(
    loadMetrics.visibleCount,
    loadMetrics.totalCount,
    viewport.getCameraMode(),
    sliceState
  );

  const totalBlocks = sceneData.summary?.total_blocks?.toLocaleString() ?? "0";
  const meshGuids = extractMeshGuids(sceneData);
  state.activeMeshGuids = meshGuids;

  const opLabel = wsData.last_op?.label || null;
  const skipped = Number(wsData.last_op?.skipped ?? 0);
  const opWarning =
    typeof wsData.last_op?.warning === "string" && wsData.last_op.warning.trim()
      ? wsData.last_op.warning.trim()
      : null;
  const skippedSuffix =
    skipped > 0 ? ` (${skipped.toLocaleString()} skipped due to collision)` : "";
  const warningSuffix = opWarning ? ` · ⚠ ${opWarning}` : "";
  const statusBase = opLabel
    ? `${opLabel}${skippedSuffix} · ${totalBlocks} blocks${warningSuffix}`
    : `Editing "${wsData.name || sceneData.name || "Workspace"}" (${totalBlocks} blocks)`;
  const statusTone = opWarning || skipped > 0 ? "warn" : "ok";
  if (opWarning) {
    ui.setEditRegionFeedback(opWarning, "warn");
  }

  if (meshGuids.length > 0) {
    loadMeshesForScene(sceneData, meshGuids, activeSeq, editTitle, {
      text: statusBase,
      tone: statusTone,
    });
  } else {
    ui.setStatus(statusBase, statusTone);
  }
}

function applyWorkspaceResponse(
  wsData,
  {
    preserveCamera = true,
    resetHidden = false,
    forceFilename = false,
    sessionOptions = undefined,
  } = {}
) {
  const nextWs = wsData ? { ...wsData, _deltaDirtyScene: false } : null;
  state.activeWorkspace = nextWs;
  if (nextWs) {
    session.attachWorkspace(nextWs, sessionOptions);
  }
  const constructs = nextWs?.scene?.constructs || [];
  state.editActiveConstructIndex = ui.populateEditConstructSelector(
    constructs,
    state.editActiveConstructIndex
  );
  state.editColorIndex = ui.populateEditColorSelector(
    nextWs?.scene?.palette,
    state.editColorIndex
  );
  syncEditChrome(forceFilename);
  syncSessionChrome();

  if (state.appMode === "edit") {
    displayEditScene(nextWs, {
      preserveCamera,
      resetHidden,
      craftKey: session.getActiveCraftKey(),
    });
  }
}

async function applyWorkspaceDeltaResponse(wsData, opSeq, epoch) {
  const prevWs = state.activeWorkspace;
  const prevScene = prevWs?.scene || null;
  const patch = wsData?.patch || null;
  const summary = wsData?.summary || prevScene?.summary || null;
  const constructs = Array.isArray(wsData?.constructs)
    ? wsData.constructs
    : prevScene?.constructs || [];

  // Fetch any newly referenced meshes before applying the GPU patch
  const newMeshGuids = Array.isArray(patch?.new_mesh_guids)
    ? patch.new_mesh_guids.filter((g) => typeof g === "string" && g.length > 0)
    : [];
  if (newMeshGuids.length > 0) {
    try {
      const meshRes = await fetchMeshBatch(newMeshGuids);
      if (opSeq !== state.editOpSeq || epoch !== state.catalogEpoch) return false;
      if (meshRes?.meshes && Object.keys(meshRes.meshes).length > 0) {
        viewport.addMeshGeometries(meshRes.meshes);
      }
    } catch {
      // Non-fatal: viewport falls back to box bucket for any uncached mesh GUID.
    }
    const existingSet = new Set(state.activeMeshGuids);
    for (const g of newMeshGuids) {
      if (!existingSet.has(g)) {
        existingSet.add(g);
        state.activeMeshGuids.push(g);
      }
    }
  }

  const nextBpId = `${wsData.workspace_id}_r${wsData.revision ?? 0}`;
  const mergedScene = prevScene
    ? {
        ...prevScene,
        blueprint_id: nextBpId,
        name: wsData.name || prevScene.name,
        summary: summary || prevScene.summary,
        constructs,
      }
    : {
        blueprint_id: nextBpId,
        name: wsData.name || "Workspace",
        summary: summary || {},
        constructs,
        palette: [],
      };

  const offEditMode = state.appMode !== "edit";
  const updatedWs = {
    ...wsData,
    scene: mergedScene,
    _deltaDirtyScene: !offEditMode,
    _needsFullReload: offEditMode || Boolean(prevWs?._needsFullReload),
  };
  state.activeWorkspace = updatedWs;
  session.attachWorkspace(updatedWs);

  state.editActiveConstructIndex = ui.populateEditConstructSelector(
    constructs,
    state.editActiveConstructIndex
  );
  syncEditChrome(false);
  syncSessionChrome();

  if (offEditMode) {
    if (state.appMode === "inspect") {
      enterInspectMode();
    }
    return true;
  }

  ui.renderConstructTree(
    constructs,
    state.hiddenEditConstructs,
    handleToggleConstruct
  );
  let sliceValueClamped = false;
  if (summary?.bounds_min && summary?.bounds_max) {
    sliceValueClamped = Boolean(
      slicer.updateBoundsOnly(summary.bounds_min, summary.bounds_max)
    );
    updateCutawayBounds(summary.bounds_min, summary.bounds_max, {
      recenter: false,
    });
  }

  const prevSelectedSlot = viewport.selectedInstanceIndex;
  const metrics = viewport.applyScenePatch(patch, summary, constructs);
  if (sliceValueClamped && slicer.getState().enabled) {
    const sliceState = slicer.getState();
    viewport.setSliceCameraMode(sliceState);
    const refreshed = viewport.applyVisibility(
      state.hiddenEditConstructs,
      slicer.getPredicate(),
      null
    );
    metrics.visibleCount = refreshed.visibleCount;
    metrics.totalCount = refreshed.totalCount;
  }
  syncViewportEditConfig();

  // Keep right-hand Inspector synchronized if the selected block was removed or mutated
  if (prevSelectedSlot !== null) {
    if (viewport.selectedInstanceIndex === null) {
      ui.clearInspector();
      dom.inspectorPane?.classList.remove("inspector-open");
    } else if (
      Array.isArray(patch?.updated?.instance_indices) &&
      patch.updated.instance_indices.includes(prevSelectedSlot)
    ) {
      const cIdx = viewport.constructIndices?.[prevSelectedSlot];
      const bIdx = viewport.blockIndices?.[prevSelectedSlot];
      if (
        Number.isInteger(cIdx) &&
        cIdx >= 0 &&
        Number.isInteger(bIdx) &&
        bIdx >= 0
      ) {
        handleSelectBlock(cIdx, bIdx, prevSelectedSlot);
      }
    }
  }
  ui.setStatusMetrics(
    metrics.visibleCount,
    metrics.totalCount,
    viewport.getCameraMode(),
    slicer.getState()
  );

  const totalBlocks = (
    summary?.total_blocks ?? metrics.totalCount ?? 0
  ).toLocaleString();
  const opLabel = wsData.last_op?.label || null;
  const skipped = Number(wsData.last_op?.skipped ?? 0);
  const opWarning =
    typeof wsData.last_op?.warning === "string" && wsData.last_op.warning.trim()
      ? wsData.last_op.warning.trim()
      : null;
  const skippedSuffix =
    skipped > 0 ? ` (${skipped.toLocaleString()} skipped due to collision)` : "";
  const warningSuffix = opWarning ? ` · ⚠ ${opWarning}` : "";
  const statusBase = opLabel
    ? `${opLabel}${skippedSuffix} · ${totalBlocks} blocks${warningSuffix}`
    : `Editing "${wsData.name || mergedScene.name || "Workspace"}" (${totalBlocks} blocks)`;
  ui.setStatus(statusBase, opWarning || skipped > 0 ? "warn" : "ok");
  if (opWarning) {
    ui.setEditRegionFeedback(opWarning, "warn");
  }
  return true;
}

function applyLoadedScene(
  sceneData,
  {
    sourceKind = null,
    sourceKey = null,
    resetHidden = true,
    discardWorkspace = false,
  } = {}
) {
  const resolvedKey =
    sourceKey || buildSourceKeyFromScene(sceneData, state.uploadedBlueprints);
  const resolvedKind =
    sourceKind || (resolvedKey?.startsWith("id:") ? "upload" : "path");
  const isDifferentCraft =
    Boolean(discardWorkspace) ||
    resolvedKey !== session.sourceKey ||
    session.sourceKind === "blank";

  state.activeScene = sceneData;
  session.setLoadedBlueprint(sceneData, {
    sourceKind: resolvedKind,
    sourceKey: resolvedKey,
    discardWorkspace: Boolean(discardWorkspace),
  });

  if (isDifferentCraft) {
    // Invalidate any in-flight diff/lint/edit requests for the previous craft
    state.diffLoadSeq += 1;
    state.lintLoadSeq += 1;
    state.editOpSeq += 1;
    state.editOpInFlight = false;
    if (dom.btnEditOpen) dom.btnEditOpen.disabled = false;
    if (dom.btnEditBlank) dom.btnEditBlank.disabled = false;
    if (dom.btnRunDiff) dom.btnRunDiff.disabled = false;
    if (dom.btnRunLint) dom.btnRunLint.disabled = false;

    state.activeWorkspace = null;
    state.activeDiff = null;
    state.activeLint = null;
    state.activeDiffSource = { kind: "blueprint", workspaceId: null };
    state.activeLintSource = { kind: "blueprint", workspaceId: null };
    state.editBoxCornerA = null;
    state.editBoxCornerB = null;
    ui.setEditRegionFeedback("");
    clearSymmetryOverlayAndState();
    clearBeamOptimizePreview();
    if (state.editTool === "stamp") {
      exitStampMode({ silent: true });
    }
    state.diffSelectorsTouched = false;
    state.lintTargetTouched = false;
    state.editSourceTouched = false;
  }

  refreshDiffSelectors(resolvedKey, state.diffTargetKey || null);
  refreshLintSelector(resolvedKey);
  refreshEditSourceSelector(resolvedKey);
  syncEditChrome(isDifferentCraft);
  syncSessionChrome();

  if (state.appMode === "inspect") {
    const inspectView = session.getInspectViewState();
    displayInspectScene(inspectView.scene || sceneData, resetHidden, {
      preserveCamera: !isDifferentCraft && session.shouldPreserveCameraForCraft(resolvedKey),
      isEdited: inspectView.isEdited,
      craftKey: inspectView.craftKey || resolvedKey,
    });
  }
}

async function enterInspectMode() {
  if (state.inspectReloadPending && state.lastLoadPath) {
    state.inspectReloadPending = false;
    displayInspectScene(null, false);
    const fallbackName = state.lastLoadPath.split(/[\\/]/).pop() || "blueprint";
    handleSelectBlueprintFile({ path: state.lastLoadPath, name: fallbackName });
    return;
  }

  const plan = session.resolveModeEntryPlan("inspect");
  if (plan.action === "sync_inspect_workspace" && plan.workspaceId) {
    const wsId = plan.workspaceId;
    const epoch = state.catalogEpoch;
    state.sceneLoadSeq += 1;
    const seq = state.sceneLoadSeq;
    ui.setStatus("Syncing live CAD edits for Inspect...", "info");
    try {
      const freshWs = await getEditorWorkspace(wsId, true);
      if (seq !== state.sceneLoadSeq || state.catalogEpoch !== epoch) return;
      if (state.activeWorkspace?.workspace_id !== wsId) return;
      const syncedWs = { ...freshWs, _deltaDirtyScene: false, _needsFullReload: false };
      state.activeWorkspace = syncedWs;
      session.attachWorkspace(syncedWs);
      syncEditChrome(false);
      syncSessionChrome();
      if (state.appMode === "inspect") {
        const inspectView = session.getInspectViewState();
        displayInspectScene(inspectView.scene, false, {
          preserveCamera: plan.preserveCamera,
          isEdited: inspectView.isEdited,
          craftKey: inspectView.craftKey,
        });
      }
    } catch (err) {
      if (seq !== state.sceneLoadSeq || state.catalogEpoch !== epoch) return;
      ui.setStatus(`Inspect sync failed: ${err?.message || err}`, "error");
    }
    return;
  }

  if (plan.action === "render_inspect") {
    displayInspectScene(plan.scene, false, {
      preserveCamera: plan.preserveCamera,
      isEdited: plan.isEdited,
      craftKey: plan.craftKey,
    });
  } else {
    displayInspectScene(null, false);
    ui.setStatus(
      "Inspect mode: choose a blueprint from the library or drop a file.",
      "info"
    );
  }
}

async function enterDiffMode() {
  const plan = session.resolveModeEntryPlan("diff", {
    alignOrigin: false,
    manualBaseKey: state.diffBaseKey,
    manualTargetKey: state.diffTargetKey,
  });
  syncSessionChrome();

  if (plan.action === "use_cached_diff") {
    state.diffLoadSeq += 1;
    if (dom.btnRunDiff) dom.btnRunDiff.disabled = false;
    state.activeDiff = plan.data;
    state.activeDiffSource = {
      kind: "workspace",
      workspaceId: session.workspace?.workspace_id || null,
    };
    state.diffColorMode = "diff";
    displayDiffScene(plan.data, false, {
      preserveCamera: plan.preserveCamera,
      craftKey: plan.craftKey,
    });
    return;
  }

  if (plan.action === "fetch_workspace_diff") {
    state.diffLoadSeq += 1;
    const seq = state.diffLoadSeq;
    const epoch = state.catalogEpoch;
    const expectedCraftKey = plan.craftKey;
    ui.setStatus("Computing live diff vs original...", "info");
    try {
      const diffData = await diffEditorWorkspace(plan.workspaceId, Boolean(plan.alignOrigin));
      if (
        seq !== state.diffLoadSeq ||
        epoch !== state.catalogEpoch ||
        session.getActiveCraftKey() !== expectedCraftKey ||
        state.activeWorkspace?.workspace_id !== plan.workspaceId
      ) {
        return;
      }
      session.recordDiffResult({
        key: plan.cacheKey,
        data: diffData,
        sourceKind: "workspace",
        workspaceId: plan.workspaceId,
        revision: plan.revision,
      });
      state.activeDiff = diffData;
      state.activeDiffSource = { kind: "workspace", workspaceId: plan.workspaceId };
      state.diffColorMode = "diff";
      if (state.appMode === "diff" && session.diffMode === "auto_workspace") {
        displayDiffScene(diffData, false, {
          preserveCamera: plan.preserveCamera,
          craftKey: plan.craftKey,
        });
      }
    } catch (err) {
      if (seq !== state.diffLoadSeq || epoch !== state.catalogEpoch) return;
      ui.setStatus(`Live CAD diff failed: ${err?.message || err}`, "error");
    }
    return;
  }

  // Manual A/B compare mode (cancel any in-flight workspace diff)
  state.diffLoadSeq += 1;
  if (dom.btnRunDiff) dom.btnRunDiff.disabled = false;
  let preferredBase = state.diffBaseKey || null;
  if (
    plan.preferredBaseKey &&
    (!preferredBase || (!plan.data && !state.diffSelectorsTouched))
  ) {
    preferredBase = plan.preferredBaseKey;
  }
  refreshDiffSelectors(preferredBase, state.diffTargetKey || null);

  if (plan.data) {
    state.activeDiff = plan.data;
    state.activeDiffSource = { kind: "blueprint", workspaceId: null };
    displayDiffScene(plan.data, false, { preserveCamera: false, craftKey: null });
  } else {
    state.activeDiff = null;
    state.activeDiffSource = { kind: "blueprint", workspaceId: null };
    displayDiffScene(null, false, { preserveCamera: false, craftKey: null });
    ui.setStatus(
      "Compare mode: choose Base (A) and Target (B), then click Compare.",
      "info"
    );
  }
}

async function enterLintMode() {
  const lintOptions = collectLintRequestOptions();
  if (!session.lintManualOverride) {
    const activeSel = getActiveInspectSelectionKey();
    if (activeSel) {
      refreshLintSelector(activeSel);
    } else {
      refreshLintSelector();
    }
  } else {
    refreshLintSelector();
  }

  const plan = session.resolveModeEntryPlan("lint", {
    lintOptions,
    manualLintTargetKey: dom.lintTargetSelect?.value || state.lintTargetKey,
  });
  syncSessionChrome();

  if (plan.action === "empty") {
    state.lintLoadSeq += 1;
    if (dom.btnRunLint) dom.btnRunLint.disabled = false;
    state.activeLint = null;
    displayLintScene(null, false, { preserveCamera: false, craftKey: null });
    ui.setStatus(
      "Lint mode: choose a blueprint and click Run Vulnerability Lint.",
      "info"
    );
    return;
  }

  if (plan.action === "use_cached_lint") {
    state.lintLoadSeq += 1;
    if (dom.btnRunLint) dom.btnRunLint.disabled = false;
    state.activeLint = plan.data;
    state.activeLintSource = plan.isWorkspace
      ? { kind: "workspace", workspaceId: session.workspace?.workspace_id || null }
      : { kind: "blueprint", workspaceId: null };
    state.lintColorMode = "lint";
    displayLintScene(plan.data, false, {
      preserveCamera: plan.preserveCamera,
      craftKey: plan.craftKey,
    });
    return;
  }

  if (plan.action === "fetch_workspace_lint") {
    state.lintLoadSeq += 1;
    const seq = state.lintLoadSeq;
    const epoch = state.catalogEpoch;
    const expectedCraftKey = plan.craftKey;
    if (dom.btnRunLint) dom.btnRunLint.disabled = true;
    ui.setStatus("Running incremental vulnerability lint on active craft...", "info");
    try {
      const lintData = await lintEditorWorkspace(plan.workspaceId, lintOptions);
      if (
        seq !== state.lintLoadSeq ||
        epoch !== state.catalogEpoch ||
        session.getActiveCraftKey() !== expectedCraftKey ||
        state.activeWorkspace?.workspace_id !== plan.workspaceId
      ) {
        return;
      }
      session.recordLintResult({
        key: plan.cacheKey,
        data: lintData,
        sourceKind: "workspace",
        workspaceId: plan.workspaceId,
        revision: plan.revision,
      });
      state.activeLint = lintData;
      state.activeLintSource = { kind: "workspace", workspaceId: plan.workspaceId };
      state.lintColorMode = "lint";
      state.selectedLintFindingId = null;
      state.selectedLintFinding = null;
      if (state.appMode === "lint") {
        displayLintScene(lintData, false, {
          preserveCamera: plan.preserveCamera,
          craftKey: plan.craftKey,
        });
      }
    } catch (err) {
      if (seq !== state.lintLoadSeq || epoch !== state.catalogEpoch) return;
      ui.setStatus(`Workspace lint failed: ${err?.message || err}`, "error");
    } finally {
      if (dom.btnRunLint && seq === state.lintLoadSeq) {
        dom.btnRunLint.disabled = false;
      }
    }
    return;
  }

  if (plan.action === "fetch_blueprint_lint") {
    state.lintLoadSeq += 1;
    const seq = state.lintLoadSeq;
    const epoch = state.catalogEpoch;
    const expectedCraftKey = plan.craftKey;
    if (dom.btnRunLint) dom.btnRunLint.disabled = true;
    ui.setStatus("Running vulnerability lint on active craft...", "info");
    try {
      let lintData;
      if (plan.blueprintId) {
        try {
          lintData = await runBlueprintLint({
            blueprint_id: plan.blueprintId,
            ...lintOptions,
          });
        } catch (idErr) {
          if (idErr?.status === 404 && plan.fallbackPath) {
            lintData = await runBlueprintLint({
              path: plan.fallbackPath,
              ...lintOptions,
            });
          } else {
            throw idErr;
          }
        }
      } else if (plan.fallbackPath) {
        lintData = await runBlueprintLint({
          path: plan.fallbackPath,
          ...lintOptions,
        });
      } else {
        throw new Error("No blueprint source available to audit.");
      }
      if (
        seq !== state.lintLoadSeq ||
        epoch !== state.catalogEpoch ||
        session.getActiveCraftKey() !== expectedCraftKey
      ) {
        return;
      }
      session.recordLintResult({
        key: plan.cacheKey,
        data: lintData,
        sourceKind: "blueprint",
        targetKey: plan.targetKey,
      });
      state.activeLint = lintData;
      state.activeLintSource = { kind: "blueprint", workspaceId: null };
      state.lintColorMode = "lint";
      state.selectedLintFindingId = null;
      state.selectedLintFinding = null;
      if (state.appMode === "lint") {
        displayLintScene(lintData, false, {
          preserveCamera: plan.preserveCamera,
          craftKey: plan.craftKey,
        });
      }
    } catch (err) {
      if (seq !== state.lintLoadSeq || epoch !== state.catalogEpoch) return;
      ui.setStatus(`Vulnerability lint failed: ${err?.message || err}`, "error");
    } finally {
      if (dom.btnRunLint && seq === state.lintLoadSeq) {
        dom.btnRunLint.disabled = false;
      }
    }
    return;
  }

  if (plan.action === "fetch_manual_lint") {
    await handleRunLint({ preserveCamera: plan.preserveCamera });
  }
}

async function enterEditMode() {
  const activeSel = getActiveInspectSelectionKey();
  refreshEditSourceSelector(activeSel || state.editSourceKey || null);
  if (state.editPaletteLoadedEpoch !== state.catalogEpoch) {
    loadEditPalette();
  }

  const plan = session.resolveModeEntryPlan("edit");
  syncSessionChrome();

  if (plan.action === "render_workspace" && state.activeWorkspace) {
    applyWorkspaceResponse(state.activeWorkspace, {
      preserveCamera: plan.preserveCamera,
      resetHidden: false,
      forceFilename: false,
    });
    return;
  }

  if (plan.action === "sync_workspace" && plan.workspaceId) {
    if (state.editOpInFlight) return;
    const wsId = plan.workspaceId;
    const epoch = state.catalogEpoch;
    state.editOpSeq += 1;
    const seq = state.editOpSeq;
    state.editOpInFlight = true;
    ui.setStatus("Syncing editor workspace...", "info");
    try {
      const freshWs = await getEditorWorkspace(wsId, true);
      if (seq !== state.editOpSeq || state.catalogEpoch !== epoch) return;
      if (state.activeWorkspace?.workspace_id !== wsId) return;
      applyWorkspaceResponse(freshWs, {
        preserveCamera: plan.preserveCamera,
        resetHidden: false,
        forceFilename: false,
      });
    } catch (err) {
      if (seq !== state.editOpSeq || state.catalogEpoch !== epoch) return;
      ui.setStatus(`Workspace sync failed: ${err?.message || err}`, "error");
    } finally {
      if (seq === state.editOpSeq) {
        state.editOpInFlight = false;
      }
    }
    return;
  }

  if (plan.action === "auto_open_workspace") {
    if (state.editOpInFlight) return;
    const expectedCraftKey = plan.craftKey;
    const capturedSourceKind = session.sourceKind;
    const capturedSourceKey = session.sourceKey;
    const capturedBaseScene = session.baseScene;
    state.editOpSeq += 1;
    const seq = state.editOpSeq;
    const epoch = state.catalogEpoch;
    state.editOpInFlight = true;
    if (dom.btnEditOpen) dom.btnEditOpen.disabled = true;
    if (dom.btnEditBlank) dom.btnEditBlank.disabled = true;
    ui.setStatus("Opening active craft in CAD editor...", "info");
    try {
      let wsData;
      if (plan.blueprintId) {
        try {
          wsData = await openEditorWorkspace({
            blueprint_id: plan.blueprintId,
            blank: false,
            include_instances: true,
          });
        } catch (idErr) {
          if (idErr?.status === 404 && plan.fallbackPath) {
            wsData = await openEditorWorkspace({
              path: plan.fallbackPath,
              blank: false,
              include_instances: true,
            });
          } else {
            throw idErr;
          }
        }
      } else if (plan.fallbackPath) {
        wsData = await openEditorWorkspace({
          path: plan.fallbackPath,
          blank: false,
          include_instances: true,
        });
      } else {
        throw new Error("No blueprint source available to open.");
      }
      if (
        seq !== state.editOpSeq ||
        epoch !== state.catalogEpoch ||
        session.getActiveCraftKey() !== expectedCraftKey
      ) {
        return;
      }
      state.editActiveConstructIndex = 0;
      state.editBoxCornerA = null;
      state.editBoxCornerB = null;
      ui.setEditRegionFeedback("");
      applyWorkspaceResponse(wsData, {
        preserveCamera: plan.preserveCamera,
        resetHidden: false,
        forceFilename: true,
        sessionOptions: {
          sourceKind: capturedSourceKind,
          sourceKey: capturedSourceKey,
          baseScene: capturedBaseScene,
        },
      });
    } catch (err) {
      if (seq !== state.editOpSeq || epoch !== state.catalogEpoch) return;
      ui.setStatus(`Failed to open editor workspace: ${err?.message || err}`, "error");
    } finally {
      if (seq === state.editOpSeq) {
        state.editOpInFlight = false;
        if (dom.btnEditOpen) dom.btnEditOpen.disabled = false;
        if (dom.btnEditBlank) dom.btnEditBlank.disabled = false;
      }
    }
    return;
  }

  displayEditScene(null, { preserveCamera: false, resetHidden: false });
  ui.setStatus(
    "Edit mode: open a blueprint copy or start a New Blank craft.",
    "info"
  );
}

function setAppMode(mode, { skipEnter = false } = {}) {
  const nextMode =
    mode === "diff"
      ? "diff"
      : mode === "lint"
        ? "lint"
        : mode === "edit"
          ? "edit"
          : "inspect";
  if (state.appMode === nextMode) return;

  if (state.lintAutoRerunTimer !== null) {
    clearTimeout(state.lintAutoRerunTimer);
    state.lintAutoRerunTimer = null;
  }

  if (state.appMode === "edit" && nextMode !== "edit") {
    if (state.activeWorkspace?._deltaDirtyScene && state.activeWorkspace.scene) {
      state.activeWorkspace.scene.instances = viewport.exportInstancesSnapshot();
      state.activeWorkspace._deltaDirtyScene = false;
    }
    viewport.setEditConfig({ active: false });
  }

  state.appMode = nextMode;
  if (dom.sidebarLeft) {
    dom.sidebarLeft.scrollTop = 0;
  }
  syncModeChrome();
  if (skipEnter) return;

  if (nextMode === "diff") {
    enterDiffMode();
  } else if (nextMode === "lint") {
    enterLintMode();
  } else if (nextMode === "edit") {
    enterEditMode();
  } else {
    enterInspectMode();
  }
}

function handleToggleConstruct(constructIndex, visible) {
  const hiddenSet =
    state.appMode === "diff"
      ? state.hiddenDiffConstructs
      : state.appMode === "lint"
        ? state.hiddenLintConstructs
        : state.appMode === "edit"
          ? state.hiddenEditConstructs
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
  const nextKey = `path:${file.path}`;
  const isReloadingDirtySameCraft =
    nextKey === session.sourceKey && session.hasDirtyWorkspace();
  const confirmed = await confirmDiscardDirtyIfNeeded(
    nextKey,
    isReloadingDirtySameCraft
      ? `a fresh copy of "${file.name || file.path}"`
      : `"${file.name || file.path}"`,
    { force: isReloadingDirtySameCraft }
  );
  if (!confirmed) return;

  state.sceneLoadSeq += 1;
  const seq = state.sceneLoadSeq;
  const epoch = state.catalogEpoch;

  ui.setStatus(`Loading "${file.name}"...`, "info");
  try {
    const sceneData = await loadBlueprintByPath(file.path);
    if (seq !== state.sceneLoadSeq || epoch !== state.catalogEpoch) return;
    state.lastLoadPath = file.path;
    state.lastUploadFile = null;
    applyLoadedScene(sceneData, {
      sourceKind: "path",
      sourceKey: nextKey,
      discardWorkspace: isReloadingDirtySameCraft,
    });
  } catch (err) {
    if (seq !== state.sceneLoadSeq || epoch !== state.catalogEpoch) return;
    ui.setStatus(`Failed to load "${file.name}": ${err?.message || err}`, "error");
  }
}

async function handleUploadFile(file) {
  if (!file) return;
  const isManualDiffDrop =
    state.appMode === "diff" &&
    (session.diffMode === "manual_ab" || !session.hasDirtyWorkspace());
  if (!isManualDiffDrop) {
    const confirmed = await confirmDiscardDirtyIfNeeded(
      `__upload__:${file.name}`,
      `uploaded file "${file.name}"`
    );
    if (!confirmed) return;
  }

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

    if (isManualDiffDrop) {
      if (!state.diffBaseKey) {
        refreshDiffSelectors(uploadedKey, state.diffTargetKey || null);
      } else {
        refreshDiffSelectors(state.diffBaseKey, uploadedKey);
      }
      refreshLintSelector();
      refreshEditSourceSelector();
      state.diffSelectorsTouched = true;
      ui.setStatus(
        `Uploaded "${sceneData.name || file.name}" - available in Compare selectors.`,
        "ok"
      );
      return;
    }

    if (seq !== state.sceneLoadSeq) return;
    state.lastLoadPath = null;
    state.lastUploadFile = file;
    state.inspectReloadPending = false;
    applyLoadedScene(sceneData, { sourceKind: "upload", sourceKey: uploadedKey });

    if (state.appMode === "lint") {
      enterLintMode();
    } else if (state.appMode === "edit") {
      enterEditMode();
    } else if (state.appMode === "diff") {
      enterDiffMode();
    }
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

  const alignOrigin = dom.diffAlignOrigin
    ? Boolean(dom.diffAlignOrigin.checked)
    : true;
  const cacheKey = buildManualDiffCacheKey(baseKey, targetKey, alignOrigin);

  session.setDiffMode("manual_ab");
  syncSessionChrome();

  state.diffLoadSeq += 1;
  const seq = state.diffLoadSeq;
  const epoch = state.catalogEpoch;
  const btn = dom.btnRunDiff;
  if (btn) btn.disabled = true;

  ui.setStatus("Running blueprint comparison...", "info");
  try {
    const diffData = await runBlueprintDiff({
      base_path: baseSel.path,
      base_blueprint_id: baseSel.blueprint_id,
      target_path: targetSel.path,
      target_blueprint_id: targetSel.blueprint_id,
      align_origin: alignOrigin,
    });
    if (seq !== state.diffLoadSeq || epoch !== state.catalogEpoch) return;

    session.recordDiffResult({
      key: cacheKey,
      data: diffData,
      sourceKind: "manual",
    });
    state.activeDiff = diffData;
    state.activeDiffSource = { kind: "blueprint", workspaceId: null };
    state.hiddenDiffConstructs = new Set();
    state.diffColorMode = "diff";
    if (state.appMode === "diff") {
      displayDiffScene(diffData, true, { preserveCamera: false, craftKey: null });
    }
  } catch (err) {
    if (seq !== state.diffLoadSeq || epoch !== state.catalogEpoch) return;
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
      enterLintMode();
    }
  }, 160);
}

async function rerunWorkspaceLintInPlace() {
  const ws = state.activeWorkspace;
  if (!ws?.workspace_id) return;
  const lintOptions = collectLintRequestOptions();
  const cacheKey = buildWorkspaceLintCacheKey(ws.workspace_id, ws.revision, lintOptions);
  const craftKey = session.getActiveCraftKey();
  state.lintLoadSeq += 1;
  const seq = state.lintLoadSeq;
  const epoch = state.catalogEpoch;
  ui.setStatus("Re-running workspace vulnerability lint...", "info");
  try {
    const lintData = await lintEditorWorkspace(ws.workspace_id, lintOptions);
    if (seq !== state.lintLoadSeq || epoch !== state.catalogEpoch) return;
    session.recordLintResult({
      key: cacheKey,
      data: lintData,
      sourceKind: "workspace",
      workspaceId: ws.workspace_id,
      revision: ws.revision,
    });
    state.activeLint = lintData;
    state.activeLintSource = { kind: "workspace", workspaceId: ws.workspace_id };
    state.hiddenLintConstructs = new Set();
    state.lintColorMode = "lint";
    state.selectedLintFindingId = null;
    state.selectedLintFinding = null;
    if (state.appMode === "lint") {
      displayLintScene(lintData, false, {
        preserveCamera: session.shouldPreserveCameraForCraft(craftKey),
        craftKey,
      });
    }
  } catch (err) {
    if (seq !== state.lintLoadSeq || epoch !== state.catalogEpoch) return;
    ui.setStatus(`Workspace lint failed: ${err?.message || err}`, "error");
  }
}

async function rerunWorkspaceDiffInPlace() {
  const ws = state.activeWorkspace;
  if (!ws?.workspace_id) return;
  const alignOrigin = dom.diffAlignOrigin
    ? Boolean(dom.diffAlignOrigin.checked)
    : false;
  const cacheKey = buildWorkspaceDiffCacheKey(ws.workspace_id, ws.revision, alignOrigin);
  const craftKey = session.getActiveCraftKey();
  state.diffLoadSeq += 1;
  const seq = state.diffLoadSeq;
  const epoch = state.catalogEpoch;
  ui.setStatus("Re-running workspace diff vs original...", "info");
  try {
    const diffData = await diffEditorWorkspace(ws.workspace_id, alignOrigin);
    if (
      seq !== state.diffLoadSeq ||
      epoch !== state.catalogEpoch ||
      state.activeWorkspace?.workspace_id !== ws.workspace_id
    ) {
      return;
    }
    session.recordDiffResult({
      key: cacheKey,
      data: diffData,
      sourceKind: "workspace",
      workspaceId: ws.workspace_id,
      revision: ws.revision,
    });
    state.activeDiff = diffData;
    state.activeDiffSource = { kind: "workspace", workspaceId: ws.workspace_id };
    state.hiddenDiffConstructs = new Set();
    state.diffColorMode = "diff";
    if (state.appMode === "diff") {
      displayDiffScene(diffData, false, {
        preserveCamera: session.shouldPreserveCameraForCraft(craftKey),
        craftKey,
      });
    }
  } catch (err) {
    if (seq !== state.diffLoadSeq || epoch !== state.catalogEpoch) return;
    ui.setStatus(`Workspace diff failed: ${err?.message || err}`, "error");
  }
}

async function handleRunLint({ preserveCamera = null } = {}) {
  if (state.lintAutoRerunTimer !== null) {
    clearTimeout(state.lintAutoRerunTimer);
    state.lintAutoRerunTimer = null;
  }

  const targetKey = dom.lintTargetSelect?.value || state.lintTargetKey;
  state.lintTargetKey = targetKey;

  const isSameCleanActive =
    !session.hasDirtyWorkspace() &&
    session.sourceKind !== "blank" &&
    targetKey &&
    targetKey === session.sourceKey;

  if (state.lintTargetTouched && !isSameCleanActive && session.getActiveCraftKey()) {
    session.setLintManualOverride(true);
  } else if (!session.lintManualOverride) {
    session.setLintManualOverride(false);
  }
  syncSessionChrome();

  // If user clicked Run Vulnerability Lint without overriding and has an active workspace, audit workspace!
  if (!session.lintManualOverride && state.activeWorkspace?.workspace_id) {
    await rerunWorkspaceLintInPlace();
    return;
  }

  state.activeLintSource = { kind: "blueprint", workspaceId: null };
  const targetSel = parseDiffSelection(targetKey);
  if (!targetSel) {
    ui.setStatus("Select a blueprint to run vulnerability lint.", "warn");
    return;
  }

  const lintOptions = collectLintRequestOptions();
  const cacheKey = buildBlueprintLintCacheKey(targetKey, lintOptions);
  const shouldPreserve =
    preserveCamera !== null
      ? Boolean(preserveCamera)
      : session.shouldPreserveCameraForCraft(targetKey);

  state.lintLoadSeq += 1;
  const seq = state.lintLoadSeq;
  const epoch = state.catalogEpoch;
  const btn = dom.btnRunLint;
  if (btn) btn.disabled = true;

  ui.setStatus("Running vulnerability lint...", "info");
  try {
    const lintData = await runBlueprintLint({
      path: targetSel.path,
      blueprint_id: targetSel.blueprint_id,
      ...lintOptions,
    });
    if (seq !== state.lintLoadSeq || epoch !== state.catalogEpoch) return;

    session.recordLintResult({
      key: cacheKey,
      data: lintData,
      sourceKind: "blueprint",
      targetKey,
    });
    state.activeLint = lintData;
    state.hiddenLintConstructs = new Set();
    state.lintColorMode = "lint";
    state.selectedLintFindingId = null;
    state.selectedLintFinding = null;
    if (state.appMode === "lint") {
      displayLintScene(lintData, !shouldPreserve, {
        preserveCamera: shouldPreserve,
        craftKey: targetKey,
      });
    }
  } catch (err) {
    if (seq !== state.lintLoadSeq || epoch !== state.catalogEpoch) return;
    ui.setStatus(`Vulnerability lint failed: ${err?.message || err}`, "error");
  } finally {
    if (btn && seq === state.lintLoadSeq) {
      btn.disabled = false;
    }
  }
}

async function handleOpenEditCopy() {
  if (state.editOpInFlight) return;
  const sourceKey = dom.editSourceSelect?.value || state.editSourceKey;
  state.editSourceKey = sourceKey;
  const sel = parseDiffSelection(sourceKey);
  if (!sel) {
    ui.setStatus("Select a blueprint to open in the CAD editor.", "warn");
    return;
  }

  const selLabel =
    dom.editSourceSelect?.selectedOptions?.[0]?.textContent || sourceKey;
  const confirmed = await confirmDiscardDirtyIfNeeded(
    sourceKey,
    `a fresh copy of "${selLabel}"`,
    { force: true }
  );
  if (!confirmed) return;

  state.editOpSeq += 1;
  const seq = state.editOpSeq;
  const epoch = state.catalogEpoch;
  state.editOpInFlight = true;
  if (dom.btnEditOpen) dom.btnEditOpen.disabled = true;
  if (dom.btnEditBlank) dom.btnEditBlank.disabled = true;

  ui.setStatus("Opening editable copy...", "info");
  try {
    const wsData = await openEditorWorkspace({
      path: sel.path,
      blueprint_id: sel.blueprint_id,
      blank: false,
      include_instances: true,
    });
    if (seq !== state.editOpSeq || epoch !== state.catalogEpoch) return;
    const isSameSource = sourceKey === session.sourceKey;
    state.editActiveConstructIndex = 0;
    state.editBoxCornerA = null;
    state.editBoxCornerB = null;
    ui.setEditRegionFeedback("");
    clearSymmetryOverlayAndState();
    clearBeamOptimizePreview();
    if (sel.path) {
      state.lastLoadPath = sel.path;
      state.lastUploadFile = null;
    }
    if (!isSameSource) {
      state.activeScene = wsData.scene || null;
      state.activeDiff = null;
      state.activeLint = null;
    }
    applyWorkspaceResponse(wsData, {
      preserveCamera: isSameSource && session.shouldPreserveCameraForCraft(sourceKey),
      resetHidden: !isSameSource,
      forceFilename: true,
      sessionOptions: {
        sourceKind: sourceKey.startsWith("id:") ? "upload" : "path",
        sourceKey,
        baseScene: isSameSource ? session.baseScene : wsData.scene || null,
      },
    });
    refreshDiffSelectors(sourceKey, state.diffTargetKey || null);
    refreshLintSelector(sourceKey);
    refreshEditSourceSelector(sourceKey);
  } catch (err) {
    if (seq !== state.editOpSeq || epoch !== state.catalogEpoch) return;
    ui.setStatus(`Failed to open editor copy: ${err?.message || err}`, "error");
  } finally {
    if (seq === state.editOpSeq) {
      state.editOpInFlight = false;
      if (dom.btnEditOpen) dom.btnEditOpen.disabled = false;
      if (dom.btnEditBlank) dom.btnEditBlank.disabled = false;
    }
  }
}

async function handleNewBlankWorkspace() {
  if (state.editOpInFlight) return;
  const confirmed = await confirmDiscardDirtyIfNeeded(
    "__blank__",
    "a New Blank craft"
  );
  if (!confirmed) return;

  state.editOpSeq += 1;
  const seq = state.editOpSeq;
  const epoch = state.catalogEpoch;
  state.editOpInFlight = true;
  if (dom.btnEditOpen) dom.btnEditOpen.disabled = true;
  if (dom.btnEditBlank) dom.btnEditBlank.disabled = true;

  ui.setStatus("Creating blank CAD workspace...", "info");
  try {
    const wsData = await openEditorWorkspace({
      blank: true,
      name: "New Blueprint",
      include_instances: true,
    });
    if (seq !== state.editOpSeq || epoch !== state.catalogEpoch) return;
    state.editActiveConstructIndex = 0;
    state.editBoxCornerA = null;
    state.editBoxCornerB = null;
    state.activeScene = null;
    state.activeDiff = null;
    state.activeLint = null;
    state.lastLoadPath = null;
    state.lastUploadFile = null;
    ui.setEditRegionFeedback("");
    clearSymmetryOverlayAndState();
    clearBeamOptimizePreview();
    applyWorkspaceResponse(wsData, {
      preserveCamera: false,
      resetHidden: true,
      forceFilename: true,
      sessionOptions: { sourceKind: "blank" },
    });
  } catch (err) {
    if (seq !== state.editOpSeq || epoch !== state.catalogEpoch) return;
    ui.setStatus(`Failed to create blank craft: ${err?.message || err}`, "error");
  } finally {
    if (seq === state.editOpSeq) {
      state.editOpInFlight = false;
      if (dom.btnEditOpen) dom.btnEditOpen.disabled = false;
      if (dom.btnEditBlank) dom.btnEditBlank.disabled = false;
    }
  }
}

async function executeEditorOp(op, { onError = null } = {}) {
  if (state.editOpInFlight) return null;
  const ws = state.activeWorkspace;
  if (!ws?.workspace_id) {
    const msg = "Open a blueprint copy or New Blank craft first.";
    ui.setStatus(msg, "warn");
    if (typeof onError === "function") onError(msg, null);
    return null;
  }

  state.editOpSeq += 1;
  const seq = state.editOpSeq;
  const epoch = state.catalogEpoch;
  state.editOpInFlight = true;

  try {
    const wsData = await applyEditorOp(ws.workspace_id, op, true, "delta");
    if (seq !== state.editOpSeq || epoch !== state.catalogEpoch) return null;
    clearBeamOptimizePreview();
    if (state.symOverlayActive) {
      clearSymmetryOverlayAndState();
    }
    if (wsData?.response_mode === "delta" && wsData.patch) {
      await applyWorkspaceDeltaResponse(wsData, seq, epoch);
    } else {
      applyWorkspaceResponse(wsData, {
        preserveCamera: true,
        resetHidden: false,
        forceFilename: false,
      });
    }
    return wsData;
  } catch (err) {
    if (seq !== state.editOpSeq || epoch !== state.catalogEpoch) return null;
    const errMsg = err?.message || String(err);
    ui.setStatus(`Edit failed: ${errMsg}`, "error");
    if (typeof onError === "function") onError(errMsg, err);
    return null;
  } finally {
    if (seq === state.editOpSeq) {
      state.editOpInFlight = false;
    }
  }
}

async function handleEditUndo() {
  if (state.editOpInFlight) return;
  const ws = state.activeWorkspace;
  if (!ws?.workspace_id || !ws.can_undo) return;

  state.editOpSeq += 1;
  const seq = state.editOpSeq;
  const epoch = state.catalogEpoch;
  state.editOpInFlight = true;
  if (dom.btnEditUndo) dom.btnEditUndo.disabled = true;

  try {
    const wsData = await undoEditorWorkspace(ws.workspace_id, true, "delta");
    if (seq !== state.editOpSeq || epoch !== state.catalogEpoch) return;
    ui.setEditRegionFeedback("");
    clearBeamOptimizePreview();
    if (state.symOverlayActive) {
      clearSymmetryOverlayAndState();
    }
    if (wsData?.response_mode === "delta" && wsData.patch) {
      await applyWorkspaceDeltaResponse(wsData, seq, epoch);
    } else {
      applyWorkspaceResponse(wsData, {
        preserveCamera: true,
        resetHidden: false,
        forceFilename: false,
      });
    }
  } catch (err) {
    if (seq !== state.editOpSeq || epoch !== state.catalogEpoch) return;
    ui.setStatus(`Undo failed: ${err?.message || err}`, "error");
  } finally {
    if (seq === state.editOpSeq) {
      state.editOpInFlight = false;
    }
    syncEditChrome(false);
  }
}

async function handleEditRedo() {
  if (state.editOpInFlight) return;
  const ws = state.activeWorkspace;
  if (!ws?.workspace_id || !ws.can_redo) return;

  state.editOpSeq += 1;
  const seq = state.editOpSeq;
  const epoch = state.catalogEpoch;
  state.editOpInFlight = true;
  if (dom.btnEditRedo) dom.btnEditRedo.disabled = true;

  try {
    const wsData = await redoEditorWorkspace(ws.workspace_id, true, "delta");
    if (seq !== state.editOpSeq || epoch !== state.catalogEpoch) return;
    ui.setEditRegionFeedback("");
    clearBeamOptimizePreview();
    if (state.symOverlayActive) {
      clearSymmetryOverlayAndState();
    }
    if (wsData?.response_mode === "delta" && wsData.patch) {
      await applyWorkspaceDeltaResponse(wsData, seq, epoch);
    } else {
      applyWorkspaceResponse(wsData, {
        preserveCamera: true,
        resetHidden: false,
        forceFilename: false,
      });
    }
  } catch (err) {
    if (seq !== state.editOpSeq || epoch !== state.catalogEpoch) return;
    ui.setStatus(`Redo failed: ${err?.message || err}`, "error");
  } finally {
    if (seq === state.editOpSeq) {
      state.editOpInFlight = false;
    }
    syncEditChrome(false);
  }
}

async function handleEditClick(info) {
  if (state.appMode !== "edit" || !info) return;
  const ws = state.activeWorkspace;
  if (!ws?.workspace_id) {
    ui.setStatus("Open a blueprint copy or start a New Blank craft first.", "warn");
    return;
  }

  const { tool, constructIndex, blockIndex, hitPosition, placePosition } = info;
  const mirror = getEditMirrorPayload();

  if (tool === "stamp") {
    await handleStampPrefabClick(info);
    return;
  }

  if (tool === "place") {
    if (!state.editSelectedBlock?.guid) {
      ui.setStatus("Choose a block from the palette first.", "warn");
      return;
    }
    if (!Array.isArray(placePosition)) return;
    await executeEditorOp({
      type: "place_blocks",
      construct_index: state.editActiveConstructIndex,
      blocks: [
        {
          guid: state.editSelectedBlock.guid,
          position: placePosition,
          rotation_index: state.editRotationIndex,
          color_index: state.editColorIndex,
        },
      ],
      overwrite: Boolean(state.editOverwrite),
      mirror,
    });
    return;
  }

  if (tool === "delete") {
    if (constructIndex === null || blockIndex === null) return;
    await executeEditorOp({
      type: "delete_blocks",
      construct_index: constructIndex,
      block_indices: [blockIndex],
      mirror,
    });
    return;
  }

  if (tool === "paint") {
    if (constructIndex === null || blockIndex === null) return;
    await executeEditorOp({
      type: "paint_region",
      construct_index: constructIndex,
      color_index: state.editColorIndex,
      block_indices: [blockIndex],
      mirror,
    });
    return;
  }

  if (tool === "eyedropper") {
    const bpId = ws.scene?.blueprint_id;
    if (constructIndex === null || blockIndex === null || !bpId) return;
    state.detailLoadSeq += 1;
    const seq = state.detailLoadSeq;
    try {
      const detail = await getBlockDetail(bpId, constructIndex, blockIndex);
      if (seq !== state.detailLoadSeq || state.appMode !== "edit") return;
      if (Number.isInteger(detail.construct_index)) {
        const prevConstructIndex = state.editActiveConstructIndex;
        state.editActiveConstructIndex = ui.populateEditConstructSelector(
          ws.scene?.constructs || [],
          detail.construct_index
        );
        if (state.editActiveConstructIndex !== prevConstructIndex) {
          if (state.symOverlayActive) {
            clearSymmetryOverlayAndState();
          }
          clearBeamOptimizePreview();
        }
      }
      if (Number.isInteger(detail.rotation_index)) {
        state.editRotationIndex = detail.rotation_index;
      }
      if (Number.isInteger(detail.color_index)) {
        state.editColorIndex = ui.populateEditColorSelector(
          ws.scene?.palette,
          detail.color_index
        );
      }
      if (detail.guid) {
        let matched = resolveBlockItemByGuid(detail.guid);
        if (!matched) {
          try {
            const palRes = await getCatalogPalette({ guids: [detail.guid] });
            if (seq !== state.detailLoadSeq || state.appMode !== "edit") return;
            if (Array.isArray(palRes?.items) && palRes.items.length > 0) {
              matched = palRes.items[0];
              hotbarManager.registerItems([matched]);
            }
          } catch {
            // Fall back to block detail fields below if catalog hydration fails
          }
        }
        const sn = Array.isArray(detail.size_neg) ? detail.size_neg : [0, 0, 0];
        const sp = Array.isArray(detail.size_pos) ? detail.size_pos : [0, 0, 0];
        const pickedItem = matched || {
          guid: detail.guid,
          display_name: detail.display_name || detail.guid,
          category: detail.category || "",
          category_label: detail.category_label || "",
          material_group: detail.material_group || "",
          cost: detail.cost ?? 0,
          weight: detail.weight ?? 0,
          health: detail.health ?? 0,
          armour_class: detail.armour_class ?? 0,
          size_neg: sn,
          size_pos: sp,
          extents: [
            Math.abs(sn[0]) + Math.abs(sp[0]) + 1,
            Math.abs(sn[1]) + Math.abs(sp[1]) + 1,
            Math.abs(sn[2]) + Math.abs(sp[2]) + 1,
          ],
          mesh_guid: detail.mesh_guid || null,
          mirror_lateral_guid: detail.mirror_lateral_guid || null,
          mirror_vertical_guid: detail.mirror_vertical_guid || null,
        };
        selectEditBlock(pickedItem);
      }
      syncEditChrome(false);
      syncViewportEditConfig();
      ui.setStatus(
        `Picked "${detail.display_name || detail.guid}" (BLR ${state.editRotationIndex}, Color #${state.editColorIndex})`,
        "ok"
      );
    } catch (err) {
      if (seq !== state.detailLoadSeq) return;
      ui.setStatus(`Eyedropper failed: ${err?.message || err}`, "error");
    }
    return;
  }

  if (
    tool === "box_select" ||
    tool === "box_fill" ||
    tool === "box_hollow" ||
    tool === "box_delete"
  ) {
    const corner =
      tool === "box_delete" || tool === "box_select"
        ? hitPosition || placePosition
        : placePosition || hitPosition;
    if (!Array.isArray(corner)) return;

    if (!state.editBoxCornerA || (state.editBoxCornerA && state.editBoxCornerB)) {
      state.editBoxCornerA = corner.slice(0, 3);
      state.editBoxCornerB = null;
      syncEditChrome(false);
      syncViewportEditConfig();
      ui.setStatus(
        `Box corner A set at (${corner[0]}, ${corner[1]}, ${corner[2]}). Click corner B or press Escape to clear.`,
        "info"
      );
      return;
    }

    const cornerA = state.editBoxCornerA;
    const cornerB = corner.slice(0, 3);
    state.editBoxCornerB = cornerB;
    syncEditChrome(false);
    syncViewportEditConfig();

    const minPos = [
      Math.min(cornerA[0], cornerB[0]),
      Math.min(cornerA[1], cornerB[1]),
      Math.min(cornerA[2], cornerB[2]),
    ];
    const maxPos = [
      Math.max(cornerA[0], cornerB[0]),
      Math.max(cornerA[1], cornerB[1]),
      Math.max(cornerA[2], cornerB[2]),
    ];

    if (tool === "box_select") {
      ui.setEditRegionFeedback("");
      ui.setStatus(
        `Box selected (${minPos[0]}, ${minPos[1]}, ${minPos[2]})..(${maxPos[0]}, ${maxPos[1]}, ${maxPos[2]}). Ready to Move, Copy, or Refit.`,
        "ok"
      );
      return;
    }

    if (tool === "box_delete") {
      await executeEditorOp({
        type: "delete_region",
        construct_index: state.editActiveConstructIndex,
        min_pos: minPos,
        max_pos: maxPos,
        mirror,
      });
      syncEditChrome(false);
      syncViewportEditConfig();
      syncSelectionBoxPanel();
      return;
    }

    if (!state.editSelectedBlock?.guid) {
      ui.setStatus("Choose a block from the palette to fill the box.", "warn");
      return;
    }

    await executeEditorOp({
      type: "fill_box",
      construct_index: state.editActiveConstructIndex,
      min_pos: minPos,
      max_pos: maxPos,
      guid: state.editSelectedBlock.guid,
      rotation_index: state.editRotationIndex,
      color_index: state.editColorIndex,
      overwrite: Boolean(state.editOverwrite),
      hollow: tool === "box_hollow",
      mirror,
    });
  }
}

async function handleEditStroke(info) {
  if (state.appMode !== "edit" || !info) return;
  const ws = state.activeWorkspace;
  if (!ws?.workspace_id) {
    ui.setStatus("Open a blueprint copy or start a New Blank craft first.", "warn");
    return;
  }

  const mirror = getEditMirrorPayload();

  if (info.tool === "place") {
    if (!state.editSelectedBlock?.guid) {
      ui.setStatus("Choose a block from the palette first.", "warn");
      return;
    }
    const positions = Array.isArray(info.positions) ? info.positions : [];
    if (positions.length === 0) return;
    await executeEditorOp({
      type: "place_blocks",
      construct_index: Number.isInteger(info.constructIndex)
        ? info.constructIndex
        : state.editActiveConstructIndex,
      blocks: positions.map((pos) => ({
        guid: state.editSelectedBlock.guid,
        position: pos,
        rotation_index: state.editRotationIndex,
        color_index: state.editColorIndex,
      })),
      overwrite: Boolean(state.editOverwrite),
      mirror,
    });
    return;
  }

  if (info.tool === "delete") {
    const blockIndices = Array.isArray(info.blockIndices)
      ? info.blockIndices
      : [];
    if (blockIndices.length === 0 || !Number.isInteger(info.constructIndex)) {
      return;
    }
    await executeEditorOp({
      type: "delete_blocks",
      construct_index: info.constructIndex,
      block_indices: blockIndices,
      mirror,
    });
    return;
  }

  if (info.tool === "paint") {
    const blockIndices = Array.isArray(info.blockIndices)
      ? info.blockIndices
      : [];
    if (blockIndices.length === 0 || !Number.isInteger(info.constructIndex)) {
      return;
    }
    await executeEditorOp({
      type: "paint_region",
      construct_index: info.constructIndex,
      color_index: state.editColorIndex,
      block_indices: blockIndices,
      mirror,
    });
  }
}

async function handleEditRegionTransform(opType) {
  const ws = state.activeWorkspace;
  if (!ws?.workspace_id) {
    const msg = "Open a blueprint copy or New Blank craft first.";
    ui.setStatus(msg, "warn");
    ui.setEditRegionFeedback(msg, "warn");
    return;
  }

  if (!state.editBoxCornerA || !state.editBoxCornerB) {
    const msg = "Select a 2-corner box first using the Box Select (2-click) tool.";
    ui.setStatus(msg, "warn");
    ui.setEditRegionFeedback(msg, "warn");
    return;
  }

  const strDx = String(dom.editRegionDx?.value ?? "").trim();
  const strDy = String(dom.editRegionDy?.value ?? "").trim();
  const strDz = String(dom.editRegionDz?.value ?? "").trim();
  const rawDx = Number(strDx);
  const rawDy = Number(strDy);
  const rawDz = Number(strDz);
  if (
    !strDx ||
    !strDy ||
    !strDz ||
    !Number.isFinite(rawDx) ||
    !Number.isFinite(rawDy) ||
    !Number.isFinite(rawDz) ||
    !Number.isInteger(rawDx) ||
    !Number.isInteger(rawDy) ||
    !Number.isInteger(rawDz)
  ) {
    const msg = "Offset values (dX, dY, dZ) must be finite integers.";
    ui.setStatus(msg, "warn");
    ui.setEditRegionFeedback(msg, "warn");
    return;
  }

  const offset = [rawDx, rawDy, rawDz];
  if (offset[0] === 0 && offset[1] === 0 && offset[2] === 0) {
    const msg = "Offset is (0, 0, 0); enter a non-zero dX, dY, or dZ.";
    ui.setStatus(msg, "warn");
    ui.setEditRegionFeedback(msg, "warn");
    return;
  }

  const minPos = [
    Math.min(state.editBoxCornerA[0], state.editBoxCornerB[0]),
    Math.min(state.editBoxCornerA[1], state.editBoxCornerB[1]),
    Math.min(state.editBoxCornerA[2], state.editBoxCornerB[2]),
  ];
  const maxPos = [
    Math.max(state.editBoxCornerA[0], state.editBoxCornerB[0]),
    Math.max(state.editBoxCornerA[1], state.editBoxCornerB[1]),
    Math.max(state.editBoxCornerA[2], state.editBoxCornerB[2]),
  ];

  const payload =
    opType === "move_region"
      ? {
          type: "move_region",
          construct_index: state.editActiveConstructIndex,
          min_pos: minPos,
          max_pos: maxPos,
          offset,
          overwrite: Boolean(state.editOverwrite),
          include_decorations: dom.editRegionIncludeDecos
            ? Boolean(dom.editRegionIncludeDecos.checked)
            : true,
        }
      : {
          type: "copy_paste_region",
          construct_index: state.editActiveConstructIndex,
          min_pos: minPos,
          max_pos: maxPos,
          offset,
          overwrite: Boolean(state.editOverwrite),
        };

  ui.setEditRegionFeedback("");
  if (dom.btnEditMoveRegion) dom.btnEditMoveRegion.disabled = true;
  if (dom.btnEditCopyRegion) dom.btnEditCopyRegion.disabled = true;
  let opErrMsg = null;
  try {
    const wsData = await executeEditorOp(payload, {
      onError: (msg) => {
        opErrMsg = msg;
      },
    });
    if (!wsData) {
      if (opErrMsg) {
        ui.setEditRegionFeedback(opErrMsg, "error");
      }
      return;
    }

    const op = wsData.last_op || {};
    const warning =
      typeof op.warning === "string" && op.warning.trim()
        ? op.warning.trim()
        : "";
    const skipped = Number(op.skipped ?? 0);
    const changed = Number(op.changed ?? 0);

    if (opType === "move_region" && changed > 0 && state.editBoxCornerA && state.editBoxCornerB) {
      state.editBoxCornerA = [
        state.editBoxCornerA[0] + offset[0],
        state.editBoxCornerA[1] + offset[1],
        state.editBoxCornerA[2] + offset[2],
      ];
      state.editBoxCornerB = [
        state.editBoxCornerB[0] + offset[0],
        state.editBoxCornerB[1] + offset[1],
        state.editBoxCornerB[2] + offset[2],
      ];
      syncEditChrome(false);
      syncViewportEditConfig();
    }

    if (warning) {
      ui.setEditRegionFeedback(warning, "warn");
    } else if (skipped > 0) {
      const label = op.label || "Region updated";
      ui.setEditRegionFeedback(
        `${label} (${skipped.toLocaleString()} skipped due to collision).`,
        "warn"
      );
    } else if (op.label) {
      ui.setEditRegionFeedback(op.label, "ok");
    }
  } finally {
    syncEditChrome(false);
  }
}

async function handleEditRefit() {
  const ws = state.activeWorkspace;
  if (!ws?.workspace_id) {
    ui.setStatus("Open a blueprint copy first to refit materials.", "warn");
    return;
  }

  const fromMaterial = dom.editRefitFrom?.value || "";
  const toMaterial = dom.editRefitTo?.value || "";
  if (!fromMaterial || !toMaterial) {
    ui.setStatus("Select both source and target materials.", "warn");
    return;
  }
  if (fromMaterial === toMaterial) {
    ui.setStatus("Choose a different target material for refit.", "warn");
    return;
  }

  const useBox = Boolean(dom.editRefitUseBox?.checked);
  let minPos = null;
  let maxPos = null;
  if (useBox) {
    if (!state.editBoxCornerA || !state.editBoxCornerB) {
      ui.setStatus(
        "Select a 2-corner box first, or uncheck 'Selected box only'.",
        "warn"
      );
      return;
    }
    minPos = [
      Math.min(state.editBoxCornerA[0], state.editBoxCornerB[0]),
      Math.min(state.editBoxCornerA[1], state.editBoxCornerB[1]),
      Math.min(state.editBoxCornerA[2], state.editBoxCornerB[2]),
    ];
    maxPos = [
      Math.max(state.editBoxCornerA[0], state.editBoxCornerB[0]),
      Math.max(state.editBoxCornerA[1], state.editBoxCornerB[1]),
      Math.max(state.editBoxCornerA[2], state.editBoxCornerB[2]),
    ];
  }

  await executeEditorOp({
    type: "refit_material",
    construct_index: state.editActiveConstructIndex,
    from_material: fromMaterial,
    to_material: toMaterial,
    min_pos: minPos,
    max_pos: maxPos,
  });
}

async function handleEditPreviewDiff() {
  const ws = state.activeWorkspace;
  if (!ws?.workspace_id) {
    ui.setStatus("Open a workspace first to diff against the original.", "warn");
    return;
  }
  if (!ws.dirty) {
    // Even if clean (0 edits), allow explicit Diff vs Original preview
    state.diffLoadSeq += 1;
    const seq = state.diffLoadSeq;
    const epoch = state.catalogEpoch;
    if (dom.btnEditPreviewDiff) dom.btnEditPreviewDiff.disabled = true;
    ui.setStatus("Computing live diff vs original...", "info");
    try {
      const diffData = await diffEditorWorkspace(ws.workspace_id, false);
      if (seq !== state.diffLoadSeq || epoch !== state.catalogEpoch) return;
      const cacheKey = buildWorkspaceDiffCacheKey(ws.workspace_id, ws.revision, false);
      session.recordDiffResult({
        key: cacheKey,
        data: diffData,
        sourceKind: "workspace",
        workspaceId: ws.workspace_id,
        revision: ws.revision,
      });
      state.activeDiff = diffData;
      state.activeDiffSource = { kind: "workspace", workspaceId: ws.workspace_id };
      state.hiddenDiffConstructs = new Set();
      state.diffColorMode = "diff";
      if (state.appMode === "edit") {
        setAppMode("diff", { skipEnter: true });
        displayDiffScene(diffData, false, {
          preserveCamera: true,
          craftKey: session.getActiveCraftKey(),
        });
      }
    } catch (err) {
      if (seq !== state.diffLoadSeq || epoch !== state.catalogEpoch) return;
      ui.setStatus(`Workspace diff failed: ${err?.message || err}`, "error");
    } finally {
      if (dom.btnEditPreviewDiff && seq === state.diffLoadSeq) {
        dom.btnEditPreviewDiff.disabled = !state.activeWorkspace;
      }
    }
    return;
  }

  session.setDiffMode("auto_workspace");
  if (state.appMode !== "diff") {
    setAppMode("diff");
  } else {
    enterDiffMode();
  }
}

async function handleEditPreviewLint() {
  const ws = state.activeWorkspace;
  if (!ws?.workspace_id) {
    ui.setStatus("Open a workspace first to lint edits.", "warn");
    return;
  }
  state.lintTargetTouched = false;
  session.setLintManualOverride(false);
  if (state.appMode !== "lint") {
    setAppMode("lint");
  } else {
    enterLintMode();
  }
}

function handleEditDownload() {
  const ws = state.activeWorkspace;
  if (!ws?.workspace_id) {
    ui.setStatus("Open a workspace first to download.", "warn");
    return;
  }
  const rawFilename =
    dom.editExportFilename?.value?.trim() ||
    `${ws.name || "blueprint"}_edited.blueprint`;
  const filename = rawFilename.toLowerCase().endsWith(".blueprint")
    ? rawFilename
    : `${rawFilename}.blueprint`;

  const url = getEditorExportUrl(ws.workspace_id, filename);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.rel = "noopener";
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  ui.setStatus(`Downloading "${filename}"...`, "ok");
}

async function handleEditSaveCopy() {
  const ws = state.activeWorkspace;
  if (!ws?.workspace_id) {
    ui.setStatus("Open a workspace first to save a copy.", "warn");
    return;
  }

  const filename = dom.editExportFilename?.value?.trim() || "";
  if (!filename) {
    ui.setStatus("Enter an export filename first.", "warn");
    return;
  }

  if (dom.btnEditSaveCopy) dom.btnEditSaveCopy.disabled = true;
  ui.setStatus(`Saving copy "${filename}"...`, "info");
  try {
    const saved = await saveEditorCopy(ws.workspace_id, { filename });
    ui.setStatus(
      `Saved new copy "${saved.name || filename}" (${(saved.size_bytes ?? 0).toLocaleString()} B) -> ${saved.saved_path}`,
      "ok"
    );

    // Refresh blueprint library so the newly saved copy is immediately discoverable
    try {
      const listRes = await listBlueprints();
      state.blueprintFiles = listRes?.files || [];
      ui.renderBlueprintList(
        state.blueprintFiles,
        dom.blueprintSearch?.value || "",
        session.baseScene?.source_path || state.activeScene?.source_path || null,
        handleSelectBlueprintFile
      );
      refreshDiffSelectors();
      refreshLintSelector();
      refreshEditSourceSelector();
    } catch {
      // Non-fatal: the copy is already safely written.
    }
  } catch (err) {
    if (err?.status === 409) {
      ui.setStatus(
        `Save blocked (409 Conflict): "${filename}" already exists. Choose a new filename — existing blueprints are never overwritten.`,
        "warn"
      );
    } else if (err?.status === 403) {
      ui.setStatus(
        `Save blocked (403 Forbidden): ${err.message || "Target directory is outside allowed blueprint folders."}`,
        "error"
      );
    } else {
      ui.setStatus(`Save copy failed: ${err?.message || err}`, "error");
    }
  } finally {
    if (dom.btnEditSaveCopy) {
      dom.btnEditSaveCopy.disabled = !state.activeWorkspace;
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
    clearThumbnailCache();
    hotbarManager.clearItemCache();
    if (state.blockPickerOpen) {
      closeBlockPickerModal();
    }
    if (state.prefabLibraryOpen) {
      closePrefabLibraryModal();
    }
    if (state.prefabSaveOpen) {
      closePrefabSaveModal();
    }
    state.prefabLibraryDirty = true;
    exitStampMode({ silent: true });
    clearSymmetryOverlayAndState();
    clearBeamOptimizePreview();
    // Invalidate in-flight requests and backend-evicted scene/diff/lint caches.
    if (state.lintAutoRerunTimer !== null) {
      clearTimeout(state.lintAutoRerunTimer);
      state.lintAutoRerunTimer = null;
    }
    if (state.editPaletteSearchTimer !== null) {
      clearTimeout(state.editPaletteSearchTimer);
      state.editPaletteSearchTimer = null;
    }
    state.catalogEpoch += 1;
    state.sceneLoadSeq += 1;
    state.diffLoadSeq += 1;
    state.lintLoadSeq += 1;
    state.detailLoadSeq += 1;
    state.editOpSeq += 1;
    state.editOpInFlight = false;
    state.editPaletteSeq += 1;
    state.editPaletteLoadedEpoch = -1;
    const wasWorkspaceDiff = state.activeDiffSource?.kind === "workspace";
    const wasWorkspaceLint = state.activeLintSource?.kind === "workspace";
    state.activeDiffSource = { kind: "blueprint", workspaceId: null };
    state.activeLintSource = { kind: "blueprint", workspaceId: null };
    if (dom.btnRunDiff) dom.btnRunDiff.disabled = false;
    if (dom.btnRunLint) dom.btnRunLint.disabled = false;
    if (dom.btnEditOpen) dom.btnEditOpen.disabled = false;
    if (dom.btnEditBlank) dom.btnEditBlank.disabled = false;
    ui.renderCatalogStatus(status, "ready");
    const wasDiffMode = state.appMode === "diff";
    const wasLintMode = state.appMode === "lint";
    const wasEditMode = state.appMode === "edit";
    const hadActiveDiff = Boolean(state.activeDiff);
    const hadActiveLint = Boolean(state.activeLint);
    const hadActiveWorkspace = Boolean(state.activeWorkspace);
    const canRerunDiffByPath =
      wasDiffMode &&
      hadActiveDiff &&
      !wasWorkspaceDiff &&
      state.diffBaseKey.startsWith("path:") &&
      state.diffTargetKey.startsWith("path:");
    const canRerunLintByPath =
      wasLintMode &&
      hadActiveLint &&
      !wasWorkspaceLint &&
      state.lintTargetKey.startsWith("path:");
    const savedLastLoadPath = state.lastLoadPath;
    const savedLastUploadFile = state.lastUploadFile;

    state.uploadedBlueprints = [];
    state.activeDiff = null;
    state.activeLint = null;
    state.activeWorkspace = null;
    state.activeScene = null;
    session.resetOnCatalogRebuild();
    if (state.sessionConfirmOpen) {
      closeSessionConfirmModal(false);
    }
    state.selectedLintFindingId = null;
    state.selectedLintFinding = null;
    state.editBoxCornerA = null;
    state.editBoxCornerB = null;
    state.editSelectedBlock = null;
    ui.setEditRegionFeedback("");
    syncSessionChrome();
    state.inspectReloadPending =
      (wasDiffMode || wasLintMode || wasEditMode) && Boolean(savedLastLoadPath);
    if (wasDiffMode || wasLintMode || wasEditMode) {
      state.lastUploadFile = null;
    }
    refreshDiffSelectors();
    refreshLintSelector();
    refreshEditSourceSelector();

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
    } else if (wasEditMode) {
      displayEditScene(null, { preserveCamera: false, resetHidden: true });
      loadEditPalette();
      ui.setStatus(
        hadActiveWorkspace
          ? `Catalog rebuilt (${status.item_count?.toLocaleString() ?? 0} items). Re-open a blueprint copy or start a New Blank craft.`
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
  dom.appModeEdit?.addEventListener("click", () => setAppMode("edit"));

  dom.btnInspectBackEdit?.addEventListener("click", () => setAppMode("edit"));
  dom.btnInspectLiveDiff?.addEventListener("click", () => {
    session.setDiffMode("auto_workspace");
    setAppMode("diff");
  });

  dom.btnDiffToggleMode?.addEventListener("click", () => {
    if (session.diffMode === "auto_workspace" && session.hasDirtyWorkspace()) {
      session.setDiffMode("manual_ab");
    } else if (session.hasDirtyWorkspace()) {
      session.setDiffMode("auto_workspace");
    }
    if (state.appMode === "diff") {
      enterDiffMode();
    } else {
      syncSessionChrome();
    }
  });

  dom.btnLintUseActive?.addEventListener("click", () => {
    state.lintTargetTouched = false;
    session.setLintManualOverride(false);
    if (state.appMode === "lint") {
      enterLintMode();
    } else {
      syncSessionChrome();
    }
  });

  dom.btnSessionConfirmCancel?.addEventListener("click", () => {
    closeSessionConfirmModal(false);
  });
  dom.sessionConfirmBackdrop?.addEventListener("click", () => {
    closeSessionConfirmModal(false);
  });
  dom.btnSessionConfirmDiscard?.addEventListener("click", () => {
    closeSessionConfirmModal(true);
  });

  dom.btnRebuildCatalog?.addEventListener("click", handleRebuildCatalog);

  dom.renderModeSelect?.addEventListener("change", () => {
    state.renderMode = dom.renderModeSelect.value === "box" ? "box" : "mesh";
    viewport.setRenderMode(state.renderMode);
    ui.setStatusMetrics(
      viewport.visibleCount,
      viewport.totalCount,
      viewport.getCameraMode(),
      slicer.getState(),
      viewport.getCameraLookMode()
    );
    const currentScene =
      state.appMode === "diff"
        ? state.activeDiff
        : state.appMode === "lint"
          ? state.activeLint
          : state.appMode === "edit"
            ? state.activeWorkspace?.scene
            : session.getInspectViewState().scene || state.activeScene;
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

  dom.btnLighting?.addEventListener("click", () => {
    setLightingPopoverOpen(!state.lightingPopoverOpen);
  });

  dom.btnLightingClose?.addEventListener("click", () => {
    setLightingPopoverOpen(false);
  });

  bindSliderAndNumberInput(
    dom.lightingSceneBrightness,
    dom.lightingSceneBrightnessNum,
    {
      min: LIGHTING_LIMITS.sceneBrightness.min,
      max: LIGHTING_LIMITS.sceneBrightness.max,
      decimals: 2,
      onCommit: (v) => lightingManager.setSceneBrightness(v),
      getCurrent: () => lightingManager.getState().sceneBrightness,
    }
  );

  for (const btn of [
    dom.lightingBackdropDark,
    dom.lightingBackdropSlate,
    dom.lightingBackdropBright,
  ]) {
    btn?.addEventListener("click", () => {
      lightingManager.setBackdrop(btn.dataset.backdrop);
    });
  }

  dom.toggleMovableLamp?.addEventListener("change", () => {
    const enabled = Boolean(dom.toggleMovableLamp.checked);
    lightingManager.setLampEnabled(enabled);
    ui.setStatus(
      enabled
        ? `Movable ${lightingManager.getState().lamp.mode} lamp spawned.`
        : "Movable lamp turned off.",
      "info"
    );
  });

  for (const btn of [
    dom.lightingModePoint,
    dom.lightingModeSun,
    dom.lightingModeHeadlamp,
  ]) {
    btn?.addEventListener("click", () => {
      lightingManager.setLampMode(btn.dataset.lampMode);
    });
  }

  bindSliderAndNumberInput(
    dom.lightingLampIntensity,
    dom.lightingLampIntensityNum,
    {
      min: LIGHTING_LIMITS.lampIntensity.min,
      max: LIGHTING_LIMITS.lampIntensity.max,
      decimals: 2,
      onCommit: (v) => lightingManager.setLampIntensity(v),
      getCurrent: () => lightingManager.getState().lamp.intensity,
    }
  );

  bindSliderAndNumberInput(dom.lightingLampRange, dom.lightingLampRangeNum, {
    min: LIGHTING_LIMITS.lampRange.min,
    max: LIGHTING_LIMITS.lampRange.max,
    decimals: 0,
    onCommit: (v) => lightingManager.setLampRange(v),
    getCurrent: () => lightingManager.getState().lamp.range,
  });

  for (const btn of [
    dom.lightingSwatchNeutral,
    dom.lightingSwatchWarm,
    dom.lightingSwatchCool,
    dom.lightingSwatchAmber,
  ]) {
    btn?.addEventListener("click", () => {
      lightingManager.setLampColor(btn.dataset.lampColor);
    });
  }

  dom.lightingLampColor?.addEventListener("input", () => {
    lightingManager.setLampColor(dom.lightingLampColor.value);
  });

  dom.toggleLampGizmo?.addEventListener("change", () => {
    lightingManager.setLampGizmoVisible(dom.toggleLampGizmo.checked);
  });

  dom.btnLampToCamera?.addEventListener("click", () => {
    if (viewport.moveLampToCamera()) {
      ui.setStatus("Moved lamp in front of camera.", "info");
    }
  });

  dom.btnLampToSelection?.addEventListener("click", () => {
    if (viewport.snapLampToSelection()) {
      ui.setStatus("Snapped lamp to target.", "info");
    }
  });

  dom.btnLampResetPos?.addEventListener("click", () => {
    if (viewport.resetLampPosition()) {
      ui.setStatus("Reset lamp position.", "info");
    }
  });

  dom.btnLightingReset?.addEventListener("click", () => {
    lightingManager.resetDefaults({ keepLampEnabled: false });
    ui.setStatus("Reset viewport lighting to defaults.", "info");
  });

  lightingManager.subscribe((lState) => {
    viewport.applyLightingState(lState);
    syncLightingUi();
  });

  const viewportPaneEl = dom.lightingPopover?.parentElement;
  const viewportDockEl = viewportPaneEl?.querySelector(".viewport-bottom-dock");
  if (typeof ResizeObserver !== "undefined") {
    const overlayObserver = new ResizeObserver(() => {
      syncViewportOverlayOffsets();
    });
    if (viewportPaneEl) overlayObserver.observe(viewportPaneEl);
    if (viewportDockEl) overlayObserver.observe(viewportDockEl);
    if (dom.armourLegend) overlayObserver.observe(dom.armourLegend);
    if (dom.diffLegend) overlayObserver.observe(dom.diffLegend);
    if (dom.lintLegend) overlayObserver.observe(dom.lintLegend);
  }

  dom.btnResetCamera?.addEventListener("click", () => {
    viewport.resetCamera();
  });

  dom.btnFtdBuildLock?.addEventListener("click", () => {
    if (state.appMode !== "edit") return;
    if (viewport.getCameraMode() === "ortho2d") {
      ui.setStatus("Exit 2D Ortho Slice to use Pointer-Locked Build Mode.", "info");
      return;
    }
    const cur = buildModeManager.getState();
    if (cur.pointerLocked) {
      viewport.exitBuildPointerLock();
      buildModeManager.setBuildLockActive(false);
      viewport.applyBuildModeConfig({ buildLockActive: false });
      syncBuildLockUi();
    } else if (cur.buildLockActive) {
      buildModeManager.setBuildLockActive(false);
      viewport.applyBuildModeConfig({ buildLockActive: false });
      syncBuildLockUi();
      ui.setStatus("Exited FtD Build Lock mode (MMB restored to Eyedropper).", "info");
    } else {
      buildModeManager.setBuildLockActive(true);
      viewport.applyBuildModeConfig(buildModeManager.getState());
      viewport.requestBuildPointerLock();
      syncBuildLockUi();
    }
  });

  buildModeManager.subscribe((bState) => {
    viewport.applyBuildModeConfig(bState);
    syncBuildLockUi();
  });

  dom.btnSelBoxFill?.addEventListener("click", () => {
    runSelectionBoxAction("fill");
  });
  dom.btnSelBoxHollow?.addEventListener("click", () => {
    runSelectionBoxAction("hollow");
  });
  dom.btnSelBoxDelete?.addEventListener("click", () => {
    runSelectionBoxAction("delete");
  });
  dom.btnSelBoxPaint?.addEventListener("click", () => {
    runSelectionBoxAction("paint");
  });
  dom.btnSelBoxSavePrefab?.addEventListener("click", () => {
    openPrefabSaveModal("region");
  });
  dom.btnSelBoxOptimize?.addEventListener("click", () => {
    if (dom.optBeamsSection) dom.optBeamsSection.open = true;
    if (dom.optBeamsUseBox) {
      dom.optBeamsUseBox.disabled = false;
      dom.optBeamsUseBox.checked = true;
    }
    handleOptimizeBeams(false);
  });
  dom.btnSelBoxDiscard?.addEventListener("click", () => {
    discardSelectionBox();
  });
  dom.btnMobileBoxActions?.addEventListener("click", () => {
    dom.inspectorPane?.classList.add("inspector-open");
  });

  const parseIntInputOrFallback = (el, fallback) => {
    const raw = el?.value?.trim() ?? "";
    if (raw === "") return fallback;
    const n = Number(raw);
    return Number.isFinite(n) ? Math.round(n) : fallback;
  };

  const commitSelectionBoxCoordInputs = () => {
    const cur = getActiveNormalizedSelectionBox();
    if (!cur) return;
    const min = [
      parseIntInputOrFallback(dom.selBoxMinX, cur.min[0]),
      parseIntInputOrFallback(dom.selBoxMinY, cur.min[1]),
      parseIntInputOrFallback(dom.selBoxMinZ, cur.min[2]),
    ];
    const max = [
      parseIntInputOrFallback(dom.selBoxMaxX, cur.max[0]),
      parseIntInputOrFallback(dom.selBoxMaxY, cur.max[1]),
      parseIntInputOrFallback(dom.selBoxMaxZ, cur.max[2]),
    ];
    const norm = normalizeBox(min, max);
    if (!norm) return;
    state.editBoxCornerA = norm.min.slice();
    state.editBoxCornerB = norm.max.slice();
    syncEditChrome(false);
    syncViewportEditConfig();
    syncSelectionBoxPanel();
  };

  for (const inputEl of [
    dom.selBoxMinX,
    dom.selBoxMinY,
    dom.selBoxMinZ,
    dom.selBoxMaxX,
    dom.selBoxMaxY,
    dom.selBoxMaxZ,
  ]) {
    inputEl?.addEventListener("change", commitSelectionBoxCoordInputs);
    inputEl?.addEventListener("keydown", (event) => {
      if (event.code === "Enter") {
        event.preventDefault();
        commitSelectionBoxCoordInputs();
        inputEl.blur();
      } else if (event.code === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        syncSelectionBoxPanel();
        inputEl.blur();
      }
    });
  }

  dom.btnFpsLook?.addEventListener("click", () => {
    const mode = viewport.toggleCameraLookMode();
    ui.setStatus(
      mode === "fps"
        ? "FPS Mouse-Look enabled (drag to look in place, WASD/Space/C to fly)."
        : "Orbit camera mode enabled.",
      "info"
    );
  });

  dom.btnControls?.addEventListener("click", () => {
    openControlsModal();
  });

  dom.btnControlsClose?.addEventListener("click", () => {
    closeControlsModal();
  });

  dom.controlsModalBackdrop?.addEventListener("click", () => {
    closeControlsModal();
  });

  dom.btnControlsHudToggle?.addEventListener("click", () => {
    const collapsed = Boolean(controlsManager.getSetting("hudCollapsed"));
    controlsManager.setSetting("hudCollapsed", !collapsed);
  });

  dom.controlsPresetSelect?.addEventListener("change", () => {
    cancelBindingCapture();
    const id = dom.controlsPresetSelect.value;
    if (controlsManager.applyPreset(id)) {
      ui.setControlsModalStatus(`Switched preset to "${dom.controlsPresetSelect.selectedOptions?.[0]?.textContent || id}".`, "ok");
      renderOpenControlsModal();
    }
  });

  dom.btnControlsReset?.addEventListener("click", () => {
    cancelBindingCapture();
    controlsManager.resetCurrentPreset();
    ui.setControlsModalStatus("Reset preset bindings and sensitivities to defaults.", "ok");
    renderOpenControlsModal();
  });

  dom.btnControlsExport?.addEventListener("click", () => {
    const payload = JSON.stringify(controlsManager.exportConfig(), null, 2);
    const blob = new Blob([payload], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `ftd_cad_controls_${controlsManager.preset}.json`;
    link.rel = "noopener";
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    ui.setControlsModalStatus("Exported controls JSON.", "ok");
  });

  dom.btnControlsImport?.addEventListener("click", () => {
    dom.controlsImportFile?.click();
  });

  dom.controlsImportFile?.addEventListener("change", async () => {
    const file = dom.controlsImportFile.files?.[0];
    dom.controlsImportFile.value = "";
    if (!file) return;
    if (file.size > 256 * 1024) {
      ui.setControlsModalStatus(
        "Import failed: controls JSON file exceeds 256 KB limit.",
        "error"
      );
      return;
    }
    try {
      const text = await file.text();
      cancelBindingCapture();
      controlsManager.importConfig(text);
      ui.setControlsModalStatus(`Imported controls from "${file.name}".`, "ok");
      renderOpenControlsModal();
    } catch (err) {
      ui.setControlsModalStatus(
        `Import failed: ${err?.message || err}`,
        "error"
      );
    }
  });

  window.addEventListener(
    "contextmenu",
    (event) => {
      if (_suppressNextContextMenu) {
        event.preventDefault();
        _suppressNextContextMenu = false;
      }
    },
    { capture: true }
  );

  controlsManager.subscribe(() => {
    viewport.syncControlScheme();
    refreshControlsUi();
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

  dom.btnRunDiff?.addEventListener("click", () => {
    state.activeDiffSource = { kind: "blueprint", workspaceId: null };
    handleRunDiff();
  });

  dom.diffAlignOrigin?.addEventListener("change", () => {
    if (state.appMode === "diff" && state.activeDiff) {
      if (
        state.activeDiffSource?.kind === "workspace" &&
        state.activeWorkspace?.workspace_id &&
        state.activeDiffSource.workspaceId === state.activeWorkspace.workspace_id
      ) {
        rerunWorkspaceDiffInPlace();
      } else {
        handleRunDiff();
      }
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

  dom.btnRunLint?.addEventListener("click", () => handleRunLint());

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

  // Edit (CAD) mode controls
  dom.editSourceSelect?.addEventListener("change", () => {
    state.editSourceKey = dom.editSourceSelect.value;
    state.editSourceTouched = true;
  });

  dom.btnEditOpen?.addEventListener("click", handleOpenEditCopy);
  dom.btnEditBlank?.addEventListener("click", handleNewBlankWorkspace);

  dom.editConstructSelect?.addEventListener("change", () => {
    const parsed = Number.parseInt(dom.editConstructSelect.value, 10);
    state.editActiveConstructIndex = Number.isInteger(parsed) && parsed >= 0 ? parsed : 0;
    state.editBoxCornerA = null;
    state.editBoxCornerB = null;
    ui.setEditRegionFeedback("");
    clearSymmetryOverlayAndState();
    clearBeamOptimizePreview();
    syncEditChrome(false);
    syncViewportEditConfig();
  });

  dom.btnExportSubobject?.addEventListener("click", () => {
    openPrefabSaveModal("subconstruct");
  });
  dom.btnOpenPrefabLibrary?.addEventListener("click", () => {
    openPrefabLibraryModal();
  });
  dom.btnInspectPrefabLibrary?.addEventListener("click", () => {
    openPrefabLibraryModal();
  });

  // D20 Part 4: Stamp Prefab controls
  dom.stampYawSelect?.addEventListener("change", () => {
    const parsed = Number.parseInt(dom.stampYawSelect.value, 10);
    state.stampYaw = Number.isInteger(parsed) ? ((parsed % 4) + 4) % 4 : 0;
    syncStampUi();
    syncViewportEditConfig();
  });
  dom.btnStampYawCcw?.addEventListener("click", () => rotateEditSelection("y", -1));
  dom.btnStampYawCw?.addEventListener("click", () => rotateEditSelection("y", 1));
  dom.stampMirrorX?.addEventListener("change", () => {
    state.stampMirrorX = Boolean(dom.stampMirrorX.checked);
    syncStampUi();
    syncViewportEditConfig();
  });
  dom.stampModeSelect?.addEventListener("change", () => {
    state.stampMode = dom.stampModeSelect.value || "auto";
  });
  dom.stampCollisionSelect?.addEventListener("change", () => {
    state.stampCollisionMode = dom.stampCollisionSelect.value || "error";
  });
  dom.btnStampChangePrefab?.addEventListener("click", () => {
    openPrefabLibraryModal();
  });
  dom.btnStampExit?.addEventListener("click", () => {
    exitStampMode();
  });

  // D20 Part 4: Prefab Library modal events
  dom.btnPrefabLibraryClose?.addEventListener("click", closePrefabLibraryModal);
  dom.prefabLibraryBackdrop?.addEventListener("click", closePrefabLibraryModal);
  dom.prefabLibrarySearch?.addEventListener("input", () => {
    state.prefabLibraryQuery = dom.prefabLibrarySearch.value || "";
    renderOpenPrefabLibrary();
  });
  dom.prefabLibraryTabs?.addEventListener("click", (event) => {
    const btn = event.target?.closest?.("[data-prefab-tab]");
    if (!btn) return;
    state.prefabLibraryTab = btn.dataset.prefabTab || "all";
    renderOpenPrefabLibrary();
  });
  dom.btnPrefabUpload?.addEventListener("click", () => {
    dom.prefabUploadInput?.click();
  });
  dom.prefabUploadInput?.addEventListener("change", () => {
    const file = dom.prefabUploadInput.files?.[0];
    dom.prefabUploadInput.value = "";
    if (file) handleUploadPrefabFile(file);
  });

  // D20 Part 4: Save Prefab / Export Subobject modal events
  dom.btnPrefabSaveClose?.addEventListener("click", closePrefabSaveModal);
  dom.btnPrefabSaveCancel?.addEventListener("click", closePrefabSaveModal);
  dom.prefabSaveBackdrop?.addEventListener("click", closePrefabSaveModal);
  dom.btnPrefabSaveConfirm?.addEventListener("click", handleConfirmPrefabSave);
  dom.prefabSaveName?.addEventListener("keydown", (event) => {
    if (event.code === "Enter") {
      event.preventDefault();
      handleConfirmPrefabSave();
    }
  });

  // D21: 3D Live Section Cutaway controls
  dom.cutawayEnabled?.addEventListener("change", () => {
    setCutawayState({ enabled: Boolean(dom.cutawayEnabled.checked) });
  });
  dom.cutawayAxisSelect?.addEventListener("change", () => {
    const nextAxis = dom.cutawayAxisSelect.value || "x";
    setCutawayState({ axis: nextAxis }, { recenter: true });
  });
  dom.btnCutawayFlip?.addEventListener("click", () => {
    setCutawayState({ flip: !state.cutaway.flip });
  });
  dom.cutawaySlider?.addEventListener("input", () => {
    const nextVal = Number(dom.cutawaySlider.value);
    if (!Number.isFinite(nextVal)) return;
    setCutawayState({ enabled: true, value: nextVal }, { silentStatus: true });
  });
  if (dom.cutawayValueInput) {
    let cutawayPreEditValue = String(state.cutaway.value);
    let cutawayEscapedEdit = false;

    dom.cutawayValueInput.addEventListener("focus", () => {
      cutawayPreEditValue = String(state.cutaway.value);
      cutawayEscapedEdit = false;
      dom.cutawayValueInput.select();
    });

    const commitCutawayNumericInput = ({ isBlur = false, forceEnable = false } = {}) => {
      if (cutawayEscapedEdit) {
        if (isBlur) cutawayEscapedEdit = false;
        dom.cutawayValueInput.value = cutawayPreEditValue;
        return;
      }
      const raw = String(dom.cutawayValueInput.value ?? "").trim();
      const num = Number(raw);
      if (raw !== "" && Number.isFinite(num)) {
        const valueChanged = Math.abs(num - Number(state.cutaway.value)) > 1e-9;
        if (valueChanged || (!state.cutaway.enabled && forceEnable)) {
          setCutawayState(
            {
              enabled: state.cutaway.enabled || valueChanged || forceEnable,
              value: num,
            },
            { silentStatus: true }
          );
          cutawayPreEditValue = String(state.cutaway.value);
        }
        dom.cutawayValueInput.value = String(state.cutaway.value);
      } else {
        dom.cutawayValueInput.value = String(state.cutaway.value);
      }
    };

    dom.cutawayValueInput.addEventListener("change", () =>
      commitCutawayNumericInput({ isBlur: false, forceEnable: false })
    );
    dom.cutawayValueInput.addEventListener("blur", () =>
      commitCutawayNumericInput({ isBlur: true, forceEnable: false })
    );
    dom.cutawayValueInput.addEventListener("keydown", (event) => {
      if (event.code === "Enter") {
        event.preventDefault();
        commitCutawayNumericInput({ isBlur: false, forceEnable: true });
        dom.cutawayValueInput.blur();
      } else if (event.code === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        cutawayEscapedEdit = true;
        dom.cutawayValueInput.value = cutawayPreEditValue;
        dom.cutawayValueInput.blur();
      }
    });
  }
  dom.btnCutawayReset?.addEventListener("click", resetCutaway);

  // D21: Beam Consolidator controls
  dom.btnOptBeamsPreview?.addEventListener("click", () => handleOptimizeBeams(false));
  dom.btnOptBeamsApply?.addEventListener("click", () => handleOptimizeBeams(true));

  // D21: Symmetry Audit & Mirror Sync controls
  dom.btnSymAutoPlane?.addEventListener("click", () => {
    const autoVal = computeAutoSymmetryPlaneX();
    if (dom.symPlaneX) dom.symPlaneX.value = String(autoVal);
    ui.setStatus(`Auto mirror plane set to X = ${autoVal}.`, "info");
  });
  dom.btnSymAudit?.addEventListener("click", () => handleSymmetryAudit());
  dom.btnSymSync?.addEventListener("click", handleSymmetrySync);
  dom.btnSymClearOverlay?.addEventListener("click", () => {
    clearSymmetryOverlayAndState();
    ui.setStatus("Symmetry overlay hidden.", "info");
  });

  dom.btnEditUndo?.addEventListener("click", handleEditUndo);
  dom.btnEditRedo?.addEventListener("click", handleEditRedo);

  dom.editToolSelect?.addEventListener("change", () => {
    setActiveEditTool(dom.editToolSelect.value || "place");
  });

  dom.editOverwrite?.addEventListener("change", () => {
    state.editOverwrite = Boolean(dom.editOverwrite.checked);
    syncViewportEditConfig();
  });

  dom.btnRotYawCcw?.addEventListener("click", () => rotateEditSelection("y", -1));
  dom.btnRotYawCw?.addEventListener("click", () => rotateEditSelection("y", 1));
  dom.btnRotPitch?.addEventListener("click", () => rotateEditSelection("x", 1));
  dom.btnRotRoll?.addEventListener("click", () => rotateEditSelection("z", 1));

  dom.editColorSelect?.addEventListener("change", () => {
    const parsed = Number.parseInt(dom.editColorSelect.value, 10);
    state.editColorIndex = Number.isInteger(parsed) && parsed >= 0 ? parsed : 0;
    ui.populateEditColorSelector(
      state.activeWorkspace?.scene?.palette,
      state.editColorIndex
    );
  });

  dom.editBlockSearch?.addEventListener("input", () => {
    if (state.editPaletteSearchTimer !== null) {
      clearTimeout(state.editPaletteSearchTimer);
    }
    state.editPaletteSearchTimer = setTimeout(() => {
      state.editPaletteSearchTimer = null;
      loadEditPalette();
    }, 180);
  });

  dom.editBlockCategory?.addEventListener("change", () => {
    loadEditPalette();
  });

  dom.editQuickPalette?.addEventListener("toggle", () => {
    if (dom.editQuickPalette?.open) {
      syncQuickSidebarPalette({ rebuild: true });
    }
  });

  dom.blockPickerGrid?.addEventListener("mouseleave", () => {
    if (!state.blockPickerHoveredItem) return;
    state.blockPickerHoveredItem = null;
    if (state.blockPickerOpen) {
      const selected = state.blockPickerSelectedItem || state.editSelectedBlock;
      ui.updateBlockPickerPreview(selected, selected);
    }
  });

  // Pop-up block picker & hotbar triggers
  dom.btnOpenBlockPicker?.addEventListener("click", () => {
    openBlockPickerModal();
  });

  dom.editActiveBlockCard?.addEventListener("click", () => {
    openBlockPickerModal();
  });

  dom.editActiveBlockCard?.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      openBlockPickerModal();
    }
  });

  dom.btnHotbarOpenPicker?.addEventListener("click", () => {
    openBlockPickerModal();
  });

  dom.btnBlockPickerClose?.addEventListener("click", () => {
    closeBlockPickerModal();
  });

  dom.blockPickerBackdrop?.addEventListener("click", () => {
    closeBlockPickerModal();
  });

  dom.blockPickerSearch?.addEventListener("input", () => {
    state.blockPickerQuery = dom.blockPickerSearch.value || "";
    if (state.blockPickerSearchTimer !== null) {
      clearTimeout(state.blockPickerSearchTimer);
    }
    state.blockPickerSearchTimer = setTimeout(() => {
      state.blockPickerSearchTimer = null;
      loadBlockPickerItems({ reset: true });
    }, 160);
  });

  dom.btnBlockPickerMore?.addEventListener("click", () => {
    loadBlockPickerItems({ reset: false });
  });

  dom.btnBlockPickerUse?.addEventListener("click", () => {
    const picked = state.blockPickerSelectedItem || state.editSelectedBlock;
    if (picked) {
      if (state.blockPickerArmedSlot !== null && state.blockPickerArmedSlot >= 0) {
        const slot = state.blockPickerArmedSlot;
        state.blockPickerArmedSlot = null;
        pinBlockToHotbarSlot(slot, picked, { selectAfterPin: true });
      } else {
        selectEditBlock(picked);
      }
    }
    closeBlockPickerModal();
  });

  const syncMirrorFromInputs = () => {
    const rawPlane = Number(dom.editMirrorPlane?.value ?? 0);
    state.editMirror = {
      enabled: Boolean(dom.editMirrorEnabled?.checked),
      axis:
        dom.editMirrorAxis?.value === "y" || dom.editMirrorAxis?.value === "z"
          ? dom.editMirrorAxis.value
          : "x",
      plane: Number.isFinite(rawPlane) ? rawPlane : 0,
    };
    syncViewportEditConfig();
  };

  dom.editMirrorEnabled?.addEventListener("change", syncMirrorFromInputs);
  dom.editMirrorAxis?.addEventListener("change", syncMirrorFromInputs);
  dom.editMirrorPlane?.addEventListener("input", syncMirrorFromInputs);
  dom.editMirrorPlane?.addEventListener("change", syncMirrorFromInputs);

  dom.btnEditMoveRegion?.addEventListener("click", () =>
    handleEditRegionTransform("move_region")
  );
  dom.btnEditCopyRegion?.addEventListener("click", () =>
    handleEditRegionTransform("copy_paste_region")
  );
  dom.btnEditRegionClear?.addEventListener("click", () => {
    state.editBoxCornerA = null;
    state.editBoxCornerB = null;
    ui.setEditRegionFeedback("");
    syncEditChrome(false);
    syncViewportEditConfig();
    ui.setStatus("Cleared box selection.", "info");
  });

  dom.btnEditRefit?.addEventListener("click", handleEditRefit);
  dom.btnEditPreviewDiff?.addEventListener("click", handleEditPreviewDiff);
  dom.btnEditPreviewLint?.addEventListener("click", handleEditPreviewLint);
  dom.btnEditDownload?.addEventListener("click", handleEditDownload);
  dom.btnEditSaveCopy?.addEventListener("click", handleEditSaveCopy);

  // Clear held fly keys whenever focus enters form inputs or select dropdowns
  document.addEventListener("focusin", (event) => {
    if (isEditableTarget(event.target)) {
      viewport.clearFlyKeys();
    }
  });

  const REPEATABLE_KEY_ACTIONS = new Set([
    "view.slice_prev",
    "view.slice_next",
    "edit.undo",
    "edit.redo",
  ]);
  const FLY_PREVENT_DEFAULT_CODES = new Set([
    "Space",
    "AltLeft",
    "AltRight",
    "ArrowUp",
    "ArrowDown",
    "ArrowLeft",
    "ArrowRight",
    "PageUp",
    "PageDown",
    "Tab",
  ]);

  // Configurable global + CAD keyboard shortcuts & fly-camera tracking
  window.addEventListener("keydown", (event) => {
    if (state.capturingActionId) return;

    if (state.sessionConfirmOpen) {
      if (event.code === "Escape") {
        event.preventDefault();
        closeSessionConfirmModal(false);
      }
      return;
    }

    if (state.prefabSaveOpen) {
      if (event.code === "Escape") {
        event.preventDefault();
        closePrefabSaveModal();
      }
      return;
    }

    if (state.prefabLibraryOpen) {
      if (event.code === "Escape") {
        event.preventDefault();
        closePrefabLibraryModal();
      }
      return;
    }

    if (state.controlsModalOpen) {
      if (event.code === "Escape") {
        event.preventDefault();
        closeControlsModal();
      }
      return;
    }

    if (state.blockPickerOpen) {
      if (event.code === "Escape") {
        event.preventDefault();
        closeBlockPickerModal();
        return;
      }
      if (!isEditableTarget(event.target)) {
        const pickerToggleAction = controlsManager.matchKeyAction(event, {
          appMode: "edit",
        });
        if (pickerToggleAction === "edit.open_block_picker") {
          event.preventDefault();
          closeBlockPickerModal();
          return;
        }
        const slotIdx = controlsManager.matchHotbarSlot(event);
        if (slotIdx >= 0) {
          event.preventDefault();
          const targetItem =
            state.blockPickerHoveredItem ||
            state.blockPickerSelectedItem ||
            state.editSelectedBlock;
          if (targetItem) {
            state.blockPickerArmedSlot = null;
            pinBlockToHotbarSlot(slotIdx, targetItem, { selectAfterPin: true });
          }
        }
      }
      return;
    }

    if (isEditableTarget(event.target)) {
      return;
    }

    // Intercept X/Y/Z axis-lock and Esc while direct-dragging the movable lamp bulb
    if (viewport.handleLightDragKeyDown(event)) {
      if (event.code === "Escape") {
        ui.setStatus("Cancelled lamp move.", "info");
      }
      return;
    }

    // D18: Arrow keys + PageUp/PageDown nudge active 3D selection box (1m plain, 5m with Shift)
    if (
      state.appMode === "edit" &&
      !viewport.isPointerLocked() &&
      !event.ctrlKey &&
      !event.metaKey &&
      (event.code === "ArrowUp" ||
        event.code === "ArrowDown" ||
        event.code === "ArrowLeft" ||
        event.code === "ArrowRight" ||
        event.code === "PageUp" ||
        event.code === "PageDown") &&
      state.editBoxCornerA &&
      state.editBoxCornerB
    ) {
      if (
        viewport.nudgeSelectionBoxByKey(event.code, {
          shift: event.shiftKey,
          alt: event.altKey,
        })
      ) {
        event.preventDefault();
        return;
      }
    }

    // Track continuous fly-camera keys (allow bare Ctrl/Meta if explicitly bound to a fly hold action,
    // while still blocking Ctrl+C/Ctrl+Z/Ctrl+W chords from triggering non-modifier fly keys)
    const isBoundFlyKey = controlsManager.isFlyKeyCode(event.code);
    const allowFlyKey =
      isBoundFlyKey &&
      (isModifierCode(event.code) || (!event.ctrlKey && !event.metaKey));
    if (allowFlyKey) {
      if (FLY_PREVENT_DEFAULT_CODES.has(event.code)) {
        event.preventDefault();
      }
      viewport.handleFlyKeyDown(event.code, { repeat: event.repeat });
      if (
        !controlsManager.matchKeyAction(event, { appMode: state.appMode })
      ) {
        return;
      }
    }

    if (event.code === "Escape") {
      if (viewport.cancelLightDrag({ revert: true })) {
        event.preventDefault();
        ui.setStatus("Cancelled lamp move.", "info");
        return;
      }
      if (viewport.cancelBoxDrag({ revert: true })) {
        event.preventDefault();
        ui.setStatus("Cancelled selection box resize/move.", "info");
        return;
      }
      if (viewport.cancelEditStroke()) {
        event.preventDefault();
        ui.setStatus("Cancelled continuous edit stroke.", "info");
        return;
      }
      if (state.lightingPopoverOpen) {
        event.preventDefault();
        setLightingPopoverOpen(false);
        return;
      }
      if (state.appMode === "edit" && state.editTool === "stamp") {
        event.preventDefault();
        exitStampMode();
        return;
      }
      if (state.appMode === "edit" && (state.editBoxCornerA || state.editBoxCornerB)) {
        event.preventDefault();
        discardSelectionBox();
      }
      return;
    }

    const actionId = controlsManager.matchKeyAction(event, {
      appMode: state.appMode,
    });
    if (!actionId) return;

    if (event.repeat && !REPEATABLE_KEY_ACTIONS.has(actionId)) {
      event.preventDefault();
      return;
    }

    event.preventDefault();

    switch (actionId) {
      case "camera.toggle_fps_look": {
        const mode = viewport.toggleCameraLookMode();
        ui.setStatus(
          mode === "fps"
            ? "FPS Mouse-Look enabled."
            : "Orbit camera mode enabled.",
          "info"
        );
        break;
      }
      case "camera.frame_craft":
        viewport.resetCamera();
        break;
      case "camera.frame_selected":
        if (!viewport.focusSelectedBlock()) {
          ui.setStatus("Select a block first to frame it.", "info");
        }
        break;
      case "view.toggle_slicer":
        slicer.setEnabled(!slicer.getState().enabled);
        break;
      case "view.slice_prev":
        slicer.step(-1);
        break;
      case "view.slice_next":
        slicer.step(1);
        break;
      case "view.toggle_render_mode":
        toggleRenderMode();
        break;
      case "view.toggle_movable_lamp": {
        const enabled = lightingManager.toggleLamp();
        ui.setStatus(
          enabled
            ? `Movable ${lightingManager.getState().lamp.mode} lamp spawned.`
            : "Movable lamp turned off.",
          "info"
        );
        break;
      }
      case "ui.open_controls":
        openControlsModal();
        break;
      case "edit.open_block_picker":
        openBlockPickerModal();
        break;
      case "hotbar.slot_1":
      case "hotbar.slot_2":
      case "hotbar.slot_3":
      case "hotbar.slot_4":
      case "hotbar.slot_5":
      case "hotbar.slot_6":
      case "hotbar.slot_7":
      case "hotbar.slot_8":
      case "hotbar.slot_9":
      case "hotbar.slot_10": {
        const slotNum = Number.parseInt(actionId.slice("hotbar.slot_".length), 10);
        if (Number.isInteger(slotNum) && slotNum >= 1 && slotNum <= HOTBAR_SLOT_COUNT) {
          activateHotbarSlot(slotNum - 1, { fromClick: false });
        }
        break;
      }
      case "tool.place":
        setActiveEditTool("place");
        break;
      case "tool.delete":
        setActiveEditTool("delete");
        break;
      case "tool.eyedropper":
        setActiveEditTool("eyedropper");
        break;
      case "tool.box_fill":
        setActiveEditTool("box_fill");
        break;
      case "tool.box_hollow":
        setActiveEditTool("box_hollow");
        break;
      case "tool.box_delete":
        setActiveEditTool("box_delete");
        break;
      case "tool.paint":
        setActiveEditTool("paint");
        break;
      case "tool.select":
        setActiveEditTool("select");
        break;
      case "edit.toggle_build_targeting": {
        const nextMode = buildModeManager.toggleTargetingMode();
        syncBuildLockUi();
        ui.setStatus(
          nextMode === "keyboard"
            ? "Build targeting: Keyboard-Based (3D voxel cursor)."
            : "Build targeting: Mouse-Based (crosshair).",
          "info"
        );
        break;
      }
      case "edit.locked_eyedropper":
        if (!viewport.triggerEyedropperAction()) {
          ui.setStatus("Aim at a block to pick it with Eyedropper.", "info");
        }
        break;
      case "edit.rotate_yaw_cw":
        rotateEditSelection("y", 1);
        break;
      case "edit.rotate_yaw_ccw":
        rotateEditSelection("y", -1);
        break;
      case "edit.rotate_pitch":
        rotateEditSelection("x", 1);
        break;
      case "edit.rotate_roll":
        rotateEditSelection("z", 1);
        break;
      case "edit.rotate_reset":
        resetEditRotation();
        break;
      case "edit.toggle_mirror":
        setEditMirrorState({ enabled: !state.editMirror.enabled });
        ui.setStatus(
          state.editMirror.enabled
            ? `Mirror symmetry ON (${state.editMirror.axis.toUpperCase()} = ${state.editMirror.plane}).`
            : "Mirror symmetry OFF.",
          "info"
        );
        break;
      case "edit.cycle_mirror_axis": {
        const order = ["x", "y", "z"];
        const nextAxis =
          order[(order.indexOf(state.editMirror.axis) + 1) % order.length];
        setEditMirrorState({ axis: nextAxis });
        ui.setStatus(`Mirror axis set to ${nextAxis.toUpperCase()}.`, "info");
        break;
      }
      case "edit.undo":
        handleEditUndo();
        break;
      case "edit.redo":
        handleEditRedo();
        break;
      default:
        break;
    }
  });

  window.addEventListener("keyup", (event) => {
    viewport.handleFlyKeyUp(event.code);
  });

  dom.blueprintSearch?.addEventListener("input", () => {
    ui.renderBlueprintList(
      state.blueprintFiles,
      dom.blueprintSearch.value,
      session.baseScene?.source_path || state.activeScene?.source_path || null,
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

  // Drag-and-drop on #drop-zone AND full viewport fallback (files only; ignore hotbar drag)
  const isFileDrag = (event) =>
    Boolean(event.dataTransfer?.types && Array.from(event.dataTransfer.types).includes("Files"));
  const dropTargets = [dom.dropZone, dom.viewportWrap].filter(Boolean);
  for (const target of dropTargets) {
    let dragDepth = 0;

    target.addEventListener("dragenter", (event) => {
      if (!isFileDrag(event)) return;
      event.preventDefault();
      dragDepth += 1;
      target.classList.add("drag-over");
    });

    target.addEventListener("dragover", (event) => {
      if (!isFileDrag(event)) return;
      event.preventDefault();
      if (event.dataTransfer) {
        event.dataTransfer.dropEffect = "copy";
      }
    });

    target.addEventListener("dragleave", (event) => {
      if (!isFileDrag(event)) return;
      event.preventDefault();
      dragDepth = Math.max(0, dragDepth - 1);
      if (dragDepth === 0) {
        target.classList.remove("drag-over");
      }
    });

    target.addEventListener("drop", (event) => {
      if (!isFileDrag(event)) return;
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
  ui.populateEditColorSelector(null, 0);
  syncEditChrome(false);
  refreshControlsUi();
  viewport.applyLightingState(lightingManager.getState());
  viewport.applyBuildModeConfig(buildModeManager.getState());
  syncLightingUi();
  syncBuildLockUi();
  syncSelectionBoxPanel();
  syncCutawayUi();
  viewport.setCutawayConfig(state.cutaway);
  syncViewportOverlayOffsets();
  ui.setStatusMetrics(
    0,
    0,
    viewport.getCameraMode(),
    slicer.getState(),
    viewport.getCameraLookMode()
  );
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
    refreshEditSourceSelector();
  } else {
    ui.renderBlueprintList([], "", null, handleSelectBlueprintFile);
    refreshDiffSelectors();
    refreshLintSelector();
    refreshEditSourceSelector();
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
