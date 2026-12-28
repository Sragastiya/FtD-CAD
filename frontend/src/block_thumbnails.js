import * as THREE from "three";
import { fetchMeshBatch } from "./api.js";

const THUMB_SIZE = 84;
const MAX_CACHE_ENTRIES = 2500;
const EDGE_THRESHOLD_DEG = 28;
const RENDER_CHUNK_PER_FRAME = 10;

const thumbnailCache = new Map();
const pendingCallbacks = new Map(); // cacheKey -> Set<(url) => void>
const renderQueue = []; // [{ key, item, meshData, epoch }]
const queuedKeys = new Set();
const inFlightKeys = new Set();

let cacheEpoch = 0;
let rendererState = null; // { renderer, scene, camera, root, unavailable }
let flushScheduled = false;
let batchFlushTimer = null;
const pendingBatchItems = new Map(); // key -> item

function clamp01(v) {
  const n = Number(v);
  if (!Number.isFinite(n)) return 0.5;
  return Math.max(0, Math.min(1, n));
}

function srgbToHex(rgb) {
  const r = Math.round(clamp01(rgb?.[0]) * 255);
  const g = Math.round(clamp01(rgb?.[1]) * 255);
  const b = Math.round(clamp01(rgb?.[2]) * 255);
  return `#${[r, g, b].map((c) => c.toString(16).padStart(2, "0")).join("")}`;
}

export function getThumbnailCacheKey(item) {
  if (!item || typeof item !== "object") return "empty";
  const meshKey =
    typeof item.mesh_guid === "string" && item.mesh_guid.trim()
      ? item.mesh_guid.trim()
      : "box";
  const ex =
    Array.isArray(item.extents) && item.extents.length >= 3
      ? `${Math.round(Number(item.extents[0]) || 1)}x${Math.round(Number(item.extents[1]) || 1)}x${Math.round(Number(item.extents[2]) || 1)}`
      : "1x1x1";
  const colorHex = srgbToHex(item.lod_color);
  const mat = typeof item.material_group === "string" ? item.material_group : "";
  return `${meshKey}|${ex}|${colorHex}|${mat}`;
}

export function getCachedThumbnail(item) {
  const key = getThumbnailCacheKey(item);
  return thumbnailCache.get(key) || null;
}

export function clearThumbnailCache() {
  cacheEpoch += 1;
  thumbnailCache.clear();
  pendingCallbacks.clear();
  renderQueue.length = 0;
  queuedKeys.clear();
  inFlightKeys.clear();
  pendingBatchItems.clear();
  if (batchFlushTimer !== null) {
    clearTimeout(batchFlushTimer);
    batchFlushTimer = null;
  }
}

function putCache(key, dataUrl) {
  if (thumbnailCache.size >= MAX_CACHE_ENTRIES) {
    const firstKey = thumbnailCache.keys().next().value;
    if (firstKey !== undefined) {
      thumbnailCache.delete(firstKey);
    }
  }
  thumbnailCache.set(key, dataUrl);
}

function ensureOffscreenRenderer() {
  if (rendererState !== null) {
    return rendererState;
  }
  if (typeof document === "undefined") {
    rendererState = { unavailable: true };
    return rendererState;
  }
  try {
    const canvas = document.createElement("canvas");
    canvas.width = THUMB_SIZE;
    canvas.height = THUMB_SIZE;
    const renderer = new THREE.WebGLRenderer({
      canvas,
      antialias: true,
      alpha: true,
      preserveDrawingBuffer: true,
      powerPreference: "low-power",
    });
    renderer.setSize(THUMB_SIZE, THUMB_SIZE, false);
    renderer.setPixelRatio(1);
    renderer.setClearColor(0x000000, 0);
    if ("outputColorSpace" in renderer) {
      renderer.outputColorSpace = THREE.SRGBColorSpace;
    }

    const scene = new THREE.Scene();

    // Balanced 3-point CAD studio lighting so slopes/wedges/transitions read clearly
    const hemi = new THREE.HemisphereLight(0xf1f7ff, 0x223042, 1.15);
    scene.add(hemi);

    const keyLight = new THREE.DirectionalLight(0xffffff, 1.45);
    keyLight.position.set(4.5, 6.5, 5.5);
    scene.add(keyLight);

    const rimLight = new THREE.DirectionalLight(0x8fd6ff, 0.65);
    rimLight.position.set(-5.0, 2.5, -4.5);
    scene.add(rimLight);

    const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 0.05, 100);
    // Classic 3/4 isometric studio view showing top, front (+Z), and starboard side
    camera.position.set(6, 5.2, 6);
    camera.lookAt(0, 0, 0);

    const root = new THREE.Group();
    scene.add(root);

    const stateObj = { renderer, scene, camera, root, unavailable: false, contextLost: false };
    canvas.addEventListener("webglcontextlost", (ev) => {
      ev.preventDefault();
      stateObj.contextLost = true;
    });
    canvas.addEventListener("webglcontextrestored", () => {
      stateObj.contextLost = false;
    });

    rendererState = stateObj;
    return rendererState;
  } catch {
    rendererState = { unavailable: true };
    return rendererState;
  }
}

function buildGeometryFromMeshData(meshData) {
  if (
    !meshData ||
    !Array.isArray(meshData.positions) ||
    meshData.positions.length < 9
  ) {
    return null;
  }
  const geom = new THREE.BufferGeometry();
  geom.setAttribute(
    "position",
    new THREE.Float32BufferAttribute(meshData.positions, 3)
  );
  if (
    Array.isArray(meshData.normals) &&
    meshData.normals.length === meshData.positions.length
  ) {
    geom.setAttribute(
      "normal",
      new THREE.Float32BufferAttribute(meshData.normals, 3)
    );
  }
  if (Array.isArray(meshData.indices) && meshData.indices.length >= 3) {
    geom.setIndex(meshData.indices);
  }
  if (!geom.getAttribute("normal")) {
    geom.computeVertexNormals();
  }
  return geom;
}

function buildFallbackBoxGeometry(item) {
  const ex = Array.isArray(item?.extents) && item.extents.length >= 3
    ? item.extents
    : [1, 1, 1];
  const sx = Math.max(0.25, Math.min(32, Number(ex[0]) || 1));
  const sy = Math.max(0.25, Math.min(32, Number(ex[1]) || 1));
  const sz = Math.max(0.25, Math.min(32, Number(ex[2]) || 1));
  return new THREE.BoxGeometry(sx, sy, sz);
}

function resolveMaterialAppearance(item) {
  const lod =
    Array.isArray(item?.lod_color) && item.lod_color.length >= 3
      ? item.lod_color
      : [0.46, 0.54, 0.64];
  const color = new THREE.Color().setRGB(
    clamp01(lod[0]),
    clamp01(lod[1]),
    clamp01(lod[2]),
    THREE.SRGBColorSpace
  );

  // Lift ultra-dark colors slightly so Rubber / Heavy Armour silhouette reads on dark tiles
  const hsl = { h: 0, s: 0, l: 0 };
  color.getHSL(hsl);
  if (hsl.l < 0.2) {
    color.setHSL(hsl.h, hsl.s, Math.min(0.28, hsl.l + 0.1));
  }

  const matGroup = String(item?.material_group || "").toLowerCase();
  const isGlass = matGroup === "glass";
  const isMetal =
    matGroup === "metal" ||
    matGroup === "alloy" ||
    matGroup === "heavy armour" ||
    matGroup === "lead";

  const material = new THREE.MeshStandardMaterial({
    color,
    roughness: isGlass ? 0.15 : isMetal ? 0.42 : 0.72,
    metalness: isGlass ? 0.1 : isMetal ? 0.35 : 0.06,
    transparent: isGlass,
    opacity: isGlass ? 0.62 : 1.0,
    side: THREE.DoubleSide,
  });

  const edgeColor = color.clone();
  edgeColor.getHSL(hsl);
  if (hsl.l > 0.48) {
    edgeColor.multiplyScalar(0.42);
  } else {
    edgeColor.setHSL(hsl.h, Math.min(1, hsl.s * 0.8), Math.min(0.82, hsl.l + 0.32));
  }

  const edgeMaterial = new THREE.LineBasicMaterial({
    color: edgeColor,
    transparent: true,
    opacity: isGlass ? 0.85 : 0.52,
  });

  return { material, edgeMaterial };
}

function render2DFallbackThumbnail(item) {
  if (typeof document === "undefined") {
    return null;
  }
  const canvas = document.createElement("canvas");
  canvas.width = THUMB_SIZE;
  canvas.height = THUMB_SIZE;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;

  const lod =
    Array.isArray(item?.lod_color) && item.lod_color.length >= 3
      ? item.lod_color
      : [0.46, 0.54, 0.64];
  const r = Math.round(clamp01(lod[0]) * 255);
  const g = Math.round(clamp01(lod[1]) * 255);
  const b = Math.round(clamp01(lod[2]) * 255);
  const shade = (f) =>
    `rgb(${Math.min(255, Math.round(r * f))}, ${Math.min(255, Math.round(g * f))}, ${Math.min(255, Math.round(b * f))})`;

  const ex = Array.isArray(item?.extents) && item.extents.length >= 3
    ? item.extents
    : [1, 1, 1];
  const sx = Math.max(0.5, Math.min(4, Number(ex[0]) || 1));
  const sy = Math.max(0.5, Math.min(4, Number(ex[1]) || 1));
  const sz = Math.max(0.5, Math.min(4, Number(ex[2]) || 1));
  const maxDim = Math.max(sx, sy, sz);
  const nx = sx / maxDim;
  const ny = sy / maxDim;
  const nz = sz / maxDim;

  const cos30 = 0.866;
  const sin30 = 0.5;
  const scale = THUMB_SIZE * 0.34;
  const cx = THUMB_SIZE * 0.5;
  const cy = THUMB_SIZE * 0.54;

  const proj = (x, y, z) => [
    cx + (x - z) * cos30 * scale,
    cy - y * scale + (x + z) * sin30 * scale,
  ];

  const hx = nx * 0.5;
  const hy = ny * 0.5;
  const hz = nz * 0.5;

  const drawFace = (pts, fill) => {
    ctx.beginPath();
    ctx.moveTo(pts[0][0], pts[0][1]);
    for (let i = 1; i < pts.length; i += 1) {
      ctx.lineTo(pts[i][0], pts[i][1]);
    }
    ctx.closePath();
    ctx.fillStyle = fill;
    ctx.fill();
    ctx.strokeStyle = "rgba(255,255,255,0.22)";
    ctx.lineWidth = 1;
    ctx.stroke();
  };

  // Top face (+Y)
  drawFace(
    [proj(-hx, hy, -hz), proj(hx, hy, -hz), proj(hx, hy, hz), proj(-hx, hy, hz)],
    shade(1.18)
  );
  // Left-front face (+Z)
  drawFace(
    [proj(-hx, hy, hz), proj(hx, hy, hz), proj(hx, -hy, hz), proj(-hx, -hy, hz)],
    shade(0.88)
  );
  // Right-front face (+X)
  drawFace(
    [proj(hx, hy, hz), proj(hx, hy, -hz), proj(hx, -hy, -hz), proj(hx, -hy, hz)],
    shade(0.68)
  );

  return canvas.toDataURL("image/png");
}

function renderSingleThumbnail(item, meshData = null) {
  const st = ensureOffscreenRenderer();
  if (
    st.unavailable ||
    st.contextLost ||
    st.renderer?.getContext?.()?.isContextLost?.()
  ) {
    return render2DFallbackThumbnail(item);
  }

  const { renderer, scene, camera, root } = st;
  let geom = null;
  let material = null;
  let edgeMaterial = null;
  let mesh = null;
  let edgesGeom = null;
  let edgesLine = null;

  try {
    geom = buildGeometryFromMeshData(meshData);
    const usingMesh = geom !== null;
    if (!geom) {
      geom = buildFallbackBoxGeometry(item);
    }

    geom.computeBoundingBox();
    const bbox = geom.boundingBox;
    const center = new THREE.Vector3();
    const size = new THREE.Vector3();
    if (bbox && !bbox.isEmpty()) {
      bbox.getCenter(center);
      bbox.getSize(size);
    } else {
      size.set(1, 1, 1);
    }
    geom.translate(-center.x, -center.y, -center.z);

    const mats = resolveMaterialAppearance(item);
    material = mats.material;
    edgeMaterial = mats.edgeMaterial;
    mesh = new THREE.Mesh(geom, material);
    root.add(mesh);

    const triCount = geom.index
      ? geom.index.count / 3
      : (geom.getAttribute("position")?.count || 0) / 3;
    if (!usingMesh || triCount <= 2400) {
      edgesGeom = new THREE.EdgesGeometry(geom, EDGE_THRESHOLD_DEG);
      edgesLine = new THREE.LineSegments(edgesGeom, edgeMaterial);
      root.add(edgesLine);
    }

    const corners = [
      new THREE.Vector3(-size.x * 0.5, -size.y * 0.5, -size.z * 0.5),
      new THREE.Vector3(size.x * 0.5, -size.y * 0.5, -size.z * 0.5),
      new THREE.Vector3(-size.x * 0.5, size.y * 0.5, -size.z * 0.5),
      new THREE.Vector3(size.x * 0.5, size.y * 0.5, -size.z * 0.5),
      new THREE.Vector3(-size.x * 0.5, -size.y * 0.5, size.z * 0.5),
      new THREE.Vector3(size.x * 0.5, -size.y * 0.5, size.z * 0.5),
      new THREE.Vector3(-size.x * 0.5, size.y * 0.5, size.z * 0.5),
      new THREE.Vector3(size.x * 0.5, size.y * 0.5, size.z * 0.5),
    ];

    const diag = Math.max(0.5, size.length());
    camera.position.set(diag * 1.45, diag * 1.18, diag * 1.55);
    camera.lookAt(0, 0, 0);
    camera.updateMatrixWorld();

    let minX = Infinity;
    let maxX = -Infinity;
    let minY = Infinity;
    let maxY = -Infinity;
    for (const c of corners) {
      c.applyMatrix4(camera.matrixWorldInverse);
      if (c.x < minX) minX = c.x;
      if (c.x > maxX) maxX = c.x;
      if (c.y < minY) minY = c.y;
      if (c.y > maxY) maxY = c.y;
    }

    const spanX = Math.max(0.1, maxX - minX);
    const spanY = Math.max(0.1, maxY - minY);
    const halfExtent = Math.max(spanX, spanY) * 0.5 * 1.18;
    const cx = (minX + maxX) * 0.5;
    const cy = (minY + maxY) * 0.5;

    camera.left = cx - halfExtent;
    camera.right = cx + halfExtent;
    camera.top = cy + halfExtent;
    camera.bottom = cy - halfExtent;
    camera.near = 0.05;
    camera.far = diag * 8 + 10;
    camera.updateProjectionMatrix();

    renderer.render(scene, camera);
    if (st.contextLost || renderer.getContext?.()?.isContextLost?.()) {
      return render2DFallbackThumbnail(item);
    }
    return renderer.domElement.toDataURL("image/png");
  } catch {
    return render2DFallbackThumbnail(item);
  } finally {
    if (mesh) root.remove(mesh);
    if (edgesLine) root.remove(edgesLine);
    if (geom) geom.dispose();
    if (material) material.dispose();
    if (edgesGeom) edgesGeom.dispose();
    if (edgeMaterial) edgeMaterial.dispose();
  }
}

function notifyKey(key, dataUrl) {
  const listeners = pendingCallbacks.get(key);
  if (!listeners) return;
  pendingCallbacks.delete(key);
  if (!dataUrl) return;
  for (const cb of listeners) {
    try {
      cb(dataUrl);
    } catch {
      // Ignore detached DOM callbacks
    }
  }
}

function scheduleRenderFlush() {
  if (flushScheduled) return;
  flushScheduled = true;
  const run = () => {
    flushScheduled = false;
    let rendered = 0;
    try {
      while (renderQueue.length > 0 && rendered < RENDER_CHUNK_PER_FRAME) {
        const job = renderQueue.shift();
        queuedKeys.delete(job.key);
        if (job.epoch !== cacheEpoch) {
          continue;
        }
        if (thumbnailCache.has(job.key)) {
          notifyKey(job.key, thumbnailCache.get(job.key));
          continue;
        }
        let dataUrl = null;
        try {
          dataUrl = renderSingleThumbnail(job.item, job.meshData || null);
        } catch {
          dataUrl = null;
        }
        if (job.epoch !== cacheEpoch) {
          continue;
        }
        if (dataUrl) {
          putCache(job.key, dataUrl);
          notifyKey(job.key, dataUrl);
        } else {
          pendingCallbacks.delete(job.key);
        }
        rendered += 1;
      }
    } finally {
      if (renderQueue.length > 0) {
        scheduleRenderFlush();
      }
    }
  };
  if (typeof requestAnimationFrame === "function") {
    requestAnimationFrame(run);
  } else {
    setTimeout(run, 0);
  }
}

async function flushPendingBatch() {
  batchFlushTimer = null;
  if (pendingBatchItems.size === 0) return;

  const epoch = cacheEpoch;
  const entries = Array.from(pendingBatchItems.entries());
  pendingBatchItems.clear();
  for (const [key] of entries) {
    inFlightKeys.add(key);
  }

  const meshGuids = [];
  const seenMesh = new Set();
  for (const [, item] of entries) {
    if (
      typeof item?.mesh_guid === "string" &&
      item.mesh_guid.trim() &&
      !seenMesh.has(item.mesh_guid.trim())
    ) {
      seenMesh.add(item.mesh_guid.trim());
      meshGuids.push(item.mesh_guid.trim());
    }
  }

  let meshes = {};
  try {
    if (meshGuids.length > 0) {
      const res = await fetchMeshBatch(meshGuids);
      meshes = res?.meshes || {};
    }
  } catch {
    meshes = {};
  } finally {
    for (const [key] of entries) {
      inFlightKeys.delete(key);
    }
  }

  if (epoch !== cacheEpoch) {
    return;
  }

  for (const [key, item] of entries) {
    if (thumbnailCache.has(key)) {
      notifyKey(key, thumbnailCache.get(key));
      continue;
    }
    if (queuedKeys.has(key)) continue;
    queuedKeys.add(key);
    const mGuid =
      typeof item?.mesh_guid === "string" ? item.mesh_guid.trim() : "";
    renderQueue.push({
      key,
      item,
      epoch,
      meshData: mGuid ? meshes[mGuid] || null : null,
    });
  }

  if (renderQueue.length > 0) {
    scheduleRenderFlush();
  }
}

/**
 * Request an on-demand 3D isometric thumbnail PNG data URL for a catalog block item.
 * Calls `onReady(dataUrl)` synchronously if cached, or asynchronously after batched mesh fetch.
 */
export function requestBlockThumbnail(item, onReady) {
  if (!item || typeof item !== "object" || typeof onReady !== "function") {
    return;
  }
  const key = getThumbnailCacheKey(item);
  const cached = thumbnailCache.get(key);
  if (cached) {
    onReady(cached);
    return;
  }

  let bucket = pendingCallbacks.get(key);
  if (!bucket) {
    bucket = new Set();
    pendingCallbacks.set(key, bucket);
  }
  bucket.add(onReady);

  if (
    !queuedKeys.has(key) &&
    !inFlightKeys.has(key) &&
    !pendingBatchItems.has(key)
  ) {
    pendingBatchItems.set(key, item);
    if (batchFlushTimer === null) {
      batchFlushTimer = setTimeout(flushPendingBatch, 16);
    }
  }
}

/**
 * Bind an `<img>` element to display a block's 3D thumbnail, using a fast CSS color
 * placeholder until the rendered PNG arrives.
 */
export function applyBlockThumbnailToImg(imgEl, item) {
  if (!imgEl || !item) return;
  const key = getThumbnailCacheKey(item);
  imgEl.dataset.thumbKey = key;
  imgEl.alt = item.display_name || item.guid || "Block";

  const cached = thumbnailCache.get(key);
  if (cached) {
    imgEl.src = cached;
    imgEl.classList.add("loaded");
    return;
  }

  imgEl.classList.remove("loaded");
  requestBlockThumbnail(item, (dataUrl) => {
    if (imgEl.dataset.thumbKey !== key) return;
    imgEl.src = dataUrl;
    imgEl.classList.add("loaded");
  });
}
