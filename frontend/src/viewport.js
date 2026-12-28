import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { VoxelRayIndex } from "./voxel_dda.js";

const BLOCK_INSET_SCALE = 0.985;
const CLICK_DRAG_THRESHOLD_PX = 5;
const MAX_RELATED_HIGHLIGHTS = 512;
const MAX_STROKE_BLOCKS = 512;
const CAMERA_FOCUS_DURATION_MS = 260;
const FPS_PITCH_LIMIT = Math.PI * 0.494;
const SLICE_EPS = 1e-3;
const AXIS_INDEX = { x: 0, y: 1, z: 2 };
const WORLD_UP = new THREE.Vector3(0, 1, 0);
const TMP_FWD = new THREE.Vector3();
const TMP_RIGHT = new THREE.Vector3();
const TMP_UP = new THREE.Vector3();
const TMP_MOVE = new THREE.Vector3();

function buttonToOrbitKey(button) {
  if (button === 0) return "LEFT";
  if (button === 1) return "MIDDLE";
  if (button === 2) return "RIGHT";
  return null;
}

function stepVoxels3D(from, to, maxSteps = 128) {
  const x0 = Math.round(from[0]);
  const y0 = Math.round(from[1]);
  const z0 = Math.round(from[2]);
  const x1 = Math.round(to[0]);
  const y1 = Math.round(to[1]);
  const z1 = Math.round(to[2]);
  const dx = x1 - x0;
  const dy = y1 - y0;
  const dz = z1 - z0;
  const steps = Math.max(Math.abs(dx), Math.abs(dy), Math.abs(dz));
  if (steps === 0) return [[x1, y1, z1]];
  if (steps > maxSteps) return [];
  const out = [];
  for (let i = 1; i <= steps; i += 1) {
    const t = i / steps;
    out.push([
      Math.round(x0 + dx * t),
      Math.round(y0 + dy * t),
      Math.round(z0 + dz * t),
    ]);
  }
  return out;
}

// Precomputed 256-entry exact sRGB-to-Linear LUT (eliminates per-block pow() calls)
const SRGB_TO_LINEAR_LUT = new Float32Array(256);
for (let i = 0; i < 256; i += 1) {
  const c = i / 255;
  SRGB_TO_LINEAR_LUT[i] =
    c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
}

function srgbToLinearFast(v) {
  if (!(v > 0)) return 0;
  if (v >= 1) return 1;
  return SRGB_TO_LINEAR_LUT[(v * 255 + 0.5) | 0];
}

// Reusable scratch buffers for zero-allocation matrix/swap operations
const TMP_MAT16 = new Float32Array(16);
const TMP_POS = new THREE.Vector3();
const TMP_QUAT = new THREE.Quaternion();
const TMP_SCALE = new THREE.Vector3();
const TMP_MAT4 = new THREE.Matrix4();
const UNIT_SCALE = new THREE.Vector3(1, 1, 1);

function computeGroupCapacity(initialCount) {
  const n = Math.max(0, Math.trunc(initialCount) || 0);
  return n + Math.max(256, Math.ceil(n * 0.15));
}

function writeOrientedBoundsAt(
  boundsArr,
  slotId,
  cx,
  cy,
  cz,
  ex,
  ey,
  ez,
  qx,
  qy,
  qz,
  qw
) {
  const hx = Math.abs(ex) * 0.5;
  const hy = Math.abs(ey) * 0.5;
  const hz = Math.abs(ez) * 0.5;

  const qLen = Math.hypot(qx, qy, qz, qw);
  if (qLen > 0) {
    const inv = 1 / qLen;
    qx *= inv;
    qy *= inv;
    qz *= inv;
    qw *= inv;
  } else {
    qx = 0;
    qy = 0;
    qz = 0;
    qw = 1;
  }

  const m00 = 1 - 2 * (qy * qy + qz * qz);
  const m01 = 2 * (qx * qy - qz * qw);
  const m02 = 2 * (qx * qz + qy * qw);
  const m10 = 2 * (qx * qy + qz * qw);
  const m11 = 1 - 2 * (qx * qx + qz * qz);
  const m12 = 2 * (qy * qz - qx * qw);
  const m20 = 2 * (qx * qz - qy * qw);
  const m21 = 2 * (qy * qz + qx * qw);
  const m22 = 1 - 2 * (qx * qx + qy * qy);

  const wx = Math.abs(m00) * hx + Math.abs(m01) * hy + Math.abs(m02) * hz;
  const wy = Math.abs(m10) * hx + Math.abs(m11) * hy + Math.abs(m12) * hz;
  const wz = Math.abs(m20) * hx + Math.abs(m21) * hy + Math.abs(m22) * hz;

  const b6 = slotId * 6;
  boundsArr[b6] = cx - wx;
  boundsArr[b6 + 1] = cx + wx;
  boundsArr[b6 + 2] = cy - wy;
  boundsArr[b6 + 3] = cy + wy;
  boundsArr[b6 + 4] = cz - wz;
  boundsArr[b6 + 5] = cz + wz;
}

const UNIT_BOX_EDGE_VERTS = new Float32Array([
  -0.5, -0.5, -0.5,  0.5, -0.5, -0.5,
   0.5, -0.5, -0.5,  0.5,  0.5, -0.5,
   0.5,  0.5, -0.5, -0.5,  0.5, -0.5,
  -0.5,  0.5, -0.5, -0.5, -0.5, -0.5,
  -0.5, -0.5,  0.5,  0.5, -0.5,  0.5,
   0.5, -0.5,  0.5,  0.5,  0.5,  0.5,
   0.5,  0.5,  0.5, -0.5,  0.5,  0.5,
  -0.5,  0.5,  0.5, -0.5, -0.5,  0.5,
  -0.5, -0.5, -0.5, -0.5, -0.5,  0.5,
   0.5, -0.5, -0.5,  0.5, -0.5,  0.5,
   0.5,  0.5, -0.5,  0.5,  0.5,  0.5,
  -0.5,  0.5, -0.5, -0.5,  0.5,  0.5,
]);

function ftdToThreeCenter(x, y, z, target = new THREE.Vector3()) {
  return target.set(-x, y, z);
}

function ftdToThreeQuaternion(qx, qy, qz, qw, target = new THREE.Quaternion()) {
  return target.set(qx, -qy, -qz, qw).normalize();
}

function fromBasis(right, up, forward) {
  return [
    [right[0], up[0], forward[0]],
    [right[1], up[1], forward[1]],
    [right[2], up[2], forward[2]],
  ];
}

// Exact FtD BLR 0..23 mapping (matching backend/ftd_cad/rotations.py)
const BLR_MATRICES = [
  // 0..3: Up = +Y
  fromBasis([1, 0, 0], [0, 1, 0], [0, 0, 1]),
  fromBasis([0, 0, -1], [0, 1, 0], [1, 0, 0]),
  fromBasis([-1, 0, 0], [0, 1, 0], [0, 0, -1]),
  fromBasis([0, 0, 1], [0, 1, 0], [-1, 0, 0]),
  // 4..7: Forward = -Y
  fromBasis([1, 0, 0], [0, 0, 1], [0, -1, 0]),
  fromBasis([0, 0, -1], [1, 0, 0], [0, -1, 0]),
  fromBasis([-1, 0, 0], [0, 0, -1], [0, -1, 0]),
  fromBasis([0, 0, 1], [-1, 0, 0], [0, -1, 0]),
  // 8..11: Forward = +Y
  fromBasis([-1, 0, 0], [0, 0, 1], [0, 1, 0]),
  fromBasis([0, 0, 1], [1, 0, 0], [0, 1, 0]),
  fromBasis([1, 0, 0], [0, 0, -1], [0, 1, 0]),
  fromBasis([0, 0, -1], [-1, 0, 0], [0, 1, 0]),
  // 12..15: Up = -Y
  fromBasis([-1, 0, 0], [0, -1, 0], [0, 0, 1]),
  fromBasis([0, 0, 1], [0, -1, 0], [1, 0, 0]),
  fromBasis([1, 0, 0], [0, -1, 0], [0, 0, -1]),
  fromBasis([0, 0, -1], [0, -1, 0], [-1, 0, 0]),
  // 16..19: Up in {+X, -X}, Forward in {+Z, -Z}
  fromBasis([0, -1, 0], [1, 0, 0], [0, 0, 1]),
  fromBasis([0, 1, 0], [1, 0, 0], [0, 0, -1]),
  fromBasis([0, 1, 0], [-1, 0, 0], [0, 0, 1]),
  fromBasis([0, -1, 0], [-1, 0, 0], [0, 0, -1]),
  // 20..23: Up in {+Z, -Z}, Forward in {+X, -X}
  fromBasis([0, 1, 0], [0, 0, 1], [1, 0, 0]),
  fromBasis([0, -1, 0], [0, 0, 1], [-1, 0, 0]),
  fromBasis([0, -1, 0], [0, 0, -1], [1, 0, 0]),
  fromBasis([0, 1, 0], [0, 0, -1], [-1, 0, 0]),
];

function matMulInt(a, b) {
  return [
    [
      a[0][0] * b[0][0] + a[0][1] * b[1][0] + a[0][2] * b[2][0],
      a[0][0] * b[0][1] + a[0][1] * b[1][1] + a[0][2] * b[2][1],
      a[0][0] * b[0][2] + a[0][1] * b[1][2] + a[0][2] * b[2][2],
    ],
    [
      a[1][0] * b[0][0] + a[1][1] * b[1][0] + a[1][2] * b[2][0],
      a[1][0] * b[0][1] + a[1][1] * b[1][1] + a[1][2] * b[2][1],
      a[1][0] * b[0][2] + a[1][1] * b[1][2] + a[1][2] * b[2][2],
    ],
    [
      a[2][0] * b[0][0] + a[2][1] * b[1][0] + a[2][2] * b[2][0],
      a[2][0] * b[0][1] + a[2][1] * b[1][1] + a[2][2] * b[2][1],
      a[2][0] * b[0][2] + a[2][1] * b[1][2] + a[2][2] * b[2][2],
    ],
  ];
}

function matApply(m, v) {
  return [
    m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
    m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
    m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2],
  ];
}

function matKey(m) {
  return `${m[0][0]},${m[0][1]},${m[0][2]}|${m[1][0]},${m[1][1]},${m[1][2]}|${m[2][0]},${m[2][1]},${m[2][2]}`;
}

function quatNormalizeFtd(q) {
  const x = Number(q?.[0]) || 0;
  const y = Number(q?.[1]) || 0;
  const z = Number(q?.[2]) || 0;
  const w = Number.isFinite(Number(q?.[3])) ? Number(q[3]) : 1;
  const norm = Math.hypot(x, y, z, w);
  if (norm <= 1e-12) return [0, 0, 0, 1];
  const inv = 1 / norm;
  return [x * inv, y * inv, z * inv, w * inv];
}

function quatConjugateFtd(q) {
  return [-q[0], -q[1], -q[2], q[3]];
}

function quatMulFtd(a, b) {
  const [ax, ay, az, aw] = a;
  const [bx, by, bz, bw] = b;
  return quatNormalizeFtd([
    aw * bx + ax * bw + ay * bz - az * by,
    aw * by - ax * bz + ay * bw + az * bx,
    aw * bz + ax * by - ay * bx + az * bw,
    aw * bw - ax * bx - ay * by - az * bz,
  ]);
}

function quatRotateFtd(q, v) {
  const [qx, qy, qz, qw] = q;
  const [vx, vy, vz] = v;
  const tx = 2 * (qy * vz - qz * vy);
  const ty = 2 * (qz * vx - qx * vz);
  const tz = 2 * (qx * vy - qy * vx);
  return [
    vx + qw * tx + (qy * tz - qz * ty),
    vy + qw * ty + (qz * tx - qx * tz),
    vz + qw * tz + (qx * ty - qy * tx),
  ];
}

function quatFromMatrixFtd(m) {
  const m00 = m[0][0], m01 = m[0][1], m02 = m[0][2];
  const m10 = m[1][0], m11 = m[1][1], m12 = m[1][2];
  const m20 = m[2][0], m21 = m[2][1], m22 = m[2][2];
  const trace = m00 + m11 + m22;
  let x, y, z, w;
  if (trace > 0) {
    const s = Math.sqrt(trace + 1) * 2;
    w = 0.25 * s;
    x = (m21 - m12) / s;
    y = (m02 - m20) / s;
    z = (m10 - m01) / s;
  } else if (m00 > m11 && m00 > m22) {
    const s = Math.sqrt(1 + m00 - m11 - m22) * 2;
    w = (m21 - m12) / s;
    x = 0.25 * s;
    y = (m01 + m10) / s;
    z = (m02 + m20) / s;
  } else if (m11 > m22) {
    const s = Math.sqrt(1 + m11 - m00 - m22) * 2;
    w = (m02 - m20) / s;
    x = (m01 + m10) / s;
    y = 0.25 * s;
    z = (m12 + m21) / s;
  } else {
    const s = Math.sqrt(1 + m22 - m00 - m11) * 2;
    w = (m10 - m01) / s;
    x = (m02 + m20) / s;
    y = (m12 + m21) / s;
    z = 0.25 * s;
  }
  return quatNormalizeFtd([x, y, z, w]);
}

const BLR_QUATERNIONS = BLR_MATRICES.map((m) => quatFromMatrixFtd(m));
const BLR_KEY_TO_INDEX = new Map(BLR_MATRICES.map((m, idx) => [matKey(m), idx]));

const ROT90_MATS = {
  x: [[1, 0, 0], [0, 0, -1], [0, 1, 0]],
  y: [[0, 0, 1], [0, 1, 0], [-1, 0, 0]],
  z: [[0, -1, 0], [1, 0, 0], [0, 0, 1]],
};

const REFLECTION_MATS = {
  x: [[-1, 0, 0], [0, 1, 0], [0, 0, 1]],
  y: [[1, 0, 0], [0, -1, 0], [0, 0, 1]],
  z: [[1, 0, 0], [0, 1, 0], [0, 0, -1]],
};

export function rotateBlr90(blr, axis = "y", steps = 1) {
  const idx = Number.isInteger(blr) && blr >= 0 && blr < 24 ? blr : 0;
  const ax = typeof axis === "string" ? axis.toLowerCase() : "y";
  const stepMat = ROT90_MATS[ax] || ROT90_MATS.y;
  let cur = BLR_MATRICES[idx];
  const count = ((Math.trunc(Number(steps) || 0) % 4) + 4) % 4;
  for (let i = 0; i < count; i += 1) {
    cur = matMulInt(stepMat, cur);
  }
  return BLR_KEY_TO_INDEX.get(matKey(cur)) ?? 0;
}

export function mirrorBlr(blr, worldAxis = "x", localMirrorAxis = "x") {
  const idx = Number.isInteger(blr) && blr >= 0 && blr < 24 ? blr : 0;
  const wMat = REFLECTION_MATS[String(worldAxis || "x").toLowerCase()] || REFLECTION_MATS.x;
  const lMat = REFLECTION_MATS[String(localMirrorAxis || "x").toLowerCase()] || REFLECTION_MATS.x;
  const res = matMulInt(wMat, matMulInt(BLR_MATRICES[idx], lMat));
  return BLR_KEY_TO_INDEX.get(matKey(res)) ?? 0;
}

const IDENTITY_CONSTRUCT_TRANSFORM = {
  worldPos: [0, 0, 0],
  worldQuat: [0, 0, 0, 1],
  invWorldQuat: [0, 0, 0, 1],
};

function snapToCardinalAxis(dir) {
  const ax = Math.abs(dir[0]);
  const ay = Math.abs(dir[1]);
  const az = Math.abs(dir[2]);
  if (ax >= ay && ax >= az) {
    return [dir[0] >= 0 ? 1 : -1, 0, 0];
  }
  if (ay >= ax && ay >= az) {
    return [0, dir[1] >= 0 ? 1 : -1, 0];
  }
  return [0, 0, dir[2] >= 0 ? 1 : -1];
}

function disposeObject3D(obj, skipMaterials = null, skipGeometries = null) {
  if (!obj) return;
  const disposedGeos = new Set();
  const disposedMats = new Set();
  const disposedInstanced = new Set();
  obj.traverse((child) => {
    if (
      child.isInstancedMesh &&
      typeof child.dispose === "function" &&
      !disposedInstanced.has(child)
    ) {
      disposedInstanced.add(child);
      child.dispose();
    }
    if (
      child.geometry &&
      !disposedGeos.has(child.geometry) &&
      (!skipGeometries || !skipGeometries.has(child.geometry))
    ) {
      disposedGeos.add(child.geometry);
      child.geometry.dispose();
    }
    if (child.material) {
      const mats = Array.isArray(child.material)
        ? child.material
        : [child.material];
      for (const m of mats) {
        if (
          m &&
          !disposedMats.has(m) &&
          (!skipMaterials || !skipMaterials.has(m))
        ) {
          disposedMats.add(m);
          m.dispose();
        }
      }
    }
  });
}

function isArrayLike(value) {
  return Array.isArray(value) || ArrayBuffer.isView(value);
}

function isIntentionalEmptyMesh(data) {
  return Boolean(
    data &&
      data.vertex_count === 0 &&
      data.triangle_count === 0 &&
      isArrayLike(data.positions) &&
      data.positions.length === 0
  );
}

function isValidMeshData(data) {
  return Boolean(
    data &&
      isArrayLike(data.positions) &&
      data.positions.length >= 9 &&
      data.positions.length % 3 === 0 &&
      isArrayLike(data.indices) &&
      data.indices.length >= 3 &&
      data.indices.length % 3 === 0
  );
}

export class Viewport {
  constructor(container, callbacks = {}) {
    this.container = container;
    this.controlsManager = callbacks.controlsManager || null;
    this.onSelectBlock =
      typeof callbacks.onSelectBlock === "function"
        ? callbacks.onSelectBlock
        : () => {};
    this.onEditClick =
      typeof callbacks.onEditClick === "function"
        ? callbacks.onEditClick
        : () => {};
    this.onEditStroke =
      typeof callbacks.onEditStroke === "function"
        ? callbacks.onEditStroke
        : () => {};
    this.onCameraLookModeChange =
      typeof callbacks.onCameraLookModeChange === "function"
        ? callbacks.onCameraLookModeChange
        : () => {};

    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(0x0d1117);

    const width = Math.max(container.clientWidth || 800, 1);
    const height = Math.max(container.clientHeight || 600, 1);
    const aspect = width / height;

    this.renderer = new THREE.WebGLRenderer({
      antialias: true,
      powerPreference: "high-performance",
    });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.setSize(width, height, false);
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.toneMapping = THREE.NoToneMapping;
    this.renderer.domElement.style.display = "block";
    this.renderer.domElement.style.width = "100%";
    this.renderer.domElement.style.height = "100%";
    this.renderer.domElement.tabIndex = -1;
    this.container.appendChild(this.renderer.domElement);

    this.perspCamera = new THREE.PerspectiveCamera(45, aspect, 0.1, 10000);
    this.perspCamera.position.set(-40, 28, 45);

    this.orthoHalfHeight = 30;
    this.orthoCamera = new THREE.OrthographicCamera(
      -this.orthoHalfHeight * aspect,
      this.orthoHalfHeight * aspect,
      this.orthoHalfHeight,
      -this.orthoHalfHeight,
      -5000,
      5000
    );

    this.activeCamera = this.perspCamera;
    this.cameraMode = "perspective"; // "perspective" | "ortho2d"
    this.cameraLookMode = "orbit"; // "orbit" | "fps"
    this.activeOrthoAxis = null;
    this.savedPerspState = null;

    this._fpsEuler = new THREE.Euler(0, 0, 0, "YXZ");
    this._fpsPivotDistance = 24;
    this._fpsDrag = null;
    this._pressedFlyCodes = new Set();
    this._lastFlyTime = null;

    this.perspControls = new OrbitControls(this.perspCamera, this.renderer.domElement);
    this.perspControls.enableDamping = true;
    this.perspControls.dampingFactor = 0.08;
    this.perspControls.screenSpacePanning = true;
    this.perspControls.maxDistance = 5000;
    if ("zoomToCursor" in this.perspControls) {
      this.perspControls.zoomToCursor = true;
    }
    this._onControlsStart = () => {
      this._cameraAnim = null;
      this.requestRender();
    };
    this._onControlsChange = () => {
      this.requestRender();
    };
    this.perspControls.addEventListener("start", this._onControlsStart);
    this.perspControls.addEventListener("change", this._onControlsChange);
    this.orthoControls = null;
    this.controls = this.perspControls;
    this._cameraAnim = null;
    this.syncControlScheme();

    this._setupLights();
    this._setupSelectionHighlight();

    // Shared persistent materials (FrontSide/DoubleSide split) & unit box geometry
    this.solidClosedMeshMaterial = new THREE.MeshLambertMaterial({
      color: 0xffffff,
      side: THREE.FrontSide,
    });
    this.solidOpenMeshMaterial = new THREE.MeshLambertMaterial({
      color: 0xffffff,
      side: THREE.DoubleSide,
    });
    this.solidBoxMaterial = new THREE.MeshLambertMaterial({
      color: 0xffffff,
      side: THREE.FrontSide,
    });
    this._sharedMaterials = new Set([
      this.solidClosedMeshMaterial,
      this.solidOpenMeshMaterial,
      this.solidBoxMaterial,
    ]);
    this._sharedUnitBoxGeo = new THREE.BoxGeometry(1, 1, 1);
    this._sharedGeometries = new Set([this._sharedUnitBoxGeo]);

    // Dynamic scene state (compact slot-indexed SoA + compacted InstancedMesh groups)
    this.boxGroup = null;
    this.boxMesh = null;
    this.boxGhostMesh = null;
    this.boxGroups = [];
    this.boxGroupByGhost = [-1, -1];
    this.boxGhostMaterial = null;
    this._boxGroupDirty = false;

    this.meshGroup = null;
    this.meshGroups = [];
    this.meshGroupByKey = new Map();
    this.meshGhostMaterials = [];
    this.ghostClosedMeshMaterial = null;
    this.ghostOpenMeshMaterial = null;
    this.ghostFallbackBoxMaterial = null;
    this.meshDataByGuid = new Map();
    this.meshGeometryByGuid = new Map();

    // Slot-indexed compact SoA arrays
    this.slotCapacity = 0;
    this.slotAllocCap = 0;
    this.aliveFlags = null;
    this.occludedFlags = null;
    this.visibleFlags = null;
    this.ghostFlags = null;
    this.constructIndices = null;
    this.blockIndices = null;
    this.centers = null;
    this.anchors = null;
    this.hasAnchors = false;
    this.extents = null;
    this.quaternions = null;
    this.paintColors = null;
    this.lodColors = null;
    this.categoryColors = null;
    this.armourColors = null;
    this.diffColors = null;
    this.lintColors = null;
    this.statusArray = null;
    this.meshIndices = null;
    this.meshPalette = [null];
    this.meshGuidToPaletteIdx = new Map();
    this.instanceBounds = null;
    this.slotToMeshGroupIdx = null;
    this.slotToMeshLocalIdx = null;
    this.slotToBoxGroupIdx = null;
    this.slotToBoxLocalIdx = null;

    this.instancesData = null;
    this.visibleCount = 0;
    this.totalCount = 0;
    this.renderMode = "mesh"; // "mesh" | "box"
    this.colorMode = "paint";
    this.hasDiffStatuses = false;
    this.hasLintSeverities = false;
    this.ghostUnchanged = true;
    this.occlusionCullingEnabled = true;
    this._lastHiddenConstructs = null;
    this._lastStatusFilter = null;
    this._lastSlicePredicate = null;
    this.boundsMin = null;
    this.boundsMax = null;
    this.centerOfMass = null;
    this.centerOfMassA = null;
    this.centerOfMassB = null;
    this.selectedInstanceIndex = null;

    // Amanatides-Woo 3D Voxel DDA spatial index
    this.voxelIndex = new VoxelRayIndex();

    this.gridGroup = null;
    this.gridVisible = true;
    this.comGroup = null;
    this.comVisible = false;
    this.relatedHighlightGroup = null;
    this.relatedHighlightIndices = [];
    this.armorRayGroup = null;

    // Tier 4 CAD Edit mode state & gizmos
    this.constructTransforms = new Map();
    this.activeSliceState = null;
    this.editConfig = {
      active: false,
      tool: "place",
      activeConstructIndex: 0,
      constructs: [],
      selectedBlock: null,
      rotationIndex: 0,
      overwrite: false,
      mirror: { enabled: false, axis: "x", plane: 0 },
      boxCornerA: null,
      boxCornerB: null,
    };
    this.editGhostGroup = null;
    this.editGhostPrimary = null;
    this.editGhostMirror = null;
    this.editGhostPrimaryMat = null;
    this.editGhostPrimaryEdgeMat = null;
    this.mirrorPlaneGroup = null;
    this.boxSelectionGroup = null;
    this.editStrokeGroup = null;
    this._editStroke = null;
    this._lastHoverVoxel = null;
    this._hoverRafId = null;
    this._pendingHoverEvent = null;

    // Raycasting & click detection
    this.raycaster = new THREE.Raycaster();
    this.pointerNdc = new THREE.Vector2();
    this._pointerDown = null;
    this._activePointers = new Set();

    this._onPointerDown = this._handlePointerDown.bind(this);
    this._onPointerUp = this._handlePointerUp.bind(this);
    this._onPointerCancel = this._handlePointerCancel.bind(this);
    this._onPointerMove = this._handlePointerMove.bind(this);
    this._onPointerLeave = this._handlePointerLeave.bind(this);
    this._onWheel = this._handleWheel.bind(this);
    this._onContextMenu = (event) => {
      event.preventDefault();
    };
    this._onMouseDownPreventMiddleScroll = (event) => {
      if (event.button === 1) {
        event.preventDefault();
      }
    };
    this._onWindowBlur = () => {
      this._activePointers.clear();
      this._pointerDown = null;
      this._fpsDrag = null;
      this.clearFlyKeys();
      this.cancelEditStroke();
    };
    this._onVisibilityChange = () => {
      if (document.hidden) {
        this._onWindowBlur();
      }
    };
    this.renderer.domElement.addEventListener(
      "pointerdown",
      this._onPointerDown,
      { capture: true }
    );
    this.renderer.domElement.addEventListener(
      "mousedown",
      this._onMouseDownPreventMiddleScroll
    );
    this.renderer.domElement.addEventListener("contextmenu", this._onContextMenu);
    this.renderer.domElement.addEventListener("wheel", this._onWheel, {
      passive: false,
    });
    window.addEventListener("pointerup", this._onPointerUp);
    window.addEventListener("pointercancel", this._onPointerCancel);
    window.addEventListener("pointermove", this._onPointerMove);
    window.addEventListener("blur", this._onWindowBlur);
    document.addEventListener("visibilitychange", this._onVisibilityChange);
    this.renderer.domElement.addEventListener("pointerleave", this._onPointerLeave);

    // ResizeObserver for crisp aspect ratio on sidebar/window resize
    this._resizeObserver = new ResizeObserver(() => this._handleResize());
    this._resizeObserver.observe(this.container);

    // On-demand render loop
    this._rafId = null;
    this._needsRender = true;
    this._disposed = false;
    this._animate = this._animate.bind(this);
    this.requestRender();
  }

  _setupLights() {
    const hemi = new THREE.HemisphereLight(0xf1f5f9, 0x475569, 1.15);
    hemi.position.set(0, 100, 0);
    this.scene.add(hemi);

    const keyLight = new THREE.DirectionalLight(0xffffff, 0.95);
    keyLight.position.set(120, 180, 140);
    this.scene.add(keyLight);

    const fillLight = new THREE.DirectionalLight(0xbfd7ff, 0.55);
    fillLight.position.set(-130, -90, -110);
    this.scene.add(fillLight);
  }

  _setupSelectionHighlight() {
    const boxGeo = new THREE.BoxGeometry(1, 1, 1);
    const edgesGeo = new THREE.EdgesGeometry(boxGeo);
    boxGeo.dispose();

    const lineMat = new THREE.LineBasicMaterial({
      color: 0x22d3ee,
      depthTest: false,
      transparent: true,
      opacity: 0.96,
    });
    this.selectionHighlight = new THREE.LineSegments(edgesGeo, lineMat);
    this.selectionHighlight.visible = false;
    this.selectionHighlight.renderOrder = 15;
    this.selectionHighlight.frustumCulled = false;
    this.scene.add(this.selectionHighlight);
  }

  requestRender() {
    if (this._disposed) return;
    this._needsRender = true;
    if (!this._inAnimate && this._rafId === null) {
      this._rafId = requestAnimationFrame(this._animate);
    }
  }

  _animate() {
    this._rafId = null;
    if (this._disposed) return;

    this._inAnimate = true;
    let controlsChanged = false;
    let flyActive = false;
    try {
      const now = performance.now();
      flyActive = this._stepFlyCamera(now);

      let animActive = false;
      if (this._cameraAnim && this.cameraMode === "perspective") {
        animActive = true;
        const anim = this._cameraAnim;
        const elapsed = now - anim.startTime;
        const t = Math.min(1, Math.max(0, elapsed / anim.durationMs));
        const ease = 1 - (1 - t) * (1 - t) * (1 - t);
        this.perspCamera.position.lerpVectors(anim.fromPos, anim.toPos, ease);
        this.perspControls.target.lerpVectors(anim.fromTarget, anim.toTarget, ease);
        if (this.cameraLookMode === "fps") {
          this.perspCamera.lookAt(this.perspControls.target);
          this._syncFpsEulerFromCamera();
        }
        if (t >= 1) {
          this._cameraAnim = null;
        }
      }

      if (this.cameraMode === "ortho2d" && this.orthoControls) {
        controlsChanged = Boolean(this.orthoControls.update());
      } else if (this.cameraLookMode !== "fps") {
        controlsChanged = Boolean(this.perspControls.update());
      }

      if (this._needsRender || controlsChanged || animActive || flyActive) {
        this._needsRender = false;
        this.renderer.render(this.scene, this.activeCamera);
      }
    } finally {
      this._inAnimate = false;
    }

    if (
      !this._disposed &&
      this._rafId === null &&
      (this._needsRender ||
        controlsChanged ||
        this._cameraAnim !== null ||
        flyActive)
    ) {
      this._rafId = requestAnimationFrame(this._animate);
    }
  }

  _handleResize() {
    const width = Math.max(this.container.clientWidth || 1, 1);
    const height = Math.max(this.container.clientHeight || 1, 1);
    const aspect = width / height;

    this.renderer.setSize(width, height, false);

    this.perspCamera.aspect = aspect;
    this.perspCamera.updateProjectionMatrix();

    this._updateOrthoFrustum(aspect);
    this.requestRender();
  }

  _updateOrthoFrustum(aspect) {
    const halfH = this.orthoHalfHeight;
    const halfW = halfH * aspect;
    this.orthoCamera.left = -halfW;
    this.orthoCamera.right = halfW;
    this.orthoCamera.top = halfH;
    this.orthoCamera.bottom = -halfH;
    this.orthoCamera.updateProjectionMatrix();
  }

  _applyGhostMaterialProps(material, isMeshView = false) {
    if (!material) return;
    if (this.ghostUnchanged) {
      material.transparent = true;
      material.opacity = 0.16;
      material.depthWrite = false;
      if ("roughness" in material) material.roughness = 0.85;
      if ("metalness" in material) material.metalness = 0.05;
    } else {
      material.transparent = false;
      material.opacity = 1.0;
      material.depthWrite = true;
      if ("roughness" in material) material.roughness = isMeshView ? 0.62 : 0.65;
      if ("metalness" in material) material.metalness = isMeshView ? 0.16 : 0.15;
    }
    material.needsUpdate = true;
  }

  _syncGhostMaterials() {
    if (this.boxGhostMaterial) {
      this._applyGhostMaterialProps(this.boxGhostMaterial, false);
    }
    for (const entry of this.meshGhostMaterials) {
      this._applyGhostMaterialProps(entry.material, entry.isMeshView);
    }
    this.requestRender();
  }

  setGhostUnchanged(enabled) {
    this.ghostUnchanged = Boolean(enabled);
    this._syncGhostMaterials();
  }

  setGhostHealthy(enabled) {
    this.setGhostUnchanged(enabled);
  }

  _getStatusArray() {
    return this.statusArray;
  }

  _disposeBoxGroup() {
    if (this.boxGroup) {
      this.scene.remove(this.boxGroup);
      disposeObject3D(this.boxGroup, this._sharedMaterials, this._sharedGeometries);
      this.boxGroup = null;
    }
    this.boxMesh = null;
    this.boxGhostMesh = null;
    this.boxGroups = [];
    this.boxGroupByGhost = [-1, -1];
    this.boxGhostMaterial = null;
    if (this.slotToBoxGroupIdx) this.slotToBoxGroupIdx.fill(-1);
    if (this.slotToBoxLocalIdx) this.slotToBoxLocalIdx.fill(-1);
  }

  _disposeMeshGroup() {
    if (this.meshGroup) {
      this.scene.remove(this.meshGroup);
      disposeObject3D(this.meshGroup, this._sharedMaterials, this._sharedGeometries);
      this.meshGroup = null;
    }
    for (const geo of this.meshGeometryByGuid.values()) {
      geo.dispose();
    }
    this.meshGeometryByGuid.clear();
    this.meshGroups = [];
    this.meshGroupByKey.clear();
    this.meshGhostMaterials = [];
    this.ghostClosedMeshMaterial = null;
    this.ghostOpenMeshMaterial = null;
    this.ghostFallbackBoxMaterial = null;
    if (this.slotToMeshGroupIdx) this.slotToMeshGroupIdx.fill(-1);
    if (this.slotToMeshLocalIdx) this.slotToMeshLocalIdx.fill(-1);
  }

  clearRelatedHighlights() {
    this.relatedHighlightIndices = [];
    this._disposeRelatedHighlightGroup();
    this.requestRender();
  }

  _disposeRelatedHighlightGroup() {
    if (this.relatedHighlightGroup) {
      this.scene.remove(this.relatedHighlightGroup);
      disposeObject3D(this.relatedHighlightGroup);
      this.relatedHighlightGroup = null;
    }
  }

  setRelatedHighlights(indices) {
    this.clearRelatedHighlights();
    if (!this.aliveFlags || this.slotCapacity === 0 || !isArrayLike(indices) || indices.length === 0) {
      return;
    }

    const validIndices = [];
    const seen = new Set();
    for (let i = 0; i < indices.length; i += 1) {
      const idx = Number(indices[i]);
      if (
        !Number.isInteger(idx) ||
        idx < 0 ||
        idx >= this.slotCapacity ||
        this.aliveFlags[idx] !== 1 ||
        seen.has(idx) ||
        idx === this.selectedInstanceIndex
      ) {
        continue;
      }
      seen.add(idx);
      validIndices.push(idx);
      if (validIndices.length >= MAX_RELATED_HIGHLIGHTS) break;
    }

    this.relatedHighlightIndices = validIndices;
    this._rebuildRelatedHighlightGroup();
    this.requestRender();
  }

  _rebuildRelatedHighlightGroup() {
    this._disposeRelatedHighlightGroup();
    if (
      !this.aliveFlags ||
      !Array.isArray(this.relatedHighlightIndices) ||
      this.relatedHighlightIndices.length === 0
    ) {
      return;
    }

    const flags = this.visibleFlags;
    const alive = this.aliveFlags;
    const activeIndices = [];
    for (let i = 0; i < this.relatedHighlightIndices.length; i += 1) {
      const idx = this.relatedHighlightIndices[i];
      if (
        idx >= 0 &&
        idx < this.slotCapacity &&
        alive[idx] === 1 &&
        (!flags || flags[idx] === 1)
      ) {
        activeIndices.push(idx);
      }
    }

    if (activeIndices.length === 0) return;

    const group = new THREE.Group();
    const { centers, extents, quaternions } = this;
    const len = activeIndices.length;

    const fillGeo = new THREE.BoxGeometry(1, 1, 1);
    const fillMat = new THREE.MeshBasicMaterial({
      color: 0xfab829,
      transparent: true,
      opacity: 0.22,
      depthWrite: false,
      depthTest: false,
    });
    const instFill = new THREE.InstancedMesh(fillGeo, fillMat, len);
    instFill.frustumCulled = false;
    instFill.renderOrder = 13;

    const linePositions = new Float32Array(len * 24 * 3);
    const pos = new THREE.Vector3();
    const quat = new THREE.Quaternion();
    const scale = new THREE.Vector3();
    const mat = new THREE.Matrix4();
    const tmpVert = new THREE.Vector3();

    let writeOffset = 0;
    for (let localIdx = 0; localIdx < len; localIdx += 1) {
      const globalIdx = activeIndices[localIdx];
      const i3 = globalIdx * 3;
      const i4 = globalIdx * 4;

      ftdToThreeCenter(centers[i3], centers[i3 + 1], centers[i3 + 2], pos);
      ftdToThreeQuaternion(
        quaternions[i4],
        quaternions[i4 + 1],
        quaternions[i4 + 2],
        quaternions[i4 + 3],
        quat
      );
      scale.set(
        extents[i3] * 1.025,
        extents[i3 + 1] * 1.025,
        extents[i3 + 2] * 1.025
      );
      mat.compose(pos, quat, scale);
      instFill.setMatrixAt(localIdx, mat);

      for (let v = 0; v < UNIT_BOX_EDGE_VERTS.length; v += 3) {
        tmpVert
          .set(
            UNIT_BOX_EDGE_VERTS[v],
            UNIT_BOX_EDGE_VERTS[v + 1],
            UNIT_BOX_EDGE_VERTS[v + 2]
          )
          .applyMatrix4(mat);
        linePositions[writeOffset] = tmpVert.x;
        linePositions[writeOffset + 1] = tmpVert.y;
        linePositions[writeOffset + 2] = tmpVert.z;
        writeOffset += 3;
      }
    }

    instFill.instanceMatrix.needsUpdate = true;
    group.add(instFill);

    const lineGeo = new THREE.BufferGeometry();
    lineGeo.setAttribute(
      "position",
      new THREE.BufferAttribute(linePositions, 3)
    );
    const lineMat = new THREE.LineBasicMaterial({
      color: 0xfab829,
      transparent: true,
      opacity: 0.85,
      depthTest: false,
    });
    const lineMesh = new THREE.LineSegments(lineGeo, lineMat);
    lineMesh.frustumCulled = false;
    lineMesh.renderOrder = 14;
    group.add(lineMesh);

    this.relatedHighlightGroup = group;
    this.scene.add(group);
  }

  clearArmorRayIndicators() {
    if (this.armorRayGroup) {
      this.scene.remove(this.armorRayGroup);
      disposeObject3D(this.armorRayGroup);
      this.armorRayGroup = null;
      this.requestRender();
    }
  }

  setArmorRayIndicators(worldCenter, armorProfile, options = null) {
    this.clearArmorRayIndicators();
    if (
      !Array.isArray(worldCenter) ||
      worldCenter.length < 3 ||
      !armorProfile ||
      typeof armorProfile !== "object"
    ) {
      return;
    }

    const fx = Number(worldCenter[0]);
    const fy = Number(worldCenter[1]);
    const fz = Number(worldCenter[2]);
    if (!Number.isFinite(fx) || !Number.isFinite(fy) || !Number.isFinite(fz)) {
      return;
    }

    const minArmorM = Number.isFinite(Number(options?.min_armor_m))
      ? Number(options.min_armor_m)
      : 2;
    const minArmorAc = Number.isFinite(Number(options?.min_armor_ac))
      ? Number(options.min_armor_ac)
      : 30;

    const defaultDirs = {
      pos_x: [1, 0, 0],
      neg_x: [-1, 0, 0],
      pos_y: [0, 1, 0],
      neg_y: [0, -1, 0],
      pos_z: [0, 0, 1],
      neg_z: [0, 0, -1],
    };

    const entries = Object.entries(armorProfile).filter(
      ([, ray]) => ray && typeof ray === "object"
    );
    if (entries.length === 0) return;

    const origin = ftdToThreeCenter(fx, fy, fz);
    const group = new THREE.Group();
    const linePos = [];
    const lineColors = [];
    const upVec = new THREE.Vector3(0, 1, 0);
    const sharedConeGeo = new THREE.ConeGeometry(0.22, 0.55, 8);
    const tmpColor = new THREE.Color();

    for (const [axisKey, ray] of entries) {
      const rawDir =
        Array.isArray(ray.direction) && ray.direction.length >= 3
          ? ray.direction
          : defaultDirs[axisKey];
      if (!rawDir) continue;

      const rx = Number(rawDir[0]);
      const ry = Number(rawDir[1]);
      const rz = Number(rawDir[2]);
      // Convert FtD cardinal direction to Three.js space (-X_three = +X_ftd)
      const dir = new THREE.Vector3(
        Number.isFinite(rx) ? -rx : 0,
        Number.isFinite(ry) ? ry : 0,
        Number.isFinite(rz) ? rz : 0
      );
      if (dir.lengthSq() < 1e-6) continue;
      dir.normalize();

      const solidM = Number(ray.solid_armor_m ?? 0);
      const maxAc = Number(ray.max_ac ?? 0);
      const isExposed = Boolean(ray.exposed) || solidM <= 0;
      const isThin =
        !isExposed &&
        (solidM < minArmorM || (axisKey !== "neg_y" && maxAc < minArmorAc));

      let hexColor = 0x2ed973; // Armored
      let rayLength = 3.2;
      if (isExposed) {
        hexColor = 0xf2474d; // Exposed (0m)
        rayLength = 4.6;
      } else if (isThin) {
        hexColor = 0xfab829; // Thin (< minArmorM or < minArmorAc)
        rayLength = 3.8;
      }

      const startPt = origin.clone().addScaledVector(dir, 0.55);
      const endPt = origin.clone().addScaledVector(dir, rayLength);

      linePos.push(
        startPt.x, startPt.y, startPt.z,
        endPt.x, endPt.y, endPt.z
      );

      tmpColor.setHex(hexColor, THREE.SRGBColorSpace);
      lineColors.push(
        tmpColor.r, tmpColor.g, tmpColor.b,
        tmpColor.r, tmpColor.g, tmpColor.b
      );

      const coneMat = new THREE.MeshBasicMaterial({
        color: hexColor,
        transparent: true,
        opacity: 0.94,
        depthTest: false,
      });
      const cone = new THREE.Mesh(sharedConeGeo, coneMat);
      cone.position.copy(endPt);
      cone.quaternion.setFromUnitVectors(upVec, dir);
      cone.renderOrder = 18;
      cone.frustumCulled = false;
      group.add(cone);
    }

    if (linePos.length === 0) {
      sharedConeGeo.dispose();
      return;
    }

    const lineGeo = new THREE.BufferGeometry();
    lineGeo.setAttribute(
      "position",
      new THREE.Float32BufferAttribute(linePos, 3)
    );
    lineGeo.setAttribute(
      "color",
      new THREE.Float32BufferAttribute(lineColors, 3)
    );
    const lineMat = new THREE.LineBasicMaterial({
      vertexColors: true,
      transparent: true,
      opacity: 0.95,
      depthTest: false,
    });
    const lineSegments = new THREE.LineSegments(lineGeo, lineMat);
    lineSegments.renderOrder = 17;
    lineSegments.frustumCulled = false;
    group.add(lineSegments);

    if (
      this.selectedInstanceIndex !== null &&
      this.visibleFlags &&
      this.visibleFlags[this.selectedInstanceIndex] !== 1
    ) {
      group.visible = false;
    }

    this.armorRayGroup = group;
    this.scene.add(group);
    this.requestRender();
  }

  _computeConstructTransforms(constructs) {
    const map = new Map();
    const list = Array.isArray(constructs) ? constructs : [];
    for (const c of list) {
      if (!c || typeof c.index !== "number") continue;
      const lp =
        Array.isArray(c.local_position) && c.local_position.length >= 3
          ? [
              Number(c.local_position[0]) || 0,
              Number(c.local_position[1]) || 0,
              Number(c.local_position[2]) || 0,
            ]
          : [0, 0, 0];
      const lr =
        Array.isArray(c.local_rotation) && c.local_rotation.length >= 4
          ? quatNormalizeFtd(c.local_rotation)
          : [0, 0, 0, 1];
      const parent =
        c.parent_index !== null && c.parent_index !== undefined
          ? map.get(c.parent_index)
          : null;
      let worldPos;
      let worldQuat;
      if (parent) {
        const rotated = quatRotateFtd(parent.worldQuat, lp);
        worldPos = [
          parent.worldPos[0] + rotated[0],
          parent.worldPos[1] + rotated[1],
          parent.worldPos[2] + rotated[2],
        ];
        worldQuat = quatMulFtd(parent.worldQuat, lr);
      } else {
        worldPos = lp;
        worldQuat = lr;
      }
      map.set(c.index, {
        worldPos,
        worldQuat,
        invWorldQuat: quatConjugateFtd(worldQuat),
      });
    }
    this.constructTransforms = map;
  }

  _getConstructTransform(constructIndex) {
    return (
      this.constructTransforms.get(Number(constructIndex)) ||
      IDENTITY_CONSTRUCT_TRANSFORM
    );
  }

  _constructLocalToThree(localPos, localQuat, xf) {
    const rotPos = quatRotateFtd(xf.worldQuat, localPos);
    const wx = xf.worldPos[0] + rotPos[0];
    const wy = xf.worldPos[1] + rotPos[1];
    const wz = xf.worldPos[2] + rotPos[2];
    const worldQuatFtd = quatMulFtd(xf.worldQuat, localQuat || [0, 0, 0, 1]);
    return {
      position: ftdToThreeCenter(wx, wy, wz),
      quaternion: ftdToThreeQuaternion(
        worldQuatFtd[0],
        worldQuatFtd[1],
        worldQuatFtd[2],
        worldQuatFtd[3]
      ),
    };
  }

  _threePointToConstructLocal(vThree, xf) {
    const rel = [
      -vThree.x - xf.worldPos[0],
      vThree.y - xf.worldPos[1],
      vThree.z - xf.worldPos[2],
    ];
    return quatRotateFtd(xf.invWorldQuat, rel);
  }

  _threeDirToConstructLocal(dirThree, xf) {
    return quatRotateFtd(xf.invWorldQuat, [-dirThree.x, dirThree.y, dirThree.z]);
  }

  _disposeEditGhostGroup() {
    if (this.editGhostGroup) {
      this.scene.remove(this.editGhostGroup);
      disposeObject3D(this.editGhostGroup);
      this.editGhostGroup = null;
    }
    this.editGhostPrimary = null;
    this.editGhostMirror = null;
    this.editGhostPrimaryMat = null;
    this.editGhostPrimaryEdgeMat = null;
    this._lastHoverVoxel = null;
  }

  _disposeMirrorPlaneGizmo() {
    if (this.mirrorPlaneGroup) {
      this.scene.remove(this.mirrorPlaneGroup);
      disposeObject3D(this.mirrorPlaneGroup);
      this.mirrorPlaneGroup = null;
      this.requestRender();
    }
  }

  _disposeBoxSelectionGizmo() {
    if (this.boxSelectionGroup) {
      this.scene.remove(this.boxSelectionGroup);
      disposeObject3D(this.boxSelectionGroup);
      this.boxSelectionGroup = null;
      this.requestRender();
    }
  }

  _disposeEditStrokeGizmo() {
    if (this.editStrokeGroup) {
      this.scene.remove(this.editStrokeGroup);
      disposeObject3D(this.editStrokeGroup, this._sharedMaterials, this._sharedGeometries);
      this.editStrokeGroup = null;
      this.requestRender();
    }
  }

  cancelEditStroke() {
    const hadStroke = Boolean(this._editStroke);
    this._editStroke = null;
    this._disposeEditStrokeGizmo();
    return hadStroke;
  }

  _disposeEditGizmos() {
    this._disposeEditGhostGroup();
    this._disposeMirrorPlaneGizmo();
    this._disposeBoxSelectionGizmo();
    this.cancelEditStroke();
  }

  _ensureEditGhostGroup() {
    if (this.editGhostGroup) return;

    const makeGhostBox = (fillHex, edgeHex, fillOpacity) => {
      const grp = new THREE.Group();
      const boxGeo = new THREE.BoxGeometry(1, 1, 1);
      const fillMat = new THREE.MeshBasicMaterial({
        color: fillHex,
        transparent: true,
        opacity: fillOpacity,
        depthWrite: false,
      });
      const fillMesh = new THREE.Mesh(boxGeo, fillMat);
      fillMesh.renderOrder = 20;
      grp.add(fillMesh);

      const edgesGeo = new THREE.EdgesGeometry(boxGeo);
      const edgeMat = new THREE.LineBasicMaterial({
        color: edgeHex,
        transparent: true,
        opacity: 0.95,
        depthTest: false,
      });
      const edges = new THREE.LineSegments(edgesGeo, edgeMat);
      edges.renderOrder = 21;
      grp.add(edges);

      grp.visible = false;
      return { grp, fillMat, edgeMat };
    };

    const primary = makeGhostBox(0x22d3ee, 0x38bdf8, 0.34);
    const mirror = makeGhostBox(0xe879f9, 0xf0abfc, 0.28);

    const root = new THREE.Group();
    root.add(primary.grp);
    root.add(mirror.grp);
    this.scene.add(root);

    this.editGhostGroup = root;
    this.editGhostPrimary = primary.grp;
    this.editGhostMirror = mirror.grp;
    this.editGhostPrimaryMat = primary.fillMat;
    this.editGhostPrimaryEdgeMat = primary.edgeMat;
  }

  _hideEditGhostPreview() {
    let changed = false;
    if (this.editGhostPrimary && this.editGhostPrimary.visible) {
      this.editGhostPrimary.visible = false;
      changed = true;
    }
    if (this.editGhostMirror && this.editGhostMirror.visible) {
      this.editGhostMirror.visible = false;
      changed = true;
    }
    this._lastHoverVoxel = null;
    if (changed) {
      this.requestRender();
    }
  }

  _updateEditGhostPreview(targetVoxel) {
    const cfg = this.editConfig;
    const isPreviewTool =
      cfg.tool === "place" ||
      cfg.tool === "box_select" ||
      cfg.tool === "box_fill" ||
      cfg.tool === "box_hollow" ||
      cfg.tool === "box_delete";

    if (!cfg.active || !isPreviewTool || !Array.isArray(targetVoxel)) {
      this._hideEditGhostPreview();
      return;
    }

    this._ensureEditGhostGroup();
    const prevHover = this._lastHoverVoxel;
    this._lastHoverVoxel = targetVoxel.slice(0, 3);

    const xf = this._getConstructTransform(cfg.activeConstructIndex);
    const isBoxTool =
      cfg.tool === "box_select" ||
      cfg.tool === "box_fill" ||
      cfg.tool === "box_hollow" ||
      cfg.tool === "box_delete";

    let extents = [1, 1, 1];
    let localCenter = [0, 0, 0];
    let rotIdx = 0;

    if (!isBoxTool && cfg.selectedBlock) {
      const blk = cfg.selectedBlock;
      const sn = Array.isArray(blk.size_neg) && blk.size_neg.length >= 3 ? blk.size_neg : [0, 0, 0];
      const sp = Array.isArray(blk.size_pos) && blk.size_pos.length >= 3 ? blk.size_pos : [0, 0, 0];
      localCenter = [
        (Number(sp[0]) - Number(sn[0])) * 0.5,
        (Number(sp[1]) - Number(sn[1])) * 0.5,
        (Number(sp[2]) - Number(sn[2])) * 0.5,
      ];
      extents =
        Array.isArray(blk.extents) && blk.extents.length >= 3
          ? [
              Math.max(1, Number(blk.extents[0]) || 1),
              Math.max(1, Number(blk.extents[1]) || 1),
              Math.max(1, Number(blk.extents[2]) || 1),
            ]
          : [
              Math.max(1, Math.abs(Number(sn[0]) || 0) + Math.abs(Number(sp[0]) || 0) + 1),
              Math.max(1, Math.abs(Number(sn[1]) || 0) + Math.abs(Number(sp[1]) || 0) + 1),
              Math.max(1, Math.abs(Number(sn[2]) || 0) + Math.abs(Number(sp[2]) || 0) + 1),
            ];
      rotIdx =
        Number.isInteger(cfg.rotationIndex) &&
        cfg.rotationIndex >= 0 &&
        cfg.rotationIndex < 24
          ? cfg.rotationIndex
          : 0;
    }

    const primaryFillHex = cfg.tool === "box_delete" ? 0xf43f5e : 0x22d3ee;
    const primaryEdgeHex = cfg.tool === "box_delete" ? 0xfda4af : 0x38bdf8;
    if (this.editGhostPrimaryMat) {
      this.editGhostPrimaryMat.color.setHex(primaryFillHex);
    }
    if (this.editGhostPrimaryEdgeMat) {
      this.editGhostPrimaryEdgeMat.color.setHex(primaryEdgeHex);
    }

    const rotOffset = matApply(BLR_MATRICES[rotIdx], localCenter);
    const centerLocal = [
      targetVoxel[0] + rotOffset[0],
      targetVoxel[1] + rotOffset[1],
      targetVoxel[2] + rotOffset[2],
    ];
    const primaryPose = this._constructLocalToThree(
      centerLocal,
      BLR_QUATERNIONS[rotIdx],
      xf
    );
    this.editGhostPrimary.position.copy(primaryPose.position);
    this.editGhostPrimary.quaternion.copy(primaryPose.quaternion);
    this.editGhostPrimary.scale.set(
      extents[0] * 1.004,
      extents[1] * 1.004,
      extents[2] * 1.004
    );
    this.editGhostPrimary.visible = true;

    // Mirrored ghost preview when mirror symmetry is enabled (matches editor.py compute_mirrored_placement)
    const mirror = cfg.mirror;
    if (mirror && mirror.enabled && Number.isFinite(Number(mirror.plane))) {
      const axis =
        mirror.axis === "y" || mirror.axis === "z" ? mirror.axis : "x";
      const axIdx = axis === "y" ? 1 : axis === "z" ? 2 : 0;
      const plane = Math.round(Number(mirror.plane) * 2) * 0.5;
      const mirroredBlr = isBoxTool ? 0 : mirrorBlr(rotIdx, axis, "x");
      const mirroredCenterRaw = [centerLocal[0], centerLocal[1], centerLocal[2]];
      mirroredCenterRaw[axIdx] = 2 * plane - centerLocal[axIdx];

      // Snap mirrored anchor to exact integer grid just like backend editor.py
      const mRotOff = matApply(BLR_MATRICES[mirroredBlr], localCenter);
      const mAnchor = [
        Math.floor(mirroredCenterRaw[0] - mRotOff[0] + 0.5),
        Math.floor(mirroredCenterRaw[1] - mRotOff[1] + 0.5),
        Math.floor(mirroredCenterRaw[2] - mRotOff[2] + 0.5),
      ];
      const mirroredCenter = [
        mAnchor[0] + mRotOff[0],
        mAnchor[1] + mRotOff[1],
        mAnchor[2] + mRotOff[2],
      ];

      // Compute primary & mirrored rotated voxel AABBs to hide self-overlapping mirrors
      const sn = !isBoxTool && Array.isArray(cfg.selectedBlock?.size_neg)
        ? cfg.selectedBlock.size_neg
        : [0, 0, 0];
      const sp = !isBoxTool && Array.isArray(cfg.selectedBlock?.size_pos)
        ? cfg.selectedBlock.size_pos
        : [0, 0, 0];
      const pBounds = this._rotatedOffsetBounds(sn, sp, rotIdx);
      const mBounds = this._rotatedOffsetBounds(sn, sp, mirroredBlr);
      const overlapsPrimary =
        targetVoxel[0] + pBounds.min[0] <= mAnchor[0] + mBounds.max[0] &&
        targetVoxel[0] + pBounds.max[0] >= mAnchor[0] + mBounds.min[0] &&
        targetVoxel[1] + pBounds.min[1] <= mAnchor[1] + mBounds.max[1] &&
        targetVoxel[1] + pBounds.max[1] >= mAnchor[1] + mBounds.min[1] &&
        targetVoxel[2] + pBounds.min[2] <= mAnchor[2] + mBounds.max[2] &&
        targetVoxel[2] + pBounds.max[2] >= mAnchor[2] + mBounds.min[2];

      if (!overlapsPrimary) {
        const mirrorPose = this._constructLocalToThree(
          mirroredCenter,
          BLR_QUATERNIONS[mirroredBlr],
          xf
        );
        this.editGhostMirror.position.copy(mirrorPose.position);
        this.editGhostMirror.quaternion.copy(mirrorPose.quaternion);
        this.editGhostMirror.scale.set(
          extents[0] * 1.004,
          extents[1] * 1.004,
          extents[2] * 1.004
        );
        this.editGhostMirror.visible = true;
      } else {
        this.editGhostMirror.visible = false;
      }
    } else {
      this.editGhostMirror.visible = false;
    }

    // Live 2-corner box drag preview between Corner A and hovered voxel (skip if unchanged)
    if (isBoxTool && Array.isArray(cfg.boxCornerA) && !cfg.boxCornerB) {
      const previewKey = `${cfg.boxCornerA[0]},${cfg.boxCornerA[1]},${cfg.boxCornerA[2]}|${targetVoxel[0]},${targetVoxel[1]},${targetVoxel[2]}`;
      const sameHover =
        prevHover &&
        prevHover[0] === targetVoxel[0] &&
        prevHover[1] === targetVoxel[1] &&
        prevHover[2] === targetVoxel[2];
      if (!sameHover || !this.boxSelectionGroup || this._lastBoxPreviewKey !== previewKey) {
        this._lastBoxPreviewKey = previewKey;
        this.setBoxSelectionGizmo(cfg.boxCornerA, targetVoxel, xf);
      }
    }
    this.requestRender();
  }

  _rotatedOffsetBounds(sizeNeg, sizePos, blrIdx) {
    const rm = BLR_MATRICES[blrIdx >= 0 && blrIdx < 24 ? blrIdx : 0];
    const snx = -(Number(sizeNeg?.[0]) || 0);
    const sny = -(Number(sizeNeg?.[1]) || 0);
    const snz = -(Number(sizeNeg?.[2]) || 0);
    const spx = Number(sizePos?.[0]) || 0;
    const spy = Number(sizePos?.[1]) || 0;
    const spz = Number(sizePos?.[2]) || 0;
    return {
      min: [
        Math.min(rm[0][0] * snx, rm[0][0] * spx) + Math.min(rm[0][1] * sny, rm[0][1] * spy) + Math.min(rm[0][2] * snz, rm[0][2] * spz),
        Math.min(rm[1][0] * snx, rm[1][0] * spx) + Math.min(rm[1][1] * sny, rm[1][1] * spy) + Math.min(rm[1][2] * snz, rm[1][2] * spz),
        Math.min(rm[2][0] * snx, rm[2][0] * spx) + Math.min(rm[2][1] * sny, rm[2][1] * spy) + Math.min(rm[2][2] * snz, rm[2][2] * spz),
      ],
      max: [
        Math.max(rm[0][0] * snx, rm[0][0] * spx) + Math.max(rm[0][1] * sny, rm[0][1] * spy) + Math.max(rm[0][2] * snz, rm[0][2] * spz),
        Math.max(rm[1][0] * snx, rm[1][0] * spx) + Math.max(rm[1][1] * sny, rm[1][1] * spy) + Math.max(rm[1][2] * snz, rm[1][2] * spz),
        Math.max(rm[2][0] * snx, rm[2][0] * spx) + Math.max(rm[2][1] * sny, rm[2][1] * spy) + Math.max(rm[2][2] * snz, rm[2][2] * spz),
      ],
    };
  }

  setMirrorPlaneGizmo(mirror, constructTransform = null) {
    this._disposeMirrorPlaneGizmo();
    if (
      !this.editConfig.active ||
      !mirror?.enabled ||
      !Number.isFinite(Number(mirror.plane))
    ) {
      return;
    }

    const xf =
      constructTransform ||
      this._getConstructTransform(this.editConfig.activeConstructIndex);
    const axis =
      mirror.axis === "y" || mirror.axis === "z" ? mirror.axis : "x";
    const plane = Number(mirror.plane);

    const bMin = this.boundsMin || [-10, -10, -10];
    const bMax = this.boundsMax || [10, 10, 10];
    const span = Math.max(
      24,
      Math.min(
        180,
        Math.max(bMax[0] - bMin[0], bMax[1] - bMin[1], bMax[2] - bMin[2]) * 1.35
      )
    );
    const roundedSpan = Math.ceil(span / 2) * 2;
    const divisions = Math.min(48, Math.max(12, Math.round(roundedSpan / 2)));

    // Center the gizmo near the craft midpoint projected onto the construct-local mirror plane
    const worldMidThree = ftdToThreeCenter(
      (bMin[0] + bMax[0]) * 0.5,
      (bMin[1] + bMax[1]) * 0.5,
      (bMin[2] + bMax[2]) * 0.5
    );
    const midLocal = this._threePointToConstructLocal(worldMidThree, xf);
    const centerLocal = [
      axis === "x" ? plane : Math.round(midLocal[0]),
      axis === "y" ? plane : Math.round(midLocal[1]),
      axis === "z" ? plane : Math.round(midLocal[2]),
    ];

    const inner = new THREE.Group();
    const planeGeo = new THREE.PlaneGeometry(roundedSpan, roundedSpan);
    const planeMat = new THREE.MeshBasicMaterial({
      color: 0x22d3ee,
      transparent: true,
      opacity: 0.11,
      side: THREE.DoubleSide,
      depthWrite: false,
    });
    const quad = new THREE.Mesh(planeGeo, planeMat);
    quad.renderOrder = 10;
    inner.add(quad);

    // Subtle grid lines lying in the XY plane of `inner`
    const half = roundedSpan * 0.5;
    const step = roundedSpan / divisions;
    const lineVerts = [];
    for (let i = 0; i <= divisions; i += 1) {
      const offset = -half + i * step;
      lineVerts.push(-half, offset, 0, half, offset, 0);
      lineVerts.push(offset, -half, 0, offset, half, 0);
    }
    const gridGeo = new THREE.BufferGeometry();
    gridGeo.setAttribute(
      "position",
      new THREE.Float32BufferAttribute(lineVerts, 3)
    );
    const gridMat = new THREE.LineBasicMaterial({
      color: 0x38bdf8,
      transparent: true,
      opacity: 0.34,
      depthWrite: false,
    });
    const gridLines = new THREE.LineSegments(gridGeo, gridMat);
    gridLines.renderOrder = 11;
    inner.add(gridLines);

    if (axis === "x") {
      inner.rotation.y = Math.PI * 0.5;
    } else if (axis === "y") {
      inner.rotation.x = Math.PI * 0.5;
    }

    const pose = this._constructLocalToThree(centerLocal, [0, 0, 0, 1], xf);
    const root = new THREE.Group();
    root.position.copy(pose.position);
    root.quaternion.copy(pose.quaternion);
    root.add(inner);

    this.mirrorPlaneGroup = root;
    this.scene.add(root);
    this.requestRender();
  }

  setBoxSelectionGizmo(cornerA, cornerB = null, constructTransform = null) {
    this._disposeBoxSelectionGizmo();
    if (
      !this.editConfig.active ||
      !Array.isArray(cornerA) ||
      cornerA.length < 3
    ) {
      return;
    }

    const cB =
      Array.isArray(cornerB) && cornerB.length >= 3 ? cornerB : cornerA;
    const minPos = [
      Math.min(Number(cornerA[0]) || 0, Number(cB[0]) || 0),
      Math.min(Number(cornerA[1]) || 0, Number(cB[1]) || 0),
      Math.min(Number(cornerA[2]) || 0, Number(cB[2]) || 0),
    ];
    const maxPos = [
      Math.max(Number(cornerA[0]) || 0, Number(cB[0]) || 0),
      Math.max(Number(cornerA[1]) || 0, Number(cB[1]) || 0),
      Math.max(Number(cornerA[2]) || 0, Number(cB[2]) || 0),
    ];
    const centerLocal = [
      (minPos[0] + maxPos[0]) * 0.5,
      (minPos[1] + maxPos[1]) * 0.5,
      (minPos[2] + maxPos[2]) * 0.5,
    ];
    const extents = [
      maxPos[0] - minPos[0] + 1,
      maxPos[1] - minPos[1] + 1,
      maxPos[2] - minPos[2] + 1,
    ];

    const xf =
      constructTransform ||
      this._getConstructTransform(this.editConfig.activeConstructIndex);
    const pose = this._constructLocalToThree(centerLocal, [0, 0, 0, 1], xf);

    const isDelete = this.editConfig.tool === "box_delete";
    const fillHex = isDelete ? 0xf43f5e : 0x38bdf8;
    const edgeHex = isDelete ? 0xfda4af : 0x7dd3fc;

    const group = new THREE.Group();
    const boxGeo = new THREE.BoxGeometry(1, 1, 1);
    const fillMat = new THREE.MeshBasicMaterial({
      color: fillHex,
      transparent: true,
      opacity: 0.16,
      depthWrite: false,
    });
    const fillMesh = new THREE.Mesh(boxGeo, fillMat);
    fillMesh.renderOrder = 16;
    group.add(fillMesh);

    const edgesGeo = new THREE.EdgesGeometry(boxGeo);
    const edgeMat = new THREE.LineBasicMaterial({
      color: edgeHex,
      transparent: true,
      opacity: 0.96,
      depthTest: false,
    });
    const edgeLines = new THREE.LineSegments(edgesGeo, edgeMat);
    edgeLines.renderOrder = 17;
    group.add(edgeLines);

    group.position.copy(pose.position);
    group.quaternion.copy(pose.quaternion);
    group.scale.set(extents[0] + 0.04, extents[1] + 0.04, extents[2] + 0.04);

    this.boxSelectionGroup = group;
    this.scene.add(group);
    this.requestRender();
  }

  _syncEditStaticGizmos() {
    if (!this.editConfig.active) {
      this._disposeEditGizmos();
      return;
    }
    const xf = this._getConstructTransform(this.editConfig.activeConstructIndex);
    this.setMirrorPlaneGizmo(this.editConfig.mirror, xf);
    this.setBoxSelectionGizmo(
      this.editConfig.boxCornerA,
      this.editConfig.boxCornerB,
      xf
    );
  }

  setEditConfig(config = {}) {
    const nextActive = Boolean(config?.active);
    if (Array.isArray(config?.constructs)) {
      this._computeConstructTransforms(config.constructs);
    }

    const prevTool = this.editConfig.tool;
    const prevConstruct = this.editConfig.activeConstructIndex;
    const prevBlockGuid = this.editConfig.selectedBlock?.guid || null;
    const prevRotation = this.editConfig.rotationIndex;
    const prevMirror = this.editConfig.mirror;

    this.editConfig = {
      active: nextActive,
      tool: typeof config?.tool === "string" ? config.tool : "place",
      activeConstructIndex: Number.isInteger(config?.activeConstructIndex)
        ? config.activeConstructIndex
        : 0,
      constructs: Array.isArray(config?.constructs)
        ? config.constructs
        : this.editConfig.constructs,
      selectedBlock: config?.selectedBlock ?? null,
      rotationIndex: Number.isInteger(config?.rotationIndex)
        ? config.rotationIndex
        : 0,
      overwrite: Boolean(config?.overwrite),
      mirror: {
        enabled: Boolean(config?.mirror?.enabled),
        axis:
          config?.mirror?.axis === "y" || config?.mirror?.axis === "z"
            ? config.mirror.axis
            : "x",
        plane: Number.isFinite(Number(config?.mirror?.plane))
          ? Number(config.mirror.plane)
          : 0,
      },
      boxCornerA: Array.isArray(config?.boxCornerA) ? config.boxCornerA : null,
      boxCornerB: Array.isArray(config?.boxCornerB) ? config.boxCornerB : null,
    };

    if (!nextActive) {
      this._disposeEditGizmos();
      this.requestRender();
      return;
    }

    const nextBlockGuid = this.editConfig.selectedBlock?.guid || null;
    if (
      prevTool !== this.editConfig.tool ||
      prevConstruct !== this.editConfig.activeConstructIndex ||
      prevBlockGuid !== nextBlockGuid ||
      prevRotation !== this.editConfig.rotationIndex
    ) {
      this.cancelEditStroke();
    } else if (
      this._editStroke &&
      (prevMirror?.enabled !== this.editConfig.mirror.enabled ||
        prevMirror?.axis !== this.editConfig.mirror.axis ||
        prevMirror?.plane !== this.editConfig.mirror.plane)
    ) {
      this._updateEditStrokePreview();
    }

    this._syncEditStaticGizmos();
    if (this._lastHoverVoxel) {
      this._updateEditGhostPreview(this._lastHoverVoxel);
    } else {
      this._hideEditGhostPreview();
    }
    this.requestRender();
  }

  _clearDynamicScene() {
    this._cameraAnim = null;
    if (this._hoverRafId !== null) {
      cancelAnimationFrame(this._hoverRafId);
      this._hoverRafId = null;
    }
    this._pendingHoverEvent = null;
    this.clearRelatedHighlights();
    this.clearArmorRayIndicators();
    this._disposeEditGizmos();
    this._disposeBoxGroup();
    this._boxGroupDirty = false;
    this._disposeMeshGroup();
    this.meshDataByGuid.clear();
    if (this.gridGroup) {
      this.scene.remove(this.gridGroup);
      disposeObject3D(this.gridGroup);
      this.gridGroup = null;
    }
    if (this.comGroup) {
      this.scene.remove(this.comGroup);
      disposeObject3D(this.comGroup);
      this.comGroup = null;
    }
    this.clearSelection(false);
    this.voxelIndex.clear();
    this.instancesData = null;
    this.slotCapacity = 0;
    this.slotAllocCap = 0;
    this.aliveFlags = null;
    this.occludedFlags = null;
    this.visibleFlags = null;
    this.ghostFlags = null;
    this.constructIndices = null;
    this.blockIndices = null;
    this.centers = null;
    this.anchors = null;
    this.hasAnchors = false;
    this.extents = null;
    this.quaternions = null;
    this.paintColors = null;
    this.lodColors = null;
    this.categoryColors = null;
    this.armourColors = null;
    this.diffColors = null;
    this.lintColors = null;
    this.statusArray = null;
    this.meshIndices = null;
    this.meshPalette = [null];
    this.meshGuidToPaletteIdx.clear();
    this.instanceBounds = null;
    this.slotToMeshGroupIdx = null;
    this.slotToMeshLocalIdx = null;
    this.slotToBoxGroupIdx = null;
    this.slotToBoxLocalIdx = null;
    this.visibleCount = 0;
    this.totalCount = 0;
    this.hasDiffStatuses = false;
    this.hasLintSeverities = false;
    this.centerOfMassA = null;
    this.centerOfMassB = null;
    this.constructTransforms.clear();
    this._lastHiddenConstructs = null;
    this._lastStatusFilter = null;
    this._lastSlicePredicate = null;
    this.requestRender();
  }

  updateSceneInPlace(sceneData, options = {}) {
    return this.loadScene(sceneData, { ...options, preserveCamera: true });
  }

  clearScene() {
    this._clearDynamicScene();
  }

  _ensureSlotCapacity(neededCap) {
    if (neededCap <= this.slotAllocCap && this.aliveFlags !== null) {
      if (neededCap > this.slotCapacity) {
        this.slotCapacity = neededCap;
      }
      return;
    }

    const oldCap = this.slotAllocCap;
    const nextCap = Math.max(
      neededCap,
      oldCap > 0 ? Math.ceil(oldCap * 1.25) + 256 : neededCap + 256
    );

    const growUint8 = (prev) => {
      const next = new Uint8Array(nextCap);
      if (prev && oldCap > 0) next.set(prev.subarray(0, oldCap));
      return next;
    };
    const growInt32 = (prev, fillVal = 0) => {
      const next = new Int32Array(nextCap);
      if (fillVal !== 0) next.fill(fillVal);
      if (prev && oldCap > 0) next.set(prev.subarray(0, oldCap));
      return next;
    };
    const growFloat32 = (prev, stride) => {
      const next = new Float32Array(nextCap * stride);
      if (prev && oldCap > 0) next.set(prev.subarray(0, oldCap * stride));
      return next;
    };

    this.aliveFlags = growUint8(this.aliveFlags);
    this.occludedFlags = growUint8(this.occludedFlags);
    this.visibleFlags = growUint8(this.visibleFlags);
    this.ghostFlags = growUint8(this.ghostFlags);
    this.constructIndices = growInt32(this.constructIndices, 0);
    this.blockIndices = growInt32(this.blockIndices, 0);
    this.meshIndices = growInt32(this.meshIndices, 0);
    this.centers = growFloat32(this.centers, 3);
    this.anchors = growFloat32(this.anchors, 3);
    this.extents = growFloat32(this.extents, 3);
    this.quaternions = growFloat32(this.quaternions, 4);
    this.paintColors = growFloat32(this.paintColors, 3);
    this.lodColors = growFloat32(this.lodColors, 3);
    this.categoryColors = growFloat32(this.categoryColors, 3);
    this.armourColors = growFloat32(this.armourColors, 3);
    this.instanceBounds = growFloat32(this.instanceBounds, 6);

    if (this.diffColors) {
      this.diffColors = growFloat32(this.diffColors, 3);
    }
    if (this.lintColors) {
      this.lintColors = growFloat32(this.lintColors, 3);
    }
    if (this.statusArray) {
      const nextStatus = new Int16Array(nextCap);
      if (oldCap > 0) nextStatus.set(this.statusArray.subarray(0, oldCap));
      this.statusArray = nextStatus;
    }

    this.slotToMeshGroupIdx = growInt32(this.slotToMeshGroupIdx, -1);
    this.slotToMeshLocalIdx = growInt32(this.slotToMeshLocalIdx, -1);
    this.slotToBoxGroupIdx = growInt32(this.slotToBoxGroupIdx, -1);
    this.slotToBoxLocalIdx = growInt32(this.slotToBoxLocalIdx, -1);

    this.slotAllocCap = nextCap;
    if (neededCap > this.slotCapacity) {
      this.slotCapacity = neededCap;
    }
  }

  _internMeshGuid(guid) {
    if (typeof guid !== "string" || !guid) return 0;
    let idx = this.meshGuidToPaletteIdx.get(guid);
    if (idx !== undefined) return idx;
    idx = this.meshPalette.length;
    this.meshPalette.push(guid);
    this.meshGuidToPaletteIdx.set(guid, idx);
    return idx;
  }

  /**
   * Exports a compact instances snapshot from the current live SoA arrays.
   * Used when leaving Edit mode after delta edits so switching back preserves all changes.
   */
  exportInstancesSnapshot() {
    const alive = this.aliveFlags;
    const slotCap = this.slotCapacity;
    if (!alive || slotCap === 0) {
      return {
        count: 0,
        slot_capacity: 0,
        instance_indices: [],
        construct_indices: [],
        block_indices: [],
        centers: [],
        anchors: [],
        extents: [],
        quaternions: [],
        paint_colors: [],
        lod_colors: [],
        category_colors: [],
        armour_colors: [],
        mesh_palette: [null],
        mesh_indices: [],
        occluded_flags: [],
      };
    }

    let liveCount = 0;
    for (let s = 0; s < slotCap; s += 1) {
      if (alive[s] === 1) liveCount += 1;
    }

    const instanceIndices = new Int32Array(liveCount);
    const constructIndices = new Int32Array(liveCount);
    const blockIndices = new Int32Array(liveCount);
    const centers = new Float32Array(liveCount * 3);
    const anchors = new Float32Array(liveCount * 3);
    const extents = new Float32Array(liveCount * 3);
    const quaternions = new Float32Array(liveCount * 4);
    const paintColors = new Float32Array(liveCount * 3);
    const lodColors = new Float32Array(liveCount * 3);
    const categoryColors = new Float32Array(liveCount * 3);
    const armourColors = new Float32Array(liveCount * 3);
    const meshIndices = new Int32Array(liveCount);
    const occludedFlags = new Uint8Array(liveCount);

    let w = 0;
    for (let s = 0; s < slotCap; s += 1) {
      if (alive[s] !== 1) continue;
      instanceIndices[w] = s;
      constructIndices[w] = this.constructIndices[s];
      blockIndices[w] = this.blockIndices[s];
      meshIndices[w] = this.meshIndices[s];
      occludedFlags[w] = this.occludedFlags[s];

      const s3 = s * 3;
      const w3 = w * 3;
      centers[w3] = this.centers[s3];
      centers[w3 + 1] = this.centers[s3 + 1];
      centers[w3 + 2] = this.centers[s3 + 2];

      anchors[w3] = this.anchors[s3];
      anchors[w3 + 1] = this.anchors[s3 + 1];
      anchors[w3 + 2] = this.anchors[s3 + 2];

      extents[w3] = this.extents[s3];
      extents[w3 + 1] = this.extents[s3 + 1];
      extents[w3 + 2] = this.extents[s3 + 2];

      paintColors[w3] = this.paintColors[s3];
      paintColors[w3 + 1] = this.paintColors[s3 + 1];
      paintColors[w3 + 2] = this.paintColors[s3 + 2];

      lodColors[w3] = this.lodColors[s3];
      lodColors[w3 + 1] = this.lodColors[s3 + 1];
      lodColors[w3 + 2] = this.lodColors[s3 + 2];

      categoryColors[w3] = this.categoryColors[s3];
      categoryColors[w3 + 1] = this.categoryColors[s3 + 1];
      categoryColors[w3 + 2] = this.categoryColors[s3 + 2];

      armourColors[w3] = this.armourColors[s3];
      armourColors[w3 + 1] = this.armourColors[s3 + 1];
      armourColors[w3 + 2] = this.armourColors[s3 + 2];

      const s4 = s * 4;
      const w4 = w * 4;
      quaternions[w4] = this.quaternions[s4];
      quaternions[w4 + 1] = this.quaternions[s4 + 1];
      quaternions[w4 + 2] = this.quaternions[s4 + 2];
      quaternions[w4 + 3] = this.quaternions[s4 + 3];

      w += 1;
    }

    return {
      count: liveCount,
      slot_capacity: slotCap,
      instance_indices: instanceIndices,
      construct_indices: constructIndices,
      block_indices: blockIndices,
      centers,
      anchors,
      extents,
      quaternions,
      paint_colors: paintColors,
      lod_colors: lodColors,
      category_colors: categoryColors,
      armour_colors: armourColors,
      mesh_palette: this.meshPalette.slice(),
      mesh_indices: meshIndices,
      occluded_flags: occludedFlags,
    };
  }

  _isShowingMeshGroup() {
    return Boolean(
      this.renderMode === "mesh" &&
        this.meshGroup &&
        this.meshGroup.children.length > 0
    );
  }

  _syncRenderModeVisibility() {
    const showMeshes = this._isShowingMeshGroup();
    if (this.boxGroup) {
      this.boxGroup.visible = !showMeshes;
    }
    if (this.meshGroup) {
      this.meshGroup.visible = showMeshes;
    }
  }

  ensureBoxFallback() {
    if (!this.boxGroup && this.totalCount > 0) {
      this._buildBoxGroup();
    }
    this._syncRenderModeVisibility();
    this.requestRender();
  }

  _composeSlotMatrix(slotId, isBox, outArray, offset) {
    const i3 = slotId * 3;
    const i4 = slotId * 4;
    if (isBox || !this.hasAnchors) {
      ftdToThreeCenter(
        this.centers[i3],
        this.centers[i3 + 1],
        this.centers[i3 + 2],
        TMP_POS
      );
      TMP_SCALE.set(
        this.extents[i3] * BLOCK_INSET_SCALE,
        this.extents[i3 + 1] * BLOCK_INSET_SCALE,
        this.extents[i3 + 2] * BLOCK_INSET_SCALE
      );
    } else {
      ftdToThreeCenter(
        this.anchors[i3],
        this.anchors[i3 + 1],
        this.anchors[i3 + 2],
        TMP_POS
      );
      TMP_SCALE.copy(UNIT_SCALE);
    }
    ftdToThreeQuaternion(
      this.quaternions[i4],
      this.quaternions[i4 + 1],
      this.quaternions[i4 + 2],
      this.quaternions[i4 + 3],
      TMP_QUAT
    );
    TMP_MAT4.compose(TMP_POS, TMP_QUAT, TMP_SCALE);
    outArray.set(TMP_MAT4.elements, offset);
  }

  _writeSlotColor(slotId, colorArray, outArray, offset) {
    if (!colorArray) {
      outArray[offset] = 1;
      outArray[offset + 1] = 1;
      outArray[offset + 2] = 1;
      return;
    }
    const i3 = slotId * 3;
    outArray[offset] = srgbToLinearFast(colorArray[i3]);
    outArray[offset + 1] = srgbToLinearFast(colorArray[i3 + 1]);
    outArray[offset + 2] = srgbToLinearFast(colorArray[i3 + 2]);
  }

  _createCompactedGroup(geometry, material, capacity, meshGuid, isGhost, isBox) {
    const cap = Math.max(1, capacity);
    const mesh = new THREE.InstancedMesh(geometry, material, cap);
    mesh.frustumCulled = false;
    mesh.count = 0;
    mesh.instanceColor = new THREE.InstancedBufferAttribute(
      new Float32Array(cap * 3),
      3
    );
    mesh.userData.meshGuid = meshGuid;
    mesh.userData.isGhost = isGhost;

    const localToSlot = new Int32Array(cap);
    localToSlot.fill(-1);

    const group = {
      mesh,
      capacity: cap,
      groupTotal: 0,
      activeCount: 0,
      localToSlot,
      meshGuid,
      isGhost,
      isBox,
      _isFresh: true,
      _matrixFullPending: true,
      _colorFullPending: true,
    };
    mesh.instanceMatrix.onUploadCallback = () => {
      group._matrixFullPending = false;
    };
    mesh.instanceColor.onUploadCallback = () => {
      group._colorFullPending = false;
    };
    return group;
  }

  _growGroupCapacity(group, parentGroup, minCapacity) {
    const nextCap = Math.max(
      minCapacity,
      group.capacity + Math.max(256, Math.ceil(group.capacity * 0.5))
    );
    const oldMesh = group.mesh;
    const newMesh = new THREE.InstancedMesh(
      oldMesh.geometry,
      oldMesh.material,
      nextCap
    );
    newMesh.frustumCulled = false;
    newMesh.count = group.activeCount;
    newMesh.instanceColor = new THREE.InstancedBufferAttribute(
      new Float32Array(nextCap * 3),
      3
    );
    newMesh.userData.meshGuid = group.meshGuid;
    newMesh.userData.isGhost = group.isGhost;

    const copyCount = group.groupTotal;
    if (copyCount > 0) {
      newMesh.instanceMatrix.array.set(
        oldMesh.instanceMatrix.array.subarray(0, copyCount * 16),
        0
      );
      newMesh.instanceColor.array.set(
        oldMesh.instanceColor.array.subarray(0, copyCount * 3),
        0
      );
    }
    newMesh.instanceMatrix.onUploadCallback = () => {
      group._matrixFullPending = false;
    };
    newMesh.instanceColor.onUploadCallback = () => {
      group._colorFullPending = false;
    };
    newMesh.instanceMatrix.needsUpdate = true;
    newMesh.instanceColor.needsUpdate = true;

    const nextLocalToSlot = new Int32Array(nextCap);
    nextLocalToSlot.fill(-1);
    if (copyCount > 0) {
      nextLocalToSlot.set(group.localToSlot.subarray(0, copyCount), 0);
    }

    if (parentGroup) {
      parentGroup.remove(oldMesh);
      parentGroup.add(newMesh);
    }
    oldMesh.dispose();

    group.mesh = newMesh;
    group.capacity = nextCap;
    group.localToSlot = nextLocalToSlot;
    group._isFresh = true;
    group._matrixFullPending = true;
    group._colorFullPending = true;

    if (this.boxMesh === oldMesh) this.boxMesh = newMesh;
    if (this.boxGhostMesh === oldMesh) this.boxGhostMesh = newMesh;
  }

  _swapGroupEntries(group, localA, localB, slotToLocal, trackRange) {
    if (localA === localB) return;

    const localToSlot = group.localToSlot;
    const slotA = localToSlot[localA];
    const slotB = localToSlot[localB];

    localToSlot[localA] = slotB;
    localToSlot[localB] = slotA;
    if (slotB >= 0) slotToLocal[slotB] = localA;
    if (slotA >= 0) slotToLocal[slotA] = localB;

    const matArr = group.mesh.instanceMatrix.array;
    const offA16 = localA * 16;
    const offB16 = localB * 16;
    TMP_MAT16.set(matArr.subarray(offA16, offA16 + 16));
    matArr.copyWithin(offA16, offB16, offB16 + 16);
    matArr.set(TMP_MAT16, offB16);

    const colArr = group.mesh.instanceColor.array;
    const offA3 = localA * 3;
    const offB3 = localB * 3;
    const r = colArr[offA3];
    const g = colArr[offA3 + 1];
    const b = colArr[offA3 + 2];
    colArr[offA3] = colArr[offB3];
    colArr[offA3 + 1] = colArr[offB3 + 1];
    colArr[offA3 + 2] = colArr[offB3 + 2];
    colArr[offB3] = r;
    colArr[offB3 + 1] = g;
    colArr[offB3 + 2] = b;

    if (trackRange && !group._isFresh) {
      if (!group._matrixFullPending) {
        group.mesh.instanceMatrix.addUpdateRange(offA16, 16);
        group.mesh.instanceMatrix.addUpdateRange(offB16, 16);
      }
      group.mesh.instanceMatrix.needsUpdate = true;
      if (!group._colorFullPending) {
        group.mesh.instanceColor.addUpdateRange(offA3, 3);
        group.mesh.instanceColor.addUpdateRange(offB3, 3);
      }
      group.mesh.instanceColor.needsUpdate = true;
    }
  }

  _addSlotToGroup(
    group,
    groupIndex,
    parentGroup,
    slotId,
    isVisible,
    slotToGroup,
    slotToLocal,
    colorArray,
    trackRange
  ) {
    if (group.groupTotal >= group.capacity) {
      this._growGroupCapacity(group, parentGroup, group.groupTotal + 1);
    }

    const localIdx = group.groupTotal;
    group.groupTotal += 1;
    group.localToSlot[localIdx] = slotId;
    slotToGroup[slotId] = groupIndex;
    slotToLocal[slotId] = localIdx;

    const matArr = group.mesh.instanceMatrix.array;
    const colArr = group.mesh.instanceColor.array;
    this._composeSlotMatrix(slotId, group.isBox, matArr, localIdx * 16);
    this._writeSlotColor(slotId, colorArray, colArr, localIdx * 3);

    if (trackRange && !group._isFresh) {
      if (!group._matrixFullPending) {
        group.mesh.instanceMatrix.addUpdateRange(localIdx * 16, 16);
      }
      group.mesh.instanceMatrix.needsUpdate = true;
      if (!group._colorFullPending) {
        group.mesh.instanceColor.addUpdateRange(localIdx * 3, 3);
      }
      group.mesh.instanceColor.needsUpdate = true;
    }

    if (isVisible) {
      const targetActive = group.activeCount;
      if (localIdx !== targetActive) {
        this._swapGroupEntries(group, localIdx, targetActive, slotToLocal, trackRange);
      }
      group.activeCount += 1;
      group.mesh.count = group.activeCount;
    }
  }

  _removeSlotFromGroup(group, slotId, slotToGroup, slotToLocal, trackRange) {
    let localIdx = slotToLocal[slotId];
    if (localIdx < 0 || localIdx >= group.groupTotal) {
      slotToGroup[slotId] = -1;
      slotToLocal[slotId] = -1;
      return;
    }

    // If currently visible, swap out to end of active section first
    if (localIdx < group.activeCount) {
      const lastActive = group.activeCount - 1;
      if (localIdx !== lastActive) {
        this._swapGroupEntries(group, localIdx, lastActive, slotToLocal, trackRange);
      }
      group.activeCount -= 1;
      localIdx = lastActive;
    }

    // Swap out to end of groupTotal and pop
    const lastTotal = group.groupTotal - 1;
    if (localIdx !== lastTotal) {
      const movedSlot = group.localToSlot[lastTotal];
      group.localToSlot[localIdx] = movedSlot;
      if (movedSlot >= 0) slotToLocal[movedSlot] = localIdx;

      const matArr = group.mesh.instanceMatrix.array;
      const colArr = group.mesh.instanceColor.array;
      matArr.copyWithin(localIdx * 16, lastTotal * 16, lastTotal * 16 + 16);
      colArr.copyWithin(localIdx * 3, lastTotal * 3, lastTotal * 3 + 3);

      if (trackRange && !group._isFresh) {
        if (!group._matrixFullPending) {
          group.mesh.instanceMatrix.addUpdateRange(localIdx * 16, 16);
        }
        group.mesh.instanceMatrix.needsUpdate = true;
        if (!group._colorFullPending) {
          group.mesh.instanceColor.addUpdateRange(localIdx * 3, 3);
        }
        group.mesh.instanceColor.needsUpdate = true;
      }
    }

    group.localToSlot[lastTotal] = -1;
    group.groupTotal -= 1;
    group.mesh.count = group.activeCount;
    slotToGroup[slotId] = -1;
    slotToLocal[slotId] = -1;
  }

  _setSlotVisibilityInGroup(group, slotId, isVisible, slotToLocal, trackRange) {
    const localIdx = slotToLocal[slotId];
    if (localIdx < 0 || localIdx >= group.groupTotal) return;

    if (isVisible) {
      if (localIdx < group.activeCount) return;
      const target = group.activeCount;
      if (localIdx !== target) {
        this._swapGroupEntries(group, localIdx, target, slotToLocal, trackRange);
      }
      group.activeCount += 1;
      group.mesh.count = group.activeCount;
    } else {
      if (localIdx >= group.activeCount) return;
      const lastActive = group.activeCount - 1;
      if (localIdx !== lastActive) {
        this._swapGroupEntries(group, localIdx, lastActive, slotToLocal, trackRange);
      }
      group.activeCount -= 1;
      group.mesh.count = group.activeCount;
    }
  }

  _updateSlotInGroup(group, slotId, isVisible, slotToLocal, colorArray, trackRange) {
    const localIdx = slotToLocal[slotId];
    if (localIdx < 0 || localIdx >= group.groupTotal) return;

    this._composeSlotMatrix(
      slotId,
      group.isBox,
      group.mesh.instanceMatrix.array,
      localIdx * 16
    );
    this._writeSlotColor(
      slotId,
      colorArray,
      group.mesh.instanceColor.array,
      localIdx * 3
    );

    if (trackRange && !group._isFresh) {
      if (!group._matrixFullPending) {
        group.mesh.instanceMatrix.addUpdateRange(localIdx * 16, 16);
      }
      group.mesh.instanceMatrix.needsUpdate = true;
      if (!group._colorFullPending) {
        group.mesh.instanceColor.addUpdateRange(localIdx * 3, 3);
      }
      group.mesh.instanceColor.needsUpdate = true;
    }

    this._setSlotVisibilityInGroup(group, slotId, isVisible, slotToLocal, trackRange);
  }

  _populateCompactedGroupFromList(
    group,
    groupIndex,
    slotList,
    slotToGroup,
    slotToLocal,
    colorArray
  ) {
    const flags = this.visibleFlags;
    const matArr = group.mesh.instanceMatrix.array;
    const colArr = group.mesh.instanceColor.array;
    const localToSlot = group.localToSlot;
    const total = slotList.length;

    let visWrite = 0;
    let hidWrite = total - 1;

    for (let i = 0; i < total; i += 1) {
      const slotId = slotList[i];
      const localIdx = !flags || flags[slotId] === 1 ? visWrite++ : hidWrite--;
      localToSlot[localIdx] = slotId;
      slotToGroup[slotId] = groupIndex;
      slotToLocal[slotId] = localIdx;
      this._composeSlotMatrix(slotId, group.isBox, matArr, localIdx * 16);
      this._writeSlotColor(slotId, colorArray, colArr, localIdx * 3);
    }

    group.groupTotal = total;
    group.activeCount = visWrite;
    group.mesh.count = visWrite;
    group.mesh.instanceMatrix.clearUpdateRanges();
    group.mesh.instanceColor.clearUpdateRanges();
    group._matrixFullPending = true;
    group._colorFullPending = true;
    group.mesh.instanceMatrix.needsUpdate = true;
    group.mesh.instanceColor.needsUpdate = true;
    group._isFresh = false;
  }

  _getOrCreateBoxGroup(isGhost) {
    if (!this.boxGroup) {
      this.boxGroup = new THREE.Group();
      this.scene.add(this.boxGroup);
    }
    const ghostIdx = isGhost ? 1 : 0;
    let gIdx = this.boxGroupByGhost[ghostIdx];
    if (gIdx !== -1) return { group: this.boxGroups[gIdx], groupIndex: gIdx };

    let material;
    if (isGhost) {
      if (!this.boxGhostMaterial) {
        this.boxGhostMaterial = new THREE.MeshLambertMaterial({
          color: 0xffffff,
          side: THREE.FrontSide,
        });
        this._applyGhostMaterialProps(this.boxGhostMaterial, false);
      }
      material = this.boxGhostMaterial;
    } else {
      material = this.solidBoxMaterial;
    }

    const cap = computeGroupCapacity(0);
    const group = this._createCompactedGroup(
      this._sharedUnitBoxGeo,
      material,
      cap,
      null,
      isGhost,
      true
    );
    gIdx = this.boxGroups.length;
    this.boxGroups.push(group);
    this.boxGroupByGhost[ghostIdx] = gIdx;
    this.boxGroup.add(group.mesh);
    if (isGhost) this.boxGhostMesh = group.mesh;
    else this.boxMesh = group.mesh;
    return { group, groupIndex: gIdx };
  }

  _buildBoxGroup() {
    this._disposeBoxGroup();
    if (!this.aliveFlags || this.slotCapacity === 0 || this.totalCount === 0) {
      this._boxGroupDirty = false;
      this._syncRenderModeVisibility();
      return;
    }

    const alive = this.aliveFlags;
    const ghostFlags = this.ghostFlags;
    const slotCap = this.slotCapacity;
    const solidSlots = [];
    const ghostSlots = [];

    for (let s = 0; s < slotCap; s += 1) {
      if (alive[s] !== 1) continue;
      if (ghostFlags && ghostFlags[s] === 1) {
        ghostSlots.push(s);
      } else {
        solidSlots.push(s);
      }
    }

    const boxGroup = new THREE.Group();
    const colorArray = this._resolveColorArray(this.colorMode);

    if (solidSlots.length > 0) {
      const cap = computeGroupCapacity(solidSlots.length);
      const group = this._createCompactedGroup(
        this._sharedUnitBoxGeo,
        this.solidBoxMaterial,
        cap,
        null,
        false,
        true
      );
      const gIdx = this.boxGroups.length;
      this._populateCompactedGroupFromList(
        group,
        gIdx,
        solidSlots,
        this.slotToBoxGroupIdx,
        this.slotToBoxLocalIdx,
        colorArray
      );
      boxGroup.add(group.mesh);
      this.boxGroups.push(group);
      this.boxGroupByGhost[0] = gIdx;
      this.boxMesh = group.mesh;
    }

    if (ghostSlots.length > 0) {
      const ghostMat = new THREE.MeshLambertMaterial({
        color: 0xffffff,
        side: THREE.FrontSide,
      });
      this._applyGhostMaterialProps(ghostMat, false);
      this.boxGhostMaterial = ghostMat;
      const cap = computeGroupCapacity(ghostSlots.length);
      const group = this._createCompactedGroup(
        this._sharedUnitBoxGeo,
        ghostMat,
        cap,
        null,
        true,
        true
      );
      const gIdx = this.boxGroups.length;
      this._populateCompactedGroupFromList(
        group,
        gIdx,
        ghostSlots,
        this.slotToBoxGroupIdx,
        this.slotToBoxLocalIdx,
        colorArray
      );
      boxGroup.add(group.mesh);
      this.boxGroups.push(group);
      this.boxGroupByGhost[1] = gIdx;
      this.boxGhostMesh = group.mesh;
    }

    this.boxGroup = boxGroup;
    this._boxGroupDirty = false;
    this.scene.add(boxGroup);
    this._syncRenderModeVisibility();
  }

  _getOrCreateMeshGeometry(guid) {
    let geometry = this.meshGeometryByGuid.get(guid);
    if (geometry) return geometry;

    const meshData = this.meshDataByGuid.get(guid);
    if (!meshData || !isValidMeshData(meshData)) return null;

    geometry = new THREE.BufferGeometry();
    geometry.setAttribute(
      "position",
      new THREE.Float32BufferAttribute(meshData.positions, 3)
    );
    if (
      isArrayLike(meshData.normals) &&
      meshData.normals.length === meshData.positions.length
    ) {
      geometry.setAttribute(
        "normal",
        new THREE.Float32BufferAttribute(meshData.normals, 3)
      );
    }
    geometry.setIndex(
      Array.isArray(meshData.indices)
        ? meshData.indices
        : Array.from(meshData.indices)
    );
    if (!geometry.getAttribute("normal")) {
      geometry.computeVertexNormals();
    }
    this.meshGeometryByGuid.set(guid, geometry);
    return geometry;
  }

  _getGhostMeshMaterial(isClosed, isBoxFallback = false) {
    if (isBoxFallback) {
      if (!this.ghostFallbackBoxMaterial) {
        this.ghostFallbackBoxMaterial = new THREE.MeshLambertMaterial({
          color: 0xffffff,
          side: THREE.FrontSide,
        });
        this._applyGhostMaterialProps(this.ghostFallbackBoxMaterial, false);
        this.meshGhostMaterials.push({
          material: this.ghostFallbackBoxMaterial,
          isMeshView: false,
        });
      }
      return this.ghostFallbackBoxMaterial;
    }
    if (isClosed) {
      if (!this.ghostClosedMeshMaterial) {
        this.ghostClosedMeshMaterial = new THREE.MeshLambertMaterial({
          color: 0xffffff,
          side: THREE.FrontSide,
        });
        this._applyGhostMaterialProps(this.ghostClosedMeshMaterial, true);
        this.meshGhostMaterials.push({
          material: this.ghostClosedMeshMaterial,
          isMeshView: true,
        });
      }
      return this.ghostClosedMeshMaterial;
    }
    if (!this.ghostOpenMeshMaterial) {
      this.ghostOpenMeshMaterial = new THREE.MeshLambertMaterial({
        color: 0xffffff,
        side: THREE.DoubleSide,
      });
      this._applyGhostMaterialProps(this.ghostOpenMeshMaterial, true);
      this.meshGhostMaterials.push({
        material: this.ghostOpenMeshMaterial,
        isMeshView: true,
      });
    }
    return this.ghostOpenMeshMaterial;
  }

  _resolveMeshTargetForSlot(slotId) {
    const isGhost = Boolean(this.ghostFlags && this.ghostFlags[slotId] === 1);
    const paletteIdx = this.meshIndices ? this.meshIndices[slotId] : 0;
    const guid =
      paletteIdx > 0 && paletteIdx < this.meshPalette.length
        ? this.meshPalette[paletteIdx]
        : null;
    const meshData = this.hasAnchors && guid ? this.meshDataByGuid.get(guid) : null;

    if (meshData && isValidMeshData(meshData)) {
      return {
        kind: "mesh",
        guid,
        isGhost,
        key: `${isGhost ? "g" : "s"}:${guid}`,
        meshData,
      };
    }
    if (meshData && isIntentionalEmptyMesh(meshData)) {
      return { kind: "empty", guid, isGhost, key: null, meshData };
    }
    return {
      kind: "box",
      guid: null,
      isGhost,
      key: `${isGhost ? "g" : "s"}:__box__`,
      meshData: null,
    };
  }

  _getOrCreateMeshGroup(target) {
    if (!target || target.kind === "empty") return null;
    if (!this.meshGroup) {
      this.meshGroup = new THREE.Group();
      this.scene.add(this.meshGroup);
    }

    let gIdx = this.meshGroupByKey.get(target.key);
    if (gIdx !== undefined) {
      return { group: this.meshGroups[gIdx], groupIndex: gIdx };
    }

    let geometry;
    let material;
    let isBox;
    if (target.kind === "mesh") {
      geometry = this._getOrCreateMeshGeometry(target.guid);
      if (!geometry) return null;
      const isClosed = target.meshData?.is_closed_manifold === true;
      material = target.isGhost
        ? this._getGhostMeshMaterial(isClosed, false)
        : isClosed
          ? this.solidClosedMeshMaterial
          : this.solidOpenMeshMaterial;
      isBox = false;
    } else {
      geometry = this._sharedUnitBoxGeo;
      material = target.isGhost
        ? this._getGhostMeshMaterial(true, true)
        : this.solidBoxMaterial;
      isBox = true;
    }

    const group = this._createCompactedGroup(
      geometry,
      material,
      computeGroupCapacity(0),
      target.guid,
      target.isGhost,
      isBox
    );
    gIdx = this.meshGroups.length;
    this.meshGroups.push(group);
    this.meshGroupByKey.set(target.key, gIdx);
    this.meshGroup.add(group.mesh);
    return { group, groupIndex: gIdx };
  }

  loadScene(sceneData, options = {}) {
    this._clearDynamicScene();

    if (options.renderMode === "mesh" || options.renderMode === "box") {
      this.renderMode = options.renderMode;
    }
    if (options.colorMode) {
      this.colorMode = options.colorMode;
    }
    if (typeof options.ghostHealthy === "boolean") {
      this.ghostUnchanged = options.ghostHealthy;
    }
    if (typeof options.ghostUnchanged === "boolean") {
      this.ghostUnchanged = options.ghostUnchanged;
    }
    if (typeof options.gridVisible === "boolean") {
      this.gridVisible = options.gridVisible;
    }
    if (typeof options.comVisible === "boolean") {
      this.comVisible = options.comVisible;
    }

    const summary = sceneData?.summary || {};
    const instances = sceneData?.instances || { count: 0 };
    const count = instances.count || 0;
    const constructs = Array.isArray(sceneData?.constructs)
      ? sceneData.constructs
      : [];
    this._computeConstructTransforms(constructs);

    this.instancesData = instances;
    this.totalCount = count;

    const diffStatuses =
      isArrayLike(instances.diff_statuses) &&
      instances.diff_statuses.length >= count
        ? instances.diff_statuses
        : null;
    const lintSeverities =
      isArrayLike(instances.lint_severities) &&
      instances.lint_severities.length >= count
        ? instances.lint_severities
        : null;
    this.hasDiffStatuses = Boolean(diffStatuses);
    this.hasLintSeverities = Boolean(!diffStatuses && lintSeverities);
    const rawStatusArray = diffStatuses || lintSeverities;

    this.boundsMin = Array.isArray(summary.bounds_min)
      ? summary.bounds_min.slice(0, 3)
      : [-10, -10, -10];
    this.boundsMax = Array.isArray(summary.bounds_max)
      ? summary.bounds_max.slice(0, 3)
      : [10, 10, 10];
    this.centerOfMass = Array.isArray(summary.center_of_mass)
      ? summary.center_of_mass.slice(0, 3)
      : [0, 0, 0];
    this.centerOfMassA = Array.isArray(summary.center_of_mass_a)
      ? summary.center_of_mass_a.slice(0, 3)
      : null;
    this.centerOfMassB = Array.isArray(summary.center_of_mass_b)
      ? summary.center_of_mass_b.slice(0, 3)
      : null;
    const rawOffset = sceneData?.alignment?.applied_offset;
    this.alignmentOffset =
      Array.isArray(rawOffset) && rawOffset.length >= 3
        ? [
            Number(rawOffset[0]) || 0,
            Number(rawOffset[1]) || 0,
            Number(rawOffset[2]) || 0,
          ]
        : [0, 0, 0];

    // Copy mesh palette
    this.meshPalette = [null];
    this.meshGuidToPaletteIdx.clear();
    let hasMeshPalette = false;
    if (Array.isArray(instances.mesh_palette)) {
      for (let p = 0; p < instances.mesh_palette.length; p += 1) {
        const g = instances.mesh_palette[p];
        if (p === 0) {
          this.meshPalette[0] = typeof g === "string" && g ? g : null;
          if (this.meshPalette[0]) {
            this.meshGuidToPaletteIdx.set(this.meshPalette[0], 0);
            hasMeshPalette = true;
          }
        } else {
          const val = typeof g === "string" && g ? g : null;
          this.meshPalette.push(val);
          if (val) {
            this.meshGuidToPaletteIdx.set(val, p);
            hasMeshPalette = true;
          }
        }
      }
    }

    const instIndices =
      isArrayLike(instances.instance_indices) &&
      instances.instance_indices.length >= count
        ? instances.instance_indices
        : null;

    let maxSlotCap = Number.isInteger(instances.slot_capacity)
      ? Math.max(instances.slot_capacity, count)
      : count;
    if (instIndices) {
      for (let i = 0; i < count; i += 1) {
        const s = instIndices[i];
        if (s + 1 > maxSlotCap) maxSlotCap = s + 1;
      }
    }

    this._ensureSlotCapacity(maxSlotCap);
    this.slotCapacity = maxSlotCap;

    const rawAnchors =
      isArrayLike(instances.anchors) && instances.anchors.length >= count * 3
        ? instances.anchors
        : null;
    this.hasAnchors = Boolean(rawAnchors || count === 0);

    if (instances.diff_colors && instances.diff_colors.length >= count * 3) {
      this.diffColors = new Float32Array(this.slotAllocCap * 3);
    }
    if (instances.lint_colors && instances.lint_colors.length >= count * 3) {
      this.lintColors = new Float32Array(this.slotAllocCap * 3);
    }
    if (rawStatusArray) {
      this.statusArray = new Int16Array(this.slotAllocCap);
    }

    if (count > 0) {
      const {
        construct_indices: rawConstructs,
        block_indices: rawBlocks,
        centers: rawCenters,
        extents: rawExtents,
        quaternions: rawQuats,
        paint_colors: rawPaint,
        lod_colors: rawLod,
        category_colors: rawCat,
        armour_colors: rawArmour,
        diff_colors: rawDiffColors,
        lint_colors: rawLintColors,
        mesh_indices: rawMeshIdx,
        occluded_flags: rawOccluded,
      } = instances;

      const hasOccluded = Boolean(
        isArrayLike(rawOccluded) && rawOccluded.length >= count
      );
      const hasMeshIdx = Boolean(
        isArrayLike(rawMeshIdx) && rawMeshIdx.length >= count
      );

      for (let i = 0; i < count; i += 1) {
        const s = instIndices ? instIndices[i] : i;
        const i3 = i * 3;
        const i4 = i * 4;
        const s3 = s * 3;
        const s4 = s * 4;

        this.aliveFlags[s] = 1;
        this.occludedFlags[s] = hasOccluded && rawOccluded[i] ? 1 : 0;
        this.constructIndices[s] = rawConstructs ? rawConstructs[i] : 0;
        this.blockIndices[s] = rawBlocks ? rawBlocks[i] : i;
        this.meshIndices[s] = hasMeshIdx ? rawMeshIdx[i] : 0;

        if (rawStatusArray) {
          const st = rawStatusArray[i];
          this.statusArray[s] = st;
          this.ghostFlags[s] = st === 0 ? 1 : 0;
        } else {
          this.ghostFlags[s] = 0;
        }

        const cx = rawCenters[i3];
        const cy = rawCenters[i3 + 1];
        const cz = rawCenters[i3 + 2];
        this.centers[s3] = cx;
        this.centers[s3 + 1] = cy;
        this.centers[s3 + 2] = cz;

        if (rawAnchors) {
          this.anchors[s3] = rawAnchors[i3];
          this.anchors[s3 + 1] = rawAnchors[i3 + 1];
          this.anchors[s3 + 2] = rawAnchors[i3 + 2];
        } else {
          this.anchors[s3] = cx;
          this.anchors[s3 + 1] = cy;
          this.anchors[s3 + 2] = cz;
        }

        const ex = rawExtents[i3];
        const ey = rawExtents[i3 + 1];
        const ez = rawExtents[i3 + 2];
        this.extents[s3] = ex;
        this.extents[s3 + 1] = ey;
        this.extents[s3 + 2] = ez;

        const qx = rawQuats[i4];
        const qy = rawQuats[i4 + 1];
        const qz = rawQuats[i4 + 2];
        const qw = rawQuats[i4 + 3];
        this.quaternions[s4] = qx;
        this.quaternions[s4 + 1] = qy;
        this.quaternions[s4 + 2] = qz;
        this.quaternions[s4 + 3] = qw;

        writeOrientedBoundsAt(
          this.instanceBounds,
          s,
          cx,
          cy,
          cz,
          ex,
          ey,
          ez,
          qx,
          qy,
          qz,
          qw
        );

        if (rawPaint) {
          this.paintColors[s3] = rawPaint[i3];
          this.paintColors[s3 + 1] = rawPaint[i3 + 1];
          this.paintColors[s3 + 2] = rawPaint[i3 + 2];
        }
        if (rawLod) {
          this.lodColors[s3] = rawLod[i3];
          this.lodColors[s3 + 1] = rawLod[i3 + 1];
          this.lodColors[s3 + 2] = rawLod[i3 + 2];
        } else if (rawPaint) {
          this.lodColors[s3] = rawPaint[i3];
          this.lodColors[s3 + 1] = rawPaint[i3 + 1];
          this.lodColors[s3 + 2] = rawPaint[i3 + 2];
        }
        if (rawCat) {
          this.categoryColors[s3] = rawCat[i3];
          this.categoryColors[s3 + 1] = rawCat[i3 + 1];
          this.categoryColors[s3 + 2] = rawCat[i3 + 2];
        } else if (rawPaint) {
          this.categoryColors[s3] = rawPaint[i3];
          this.categoryColors[s3 + 1] = rawPaint[i3 + 1];
          this.categoryColors[s3 + 2] = rawPaint[i3 + 2];
        }
        if (rawArmour) {
          this.armourColors[s3] = rawArmour[i3];
          this.armourColors[s3 + 1] = rawArmour[i3 + 1];
          this.armourColors[s3 + 2] = rawArmour[i3 + 2];
        } else if (rawLod || rawPaint) {
          const fallback = rawLod || rawPaint;
          this.armourColors[s3] = fallback[i3];
          this.armourColors[s3 + 1] = fallback[i3 + 1];
          this.armourColors[s3 + 2] = fallback[i3 + 2];
        }
        if (this.diffColors && rawDiffColors) {
          this.diffColors[s3] = rawDiffColors[i3];
          this.diffColors[s3 + 1] = rawDiffColors[i3 + 1];
          this.diffColors[s3 + 2] = rawDiffColors[i3 + 2];
        }
        if (this.lintColors && rawLintColors) {
          this.lintColors[s3] = rawLintColors[i3];
          this.lintColors[s3 + 1] = rawLintColors[i3 + 1];
          this.lintColors[s3 + 2] = rawLintColors[i3 + 2];
        }
      }
    }

    // Build Amanatides-Woo 3D Voxel DDA spatial index directly from live SoA
    this.voxelIndex.buildFromScene(constructs, {
      slotCapacity: this.slotCapacity,
      aliveFlags: this.aliveFlags,
      construct_indices: this.constructIndices,
      centers: this.centers,
      extents: this.extents,
      quaternions: this.quaternions,
    });

    // Apply initial visibility state ONCE (including conservative occlusion + slicer)
    this._lastHiddenConstructs = options.hiddenConstructs || null;
    this._lastStatusFilter = options.statusFilter || null;
    this._lastSlicePredicate = null;
    if (options.sliceState !== undefined) {
      this.activeSliceState = options.sliceState ? { ...options.sliceState } : null;
    }

    this._computeVisibleFlags();

    // Lazy boxGroup: only build immediately in Box View or when scene has no mesh palette
    if (count > 0) {
      if (this.renderMode === "box" || !hasMeshPalette) {
        this._buildBoxGroup();
      } else {
        this._boxGroupDirty = true;
      }
    }

    this._buildReferenceGrid();
    this._buildComMarker();

    if (options.preserveCamera) {
      const { radius } = this._getThreeBounds();
      this.perspCamera.far = Math.max(this.perspCamera.far, radius * 24, 5000);
      this.perspCamera.updateProjectionMatrix();
      this.perspControls.maxDistance = Math.max(
        this.perspControls.maxDistance,
        radius * 16,
        2000
      );
    } else {
      this.savedPerspState = null;
      this.frameScene(this.boundsMin, this.boundsMax);
    }

    if (options.sliceState !== undefined) {
      this.setSliceCameraMode(options.sliceState);
    }

    if (this.editConfig.active) {
      this._syncEditStaticGizmos();
    }

    this.requestRender();
    return { visibleCount: this.visibleCount, totalCount: this.totalCount };
  }

  addMeshGeometries(meshMap) {
    if (!meshMap) return;
    if (meshMap instanceof Map) {
      for (const [guid, data] of meshMap.entries()) {
        if (guid && data) {
          this.meshDataByGuid.set(guid, data);
        }
      }
    } else if (typeof meshMap === "object") {
      for (const [guid, data] of Object.entries(meshMap)) {
        if (guid && data) {
          this.meshDataByGuid.set(guid, data);
        }
      }
    }
  }

  setMeshes(meshMap) {
    this._disposeMeshGroup();
    this.addMeshGeometries(meshMap);

    const alive = this.aliveFlags;
    const slotCap = this.slotCapacity;
    if (!alive || slotCap === 0 || this.totalCount === 0) {
      this._syncRenderModeVisibility();
      this.requestRender();
      return { meshGroupCount: 0, fallbackCount: 0 };
    }

    const solidGroupedByGuid = new Map();
    const ghostGroupedByGuid = new Map();
    const solidFallbackSlots = [];
    const ghostFallbackSlots = [];

    for (let s = 0; s < slotCap; s += 1) {
      if (alive[s] !== 1) continue;
      const target = this._resolveMeshTargetForSlot(s);
      if (target.kind === "mesh") {
        const targetMap = target.isGhost ? ghostGroupedByGuid : solidGroupedByGuid;
        let list = targetMap.get(target.guid);
        if (!list) {
          list = [];
          targetMap.set(target.guid, list);
        }
        list.push(s);
      } else if (target.kind === "empty") {
        // Intentionally empty mesh (e.g. Mimic: Empty): keep invisible in Mesh View.
      } else if (target.isGhost) {
        ghostFallbackSlots.push(s);
      } else {
        solidFallbackSlots.push(s);
      }
    }

    const meshGroup = new THREE.Group();
    const colorArray = this._resolveColorArray(this.colorMode);
    let uniqueMeshGeometries = 0;

    const buildMeshBucket = (groupedMap, isGhost) => {
      for (const [guid, slotList] of groupedMap.entries()) {
        const geometry = this._getOrCreateMeshGeometry(guid);
        if (!geometry) continue;
        const meshData = this.meshDataByGuid.get(guid);
        const isClosed = meshData?.is_closed_manifold === true;
        const material = isGhost
          ? this._getGhostMeshMaterial(isClosed, false)
          : isClosed
            ? this.solidClosedMeshMaterial
            : this.solidOpenMeshMaterial;

        const cap = computeGroupCapacity(slotList.length);
        const group = this._createCompactedGroup(
          geometry,
          material,
          cap,
          guid,
          isGhost,
          false
        );
        const groupIndex = this.meshGroups.length;
        this._populateCompactedGroupFromList(
          group,
          groupIndex,
          slotList,
          this.slotToMeshGroupIdx,
          this.slotToMeshLocalIdx,
          colorArray
        );
        meshGroup.add(group.mesh);
        this.meshGroups.push(group);
        this.meshGroupByKey.set(`${isGhost ? "g" : "s"}:${guid}`, groupIndex);
        uniqueMeshGeometries += 1;
      }
    };

    buildMeshBucket(solidGroupedByGuid, false);
    buildMeshBucket(ghostGroupedByGuid, true);

    const buildFallbackBucket = (slotList, isGhost) => {
      if (slotList.length === 0) return;
      const material = isGhost
        ? this._getGhostMeshMaterial(true, true)
        : this.solidBoxMaterial;
      const cap = computeGroupCapacity(slotList.length);
      const group = this._createCompactedGroup(
        this._sharedUnitBoxGeo,
        material,
        cap,
        null,
        isGhost,
        true
      );
      const groupIndex = this.meshGroups.length;
      this._populateCompactedGroupFromList(
        group,
        groupIndex,
        slotList,
        this.slotToMeshGroupIdx,
        this.slotToMeshLocalIdx,
        colorArray
      );
      meshGroup.add(group.mesh);
      this.meshGroups.push(group);
      this.meshGroupByKey.set(`${isGhost ? "g" : "s"}:__box__`, groupIndex);
    };

    buildFallbackBucket(solidFallbackSlots, false);
    buildFallbackBucket(ghostFallbackSlots, true);

    this.meshGroup = meshGroup;
    this.scene.add(meshGroup);
    this._syncRenderModeVisibility();
    this.requestRender();

    return {
      meshGroupCount: uniqueMeshGeometries,
      fallbackCount: solidFallbackSlots.length + ghostFallbackSlots.length,
    };
  }

  /**
   * Applies an O(k) in-place delta patch from the Tier 4 incremental editor
   * without rebuilding scene arrays, voxel grids, or GPU buffers.
   */
  applyScenePatch(patch, summary = null, constructs = null) {
    if (!patch || typeof patch !== "object") {
      return { visibleCount: this.visibleCount, totalCount: this.totalCount };
    }

    if (Array.isArray(constructs)) {
      this._computeConstructTransforms(constructs);
      this.voxelIndex.setConstructs(constructs);
    }

    // Ensure slot capacity covers slot_capacity and all added/updated slotIds
    let neededCap = Number.isInteger(patch.slot_capacity)
      ? Math.max(patch.slot_capacity, this.slotCapacity)
      : this.slotCapacity;
    const added = patch.added || null;
    const updated = patch.updated || null;
    const addedIds = added?.instance_indices || [];
    const updatedIds = updated?.instance_indices || [];
    for (let k = 0; k < addedIds.length; k += 1) {
      if (addedIds[k] + 1 > neededCap) neededCap = addedIds[k] + 1;
    }
    for (let k = 0; k < updatedIds.length; k += 1) {
      if (updatedIds[k] + 1 > neededCap) neededCap = updatedIds[k] + 1;
    }
    if (neededCap > this.slotAllocCap || this.aliveFlags === null) {
      this._ensureSlotCapacity(neededCap);
    }
    if (neededCap > this.slotCapacity) {
      this.slotCapacity = neededCap;
    }

    // Ensure existing blocks stay rendered when Mesh View is currently displaying box fallback
    if (this.renderMode === "mesh" && !this.meshGroup && this.totalCount > 0) {
      this.setMeshes(null);
    }

    // Keep boxGroup lazy when editing in Mesh View
    const patchMesh = this.renderMode === "mesh" || Boolean(this.meshGroup);
    let patchBox = this.renderMode === "box";
    if (this.renderMode === "mesh" && this.boxGroup) {
      this._disposeBoxGroup();
      this._boxGroupDirty = true;
      patchBox = false;
    } else if (this.renderMode === "box" && this._boxGroupDirty) {
      this._buildBoxGroup();
    }

    const colorArray = this._resolveColorArray(this.colorMode);
    const freshGroups = [];

    const markIfFresh = (group) => {
      if (group && group._isFresh) {
        freshGroups.push(group);
      }
    };

    const removeSlotFromActiveRenderGroups = (slotId) => {
      if (patchMesh && this.slotToMeshGroupIdx) {
        const mGrpIdx = this.slotToMeshGroupIdx[slotId];
        if (mGrpIdx >= 0 && mGrpIdx < this.meshGroups.length) {
          this._removeSlotFromGroup(
            this.meshGroups[mGrpIdx],
            slotId,
            this.slotToMeshGroupIdx,
            this.slotToMeshLocalIdx,
            true
          );
        }
      }
      if (patchBox && this.slotToBoxGroupIdx) {
        const bGrpIdx = this.slotToBoxGroupIdx[slotId];
        if (bGrpIdx >= 0 && bGrpIdx < this.boxGroups.length) {
          this._removeSlotFromGroup(
            this.boxGroups[bGrpIdx],
            slotId,
            this.slotToBoxGroupIdx,
            this.slotToBoxLocalIdx,
            true
          );
        }
      }
    };

    const setSlotVisInActiveRenderGroups = (slotId, isVis) => {
      if (patchMesh && this.slotToMeshGroupIdx) {
        const mGrpIdx = this.slotToMeshGroupIdx[slotId];
        if (mGrpIdx >= 0 && mGrpIdx < this.meshGroups.length) {
          this._setSlotVisibilityInGroup(
            this.meshGroups[mGrpIdx],
            slotId,
            isVis,
            this.slotToMeshLocalIdx,
            true
          );
        }
      }
      if (patchBox && this.slotToBoxGroupIdx) {
        const bGrpIdx = this.slotToBoxGroupIdx[slotId];
        if (bGrpIdx >= 0 && bGrpIdx < this.boxGroups.length) {
          this._setSlotVisibilityInGroup(
            this.boxGroups[bGrpIdx],
            slotId,
            isVis,
            this.slotToBoxLocalIdx,
            true
          );
        }
      }
    };

    // 1. Removals
    const removedIds = Array.isArray(patch.removed_instance_indices)
      ? patch.removed_instance_indices
      : [];
    for (let k = 0; k < removedIds.length; k += 1) {
      const slotId = removedIds[k];
      if (
        !Number.isInteger(slotId) ||
        slotId < 0 ||
        slotId >= this.slotCapacity ||
        this.aliveFlags[slotId] !== 1
      ) {
        continue;
      }
      if (this.visibleFlags[slotId] === 1) {
        this.visibleCount = Math.max(0, this.visibleCount - 1);
      }
      this.aliveFlags[slotId] = 0;
      this.visibleFlags[slotId] = 0;
      this.occludedFlags[slotId] = 0;
      this.totalCount = Math.max(0, this.totalCount - 1);

      this.voxelIndex.removeInstance(slotId);
      removeSlotFromActiveRenderGroups(slotId);

      if (this.selectedInstanceIndex === slotId) {
        this.clearSelection(false);
      }
    }

    // 2. Additions
    if (added && addedIds.length > 0) {
      const aConstructs = added.construct_indices || [];
      const aBlocks = added.block_indices || [];
      const aCenters = added.centers || [];
      const aAnchors = added.anchors || null;
      const aExtents = added.extents || [];
      const aQuats = added.quaternions || [];
      const aPaint = added.paint_colors || [];
      const aLod = added.lod_colors || aPaint;
      const aCat = added.category_colors || aPaint;
      const aArmour = added.armour_colors || aLod;
      const aMeshGuids = added.mesh_guids || [];
      const aOccluded = added.occluded_flags || [];

      if (aAnchors && aAnchors.length >= addedIds.length * 3) {
        this.hasAnchors = true;
      }

      for (let k = 0; k < addedIds.length; k += 1) {
        const slotId = addedIds[k];
        if (!Number.isInteger(slotId) || slotId < 0) continue;

        if (this.aliveFlags[slotId] === 1) {
          if (this.visibleFlags[slotId] === 1) {
            this.visibleCount = Math.max(0, this.visibleCount - 1);
          }
          this.totalCount = Math.max(0, this.totalCount - 1);
          this.voxelIndex.removeInstance(slotId);
          removeSlotFromActiveRenderGroups(slotId);
        }

        const k3 = k * 3;
        const k4 = k * 4;
        const s3 = slotId * 3;
        const s4 = slotId * 4;

        const cIdx = aConstructs[k] ?? 0;
        const bIdx = aBlocks[k] ?? 0;
        const cx = aCenters[k3];
        const cy = aCenters[k3 + 1];
        const cz = aCenters[k3 + 2];
        const ex = aExtents[k3];
        const ey = aExtents[k3 + 1];
        const ez = aExtents[k3 + 2];
        const qx = aQuats[k4];
        const qy = aQuats[k4 + 1];
        const qz = aQuats[k4 + 2];
        const qw = aQuats[k4 + 3];

        this.aliveFlags[slotId] = 1;
        this.occludedFlags[slotId] = aOccluded[k] ? 1 : 0;
        this.ghostFlags[slotId] = 0;
        this.constructIndices[slotId] = cIdx;
        this.blockIndices[slotId] = bIdx;
        this.meshIndices[slotId] = this._internMeshGuid(aMeshGuids[k] ?? null);

        this.centers[s3] = cx;
        this.centers[s3 + 1] = cy;
        this.centers[s3 + 2] = cz;

        if (aAnchors && aAnchors.length > k3 + 2) {
          this.anchors[s3] = aAnchors[k3];
          this.anchors[s3 + 1] = aAnchors[k3 + 1];
          this.anchors[s3 + 2] = aAnchors[k3 + 2];
        } else {
          this.anchors[s3] = cx;
          this.anchors[s3 + 1] = cy;
          this.anchors[s3 + 2] = cz;
        }

        this.extents[s3] = ex;
        this.extents[s3 + 1] = ey;
        this.extents[s3 + 2] = ez;

        this.quaternions[s4] = qx;
        this.quaternions[s4 + 1] = qy;
        this.quaternions[s4 + 2] = qz;
        this.quaternions[s4 + 3] = qw;

        this.paintColors[s3] = aPaint[k3] ?? 0.5;
        this.paintColors[s3 + 1] = aPaint[k3 + 1] ?? 0.5;
        this.paintColors[s3 + 2] = aPaint[k3 + 2] ?? 0.5;

        this.lodColors[s3] = aLod[k3] ?? this.paintColors[s3];
        this.lodColors[s3 + 1] = aLod[k3 + 1] ?? this.paintColors[s3 + 1];
        this.lodColors[s3 + 2] = aLod[k3 + 2] ?? this.paintColors[s3 + 2];

        this.categoryColors[s3] = aCat[k3] ?? this.paintColors[s3];
        this.categoryColors[s3 + 1] = aCat[k3 + 1] ?? this.paintColors[s3 + 1];
        this.categoryColors[s3 + 2] = aCat[k3 + 2] ?? this.paintColors[s3 + 2];

        this.armourColors[s3] = aArmour[k3] ?? this.lodColors[s3];
        this.armourColors[s3 + 1] = aArmour[k3 + 1] ?? this.lodColors[s3 + 1];
        this.armourColors[s3 + 2] = aArmour[k3 + 2] ?? this.lodColors[s3 + 2];

        writeOrientedBoundsAt(
          this.instanceBounds,
          slotId,
          cx,
          cy,
          cz,
          ex,
          ey,
          ez,
          qx,
          qy,
          qz,
          qw
        );

        this.totalCount += 1;
        this.voxelIndex.addInstance(
          slotId,
          cIdx,
          [cx, cy, cz],
          [ex, ey, ez],
          [qx, qy, qz, qw]
        );

        const vis = this._evaluateSlotVisibility(slotId);
        this.visibleFlags[slotId] = vis;
        if (vis === 1) this.visibleCount += 1;

        if (patchMesh) {
          const target = this._resolveMeshTargetForSlot(slotId);
          const entry = this._getOrCreateMeshGroup(target);
          if (entry) {
            markIfFresh(entry.group);
            this._addSlotToGroup(
              entry.group,
              entry.groupIndex,
              this.meshGroup,
              slotId,
              vis === 1,
              this.slotToMeshGroupIdx,
              this.slotToMeshLocalIdx,
              colorArray,
              true
            );
            markIfFresh(entry.group);
          }
        }
        if (patchBox) {
          const entry = this._getOrCreateBoxGroup(this.ghostFlags[slotId] === 1);
          markIfFresh(entry.group);
          this._addSlotToGroup(
            entry.group,
            entry.groupIndex,
            this.boxGroup,
            slotId,
            vis === 1,
            this.slotToBoxGroupIdx,
            this.slotToBoxLocalIdx,
            colorArray,
            true
          );
          markIfFresh(entry.group);
        }
      }
    }

    // 3. In-place Updates
    if (updated && updatedIds.length > 0) {
      const uConstructs = updated.construct_indices || null;
      const uBlocks = updated.block_indices || null;
      const uCenters = updated.centers || [];
      const uAnchors = updated.anchors || null;
      const uExtents = updated.extents || [];
      const uQuats = updated.quaternions || [];
      const uPaint = updated.paint_colors || [];
      const uLod = updated.lod_colors || uPaint;
      const uCat = updated.category_colors || uPaint;
      const uArmour = updated.armour_colors || uLod;
      const uMeshGuids = updated.mesh_guids || null;
      const uOccluded = updated.occluded_flags || null;

      if (uAnchors && uAnchors.length >= updatedIds.length * 3) {
        this.hasAnchors = true;
      }

      for (let k = 0; k < updatedIds.length; k += 1) {
        const slotId = updatedIds[k];
        if (
          !Number.isInteger(slotId) ||
          slotId < 0 ||
          slotId >= this.slotCapacity ||
          this.aliveFlags[slotId] !== 1
        ) {
          continue;
        }

        if (uConstructs && k < uConstructs.length && Number.isInteger(uConstructs[k])) {
          this.constructIndices[slotId] = uConstructs[k];
        }
        if (uBlocks && k < uBlocks.length && Number.isInteger(uBlocks[k])) {
          this.blockIndices[slotId] = uBlocks[k];
        }

        const k3 = k * 3;
        const k4 = k * 4;
        const s3 = slotId * 3;
        const s4 = slotId * 4;

        const hasCenter = uCenters.length > k3 + 2;
        const hasExt = uExtents.length > k3 + 2;
        const hasQuat = uQuats.length > k4 + 3;
        const cx = hasCenter ? uCenters[k3] : this.centers[s3];
        const cy = hasCenter ? uCenters[k3 + 1] : this.centers[s3 + 1];
        const cz = hasCenter ? uCenters[k3 + 2] : this.centers[s3 + 2];
        const ex = hasExt ? uExtents[k3] : this.extents[s3];
        const ey = hasExt ? uExtents[k3 + 1] : this.extents[s3 + 1];
        const ez = hasExt ? uExtents[k3 + 2] : this.extents[s3 + 2];
        const qx = hasQuat ? uQuats[k4] : this.quaternions[s4];
        const qy = hasQuat ? uQuats[k4 + 1] : this.quaternions[s4 + 1];
        const qz = hasQuat ? uQuats[k4 + 2] : this.quaternions[s4 + 2];
        const qw = hasQuat ? uQuats[k4 + 3] : this.quaternions[s4 + 3];

        this.centers[s3] = cx;
        this.centers[s3 + 1] = cy;
        this.centers[s3 + 2] = cz;

        if (uAnchors && uAnchors.length > k3 + 2) {
          this.anchors[s3] = uAnchors[k3];
          this.anchors[s3 + 1] = uAnchors[k3 + 1];
          this.anchors[s3 + 2] = uAnchors[k3 + 2];
        } else if (hasCenter) {
          this.anchors[s3] = cx;
          this.anchors[s3 + 1] = cy;
          this.anchors[s3 + 2] = cz;
        }

        this.extents[s3] = ex;
        this.extents[s3 + 1] = ey;
        this.extents[s3 + 2] = ez;

        this.quaternions[s4] = qx;
        this.quaternions[s4 + 1] = qy;
        this.quaternions[s4 + 2] = qz;
        this.quaternions[s4 + 3] = qw;

        if (uPaint.length > k3 + 2) {
          this.paintColors[s3] = uPaint[k3];
          this.paintColors[s3 + 1] = uPaint[k3 + 1];
          this.paintColors[s3 + 2] = uPaint[k3 + 2];
        }
        if (uLod.length > k3 + 2) {
          this.lodColors[s3] = uLod[k3];
          this.lodColors[s3 + 1] = uLod[k3 + 1];
          this.lodColors[s3 + 2] = uLod[k3 + 2];
        }
        if (uCat.length > k3 + 2) {
          this.categoryColors[s3] = uCat[k3];
          this.categoryColors[s3 + 1] = uCat[k3 + 1];
          this.categoryColors[s3 + 2] = uCat[k3 + 2];
        }
        if (uArmour.length > k3 + 2) {
          this.armourColors[s3] = uArmour[k3];
          this.armourColors[s3 + 1] = uArmour[k3 + 1];
          this.armourColors[s3 + 2] = uArmour[k3 + 2];
        }
        if (uOccluded && k < uOccluded.length) {
          this.occludedFlags[slotId] = uOccluded[k] ? 1 : 0;
        }
        if (uMeshGuids && k < uMeshGuids.length) {
          this.meshIndices[slotId] = this._internMeshGuid(uMeshGuids[k] ?? null);
        }

        writeOrientedBoundsAt(
          this.instanceBounds,
          slotId,
          cx,
          cy,
          cz,
          ex,
          ey,
          ez,
          qx,
          qy,
          qz,
          qw
        );

        const cIdx = this.constructIndices[slotId];
        this.voxelIndex.updateInstance(
          slotId,
          cIdx,
          [cx, cy, cz],
          [ex, ey, ez],
          [qx, qy, qz, qw]
        );

        const prevVis = this.visibleFlags[slotId];
        const nextVis = this._evaluateSlotVisibility(slotId);
        if (prevVis !== nextVis) {
          this.visibleFlags[slotId] = nextVis;
          this.visibleCount += nextVis === 1 ? 1 : -1;
        }

        if (patchMesh) {
          const target = this._resolveMeshTargetForSlot(slotId);
          const oldGrpIdx = this.slotToMeshGroupIdx[slotId];
          const oldGroup =
            oldGrpIdx >= 0 && oldGrpIdx < this.meshGroups.length
              ? this.meshGroups[oldGrpIdx]
              : null;
          const newGrpIdx =
            target.kind === "empty" ? -1 : this.meshGroupByKey.get(target.key);

          if (oldGroup && newGrpIdx === oldGrpIdx) {
            this._updateSlotInGroup(
              oldGroup,
              slotId,
              nextVis === 1,
              this.slotToMeshLocalIdx,
              colorArray,
              true
            );
          } else {
            if (oldGroup) {
              this._removeSlotFromGroup(
                oldGroup,
                slotId,
                this.slotToMeshGroupIdx,
                this.slotToMeshLocalIdx,
                true
              );
            }
            if (target.kind !== "empty") {
              const entry = this._getOrCreateMeshGroup(target);
              if (entry) {
                markIfFresh(entry.group);
                this._addSlotToGroup(
                  entry.group,
                  entry.groupIndex,
                  this.meshGroup,
                  slotId,
                  nextVis === 1,
                  this.slotToMeshGroupIdx,
                  this.slotToMeshLocalIdx,
                  colorArray,
                  true
                );
                markIfFresh(entry.group);
              }
            }
          }
        }

        if (patchBox) {
          const bGrpIdx = this.slotToBoxGroupIdx[slotId];
          if (bGrpIdx >= 0 && bGrpIdx < this.boxGroups.length) {
            this._updateSlotInGroup(
              this.boxGroups[bGrpIdx],
              slotId,
              nextVis === 1,
              this.slotToBoxLocalIdx,
              colorArray,
              true
            );
          }
        }
      }
    }

    // 4. Incremental Neighbor Occlusion Updates
    const occUpdates = Array.isArray(patch.occlusion_updates)
      ? patch.occlusion_updates
      : [];
    for (let k = 0; k < occUpdates.length; k += 1) {
      const pair = occUpdates[k];
      if (!Array.isArray(pair) || pair.length < 2) continue;
      const slotId = pair[0];
      const occ = pair[1] ? 1 : 0;
      if (
        !Number.isInteger(slotId) ||
        slotId < 0 ||
        slotId >= this.slotCapacity ||
        this.aliveFlags[slotId] !== 1
      ) {
        continue;
      }
      this.occludedFlags[slotId] = occ;
      const prevVis = this.visibleFlags[slotId];
      const nextVis = this._evaluateSlotVisibility(slotId);
      if (prevVis !== nextVis) {
        this.visibleFlags[slotId] = nextVis;
        this.visibleCount += nextVis === 1 ? 1 : -1;
        setSlotVisInActiveRenderGroups(slotId, nextVis === 1);
      }
    }

    // Flush any newly-created or resized groups cleanly
    for (let i = 0; i < freshGroups.length; i += 1) {
      const grp = freshGroups[i];
      if (grp._isFresh) {
        grp.mesh.instanceMatrix.clearUpdateRanges();
        grp.mesh.instanceColor.clearUpdateRanges();
        grp._matrixFullPending = true;
        grp._colorFullPending = true;
        grp.mesh.instanceMatrix.needsUpdate = true;
        grp.mesh.instanceColor.needsUpdate = true;
        grp._isFresh = false;
      }
    }

    if (Number.isInteger(patch.total_count)) {
      this.totalCount = patch.total_count;
    }

    // Update bounds & CoM marker without resetting camera
    if (summary) {
      if (Array.isArray(summary.bounds_min) && summary.bounds_min.length >= 3) {
        this.boundsMin = summary.bounds_min.slice(0, 3);
      }
      if (Array.isArray(summary.bounds_max) && summary.bounds_max.length >= 3) {
        this.boundsMax = summary.bounds_max.slice(0, 3);
      }
      if (
        Array.isArray(summary.center_of_mass) &&
        summary.center_of_mass.length >= 3
      ) {
        this.centerOfMass = summary.center_of_mass.slice(0, 3);
        this._rebuildComMarker();
      }
    }

    // Sync selected highlight if still alive
    if (this.selectedInstanceIndex !== null) {
      const sel = this.selectedInstanceIndex;
      if (sel >= 0 && sel < this.slotCapacity && this.aliveFlags[sel] === 1) {
        this.selectInstance(sel);
      } else {
        this.clearSelection(false);
      }
    }

    this._syncRenderModeVisibility();
    this.requestRender();
    return { visibleCount: this.visibleCount, totalCount: this.totalCount };
  }

  setRenderMode(mode) {
    this.renderMode = mode === "box" ? "box" : "mesh";
    if (
      this.renderMode === "box" &&
      (this._boxGroupDirty || !this.boxGroup) &&
      this.totalCount > 0
    ) {
      this._buildBoxGroup();
    }
    this._syncRenderModeVisibility();
    if (this.aliveFlags && this.totalCount > 0) {
      const colorArray = this._resolveColorArray(this.colorMode);
      if (this._isShowingMeshGroup()) {
        this._applyColorArrayToGroups(this.meshGroups, colorArray);
        this._syncVisibleFlagsToGroups(this.meshGroups, this.slotToMeshLocalIdx);
      } else {
        this._applyColorArrayToGroups(this.boxGroups, colorArray);
        this._syncVisibleFlagsToGroups(this.boxGroups, this.slotToBoxLocalIdx);
      }
    }
    this.requestRender();
  }

  getRenderMode() {
    return this.renderMode;
  }

  _buildReferenceGrid() {
    const group = new THREE.Group();
    const bMin = this.boundsMin;
    const bMax = this.boundsMax;

    const dimX = Math.max(1, bMax[0] - bMin[0]);
    const dimZ = Math.max(1, bMax[2] - bMin[2]);
    const rawSize = Math.max(dimX, dimZ) * 1.45;
    const gridSize = Math.max(40, Math.ceil(rawSize / 10) * 10);
    const divisions = Math.min(100, Math.max(20, Math.round(gridSize / 2)));

    const gridY = bMin[1] - 0.05;
    const midXThree = -Math.round((bMin[0] + bMax[0]) * 0.5);
    const midZThree = Math.round((bMin[2] + bMax[2]) * 0.5);

    const grid = new THREE.GridHelper(gridSize, divisions, 0x3b82f6, 0x243042);
    grid.position.set(midXThree, gridY, midZThree);
    if (Array.isArray(grid.material)) {
      grid.material.forEach((m) => {
        m.transparent = true;
        m.opacity = 0.5;
      });
    } else if (grid.material) {
      grid.material.transparent = true;
      grid.material.opacity = 0.5;
    }
    group.add(grid);

    // Subtle FtD XYZ axis helper at craft origin on the grid plane:
    // +X_ftd (Starboard) = -X_three (red), +Y_ftd (Up) = +Y_three (green), +Z_ftd (Bow) = +Z_three (blue)
    const axisLen = Math.max(4, Math.min(20, gridSize * 0.12));
    const axisPositions = new Float32Array([
      0, 0, 0, -axisLen, 0, 0,
      0, 0, 0, 0, axisLen, 0,
      0, 0, 0, 0, 0, axisLen,
    ]);
    const srgbAxis = [
      new THREE.Color().setRGB(0.94, 0.33, 0.31, THREE.SRGBColorSpace),
      new THREE.Color().setRGB(0.29, 0.87, 0.5, THREE.SRGBColorSpace),
      new THREE.Color().setRGB(0.38, 0.65, 0.98, THREE.SRGBColorSpace),
    ];
    const axisColors = new Float32Array([
      srgbAxis[0].r, srgbAxis[0].g, srgbAxis[0].b, srgbAxis[0].r, srgbAxis[0].g, srgbAxis[0].b,
      srgbAxis[1].r, srgbAxis[1].g, srgbAxis[1].b, srgbAxis[1].r, srgbAxis[1].g, srgbAxis[1].b,
      srgbAxis[2].r, srgbAxis[2].g, srgbAxis[2].b, srgbAxis[2].r, srgbAxis[2].g, srgbAxis[2].b,
    ]);
    const axisGeo = new THREE.BufferGeometry();
    axisGeo.setAttribute("position", new THREE.BufferAttribute(axisPositions, 3));
    axisGeo.setAttribute("color", new THREE.BufferAttribute(axisColors, 3));
    const axisMat = new THREE.LineBasicMaterial({
      vertexColors: true,
      transparent: true,
      opacity: 0.85,
    });
    const axisHelper = new THREE.LineSegments(axisGeo, axisMat);
    axisHelper.position.set(0, gridY + 0.02, 0);
    group.add(axisHelper);

    group.visible = this.gridVisible;
    this.gridGroup = group;
    this.scene.add(group);
  }

  _rebuildComMarker() {
    if (this.comGroup) {
      this.scene.remove(this.comGroup);
      disposeObject3D(this.comGroup);
      this.comGroup = null;
    }
    this._buildComMarker();
  }

  _buildComMarker() {
    const group = new THREE.Group();
    const bMin = this.boundsMin || [-10, -10, -10];
    const bMax = this.boundsMax || [10, 10, 10];
    const diag = Math.hypot(
      bMax[0] - bMin[0],
      bMax[1] - bMin[1],
      bMax[2] - bMin[2]
    );
    const radius = Math.max(0.45, Math.min(2.5, diag * 0.018));
    const arm = radius * 3.2;

    const makeCrosshairMarker = (ftdPos, sphereColor, crossColor, scaleFactor = 1.0) => {
      const marker = new THREE.Group();
      const r = radius * scaleFactor;
      const a = arm * scaleFactor;

      const sphereGeo = new THREE.SphereGeometry(r, 20, 16);
      const sphereMat = new THREE.MeshBasicMaterial({
        color: sphereColor,
        depthTest: false,
        transparent: true,
        opacity: 0.92,
      });
      const sphere = new THREE.Mesh(sphereGeo, sphereMat);
      sphere.renderOrder = 25;
      marker.add(sphere);

      const crossVerts = new Float32Array([
        -a, 0, 0, a, 0, 0,
        0, -a, 0, 0, a, 0,
        0, 0, -a, 0, 0, a,
      ]);
      const crossGeo = new THREE.BufferGeometry();
      crossGeo.setAttribute("position", new THREE.BufferAttribute(crossVerts, 3));
      const crossMat = new THREE.LineBasicMaterial({
        color: crossColor,
        depthTest: false,
        transparent: true,
        opacity: 0.95,
      });
      const cross = new THREE.LineSegments(crossGeo, crossMat);
      cross.renderOrder = 26;
      marker.add(cross);

      ftdToThreeCenter(ftdPos[0], ftdPos[1], ftdPos[2], marker.position);
      return marker;
    };

    if (this.centerOfMassA && this.centerOfMassB) {
      // Diff Mode: align Base CoM into Target B's frame using applied_offset
      const [ox, oy, oz] = this.alignmentOffset || [0, 0, 0];
      const alignedComA = [
        this.centerOfMassA[0] + ox,
        this.centerOfMassA[1] + oy,
        this.centerOfMassA[2] + oz,
      ];
      const markerA = makeCrosshairMarker(alignedComA, 0xf2474d, 0xfca5a5, 0.92);
      const markerB = makeCrosshairMarker(this.centerOfMassB, 0x2ed973, 0x86efac, 0.92);
      group.add(markerA);
      group.add(markerB);

      const posA = ftdToThreeCenter(alignedComA[0], alignedComA[1], alignedComA[2]);
      const posB = ftdToThreeCenter(
        this.centerOfMassB[0],
        this.centerOfMassB[1],
        this.centerOfMassB[2]
      );
      if (posA.distanceTo(posB) > 1e-4) {
        const lineGeo = new THREE.BufferGeometry().setFromPoints([posA, posB]);
        const lineMat = new THREE.LineDashedMaterial({
          color: 0xfab829,
          dashSize: Math.max(0.4, radius * 1.15),
          gapSize: Math.max(0.25, radius * 0.65),
          depthTest: false,
          transparent: true,
          opacity: 0.95,
        });
        const line = new THREE.Line(lineGeo, lineMat);
        line.computeLineDistances();
        line.renderOrder = 24;
        group.add(line);
      }
    } else {
      const com = this.centerOfMass || [0, 0, 0];
      const marker = makeCrosshairMarker(com, 0xf59e0b, 0xfef08a, 1.0);
      group.add(marker);
    }

    group.visible = this.comVisible;

    this.comGroup = group;
    this.scene.add(group);
  }

  setGridVisible(visible) {
    this.gridVisible = Boolean(visible);
    if (this.gridGroup) {
      this.gridGroup.visible = this.gridVisible;
    }
    this.requestRender();
  }

  setComVisible(visible) {
    this.comVisible = Boolean(visible);
    if (this.comGroup) {
      this.comGroup.visible = this.comVisible;
    }
    this.requestRender();
  }

  _resolveColorArray(mode) {
    if (!this.aliveFlags) return null;
    if (mode === "lint") {
      return this.lintColors || this.lodColors || this.paintColors;
    }
    if (mode === "diff") {
      return this.diffColors || this.lodColors || this.paintColors;
    }
    if (mode === "lod") {
      return this.lodColors || this.paintColors;
    }
    if (mode === "category") {
      return this.categoryColors || this.paintColors;
    }
    if (mode === "armour") {
      return this.armourColors || this.lodColors || this.paintColors;
    }
    return this.paintColors;
  }

  _applyColorArrayToGroups(groups, colorArray) {
    if (!groups || groups.length === 0 || !colorArray) return;

    for (let g = 0; g < groups.length; g += 1) {
      const group = groups[g];
      const len = group.groupTotal;
      if (len === 0) continue;
      const localToSlot = group.localToSlot;
      const colArr = group.mesh.instanceColor.array;

      for (let localIdx = 0; localIdx < len; localIdx += 1) {
        const s3 = localToSlot[localIdx] * 3;
        const c3 = localIdx * 3;
        colArr[c3] = srgbToLinearFast(colorArray[s3]);
        colArr[c3 + 1] = srgbToLinearFast(colorArray[s3 + 1]);
        colArr[c3 + 2] = srgbToLinearFast(colorArray[s3 + 2]);
      }
      group.mesh.instanceColor.clearUpdateRanges();
      group._colorFullPending = true;
      group.mesh.instanceColor.needsUpdate = true;
    }
  }

  _applyColorModeToMeshGroups() {
    if (this.meshGroups.length === 0 || !this.aliveFlags) return;
    const colorArray = this._resolveColorArray(this.colorMode);
    this._applyColorArrayToGroups(this.meshGroups, colorArray);
  }

  setColorMode(mode) {
    this.colorMode = mode;
    if (!this.aliveFlags) return;

    const colorArray = this._resolveColorArray(mode);
    if (!colorArray) return;

    if (this.boxGroups.length > 0 && !this._boxGroupDirty) {
      this._applyColorArrayToGroups(this.boxGroups, colorArray);
    }
    if (this.meshGroups.length > 0) {
      this._applyColorArrayToGroups(this.meshGroups, colorArray);
    }
    this.requestRender();
  }

  _evaluateSlotVisibility(slotId) {
    if (!this.aliveFlags || this.aliveFlags[slotId] !== 1) return 0;

    if (
      this._lastHiddenConstructs &&
      this._lastHiddenConstructs.size > 0 &&
      this._lastHiddenConstructs.has(this.constructIndices[slotId])
    ) {
      return 0;
    }

    if (this.statusArray && this._lastStatusFilter) {
      if (this._lastStatusFilter[this.statusArray[slotId]] === false) {
        return 0;
      }
    }

    const slice = this.activeSliceState;
    const sliceEnabled = Boolean(slice && slice.enabled);
    let maxAxis = 0;

    if (sliceEnabled) {
      const axisOffset = (AXIS_INDEX[slice.axis] ?? 1) * 2;
      const bOff = slotId * 6 + axisOffset;
      const minAxis = this.instanceBounds[bOff];
      maxAxis = this.instanceBounds[bOff + 1];
      const upper = slice.value + 0.5 - SLICE_EPS;

      if (slice.mode === "clip") {
        if (minAxis > upper) return 0;
      } else {
        const lower = slice.value - 0.5 + SLICE_EPS;
        if (minAxis > upper || maxAxis < lower) return 0;
      }
    } else if (this._lastSlicePredicate && !this._lastSlicePredicate(slotId)) {
      return 0;
    }

    // Conservative interior occlusion culling + slice cut-face reveal
    if (this.occlusionCullingEnabled && this.occludedFlags[slotId] === 1) {
      const isDiffOrLint = this.hasDiffStatuses || this.hasLintSeverities;
      if (isDiffOrLint && this.ghostFlags[slotId] === 0) {
        return 1; // Never occlude non-ghost changed/flagged blocks
      }
      if (!sliceEnabled) {
        return 0;
      }
      if (slice.mode === "clip") {
        // Reveal blocks reaching the cut plane (clip keeps <= sliceVal)
        return maxAxis >= slice.value - 0.5 ? 1 : 0;
      }
      // In layer or ortho2d mode, every intersecting block is exposed
      return 1;
    }

    return 1;
  }

  _computeVisibleFlags() {
    const alive = this.aliveFlags;
    const flags = this.visibleFlags;
    const slotCap = this.slotCapacity;
    if (!alive || !flags || slotCap === 0) {
      this.visibleCount = 0;
      return 0;
    }

    const constructIndices = this.constructIndices;
    const hidden = this._lastHiddenConstructs;
    const hasHidden = Boolean(hidden && hidden.size > 0);
    const statusArray = this.statusArray;
    const statusFilter = this._lastStatusFilter;
    const useStatusFilter = Boolean(
      statusArray && statusFilter && typeof statusFilter === "object"
    );

    const slice = this.activeSliceState;
    const sliceEnabled = Boolean(slice && slice.enabled);
    const sliceMode = slice?.mode || "clip";
    const sliceVal = sliceEnabled ? Number(slice.value) || 0 : 0;
    const axisOffset = sliceEnabled ? (AXIS_INDEX[slice.axis] ?? 1) * 2 : 2;
    const sliceUpper = sliceVal + 0.5 - SLICE_EPS;
    const sliceLower = sliceVal - 0.5 + SLICE_EPS;
    const cutRevealThreshold = sliceVal - 0.5;
    const fallbackPred = !sliceEnabled ? this._lastSlicePredicate : null;

    const bounds = this.instanceBounds;
    const occFlags = this.occludedFlags;
    const ghostFlags = this.ghostFlags;
    const useOcclusion = Boolean(this.occlusionCullingEnabled && occFlags);
    const isDiffOrLint = this.hasDiffStatuses || this.hasLintSeverities;

    let visibleCount = 0;

    for (let s = 0; s < slotCap; s += 1) {
      if (alive[s] !== 1) {
        flags[s] = 0;
        continue;
      }
      if (hasHidden && hidden.has(constructIndices[s])) {
        flags[s] = 0;
        continue;
      }
      if (useStatusFilter && statusFilter[statusArray[s]] === false) {
        flags[s] = 0;
        continue;
      }

      let maxAxis = 0;
      if (sliceEnabled) {
        const bOff = s * 6 + axisOffset;
        const minAxis = bounds[bOff];
        maxAxis = bounds[bOff + 1];
        if (sliceMode === "clip") {
          if (minAxis > sliceUpper) {
            flags[s] = 0;
            continue;
          }
        } else if (minAxis > sliceUpper || maxAxis < sliceLower) {
          flags[s] = 0;
          continue;
        }
      } else if (fallbackPred && !fallbackPred(s)) {
        flags[s] = 0;
        continue;
      }

      if (useOcclusion && occFlags[s] === 1) {
        if (isDiffOrLint && ghostFlags[s] === 0) {
          // Never hide non-ghost changed/flagged blocks
        } else if (!sliceEnabled) {
          flags[s] = 0;
          continue;
        } else if (sliceMode === "clip" && maxAxis < cutRevealThreshold) {
          flags[s] = 0;
          continue;
        }
      }

      flags[s] = 1;
      visibleCount += 1;
    }

    this.visibleCount = visibleCount;
    return visibleCount;
  }

  _syncVisibleFlagsToGroups(groups, slotToLocal) {
    if (!groups || groups.length === 0 || !this.visibleFlags || !slotToLocal) return;
    const flags = this.visibleFlags;

    for (let g = 0; g < groups.length; g += 1) {
      const group = groups[g];
      const total = group.groupTotal;
      if (total === 0) {
        group.activeCount = 0;
        group.mesh.count = 0;
        continue;
      }

      const localToSlot = group.localToSlot;
      let left = 0;
      let right = total - 1;
      let swapped = false;

      // Fast O(groupTotal) in-place partition: visible -> [0..left-1], hidden -> [left..total-1]
      while (left <= right) {
        if (flags[localToSlot[left]] === 1) {
          left += 1;
        } else if (flags[localToSlot[right]] === 0) {
          right -= 1;
        } else {
          this._swapGroupEntries(group, left, right, slotToLocal, false);
          swapped = true;
          left += 1;
          right -= 1;
        }
      }

      group.activeCount = left;
      group.mesh.count = left;
      if (swapped) {
        group.mesh.instanceMatrix.clearUpdateRanges();
        group.mesh.instanceColor.clearUpdateRanges();
        group._matrixFullPending = true;
        group._colorFullPending = true;
        group.mesh.instanceMatrix.needsUpdate = true;
        group.mesh.instanceColor.needsUpdate = true;
      }
    }
  }

  applyVisibility(hiddenConstructs, slicePredicate = null, statusFilter = null) {
    this._lastHiddenConstructs = hiddenConstructs || null;
    this._lastStatusFilter = statusFilter || null;
    this._lastSlicePredicate =
      typeof slicePredicate === "function" ? slicePredicate : null;

    if (!this.aliveFlags || !this.visibleFlags || this.slotCapacity === 0) {
      this.visibleCount = 0;
      return { visibleCount: 0, totalCount: this.totalCount };
    }

    const visibleCount = this._computeVisibleFlags();

    if (this._isShowingMeshGroup()) {
      this._syncVisibleFlagsToGroups(this.meshGroups, this.slotToMeshLocalIdx);
    } else if (this.boxGroups.length > 0 && !this._boxGroupDirty) {
      this._syncVisibleFlagsToGroups(this.boxGroups, this.slotToBoxLocalIdx);
    }

    if (this.selectedInstanceIndex !== null) {
      const selVisible =
        this.selectedInstanceIndex < this.slotCapacity &&
        this.visibleFlags[this.selectedInstanceIndex] === 1;
      this.selectionHighlight.visible = selVisible;
      if (this.armorRayGroup) {
        this.armorRayGroup.visible = selVisible;
      }
    }
    if (this.relatedHighlightIndices.length > 0) {
      this._rebuildRelatedHighlightGroup();
    }

    this.requestRender();
    return { visibleCount, totalCount: this.totalCount };
  }

  _getThreeBounds() {
    const bMin = this.boundsMin || [-10, -10, -10];
    const bMax = this.boundsMax || [10, 10, 10];
    const min = new THREE.Vector3(-bMax[0], bMin[1], bMin[2]);
    const max = new THREE.Vector3(-bMin[0], bMax[1], bMax[2]);
    const center = new THREE.Vector3().addVectors(min, max).multiplyScalar(0.5);
    const size = new THREE.Vector3().subVectors(max, min);
    const radius = Math.max(2, size.length() * 0.5);
    return { min, max, center, size, radius };
  }

  _createOrthoControls() {
    if (this.orthoControls) {
      this.orthoControls.removeEventListener("change", this._onControlsChange);
      this.orthoControls.dispose();
    }
    const ctrl = new OrbitControls(this.orthoCamera, this.renderer.domElement);
    ctrl.enableRotate = false;
    ctrl.enableDamping = false;
    ctrl.screenSpacePanning = true;
    ctrl.mouseButtons = {
      LEFT: null,
      MIDDLE: THREE.MOUSE.PAN,
      RIGHT: THREE.MOUSE.PAN,
    };
    ctrl.touches = {
      ONE: THREE.TOUCH.PAN,
      TWO: THREE.TOUCH.DOLLY_PAN,
    };
    if ("zoomToCursor" in ctrl) {
      ctrl.zoomToCursor = true;
    }
    ctrl.addEventListener("change", this._onControlsChange);
    this.orthoControls = ctrl;
    this.syncControlScheme();
    return ctrl;
  }

  syncControlScheme() {
    const cm = this.controlsManager;
    const orbitSens = cm ? Number(cm.getSetting("orbitSensitivity")) || 1 : 1;
    const panSens = cm ? Number(cm.getSetting("panSensitivity")) || 1 : 1;
    const zoomSens = cm ? Number(cm.getSetting("zoomSensitivity")) || 1 : 1;

    if (this.perspControls) {
      this.perspControls.rotateSpeed = orbitSens;
      this.perspControls.panSpeed = panSens;
      this.perspControls.zoomSpeed = zoomSens;
      this._applyBaselineOrbitButtons(this.perspControls, false);
    }
    if (this.orthoControls) {
      this.orthoControls.panSpeed = panSens;
      this.orthoControls.zoomSpeed = zoomSens;
      this._applyBaselineOrbitButtons(this.orthoControls, true);
    }
  }

  _applyBaselineOrbitButtons(ctrl, isOrtho) {
    if (!ctrl) return;
    const cm = this.controlsManager;
    if (!cm) {
      ctrl.mouseButtons = isOrtho
        ? { LEFT: THREE.MOUSE.PAN, MIDDLE: THREE.MOUSE.DOLLY, RIGHT: THREE.MOUSE.PAN }
        : { LEFT: THREE.MOUSE.ROTATE, MIDDLE: THREE.MOUSE.DOLLY, RIGHT: THREE.MOUSE.PAN };
      return;
    }
    const buttons = { LEFT: null, MIDDLE: null, RIGHT: null };
    for (let btn = 0; btn <= 2; btn += 1) {
      const key = buttonToOrbitKey(btn);
      const fakeEv = { button: btn, ctrlKey: false, shiftKey: false, altKey: false, metaKey: false };
      const act = cm.matchMouseDrag(fakeEv);
      if (act === "camera.orbit") {
        buttons[key] = isOrtho ? THREE.MOUSE.PAN : THREE.MOUSE.ROTATE;
      } else if (act === "camera.pan") {
        buttons[key] = THREE.MOUSE.PAN;
      }
    }
    ctrl.mouseButtons = buttons;
  }

  _routeOrbitControlsForPointerDown(event) {
    const isOrtho = this.cameraMode === "ortho2d";
    const ctrl = isOrtho ? this.orthoControls : this.perspControls;
    if (!ctrl) return null;
    const key = buttonToOrbitKey(event.button);
    if (!key) return null;

    if (!this.controlsManager) {
      return event.button === 0 ? "camera.orbit" : event.button === 2 ? "camera.pan" : null;
    }

    const dragAction = this.controlsManager.matchMouseDrag(event);
    const hasOrbitFlipMod = Boolean(event.ctrlKey || event.metaKey || event.shiftKey);

    if (dragAction === "camera.orbit") {
      if (isOrtho) {
        // In 2D ortho, orbit drag acts as pan; compensate for OrbitControls flip when Shift/Ctrl/Meta is held
        ctrl.mouseButtons[key] = hasOrbitFlipMod ? THREE.MOUSE.ROTATE : THREE.MOUSE.PAN;
      } else {
        ctrl.mouseButtons[key] = hasOrbitFlipMod ? THREE.MOUSE.PAN : THREE.MOUSE.ROTATE;
      }
    } else if (dragAction === "camera.pan") {
      ctrl.mouseButtons[key] = hasOrbitFlipMod ? THREE.MOUSE.ROTATE : THREE.MOUSE.PAN;
    } else {
      ctrl.mouseButtons[key] = null;
    }
    return dragAction;
  }

  _syncFpsEulerFromCamera() {
    this._fpsEuler.setFromQuaternion(this.perspCamera.quaternion, "YXZ");
    this._fpsEuler.x = Math.max(
      -FPS_PITCH_LIMIT,
      Math.min(FPS_PITCH_LIMIT, this._fpsEuler.x)
    );
    this._fpsEuler.z = 0;
    this.perspCamera.quaternion.setFromEuler(this._fpsEuler);
  }

  getCameraLookMode() {
    return this.cameraLookMode;
  }

  setCameraLookMode(mode) {
    const next = mode === "fps" ? "fps" : "orbit";
    if (this.cameraLookMode === next) return this.cameraLookMode;
    this._cameraAnim = null;
    this._fpsDrag = null;

    if (next === "fps") {
      // Drain any residual OrbitControls damping inertia before disabling it
      const prevDamping = this.perspControls.enableDamping;
      this.perspControls.enableDamping = false;
      this.perspControls.update();
      this.perspControls.enableDamping = prevDamping;

      const dist = this.perspCamera.position.distanceTo(this.perspControls.target);
      if (Number.isFinite(dist) && dist > 1) {
        this._fpsPivotDistance = Math.max(4, Math.min(250, dist));
      }
      this.cameraLookMode = "fps";
      this._syncFpsEulerFromCamera();
      this.perspControls.enabled = false;
    } else {
      this.cameraLookMode = "orbit";
      // Re-anchor OrbitControls target seamlessly along current look direction
      this.perspCamera.getWorldDirection(TMP_FWD).normalize();
      let anchorDist = this._fpsPivotDistance;
      if (this.aliveFlags && this.visibleFlags && this.totalCount > 0) {
        const hit = this.voxelIndex.raycast(this.perspCamera.position, TMP_FWD, {
          visibleFlags: this.visibleFlags,
          ghostFlags: null,
          hiddenConstructs: this._lastHiddenConstructs,
        });
        if (hit && Number.isFinite(hit.distance) && hit.distance >= 2 && hit.distance <= 350) {
          anchorDist = hit.distance;
        } else if (this.boundsMin && this.boundsMax) {
          const { center } = this._getThreeBounds();
          const distToCenter = this.perspCamera.position.distanceTo(center);
          if (Number.isFinite(distToCenter) && distToCenter >= 2) {
            anchorDist = Math.max(4, Math.min(250, distToCenter));
          }
        }
      }
      this.perspControls.target
        .copy(this.perspCamera.position)
        .addScaledVector(TMP_FWD, anchorDist);
      if (this.savedPerspState) {
        this.savedPerspState.target.copy(this.perspControls.target);
      }
      if (this.cameraMode === "perspective") {
        this.perspControls.enabled = true;
        const prevDamping = this.perspControls.enableDamping;
        this.perspControls.enableDamping = false;
        this.perspControls.update();
        this.perspControls.enableDamping = prevDamping;
      }
    }

    this.onCameraLookModeChange(this.cameraLookMode);
    this.requestRender();
    return this.cameraLookMode;
  }

  toggleCameraLookMode() {
    return this.setCameraLookMode(this.cameraLookMode === "fps" ? "orbit" : "fps");
  }

  handleFlyKeyDown(code) {
    if (!code) return false;
    const cm = this.controlsManager;
    if (cm && !cm.isFlyKeyCode(code)) return false;
    this._pressedFlyCodes.add(code);
    if (this._hasActiveFlyMovement()) {
      this._cameraAnim = null;
      this.requestRender();
      return true;
    }
    return false;
  }

  handleFlyKeyUp(code) {
    if (!code) return;
    this._pressedFlyCodes.delete(code);
    if (!this._hasActiveFlyMovement()) {
      this._lastFlyTime = null;
    } else {
      this.requestRender();
    }
  }

  clearFlyKeys() {
    this._pressedFlyCodes.clear();
    this._lastFlyTime = null;
  }

  _hasActiveFlyMovement() {
    const codes = this._pressedFlyCodes;
    if (codes.size === 0) return false;
    const cm = this.controlsManager;
    if (!cm) return false;
    return (
      cm.matchesHoldAction("camera.fly_forward", codes) ||
      cm.matchesHoldAction("camera.fly_backward", codes) ||
      cm.matchesHoldAction("camera.fly_left", codes) ||
      cm.matchesHoldAction("camera.fly_right", codes) ||
      cm.matchesHoldAction("camera.fly_up", codes) ||
      cm.matchesHoldAction("camera.fly_down", codes)
    );
  }

  _stepFlyCamera(now) {
    const cm = this.controlsManager;
    if (!cm || !this._hasActiveFlyMovement()) {
      this._lastFlyTime = null;
      return false;
    }

    const codes = this._pressedFlyCodes;
    const dt =
      this._lastFlyTime !== null
        ? Math.min(0.1, Math.max(0.001, (now - this._lastFlyTime) / 1000))
        : 1 / 60;
    this._lastFlyTime = now;

    const fwdAxis =
      (cm.matchesHoldAction("camera.fly_forward", codes) ? 1 : 0) -
      (cm.matchesHoldAction("camera.fly_backward", codes) ? 1 : 0);
    const rightAxis =
      (cm.matchesHoldAction("camera.fly_right", codes) ? 1 : 0) -
      (cm.matchesHoldAction("camera.fly_left", codes) ? 1 : 0);
    const upAxis =
      (cm.matchesHoldAction("camera.fly_up", codes) ? 1 : 0) -
      (cm.matchesHoldAction("camera.fly_down", codes) ? 1 : 0);

    if (fwdAxis === 0 && rightAxis === 0 && upAxis === 0) {
      this._lastFlyTime = null;
      return false;
    }

    let speed = Number(cm.getSetting("flySpeed")) || 24;
    if (cm.matchesHoldAction("camera.fly_fast", codes)) {
      speed *= Number(cm.getSetting("flyFastMultiplier")) || 3.0;
    } else if (cm.matchesHoldAction("camera.fly_slow", codes)) {
      speed *= Number(cm.getSetting("flySlowMultiplier")) || 0.25;
    }

    TMP_MOVE.set(0, 0, 0);

    if (this.cameraMode === "ortho2d" && this.orthoControls) {
      this.orthoCamera.getWorldDirection(TMP_FWD).normalize();
      TMP_UP.copy(this.orthoCamera.up).normalize();
      TMP_RIGHT.crossVectors(TMP_FWD, TMP_UP).normalize();
      TMP_UP.crossVectors(TMP_RIGHT, TMP_FWD).normalize();
      if (fwdAxis !== 0) TMP_MOVE.addScaledVector(TMP_UP, fwdAxis);
      if (rightAxis !== 0) TMP_MOVE.addScaledVector(TMP_RIGHT, rightAxis);
      if (TMP_MOVE.lengthSq() > 1e-8) {
        const orthoScale = Math.max(
          0.25,
          (this.orthoHalfHeight / Math.max(this.orthoCamera.zoom, 1e-3)) / 30
        );
        TMP_MOVE.normalize().multiplyScalar(speed * orthoScale * dt);
        this.orthoCamera.position.add(TMP_MOVE);
        this.orthoControls.target.add(TMP_MOVE);
        this.orthoControls.update();
        return true;
      }
      this._lastFlyTime = null;
      return false;
    }

    this.perspCamera.getWorldDirection(TMP_FWD).normalize();
    TMP_RIGHT.crossVectors(TMP_FWD, WORLD_UP);
    if (TMP_RIGHT.lengthSq() < 1e-6) {
      TMP_RIGHT.set(1, 0, 0).applyQuaternion(this.perspCamera.quaternion);
    }
    TMP_RIGHT.normalize();

    if (fwdAxis !== 0) TMP_MOVE.addScaledVector(TMP_FWD, fwdAxis);
    if (rightAxis !== 0) TMP_MOVE.addScaledVector(TMP_RIGHT, rightAxis);
    if (upAxis !== 0) TMP_MOVE.addScaledVector(WORLD_UP, upAxis);

    if (TMP_MOVE.lengthSq() > 1e-8) {
      TMP_MOVE.normalize().multiplyScalar(speed * dt);
      this.perspCamera.position.add(TMP_MOVE);
      if (this.cameraLookMode !== "fps") {
        this.perspControls.target.add(TMP_MOVE);
      }
    }
    return true;
  }

  _handleWheel(event) {
    if (this.cameraMode !== "perspective" || this.cameraLookMode !== "fps") {
      return;
    }
    event.preventDefault();
    if (!Number.isFinite(event.deltaY) || event.deltaY === 0) return;
    this._cameraAnim = null;
    const cm = this.controlsManager;
    const zoomSens = cm ? Number(cm.getSetting("zoomSensitivity")) || 1 : 1;
    const flySpeed = cm ? Number(cm.getSetting("flySpeed")) || 24 : 24;
    const deltaSign = Math.sign(event.deltaY);
    if (deltaSign === 0) return;
    const step = -deltaSign * Math.max(1.2, flySpeed * 0.16) * zoomSens;
    this.perspCamera.getWorldDirection(TMP_FWD).normalize();
    this.perspCamera.position.addScaledVector(TMP_FWD, step);
    this.requestRender();
  }

  setSliceState(sliceState) {
    this.setSliceCameraMode(sliceState);
  }

  setSliceCameraMode(sliceState) {
    this.activeSliceState = sliceState ? { ...sliceState } : null;
    const wantOrtho = Boolean(sliceState?.enabled && sliceState?.mode === "ortho2d");
    const axis = sliceState?.axis || "y";

    if (wantOrtho) {
      const enteringOrtho = this.cameraMode !== "ortho2d";
      const axisChanged = this.activeOrthoAxis !== axis;
      this._cameraAnim = null;
      this._fpsDrag = null;
      this.cancelEditStroke();

      if (enteringOrtho) {
        this.savedPerspState = {
          position: this.perspCamera.position.clone(),
          quaternion: this.perspCamera.quaternion.clone(),
          target: this.perspControls.target.clone(),
        };
        this.perspControls.enabled = false;
      }

      this.cameraMode = "ortho2d";
      this.activeCamera = this.orthoCamera;

      if (enteringOrtho || axisChanged || !this.orthoControls) {
        this.activeOrthoAxis = axis;
        this._alignOrthoCamera(axis);
      }
      if (this.orthoControls) {
        this.orthoControls.enabled = true;
        this.controls = this.orthoControls;
      }
      this.requestRender();
    } else if (this.cameraMode !== "perspective") {
      this.cameraMode = "perspective";
      this.activeOrthoAxis = null;
      this.activeCamera = this.perspCamera;
      this._fpsDrag = null;
      this.cancelEditStroke();
      if (this.orthoControls) {
        this.orthoControls.enabled = false;
      }
      this.perspCamera.up.set(0, 1, 0);
      this.perspControls.enabled = this.cameraLookMode !== "fps";
      this.controls = this.perspControls;

      if (this.savedPerspState) {
        this.perspCamera.position.copy(this.savedPerspState.position);
        this.perspControls.target.copy(this.savedPerspState.target);
        if (this.cameraLookMode === "fps") {
          if (this.savedPerspState.quaternion) {
            this.perspCamera.quaternion.copy(this.savedPerspState.quaternion);
          } else {
            this.perspCamera.lookAt(this.perspControls.target);
          }
          this._syncFpsEulerFromCamera();
        } else {
          this.perspControls.update();
        }
      } else if (this.boundsMin && this.boundsMax) {
        this.frameScene(this.boundsMin, this.boundsMax);
      }
      this.requestRender();
    }
  }

  _alignOrthoCamera(axis) {
    const { center, size, radius } = this._getThreeBounds();
    const width = Math.max(this.container.clientWidth || 1, 1);
    const height = Math.max(this.container.clientHeight || 1, 1);
    const aspect = width / height;

    let spanW = size.x;
    let spanH = size.z;
    const dist = Math.max(radius * 3, 120);

    if (axis === "y") {
      // Top-down deck plan: +Z (Bow) UP, +X_ftd (-X_three, Starboard) RIGHT
      this.orthoCamera.up.set(0, 0, 1);
      this.orthoCamera.position.set(center.x, center.y + dist, center.z);
      spanW = size.x;
      spanH = size.z;
    } else if (axis === "x") {
      // Side elevation: +Y UP, +Z (Bow) RIGHT
      this.orthoCamera.up.set(0, 1, 0);
      this.orthoCamera.position.set(center.x - dist, center.y, center.z);
      spanW = size.z;
      spanH = size.y;
    } else {
      // Front/bow cross-section: +Y UP
      this.orthoCamera.up.set(0, 1, 0);
      this.orthoCamera.position.set(center.x, center.y, center.z + dist);
      spanW = size.x;
      spanH = size.y;
    }

    const paddedH = Math.max(spanH, spanW / Math.max(aspect, 0.25), 6) * 0.62;
    this.orthoHalfHeight = paddedH;
    this.orthoCamera.near = -dist * 4;
    this.orthoCamera.far = dist * 4;
    this.orthoCamera.zoom = 1;
    this._updateOrthoFrustum(aspect);

    // Recreate orthoControls after setting orthoCamera.up so its internal _quat matches cleanly.
    const ctrl = this._createOrthoControls();
    ctrl.target.copy(center);
    this.orthoCamera.lookAt(center);
    ctrl.update();
    this.controls = ctrl;
  }

  frameScene(boundsMin, boundsMax) {
    this._cameraAnim = null;
    if (Array.isArray(boundsMin) && Array.isArray(boundsMax)) {
      this.boundsMin = boundsMin.slice(0, 3);
      this.boundsMax = boundsMax.slice(0, 3);
    }

    if (this.cameraMode === "ortho2d") {
      this._alignOrthoCamera(this.activeOrthoAxis || "y");
      this.requestRender();
      return;
    }

    const { center, radius } = this._getThreeBounds();
    const fovRad = THREE.MathUtils.degToRad(this.perspCamera.fov);
    const fitHeightDist = radius / Math.sin(fovRad * 0.5);
    const aspect = Math.max(this.perspCamera.aspect || 1, 0.25);
    const fitWidthDist = fitHeightDist / aspect;
    const distance = Math.max(fitHeightDist, fitWidthDist) * 1.15;

    // 3/4 Bow-Starboard-Above vantage in Three.js space (-X_three = +X_ftd Starboard)
    const dir = new THREE.Vector3(-0.85, 0.55, 0.95).normalize();
    this.perspCamera.up.set(0, 1, 0);
    this.perspCamera.near = Math.max(0.1, radius * 0.005);
    this.perspCamera.far = Math.max(5000, distance * 12);
    this.perspCamera.position.copy(center).addScaledVector(dir, distance);
    this.perspCamera.updateProjectionMatrix();

    this.perspControls.target.copy(center);
    this.perspControls.maxDistance = Math.max(2000, distance * 8);
    if (this.cameraLookMode === "fps") {
      this.perspCamera.lookAt(center);
      this._syncFpsEulerFromCamera();
      this._fpsPivotDistance = Math.max(4, Math.min(250, distance));
    } else {
      this.perspControls.update();
    }
    this.requestRender();
  }

  resetCamera() {
    this.frameScene(this.boundsMin, this.boundsMax);
  }

  focusSelectedBlock() {
    if (
      this.selectedInstanceIndex === null ||
      this.selectedInstanceIndex === undefined ||
      !this.aliveFlags ||
      this.selectedInstanceIndex < 0 ||
      this.selectedInstanceIndex >= this.slotCapacity ||
      this.aliveFlags[this.selectedInstanceIndex] !== 1
    ) {
      return false;
    }
    this.focusOnInstance(this.selectedInstanceIndex);
    return true;
  }

  focusOnInstance(globalIdx) {
    if (
      !this.aliveFlags ||
      globalIdx === null ||
      globalIdx === undefined ||
      globalIdx < 0 ||
      globalIdx >= this.slotCapacity ||
      this.aliveFlags[globalIdx] !== 1
    ) {
      return;
    }

    this.selectInstance(globalIdx);

    const i3 = globalIdx * 3;
    const targetPos = ftdToThreeCenter(
      this.centers[i3],
      this.centers[i3 + 1],
      this.centers[i3 + 2]
    );
    const blockSpan = Math.max(
      Math.abs(this.extents[i3] || 1),
      Math.abs(this.extents[i3 + 1] || 1),
      Math.abs(this.extents[i3 + 2] || 1),
      1
    );

    if (this.cameraMode === "ortho2d" && this.orthoControls) {
      this._cameraAnim = null;
      const viewOffset = new THREE.Vector3().subVectors(
        this.orthoCamera.position,
        this.orthoControls.target
      );
      this.orthoControls.target.copy(targetPos);
      this.orthoCamera.position.copy(targetPos).add(viewOffset);
      if (this.orthoHalfHeight / Math.max(this.orthoCamera.zoom, 1e-3) > 32) {
        this.orthoCamera.zoom = Math.max(
          this.orthoCamera.zoom,
          this.orthoHalfHeight / 20
        );
        this.orthoCamera.updateProjectionMatrix();
      }
      this.orthoCamera.lookAt(targetPos);
      this.orthoControls.update();
      this.requestRender();
      return;
    }

    const fromTarget =
      this.cameraLookMode === "fps"
        ? this.perspCamera.position
            .clone()
            .addScaledVector(
              this.perspCamera.getWorldDirection(TMP_FWD).normalize(),
              Math.max(4, Math.min(80, this._fpsPivotDistance))
            )
        : this.perspControls.target.clone();

    const viewDir =
      this.cameraLookMode === "fps"
        ? new THREE.Vector3().subVectors(this.perspCamera.position, targetPos)
        : new THREE.Vector3().subVectors(
            this.perspCamera.position,
            this.perspControls.target
          );
    if (viewDir.lengthSq() < 1e-4) {
      viewDir.set(-0.85, 0.55, 0.95);
    }
    viewDir.normalize();

    const focusDist = Math.max(10, Math.min(28, blockSpan * 6 + 8));
    const toPos = targetPos.clone().addScaledVector(viewDir, focusDist);
    this.perspCamera.near = Math.min(this.perspCamera.near, 0.1);
    this.perspCamera.updateProjectionMatrix();

    this._cameraAnim = {
      startTime: performance.now(),
      durationMs: CAMERA_FOCUS_DURATION_MS,
      fromPos: this.perspCamera.position.clone(),
      toPos,
      fromTarget,
      toTarget: targetPos.clone(),
    };
    this.requestRender();
  }

  getCameraMode() {
    return this.cameraMode;
  }

  hasMeshGroup() {
    return Boolean(this.meshGroup);
  }

  selectInstance(instanceIndex) {
    if (
      !this.aliveFlags ||
      instanceIndex === null ||
      instanceIndex === undefined ||
      instanceIndex < 0 ||
      instanceIndex >= this.slotCapacity ||
      this.aliveFlags[instanceIndex] !== 1
    ) {
      this.clearSelection(false);
      return;
    }

    this.selectedInstanceIndex = instanceIndex;
    const i3 = instanceIndex * 3;
    const i4 = instanceIndex * 4;

    ftdToThreeCenter(
      this.centers[i3],
      this.centers[i3 + 1],
      this.centers[i3 + 2],
      this.selectionHighlight.position
    );
    ftdToThreeQuaternion(
      this.quaternions[i4],
      this.quaternions[i4 + 1],
      this.quaternions[i4 + 2],
      this.quaternions[i4 + 3],
      this.selectionHighlight.quaternion
    );
    this.selectionHighlight.scale.set(
      this.extents[i3] * 1.005,
      this.extents[i3 + 1] * 1.005,
      this.extents[i3 + 2] * 1.005
    );
    this.selectionHighlight.visible =
      !this.visibleFlags || this.visibleFlags[instanceIndex] === 1;
    this.requestRender();
  }

  clearSelection(notify = false) {
    const wasVisible = Boolean(this.selectionHighlight?.visible);
    this.selectedInstanceIndex = null;
    if (this.selectionHighlight) {
      this.selectionHighlight.visible = false;
    }
    if (wasVisible) {
      this.requestRender();
    }
    if (notify) {
      this.onSelectBlock(null, null, null);
    }
  }

  _handlePointerDown(event) {
    // Move keyboard focus off toolbar buttons so Space/WASD fly never re-clicks buttons
    if (
      document.activeElement &&
      document.activeElement !== this.renderer.domElement &&
      typeof this.renderer.domElement.focus === "function"
    ) {
      this.renderer.domElement.focus({ preventScroll: true });
    }

    this._activePointers.add(event.pointerId);
    if (this._activePointers.size > 1) {
      this._pointerDown = null;
      this._fpsDrag = null;
      this.cancelEditStroke();
      return;
    }

    const cm = this.controlsManager;

    // 1. FPS Mouse-Look drag routing (perspective + fps mode)
    if (
      event.pointerType !== "touch" &&
      this.cameraMode === "perspective" &&
      this.cameraLookMode === "fps"
    ) {
      const dragAction = cm
        ? cm.matchMouseDrag(event)
        : event.button === 2
          ? "camera.orbit"
          : event.button === 1
            ? "camera.pan"
            : null;
      if (dragAction === "camera.orbit" || dragAction === "camera.pan") {
        this._cameraAnim = null;
        this._fpsDrag = {
          pointerId: event.pointerId,
          action: dragAction === "camera.orbit" ? "orbit" : "pan",
          lastX: event.clientX,
          lastY: event.clientY,
        };
      }
    } else if (event.pointerType !== "touch") {
      // 2. Dynamic OrbitControls button/modifier routing before OrbitControls sees pointerdown
      this._routeOrbitControlsForPointerDown(event);
    }

    // 3. Continuous hold-and-drag editing (only when edit.primary is NOT shared with a camera drag)
    const tool = this.editConfig.tool;
    const isStrokeTool =
      tool === "place" || tool === "delete" || tool === "paint";
    if (
      event.pointerType !== "touch" &&
      this.editConfig.active &&
      isStrokeTool &&
      cm &&
      cm.canStartContinuousEditDrag(event)
    ) {
      this._startEditStroke(event.pointerId, tool, event.clientX, event.clientY);
      this._pointerDown = null;
      return;
    }

    // 4. Short-click candidate (supports LMB/RMB/MMB with modifiers for Primary, Quick Delete, Quick Eyedropper)
    const clickAction = cm
      ? cm.matchMouseClick(event, { editMode: this.editConfig.active })
      : event.button === 0
        ? "edit.primary"
        : null;
    if (clickAction) {
      this._pointerDown = {
        pointerId: event.pointerId,
        button: event.button,
        action: clickAction,
        x: event.clientX,
        y: event.clientY,
      };
    } else {
      this._pointerDown = null;
    }
  }

  _handlePointerCancel(event) {
    this._activePointers.delete(event.pointerId);
    if (this._pointerDown?.pointerId === event.pointerId) {
      this._pointerDown = null;
    }
    if (this._fpsDrag?.pointerId === event.pointerId) {
      this._fpsDrag = null;
    }
    if (this._editStroke?.pointerId === event.pointerId) {
      this.cancelEditStroke();
    }
  }

  _handlePointerUp(event) {
    this._activePointers.delete(event.pointerId);

    if (this._fpsDrag?.pointerId === event.pointerId) {
      this._fpsDrag = null;
    }

    if (this._editStroke?.pointerId === event.pointerId) {
      this._finishEditStroke();
      return;
    }

    if (
      !this._pointerDown ||
      this._pointerDown.pointerId !== event.pointerId ||
      this._pointerDown.button !== event.button
    ) {
      return;
    }
    const down = this._pointerDown;
    const dx = event.clientX - down.x;
    const dy = event.clientY - down.y;
    this._pointerDown = null;

    if (Math.hypot(dx, dy) >= CLICK_DRAG_THRESHOLD_PX) {
      return;
    }

    if (down.action === "edit.quick_delete") {
      if (this.editConfig.active) {
        this._handleEditQuickAction("delete", event.clientX, event.clientY);
      }
      return;
    }

    if (down.action === "edit.quick_eyedropper") {
      if (this.editConfig.active) {
        this._handleEditQuickAction("eyedropper", event.clientX, event.clientY);
      }
      return;
    }

    if (this.editConfig.active && this.editConfig.tool !== "select") {
      this._handleEditClickAtClientPoint(event.clientX, event.clientY);
      return;
    }

    this._pickAtClientPoint(event.clientX, event.clientY);
  }

  _handlePointerMove(event) {
    if (
      event.pointerType === "mouse" &&
      event.buttons === 0 &&
      (this._activePointers.size > 0 || this._fpsDrag || this._editStroke)
    ) {
      this._activePointers.clear();
      this._pointerDown = null;
      this._fpsDrag = null;
      if (this._editStroke) {
        this._finishEditStroke();
      }
    }

    if (this._fpsDrag && this._fpsDrag.pointerId === event.pointerId) {
      const dx = event.clientX - this._fpsDrag.lastX;
      const dy = event.clientY - this._fpsDrag.lastY;
      this._fpsDrag.lastX = event.clientX;
      this._fpsDrag.lastY = event.clientY;
      if (dx !== 0 || dy !== 0) {
        this._applyFpsDragDelta(this._fpsDrag.action, dx, dy);
      }
      return;
    }

    if (this._editStroke && this._editStroke.pointerId === event.pointerId) {
      this._extendEditStroke(event.clientX, event.clientY);
      return;
    }

    if (
      !this.editConfig.active ||
      this._activePointers.size > 0 ||
      event.target !== this.renderer.domElement
    ) {
      return;
    }
    this._pendingHoverEvent = { clientX: event.clientX, clientY: event.clientY };
    if (this._hoverRafId === null) {
      this._hoverRafId = requestAnimationFrame(() => {
        this._hoverRafId = null;
        if (this._disposed) return;
        const ev = this._pendingHoverEvent;
        this._pendingHoverEvent = null;
        if (
          !ev ||
          !this.editConfig.active ||
          this._activePointers.size > 0 ||
          this._editStroke
        ) {
          return;
        }
        this._processHoverMove(ev.clientX, ev.clientY);
      });
    }
  }

  _applyFpsDragDelta(action, dx, dy) {
    if (!Number.isFinite(dx) || !Number.isFinite(dy)) return;
    const cm = this.controlsManager;
    if (action === "orbit") {
      const sens =
        (cm ? Number(cm.getSetting("fpsLookSensitivity")) || 1 : 1) * 0.0032;
      const invertY = cm ? Boolean(cm.getSetting("invertFpsY")) : false;
      this._fpsEuler.y -= dx * sens;
      this._fpsEuler.x -= dy * sens * (invertY ? -1 : 1);
      this._fpsEuler.x = Math.max(
        -FPS_PITCH_LIMIT,
        Math.min(FPS_PITCH_LIMIT, this._fpsEuler.x)
      );
      this._fpsEuler.z = 0;
      this.perspCamera.quaternion.setFromEuler(this._fpsEuler);
      this.requestRender();
      return;
    }

    if (action === "pan") {
      const panSens = cm ? Number(cm.getSetting("panSensitivity")) || 1 : 1;
      const flySpeed = cm ? Number(cm.getSetting("flySpeed")) || 24 : 24;
      const scale = Math.max(0.02, flySpeed * 0.0035) * panSens;
      this.perspCamera.getWorldDirection(TMP_FWD).normalize();
      TMP_RIGHT.crossVectors(TMP_FWD, WORLD_UP);
      if (TMP_RIGHT.lengthSq() < 1e-6) {
        TMP_RIGHT.set(1, 0, 0).applyQuaternion(this.perspCamera.quaternion);
      }
      TMP_RIGHT.normalize();
      TMP_UP.crossVectors(TMP_RIGHT, TMP_FWD).normalize();
      this.perspCamera.position.addScaledVector(TMP_RIGHT, -dx * scale);
      this.perspCamera.position.addScaledVector(TMP_UP, dy * scale);
      this.requestRender();
    }
  }

  _getBlockOccupiedLocalVoxels(anchor, sizeNeg, sizePos, rotIdx) {
    const snx = Number(sizeNeg?.[0]) || 0;
    const sny = Number(sizeNeg?.[1]) || 0;
    const snz = Number(sizeNeg?.[2]) || 0;
    const spx = Number(sizePos?.[0]) || 0;
    const spy = Number(sizePos?.[1]) || 0;
    const spz = Number(sizePos?.[2]) || 0;
    if (snx === 0 && sny === 0 && snz === 0 && spx === 0 && spy === 0 && spz === 0) {
      return [anchor];
    }
    const rm = BLR_MATRICES[rotIdx >= 0 && rotIdx < 24 ? rotIdx : 0];
    const out = [];
    for (let ox = -snx; ox <= spx; ox += 1) {
      for (let oy = -sny; oy <= spy; oy += 1) {
        for (let oz = -snz; oz <= spz; oz += 1) {
          out.push([
            anchor[0] + rm[0][0] * ox + rm[0][1] * oy + rm[0][2] * oz,
            anchor[1] + rm[1][0] * ox + rm[1][1] * oy + rm[1][2] * oz,
            anchor[2] + rm[2][0] * ox + rm[2][1] * oy + rm[2][2] * oz,
          ]);
        }
      }
    }
    return out;
  }

  _startEditStroke(pointerId, tool, clientX, clientY) {
    this.cancelEditStroke();
    const activeConstruct = this.editConfig.activeConstructIndex ?? 0;

    if (tool === "place") {
      if (!this.editConfig.selectedBlock?.guid) return;
      const target = this._raycastEditTarget(clientX, clientY, "place");
      if (!target || !Array.isArray(target.placePosition)) return;

      let planeNormal = target.faceNormal || [0, 1, 0];
      if (this.cameraMode === "ortho2d" && this.activeSliceState?.enabled) {
        const ax = this.activeSliceState.axis || "y";
        planeNormal = ax === "x" ? [1, 0, 0] : ax === "z" ? [0, 0, 1] : [0, 1, 0];
      }
      const nAxis =
        Math.abs(planeNormal[0]) >= Math.abs(planeNormal[1]) &&
        Math.abs(planeNormal[0]) >= Math.abs(planeNormal[2])
          ? 0
          : Math.abs(planeNormal[1]) >= Math.abs(planeNormal[2])
            ? 1
            : 2;

      const stroke = {
        pointerId,
        tool: "place",
        constructIndex: activeConstruct,
        planeOrigin: target.placePosition.slice(0, 3),
        planeAxis: nAxis,
        lastPlaneVoxel: target.placePosition.slice(0, 3),
        positions: [],
        occupiedVoxels: new Set(),
      };
      this._appendPlaceVoxelToStroke(stroke, target.placePosition);
      this._editStroke = stroke;
      this._hideEditGhostPreview();
      this._updateEditStrokePreview();
      return;
    }

    if (tool === "delete" || tool === "paint") {
      const target = this._raycastEditTarget(clientX, clientY, tool);
      const stroke = {
        pointerId,
        tool,
        constructIndex:
          target && target.constructIndex !== null && target.constructIndex !== undefined
            ? target.constructIndex
            : null,
        blockMap: new Map(), // blockIndex -> globalSlotIdx
      };
      if (target && target.blockIndex !== null && target.globalIdx !== null) {
        stroke.blockMap.set(target.blockIndex, target.globalIdx);
      }
      this._editStroke = stroke;
      this._hideEditGhostPreview();
      this._updateEditStrokePreview();
    }
  }

  _appendPlaceVoxelToStroke(stroke, voxel) {
    if (stroke.positions.length >= MAX_STROKE_BLOCKS) return false;
    const blk = this.editConfig.selectedBlock;
    if (!blk) return false;
    const rotIdx = Number(this.editConfig.rotationIndex) || 0;
    const voxels = this._getBlockOccupiedLocalVoxels(
      voxel,
      blk.size_neg,
      blk.size_pos,
      rotIdx
    );
    for (let i = 0; i < voxels.length; i += 1) {
      const v = voxels[i];
      if (stroke.occupiedVoxels.has(`${v[0]},${v[1]},${v[2]}`)) {
        return false;
      }
    }
    for (let i = 0; i < voxels.length; i += 1) {
      const v = voxels[i];
      stroke.occupiedVoxels.add(`${v[0]},${v[1]},${v[2]}`);
    }
    stroke.positions.push([voxel[0], voxel[1], voxel[2]]);
    return true;
  }

  _intersectConstructPlane(clientX, clientY, constructIndex, planeOrigin, planeAxis) {
    const rect = this.renderer.domElement.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return null;

    this.pointerNdc.x = ((clientX - rect.left) / rect.width) * 2 - 1;
    this.pointerNdc.y = -((clientY - rect.top) / rect.height) * 2 + 1;
    this.raycaster.setFromCamera(this.pointerNdc, this.activeCamera);

    const xf = this._getConstructTransform(constructIndex);
    const ray = this.raycaster.ray;
    const origLocal = this._threePointToConstructLocal(ray.origin, xf);
    const dirLocal = this._threeDirToConstructLocal(ray.direction, xf);
    const denom = dirLocal[planeAxis];
    if (Math.abs(denom) < 1e-4) return null;

    const t = (planeOrigin[planeAxis] - origLocal[planeAxis]) / denom;
    if (!Number.isFinite(t)) return null;
    if (this.cameraMode !== "ortho2d" && (t <= 0 || t > 1500)) return null;

    const hit = [
      Math.round(origLocal[0] + t * dirLocal[0]),
      Math.round(origLocal[1] + t * dirLocal[1]),
      Math.round(origLocal[2] + t * dirLocal[2]),
    ];
    hit[planeAxis] = planeOrigin[planeAxis];
    if (
      !Number.isFinite(hit[0]) ||
      !Number.isFinite(hit[1]) ||
      !Number.isFinite(hit[2]) ||
      Math.abs(hit[0]) > 2000 ||
      Math.abs(hit[1]) > 2000 ||
      Math.abs(hit[2]) > 2000
    ) {
      return null;
    }
    return hit;
  }

  _extendEditStroke(clientX, clientY) {
    const stroke = this._editStroke;
    if (!stroke) return;

    if (stroke.tool === "place") {
      if (stroke.positions.length >= MAX_STROKE_BLOCKS) return;
      const voxel = this._intersectConstructPlane(
        clientX,
        clientY,
        stroke.constructIndex,
        stroke.planeOrigin,
        stroke.planeAxis
      );
      if (!voxel) return;
      const prev = stroke.lastPlaneVoxel;
      if (
        prev &&
        prev[0] === voxel[0] &&
        prev[1] === voxel[1] &&
        prev[2] === voxel[2]
      ) {
        return;
      }
      const line = prev ? stepVoxels3D(prev, voxel, 96) : [voxel];
      if (line.length === 0) return; // Ignore steep grazing-angle jumps
      stroke.lastPlaneVoxel = voxel;
      let addedAny = false;
      for (let i = 0; i < line.length; i += 1) {
        if (this._appendPlaceVoxelToStroke(stroke, line[i])) {
          addedAny = true;
        }
      }
      if (addedAny) {
        this._updateEditStrokePreview();
      }
      return;
    }

    if (stroke.tool === "delete" || stroke.tool === "paint") {
      if (stroke.blockMap.size >= MAX_STROKE_BLOCKS) return;
      const target = this._raycastEditTarget(clientX, clientY, stroke.tool);
      if (!target || target.blockIndex === null || target.globalIdx === null) {
        return;
      }
      if (stroke.constructIndex === null) {
        stroke.constructIndex = target.constructIndex;
      } else if (target.constructIndex !== stroke.constructIndex) {
        return;
      }
      if (!stroke.blockMap.has(target.blockIndex)) {
        stroke.blockMap.set(target.blockIndex, target.globalIdx);
        this._updateEditStrokePreview();
      }
    }
  }

  _updateEditStrokePreview() {
    this._disposeEditStrokeGizmo();
    const stroke = this._editStroke;
    if (!stroke) return;

    const group = new THREE.Group();

    if (stroke.tool === "place") {
      const count = stroke.positions.length;
      if (count === 0) return;

      const blk = this.editConfig.selectedBlock;
      const sn =
        Array.isArray(blk?.size_neg) && blk.size_neg.length >= 3
          ? blk.size_neg
          : [0, 0, 0];
      const sp =
        Array.isArray(blk?.size_pos) && blk.size_pos.length >= 3
          ? blk.size_pos
          : [0, 0, 0];
      const localCenter = [
        (Number(sp[0]) - Number(sn[0])) * 0.5,
        (Number(sp[1]) - Number(sn[1])) * 0.5,
        (Number(sp[2]) - Number(sn[2])) * 0.5,
      ];
      const extents =
        Array.isArray(blk?.extents) && blk.extents.length >= 3
          ? [
              Math.max(1, Number(blk.extents[0]) || 1),
              Math.max(1, Number(blk.extents[1]) || 1),
              Math.max(1, Number(blk.extents[2]) || 1),
            ]
          : [1, 1, 1];
      const rotIdx = Number(this.editConfig.rotationIndex) || 0;
      const rotOffset = matApply(BLR_MATRICES[rotIdx], localCenter);
      const xf = this._getConstructTransform(stroke.constructIndex);

      const primaryMat = new THREE.MeshBasicMaterial({
        color: 0x22d3ee,
        transparent: true,
        opacity: 0.36,
        depthWrite: false,
      });
      const primaryInst = new THREE.InstancedMesh(
        this._sharedUnitBoxGeo,
        primaryMat,
        count
      );
      primaryInst.frustumCulled = false;
      primaryInst.renderOrder = 20;

      const linePos = new Float32Array(count * 24 * 3);
      const tmpVert = new THREE.Vector3();
      const scaleVec = new THREE.Vector3(
        extents[0] * 1.004,
        extents[1] * 1.004,
        extents[2] * 1.004
      );

      const mirror = this.editConfig.mirror;
      const mirrorEnabled = Boolean(
        mirror?.enabled && Number.isFinite(Number(mirror.plane))
      );
      const mirrorMatrices = [];
      let mAxis = "x";
      let mAxIdx = 0;
      let mPlane = 0;
      let mBlr = 0;
      let mRotOff = [0, 0, 0];
      let pBounds = null;
      let mBounds = null;
      if (mirrorEnabled) {
        mAxis = mirror.axis === "y" || mirror.axis === "z" ? mirror.axis : "x";
        mAxIdx = mAxis === "y" ? 1 : mAxis === "z" ? 2 : 0;
        mPlane = Math.round(Number(mirror.plane) * 2) * 0.5;
        mBlr = mirrorBlr(rotIdx, mAxis, "x");
        mRotOff = matApply(BLR_MATRICES[mBlr], localCenter);
        pBounds = this._rotatedOffsetBounds(sn, sp, rotIdx);
        mBounds = this._rotatedOffsetBounds(sn, sp, mBlr);
      }

      let writeOff = 0;
      for (let i = 0; i < count; i += 1) {
        const anchor = stroke.positions[i];
        const centerLocal = [
          anchor[0] + rotOffset[0],
          anchor[1] + rotOffset[1],
          anchor[2] + rotOffset[2],
        ];
        const pose = this._constructLocalToThree(
          centerLocal,
          BLR_QUATERNIONS[rotIdx],
          xf
        );
        TMP_MAT4.compose(pose.position, pose.quaternion, scaleVec);
        primaryInst.setMatrixAt(i, TMP_MAT4);

        for (let v = 0; v < UNIT_BOX_EDGE_VERTS.length; v += 3) {
          tmpVert
            .set(
              UNIT_BOX_EDGE_VERTS[v],
              UNIT_BOX_EDGE_VERTS[v + 1],
              UNIT_BOX_EDGE_VERTS[v + 2]
            )
            .applyMatrix4(TMP_MAT4);
          linePos[writeOff] = tmpVert.x;
          linePos[writeOff + 1] = tmpVert.y;
          linePos[writeOff + 2] = tmpVert.z;
          writeOff += 3;
        }

        if (mirrorEnabled) {
          const mCenterRaw = [centerLocal[0], centerLocal[1], centerLocal[2]];
          mCenterRaw[mAxIdx] = 2 * mPlane - centerLocal[mAxIdx];
          const mAnchor = [
            Math.floor(mCenterRaw[0] - mRotOff[0] + 0.5),
            Math.floor(mCenterRaw[1] - mRotOff[1] + 0.5),
            Math.floor(mCenterRaw[2] - mRotOff[2] + 0.5),
          ];
          const overlapsPrimary =
            anchor[0] + pBounds.min[0] <= mAnchor[0] + mBounds.max[0] &&
            anchor[0] + pBounds.max[0] >= mAnchor[0] + mBounds.min[0] &&
            anchor[1] + pBounds.min[1] <= mAnchor[1] + mBounds.max[1] &&
            anchor[1] + pBounds.max[1] >= mAnchor[1] + mBounds.min[1] &&
            anchor[2] + pBounds.min[2] <= mAnchor[2] + mBounds.max[2] &&
            anchor[2] + pBounds.max[2] >= mAnchor[2] + mBounds.min[2];
          if (!overlapsPrimary) {
            const mPose = this._constructLocalToThree(
              [
                mAnchor[0] + mRotOff[0],
                mAnchor[1] + mRotOff[1],
                mAnchor[2] + mRotOff[2],
              ],
              BLR_QUATERNIONS[mBlr],
              xf
            );
            const mat = new THREE.Matrix4().compose(
              mPose.position,
              mPose.quaternion,
              scaleVec
            );
            mirrorMatrices.push(mat);
          }
        }
      }
      primaryInst.instanceMatrix.needsUpdate = true;
      group.add(primaryInst);

      const lineGeo = new THREE.BufferGeometry();
      lineGeo.setAttribute("position", new THREE.BufferAttribute(linePos, 3));
      const lineMat = new THREE.LineBasicMaterial({
        color: 0x38bdf8,
        transparent: true,
        opacity: 0.95,
        depthTest: false,
      });
      const edges = new THREE.LineSegments(lineGeo, lineMat);
      edges.frustumCulled = false;
      edges.renderOrder = 21;
      group.add(edges);

      if (mirrorMatrices.length > 0) {
        const mMat = new THREE.MeshBasicMaterial({
          color: 0xe879f9,
          transparent: true,
          opacity: 0.28,
          depthWrite: false,
        });
        const mInst = new THREE.InstancedMesh(
          this._sharedUnitBoxGeo,
          mMat,
          mirrorMatrices.length
        );
        mInst.frustumCulled = false;
        mInst.renderOrder = 20;
        for (let i = 0; i < mirrorMatrices.length; i += 1) {
          mInst.setMatrixAt(i, mirrorMatrices[i]);
        }
        mInst.instanceMatrix.needsUpdate = true;
        group.add(mInst);
      }
    } else if (stroke.tool === "delete" || stroke.tool === "paint") {
      const slots = Array.from(stroke.blockMap.values()).filter(
        (s) =>
          Number.isInteger(s) &&
          s >= 0 &&
          s < this.slotCapacity &&
          this.aliveFlags?.[s] === 1
      );
      if (slots.length === 0) return;

      const isDelete = stroke.tool === "delete";
      const fillHex = isDelete ? 0xf43f5e : 0xf59e0b;
      const edgeHex = isDelete ? 0xfda4af : 0xfcd34d;

      const fillMat = new THREE.MeshBasicMaterial({
        color: fillHex,
        transparent: true,
        opacity: 0.34,
        depthWrite: false,
        depthTest: false,
      });
      const inst = new THREE.InstancedMesh(
        this._sharedUnitBoxGeo,
        fillMat,
        slots.length
      );
      inst.frustumCulled = false;
      inst.renderOrder = 20;

      const linePos = new Float32Array(slots.length * 24 * 3);
      const tmpVert = new THREE.Vector3();
      let writeOff = 0;

      for (let i = 0; i < slots.length; i += 1) {
        const s = slots[i];
        const i3 = s * 3;
        const i4 = s * 4;
        ftdToThreeCenter(
          this.centers[i3],
          this.centers[i3 + 1],
          this.centers[i3 + 2],
          TMP_POS
        );
        ftdToThreeQuaternion(
          this.quaternions[i4],
          this.quaternions[i4 + 1],
          this.quaternions[i4 + 2],
          this.quaternions[i4 + 3],
          TMP_QUAT
        );
        TMP_SCALE.set(
          this.extents[i3] * 1.02,
          this.extents[i3 + 1] * 1.02,
          this.extents[i3 + 2] * 1.02
        );
        TMP_MAT4.compose(TMP_POS, TMP_QUAT, TMP_SCALE);
        inst.setMatrixAt(i, TMP_MAT4);

        for (let v = 0; v < UNIT_BOX_EDGE_VERTS.length; v += 3) {
          tmpVert
            .set(
              UNIT_BOX_EDGE_VERTS[v],
              UNIT_BOX_EDGE_VERTS[v + 1],
              UNIT_BOX_EDGE_VERTS[v + 2]
            )
            .applyMatrix4(TMP_MAT4);
          linePos[writeOff] = tmpVert.x;
          linePos[writeOff + 1] = tmpVert.y;
          linePos[writeOff + 2] = tmpVert.z;
          writeOff += 3;
        }
      }
      inst.instanceMatrix.needsUpdate = true;
      group.add(inst);

      const lineGeo = new THREE.BufferGeometry();
      lineGeo.setAttribute("position", new THREE.BufferAttribute(linePos, 3));
      const lineMat = new THREE.LineBasicMaterial({
        color: edgeHex,
        transparent: true,
        opacity: 0.95,
        depthTest: false,
      });
      const edges = new THREE.LineSegments(lineGeo, lineMat);
      edges.frustumCulled = false;
      edges.renderOrder = 21;
      group.add(edges);
    }

    this.editStrokeGroup = group;
    this.scene.add(group);
    this.requestRender();
  }

  _finishEditStroke() {
    const stroke = this._editStroke;
    this._editStroke = null;
    this._disposeEditStrokeGizmo();
    if (!stroke) return;

    if (stroke.tool === "place" && stroke.positions.length > 0) {
      this.onEditStroke({
        tool: "place",
        constructIndex: stroke.constructIndex,
        positions: stroke.positions,
      });
    } else if (
      (stroke.tool === "delete" || stroke.tool === "paint") &&
      stroke.blockMap.size > 0 &&
      stroke.constructIndex !== null
    ) {
      this.onEditStroke({
        tool: stroke.tool,
        constructIndex: stroke.constructIndex,
        blockIndices: Array.from(stroke.blockMap.keys()),
      });
    }
  }

  _processHoverMove(clientX, clientY) {
    const tool = this.editConfig.tool;
    const isPreviewTool =
      tool === "place" ||
      tool === "box_select" ||
      tool === "box_fill" ||
      tool === "box_hollow" ||
      tool === "box_delete";
    if (!isPreviewTool) {
      this._hideEditGhostPreview();
      return;
    }
    const target = this._raycastEditTarget(clientX, clientY);
    if (!target) {
      this._hideEditGhostPreview();
      return;
    }
    const previewVoxel =
      tool === "box_delete" || tool === "box_select"
        ? target.hitPosition || target.placePosition
        : target.placePosition || target.hitPosition;

    const prev = this._lastHoverVoxel;
    if (
      prev &&
      previewVoxel &&
      this.editGhostPrimary?.visible &&
      prev[0] === previewVoxel[0] &&
      prev[1] === previewVoxel[1] &&
      prev[2] === previewVoxel[2]
    ) {
      return;
    }
    this._updateEditGhostPreview(previewVoxel);
  }

  _handlePointerLeave() {
    if (this._hoverRafId !== null) {
      cancelAnimationFrame(this._hoverRafId);
      this._hoverRafId = null;
    }
    this._pendingHoverEvent = null;
    if (!this.editConfig.active) return;
    this._hideEditGhostPreview();
    if (this.editConfig.boxCornerA && !this.editConfig.boxCornerB) {
      const xf = this._getConstructTransform(this.editConfig.activeConstructIndex);
      this.setBoxSelectionGizmo(this.editConfig.boxCornerA, null, xf);
    }
  }

  _raycastEditTarget(clientX, clientY, toolOverride = null) {
    const rect = this.renderer.domElement.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return null;

    this.pointerNdc.x = ((clientX - rect.left) / rect.width) * 2 - 1;
    this.pointerNdc.y = -((clientY - rect.top) / rect.height) * 2 + 1;
    this.raycaster.setFromCamera(this.pointerNdc, this.activeCamera);

    const tool = toolOverride || this.editConfig.tool;
    const activeConstruct = this.editConfig.activeConstructIndex ?? 0;
    const filterToActiveConstruct =
      tool === "place" ||
      tool === "box_select" ||
      tool === "box_fill" ||
      tool === "box_hollow" ||
      tool === "box_delete";

    // In 2D Orthographic Slice mode, place/box tools stay locked strictly on the active slice plane
    // rather than snapping off-plane along the camera-facing block face normal.
    const stayOnOrthoSlicePlane =
      filterToActiveConstruct &&
      this.cameraMode === "ortho2d" &&
      Boolean(this.activeSliceState?.enabled);

    if (
      !stayOnOrthoSlicePlane &&
      this.aliveFlags &&
      this.visibleFlags &&
      this.totalCount > 0
    ) {
      const hit = this.voxelIndex.raycast(
        this.raycaster.ray.origin,
        this.raycaster.ray.direction,
        {
          visibleFlags: this.visibleFlags,
          ghostFlags: null,
          activeConstructIndex: activeConstruct,
          filterToActiveConstruct,
          hiddenConstructs: this._lastHiddenConstructs,
        }
      );

      if (hit) {
        const globalIdx = hit.slotId;
        const hitConstruct = hit.constructIndex;
        const blockIndex = this.blockIndices[globalIdx];
        const hitPosition = hit.hitVoxel;
        const faceNormal = hit.faceNormal;

        const snapToHit =
          Boolean(this.editConfig.overwrite) ||
          tool === "box_delete" ||
          tool === "box_select";
        let placePosition;
        if (snapToHit) {
          placePosition = hitPosition.slice();
        } else {
          placePosition = [
            hitPosition[0] + faceNormal[0],
            hitPosition[1] + faceNormal[1],
            hitPosition[2] + faceNormal[2],
          ];
          // Offset multi-voxel blocks so their rotated footprint sits flush against the clicked face.
          if (tool === "place" && this.editConfig.selectedBlock) {
            const rotIdx = Number(this.editConfig.rotationIndex) || 0;
            const bounds = this._rotatedOffsetBounds(
              this.editConfig.selectedBlock.size_neg,
              this.editConfig.selectedBlock.size_pos,
              rotIdx
            );
            for (let k = 0; k < 3; k += 1) {
              if (faceNormal[k] > 0) {
                placePosition[k] -= bounds.min[k];
              } else if (faceNormal[k] < 0) {
                placePosition[k] -= bounds.max[k];
              }
            }
          }
        }

        return {
          constructIndex: hitConstruct,
          blockIndex,
          globalIdx,
          hitPosition,
          placePosition,
          faceNormal,
          fromPlane: false,
        };
      }
    }

    // Empty-space fallback for placement / box tools:
    // Intersect active slice plane (if slicer enabled) or Y = 0 plane in construct-local space.
    if (!filterToActiveConstruct) {
      return null;
    }

    const xf = this._getConstructTransform(activeConstruct);
    const ray = this.raycaster.ray;
    let voxel = null;

    if (this.activeSliceState?.enabled) {
      const sliceAxis = this.activeSliceState.axis || "y";
      const axIdx = sliceAxis === "x" ? 0 : sliceAxis === "z" ? 2 : 1;
      const sliceVal = Number(this.activeSliceState.value) || 0;

      const origFtd = [-ray.origin.x, ray.origin.y, ray.origin.z];
      const dirFtd = [-ray.direction.x, ray.direction.y, ray.direction.z];
      if (Math.abs(dirFtd[axIdx]) > 1e-6) {
        const t = (sliceVal - origFtd[axIdx]) / dirFtd[axIdx];
        if (Number.isFinite(t) && (this.cameraMode === "ortho2d" || t > 0)) {
          const hitWorldFtd = [
            origFtd[0] + t * dirFtd[0],
            origFtd[1] + t * dirFtd[1],
            origFtd[2] + t * dirFtd[2],
          ];
          const rel = [
            hitWorldFtd[0] - xf.worldPos[0],
            hitWorldFtd[1] - xf.worldPos[1],
            hitWorldFtd[2] - xf.worldPos[2],
          ];
          const localPt = quatRotateFtd(xf.invWorldQuat, rel);
          voxel = [
            Math.round(localPt[0]),
            Math.round(localPt[1]),
            Math.round(localPt[2]),
          ];
        }
      }
    } else {
      const origLocal = this._threePointToConstructLocal(ray.origin, xf);
      const dirLocal = this._threeDirToConstructLocal(ray.direction, xf);
      if (Math.abs(dirLocal[1]) > 1e-6) {
        const t = -origLocal[1] / dirLocal[1];
        if (Number.isFinite(t) && (this.cameraMode === "ortho2d" || t > 0)) {
          const lx = origLocal[0] + t * dirLocal[0];
          const lz = origLocal[2] + t * dirLocal[2];
          voxel = [Math.round(lx), 0, Math.round(lz)];
        }
      }
    }

    if (
      !voxel ||
      !Number.isFinite(voxel[0]) ||
      !Number.isFinite(voxel[1]) ||
      !Number.isFinite(voxel[2]) ||
      Math.abs(voxel[0]) > 2000 ||
      Math.abs(voxel[1]) > 2000 ||
      Math.abs(voxel[2]) > 2000
    ) {
      return null;
    }

    let planeNormal = [0, 1, 0];
    if (this.activeSliceState?.enabled) {
      const sa = this.activeSliceState.axis || "y";
      planeNormal = sa === "x" ? [1, 0, 0] : sa === "z" ? [0, 0, 1] : [0, 1, 0];
    }

    return {
      constructIndex: activeConstruct,
      blockIndex: null,
      globalIdx: null,
      hitPosition: voxel,
      placePosition: voxel,
      faceNormal: planeNormal,
      fromPlane: true,
    };
  }

  _handleEditClickAtClientPoint(clientX, clientY) {
    const target = this._raycastEditTarget(clientX, clientY);
    if (!target) return;
    this.onEditClick({
      tool: this.editConfig.tool,
      constructIndex: target.constructIndex,
      blockIndex: target.blockIndex,
      globalIdx: target.globalIdx,
      hitPosition: target.hitPosition,
      placePosition: target.placePosition,
      faceNormal: target.faceNormal,
    });
  }

  _handleEditQuickAction(quickTool, clientX, clientY) {
    const target = this._raycastEditTarget(clientX, clientY, quickTool);
    if (!target || target.blockIndex === null) return;
    this.onEditClick({
      tool: quickTool,
      constructIndex: target.constructIndex,
      blockIndex: target.blockIndex,
      globalIdx: target.globalIdx,
      hitPosition: target.hitPosition,
      placePosition: target.placePosition,
      faceNormal: target.faceNormal,
    });
  }

  _pickAtClientPoint(clientX, clientY) {
    if (!this.aliveFlags || !this.visibleFlags || this.totalCount === 0) {
      return;
    }

    const rect = this.renderer.domElement.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;

    this.pointerNdc.x = ((clientX - rect.left) / rect.width) * 2 - 1;
    this.pointerNdc.y = -((clientY - rect.top) / rect.height) * 2 + 1;

    this.raycaster.setFromCamera(this.pointerNdc, this.activeCamera);

    // When unchanged/healthy hull is ghosted, prefer solid flagged/changed blocks along the ray
    // so users can click internals through translucent armor, while still allowing clicks
    // on ghosted blocks when no solid block is hit.
    const preferSolid = Boolean(
      (this.hasDiffStatuses || this.hasLintSeverities) && this.ghostUnchanged
    );

    const hit = this.voxelIndex.raycast(
      this.raycaster.ray.origin,
      this.raycaster.ray.direction,
      {
        visibleFlags: this.visibleFlags,
        ghostFlags: preferSolid ? this.ghostFlags : null,
        hiddenConstructs: this._lastHiddenConstructs,
      }
    );

    if (!hit) {
      this.clearSelection(true);
      return;
    }

    const globalIdx = hit.slotId;
    this.selectInstance(globalIdx);

    const constructIndex = this.constructIndices[globalIdx];
    const blockIndex = this.blockIndices[globalIdx];
    this.onSelectBlock(constructIndex, blockIndex, globalIdx);
  }

  dispose() {
    this._disposed = true;
    if (this._rafId !== null) {
      cancelAnimationFrame(this._rafId);
      this._rafId = null;
    }
    if (this._hoverRafId !== null) {
      cancelAnimationFrame(this._hoverRafId);
      this._hoverRafId = null;
    }
    this._pendingHoverEvent = null;
    this._resizeObserver.disconnect();
    this.renderer.domElement.removeEventListener(
      "pointerdown",
      this._onPointerDown,
      { capture: true }
    );
    this.renderer.domElement.removeEventListener(
      "mousedown",
      this._onMouseDownPreventMiddleScroll
    );
    this.renderer.domElement.removeEventListener("contextmenu", this._onContextMenu);
    this.renderer.domElement.removeEventListener("wheel", this._onWheel);
    window.removeEventListener("pointerup", this._onPointerUp);
    window.removeEventListener("pointercancel", this._onPointerCancel);
    window.removeEventListener("pointermove", this._onPointerMove);
    window.removeEventListener("blur", this._onWindowBlur);
    document.removeEventListener("visibilitychange", this._onVisibilityChange);
    this.renderer.domElement.removeEventListener("pointerleave", this._onPointerLeave);
    this._clearDynamicScene();
    if (this.selectionHighlight) {
      this.scene.remove(this.selectionHighlight);
      disposeObject3D(this.selectionHighlight);
    }
    for (const mat of this._sharedMaterials) {
      mat.dispose();
    }
    this._sharedMaterials.clear();
    for (const geo of this._sharedGeometries) {
      geo.dispose();
    }
    this._sharedGeometries.clear();
    this.perspControls.removeEventListener("start", this._onControlsStart);
    this.perspControls.removeEventListener("change", this._onControlsChange);
    this.perspControls.dispose();
    if (this.orthoControls) {
      this.orthoControls.removeEventListener("change", this._onControlsChange);
      this.orthoControls.dispose();
    }
    this.renderer.dispose();
    if (this.renderer.domElement.parentNode === this.container) {
      this.container.removeChild(this.renderer.domElement);
    }
  }
}
