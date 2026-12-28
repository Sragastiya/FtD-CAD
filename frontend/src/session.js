const DEFAULT_ARMOR_TARGETS = ["heart", "volatile"];

function normalizeOptionalInt(value) {
  if (value === undefined || value === null || value === "") return null;
  const num = Number(value);
  if (!Number.isFinite(num)) return null;
  const rounded = Math.round(num);
  return Object.is(rounded, -0) ? 0 : rounded;
}

function normalizeOptionalFloat(value) {
  if (value === undefined || value === null || value === "") return null;
  const num = Number(value);
  if (!Number.isFinite(num)) return null;
  return Object.is(num, -0) ? 0 : num;
}

function normalizeRevision(revision) {
  const num = Number(revision);
  if (!Number.isFinite(num)) return 0;
  const truncated = Math.trunc(num);
  return Object.is(truncated, -0) ? 0 : truncated;
}

function inferSourceKindFromKey(sourceKey) {
  if (typeof sourceKey !== "string" || !sourceKey) return "none";
  if (sourceKey.startsWith("path:")) return "path";
  if (sourceKey.startsWith("id:")) return "upload";
  if (sourceKey.startsWith("blank:")) return "blank";
  return "none";
}

function createEmptyDiffCache() {
  return {
    key: null,
    data: null,
    sourceKind: null,
    workspaceId: null,
    revision: null,
  };
}

function createEmptyLintCache() {
  return {
    key: null,
    data: null,
    sourceKind: null,
    workspaceId: null,
    revision: null,
    targetKey: null,
  };
}

/**
 * Produce a deterministic canonical JSON string key for vulnerability lint
 * request options. Identical semantic configurations (for example, reordered
 * or duplicated `armor_targets`) always produce the exact same key.
 */
export function canonicalizeLintOptions(opts = {}) {
  const source = opts && typeof opts === "object" ? opts : {};

  let normalizedTargets;
  if (Array.isArray(source.armor_targets)) {
    const seen = new Set();
    for (const raw of source.armor_targets) {
      if (typeof raw !== "string") continue;
      const trimmed = raw.trim().toLowerCase();
      if (trimmed) {
        seen.add(trimmed);
      }
    }
    normalizedTargets = Array.from(seen).sort();
  } else {
    normalizedTargets = [...DEFAULT_ARMOR_TARGETS];
  }

  const normalized = {
    include_surrounding_armor:
      source.include_surrounding_armor === undefined
        ? true
        : Boolean(source.include_surrounding_armor),
    armor_targets: normalizedTargets,
    enable_armor_rules:
      source.enable_armor_rules === undefined
        ? true
        : Boolean(source.enable_armor_rules),
    enable_volatility_rules:
      source.enable_volatility_rules === undefined
        ? true
        : Boolean(source.enable_volatility_rules),
    enable_structural_rules:
      source.enable_structural_rules === undefined
        ? true
        : Boolean(source.enable_structural_rules),
    min_armor_m: normalizeOptionalInt(source.min_armor_m),
    min_armor_ac: normalizeOptionalFloat(source.min_armor_ac),
    min_chokepoint_blocks: normalizeOptionalInt(source.min_chokepoint_blocks),
    min_chokepoint_pct: normalizeOptionalFloat(source.min_chokepoint_pct),
  };

  return JSON.stringify(normalized);
}

/**
 * Derive the canonical blueprint source key (`"id:<bp_id>"` or `"path:<path>"`)
 * from a loaded scene payload and optional uploaded blueprint ID registry.
 */
export function buildSourceKeyFromScene(sceneData, uploadedBlueprintIds = []) {
  if (!sceneData || typeof sceneData !== "object") return null;

  const blueprintId =
    typeof sceneData.blueprint_id === "string" && sceneData.blueprint_id.trim()
      ? sceneData.blueprint_id.trim()
      : null;
  const sourcePath =
    typeof sceneData.source_path === "string" && sceneData.source_path.trim()
      ? sceneData.source_path.trim()
      : null;

  let isUploaded = false;
  if (blueprintId && uploadedBlueprintIds) {
    if (uploadedBlueprintIds instanceof Set) {
      isUploaded = uploadedBlueprintIds.has(blueprintId);
    } else if (Array.isArray(uploadedBlueprintIds)) {
      isUploaded = uploadedBlueprintIds.some((entry) =>
        typeof entry === "string"
          ? entry === blueprintId
          : Boolean(
              entry &&
                typeof entry === "object" &&
                entry.blueprint_id === blueprintId
            )
      );
    }
  }

  if (isUploaded && blueprintId) {
    return `id:${blueprintId}`;
  }
  if (sourcePath) {
    return `path:${sourcePath}`;
  }
  if (blueprintId) {
    return `id:${blueprintId}`;
  }
  return null;
}

export function buildWorkspaceDiffCacheKey(workspaceId, revision, alignOrigin) {
  if (typeof workspaceId !== "string" || !workspaceId.trim()) return null;
  return JSON.stringify([
    "ws_diff",
    workspaceId.trim(),
    normalizeRevision(revision),
    Boolean(alignOrigin),
  ]);
}

export function buildManualDiffCacheKey(baseKey, targetKey, alignOrigin) {
  if (
    typeof baseKey !== "string" ||
    !baseKey.trim() ||
    typeof targetKey !== "string" ||
    !targetKey.trim()
  ) {
    return null;
  }
  return JSON.stringify([
    "manual_diff",
    baseKey.trim(),
    targetKey.trim(),
    Boolean(alignOrigin),
  ]);
}

export function buildWorkspaceLintCacheKey(workspaceId, revision, lintOptions) {
  if (typeof workspaceId !== "string" || !workspaceId.trim()) return null;
  return JSON.stringify([
    "ws_lint",
    workspaceId.trim(),
    normalizeRevision(revision),
    canonicalizeLintOptions(lintOptions),
  ]);
}

export function buildBlueprintLintCacheKey(targetKey, lintOptions) {
  if (typeof targetKey !== "string" || !targetKey.trim()) return null;
  return JSON.stringify([
    "bp_lint",
    targetKey.trim(),
    canonicalizeLintOptions(lintOptions),
  ]);
}

/**
 * Shared craft session state machine across Inspect, Compare (Diff), Lint, and Edit.
 * Contains zero DOM/browser dependencies so it can be unit-tested directly in Node.
 */
export class BlueprintSessionManager {
  constructor() {
    this.resetOnCatalogRebuild();
  }

  hasDirtyWorkspace() {
    return Boolean(this.workspace?.dirty);
  }

  getActiveCraftKey() {
    return (
      this.sourceKey ||
      (this.workspace?.workspace_id
        ? `blank:${this.workspace.workspace_id}`
        : null)
    );
  }

  getActiveCraftName() {
    return (
      this.workspace?.name || this.baseScene?.name || this.sourceName || null
    );
  }

  needsDirtySwitchConfirm(nextSourceKey) {
    if (!this.hasDirtyWorkspace()) return false;
    if (!nextSourceKey || nextSourceKey === "__blank__") return true;
    return nextSourceKey !== this.sourceKey;
  }

  shouldPreserveCameraForCraft(targetCraftKey) {
    return Boolean(
      targetCraftKey &&
        this.lastRenderedCraftKey &&
        targetCraftKey === this.lastRenderedCraftKey
    );
  }

  markRenderedCraft(craftKey) {
    this.lastRenderedCraftKey = craftKey || null;
  }

  setLoadedBlueprint(
    sceneData,
    { sourceKind = null, sourceKey = null, discardWorkspace = false } = {}
  ) {
    if (!sceneData || typeof sceneData !== "object") return;

    const resolvedKey =
      typeof sourceKey === "string" && sourceKey.trim()
        ? sourceKey.trim()
        : buildSourceKeyFromScene(sceneData);
    const resolvedKind =
      sourceKind === "path" || sourceKind === "upload"
        ? sourceKind
        : inferSourceKindFromKey(resolvedKey);

    const replacingCraft =
      Boolean(discardWorkspace) ||
      resolvedKey !== this.sourceKey ||
      this.sourceKind === "blank";

    if (replacingCraft) {
      this.workspace = null;
      this.diffCache = createEmptyDiffCache();
      this.lintCache = createEmptyLintCache();
      this.diffMode = "auto_workspace";
      this.lintManualOverride = false;
    }

    this.sourceKind = resolvedKind;
    this.sourceKey = resolvedKey;
    this.sourceName =
      sceneData.name || (replacingCraft ? null : this.sourceName) || null;
    this.baseScene = sceneData;
  }

  attachWorkspace(
    wsData,
    { sourceKind = null, sourceKey = null, baseScene = undefined } = {}
  ) {
    if (!wsData || typeof wsData !== "object") return;

    if (sourceKind === "blank") {
      this.sourceKind = "blank";
      this.sourceKey = wsData.workspace_id
        ? `blank:${wsData.workspace_id}`
        : null;
      this.sourceName = wsData.name || "New Blueprint";
      this.baseScene = null;
      this.workspace = wsData;
      this.diffMode = "auto_workspace";
      this.lintManualOverride = false;
      this.diffCache = createEmptyDiffCache();
      this.lintCache = createEmptyLintCache();
      return;
    }

    const normalizedKey =
      typeof sourceKey === "string" && sourceKey.trim()
        ? sourceKey.trim()
        : null;

    if (normalizedKey && normalizedKey !== this.sourceKey) {
      const resolvedKind =
        sourceKind === "path" || sourceKind === "upload"
          ? sourceKind
          : inferSourceKindFromKey(normalizedKey);
      this.sourceKind = resolvedKind;
      this.sourceKey = normalizedKey;
      this.baseScene = baseScene !== undefined ? baseScene : null;
      this.workspace = wsData;
      this.sourceName = wsData.name || this.baseScene?.name || null;
      this.diffMode = "auto_workspace";
      this.lintManualOverride = false;
      this.diffCache = createEmptyDiffCache();
      this.lintCache = createEmptyLintCache();
      return;
    }

    const prevWs = this.workspace;
    const prevDirty = Boolean(prevWs?.dirty);
    const prevWsId = prevWs?.workspace_id ?? null;
    const prevRevision =
      prevWs && prevWs.revision !== undefined && prevWs.revision !== null
        ? normalizeRevision(prevWs.revision)
        : null;

    const nextWsId = wsData.workspace_id ?? null;
    const nextRevision = normalizeRevision(wsData.revision);
    const isNewWorkspace = prevWsId !== nextWsId;
    const revisionChanged =
      prevRevision !== null && prevRevision !== nextRevision;

    if (this.sourceKind === "none" && !this.sourceKey) {
      if (typeof wsData.source_path === "string" && wsData.source_path.trim()) {
        this.sourceKind = "path";
        this.sourceKey = `path:${wsData.source_path.trim()}`;
      } else if (nextWsId) {
        this.sourceKind = "blank";
        this.sourceKey = `blank:${nextWsId}`;
      }
    }

    if (baseScene !== undefined) {
      this.baseScene = baseScene;
    }

    this.workspace = wsData;
    this.sourceName = wsData.name || this.sourceName || null;

    if (isNewWorkspace || revisionChanged) {
      if (this.diffCache.sourceKind === "workspace") {
        this.diffCache = createEmptyDiffCache();
      }
      if (this.lintCache.sourceKind === "workspace") {
        this.lintCache = createEmptyLintCache();
      }
    }

    if (wsData.dirty && (!prevDirty || revisionChanged || isNewWorkspace)) {
      this.diffMode = "auto_workspace";
      this.lintManualOverride = false;
    }
  }

  setDiffMode(mode) {
    if (mode === "auto_workspace" || mode === "manual_ab") {
      this.diffMode = mode;
    }
  }

  setLintManualOverride(enabled) {
    this.lintManualOverride = Boolean(enabled);
  }

  recordDiffResult({
    key = null,
    data = null,
    sourceKind = null,
    workspaceId = null,
    revision = null,
  } = {}) {
    this.diffCache = {
      key: key ?? null,
      data: data ?? null,
      sourceKind:
        sourceKind === "workspace" || sourceKind === "manual"
          ? sourceKind
          : null,
      workspaceId: workspaceId ?? null,
      revision:
        revision !== null &&
        revision !== undefined &&
        Number.isFinite(Number(revision))
          ? normalizeRevision(revision)
          : null,
    };
  }

  recordLintResult({
    key = null,
    data = null,
    sourceKind = null,
    workspaceId = null,
    revision = null,
    targetKey = null,
  } = {}) {
    this.lintCache = {
      key: key ?? null,
      data: data ?? null,
      sourceKind:
        sourceKind === "workspace" || sourceKind === "blueprint"
          ? sourceKind
          : null,
      workspaceId: workspaceId ?? null,
      revision:
        revision !== null &&
        revision !== undefined &&
        Number.isFinite(Number(revision))
          ? normalizeRevision(revision)
          : null,
      targetKey: targetKey ?? null,
    };
  }

  resetOnCatalogRebuild() {
    this.sourceKind = "none";
    this.sourceKey = null;
    this.sourceName = null;
    this.baseScene = null;
    this.workspace = null;
    this.diffMode = "auto_workspace";
    this.lintManualOverride = false;
    this.diffCache = createEmptyDiffCache();
    this.lintCache = createEmptyLintCache();
    this.lastRenderedCraftKey = null;
  }

  getInspectViewState() {
    const ws = this.workspace;
    const craftKey = this.getActiveCraftKey();
    const isBlank = this.sourceKind === "blank";
    const isEdited = Boolean(ws && (ws.dirty || isBlank));
    const scene = isEdited
      ? ws?.scene || null
      : this.baseScene || ws?.scene || null;

    if (!scene) {
      return {
        scene: null,
        isEdited: false,
        editCount: 0,
        workspaceId: ws?.workspace_id || null,
        revision:
          ws && ws.revision !== undefined && ws.revision !== null
            ? normalizeRevision(ws.revision)
            : null,
        name: this.getActiveCraftName(),
        gameVersion: null,
        craftKey,
      };
    }

    let editCount = 0;
    if (ws) {
      if (
        ws.undo_depth !== undefined &&
        ws.undo_depth !== null &&
        Number.isFinite(Number(ws.undo_depth))
      ) {
        editCount = Math.max(0, normalizeRevision(ws.undo_depth));
      } else if (
        ws.edit_count !== undefined &&
        ws.edit_count !== null &&
        Number.isFinite(Number(ws.edit_count))
      ) {
        editCount = Math.max(0, normalizeRevision(ws.edit_count));
      } else if (
        ws.dirty &&
        ws.revision !== undefined &&
        ws.revision !== null &&
        Number.isFinite(Number(ws.revision))
      ) {
        editCount = Math.max(0, normalizeRevision(ws.revision));
      }
    }

    const name =
      (isEdited ? ws?.name || scene.name : scene.name || this.sourceName) ||
      this.getActiveCraftName() ||
      null;
    const gameVersion =
      scene.game_version ??
      this.baseScene?.game_version ??
      ws?.scene?.game_version ??
      null;

    return {
      scene,
      isEdited,
      editCount,
      workspaceId: ws?.workspace_id || null,
      revision:
        ws && ws.revision !== undefined && ws.revision !== null
          ? normalizeRevision(ws.revision)
          : null,
      name,
      gameVersion,
      craftKey,
    };
  }

  resolveModeEntryPlan(
    targetMode,
    {
      lintOptions = {},
      alignOrigin = false,
      manualBaseKey = "",
      manualTargetKey = "",
      manualLintTargetKey = "",
    } = {}
  ) {
    if (targetMode === "inspect") {
      const inspectState = this.getInspectViewState();
      if (!inspectState.scene) {
        return { action: "empty", preserveCamera: false };
      }
      if (inspectState.isEdited && this.workspace?._needsFullReload && this.workspace?.workspace_id) {
        return {
          action: "sync_inspect_workspace",
          workspaceId: this.workspace.workspace_id,
          isEdited: inspectState.isEdited,
          editCount: inspectState.editCount,
          revision: inspectState.revision,
          name: inspectState.name,
          gameVersion: inspectState.gameVersion,
          craftKey: inspectState.craftKey,
          preserveCamera: this.shouldPreserveCameraForCraft(inspectState.craftKey),
        };
      }
      return {
        action: "render_inspect",
        scene: inspectState.scene,
        isEdited: inspectState.isEdited,
        editCount: inspectState.editCount,
        workspaceId: inspectState.workspaceId,
        revision: inspectState.revision,
        name: inspectState.name,
        gameVersion: inspectState.gameVersion,
        craftKey: inspectState.craftKey,
        preserveCamera: this.shouldPreserveCameraForCraft(inspectState.craftKey),
      };
    }

    if (targetMode === "edit") {
      const craftKey = this.getActiveCraftKey();
      const preserveCamera = this.shouldPreserveCameraForCraft(craftKey);
      if (this.workspace) {
        return {
          action: this.workspace._needsFullReload
            ? "sync_workspace"
            : "render_workspace",
          workspaceId: this.workspace.workspace_id,
          craftKey,
          preserveCamera,
        };
      }
      if (this.baseScene) {
        return {
          action: "auto_open_workspace",
          blueprintId: this.baseScene.blueprint_id || null,
          fallbackPath: this.baseScene.source_path || null,
          craftKey,
          preserveCamera,
        };
      }
      return { action: "empty", preserveCamera: false };
    }

    if (targetMode === "lint") {
      if (this.lintManualOverride && manualLintTargetKey) {
        const key = buildBlueprintLintCacheKey(manualLintTargetKey, lintOptions);
        const preserveCamera =
          this.shouldPreserveCameraForCraft(manualLintTargetKey);
        if (key && this.lintCache.key === key && this.lintCache.data) {
          return {
            action: "use_cached_lint",
            data: this.lintCache.data,
            isManualOverride: true,
            isWorkspace: false,
            isEdited: false,
            preserveCamera,
            craftKey: manualLintTargetKey,
          };
        }
        return {
          action: "fetch_manual_lint",
          targetKey: manualLintTargetKey,
          cacheKey: key,
          isManualOverride: true,
          preserveCamera,
          craftKey: manualLintTargetKey,
        };
      }

      if (this.workspace) {
        const ws = this.workspace;
        const craftKey = this.getActiveCraftKey();
        const preserveCamera = this.shouldPreserveCameraForCraft(craftKey);
        const revision = normalizeRevision(ws.revision);
        const key = buildWorkspaceLintCacheKey(
          ws.workspace_id,
          revision,
          lintOptions
        );
        const isEdited = Boolean(ws.dirty);
        if (key && this.lintCache.key === key && this.lintCache.data) {
          return {
            action: "use_cached_lint",
            data: this.lintCache.data,
            isWorkspace: true,
            isEdited,
            isManualOverride: false,
            preserveCamera,
            craftKey,
          };
        }
        return {
          action: "fetch_workspace_lint",
          workspaceId: ws.workspace_id,
          revision,
          cacheKey: key,
          isEdited,
          isManualOverride: false,
          preserveCamera,
          craftKey,
        };
      }

      if (this.baseScene) {
        const craftKey = this.getActiveCraftKey();
        const preserveCamera = this.shouldPreserveCameraForCraft(craftKey);
        const targetKey =
          this.sourceKey || buildSourceKeyFromScene(this.baseScene);
        const key = buildBlueprintLintCacheKey(targetKey, lintOptions);
        if (key && this.lintCache.key === key && this.lintCache.data) {
          return {
            action: "use_cached_lint",
            data: this.lintCache.data,
            isWorkspace: false,
            isEdited: false,
            isManualOverride: false,
            preserveCamera,
            craftKey,
          };
        }
        return {
          action: "fetch_blueprint_lint",
          blueprintId: this.baseScene.blueprint_id || null,
          fallbackPath: this.baseScene.source_path || null,
          targetKey,
          cacheKey: key,
          isManualOverride: false,
          preserveCamera,
          craftKey,
        };
      }

      return { action: "empty", preserveCamera: false };
    }

    if (targetMode === "diff") {
      if (this.workspace?.dirty && this.diffMode === "auto_workspace") {
        const ws = this.workspace;
        const craftKey = this.getActiveCraftKey();
        const preserveCamera = this.shouldPreserveCameraForCraft(craftKey);
        const normalizedAlign = Boolean(alignOrigin);
        const revision = normalizeRevision(ws.revision);
        const key = buildWorkspaceDiffCacheKey(
          ws.workspace_id,
          revision,
          normalizedAlign
        );
        if (key && this.diffCache.key === key && this.diffCache.data) {
          return {
            action: "use_cached_diff",
            data: this.diffCache.data,
            mode: "auto_workspace",
            alignOrigin: normalizedAlign,
            preserveCamera,
            craftKey,
          };
        }
        return {
          action: "fetch_workspace_diff",
          workspaceId: ws.workspace_id,
          revision,
          alignOrigin: normalizedAlign,
          cacheKey: key,
          mode: "auto_workspace",
          preserveCamera,
          craftKey,
        };
      }

      const manualData =
        this.diffCache.sourceKind === "manual" && this.diffCache.data
          ? this.diffCache.data
          : null;
      return {
        action: "show_manual_diff",
        mode: "manual_ab",
        data: manualData,
        canReturnToLiveDiff: Boolean(this.workspace?.dirty),
        preferredBaseKey: this.sourceKind !== "blank" ? this.sourceKey : null,
        manualBaseKey: manualBaseKey || null,
        manualTargetKey: manualTargetKey || null,
        preserveCamera: false,
      };
    }

    return { action: "empty", preserveCamera: false };
  }
}
