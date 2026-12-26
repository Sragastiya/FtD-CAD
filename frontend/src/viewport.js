import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";

const BLOCK_INSET_SCALE = 0.985;
const CLICK_DRAG_THRESHOLD_PX = 5;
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
    this.orthoControls = null;
    this.controls = this.perspControls;

    this._setupLights();
    this._setupSelectionHighlight();

    // Dynamic scene state
    this.boxMesh = null;
    this.meshGroup = null;
    this.meshGroups = [];
    this.globalToGroup = null;
    this.instancesData = null;
    this.originalMatrices = null;
    this.visibleFlags = null;
    this.visibleCount = 0;
    this.totalCount = 0;
    this.renderMode = "mesh"; // "mesh" | "box"
    this.colorMode = "paint";
    this.boundsMin = null;
    this.boundsMax = null;
    this.centerOfMass = null;
    this.selectedInstanceIndex = null;

    this.gridGroup = null;
    this.gridVisible = true;
    this.comGroup = null;
    this.comVisible = false;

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

  _disposeMeshGroup() {
    if (this.meshGroup) {
      this.scene.remove(this.meshGroup);
      disposeObject3D(this.meshGroup);
      this.meshGroup = null;
    }
    this.meshGroups = [];
    this.globalToGroup = null;
  }

  _clearDynamicScene() {
    if (this.boxMesh) {
      this.scene.remove(this.boxMesh);
      disposeObject3D(this.boxMesh);
      this.boxMesh = null;
    }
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
    this.originalMatrices = null;
    this.visibleFlags = null;
    this.visibleCount = 0;
    this.totalCount = 0;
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
    if (this.boxMesh) {
      this.boxMesh.visible = !showMeshes;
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
    this.boundsMin = Array.isArray(summary.bounds_min)
      ? summary.bounds_min.slice(0, 3)
      : [-10, -10, -10];
    this.boundsMax = Array.isArray(summary.bounds_max)
      ? summary.bounds_max.slice(0, 3)
      : [10, 10, 10];
    this.centerOfMass = Array.isArray(summary.center_of_mass)
      ? summary.center_of_mass.slice(0, 3)
      : [0, 0, 0];

    if (count > 0) {
      const geometry = new THREE.BoxGeometry(1, 1, 1);
      const material = new THREE.MeshStandardMaterial({
        color: 0xffffff,
        roughness: 0.65,
        metalness: 0.15,
        vertexColors: false,
      });

      const mesh = new THREE.InstancedMesh(geometry, material, count);
      mesh.frustumCulled = false;

      const originalMatrices = new Float32Array(count * 16);
      const visibleFlags = new Uint8Array(count);
      visibleFlags.fill(1);

      const pos = new THREE.Vector3();
      const quat = new THREE.Quaternion();
      const scale = new THREE.Vector3();
      const mat = new THREE.Matrix4();

      const { centers, extents, quaternions } = instances;

      for (let i = 0; i < count; i += 1) {
        const i3 = i * 3;
        const i4 = i * 4;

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
        mesh.setMatrixAt(i, mat);
        originalMatrices.set(mat.elements, i * 16);
      }

      mesh.instanceMatrix.needsUpdate = true;
      mesh.computeBoundingBox();
      mesh.computeBoundingSphere();

      this.boxMesh = mesh;
      this.originalMatrices = originalMatrices;
      this.visibleFlags = visibleFlags;
      this.scene.add(mesh);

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

    const groupedByGuid = new Map();
    const fallbackIndices = [];

    for (let i = 0; i < count; i += 1) {
      const paletteIdx = meshIndices ? meshIndices[i] : 0;
      const guid =
        paletteIdx > 0 && meshPalette ? meshPalette[paletteIdx] : null;
      const meshData = hasAnchors && guid ? lookupMesh(guid) : null;

      if (meshData && isValidMeshData(meshData)) {
        let list = groupedByGuid.get(guid);
        if (!list) {
          list = [];
          groupedByGuid.set(guid, list);
        }
        list.push(i);
      } else if (meshData && isIntentionalEmptyMesh(meshData)) {
        // Intentionally empty mesh (e.g. Mimic: Empty): keep invisible in Mesh View.
      } else {
        fallbackIndices.push(i);
      }
    }

    const meshGroup = new THREE.Group();
    const meshGroups = [];
    const groupIdxLookup = new Int32Array(count);
    const localIdxLookup = new Int32Array(count);
    groupIdxLookup.fill(-1);
    localIdxLookup.fill(-1);

    const meshMaterial =
      groupedByGuid.size > 0
        ? new THREE.MeshStandardMaterial({
            color: 0xffffff,
            roughness: 0.62,
            metalness: 0.16,
            side: THREE.DoubleSide,
          })
        : null;

    const pos = new THREE.Vector3();
    const quat = new THREE.Quaternion();
    const unitScale = new THREE.Vector3(1, 1, 1);
    const boxScale = new THREE.Vector3();
    const mat = new THREE.Matrix4();

    for (const [guid, indicesList] of groupedByGuid.entries()) {
      const meshData = lookupMesh(guid);
      const groupLen = indicesList.length;
      const groupIndex = meshGroups.length;

      const geometry = new THREE.BufferGeometry();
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

      const instMesh = new THREE.InstancedMesh(geometry, meshMaterial, groupLen);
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

      meshGroup.add(instMesh);
      meshGroups.push({
        mesh: instMesh,
        globalIndices,
        originalMatrices: groupOriginalMatrices,
        meshGuid: guid,
      });
    }

    if (fallbackIndices.length > 0) {
      const groupLen = fallbackIndices.length;
      const groupIndex = meshGroups.length;

      const boxGeometry = new THREE.BoxGeometry(1, 1, 1);
      const boxMaterial = new THREE.MeshStandardMaterial({
        color: 0xffffff,
        roughness: 0.65,
        metalness: 0.15,
        vertexColors: false,
      });

      const fallbackMesh = new THREE.InstancedMesh(
        boxGeometry,
        boxMaterial,
        groupLen
      );
      fallbackMesh.frustumCulled = false;

      const globalIndices = new Int32Array(groupLen);
      const groupOriginalMatrices = new Float32Array(groupLen * 16);

      for (let localIdx = 0; localIdx < groupLen; localIdx += 1) {
        const globalIdx = fallbackIndices[localIdx];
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

      meshGroup.add(fallbackMesh);
      meshGroups.push({
        mesh: fallbackMesh,
        globalIndices,
        originalMatrices: groupOriginalMatrices,
        meshGuid: null,
      });
    }

    this.meshGroup = meshGroup;
    this.meshGroups = meshGroups;
    this.globalToGroup = {
      groupIdx: groupIdxLookup,
      localIdx: localIdxLookup,
    };
    this.scene.add(meshGroup);

    this._applyColorModeToMeshGroups();
    this._applyVisibleFlagsToMeshGroups();
    this._syncRenderModeVisibility();

    return {
      meshGroupCount: groupedByGuid.size,
      fallbackCount: fallbackIndices.length,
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
        this._applyVisibleFlagsToBoxMesh();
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

    const sphereGeo = new THREE.SphereGeometry(radius, 20, 16);
    const sphereMat = new THREE.MeshBasicMaterial({
      color: 0xf59e0b,
      depthTest: false,
      transparent: true,
      opacity: 0.92,
    });
    const sphere = new THREE.Mesh(sphereGeo, sphereMat);
    sphere.renderOrder = 25;
    group.add(sphere);

    const crossVerts = new Float32Array([
      -arm, 0, 0, arm, 0, 0,
      0, -arm, 0, 0, arm, 0,
      0, 0, -arm, 0, 0, arm,
    ]);
    const crossGeo = new THREE.BufferGeometry();
    crossGeo.setAttribute("position", new THREE.BufferAttribute(crossVerts, 3));
    const crossMat = new THREE.LineBasicMaterial({
      color: 0xfef08a,
      depthTest: false,
      transparent: true,
      opacity: 0.95,
    });
    const cross = new THREE.LineSegments(crossGeo, crossMat);
    cross.renderOrder = 26;
    group.add(cross);

    const com = this.centerOfMass || [0, 0, 0];
    ftdToThreeCenter(com[0], com[1], com[2], group.position);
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

  _applyColorModeToMeshGroups() {
    if (this.meshGroups.length === 0 || !this.instancesData) return;
    const colorArray = this._resolveColorArray(this.colorMode);
    if (!colorArray) return;

    const tmpColor = new THREE.Color();
    for (const group of this.meshGroups) {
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

  setColorMode(mode) {
    this.colorMode = mode;
    if (!this.instancesData) return;

    const colorArray = this._resolveColorArray(mode);
    if (!colorArray) return;

    const tmpColor = new THREE.Color();

    if (this.boxMesh) {
      const count = this.totalCount;
      for (let i = 0; i < count; i += 1) {
        const i3 = i * 3;
        tmpColor.setRGB(
          colorArray[i3],
          colorArray[i3 + 1],
          colorArray[i3 + 2],
          THREE.SRGBColorSpace
        );
        this.boxMesh.setColorAt(i, tmpColor);
      }
      if (this.boxMesh.instanceColor) {
        this.boxMesh.instanceColor.needsUpdate = true;
      }
    }

    this._applyColorModeToMeshGroups();
  }

  _applyVisibleFlagsToBoxMesh() {
    if (!this.boxMesh || !this.originalMatrices || !this.visibleFlags) return;
    const count = this.totalCount;
    const matArray = this.boxMesh.instanceMatrix.array;
    const orig = this.originalMatrices;
    const flags = this.visibleFlags;

    for (let i = 0; i < count; i += 1) {
      const offset = i * 16;
      if (flags[i] === 1) {
        matArray.set(orig.subarray(offset, offset + 16), offset);
      } else {
        matArray.set(ZERO_MATRIX_ELEMENTS, offset);
      }
    }

    this.boxMesh.instanceMatrix.needsUpdate = true;
  }

  _applyVisibleFlagsToMeshGroups() {
    if (this.meshGroups.length === 0 || !this.visibleFlags) return;
    const flags = this.visibleFlags;

    for (const group of this.meshGroups) {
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

  applyVisibility(hiddenConstructs, slicePredicate = null) {
    if (
      (!this.boxMesh && this.meshGroups.length === 0) ||
      !this.instancesData ||
      !this.visibleFlags
    ) {
      return { visibleCount: 0, totalCount: 0 };
    }

    const count = this.totalCount;
    const constructIndices = this.instancesData.construct_indices;
    const flags = this.visibleFlags;
    const hasHidden = hiddenConstructs && hiddenConstructs.size > 0;

    let visibleCount = 0;

    for (let i = 0; i < count; i += 1) {
      const constructHidden =
        hasHidden && hiddenConstructs.has(constructIndices[i]);
      const sliceVisible = !slicePredicate || slicePredicate(i);
      if (!constructHidden && sliceVisible) {
        flags[i] = 1;
        visibleCount += 1;
      } else {
        flags[i] = 0;
      }
    }

    if (this._isShowingMeshGroup()) {
      this._applyVisibleFlagsToMeshGroups();
    } else {
      this._applyVisibleFlagsToBoxMesh();
    }

    this.visibleCount = visibleCount;

    if (this.selectedInstanceIndex !== null) {
      this.selectionHighlight.visible = flags[this.selectedInstanceIndex] === 1;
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
    if (!useMeshes && !this.boxMesh) {
      return;
    }

    const rect = this.renderer.domElement.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;

    this.pointerNdc.x = ((clientX - rect.left) / rect.width) * 2 - 1;
    this.pointerNdc.y = -((clientY - rect.top) / rect.height) * 2 + 1;

    this.raycaster.setFromCamera(this.pointerNdc, this.activeCamera);
    const hits = useMeshes
      ? this.raycaster.intersectObjects(this.meshGroup.children, false)
      : this.raycaster.intersectObject(this.boxMesh, false);

    let globalIdx = null;
    for (const hit of hits) {
      if (hit.instanceId === undefined || hit.instanceId === null) continue;
      const globalIndices = hit.object?.userData?.globalIndices;
      const candidate = globalIndices
        ? globalIndices[hit.instanceId]
        : hit.instanceId;
      if (
        candidate !== undefined &&
        candidate >= 0 &&
        candidate < this.totalCount &&
        this.visibleFlags[candidate] === 1
      ) {
        globalIdx = candidate;
        break;
      }
    }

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
