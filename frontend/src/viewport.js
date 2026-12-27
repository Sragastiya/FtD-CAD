import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";

const BLOCK_INSET_SCALE = 0.985;
const CLICK_DRAG_THRESHOLD_PX = 5;
const MAX_RELATED_HIGHLIGHTS = 512;
const CAMERA_FOCUS_DURATION_MS = 260;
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
const ZERO_MATRIX_ELEMENTS = new Float32Array([
  0, 0, 0, 0,
  0, 0, 0, 0,
  0, 0, 0, 0,
  0, 0, 0, 1,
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

function disposeObject3D(obj) {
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
    if (child.geometry && !disposedGeos.has(child.geometry)) {
      disposedGeos.add(child.geometry);
      child.geometry.dispose();
    }
    if (child.material) {
      const mats = Array.isArray(child.material)
        ? child.material
        : [child.material];
      for (const m of mats) {
        if (m && !disposedMats.has(m)) {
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
    this.onSelectBlock =
      typeof callbacks.onSelectBlock === "function"
        ? callbacks.onSelectBlock
        : () => {};
    this.onEditClick =
      typeof callbacks.onEditClick === "function"
        ? callbacks.onEditClick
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
    this.activeOrthoAxis = null;
    this.savedPerspState = null;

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
    };
    this.perspControls.addEventListener("start", this._onControlsStart);
    this.orthoControls = null;
    this.controls = this.perspControls;
    this._cameraAnim = null;

    this._setupLights();
    this._setupSelectionHighlight();

    // Dynamic scene state
    this.boxGroup = null;
    this.boxMesh = null;
    this.boxGhostMesh = null;
    this.boxGroups = [];
    this.boxGhostMaterial = null;
    this.meshGroup = null;
    this.meshGroups = [];
    this.meshGhostMaterials = [];
    this.globalToGroup = null;
    this.instancesData = null;
    this.visibleFlags = null;
    this.visibleCount = 0;
    this.totalCount = 0;
    this.renderMode = "mesh"; // "mesh" | "box"
    this.colorMode = "paint";
    this.hasDiffStatuses = false;
    this.hasLintSeverities = false;
    this.ghostUnchanged = true;
    this.boundsMin = null;
    this.boundsMax = null;
    this.centerOfMass = null;
    this.centerOfMassA = null;
    this.centerOfMassB = null;
    this.selectedInstanceIndex = null;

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
    this._lastHoverVoxel = null;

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
    this._onWindowBlur = () => {
      this._activePointers.clear();
      this._pointerDown = null;
    };
    this.renderer.domElement.addEventListener("pointerdown", this._onPointerDown);
    window.addEventListener("pointerup", this._onPointerUp);
    window.addEventListener("pointercancel", this._onPointerCancel);
    window.addEventListener("blur", this._onWindowBlur);
    this.renderer.domElement.addEventListener("pointermove", this._onPointerMove);
    this.renderer.domElement.addEventListener("pointerleave", this._onPointerLeave);

    // ResizeObserver for crisp aspect ratio on sidebar/window resize
    this._resizeObserver = new ResizeObserver(() => this._handleResize());
    this._resizeObserver.observe(this.container);

    // Animation loop
    this._rafId = null;
    this._disposed = false;
    this._animate = this._animate.bind(this);
    this._animate();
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

  _animate() {
    if (this._disposed) return;
    this._rafId = requestAnimationFrame(this._animate);
    if (this._cameraAnim && this.cameraMode === "perspective") {
      const anim = this._cameraAnim;
      const elapsed = performance.now() - anim.startTime;
      const t = Math.min(1, Math.max(0, elapsed / anim.durationMs));
      const ease = 1 - (1 - t) * (1 - t) * (1 - t);
      this.perspCamera.position.lerpVectors(anim.fromPos, anim.toPos, ease);
      this.perspControls.target.lerpVectors(anim.fromTarget, anim.toTarget, ease);
      if (t >= 1) {
        this._cameraAnim = null;
      }
    }
    const activeControls =
      this.cameraMode === "ortho2d" && this.orthoControls
        ? this.orthoControls
        : this.perspControls;
    activeControls.update();
    this.renderer.render(this.scene, this.activeCamera);
  }

  _handleResize() {
    const width = Math.max(this.container.clientWidth || 1, 1);
    const height = Math.max(this.container.clientHeight || 1, 1);
    const aspect = width / height;

    this.renderer.setSize(width, height, false);

    this.perspCamera.aspect = aspect;
    this.perspCamera.updateProjectionMatrix();

    this._updateOrthoFrustum(aspect);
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
      material.roughness = 0.85;
      material.metalness = 0.05;
    } else {
      material.transparent = false;
      material.opacity = 1.0;
      material.depthWrite = true;
      material.roughness = isMeshView ? 0.62 : 0.65;
      material.metalness = isMeshView ? 0.16 : 0.15;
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
  }

  setGhostUnchanged(enabled) {
    this.ghostUnchanged = Boolean(enabled);
    this._syncGhostMaterials();
  }

  setGhostHealthy(enabled) {
    this.setGhostUnchanged(enabled);
  }

  _getStatusArray() {
    if (!this.instancesData) return null;
    if (this.hasDiffStatuses) return this.instancesData.diff_statuses;
    if (this.hasLintSeverities) return this.instancesData.lint_severities;
    return null;
  }

  _disposeMeshGroup() {
    if (this.meshGroup) {
      this.scene.remove(this.meshGroup);
      disposeObject3D(this.meshGroup);
      this.meshGroup = null;
    }
    this.meshGroups = [];
    this.meshGhostMaterials = [];
    this.globalToGroup = null;
  }

  clearRelatedHighlights() {
    this.relatedHighlightIndices = [];
    this._disposeRelatedHighlightGroup();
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
    if (!this.instancesData || !isArrayLike(indices) || indices.length === 0) {
      return;
    }

    const validIndices = [];
    const seen = new Set();
    for (let i = 0; i < indices.length; i += 1) {
      const idx = Number(indices[i]);
      if (
        !Number.isInteger(idx) ||
        idx < 0 ||
        idx >= this.totalCount ||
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
  }

  _rebuildRelatedHighlightGroup() {
    this._disposeRelatedHighlightGroup();
    if (
      !this.instancesData ||
      !Array.isArray(this.relatedHighlightIndices) ||
      this.relatedHighlightIndices.length === 0
    ) {
      return;
    }

    const flags = this.visibleFlags;
    const activeIndices = [];
    for (let i = 0; i < this.relatedHighlightIndices.length; i += 1) {
      const idx = this.relatedHighlightIndices[i];
      if (!flags || flags[idx] === 1) {
        activeIndices.push(idx);
      }
    }

    if (activeIndices.length === 0) return;

    const group = new THREE.Group();
    const { centers, extents, quaternions } = this.instancesData;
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
    }
  }

  _disposeBoxSelectionGizmo() {
    if (this.boxSelectionGroup) {
      this.scene.remove(this.boxSelectionGroup);
      disposeObject3D(this.boxSelectionGroup);
      this.boxSelectionGroup = null;
    }
  }

  _disposeEditGizmos() {
    this._disposeEditGhostGroup();
    this._disposeMirrorPlaneGizmo();
    this._disposeBoxSelectionGizmo();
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
    if (this.editGhostPrimary) this.editGhostPrimary.visible = false;
    if (this.editGhostMirror) this.editGhostMirror.visible = false;
    this._lastHoverVoxel = null;
  }

  _updateEditGhostPreview(targetVoxel) {
    const cfg = this.editConfig;
    const isPreviewTool =
      cfg.tool === "place" ||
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
      return;
    }

    this._syncEditStaticGizmos();
    if (this._lastHoverVoxel) {
      this._updateEditGhostPreview(this._lastHoverVoxel);
    } else {
      this._hideEditGhostPreview();
    }
  }

  _clearDynamicScene() {
    this._cameraAnim = null;
    this.clearRelatedHighlights();
    this.clearArmorRayIndicators();
    this._disposeEditGizmos();
    if (this.boxGroup) {
      this.scene.remove(this.boxGroup);
      disposeObject3D(this.boxGroup);
      this.boxGroup = null;
    }
    this.boxMesh = null;
    this.boxGhostMesh = null;
    this.boxGroups = [];
    this.boxGhostMaterial = null;
    this._disposeMeshGroup();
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
    this.instancesData = null;
    this.visibleFlags = null;
    this.visibleCount = 0;
    this.totalCount = 0;
    this.hasDiffStatuses = false;
    this.hasLintSeverities = false;
    this.centerOfMassA = null;
    this.centerOfMassB = null;
    this.constructTransforms.clear();
  }

  updateSceneInPlace(sceneData, options = {}) {
    return this.loadScene(sceneData, { ...options, preserveCamera: true });
  }

  clearScene() {
    this._clearDynamicScene();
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
    if (Array.isArray(sceneData?.constructs)) {
      this._computeConstructTransforms(sceneData.constructs);
    }

    this.instancesData = instances;
    this.totalCount = count;
    this.visibleCount = count;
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
    const statusArray = diffStatuses || lintSeverities;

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
        ? [Number(rawOffset[0]) || 0, Number(rawOffset[1]) || 0, Number(rawOffset[2]) || 0]
        : [0, 0, 0];

    if (count > 0) {
      const visibleFlags = new Uint8Array(count);
      visibleFlags.fill(1);
      this.visibleFlags = visibleFlags;

      const solidIndices = [];
      const ghostIndices = [];
      if (statusArray) {
        for (let i = 0; i < count; i += 1) {
          if (statusArray[i] === 0) {
            ghostIndices.push(i);
          } else {
            solidIndices.push(i);
          }
        }
      } else {
        for (let i = 0; i < count; i += 1) {
          solidIndices.push(i);
        }
      }

      const boxGroup = new THREE.Group();
      const boxGroups = [];
      const sharedBoxGeo = new THREE.BoxGeometry(1, 1, 1);

      const pos = new THREE.Vector3();
      const quat = new THREE.Quaternion();
      const scale = new THREE.Vector3();
      const mat = new THREE.Matrix4();
      const { centers, extents, quaternions } = instances;

      const buildBoxInstanced = (indicesList, material, isGhost) => {
        const len = indicesList.length;
        const mesh = new THREE.InstancedMesh(sharedBoxGeo, material, len);
        mesh.frustumCulled = false;

        const globalIndices = new Int32Array(len);
        const origMatrices = new Float32Array(len * 16);

        for (let localIdx = 0; localIdx < len; localIdx += 1) {
          const globalIdx = indicesList[localIdx];
          const i3 = globalIdx * 3;
          const i4 = globalIdx * 4;

          globalIndices[localIdx] = globalIdx;

          ftdToThreeCenter(centers[i3], centers[i3 + 1], centers[i3 + 2], pos);
          ftdToThreeQuaternion(
            quaternions[i4],
            quaternions[i4 + 1],
            quaternions[i4 + 2],
            quaternions[i4 + 3],
            quat
          );
          scale.set(
            extents[i3] * BLOCK_INSET_SCALE,
            extents[i3 + 1] * BLOCK_INSET_SCALE,
            extents[i3 + 2] * BLOCK_INSET_SCALE
          );

          mat.compose(pos, quat, scale);
          mesh.setMatrixAt(localIdx, mat);
          origMatrices.set(mat.elements, localIdx * 16);
        }

        mesh.instanceMatrix.needsUpdate = true;
        mesh.computeBoundingBox();
        mesh.computeBoundingSphere();
        mesh.userData.globalIndices = globalIndices;
        mesh.userData.isGhost = isGhost;

        boxGroup.add(mesh);
        boxGroups.push({
          mesh,
          globalIndices,
          originalMatrices: origMatrices,
          isGhost,
        });
        return mesh;
      };

      if (solidIndices.length > 0) {
        const solidMat = new THREE.MeshStandardMaterial({
          color: 0xffffff,
          roughness: 0.65,
          metalness: 0.15,
          vertexColors: false,
        });
        this.boxMesh = buildBoxInstanced(solidIndices, solidMat, false);
      }

      if (ghostIndices.length > 0) {
        const ghostMat = new THREE.MeshStandardMaterial({
          color: 0xffffff,
          vertexColors: false,
        });
        this._applyGhostMaterialProps(ghostMat, false);
        this.boxGhostMaterial = ghostMat;
        this.boxGhostMesh = buildBoxInstanced(ghostIndices, ghostMat, true);
      }

      this.boxGroup = boxGroup;
      this.boxGroups = boxGroups;
      this.scene.add(boxGroup);

      this.setColorMode(this.colorMode);
      this._syncRenderModeVisibility();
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

    if (this.editConfig.active) {
      this._syncEditStaticGizmos();
    }

    return { visibleCount: this.visibleCount, totalCount: this.totalCount };
  }

  setMeshes(meshMap) {
    this._disposeMeshGroup();

    const instances = this.instancesData;
    const count = this.totalCount;
    if (!instances || count === 0) {
      this._syncRenderModeVisibility();
      return { meshGroupCount: 0, fallbackCount: 0 };
    }

    const lookupMesh = (guid) => {
      if (!guid || !meshMap) return null;
      if (meshMap instanceof Map) return meshMap.get(guid) || null;
      return Object.prototype.hasOwnProperty.call(meshMap, guid)
        ? meshMap[guid]
        : null;
    };

    const { centers, extents, quaternions, anchors } = instances;
    const hasAnchors = Boolean(isArrayLike(anchors) && anchors.length >= count * 3);
    const meshPalette = Array.isArray(instances.mesh_palette)
      ? instances.mesh_palette
      : null;
    const meshIndices =
      isArrayLike(instances.mesh_indices) && instances.mesh_indices.length >= count
        ? instances.mesh_indices
        : null;
    const statusArray = this._getStatusArray();

    const solidGroupedByGuid = new Map();
    const ghostGroupedByGuid = new Map();
    const solidFallbackIndices = [];
    const ghostFallbackIndices = [];

    for (let i = 0; i < count; i += 1) {
      const isGhost = Boolean(statusArray && statusArray[i] === 0);
      const paletteIdx = meshIndices ? meshIndices[i] : 0;
      const guid =
        paletteIdx > 0 && meshPalette ? meshPalette[paletteIdx] : null;
      const meshData = hasAnchors && guid ? lookupMesh(guid) : null;

      if (meshData && isValidMeshData(meshData)) {
        const targetMap = isGhost ? ghostGroupedByGuid : solidGroupedByGuid;
        let list = targetMap.get(guid);
        if (!list) {
          list = [];
          targetMap.set(guid, list);
        }
        list.push(i);
      } else if (meshData && isIntentionalEmptyMesh(meshData)) {
        // Intentionally empty mesh (e.g. Mimic: Empty): keep invisible in Mesh View.
      } else if (isGhost) {
        ghostFallbackIndices.push(i);
      } else {
        solidFallbackIndices.push(i);
      }
    }

    const meshGroup = new THREE.Group();
    const meshGroups = [];
    const meshGhostMaterials = [];
    const groupIdxLookup = new Int32Array(count);
    const localIdxLookup = new Int32Array(count);
    groupIdxLookup.fill(-1);
    localIdxLookup.fill(-1);

    const solidMeshMaterial =
      solidGroupedByGuid.size > 0
        ? new THREE.MeshStandardMaterial({
            color: 0xffffff,
            roughness: 0.62,
            metalness: 0.16,
            side: THREE.DoubleSide,
          })
        : null;

    let ghostMeshMaterial = null;
    if (ghostGroupedByGuid.size > 0) {
      ghostMeshMaterial = new THREE.MeshStandardMaterial({
        color: 0xffffff,
        side: THREE.DoubleSide,
      });
      this._applyGhostMaterialProps(ghostMeshMaterial, true);
      meshGhostMaterials.push({ material: ghostMeshMaterial, isMeshView: true });
    }

    const geometriesByGuid = new Map();
    const getOrCreateMeshGeometry = (guid) => {
      let geometry = geometriesByGuid.get(guid);
      if (geometry) return geometry;

      const meshData = lookupMesh(guid);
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
      geometry.computeBoundingBox();
      geometry.computeBoundingSphere();
      geometriesByGuid.set(guid, geometry);
      return geometry;
    };

    const pos = new THREE.Vector3();
    const quat = new THREE.Quaternion();
    const unitScale = new THREE.Vector3(1, 1, 1);
    const boxScale = new THREE.Vector3();
    const mat = new THREE.Matrix4();

    const buildMeshBucket = (groupedMap, material, isGhost) => {
      for (const [guid, indicesList] of groupedMap.entries()) {
        const geometry = getOrCreateMeshGeometry(guid);
        const groupLen = indicesList.length;
        const groupIndex = meshGroups.length;

        const instMesh = new THREE.InstancedMesh(geometry, material, groupLen);
        instMesh.frustumCulled = false;

        const globalIndices = new Int32Array(groupLen);
        const groupOriginalMatrices = new Float32Array(groupLen * 16);

        for (let localIdx = 0; localIdx < groupLen; localIdx += 1) {
          const globalIdx = indicesList[localIdx];
          const i3 = globalIdx * 3;
          const i4 = globalIdx * 4;

          globalIndices[localIdx] = globalIdx;
          groupIdxLookup[globalIdx] = groupIndex;
          localIdxLookup[globalIdx] = localIdx;

          ftdToThreeCenter(anchors[i3], anchors[i3 + 1], anchors[i3 + 2], pos);
          ftdToThreeQuaternion(
            quaternions[i4],
            quaternions[i4 + 1],
            quaternions[i4 + 2],
            quaternions[i4 + 3],
            quat
          );
          mat.compose(pos, quat, unitScale);
          instMesh.setMatrixAt(localIdx, mat);
          groupOriginalMatrices.set(mat.elements, localIdx * 16);
        }

        instMesh.instanceMatrix.needsUpdate = true;
        instMesh.computeBoundingBox();
        instMesh.computeBoundingSphere();
        instMesh.userData.globalIndices = globalIndices;
        instMesh.userData.meshGuid = guid;
        instMesh.userData.isGhost = isGhost;

        meshGroup.add(instMesh);
        meshGroups.push({
          mesh: instMesh,
          globalIndices,
          originalMatrices: groupOriginalMatrices,
          meshGuid: guid,
          isGhost,
        });
      }
    };

    buildMeshBucket(solidGroupedByGuid, solidMeshMaterial, false);
    buildMeshBucket(ghostGroupedByGuid, ghostMeshMaterial, true);

    const hasFallbacks =
      solidFallbackIndices.length > 0 || ghostFallbackIndices.length > 0;
    const sharedFallbackBoxGeo = hasFallbacks
      ? new THREE.BoxGeometry(1, 1, 1)
      : null;

    const buildFallbackBucket = (indicesList, material, isGhost) => {
      if (indicesList.length === 0) return;
      const groupLen = indicesList.length;
      const groupIndex = meshGroups.length;

      const fallbackMesh = new THREE.InstancedMesh(
        sharedFallbackBoxGeo,
        material,
        groupLen
      );
      fallbackMesh.frustumCulled = false;

      const globalIndices = new Int32Array(groupLen);
      const groupOriginalMatrices = new Float32Array(groupLen * 16);

      for (let localIdx = 0; localIdx < groupLen; localIdx += 1) {
        const globalIdx = indicesList[localIdx];
        const i3 = globalIdx * 3;
        const i4 = globalIdx * 4;

        globalIndices[localIdx] = globalIdx;
        groupIdxLookup[globalIdx] = groupIndex;
        localIdxLookup[globalIdx] = localIdx;

        ftdToThreeCenter(centers[i3], centers[i3 + 1], centers[i3 + 2], pos);
        ftdToThreeQuaternion(
          quaternions[i4],
          quaternions[i4 + 1],
          quaternions[i4 + 2],
          quaternions[i4 + 3],
          quat
        );
        boxScale.set(
          extents[i3] * BLOCK_INSET_SCALE,
          extents[i3 + 1] * BLOCK_INSET_SCALE,
          extents[i3 + 2] * BLOCK_INSET_SCALE
        );

        mat.compose(pos, quat, boxScale);
        fallbackMesh.setMatrixAt(localIdx, mat);
        groupOriginalMatrices.set(mat.elements, localIdx * 16);
      }

      fallbackMesh.instanceMatrix.needsUpdate = true;
      fallbackMesh.computeBoundingBox();
      fallbackMesh.computeBoundingSphere();
      fallbackMesh.userData.globalIndices = globalIndices;
      fallbackMesh.userData.meshGuid = null;
      fallbackMesh.userData.isGhost = isGhost;

      meshGroup.add(fallbackMesh);
      meshGroups.push({
        mesh: fallbackMesh,
        globalIndices,
        originalMatrices: groupOriginalMatrices,
        meshGuid: null,
        isGhost,
      });
    };

    if (solidFallbackIndices.length > 0) {
      const solidBoxMat = new THREE.MeshStandardMaterial({
        color: 0xffffff,
        roughness: 0.65,
        metalness: 0.15,
        vertexColors: false,
      });
      buildFallbackBucket(solidFallbackIndices, solidBoxMat, false);
    }

    if (ghostFallbackIndices.length > 0) {
      const ghostBoxMat = new THREE.MeshStandardMaterial({
        color: 0xffffff,
        vertexColors: false,
      });
      this._applyGhostMaterialProps(ghostBoxMat, false);
      meshGhostMaterials.push({ material: ghostBoxMat, isMeshView: false });
      buildFallbackBucket(ghostFallbackIndices, ghostBoxMat, true);
    }

    this.meshGroup = meshGroup;
    this.meshGroups = meshGroups;
    this.meshGhostMaterials = meshGhostMaterials;
    this.globalToGroup = {
      groupIdx: groupIdxLookup,
      localIdx: localIdxLookup,
    };
    this.scene.add(meshGroup);

    this._applyColorModeToMeshGroups();
    this._applyVisibleFlagsToMeshGroups();
    this._syncRenderModeVisibility();

    return {
      meshGroupCount: geometriesByGuid.size,
      fallbackCount: solidFallbackIndices.length + ghostFallbackIndices.length,
    };
  }

  setRenderMode(mode) {
    this.renderMode = mode === "box" ? "box" : "mesh";
    this._syncRenderModeVisibility();
    if (this.instancesData && this.totalCount > 0) {
      this.setColorMode(this.colorMode);
      if (this._isShowingMeshGroup()) {
        this._applyVisibleFlagsToMeshGroups();
      } else {
        this._applyVisibleFlagsToBoxGroups();
      }
    }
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

  _buildComMarker() {
    const group = new THREE.Group();
    const bMin = this.boundsMin;
    const bMax = this.boundsMax;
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
  }

  setComVisible(visible) {
    this.comVisible = Boolean(visible);
    if (this.comGroup) {
      this.comGroup.visible = this.comVisible;
    }
  }

  _resolveColorArray(mode) {
    if (!this.instancesData) return null;
    if (mode === "lint") {
      return (
        this.instancesData.lint_colors ||
        this.instancesData.lod_colors ||
        this.instancesData.paint_colors
      );
    }
    if (mode === "diff") {
      return (
        this.instancesData.diff_colors ||
        this.instancesData.lod_colors ||
        this.instancesData.paint_colors
      );
    }
    if (mode === "lod") {
      return this.instancesData.lod_colors || this.instancesData.paint_colors;
    }
    if (mode === "category") {
      return (
        this.instancesData.category_colors || this.instancesData.paint_colors
      );
    }
    if (mode === "armour") {
      return (
        this.instancesData.armour_colors ||
        this.instancesData.lod_colors ||
        this.instancesData.paint_colors
      );
    }
    return this.instancesData.paint_colors;
  }

  _applyColorArrayToGroups(groups, colorArray) {
    if (!groups || groups.length === 0 || !colorArray) return;

    const tmpColor = new THREE.Color();
    for (const group of groups) {
      const { mesh, globalIndices } = group;
      const len = globalIndices.length;
      for (let localIdx = 0; localIdx < len; localIdx += 1) {
        const i3 = globalIndices[localIdx] * 3;
        tmpColor.setRGB(
          colorArray[i3],
          colorArray[i3 + 1],
          colorArray[i3 + 2],
          THREE.SRGBColorSpace
        );
        mesh.setColorAt(localIdx, tmpColor);
      }
      if (mesh.instanceColor) {
        mesh.instanceColor.needsUpdate = true;
      }
    }
  }

  _applyColorModeToMeshGroups() {
    if (this.meshGroups.length === 0 || !this.instancesData) return;
    const colorArray = this._resolveColorArray(this.colorMode);
    this._applyColorArrayToGroups(this.meshGroups, colorArray);
  }

  setColorMode(mode) {
    this.colorMode = mode;
    if (!this.instancesData) return;

    const colorArray = this._resolveColorArray(mode);
    if (!colorArray) return;

    this._applyColorArrayToGroups(this.boxGroups, colorArray);
    this._applyColorArrayToGroups(this.meshGroups, colorArray);
  }

  _applyVisibleFlagsToGroups(groups) {
    if (!groups || groups.length === 0 || !this.visibleFlags) return;
    const flags = this.visibleFlags;

    for (const group of groups) {
      const { mesh, globalIndices, originalMatrices } = group;
      const matArray = mesh.instanceMatrix.array;
      const len = globalIndices.length;

      for (let localIdx = 0; localIdx < len; localIdx += 1) {
        const offset = localIdx * 16;
        if (flags[globalIndices[localIdx]] === 1) {
          matArray.set(originalMatrices.subarray(offset, offset + 16), offset);
        } else {
          matArray.set(ZERO_MATRIX_ELEMENTS, offset);
        }
      }

      mesh.instanceMatrix.needsUpdate = true;
    }
  }

  _applyVisibleFlagsToBoxGroups() {
    this._applyVisibleFlagsToGroups(this.boxGroups);
  }

  _applyVisibleFlagsToMeshGroups() {
    this._applyVisibleFlagsToGroups(this.meshGroups);
  }

  applyVisibility(hiddenConstructs, slicePredicate = null, statusFilter = null) {
    if (
      (this.boxGroups.length === 0 && this.meshGroups.length === 0) ||
      !this.instancesData ||
      !this.visibleFlags
    ) {
      return { visibleCount: 0, totalCount: 0 };
    }

    const count = this.totalCount;
    const constructIndices = this.instancesData.construct_indices;
    const flags = this.visibleFlags;
    const hasHidden = hiddenConstructs && hiddenConstructs.size > 0;
    const statusArray = this._getStatusArray();
    const useStatusFilter = Boolean(
      statusArray && statusFilter && typeof statusFilter === "object"
    );

    let visibleCount = 0;

    for (let i = 0; i < count; i += 1) {
      const constructHidden =
        hasHidden && hiddenConstructs.has(constructIndices[i]);
      const sliceVisible = !slicePredicate || slicePredicate(i);
      const statusVisible =
        !useStatusFilter || statusFilter[statusArray[i]] !== false;
      if (!constructHidden && sliceVisible && statusVisible) {
        flags[i] = 1;
        visibleCount += 1;
      } else {
        flags[i] = 0;
      }
    }

    if (this._isShowingMeshGroup()) {
      this._applyVisibleFlagsToMeshGroups();
    } else {
      this._applyVisibleFlagsToBoxGroups();
    }

    this.visibleCount = visibleCount;

    if (this.selectedInstanceIndex !== null) {
      const selVisible = flags[this.selectedInstanceIndex] === 1;
      this.selectionHighlight.visible = selVisible;
      if (this.armorRayGroup) {
        this.armorRayGroup.visible = selVisible;
      }
    }
    if (this.relatedHighlightIndices.length > 0) {
      this._rebuildRelatedHighlightGroup();
    }

    return { visibleCount, totalCount: count };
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
      this.orthoControls.dispose();
    }
    const ctrl = new OrbitControls(this.orthoCamera, this.renderer.domElement);
    ctrl.enableRotate = false;
    ctrl.enableDamping = false;
    ctrl.screenSpacePanning = true;
    ctrl.mouseButtons = {
      LEFT: THREE.MOUSE.PAN,
      MIDDLE: THREE.MOUSE.DOLLY,
      RIGHT: THREE.MOUSE.PAN,
    };
    ctrl.touches = {
      ONE: THREE.TOUCH.PAN,
      TWO: THREE.TOUCH.DOLLY_PAN,
    };
    if ("zoomToCursor" in ctrl) {
      ctrl.zoomToCursor = true;
    }
    this.orthoControls = ctrl;
    return ctrl;
  }

  setSliceCameraMode(sliceState) {
    this.activeSliceState = sliceState ? { ...sliceState } : null;
    const wantOrtho = Boolean(sliceState?.enabled && sliceState?.mode === "ortho2d");
    const axis = sliceState?.axis || "y";

    if (wantOrtho) {
      const enteringOrtho = this.cameraMode !== "ortho2d";
      const axisChanged = this.activeOrthoAxis !== axis;
      this._cameraAnim = null;

      if (enteringOrtho) {
        this.savedPerspState = {
          position: this.perspCamera.position.clone(),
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
    } else if (this.cameraMode !== "perspective") {
      this.cameraMode = "perspective";
      this.activeOrthoAxis = null;
      this.activeCamera = this.perspCamera;
      if (this.orthoControls) {
        this.orthoControls.enabled = false;
      }
      this.perspCamera.up.set(0, 1, 0);
      this.perspControls.enabled = true;
      this.controls = this.perspControls;

      if (this.savedPerspState) {
        this.perspCamera.position.copy(this.savedPerspState.position);
        this.perspControls.target.copy(this.savedPerspState.target);
        this.perspControls.update();
      } else if (this.boundsMin && this.boundsMax) {
        this.frameScene(this.boundsMin, this.boundsMax);
      }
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
    this.perspControls.update();
  }

  resetCamera() {
    this.frameScene(this.boundsMin, this.boundsMax);
  }

  focusOnInstance(globalIdx) {
    if (
      !this.instancesData ||
      globalIdx === null ||
      globalIdx === undefined ||
      globalIdx < 0 ||
      globalIdx >= this.totalCount
    ) {
      return;
    }

    this.selectInstance(globalIdx);

    const i3 = globalIdx * 3;
    const { centers, extents } = this.instancesData;
    const targetPos = ftdToThreeCenter(
      centers[i3],
      centers[i3 + 1],
      centers[i3 + 2]
    );
    const blockSpan = Math.max(
      Math.abs(extents[i3] || 1),
      Math.abs(extents[i3 + 1] || 1),
      Math.abs(extents[i3 + 2] || 1),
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
      return;
    }

    const viewDir = new THREE.Vector3().subVectors(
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
      fromTarget: this.perspControls.target.clone(),
      toTarget: targetPos.clone(),
    };
  }

  getCameraMode() {
    return this.cameraMode;
  }

  hasMeshGroup() {
    return Boolean(this.meshGroup);
  }

  selectInstance(instanceIndex) {
    if (
      !this.instancesData ||
      instanceIndex === null ||
      instanceIndex === undefined ||
      instanceIndex < 0 ||
      instanceIndex >= this.totalCount
    ) {
      this.clearSelection(false);
      return;
    }

    this.selectedInstanceIndex = instanceIndex;
    const i3 = instanceIndex * 3;
    const i4 = instanceIndex * 4;
    const { centers, extents, quaternions } = this.instancesData;

    ftdToThreeCenter(
      centers[i3],
      centers[i3 + 1],
      centers[i3 + 2],
      this.selectionHighlight.position
    );
    ftdToThreeQuaternion(
      quaternions[i4],
      quaternions[i4 + 1],
      quaternions[i4 + 2],
      quaternions[i4 + 3],
      this.selectionHighlight.quaternion
    );
    this.selectionHighlight.scale.set(
      extents[i3] * 1.005,
      extents[i3 + 1] * 1.005,
      extents[i3 + 2] * 1.005
    );
    this.selectionHighlight.visible =
      !this.visibleFlags || this.visibleFlags[instanceIndex] === 1;
  }

  clearSelection(notify = false) {
    this.selectedInstanceIndex = null;
    if (this.selectionHighlight) {
      this.selectionHighlight.visible = false;
    }
    if (notify) {
      this.onSelectBlock(null, null, null);
    }
  }

  _handlePointerDown(event) {
    this._activePointers.add(event.pointerId);
    if (event.button !== 0 || this._activePointers.size > 1) {
      this._pointerDown = null;
      return;
    }
    this._pointerDown = {
      pointerId: event.pointerId,
      x: event.clientX,
      y: event.clientY,
    };
  }

  _handlePointerCancel(event) {
    this._activePointers.delete(event.pointerId);
    this._pointerDown = null;
  }

  _handlePointerUp(event) {
    this._activePointers.delete(event.pointerId);
    if (
      event.button !== 0 ||
      !this._pointerDown ||
      this._pointerDown.pointerId !== event.pointerId
    ) {
      return;
    }
    const dx = event.clientX - this._pointerDown.x;
    const dy = event.clientY - this._pointerDown.y;
    this._pointerDown = null;

    if (Math.hypot(dx, dy) >= CLICK_DRAG_THRESHOLD_PX) {
      return;
    }

    if (this.editConfig.active && this.editConfig.tool !== "select") {
      this._handleEditClickAtClientPoint(event.clientX, event.clientY);
      return;
    }

    this._pickAtClientPoint(event.clientX, event.clientY);
  }

  _handlePointerMove(event) {
    if (event.pointerType === "mouse" && event.buttons === 0 && this._activePointers.size > 0) {
      this._activePointers.clear();
      this._pointerDown = null;
    }
    if (!this.editConfig.active || this._activePointers.size > 0) {
      return;
    }
    const tool = this.editConfig.tool;
    const isPreviewTool =
      tool === "place" ||
      tool === "box_fill" ||
      tool === "box_hollow" ||
      tool === "box_delete";
    if (!isPreviewTool) {
      this._hideEditGhostPreview();
      return;
    }
    const target = this._raycastEditTarget(event.clientX, event.clientY);
    if (!target) {
      this._hideEditGhostPreview();
      return;
    }
    const previewVoxel =
      tool === "box_delete"
        ? target.hitPosition || target.placePosition
        : target.placePosition || target.hitPosition;
    this._updateEditGhostPreview(previewVoxel);
  }

  _handlePointerLeave() {
    if (!this.editConfig.active) return;
    this._hideEditGhostPreview();
    if (this.editConfig.boxCornerA && !this.editConfig.boxCornerB) {
      const xf = this._getConstructTransform(this.editConfig.activeConstructIndex);
      this.setBoxSelectionGizmo(this.editConfig.boxCornerA, null, xf);
    }
  }

  _raycastEditTarget(clientX, clientY) {
    const rect = this.renderer.domElement.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return null;

    this.pointerNdc.x = ((clientX - rect.left) / rect.width) * 2 - 1;
    this.pointerNdc.y = -((clientY - rect.top) / rect.height) * 2 + 1;
    this.raycaster.setFromCamera(this.pointerNdc, this.activeCamera);

    const tool = this.editConfig.tool;
    const activeConstruct = this.editConfig.activeConstructIndex ?? 0;
    const filterToActiveConstruct =
      tool === "place" ||
      tool === "box_fill" ||
      tool === "box_hollow" ||
      tool === "box_delete";

    // In 2D Orthographic Slice mode, place/box tools stay locked strictly on the active slice plane
    // rather than snapping off-plane along the camera-facing block face normal.
    const stayOnOrthoSlicePlane =
      filterToActiveConstruct &&
      this.cameraMode === "ortho2d" &&
      Boolean(this.activeSliceState?.enabled);

    if (!stayOnOrthoSlicePlane && this.instancesData && this.visibleFlags && this.totalCount > 0) {
      const useMeshes = this._isShowingMeshGroup();
      const pickTargets = useMeshes
        ? this.meshGroup?.children
        : this.boxGroup?.children;

      if (pickTargets && pickTargets.length > 0) {
        const hits = this.raycaster.intersectObjects(pickTargets, false);
        const instMat = new THREE.Matrix4();
        const worldInstMat = new THREE.Matrix4();
        const normalMat = new THREE.Matrix3();
        const worldNormal = new THREE.Vector3();

        for (const hit of hits) {
          if (hit.instanceId === undefined || hit.instanceId === null) continue;
          const globalIndices = hit.object?.userData?.globalIndices;
          const globalIdx = globalIndices
            ? globalIndices[hit.instanceId]
            : hit.instanceId;
          if (
            globalIdx === undefined ||
            globalIdx < 0 ||
            globalIdx >= this.totalCount ||
            this.visibleFlags[globalIdx] !== 1
          ) {
            continue;
          }

          const hitConstruct = this.instancesData.construct_indices[globalIdx];
          if (filterToActiveConstruct && hitConstruct !== activeConstruct) {
            continue;
          }

          const blockIndex = this.instancesData.block_indices[globalIdx];
          const xf = this._getConstructTransform(hitConstruct);

          let faceNormal = [0, 1, 0];
          if (hit.face && hit.face.normal) {
            hit.object.getMatrixAt(hit.instanceId, instMat);
            worldInstMat.multiplyMatrices(hit.object.matrixWorld, instMat);
            normalMat.getNormalMatrix(worldInstMat);
            worldNormal
              .copy(hit.face.normal)
              .applyMatrix3(normalMat)
              .normalize();
            if (worldNormal.dot(this.raycaster.ray.direction) > 0) {
              worldNormal.negate();
            }
            const localDir = this._threeDirToConstructLocal(worldNormal, xf);
            faceNormal = snapToCardinalAxis(localDir);
          }

          const localHit = this._threePointToConstructLocal(hit.point, xf);
          const hitPosition = [
            Math.round(localHit[0] - 0.02 * faceNormal[0]),
            Math.round(localHit[1] - 0.02 * faceNormal[1]),
            Math.round(localHit[2] - 0.02 * faceNormal[2]),
          ];
          const snapToHit =
            Boolean(this.editConfig.overwrite) || tool === "box_delete";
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

    return {
      constructIndex: activeConstruct,
      blockIndex: null,
      globalIdx: null,
      hitPosition: voxel,
      placePosition: voxel,
      faceNormal: [0, 1, 0],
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

  _pickAtClientPoint(clientX, clientY) {
    if (!this.instancesData || !this.visibleFlags) {
      return;
    }

    const useMeshes = this._isShowingMeshGroup();
    const pickTargets = useMeshes
      ? this.meshGroup?.children
      : this.boxGroup?.children;
    if (!pickTargets || pickTargets.length === 0) {
      return;
    }

    const rect = this.renderer.domElement.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;

    this.pointerNdc.x = ((clientX - rect.left) / rect.width) * 2 - 1;
    this.pointerNdc.y = -((clientY - rect.top) / rect.height) * 2 + 1;

    this.raycaster.setFromCamera(this.pointerNdc, this.activeCamera);
    const hits = this.raycaster.intersectObjects(pickTargets, false);

    // When unchanged/healthy hull is ghosted, prefer solid flagged/changed blocks along the ray
    // so users can click internals through translucent armor, while still allowing clicks
    // on ghosted blocks when no solid block is hit.
    const preferSolid = Boolean(
      (this.hasDiffStatuses || this.hasLintSeverities) && this.ghostUnchanged
    );
    let solidIdx = null;
    let fallbackGhostIdx = null;

    for (const hit of hits) {
      if (hit.instanceId === undefined || hit.instanceId === null) continue;
      const globalIndices = hit.object?.userData?.globalIndices;
      const candidate = globalIndices
        ? globalIndices[hit.instanceId]
        : hit.instanceId;
      if (
        candidate === undefined ||
        candidate < 0 ||
        candidate >= this.totalCount ||
        this.visibleFlags[candidate] !== 1
      ) {
        continue;
      }

      if (preferSolid) {
        if (!hit.object?.userData?.isGhost) {
          solidIdx = candidate;
          break;
        }
        if (fallbackGhostIdx === null) {
          fallbackGhostIdx = candidate;
        }
      } else {
        solidIdx = candidate;
        break;
      }
    }

    const globalIdx = solidIdx !== null ? solidIdx : fallbackGhostIdx;

    if (globalIdx === null) {
      this.clearSelection(true);
      return;
    }

    this.selectInstance(globalIdx);

    const constructIndex = this.instancesData.construct_indices[globalIdx];
    const blockIndex = this.instancesData.block_indices[globalIdx];
    this.onSelectBlock(constructIndex, blockIndex, globalIdx);
  }

  dispose() {
    this._disposed = true;
    if (this._rafId !== null) {
      cancelAnimationFrame(this._rafId);
      this._rafId = null;
    }
    this._resizeObserver.disconnect();
    this.renderer.domElement.removeEventListener("pointerdown", this._onPointerDown);
    window.removeEventListener("pointerup", this._onPointerUp);
    window.removeEventListener("pointercancel", this._onPointerCancel);
    window.removeEventListener("blur", this._onWindowBlur);
    this.renderer.domElement.removeEventListener("pointermove", this._onPointerMove);
    this.renderer.domElement.removeEventListener("pointerleave", this._onPointerLeave);
    this._clearDynamicScene();
    if (this.selectionHighlight) {
      this.scene.remove(this.selectionHighlight);
      disposeObject3D(this.selectionHighlight);
    }
    this.perspControls.removeEventListener("start", this._onControlsStart);
    this.perspControls.dispose();
    if (this.orthoControls) {
      this.orthoControls.dispose();
    }
    this.renderer.dispose();
    if (this.renderer.domElement.parentNode === this.container) {
      this.container.removeChild(this.renderer.domElement);
    }
  }
}
