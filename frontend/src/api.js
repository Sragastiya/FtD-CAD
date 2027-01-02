const API_BASE =
  (typeof import.meta !== "undefined" &&
    import.meta.env &&
    typeof import.meta.env.VITE_API_BASE === "string"
    ? import.meta.env.VITE_API_BASE
    : ""
  ).replace(/\/+$/, "");

export class ApiError extends Error {
  constructor(message, status = 0, detail = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

function formatDetail(detail, fallback) {
  if (typeof detail === "string" && detail.trim()) {
    return detail.trim();
  }
  if (Array.isArray(detail) && detail.length > 0) {
    return detail
      .map((entry) => {
        if (typeof entry === "string") return entry;
        if (entry && typeof entry === "object") {
          const loc = Array.isArray(entry.loc) ? entry.loc.join(".") : "";
          const msg = entry.msg || JSON.stringify(entry);
          return loc ? `${loc}: ${msg}` : msg;
        }
        return String(entry);
      })
      .join("; ");
  }
  if (detail && typeof detail === "object") {
    return detail.message || JSON.stringify(detail);
  }
  return fallback;
}

async function request(path, options = {}) {
  const url = `${API_BASE}${path}`;
  let response;
  try {
    response = await fetch(url, options);
  } catch (err) {
    throw new ApiError(
      `Network error contacting backend (${err?.message || "connection refused"})`,
      0,
      null
    );
  }

  if (!response.ok) {
    const fallback = `Request failed (${response.status} ${response.statusText || "Error"})`;
    let detail = null;
    let message = fallback;
    const contentType = response.headers.get("content-type") || "";
    try {
      if (contentType.includes("application/json")) {
        const body = await response.json();
        detail = body?.detail ?? body;
        message = formatDetail(body?.detail, fallback);
      } else {
        const text = (await response.text()).trim();
        if (text) {
          detail = text;
          message = text.slice(0, 300);
        }
      }
    } catch {
      // Keep fallback status message when response body cannot be parsed.
    }
    throw new ApiError(message, response.status, detail);
  }

  return response.json();
}

export function getCatalogStatus() {
  return request("/api/catalog/status", { method: "GET" });
}

export function rebuildCatalog() {
  return request("/api/catalog/rebuild", { method: "POST" });
}

export function listBlueprints() {
  return request("/api/blueprints", { method: "GET" });
}

export function loadBlueprintByPath(path) {
  return request("/api/blueprints/load", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path }),
  });
}

export function loadBlueprintByPrefabId(prefabId) {
  return request("/api/blueprints/load", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ prefab_id: String(prefabId) }),
  });
}

export function uploadBlueprintFile(file) {
  const formData = new FormData();
  formData.append("file", file);
  return request("/api/blueprints/upload", {
    method: "POST",
    body: formData,
  });
}

const MESH_BATCH_MAX_SINGLE = 500;
const MESH_BATCH_CHUNK_SIZE = 400;

const meshGeometryCache = new Map();

export function clearMeshCache() {
  meshGeometryCache.clear();
}

export async function fetchMeshBatch(guids) {
  const uniqueGuids = [];
  const seen = new Set();
  for (const raw of guids || []) {
    if (typeof raw !== "string") continue;
    const guid = raw.trim();
    if (!guid || seen.has(guid)) continue;
    seen.add(guid);
    uniqueGuids.push(guid);
  }

  const meshes = {};
  const toFetch = [];

  for (const guid of uniqueGuids) {
    if (meshGeometryCache.has(guid)) {
      meshes[guid] = meshGeometryCache.get(guid);
    } else {
      toFetch.push(guid);
    }
  }

  if (toFetch.length === 0) {
    return { meshes, missing: [] };
  }

  const chunkSize =
    toFetch.length > MESH_BATCH_MAX_SINGLE
      ? MESH_BATCH_CHUNK_SIZE
      : toFetch.length;

  const missing = [];
  const missingSet = new Set();

  for (let start = 0; start < toFetch.length; start += chunkSize) {
    const chunk = toFetch.slice(start, start + chunkSize);
    const response = await request("/api/meshes/batch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ guids: chunk }),
    });

    if (response && response.meshes && typeof response.meshes === "object") {
      for (const [guid, meshData] of Object.entries(response.meshes)) {
        if (meshData) {
          meshGeometryCache.set(guid, meshData);
          meshes[guid] = meshData;
        }
      }
    }

    if (Array.isArray(response?.missing)) {
      for (const guid of response.missing) {
        if (typeof guid === "string" && !missingSet.has(guid)) {
          missingSet.add(guid);
          missing.push(guid);
        }
      }
    }
  }

  return { meshes, missing };
}

export function getBlockDetail(blueprintId, constructIndex, blockIndex) {
  const encodedId = encodeURIComponent(String(blueprintId));
  return request(
    `/api/blueprints/${encodedId}/block/${Number(constructIndex)}/${Number(blockIndex)}`,
    { method: "GET" }
  );
}

export function runBlueprintDiff(payload) {
  return request("/api/diff", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      base_path: payload?.base_path ?? null,
      target_path: payload?.target_path ?? null,
      base_blueprint_id: payload?.base_blueprint_id ?? null,
      target_blueprint_id: payload?.target_blueprint_id ?? null,
      align_origin:
        payload?.align_origin === undefined ? true : Boolean(payload.align_origin),
    }),
  });
}

export function getDiffBlockDetail(diffId, instanceIndex) {
  const encodedId = encodeURIComponent(String(diffId));
  return request(`/api/diff/${encodedId}/block/${Number(instanceIndex)}`, {
    method: "GET",
  });
}

export function runBlueprintLint(payload) {
  const body = {
    path: payload?.path ?? null,
    blueprint_id: payload?.blueprint_id ?? null,
    include_surrounding_armor:
      payload?.include_surrounding_armor === undefined
        ? true
        : Boolean(payload.include_surrounding_armor),
    armor_targets: Array.isArray(payload?.armor_targets)
      ? payload.armor_targets
      : ["heart", "volatile"],
    enable_armor_rules:
      payload?.enable_armor_rules === undefined
        ? true
        : Boolean(payload.enable_armor_rules),
    enable_volatility_rules:
      payload?.enable_volatility_rules === undefined
        ? true
        : Boolean(payload.enable_volatility_rules),
    enable_structural_rules:
      payload?.enable_structural_rules === undefined
        ? true
        : Boolean(payload.enable_structural_rules),
  };

  if (
    payload?.min_armor_m !== undefined &&
    payload?.min_armor_m !== null &&
    Number.isFinite(Number(payload.min_armor_m))
  ) {
    body.min_armor_m = Math.round(Number(payload.min_armor_m));
  }
  if (
    payload?.min_armor_ac !== undefined &&
    payload?.min_armor_ac !== null &&
    Number.isFinite(Number(payload.min_armor_ac))
  ) {
    body.min_armor_ac = Number(payload.min_armor_ac);
  }
  if (
    payload?.min_chokepoint_blocks !== undefined &&
    payload?.min_chokepoint_blocks !== null &&
    Number.isFinite(Number(payload.min_chokepoint_blocks))
  ) {
    body.min_chokepoint_blocks = Math.round(
      Number(payload.min_chokepoint_blocks)
    );
  }
  if (
    payload?.min_chokepoint_pct !== undefined &&
    payload?.min_chokepoint_pct !== null &&
    Number.isFinite(Number(payload.min_chokepoint_pct))
  ) {
    body.min_chokepoint_pct = Number(payload.min_chokepoint_pct);
  }

  return request("/api/lint", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function getLintBlockDetail(lintId, instanceIndex) {
  const encodedId = encodeURIComponent(String(lintId));
  return request(`/api/lint/${encodedId}/block/${Number(instanceIndex)}`, {
    method: "GET",
  });
}

export function getCatalogPalette({
  q = "",
  category = "",
  material = "",
  limit = 120,
  offset = 0,
  guids = null,
} = {}) {
  const params = new URLSearchParams();
  if (typeof q === "string" && q.trim()) {
    params.set("q", q.trim());
  }
  if (typeof category === "string" && category.trim()) {
    params.set("category", category.trim());
  }
  if (typeof material === "string" && material.trim()) {
    params.set("material", material.trim());
  }
  const numLimit = Number(limit);
  if (Number.isFinite(numLimit) && numLimit > 0) {
    params.set("limit", String(Math.round(numLimit)));
  }
  const numOffset = Number(offset);
  if (Number.isFinite(numOffset) && numOffset > 0) {
    params.set("offset", String(Math.round(numOffset)));
  }
  if (Array.isArray(guids) && guids.length > 0) {
    const cleanGuids = guids
      .map((g) => (typeof g === "string" ? g.trim() : ""))
      .filter(Boolean)
      .slice(0, 64);
    if (cleanGuids.length > 0) {
      params.set("guids", cleanGuids.join(","));
    }
  }
  const qs = params.toString();
  return request(qs ? `/api/catalog/palette?${qs}` : "/api/catalog/palette", {
    method: "GET",
  });
}

export function openEditorWorkspace(payload = {}) {
  return request("/api/editor/open", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      path: payload?.path ?? null,
      blueprint_id: payload?.blueprint_id ?? null,
      prefab_id: payload?.prefab_id ?? null,
      blank: Boolean(payload?.blank),
      name:
        typeof payload?.name === "string" && payload.name.trim()
          ? payload.name.trim()
          : null,
      include_instances:
        payload?.include_instances === undefined
          ? true
          : Boolean(payload.include_instances),
    }),
  });
}

export function getEditorWorkspace(workspaceId, includeInstances = true) {
  const encodedId = encodeURIComponent(String(workspaceId));
  const qs = includeInstances ? "" : "?include_instances=false";
  return request(`/api/editor/${encodedId}${qs}`, {
    method: "GET",
  });
}

export function applyEditorOp(
  workspaceId,
  op,
  includeInstances = true,
  responseMode = "delta"
) {
  const encodedId = encodeURIComponent(String(workspaceId));
  return request(`/api/editor/${encodedId}/ops`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      op,
      include_instances: Boolean(includeInstances),
      response_mode: responseMode === "full" ? "full" : "delta",
    }),
  });
}

export function undoEditorWorkspace(
  workspaceId,
  includeInstances = true,
  responseMode = "delta"
) {
  const encodedId = encodeURIComponent(String(workspaceId));
  return request(`/api/editor/${encodedId}/undo`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      include_instances: Boolean(includeInstances),
      response_mode: responseMode === "full" ? "full" : "delta",
    }),
  });
}

export function redoEditorWorkspace(
  workspaceId,
  includeInstances = true,
  responseMode = "delta"
) {
  const encodedId = encodeURIComponent(String(workspaceId));
  return request(`/api/editor/${encodedId}/redo`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      include_instances: Boolean(includeInstances),
      response_mode: responseMode === "full" ? "full" : "delta",
    }),
  });
}

export function diffEditorWorkspace(workspaceId, alignOrigin = false) {
  const encodedId = encodeURIComponent(String(workspaceId));
  return request(`/api/editor/${encodedId}/diff`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      align_origin: Boolean(alignOrigin),
    }),
  });
}

export function lintEditorWorkspace(workspaceId, options = {}) {
  const encodedId = encodeURIComponent(String(workspaceId));
  const body = {
    include_surrounding_armor:
      options?.include_surrounding_armor === undefined
        ? true
        : Boolean(options.include_surrounding_armor),
    armor_targets: Array.isArray(options?.armor_targets)
      ? options.armor_targets
      : ["heart", "volatile"],
    enable_armor_rules:
      options?.enable_armor_rules === undefined
        ? true
        : Boolean(options.enable_armor_rules),
    enable_volatility_rules:
      options?.enable_volatility_rules === undefined
        ? true
        : Boolean(options.enable_volatility_rules),
    enable_structural_rules:
      options?.enable_structural_rules === undefined
        ? true
        : Boolean(options.enable_structural_rules),
  };

  if (
    options?.min_armor_m !== undefined &&
    options?.min_armor_m !== null &&
    Number.isFinite(Number(options.min_armor_m))
  ) {
    body.min_armor_m = Math.round(Number(options.min_armor_m));
  }
  if (
    options?.min_armor_ac !== undefined &&
    options?.min_armor_ac !== null &&
    Number.isFinite(Number(options.min_armor_ac))
  ) {
    body.min_armor_ac = Number(options.min_armor_ac);
  }
  if (
    options?.min_chokepoint_blocks !== undefined &&
    options?.min_chokepoint_blocks !== null &&
    Number.isFinite(Number(options.min_chokepoint_blocks))
  ) {
    body.min_chokepoint_blocks = Math.round(
      Number(options.min_chokepoint_blocks)
    );
  }
  if (
    options?.min_chokepoint_pct !== undefined &&
    options?.min_chokepoint_pct !== null &&
    Number.isFinite(Number(options.min_chokepoint_pct))
  ) {
    body.min_chokepoint_pct = Number(options.min_chokepoint_pct);
  }

  return request(`/api/editor/${encodedId}/lint`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function getEditorExportUrl(workspaceId, filename = null) {
  const base = `${API_BASE}/api/editor/${encodeURIComponent(String(workspaceId))}/export`;
  if (typeof filename === "string" && filename.trim()) {
    return `${base}?filename=${encodeURIComponent(filename.trim())}`;
  }
  return base;
}

export function saveEditorCopy(workspaceId, { filename, target_dir = null } = {}) {
  const encodedId = encodeURIComponent(String(workspaceId));
  return request(`/api/editor/${encodedId}/save-copy`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      filename: typeof filename === "string" ? filename : "",
      target_dir:
        typeof target_dir === "string" && target_dir.trim()
          ? target_dir.trim()
          : null,
    }),
  });
}

// --- D20 Part 4: Prefab Library, Extraction & Stamp Placement ---

export function listPrefabs(kind = null) {
  const params = new URLSearchParams();
  if (typeof kind === "string" && kind.trim() && kind.trim().toLowerCase() !== "all") {
    params.set("kind", kind.trim().toLowerCase());
  }
  const qs = params.toString();
  return request(qs ? `/api/prefabs?${qs}` : "/api/prefabs", { method: "GET" });
}

export function inspectPrefab({
  path = null,
  prefab_id = null,
  include_preview = true,
} = {}) {
  return request("/api/prefabs/inspect", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      path: path ?? null,
      prefab_id: prefab_id ?? null,
      include_preview: Boolean(include_preview),
    }),
  });
}

export function uploadPrefab(file) {
  const formData = new FormData();
  formData.append("file", file);
  return request("/api/prefabs/upload", {
    method: "POST",
    body: formData,
  });
}

function parseContentDispositionFilename(headerValue, fallback) {
  if (typeof headerValue !== "string" || !headerValue) return fallback;
  const utf8Match = headerValue.match(/filename\*\s*=\s*UTF-8''([^;]+)/i);
  if (utf8Match && utf8Match[1]) {
    try {
      return decodeURIComponent(utf8Match[1].trim());
    } catch {
      // fall through to basic filename
    }
  }
  const basicMatch = headerValue.match(/filename\s*=\s*"([^"]+)"|filename\s*=\s*([^;\s]+)/i);
  const raw = basicMatch ? basicMatch[1] || basicMatch[2] : "";
  return raw ? raw.trim() : fallback;
}

function serializeIntVec3(vec, label = "coordinate") {
  if (!Array.isArray(vec) || vec.length < 3) {
    throw new Error(`${label} must be a 3-element coordinate array.`);
  }
  const out = [];
  for (let i = 0; i < 3; i += 1) {
    const raw = vec[i];
    if (
      raw === null ||
      raw === undefined ||
      typeof raw === "boolean" ||
      (typeof raw === "string" && raw.trim() === "")
    ) {
      throw new Error(`${label}[${i}] must be a finite number.`);
    }
    const num = Number(raw);
    if (!Number.isFinite(num)) {
      throw new Error(`${label}[${i}] must be a finite number.`);
    }
    const rounded = Math.round(num);
    out.push(rounded === 0 ? 0 : rounded);
  }
  return out;
}

export async function createPrefab(payload = {}) {
  const mode = payload?.mode === "subconstruct" ? "subconstruct" : "region";
  const saveTarget =
    typeof payload?.save_target === "string" && payload.save_target.trim()
      ? payload.save_target.trim().toLowerCase()
      : "session";
  const minPos =
    mode === "region" && payload?.min_pos !== undefined && payload?.min_pos !== null
      ? serializeIntVec3(payload.min_pos, "min_pos")
      : null;
  const maxPos =
    mode === "region" && payload?.max_pos !== undefined && payload?.max_pos !== null
      ? serializeIntVec3(payload.max_pos, "max_pos")
      : null;
  const body = {
    workspace_id: payload?.workspace_id ?? null,
    blueprint_id: payload?.blueprint_id ?? null,
    path: payload?.path ?? null,
    name: typeof payload?.name === "string" ? payload.name.trim() : "",
    mode,
    construct_index: Number.isInteger(Number(payload?.construct_index))
      ? Number(payload.construct_index)
      : 0,
    min_pos: minPos,
    max_pos: maxPos,
    include_child_subconstructs:
      payload?.include_child_subconstructs === undefined
        ? true
        : Boolean(payload.include_child_subconstructs),
    color_mode:
      payload?.color_mode === "reset_slot_0" ? "reset_slot_0" : "preserve_bci",
    boundary_mode:
      payload?.boundary_mode === "contained" ? "contained" : "anchor",
    save_target: saveTarget,
    filename:
      typeof payload?.filename === "string" && payload.filename.trim()
        ? payload.filename.trim()
        : null,
    profile:
      typeof payload?.profile === "string" && payload.profile.trim()
        ? payload.profile.trim()
        : null,
  };

  if (saveTarget !== "download") {
    return request("/api/prefabs/create", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  }

  // `save_target === "download"` streams the .blueprint JSON attachment directly.
  const url = `${API_BASE}/api/prefabs/create`;
  let response;
  try {
    response = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  } catch (err) {
    throw new ApiError(
      `Network error contacting backend (${err?.message || "connection refused"})`,
      0,
      null
    );
  }

  if (!response.ok) {
    const fallback = `Request failed (${response.status} ${response.statusText || "Error"})`;
    let detail = null;
    let message = fallback;
    const contentType = response.headers.get("content-type") || "";
    try {
      if (contentType.includes("application/json")) {
        const errBody = await response.json();
        detail = errBody?.detail ?? errBody;
        message = formatDetail(errBody?.detail, fallback);
      } else {
        const text = (await response.text()).trim();
        if (text) {
          detail = text;
          message = text.slice(0, 300);
        }
      }
    } catch {
      // Keep fallback status message.
    }
    throw new ApiError(message, response.status, detail);
  }

  const contentDisp = response.headers.get("content-disposition") || "";
  const defaultName = body.name
    ? body.name.toLowerCase().endsWith(".blueprint")
      ? body.name
      : `${body.name}.blueprint`
    : "prefab.blueprint";
  const blob = await response.blob();
  const filename = parseContentDispositionFilename(contentDisp, defaultName);
  return {
    save_target: "download",
    blob,
    filename,
    size_bytes: blob.size,
  };
}

export function deletePrefab(prefabId) {
  const encodedId = encodeURIComponent(String(prefabId));
  return request(`/api/prefabs/${encodedId}`, { method: "DELETE" });
}

export function getPrefabDownloadUrl(prefabId) {
  return `${API_BASE}/api/prefabs/${encodeURIComponent(String(prefabId))}/download`;
}

export function placePrefab(workspaceId, payload = {}) {
  const encodedId = encodeURIComponent(String(workspaceId));
  const rawYaw = Number(payload?.yaw ?? 0);
  const yaw = Number.isFinite(rawYaw) ? ((Math.trunc(rawYaw) % 4) + 4) % 4 : 0;
  const position =
    payload?.position !== undefined && payload?.position !== null
      ? serializeIntVec3(payload.position, "position")
      : [0, 0, 0];
  return request(`/api/editor/${encodedId}/place-prefab`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      prefab_id: payload?.prefab_id ?? null,
      path: payload?.path ?? null,
      construct_index: Number.isInteger(Number(payload?.construct_index))
        ? Number(payload.construct_index)
        : 0,
      position,
      yaw,
      mirror_x: Boolean(payload?.mirror_x),
      mode: typeof payload?.mode === "string" ? payload.mode : "auto",
      collision_mode:
        typeof payload?.collision_mode === "string"
          ? payload.collision_mode
          : "error",
      preserve_block_data:
        payload?.preserve_block_data === undefined
          ? true
          : Boolean(payload.preserve_block_data),
      include_instances:
        payload?.include_instances === undefined
          ? true
          : Boolean(payload.include_instances),
      response_mode: payload?.response_mode === "full" ? "full" : "delta",
    }),
  });
}

// --- D21: Beam Consolidator ---

function normalizeRegionArg(region) {
  if (region === null || region === undefined) {
    return null;
  }
  if (typeof region !== "object") {
    throw new Error("region must be an object with min_pos and max_pos.");
  }
  if (region.min_pos === undefined && region.max_pos === undefined) {
    return null;
  }
  return {
    min_pos: serializeIntVec3(region.min_pos, "region.min_pos"),
    max_pos: serializeIntVec3(region.max_pos, "region.max_pos"),
  };
}

export function optimizeBeamsBlueprint(
  blueprintId,
  { construct_index = 0, region = null, preserve_paint = true } = {}
) {
  const encodedId = encodeURIComponent(String(blueprintId));
  return request(`/api/blueprints/${encodedId}/optimize-beams`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      construct_index: Number.isInteger(Number(construct_index))
        ? Number(construct_index)
        : 0,
      region: normalizeRegionArg(region),
      preserve_paint: Boolean(preserve_paint),
    }),
  });
}

export function optimizeBeamsWorkspace(
  workspaceId,
  {
    construct_index = 0,
    region = null,
    preserve_paint = true,
    apply = false,
    include_instances = true,
    response_mode = "delta",
  } = {}
) {
  const encodedId = encodeURIComponent(String(workspaceId));
  return request(`/api/editor/${encodedId}/optimize-beams`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      construct_index: Number.isInteger(Number(construct_index))
        ? Number(construct_index)
        : 0,
      region: normalizeRegionArg(region),
      preserve_paint: Boolean(preserve_paint),
      apply: Boolean(apply),
      include_instances: Boolean(include_instances),
      response_mode: response_mode === "full" ? "full" : "delta",
    }),
  });
}

// --- D21: Symmetry Audit & Mirror Sync ---

function buildSymmetryAuditPayload(payload = {}) {
  const rawPlane = Number(payload?.plane_x ?? 0);
  return {
    construct_index: Number.isInteger(Number(payload?.construct_index))
      ? Number(payload.construct_index)
      : 0,
    plane_x: Number.isFinite(rawPlane) ? rawPlane : 0,
    region: normalizeRegionArg(payload?.region),
    check_color: Boolean(payload?.check_color),
    include_decorations: Boolean(payload?.include_decorations),
    generate_sync_plan: Boolean(payload?.generate_sync_plan),
    source_side:
      payload?.source_side === "negative" ? "negative" : "positive",
    include_color:
      payload?.include_color === undefined
        ? true
        : Boolean(payload.include_color),
  };
}

export function auditSymmetryBlueprint(blueprintId, payload = {}) {
  const encodedId = encodeURIComponent(String(blueprintId));
  return request(`/api/blueprints/${encodedId}/symmetry/audit`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(buildSymmetryAuditPayload(payload)),
  });
}

export function auditSymmetryWorkspace(workspaceId, payload = {}) {
  const encodedId = encodeURIComponent(String(workspaceId));
  return request(`/api/editor/${encodedId}/symmetry/audit`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(buildSymmetryAuditPayload(payload)),
  });
}

export function syncSymmetryWorkspace(workspaceId, payload = {}) {
  const encodedId = encodeURIComponent(String(workspaceId));
  const rawPlane = Number(payload?.plane_x ?? 0);
  return request(`/api/editor/${encodedId}/symmetry/sync`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      construct_index: Number.isInteger(Number(payload?.construct_index))
        ? Number(payload.construct_index)
        : 0,
      plane_x: Number.isFinite(rawPlane) ? rawPlane : 0,
      source_side:
        payload?.source_side === "negative" ? "negative" : "positive",
      region: normalizeRegionArg(payload?.region),
      include_color:
        payload?.include_color === undefined
          ? true
          : Boolean(payload.include_color),
      include_decorations: Boolean(payload?.include_decorations),
      include_instances:
        payload?.include_instances === undefined
          ? true
          : Boolean(payload.include_instances),
      response_mode: payload?.response_mode === "full" ? "full" : "delta",
    }),
  });
}
