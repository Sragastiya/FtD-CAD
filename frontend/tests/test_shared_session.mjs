import assert from "node:assert/strict";
import {
  BlueprintSessionManager,
  buildBlueprintLintCacheKey,
  buildManualDiffCacheKey,
  buildSourceKeyFromScene,
  buildWorkspaceDiffCacheKey,
  buildWorkspaceLintCacheKey,
  canonicalizeLintOptions,
} from "../src/session.js";

const tests = [];

function test(name, fn) {
  tests.push({ name, fn });
}

function makeScene(id, name, sourcePath = null, extra = {}) {
  return {
    blueprint_id: id,
    name,
    source_path: sourcePath,
    game_version: "4.2.1",
    summary: { total_blocks: 120 },
    constructs: [{ construct_index: 0, name }],
    instances: { count: 120 },
    ...extra,
  };
}

function makeWorkspace(
  wsId,
  name,
  {
    revision = 0,
    dirty = false,
    undo_depth = dirty ? 1 : 0,
    source_path = null,
    _needsFullReload = false,
    scene = null,
  } = {}
) {
  return {
    workspace_id: wsId,
    name,
    source_path,
    revision,
    dirty,
    undo_depth,
    can_undo: undo_depth > 0,
    can_redo: false,
    _needsFullReload,
    scene:
      scene ||
      makeScene(`${wsId}_r${revision}`, name, source_path, {
        summary: { total_blocks: 120 + revision },
      }),
  };
}

test("canonicalizeLintOptions normalizes defaults, armor_targets order/dupes, and finite numbers", () => {
  const defaultKey = canonicalizeLintOptions();
  const explicitDefaultKey = canonicalizeLintOptions({
    include_surrounding_armor: true,
    armor_targets: ["volatile", "heart", "heart", "  HEART "],
    enable_armor_rules: true,
    enable_volatility_rules: true,
    enable_structural_rules: true,
    min_armor_m: undefined,
    min_armor_ac: null,
    min_chokepoint_blocks: "",
    min_chokepoint_pct: Number.NaN,
  });
  assert.equal(defaultKey, explicitDefaultKey);

  const emptyTargetsKey = canonicalizeLintOptions({ armor_targets: [] });
  assert.notEqual(defaultKey, emptyTargetsKey);

  const withThresholdsA = canonicalizeLintOptions({
    armor_targets: ["engines", "weapons", "heart"],
    min_armor_m: "3",
    min_armor_ac: "25.5",
    min_chokepoint_blocks: 12.2,
    min_chokepoint_pct: -0,
  });
  const withThresholdsB = canonicalizeLintOptions({
    armor_targets: ["heart", "engines", "weapons"],
    min_armor_m: 3,
    min_armor_ac: 25.5,
    min_chokepoint_blocks: 12,
    min_chokepoint_pct: 0,
  });
  assert.equal(withThresholdsA, withThresholdsB);

  const diffMinArmorM = canonicalizeLintOptions({ min_armor_m: 4 });
  assert.notEqual(defaultKey, diffMinArmorM);

  const nonFinite = canonicalizeLintOptions({
    min_armor_m: Number.POSITIVE_INFINITY,
    min_armor_ac: Number.NEGATIVE_INFINITY,
  });
  assert.equal(defaultKey, nonFinite);
});

test("buildSourceKeyFromScene resolves uploaded, path, fallback id, and null scenes", () => {
  assert.equal(buildSourceKeyFromScene(null), null);
  assert.equal(buildSourceKeyFromScene({}), null);

  const pathScene = makeScene("bp_1", "Destroyer", "C:\\Blueprints\\Destroyer.blueprint");
  assert.equal(
    buildSourceKeyFromScene(pathScene, []),
    "path:C:\\Blueprints\\Destroyer.blueprint"
  );

  // Uploaded ID takes precedence over source_path
  assert.equal(buildSourceKeyFromScene(pathScene, ["bp_1"]), "id:bp_1");
  assert.equal(
    buildSourceKeyFromScene(pathScene, [{ blueprint_id: "bp_1", name: "Destroyer" }]),
    "id:bp_1"
  );
  assert.equal(buildSourceKeyFromScene(pathScene, new Set(["bp_1"])), "id:bp_1");

  // Scene with no source_path falls back to id
  const uploadOnly = makeScene("bp_upload", "UploadedShip", null);
  assert.equal(buildSourceKeyFromScene(uploadOnly, []), "id:bp_upload");
});

test("cache key builders are deterministic, collision-safe, and sensitive to parameters", () => {
  assert.equal(buildWorkspaceDiffCacheKey("", 0, false), null);
  assert.equal(buildManualDiffCacheKey("path:a", "", false), null);
  assert.equal(buildWorkspaceLintCacheKey(null, 0, {}), null);
  assert.equal(buildBlueprintLintCacheKey("", {}), null);

  const d1 = buildWorkspaceDiffCacheKey("ws_1", 2, false);
  const d2 = buildWorkspaceDiffCacheKey("ws_1", 2, false);
  const d3 = buildWorkspaceDiffCacheKey("ws_1", 3, false);
  const d4 = buildWorkspaceDiffCacheKey("ws_1", 2, true);
  assert.equal(d1, d2);
  assert.notEqual(d1, d3);
  assert.notEqual(d1, d4);

  const m1 = buildManualDiffCacheKey("path:C:\\a:b", "path:C:\\c", true);
  const m2 = buildManualDiffCacheKey("path:C:\\a", "b:path:C:\\c", true);
  assert.notEqual(m1, m2);

  const l1 = buildWorkspaceLintCacheKey("ws_1", 1, {
    armor_targets: ["volatile", "heart"],
  });
  const l2 = buildWorkspaceLintCacheKey("ws_1", 1, {
    armor_targets: ["heart", "volatile"],
  });
  const l3 = buildWorkspaceLintCacheKey("ws_1", 2, {
    armor_targets: ["heart", "volatile"],
  });
  const l4 = buildWorkspaceLintCacheKey("ws_1", 1, {
    armor_targets: ["heart", "volatile"],
    min_armor_m: 2,
  });
  assert.equal(l1, l2);
  assert.notEqual(l1, l3);
  assert.notEqual(l1, l4);

  const b1 = buildBlueprintLintCacheKey("path:ship.blueprint", { min_armor_m: 2 });
  const b2 = buildBlueprintLintCacheKey("path:ship.blueprint", { min_armor_m: 3 });
  assert.notEqual(b1, b2);
});

test("empty initial state across all 4 modes", () => {
  const session = new BlueprintSessionManager();

  assert.equal(session.sourceKind, "none");
  assert.equal(session.sourceKey, null);
  assert.equal(session.hasDirtyWorkspace(), false);
  assert.equal(session.getActiveCraftKey(), null);
  assert.equal(session.getActiveCraftName(), null);
  assert.equal(session.needsDirtySwitchConfirm("path:foo.blueprint"), false);
  assert.equal(session.shouldPreserveCameraForCraft("path:foo.blueprint"), false);

  assert.deepEqual(session.resolveModeEntryPlan("inspect"), {
    action: "empty",
    preserveCamera: false,
  });
  assert.deepEqual(session.resolveModeEntryPlan("edit"), {
    action: "empty",
    preserveCamera: false,
  });
  assert.deepEqual(session.resolveModeEntryPlan("lint"), {
    action: "empty",
    preserveCamera: false,
  });

  const diffPlan = session.resolveModeEntryPlan("diff");
  assert.equal(diffPlan.action, "show_manual_diff");
  assert.equal(diffPlan.data, null);
  assert.equal(diffPlan.canReturnToLiveDiff, false);
  assert.equal(diffPlan.preferredBaseKey, null);
  assert.equal(diffPlan.preserveCamera, false);
});

test("full lifecycle: Load -> Inspect -> Edit -> Dirty -> Inspect -> Compare -> Manual A/B -> Live Diff -> New Edit", () => {
  const session = new BlueprintSessionManager();
  const pathA = "C:\\FtD\\Cruiser.blueprint";
  const keyA = `path:${pathA}`;
  const sceneA = makeScene("bp_cruiser", "Cruiser", pathA);

  // 1. Load blueprint A
  session.setLoadedBlueprint(sceneA, { sourceKind: "path", sourceKey: keyA });
  assert.equal(session.sourceKind, "path");
  assert.equal(session.sourceKey, keyA);
  assert.equal(session.getActiveCraftName(), "Cruiser");

  // 2. Inspect (first render -> preserveCamera false, then mark rendered)
  const inspectClean = session.resolveModeEntryPlan("inspect");
  assert.equal(inspectClean.action, "render_inspect");
  assert.equal(inspectClean.scene, sceneA);
  assert.equal(inspectClean.isEdited, false);
  assert.equal(inspectClean.craftKey, keyA);
  assert.equal(inspectClean.preserveCamera, false);
  session.markRenderedCraft(inspectClean.craftKey);

  // 3. Inspect -> Edit (auto_open_workspace with camera preservation & 404 fallback path)
  const editAutoOpen = session.resolveModeEntryPlan("edit");
  assert.deepEqual(editAutoOpen, {
    action: "auto_open_workspace",
    blueprintId: "bp_cruiser",
    fallbackPath: pathA,
    craftKey: keyA,
    preserveCamera: true,
  });

  // Attach newly opened clean workspace
  const ws0 = makeWorkspace("ws_cruiser", "Cruiser", {
    revision: 0,
    dirty: false,
    source_path: pathA,
  });
  session.attachWorkspace(ws0, { sourceKind: "path", sourceKey: keyA });
  assert.equal(session.baseScene, sceneA);
  assert.equal(session.hasDirtyWorkspace(), false);

  const editRender = session.resolveModeEntryPlan("edit");
  assert.deepEqual(editRender, {
    action: "render_workspace",
    workspaceId: "ws_cruiser",
    craftKey: keyA,
    preserveCamera: true,
  });

  // Verify _needsFullReload triggers sync_workspace
  session.workspace._needsFullReload = true;
  assert.equal(session.resolveModeEntryPlan("edit").action, "sync_workspace");
  session.workspace._needsFullReload = false;

  // 4. Perform edit op (revision 1, dirty: true)
  const ws1 = makeWorkspace("ws_cruiser", "Cruiser Mk2", {
    revision: 1,
    dirty: true,
    undo_depth: 1,
    source_path: pathA,
  });
  session.attachWorkspace(ws1);
  assert.equal(session.hasDirtyWorkspace(), true);
  assert.equal(session.baseScene, sceneA);
  assert.equal(session.getActiveCraftName(), "Cruiser Mk2");

  // 5. Inspect reflects live edited scene + isEdited: true + camera preserved
  const inspectEdited = session.resolveModeEntryPlan("inspect");
  assert.equal(inspectEdited.action, "render_inspect");
  assert.equal(inspectEdited.scene, ws1.scene);
  assert.equal(inspectEdited.isEdited, true);
  assert.equal(inspectEdited.editCount, 1);
  assert.equal(inspectEdited.workspaceId, "ws_cruiser");
  assert.equal(inspectEdited.revision, 1);
  assert.equal(inspectEdited.craftKey, keyA);
  assert.equal(inspectEdited.preserveCamera, true);

  // 6. Compare auto-triggers live CAD workspace diff
  const diffFetch1 = session.resolveModeEntryPlan("diff", { alignOrigin: false });
  assert.equal(diffFetch1.action, "fetch_workspace_diff");
  assert.equal(diffFetch1.workspaceId, "ws_cruiser");
  assert.equal(diffFetch1.revision, 1);
  assert.equal(diffFetch1.alignOrigin, false);
  assert.equal(diffFetch1.mode, "auto_workspace");
  assert.equal(diffFetch1.preserveCamera, true);
  assert.equal(diffFetch1.craftKey, keyA);

  const fakeDiff1 = { diff_id: "diff_r1", summary: { added: 1 } };
  session.recordDiffResult({
    key: diffFetch1.cacheKey,
    data: fakeDiff1,
    sourceKind: "workspace",
    workspaceId: "ws_cruiser",
    revision: 1,
  });

  // 7. Repeat tab bounce to Compare hits cache
  const diffCached = session.resolveModeEntryPlan("diff", { alignOrigin: false });
  assert.equal(diffCached.action, "use_cached_diff");
  assert.equal(diffCached.data, fakeDiff1);
  assert.equal(diffCached.mode, "auto_workspace");
  assert.equal(diffCached.preserveCamera, true);

  // Align origin toggle misses cache
  const diffAligned = session.resolveModeEntryPlan("diff", { alignOrigin: true });
  assert.equal(diffAligned.action, "fetch_workspace_diff");
  assert.equal(diffAligned.alignOrigin, true);

  // 8. Toggle Manual A/B
  session.setDiffMode("manual_ab");
  const manualPlanEmpty = session.resolveModeEntryPlan("diff");
  assert.equal(manualPlanEmpty.action, "show_manual_diff");
  assert.equal(manualPlanEmpty.data, null);
  assert.equal(manualPlanEmpty.canReturnToLiveDiff, true);
  assert.equal(manualPlanEmpty.preferredBaseKey, keyA);
  assert.equal(manualPlanEmpty.preserveCamera, false);

  // 9. Back to Live CAD Diff immediately reuses cached workspace diff
  session.setDiffMode("auto_workspace");
  const backToLive = session.resolveModeEntryPlan("diff", { alignOrigin: false });
  assert.equal(backToLive.action, "use_cached_diff");
  assert.equal(backToLive.data, fakeDiff1);

  // Switch back to Manual A/B and record a manual A/B diff
  session.setDiffMode("manual_ab");
  const manualDiffData = { diff_id: "diff_manual" };
  session.recordDiffResult({
    key: buildManualDiffCacheKey(keyA, "path:Other.blueprint", true),
    data: manualDiffData,
    sourceKind: "manual",
  });
  const manualPlanFilled = session.resolveModeEntryPlan("diff");
  assert.equal(manualPlanFilled.action, "show_manual_diff");
  assert.equal(manualPlanFilled.data, manualDiffData);
  assert.equal(manualPlanFilled.canReturnToLiveDiff, true);

  // 10. New edit automatically re-enables auto_workspace & invalidates old revision cache
  const ws2 = makeWorkspace("ws_cruiser", "Cruiser Mk2", {
    revision: 2,
    dirty: true,
    undo_depth: 2,
    source_path: pathA,
  });
  session.attachWorkspace(ws2);
  assert.equal(session.diffMode, "auto_workspace");

  const diffFetch2 = session.resolveModeEntryPlan("diff", { alignOrigin: false });
  assert.equal(diffFetch2.action, "fetch_workspace_diff");
  assert.equal(diffFetch2.revision, 2);
  assert.notEqual(diffFetch2.cacheKey, diffFetch1.cacheKey);

  // Also test workspace cache explicitly invalidated on revision bump when in auto_workspace
  session.recordDiffResult({
    key: diffFetch2.cacheKey,
    data: { diff_id: "diff_r2" },
    sourceKind: "workspace",
    workspaceId: "ws_cruiser",
    revision: 2,
  });
  const ws3 = makeWorkspace("ws_cruiser", "Cruiser Mk2", {
    revision: 3,
    dirty: true,
    undo_depth: 3,
    source_path: pathA,
  });
  session.attachWorkspace(ws3);
  assert.equal(session.diffCache.key, null);
  assert.equal(session.diffCache.data, null);
});

test("Lint auto-run, canonical options & revision cache keys, and manual override", () => {
  const session = new BlueprintSessionManager();
  const pathA = "C:\\FtD\\Frigate.blueprint";
  const keyA = `path:${pathA}`;
  const pathB = "C:\\FtD\\Destroyer.blueprint";
  const keyB = `path:${pathB}`;
  const sceneA = makeScene("bp_frigate", "Frigate", pathA);

  session.setLoadedBlueprint(sceneA, { sourceKind: "path", sourceKey: keyA });
  session.markRenderedCraft(keyA);

  const opts1 = {
    include_surrounding_armor: true,
    armor_targets: ["volatile", "heart"],
    enable_armor_rules: true,
    enable_volatility_rules: true,
    enable_structural_rules: true,
    min_armor_m: 2,
  };
  const optsReordered = {
    include_surrounding_armor: true,
    armor_targets: ["heart", "volatile"],
    enable_armor_rules: true,
    enable_volatility_rules: true,
    enable_structural_rules: true,
    min_armor_m: 2,
  };
  const optsChangedThreshold = {
    ...optsReordered,
    min_armor_m: 3,
  };

  // Unedited blueprint lint
  const planBp1 = session.resolveModeEntryPlan("lint", { lintOptions: opts1 });
  assert.equal(planBp1.action, "fetch_blueprint_lint");
  assert.equal(planBp1.blueprintId, "bp_frigate");
  assert.equal(planBp1.fallbackPath, pathA);
  assert.equal(planBp1.targetKey, keyA);
  assert.equal(planBp1.preserveCamera, true);

  const lintDataA = { lint_id: "lint_a" };
  session.recordLintResult({
    key: planBp1.cacheKey,
    data: lintDataA,
    sourceKind: "blueprint",
    targetKey: keyA,
  });

  // Reordered armor_targets hits cache
  const planBpHit = session.resolveModeEntryPlan("lint", {
    lintOptions: optsReordered,
  });
  assert.equal(planBpHit.action, "use_cached_lint");
  assert.equal(planBpHit.data, lintDataA);
  assert.equal(planBpHit.isWorkspace, false);
  assert.equal(planBpHit.isEdited, false);
  assert.equal(planBpHit.preserveCamera, true);

  // Changing min_armor_m invalidates cache key
  const planBpMiss = session.resolveModeEntryPlan("lint", {
    lintOptions: optsChangedThreshold,
  });
  assert.equal(planBpMiss.action, "fetch_blueprint_lint");
  assert.notEqual(planBpMiss.cacheKey, planBp1.cacheKey);

  // Open workspace -> Lint switches to workspace lint
  const ws0 = makeWorkspace("ws_frigate", "Frigate", {
    revision: 0,
    dirty: false,
    source_path: pathA,
  });
  session.attachWorkspace(ws0);

  const planWs0 = session.resolveModeEntryPlan("lint", { lintOptions: opts1 });
  assert.equal(planWs0.action, "fetch_workspace_lint");
  assert.equal(planWs0.workspaceId, "ws_frigate");
  assert.equal(planWs0.revision, 0);
  assert.equal(planWs0.isEdited, false);
  assert.equal(planWs0.preserveCamera, true);

  const lintDataWs0 = { lint_id: "lint_ws_r0" };
  session.recordLintResult({
    key: planWs0.cacheKey,
    data: lintDataWs0,
    sourceKind: "workspace",
    workspaceId: "ws_frigate",
    revision: 0,
  });

  const planWs0Hit = session.resolveModeEntryPlan("lint", {
    lintOptions: optsReordered,
  });
  assert.equal(planWs0Hit.action, "use_cached_lint");
  assert.equal(planWs0Hit.data, lintDataWs0);
  assert.equal(planWs0Hit.isWorkspace, true);
  assert.equal(planWs0Hit.isEdited, false);

  // Edit op bumps revision -> invalidates old workspace lint cache
  const ws1 = makeWorkspace("ws_frigate", "Frigate", {
    revision: 1,
    dirty: true,
    undo_depth: 1,
    source_path: pathA,
  });
  session.attachWorkspace(ws1);
  assert.equal(session.lintCache.key, null);

  const planWs1 = session.resolveModeEntryPlan("lint", { lintOptions: opts1 });
  assert.equal(planWs1.action, "fetch_workspace_lint");
  assert.equal(planWs1.revision, 1);
  assert.equal(planWs1.isEdited, true);

  // Manual override selects another blueprint
  session.setLintManualOverride(true);
  const planManualFetch = session.resolveModeEntryPlan("lint", {
    lintOptions: opts1,
    manualLintTargetKey: keyB,
  });
  assert.equal(planManualFetch.action, "fetch_manual_lint");
  assert.equal(planManualFetch.targetKey, keyB);
  assert.equal(planManualFetch.isManualOverride, true);
  assert.equal(planManualFetch.preserveCamera, false);
  assert.equal(planManualFetch.craftKey, keyB);

  const lintDataB = { lint_id: "lint_b" };
  session.recordLintResult({
    key: planManualFetch.cacheKey,
    data: lintDataB,
    sourceKind: "blueprint",
    targetKey: keyB,
  });
  session.markRenderedCraft(keyB);

  const planManualHit = session.resolveModeEntryPlan("lint", {
    lintOptions: optsReordered,
    manualLintTargetKey: keyB,
  });
  assert.equal(planManualHit.action, "use_cached_lint");
  assert.equal(planManualHit.data, lintDataB);
  assert.equal(planManualHit.isManualOverride, true);
  assert.equal(planManualHit.preserveCamera, true);

  // Reset override returns to active workspace craft (camera resets because last rendered was keyB)
  session.setLintManualOverride(false);
  const planBackToActive = session.resolveModeEntryPlan("lint", {
    lintOptions: opts1,
    manualLintTargetKey: keyB,
  });
  assert.equal(planBackToActive.action, "fetch_workspace_lint");
  assert.equal(planBackToActive.workspaceId, "ws_frigate");
  assert.equal(planBackToActive.preserveCamera, false);

  // Making a new edit while manual override is true automatically clears lintManualOverride
  session.setLintManualOverride(true);
  const ws2 = makeWorkspace("ws_frigate", "Frigate", {
    revision: 2,
    dirty: true,
    undo_depth: 2,
    source_path: pathA,
  });
  session.attachWorkspace(ws2);
  assert.equal(session.lintManualOverride, false);
});

test("dirty-workspace confirmation guard across clean, dirty, same-key, blank, and undo-to-clean", () => {
  const session = new BlueprintSessionManager();
  const keyA = "path:C:\\FtD\\ShipA.blueprint";
  const keyB = "path:C:\\FtD\\ShipB.blueprint";
  const sceneA = makeScene("bp_a", "ShipA", "C:\\FtD\\ShipA.blueprint");

  session.setLoadedBlueprint(sceneA, { sourceKind: "path", sourceKey: keyA });
  assert.equal(session.needsDirtySwitchConfirm(keyB), false);
  assert.equal(session.needsDirtySwitchConfirm("__blank__"), false);

  // Clean workspace: no confirm needed
  const wsClean = makeWorkspace("ws_a", "ShipA", {
    revision: 0,
    dirty: false,
    undo_depth: 0,
    source_path: "C:\\FtD\\ShipA.blueprint",
  });
  session.attachWorkspace(wsClean);
  assert.equal(session.needsDirtySwitchConfirm(keyB), false);
  assert.equal(session.needsDirtySwitchConfirm("__blank__"), false);

  // Dirty workspace: confirm on different key, blank, or null; NOT on same sourceKey
  const wsDirty = makeWorkspace("ws_a", "ShipA", {
    revision: 1,
    dirty: true,
    undo_depth: 1,
    source_path: "C:\\FtD\\ShipA.blueprint",
  });
  session.attachWorkspace(wsDirty);
  assert.equal(session.needsDirtySwitchConfirm(keyA), false);
  assert.equal(session.needsDirtySwitchConfirm(keyB), true);
  assert.equal(session.needsDirtySwitchConfirm("id:uploaded_1"), true);
  assert.equal(session.needsDirtySwitchConfirm("__blank__"), true);
  assert.equal(session.needsDirtySwitchConfirm(""), true);
  assert.equal(session.needsDirtySwitchConfirm(null), true);

  // Undo back to clean (dirty: false): no confirm needed again
  const wsUndone = makeWorkspace("ws_a", "ShipA", {
    revision: 2,
    dirty: false,
    undo_depth: 0,
    source_path: "C:\\FtD\\ShipA.blueprint",
  });
  session.attachWorkspace(wsUndone);
  assert.equal(session.hasDirtyWorkspace(), false);
  assert.equal(session.needsDirtySwitchConfirm(keyB), false);
  assert.equal(session.needsDirtySwitchConfirm("__blank__"), false);
  assert.equal(session.getInspectViewState().isEdited, false);
  assert.equal(session.getInspectViewState().scene, sceneA);
  assert.equal(session.resolveModeEntryPlan("diff").canReturnToLiveDiff, false);
});

test("New Blank craft flows across all 4 modes", () => {
  const session = new BlueprintSessionManager();
  const wsBlank0 = makeWorkspace("ws_blank_1", "New Blueprint", {
    revision: 0,
    dirty: false,
    undo_depth: 0,
  });

  session.attachWorkspace(wsBlank0, { sourceKind: "blank" });
  assert.equal(session.sourceKind, "blank");
  assert.equal(session.sourceKey, "blank:ws_blank_1");
  assert.equal(session.baseScene, null);
  assert.equal(session.getActiveCraftKey(), "blank:ws_blank_1");

  // Edit mode renders blank workspace
  const editPlan = session.resolveModeEntryPlan("edit");
  assert.equal(editPlan.action, "render_workspace");
  assert.equal(editPlan.workspaceId, "ws_blank_1");
  session.markRenderedCraft("blank:ws_blank_1");

  // Inspect shows blank craft with isEdited: true and preserves camera
  const inspectBlank = session.resolveModeEntryPlan("inspect");
  assert.equal(inspectBlank.action, "render_inspect");
  assert.equal(inspectBlank.scene, wsBlank0.scene);
  assert.equal(inspectBlank.isEdited, true);
  assert.equal(inspectBlank.preserveCamera, true);

  // Lint audits blank workspace
  const lintBlank = session.resolveModeEntryPlan("lint");
  assert.equal(lintBlank.action, "fetch_workspace_lint");
  assert.equal(lintBlank.workspaceId, "ws_blank_1");
  assert.equal(lintBlank.preserveCamera, true);

  // Compare when blank is clean shows manual diff with preferredBaseKey: null
  const diffCleanBlank = session.resolveModeEntryPlan("diff");
  assert.equal(diffCleanBlank.action, "show_manual_diff");
  assert.equal(diffCleanBlank.preferredBaseKey, null);
  assert.equal(diffCleanBlank.canReturnToLiveDiff, false);

  // Edit blank craft (dirty: true) -> Compare auto-diffs blank vs edits
  const wsBlank1 = makeWorkspace("ws_blank_1", "Prototype Hull", {
    revision: 1,
    dirty: true,
    undo_depth: 1,
  });
  session.attachWorkspace(wsBlank1);
  assert.equal(session.sourceKind, "blank");
  assert.equal(session.sourceKey, "blank:ws_blank_1");
  assert.equal(session.getActiveCraftName(), "Prototype Hull");
  assert.equal(session.needsDirtySwitchConfirm("__blank__"), true);
  assert.equal(session.needsDirtySwitchConfirm("blank:ws_blank_1"), false);

  const diffDirtyBlank = session.resolveModeEntryPlan("diff");
  assert.equal(diffDirtyBlank.action, "fetch_workspace_diff");
  assert.equal(diffDirtyBlank.workspaceId, "ws_blank_1");
  assert.equal(diffDirtyBlank.revision, 1);
  assert.equal(diffDirtyBlank.mode, "auto_workspace");
  assert.equal(diffDirtyBlank.preserveCamera, true);

  // Switching to a path blueprint replaces blank workspace cleanly
  const sceneReal = makeScene("bp_real", "RealShip", "C:\\FtD\\Real.blueprint");
  session.setLoadedBlueprint(sceneReal, {
    sourceKind: "path",
    sourceKey: "path:C:\\FtD\\Real.blueprint",
  });
  assert.equal(session.sourceKind, "path");
  assert.equal(session.workspace, null);
  assert.equal(session.baseScene, sceneReal);
  assert.equal(session.shouldPreserveCameraForCraft("path:C:\\FtD\\Real.blueprint"), false);
});

test("switching blueprints directly in Edit mode and reloading same blueprint in Inspect", () => {
  const session = new BlueprintSessionManager();
  const keyA = "path:C:\\FtD\\A.blueprint";
  const keyB = "path:C:\\FtD\\B.blueprint";
  const sceneA = makeScene("bp_a", "ShipA", "C:\\FtD\\A.blueprint");

  session.setLoadedBlueprint(sceneA, { sourceKind: "path", sourceKey: keyA });
  const wsA = makeWorkspace("ws_a", "ShipA", {
    revision: 1,
    dirty: true,
    source_path: "C:\\FtD\\A.blueprint",
  });
  session.attachWorkspace(wsA);
  session.setDiffMode("manual_ab");
  session.setLintManualOverride(true);
  session.recordLintResult({
    key: buildWorkspaceLintCacheKey("ws_a", 1, {}),
    data: { lint_id: "lint_ws_a" },
    sourceKind: "workspace",
    workspaceId: "ws_a",
    revision: 1,
  });

  // Re-selecting same sourceKey in setLoadedBlueprint keeps workspace and caches
  session.setLoadedBlueprint(sceneA, { sourceKind: "path", sourceKey: keyA });
  assert.equal(session.workspace, wsA);
  assert.equal(session.lintCache.data?.lint_id, "lint_ws_a");

  // Opening a copy of a different blueprint in Edit clears baseScene, caches, and overrides
  const wsB = makeWorkspace("ws_b", "ShipB", {
    revision: 0,
    dirty: false,
    source_path: "C:\\FtD\\B.blueprint",
  });
  session.attachWorkspace(wsB, { sourceKind: "path", sourceKey: keyB });
  assert.equal(session.sourceKey, keyB);
  assert.equal(session.baseScene, null);
  assert.equal(session.diffMode, "auto_workspace");
  assert.equal(session.lintManualOverride, false);
  assert.equal(session.lintCache.key, null);

  // Even without baseScene, Inspect renders wsB.scene as clean (isEdited: false)
  const inspectB = session.getInspectViewState();
  assert.equal(inspectB.scene, wsB.scene);
  assert.equal(inspectB.isEdited, false);
});

test("resetOnCatalogRebuild wipes all session state, caches, and lastRenderedCraftKey", () => {
  const session = new BlueprintSessionManager();
  const keyA = "id:bp_upload_42";
  const sceneA = makeScene("bp_upload_42", "UploadCraft", null);
  session.setLoadedBlueprint(sceneA, { sourceKind: "upload", sourceKey: keyA });
  session.attachWorkspace(
    makeWorkspace("ws_42", "UploadCraft", { revision: 2, dirty: true })
  );
  session.setDiffMode("manual_ab");
  session.setLintManualOverride(true);
  session.recordDiffResult({
    key: "k_diff",
    data: { diff_id: "d1" },
    sourceKind: "manual",
  });
  session.recordLintResult({
    key: "k_lint",
    data: { lint_id: "l1" },
    sourceKind: "workspace",
    workspaceId: "ws_42",
    revision: 2,
  });
  session.markRenderedCraft(keyA);

  session.resetOnCatalogRebuild();

  assert.equal(session.sourceKind, "none");
  assert.equal(session.sourceKey, null);
  assert.equal(session.sourceName, null);
  assert.equal(session.baseScene, null);
  assert.equal(session.workspace, null);
  assert.equal(session.diffMode, "auto_workspace");
  assert.equal(session.lintManualOverride, false);
  assert.deepEqual(session.diffCache, {
    key: null,
    data: null,
    sourceKind: null,
    workspaceId: null,
    revision: null,
  });
  assert.deepEqual(session.lintCache, {
    key: null,
    data: null,
    sourceKind: null,
    workspaceId: null,
    revision: null,
    targetKey: null,
  });
  assert.equal(session.lastRenderedCraftKey, null);
  assert.equal(session.shouldPreserveCameraForCraft(keyA), false);
  assert.equal(session.resolveModeEntryPlan("inspect").action, "empty");
  assert.equal(session.resolveModeEntryPlan("edit").action, "empty");
  assert.equal(session.resolveModeEntryPlan("lint").action, "empty");
  assert.equal(session.resolveModeEntryPlan("diff").data, null);
});

test("review regressions: sync_inspect_workspace, discardWorkspace on reload, and replacingCraft sourceName", () => {
  const session = new BlueprintSessionManager();
  const pathA = "C:\\FtD\\ShipA.blueprint";
  const keyA = `path:${pathA}`;
  const sceneA = makeScene("bp_a", "Ship A", pathA);

  session.setLoadedBlueprint(sceneA, { sourceKind: "path", sourceKey: keyA });
  session.markRenderedCraft(keyA);

  // Off-edit-mode delta sets _needsFullReload -> Inspect returns sync_inspect_workspace
  const wsDirtyStale = makeWorkspace("ws_a", "Ship A", {
    revision: 2,
    dirty: true,
    undo_depth: 2,
    source_path: pathA,
    _needsFullReload: true,
  });
  session.attachWorkspace(wsDirtyStale);
  const inspectPlan = session.resolveModeEntryPlan("inspect");
  assert.equal(inspectPlan.action, "sync_inspect_workspace");
  assert.equal(inspectPlan.workspaceId, "ws_a");
  assert.equal(inspectPlan.preserveCamera, true);

  // Explicit reload of same craft with discardWorkspace clears dirty workspace
  session.setLoadedBlueprint(sceneA, {
    sourceKind: "path",
    sourceKey: keyA,
    discardWorkspace: true,
  });
  assert.equal(session.workspace, null);
  assert.equal(session.hasDirtyWorkspace(), false);
  assert.equal(session.getInspectViewState().isEdited, false);

  // Replacing craft with nameless scene does not inherit previous craft's sourceName
  const sceneNameless = { blueprint_id: "bp_b", source_path: "C:\\FtD\\ShipB.blueprint", name: "" };
  session.setLoadedBlueprint(sceneNameless, {
    sourceKind: "path",
    sourceKey: "path:C:\\FtD\\ShipB.blueprint",
  });
  assert.equal(session.sourceName, null);
});

let passed = 0;
let failed = 0;
for (const { name, fn } of tests) {
  try {
    fn();
    passed += 1;
    console.log(`PASS: ${name}`);
  } catch (err) {
    failed += 1;
    console.error(`FAIL: ${name}`);
    console.error(err);
  }
}

console.log(`\nShared session tests: ${passed} passed, ${failed} failed.`);
if (failed > 0) {
  process.exit(1);
}
