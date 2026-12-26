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
