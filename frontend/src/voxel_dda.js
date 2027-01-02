/**
 * Zero-dependency Amanatides-Woo 3D Voxel DDA spatial index and raymarcher
 * for From The Depths constructs (main hull + rotated sub-constructs).
 *
 * Coordinate conventions (locked to tier1-contract.md & viewport.js):
 *   FtD -> Three:   x_three = -x_ftd, y_three = y_ftd, z_three = z_ftd
 *   Three -> FtD:   x_ftd = -x_three, y_ftd = y_three, z_ftd = z_three
 *   Construct local -> FtD world: p_world = cPos + rotate(cQuat, p_local)
 *   Inverse:                      p_local = rotate(conj(cQuat), p_world - cPos)
 *
 * Each integer voxel (vx, vy, vz) in construct-local FtD space occupies the
 * unit cube [vx - 0.5, vx + 0.5] x [vy - 0.5, vy + 0.5] x [vz - 0.5, vz + 0.5].
 */

import { clipRayIntervalAgainstPlanes } from "./cutaway.js";

const CHUNK_DIM = 16;
const CHUNK_VOLUME = CHUNK_DIM * CHUNK_DIM * CHUNK_DIM; // 4096
const KEY_BIAS = 32768;
const KEY_STRIDE = 65536;
const MAX_BLOCK_SPAN = 64; // Guard against malformed huge extents

function packKey3(x, y, z) {
  if (
    x >= -KEY_BIAS &&
    x < KEY_BIAS &&
    y >= -KEY_BIAS &&
    y < KEY_BIAS &&
    z >= -KEY_BIAS &&
    z < KEY_BIAS
  ) {
    return ((x + KEY_BIAS) * KEY_STRIDE + (y + KEY_BIAS)) * KEY_STRIDE + (z + KEY_BIAS);
  }
  return `${x},${y},${z}`;
}

function quatNormalize(q) {
  const x = Number(q?.[0]) || 0;
  const y = Number(q?.[1]) || 0;
  const z = Number(q?.[2]) || 0;
  const w = Number.isFinite(Number(q?.[3])) ? Number(q[3]) : 1;
  const norm = Math.hypot(x, y, z, w);
  if (norm <= 1e-12) return [0, 0, 0, 1];
  const inv = 1 / norm;
  return [x * inv, y * inv, z * inv, w * inv];
}

function quatConjugate(q) {
  return [-q[0], -q[1], -q[2], q[3]];
}

function quatMul(a, b) {
  const ax = a[0], ay = a[1], az = a[2], aw = a[3];
  const bx = b[0], by = b[1], bz = b[2], bw = b[3];
  return quatNormalize([
    aw * bx + ax * bw + ay * bz - az * by,
    aw * by - ax * bz + ay * bw + az * bx,
    aw * bz + ax * by - ay * bx + az * bw,
    aw * bw - ax * bx - ay * by - az * bz,
  ]);
}

function quatRotateVec(q, vx, vy, vz) {
  const qx = q[0], qy = q[1], qz = q[2], qw = q[3];
  const tx = 2 * (qy * vz - qz * vy);
  const ty = 2 * (qz * vx - qx * vz);
  const tz = 2 * (qx * vy - qy * vx);
  return [
    vx + qw * tx + (qy * tz - qz * ty),
    vy + qw * ty + (qz * tx - qx * tz),
    vz + qw * tz + (qx * ty - qy * tx),
  ];
}

function isIdentityTransform(pos, quat) {
  return (
    Math.abs(pos[0]) < 1e-7 &&
    Math.abs(pos[1]) < 1e-7 &&
    Math.abs(pos[2]) < 1e-7 &&
    Math.abs(quat[0]) < 1e-7 &&
    Math.abs(quat[1]) < 1e-7 &&
    Math.abs(quat[2]) < 1e-7 &&
    Math.abs(Math.abs(quat[3]) - 1) < 1e-7
  );
}

function snapCardinalNormal(dx, dy, dz) {
  const ax = Math.abs(dx);
  const ay = Math.abs(dy);
  const az = Math.abs(dz);
  if (ax >= ay && ax >= az) {
    return [dx >= 0 ? 1 : -1, 0, 0];
  }
  if (ay >= ax && ay >= az) {
    return [0, dy >= 0 ? 1 : -1, 0];
  }
  return [0, 0, dz >= 0 ? 1 : -1];
}

function createConstructRecord(cIdx, worldPos, worldQuat) {
  const normQ = quatNormalize(worldQuat);
  const pos = [
    Number(worldPos?.[0]) || 0,
    Number(worldPos?.[1]) || 0,
    Number(worldPos?.[2]) || 0,
  ];
  return {
    cIdx,
    worldPos: pos,
    worldQuat: normQ,
    invWorldQuat: quatConjugate(normQ),
    isIdentity: isIdentityTransform(pos, normQ),
    chunks: new Map(),
    overflow: new Map(),
    blockCount: 0,
    minVx: Infinity,
    minVy: Infinity,
    minVz: Infinity,
    maxVx: -Infinity,
    maxVy: -Infinity,
    maxVz: -Infinity,
    aabbMinX: Infinity,
    aabbMinY: Infinity,
    aabbMinZ: Infinity,
    aabbMaxX: -Infinity,
    aabbMaxY: -Infinity,
    aabbMaxZ: -Infinity,
  };
}

function extractVec3(v) {
  if (Array.isArray(v) || ArrayBuffer.isView(v)) {
    return [Number(v[0]) || 0, Number(v[1]) || 0, Number(v[2]) || 0];
  }
  return [Number(v?.x) || 0, Number(v?.y) || 0, Number(v?.z) || 0];
}

export class VoxelRayIndex {
  constructor() {
    this.constructs = new Map(); // cIdx -> ConstructRecord
    this._slotCap = 0;
    this._slotConstruct = new Int32Array(0);
    this._slotBoxes = new Int32Array(0); // [minVx, minVy, minVz, maxVx, maxVy, maxVz] * cap
  }

  clear() {
    this.constructs.clear();
    this._slotCap = 0;
    this._slotConstruct = new Int32Array(0);
    this._slotBoxes = new Int32Array(0);
  }

  _ensureSlotCap(neededCap) {
    if (neededCap <= this._slotCap) return;
    const nextCap = Math.max(neededCap, Math.ceil(this._slotCap * 1.35) + 256);
    const nextConstruct = new Int32Array(nextCap);
    nextConstruct.fill(-1);
    if (this._slotCap > 0) {
      nextConstruct.set(this._slotConstruct);
    }
    const nextBoxes = new Int32Array(nextCap * 6);
    if (this._slotCap > 0) {
      nextBoxes.set(this._slotBoxes);
    }
    this._slotCap = nextCap;
    this._slotConstruct = nextConstruct;
    this._slotBoxes = nextBoxes;
  }

  setConstructs(constructsList) {
    const list = Array.isArray(constructsList) ? constructsList : [];
    const computed = new Map();

    for (let i = 0; i < list.length; i += 1) {
      const c = list[i];
      if (!c || typeof c.index !== "number") continue;

      let worldPos;
      let worldQuat;
      if (
        Array.isArray(c.world_position) &&
        c.world_position.length >= 3 &&
        Array.isArray(c.world_rotation) &&
        c.world_rotation.length >= 4
      ) {
        worldPos = [
          Number(c.world_position[0]) || 0,
          Number(c.world_position[1]) || 0,
          Number(c.world_position[2]) || 0,
        ];
        worldQuat = quatNormalize(c.world_rotation);
      } else {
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
            ? quatNormalize(c.local_rotation)
            : [0, 0, 0, 1];
        const parent =
          c.parent_index !== null && c.parent_index !== undefined
            ? computed.get(c.parent_index)
            : null;
        if (parent) {
          const rot = quatRotateVec(parent.worldQuat, lp[0], lp[1], lp[2]);
          worldPos = [
            parent.worldPos[0] + rot[0],
            parent.worldPos[1] + rot[1],
            parent.worldPos[2] + rot[2],
          ];
          worldQuat = quatMul(parent.worldQuat, lr);
        } else {
          worldPos = lp;
          worldQuat = lr;
        }
      }

      computed.set(c.index, { worldPos, worldQuat });
      const existing = this.constructs.get(c.index);
      if (existing) {
        existing.worldPos = worldPos;
        existing.worldQuat = worldQuat;
        existing.invWorldQuat = quatConjugate(worldQuat);
        existing.isIdentity = isIdentityTransform(worldPos, worldQuat);
      } else {
        this.constructs.set(c.index, createConstructRecord(c.index, worldPos, worldQuat));
      }
    }
  }

  _getOrCreateConstruct(cIdx) {
    let rec = this.constructs.get(cIdx);
    if (!rec) {
      rec = createConstructRecord(cIdx, [0, 0, 0], [0, 0, 0, 1]);
      this.constructs.set(cIdx, rec);
    }
    return rec;
  }

  _insertSlotRaw(slotId, cIdx, cx, cy, cz, ex, ey, ez, qx, qy, qz, qw) {
    if (!Number.isInteger(slotId) || slotId < 0) return;
    if (
      !Number.isFinite(cx) ||
      !Number.isFinite(cy) ||
      !Number.isFinite(cz) ||
      !Number.isFinite(ex) ||
      !Number.isFinite(ey) ||
      !Number.isFinite(ez)
    ) {
      return;
    }

    this._ensureSlotCap(slotId + 1);
    if (this._slotConstruct[slotId] !== -1) {
      this.removeInstance(slotId);
    }

    const rec = this._getOrCreateConstruct(cIdx);

    // Transform world center into construct-local FtD space
    let lx, ly, lz;
    if (rec.isIdentity) {
      lx = cx;
      ly = cy;
      lz = cz;
    } else {
      const rx = cx - rec.worldPos[0];
      const ry = cy - rec.worldPos[1];
      const rz = cz - rec.worldPos[2];
      const iq = rec.invWorldQuat;
      const iqx = iq[0], iqy = iq[1], iqz = iq[2], iqw = iq[3];
      const tx = 2 * (iqy * rz - iqz * ry);
      const ty = 2 * (iqz * rx - iqx * rz);
      const tz = 2 * (iqx * ry - iqy * rx);
      lx = rx + iqw * tx + (iqy * tz - iqz * ty);
      ly = ry + iqw * ty + (iqz * tx - iqx * tz);
      lz = rz + iqw * tz + (iqx * ty - iqy * tx);
    }

    const ax = Math.abs(ex);
    const ay = Math.abs(ey);
    const az = Math.abs(ez);

    let minVx, maxVx, minVy, maxVy, minVz, maxVz;

    // Fast path for standard 1x1x1 blocks (no quaternion rotation needed)
    if (ax <= 1.01 && ay <= 1.01 && az <= 1.01) {
      minVx = maxVx = Math.round(lx);
      minVy = maxVy = Math.round(ly);
      minVz = maxVz = Math.round(lz);
    } else {
      // Compute local quaternion q_local = invWorldQuat * q_world
      let lqx, lqy, lqz, lqw;
      if (rec.isIdentity) {
        lqx = qx;
        lqy = qy;
        lqz = qz;
        lqw = qw;
      } else {
        const iq = rec.invWorldQuat;
        const a0 = iq[0], a1 = iq[1], a2 = iq[2], a3 = iq[3];
        lqx = a3 * qx + a0 * qw + a1 * qz - a2 * qy;
        lqy = a3 * qy - a0 * qz + a1 * qw + a2 * qx;
        lqz = a3 * qz + a0 * qy - a1 * qx + a2 * qw;
        lqw = a3 * qw - a0 * qx - a1 * qy - a2 * qz;
      }

      const qLen = Math.hypot(lqx, lqy, lqz, lqw);
      if (qLen > 1e-12) {
        const inv = 1 / qLen;
        lqx *= inv;
        lqy *= inv;
        lqz *= inv;
        lqw *= inv;
      } else {
        lqx = 0;
        lqy = 0;
        lqz = 0;
        lqw = 1;
      }

      const hx = ax * 0.5;
      const hy = ay * 0.5;
      const hz = az * 0.5;

      const m00 = 1 - 2 * (lqy * lqy + lqz * lqz);
      const m01 = 2 * (lqx * lqy - lqz * lqw);
      const m02 = 2 * (lqx * lqz + lqy * lqw);
      const m10 = 2 * (lqx * lqy + lqz * lqw);
      const m11 = 1 - 2 * (lqx * lqx + lqz * lqz);
      const m12 = 2 * (lqy * lqz - lqx * lqw);
      const m20 = 2 * (lqx * lqz - lqy * lqw);
      const m21 = 2 * (lqy * lqz + lqx * lqw);
      const m22 = 1 - 2 * (lqx * lqx + lqy * lqy);

      const rx = Math.abs(m00) * hx + Math.abs(m01) * hy + Math.abs(m02) * hz;
      const ry = Math.abs(m10) * hx + Math.abs(m11) * hy + Math.abs(m12) * hz;
      const rz = Math.abs(m20) * hx + Math.abs(m21) * hy + Math.abs(m22) * hz;

      minVx = Math.floor(lx - rx + 0.5 + 1e-4);
      maxVx = Math.ceil(lx + rx - 0.5 - 1e-4);
      minVy = Math.floor(ly - ry + 0.5 + 1e-4);
      maxVy = Math.ceil(ly + ry - 0.5 - 1e-4);
      minVz = Math.floor(lz - rz + 0.5 + 1e-4);
      maxVz = Math.ceil(lz + rz - 0.5 - 1e-4);

      if (maxVx < minVx) minVx = maxVx = Math.round(lx);
      if (maxVy < minVy) minVy = maxVy = Math.round(ly);
      if (maxVz < minVz) minVz = maxVz = Math.round(lz);

      if (maxVx - minVx > MAX_BLOCK_SPAN) maxVx = minVx + MAX_BLOCK_SPAN;
      if (maxVy - minVy > MAX_BLOCK_SPAN) maxVy = minVy + MAX_BLOCK_SPAN;
      if (maxVz - minVz > MAX_BLOCK_SPAN) maxVz = minVz + MAX_BLOCK_SPAN;
    }

    this._slotConstruct[slotId] = cIdx;
    const b6 = slotId * 6;
    this._slotBoxes[b6] = minVx;
    this._slotBoxes[b6 + 1] = minVy;
    this._slotBoxes[b6 + 2] = minVz;
    this._slotBoxes[b6 + 3] = maxVx;
    this._slotBoxes[b6 + 4] = maxVy;
    this._slotBoxes[b6 + 5] = maxVz;

    // Expand construct local AABB (voxel box spans [v - 0.5, v + 0.5])
    if (minVx < rec.minVx) {
      rec.minVx = minVx;
      rec.aabbMinX = minVx - 0.5;
    }
    if (minVy < rec.minVy) {
      rec.minVy = minVy;
      rec.aabbMinY = minVy - 0.5;
    }
    if (minVz < rec.minVz) {
      rec.minVz = minVz;
      rec.aabbMinZ = minVz - 0.5;
    }
    if (maxVx > rec.maxVx) {
      rec.maxVx = maxVx;
      rec.aabbMaxX = maxVx + 0.5;
    }
    if (maxVy > rec.maxVy) {
      rec.maxVy = maxVy;
      rec.aabbMaxY = maxVy + 0.5;
    }
    if (maxVz > rec.maxVz) {
      rec.maxVz = maxVz;
      rec.aabbMaxZ = maxVz + 0.5;
    }

    const chunks = rec.chunks;
    const overflow = rec.overflow;
    const encoded = slotId + 1;

    // Fast path for single-voxel blocks
    if (minVx === maxVx && minVy === maxVy && minVz === maxVz) {
      const cKey = packKey3(minVx >> 4, minVy >> 4, minVz >> 4);
      let chunk = chunks.get(cKey);
      if (!chunk) {
        chunk = new Int32Array(CHUNK_VOLUME);
        chunks.set(cKey, chunk);
      }
      const localIdx = ((minVx & 15) << 8) | ((minVy & 15) << 4) | (minVz & 15);
      const existing = chunk[localIdx];
      if (existing === 0) {
        chunk[localIdx] = encoded;
      } else if (existing !== encoded) {
        const vKey = packKey3(minVx, minVy, minVz);
        let list = overflow.get(vKey);
        if (!list) {
          overflow.set(vKey, [slotId]);
        } else if (!list.includes(slotId)) {
          list.push(slotId);
        }
      }
    } else {
      for (let vx = minVx; vx <= maxVx; vx += 1) {
        const cxChunk = vx >> 4;
        const lxBit = (vx & 15) << 8;
        for (let vy = minVy; vy <= maxVy; vy += 1) {
          const cyChunk = vy >> 4;
          const lxyBit = lxBit | ((vy & 15) << 4);
          for (let vz = minVz; vz <= maxVz; vz += 1) {
            const cKey = packKey3(cxChunk, cyChunk, vz >> 4);
            let chunk = chunks.get(cKey);
            if (!chunk) {
              chunk = new Int32Array(CHUNK_VOLUME);
              chunks.set(cKey, chunk);
            }
            const localIdx = lxyBit | (vz & 15);
            const existing = chunk[localIdx];
            if (existing === 0) {
              chunk[localIdx] = encoded;
            } else if (existing !== encoded) {
              const vKey = packKey3(vx, vy, vz);
              let list = overflow.get(vKey);
              if (!list) {
                overflow.set(vKey, [slotId]);
              } else if (!list.includes(slotId)) {
                list.push(slotId);
              }
            }
          }
        }
      }
    }

    rec.blockCount += 1;
  }

  /**
   * O(1) lookup for a visible block slot occupying integer local voxel (vx, vy, vz)
   * on the given construct (handles multi-voxel footprints and overlap overflow).
   */
  getSlotAtVoxel(constructIndex, vx, vy, vz, { visibleFlags = null } = {}) {
    const rec = this.constructs.get(constructIndex);
    if (!rec || rec.blockCount <= 0) return -1;
    if (
      typeof vx !== "number" ||
      typeof vy !== "number" ||
      typeof vz !== "number" ||
      !Number.isFinite(vx) ||
      !Number.isFinite(vy) ||
      !Number.isFinite(vz)
    ) {
      return -1;
    }
    const ix = Math.round(vx);
    const iy = Math.round(vy);
    const iz = Math.round(vz);
    const cKey = packKey3(ix >> 4, iy >> 4, iz >> 4);
    const chunk = rec.chunks.get(cKey);
    if (!chunk) return -1;

    const localIdx = ((ix & 15) << 8) | ((iy & 15) << 4) | (iz & 15);
    const encoded = chunk[localIdx];
    if (encoded === 0) return -1;

    const firstSlot = encoded - 1;
    if (!visibleFlags || visibleFlags[firstSlot] === 1) {
      return firstSlot;
    }

    if (rec.overflow.size > 0) {
      const extra = rec.overflow.get(packKey3(ix, iy, iz));
      if (extra) {
        for (let i = 0; i < extra.length; i += 1) {
          const s = extra[i];
          if (!visibleFlags || visibleFlags[s] === 1) {
            return s;
          }
        }
      }
    }
    return -1;
  }

  /**
   * Populate the spatial index from a full scene's constructs and instances.
   * Supports both raw scene `instances` payloads (with optional `instance_indices`)
   * and slot-indexed typed-array scenes (when `slotCapacity` + `aliveFlags` are passed).
   */
  buildFromScene(constructs, instances) {
    this.clear();
    this.setConstructs(constructs);
    if (!instances) return;

    const centers = instances.centers;
    const extents = instances.extents;
    const quaternions = instances.quaternions;
    const constructIndices = instances.construct_indices;
    if (!centers || !extents || !quaternions || !constructIndices) return;

    // Support slot-indexed SoA layout directly if aliveFlags is provided
    if (instances.aliveFlags && Number.isInteger(instances.slotCapacity)) {
      const slotCap = instances.slotCapacity;
      const alive = instances.aliveFlags;
      this._ensureSlotCap(slotCap);
      for (let slotId = 0; slotId < slotCap; slotId += 1) {
        if (alive[slotId] !== 1) continue;
        const i3 = slotId * 3;
        const i4 = slotId * 4;
        this._insertSlotRaw(
          slotId,
          constructIndices[slotId],
          centers[i3],
          centers[i3 + 1],
          centers[i3 + 2],
          extents[i3],
          extents[i3 + 1],
          extents[i3 + 2],
          quaternions[i4],
          quaternions[i4 + 1],
          quaternions[i4 + 2],
          quaternions[i4 + 3]
        );
      }
      return;
    }

    const count = instances.count ?? 0;
    if (count <= 0) return;

    const instIndices =
      instances.instance_indices && instances.instance_indices.length >= count
        ? instances.instance_indices
        : null;

    let maxSlot = count;
    if (instIndices) {
      for (let i = 0; i < count; i += 1) {
        const s = instIndices[i];
        if (s + 1 > maxSlot) maxSlot = s + 1;
      }
    }
    this._ensureSlotCap(maxSlot);

    for (let i = 0; i < count; i += 1) {
      const slotId = instIndices ? instIndices[i] : i;
      const i3 = i * 3;
      const i4 = i * 4;
      this._insertSlotRaw(
        slotId,
        constructIndices[i],
        centers[i3],
        centers[i3 + 1],
        centers[i3 + 2],
        extents[i3],
        extents[i3 + 1],
        extents[i3 + 2],
        quaternions[i4],
        quaternions[i4 + 1],
        quaternions[i4 + 2],
        quaternions[i4 + 3]
      );
    }
  }

  addInstance(slotId, cIdx, center, extents, quat) {
    this._insertSlotRaw(
      slotId,
      cIdx,
      center[0],
      center[1],
      center[2],
      extents[0],
      extents[1],
      extents[2],
      quat[0],
      quat[1],
      quat[2],
      quat[3]
    );
  }

  removeInstance(slotId) {
    if (!Number.isInteger(slotId) || slotId < 0 || slotId >= this._slotCap) {
      return;
    }
    const cIdx = this._slotConstruct[slotId];
    if (cIdx === -1) return;

    const rec = this.constructs.get(cIdx);
    const b6 = slotId * 6;
    const minVx = this._slotBoxes[b6];
    const minVy = this._slotBoxes[b6 + 1];
    const minVz = this._slotBoxes[b6 + 2];
    const maxVx = this._slotBoxes[b6 + 3];
    const maxVy = this._slotBoxes[b6 + 4];
    const maxVz = this._slotBoxes[b6 + 5];

    this._slotConstruct[slotId] = -1;
    if (!rec) return;

    const chunks = rec.chunks;
    const overflow = rec.overflow;
    const encoded = slotId + 1;

    for (let vx = minVx; vx <= maxVx; vx += 1) {
      const cxChunk = vx >> 4;
      const lxBit = (vx & 15) << 8;
      for (let vy = minVy; vy <= maxVy; vy += 1) {
        const cyChunk = vy >> 4;
        const lxyBit = lxBit | ((vy & 15) << 4);
        for (let vz = minVz; vz <= maxVz; vz += 1) {
          const cKey = packKey3(cxChunk, cyChunk, vz >> 4);
          const chunk = chunks.get(cKey);
          if (!chunk) continue;
          const localIdx = lxyBit | (vz & 15);
          if (chunk[localIdx] === encoded) {
            if (overflow.size > 0) {
              const vKey = packKey3(vx, vy, vz);
              const list = overflow.get(vKey);
              if (list && list.length > 0) {
                chunk[localIdx] = list.pop() + 1;
                if (list.length === 0) overflow.delete(vKey);
              } else {
                chunk[localIdx] = 0;
              }
            } else {
              chunk[localIdx] = 0;
            }
          } else if (overflow.size > 0) {
            const vKey = packKey3(vx, vy, vz);
            const list = overflow.get(vKey);
            if (list) {
              const idx = list.indexOf(slotId);
              if (idx !== -1) {
                const last = list.pop();
                if (idx < list.length) {
                  list[idx] = last;
                }
                if (list.length === 0) overflow.delete(vKey);
              }
            }
          }
        }
      }
    }

    rec.blockCount = Math.max(0, rec.blockCount - 1);
  }

  updateInstance(slotId, cIdx, center, extents, quat) {
    this.removeInstance(slotId);
    this.addInstance(slotId, cIdx, center, extents, quat);
  }

  /**
   * Cast a Three.js world-space ray through all eligible constructs using
   * exact Amanatides-Woo 3D Voxel DDA traversal.
   *
   * @param {number[]|{x:number,y:number,z:number}} rayOriginThree
   * @param {number[]|{x:number,y:number,z:number}} rayDirThree
   * @param {object} options
   * @returns {{
   *   slotId: number,
   *   constructIndex: number,
   *   hitVoxel: number[],
   *   faceNormal: number[],
   *   distance: number,
   *   isGhost: boolean
   * } | null}
   */
  raycast(rayOriginThree, rayDirThree, options = {}) {
    if (this.constructs.size === 0) return null;

    const origT = extractVec3(rayOriginThree);
    const dirT = extractVec3(rayDirThree);

    // Three.js -> FtD world coordinates: x_ftd = -x_three, y_ftd = y_three, z_ftd = z_three
    const origFtdX = -origT[0];
    const origFtdY = origT[1];
    const origFtdZ = origT[2];

    let dirFtdX = -dirT[0];
    let dirFtdY = dirT[1];
    let dirFtdZ = dirT[2];
    const dirLen = Math.hypot(dirFtdX, dirFtdY, dirFtdZ);
    if (dirLen <= 1e-12) return null;
    const invDirLen = 1 / dirLen;
    dirFtdX *= invDirLen;
    dirFtdY *= invDirLen;
    dirFtdZ *= invDirLen;

    const visibleFlags = options.visibleFlags || null;
    const ghostFlags = options.ghostFlags || null;
    const activeConstructIndex = options.activeConstructIndex;
    const filterToActiveConstruct = Boolean(options.filterToActiveConstruct);
    const constructVisibility = options.constructVisibility || null;
    const hiddenConstructs = options.hiddenConstructs || null;
    const clipPlanes =
      Array.isArray(options.clipPlanes) && options.clipPlanes.length > 0
        ? options.clipPlanes
        : null;
    const worldOriginFtd = clipPlanes ? [origFtdX, origFtdY, origFtdZ] : null;
    const worldDirFtd = clipPlanes ? [dirFtdX, dirFtdY, dirFtdZ] : null;

    let bestSolid = null;
    let bestGhost = null;

    for (const [cIdx, rec] of this.constructs.entries()) {
      if (rec.blockCount <= 0) continue;
      if (filterToActiveConstruct && cIdx !== activeConstructIndex) continue;
      if (hiddenConstructs && hiddenConstructs.has(cIdx)) continue;
      if (constructVisibility) {
        if (typeof constructVisibility === "function") {
          if (!constructVisibility(cIdx)) continue;
        } else if (constructVisibility instanceof Map) {
          if (constructVisibility.get(cIdx) === false) continue;
        } else if (constructVisibility instanceof Set) {
          if (!constructVisibility.has(cIdx)) continue;
        } else if (constructVisibility[cIdx] === false) {
          continue;
        }
      }

      // Transform ray into construct-local FtD grid space
      let roX, roY, roZ, rdX, rdY, rdZ;
      if (rec.isIdentity) {
        roX = origFtdX;
        roY = origFtdY;
        roZ = origFtdZ;
        rdX = dirFtdX;
        rdY = dirFtdY;
        rdZ = dirFtdZ;
      } else {
        const ro = quatRotateVec(
          rec.invWorldQuat,
          origFtdX - rec.worldPos[0],
          origFtdY - rec.worldPos[1],
          origFtdZ - rec.worldPos[2]
        );
        const rd = quatRotateVec(rec.invWorldQuat, dirFtdX, dirFtdY, dirFtdZ);
        roX = ro[0];
        roY = ro[1];
        roZ = ro[2];
        rdX = rd[0];
        rdY = rd[1];
        rdZ = rd[2];
      }

      // Ray vs Construct Local AABB slab test (tracking exact entry face normal)
      let tMin = -Infinity;
      let tMax = Infinity;
      let enterAxis = -1;
      let enterSign = 0;

      // X slab
      if (Math.abs(rdX) < 1e-12) {
        if (roX < rec.aabbMinX || roX > rec.aabbMaxX) continue;
      } else {
        const invD = 1 / rdX;
        let t1 = (rec.aabbMinX - roX) * invD;
        let t2 = (rec.aabbMaxX - roX) * invD;
        let sign = -1;
        if (t1 > t2) {
          const tmp = t1; t1 = t2; t2 = tmp;
          sign = 1;
        }
        if (t1 > tMin) {
          tMin = t1;
          enterAxis = 0;
          enterSign = sign;
        }
        if (t2 < tMax) tMax = t2;
        if (tMin > tMax) continue;
      }

      // Y slab
      if (Math.abs(rdY) < 1e-12) {
        if (roY < rec.aabbMinY || roY > rec.aabbMaxY) continue;
      } else {
        const invD = 1 / rdY;
        let t1 = (rec.aabbMinY - roY) * invD;
        let t2 = (rec.aabbMaxY - roY) * invD;
        let sign = -1;
        if (t1 > t2) {
          const tmp = t1; t1 = t2; t2 = tmp;
          sign = 1;
        }
        if (t1 > tMin) {
          tMin = t1;
          enterAxis = 1;
          enterSign = sign;
        }
        if (t2 < tMax) tMax = t2;
        if (tMin > tMax) continue;
      }

      // Z slab
      if (Math.abs(rdZ) < 1e-12) {
        if (roZ < rec.aabbMinZ || roZ > rec.aabbMaxZ) continue;
      } else {
        const invD = 1 / rdZ;
        let t1 = (rec.aabbMinZ - roZ) * invD;
        let t2 = (rec.aabbMaxZ - roZ) * invD;
        let sign = -1;
        if (t1 > t2) {
          const tmp = t1; t1 = t2; t2 = tmp;
          sign = 1;
        }
        if (t1 > tMin) {
          tMin = t1;
          enterAxis = 2;
          enterSign = sign;
        }
        if (t2 < tMax) tMax = t2;
        if (tMin > tMax) continue;
      }

      let clippedMin = false;
      let clippedMax = false;
      let clipEntryNormalLocal = null;

      if (clipPlanes) {
        const clipped = clipRayIntervalAgainstPlanes(
          worldOriginFtd,
          worldDirFtd,
          tMin,
          tMax,
          clipPlanes
        );
        if (!clipped) continue;
        const nextTMin = clipped[0];
        const nextTMax = clipped[1];
        if (nextTMin > tMin + 1e-12) {
          clippedMin = true;
        }
        if (nextTMax < tMax - 1e-12) {
          clippedMax = true;
        }
        tMin = nextTMin;
        tMax = nextTMax;
      }

      if (tMax < 0) continue;

      const tStart = tMin > 0 ? tMin : 0;
      if (clipPlanes && tMax - tStart <= 1e-6) continue;
      if (bestSolid !== null && tStart >= bestSolid.distance) continue;

      if (clippedMin && tMin >= 0 && clipPlanes) {
        let bestPlane = null;
        let bestPlaneErr = Infinity;
        const hx = origFtdX + dirFtdX * tMin;
        const hy = origFtdY + dirFtdY * tMin;
        const hz = origFtdZ + dirFtdZ * tMin;
        for (let p = 0; p < clipPlanes.length; p += 1) {
          const pl = clipPlanes[p];
          if (!pl || !Array.isArray(pl.normal) || pl.normal.length < 3) continue;
          const denom =
            pl.normal[0] * dirFtdX +
            pl.normal[1] * dirFtdY +
            pl.normal[2] * dirFtdZ;
          if (denom <= 1e-12) continue;
          const err = Math.abs(
            pl.normal[0] * hx + pl.normal[1] * hy + pl.normal[2] * hz + pl.constant
          );
          if (err < bestPlaneErr) {
            bestPlaneErr = err;
            bestPlane = pl;
          }
        }
        if (bestPlane) {
          const outX = -bestPlane.normal[0];
          const outY = -bestPlane.normal[1];
          const outZ = -bestPlane.normal[2];
          if (rec.isIdentity) {
            clipEntryNormalLocal = snapCardinalNormal(outX, outY, outZ);
          } else {
            const locN = quatRotateVec(rec.invWorldQuat, outX, outY, outZ);
            clipEntryNormalLocal = snapCardinalNormal(locN[0], locN[1], locN[2]);
          }
        }
      }

      // Starting point inside construct local AABB (handle tMin === 0 boundary starts too)
      const boundaryEntry = tMin >= 0;
      const tSample = boundaryEntry
        ? tStart + Math.min(1e-5, Math.max(0, (tMax - tStart) * 0.5))
        : 0;
      let px = roX + rdX * tSample;
      let py = roY + rdY * tSample;
      let pz = roZ + rdZ * tSample;
      if (boundaryEntry) {
        if (px < rec.aabbMinX + 1e-6) px = rec.aabbMinX + 1e-6;
        else if (px > rec.aabbMaxX - 1e-6) px = rec.aabbMaxX - 1e-6;
        if (py < rec.aabbMinY + 1e-6) py = rec.aabbMinY + 1e-6;
        else if (py > rec.aabbMaxY - 1e-6) py = rec.aabbMaxY - 1e-6;
        if (pz < rec.aabbMinZ + 1e-6) pz = rec.aabbMinZ + 1e-6;
        else if (pz > rec.aabbMaxZ - 1e-6) pz = rec.aabbMaxZ - 1e-6;
      }

      let vx = Math.floor(px + 0.5);
      let vy = Math.floor(py + 0.5);
      let vz = Math.floor(pz + 0.5);

      let nx = 0;
      let ny = 0;
      let nz = 0;
      if (clipEntryNormalLocal) {
        nx = clipEntryNormalLocal[0];
        ny = clipEntryNormalLocal[1];
        nz = clipEntryNormalLocal[2];
      } else if (boundaryEntry && enterAxis !== -1) {
        if (enterAxis === 0) nx = enterSign;
        else if (enterAxis === 1) ny = enterSign;
        else nz = enterSign;
      } else {
        const sn = snapCardinalNormal(-rdX, -rdY, -rdZ);
        nx = sn[0];
        ny = sn[1];
        nz = sn[2];
      }

      const stepX = rdX > 1e-12 ? 1 : rdX < -1e-12 ? -1 : 0;
      const stepY = rdY > 1e-12 ? 1 : rdY < -1e-12 ? -1 : 0;
      const stepZ = rdZ > 1e-12 ? 1 : rdZ < -1e-12 ? -1 : 0;

      const tDeltaX = stepX !== 0 ? Math.abs(1 / rdX) : Infinity;
      const tDeltaY = stepY !== 0 ? Math.abs(1 / rdY) : Infinity;
      const tDeltaZ = stepZ !== 0 ? Math.abs(1 / rdZ) : Infinity;

      let tMaxX =
        stepX !== 0 ? ((vx + (stepX > 0 ? 0.5 : -0.5)) - roX) / rdX : Infinity;
      let tMaxY =
        stepY !== 0 ? ((vy + (stepY > 0 ? 0.5 : -0.5)) - roY) / rdY : Infinity;
      let tMaxZ =
        stepZ !== 0 ? ((vz + (stepZ > 0 ? 0.5 : -0.5)) - roZ) / rdZ : Infinity;

      let tCurrent = tStart;
      const maxSteps =
        (rec.maxVx - rec.minVx + 2) +
        (rec.maxVy - rec.minVy + 2) +
        (rec.maxVz - rec.minVz + 2) +
        16;

      const chunks = rec.chunks;
      const overflow = rec.overflow;
      const hasOverflow = overflow.size > 0;
      const tEnd = clippedMax ? tMax - 1e-6 : tMax + 1e-4;

      let cachedChunkKey = null;
      let cachedChunk = null;

      for (let step = 0; step < maxSteps; step += 1) {
        if (tCurrent > tEnd) break;
        if (bestSolid !== null && tCurrent >= bestSolid.distance) break;
        if (
          vx < rec.minVx ||
          vx > rec.maxVx ||
          vy < rec.minVy ||
          vy > rec.maxVy ||
          vz < rec.minVz ||
          vz > rec.maxVz
        ) {
          break;
        }

        const cKey = packKey3(vx >> 4, vy >> 4, vz >> 4);
        if (cKey !== cachedChunkKey) {
          cachedChunkKey = cKey;
          cachedChunk = chunks.get(cKey) || null;
        }

        if (cachedChunk !== null) {
          const localIdx = ((vx & 15) << 8) | ((vy & 15) << 4) | (vz & 15);
          const entry = cachedChunk[localIdx];
          if (entry !== 0) {
            let voxelSolidSlot = -1;
            let voxelGhostSlot = -1;

            const primarySlot = entry - 1;
            if (!visibleFlags || visibleFlags[primarySlot] === 1) {
              if (ghostFlags && ghostFlags[primarySlot] === 1) {
                voxelGhostSlot = primarySlot;
              } else {
                voxelSolidSlot = primarySlot;
              }
            }

            if (voxelSolidSlot === -1 && hasOverflow) {
              const list = overflow.get(packKey3(vx, vy, vz));
              if (list) {
                for (let k = 0; k < list.length; k += 1) {
                  const s = list[k];
                  if (visibleFlags && visibleFlags[s] !== 1) continue;
                  if (ghostFlags && ghostFlags[s] === 1) {
                    if (voxelGhostSlot === -1) voxelGhostSlot = s;
                  } else {
                    voxelSolidSlot = s;
                    break;
                  }
                }
              }
            }

            if (voxelSolidSlot !== -1) {
              bestSolid = {
                slotId: voxelSolidSlot,
                constructIndex: cIdx,
                hitVoxel: [vx, vy, vz],
                faceNormal: [nx, ny, nz],
                distance: tCurrent,
                isGhost: false,
              };
              break;
            }

            if (
              voxelGhostSlot !== -1 &&
              (bestGhost === null || tCurrent < bestGhost.distance)
            ) {
              bestGhost = {
                slotId: voxelGhostSlot,
                constructIndex: cIdx,
                hitVoxel: [vx, vy, vz],
                faceNormal: [nx, ny, nz],
                distance: tCurrent,
                isGhost: true,
              };
            }
          }
        }

        // Advance Amanatides-Woo DDA along the smallest next-boundary t
        if (tMaxX <= tMaxY && tMaxX <= tMaxZ) {
          tCurrent = tMaxX > tCurrent ? tMaxX : tCurrent;
          vx += stepX;
          tMaxX += tDeltaX;
          nx = -stepX;
          ny = 0;
          nz = 0;
        } else if (tMaxY <= tMaxZ) {
          tCurrent = tMaxY > tCurrent ? tMaxY : tCurrent;
          vy += stepY;
          tMaxY += tDeltaY;
          nx = 0;
          ny = -stepY;
          nz = 0;
        } else {
          tCurrent = tMaxZ > tCurrent ? tMaxZ : tCurrent;
          vz += stepZ;
          tMaxZ += tDeltaZ;
          nx = 0;
          ny = 0;
          nz = -stepZ;
        }
      }
    }

    return bestSolid !== null ? bestSolid : bestGhost;
  }
}
