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

    // Raycasting & click detection
    this.raycaster = new THREE.Raycaster();
    this.pointerNdc = new THREE.Vector2();
    this._pointerDown = null;
    this._activePointers = new Set();

    this._onPointerDown = this._handlePointerDown.bind(this);
    this._onPointerUp = this._handlePointerUp.bind(this);
    this._onPointerCancel = this._handlePointerCancel.bind(this);
    this.renderer.domElement.addEventListener("pointerdown", this._onPointerDown);
    this.renderer.domElement.addEventListener("pointerup", this._onPointerUp);
    this.renderer.domElement.addEventListener("pointercancel", this._onPointerCancel);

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

  _clearDynamicScene() {
    this._cameraAnim = null;
    this.clearRelatedHighlights();
    this.clearArmorRayIndicators();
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

    this.savedPerspState = null;
    this.frameScene(this.boundsMin, this.boundsMax);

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

    this._pickAtClientPoint(event.clientX, event.clientY);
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
    this.renderer.domElement.removeEventListener("pointerup", this._onPointerUp);
    this.renderer.domElement.removeEventListener("pointercancel", this._onPointerCancel);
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
