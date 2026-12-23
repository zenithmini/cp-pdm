/// <reference lib="webworker" />
/**
 * P94：兩版 3D 差異（Web Worker）。
 * 對每個頂點算「到另一版表面的最近距離」（截斷在 cap），三角形依外框放進均勻格子，查詢只看相鄰 27 格。
 * 輸入：aTris/bTris（每 9 個數字一個三角形，世界座標）、aVerts/bVerts（每 3 個數字一個頂點）、cap。
 * 輸出：dA（A 的頂點到 B 表面）、dB（B 的頂點到 A 表面）；超過 cap 的寫 Infinity。
 */

export interface DiffRequest {
  aTris: Float32Array;
  bTris: Float32Array;
  aVerts: Float32Array;
  bVerts: Float32Array;
  cap: number;
  /** 每個版本最多算幾個頂點，超過時跳著算（其餘沿用前一個值） */
  maxVerts: number;
}
export interface DiffResponse {
  dA: Float32Array;
  dB: Float32Array;
  approx: boolean;
}

const MAX_CELLS_PER_TRI = 4096;

class Grid {
  private cells = new Map<number, number[]>();
  private stamp: Int32Array;
  private round = 0;
  constructor(
    private tris: Float32Array,
    private h: number,
    private origin: [number, number, number],
  ) {
    this.stamp = new Int32Array(tris.length / 9);
    for (let t = 0; t < tris.length / 9; t++) this.insert(t, 0);
  }

  private key(i: number, j: number, k: number) {
    // 每軸最多 2^17 格，key 在 2^51 以內（呼叫端保證格子不會太小）
    return ((i + 65536) * 131072 + (j + 65536)) * 131072 + (k + 65536);
  }

  private cell(v: number, axis: number) {
    return Math.floor((v - this.origin[axis]) / this.h);
  }

  private insert(t: number, depth: number) {
    const o = t * 9;
    const T = this.tris;
    const lo = [0, 1, 2].map((a) => this.cell(Math.min(T[o + a], T[o + 3 + a], T[o + 6 + a]), a));
    const hi = [0, 1, 2].map((a) => this.cell(Math.max(T[o + a], T[o + 3 + a], T[o + 6 + a]), a));
    const n = (hi[0] - lo[0] + 1) * (hi[1] - lo[1] + 1) * (hi[2] - lo[2] + 1);
    // 超大的斜三角形外框格子太多時，只放進三角形實際經過的格子（以取樣點近似）
    if (n > MAX_CELLS_PER_TRI && depth === 0) {
      const seen = new Set<number>();
      const steps = Math.ceil(Math.cbrt(n)) * 2;
      for (let u = 0; u <= steps; u++)
        for (let v = 0; u + v <= steps; v++) {
          const a = u / steps;
          const b = v / steps;
          const c = 1 - a - b;
          const p = [0, 1, 2].map((x) => c * T[o + x] + a * T[o + 3 + x] + b * T[o + 6 + x]);
          const ci = [0, 1, 2].map((x) => this.cell(p[x], x));
          for (let di = -1; di <= 1; di++)
            for (let dj = -1; dj <= 1; dj++)
              for (let dk = -1; dk <= 1; dk++) {
                const k = this.key(ci[0] + di, ci[1] + dj, ci[2] + dk);
                if (seen.has(k)) continue;
                seen.add(k);
                this.push(k, t);
              }
        }
      return;
    }
    for (let i = lo[0]; i <= hi[0]; i++) for (let j = lo[1]; j <= hi[1]; j++) for (let k = lo[2]; k <= hi[2]; k++) this.push(this.key(i, j, k), t);
  }

  private push(k: number, t: number) {
    const c = this.cells.get(k);
    if (c) c.push(t);
    else this.cells.set(k, [t]);
  }

  /** 到表面的最近距離平方（只找相鄰格子） */
  nearest2(px: number, py: number, pz: number): number {
    this.round++;
    const ci = this.cell(px, 0);
    const cj = this.cell(py, 1);
    const ck = this.cell(pz, 2);
    let best = Infinity;
    for (let di = -1; di <= 1; di++)
      for (let dj = -1; dj <= 1; dj++)
        for (let dk = -1; dk <= 1; dk++) {
          const list = this.cells.get(this.key(ci + di, cj + dj, ck + dk));
          if (!list) continue;
          for (const t of list) {
            if (this.stamp[t] === this.round) continue;
            this.stamp[t] = this.round;
            const d = pointTri2(px, py, pz, this.tris, t * 9);
            if (d < best) best = d;
          }
        }
    return best;
  }
}

/** 點到三角形距離平方（Ericson, Real-Time Collision Detection 5.1.5） */
function pointTri2(px: number, py: number, pz: number, T: Float32Array, o: number): number {
  const ax = T[o], ay = T[o + 1], az = T[o + 2];
  const bx = T[o + 3], by = T[o + 4], bz = T[o + 5];
  const cx = T[o + 6], cy = T[o + 7], cz = T[o + 8];
  const abx = bx - ax, aby = by - ay, abz = bz - az;
  const acx = cx - ax, acy = cy - ay, acz = cz - az;
  const apx = px - ax, apy = py - ay, apz = pz - az;
  const d1 = abx * apx + aby * apy + abz * apz;
  const d2 = acx * apx + acy * apy + acz * apz;
  let qx: number, qy: number, qz: number;
  if (d1 <= 0 && d2 <= 0) {
    qx = ax; qy = ay; qz = az;
  } else {
    const bpx = px - bx, bpy = py - by, bpz = pz - bz;
    const d3 = abx * bpx + aby * bpy + abz * bpz;
    const d4 = acx * bpx + acy * bpy + acz * bpz;
    if (d3 >= 0 && d4 <= d3) {
      qx = bx; qy = by; qz = bz;
    } else {
      const vc = d1 * d4 - d3 * d2;
      if (vc <= 0 && d1 >= 0 && d3 <= 0) {
        const v = d1 / (d1 - d3);
        qx = ax + v * abx; qy = ay + v * aby; qz = az + v * abz;
      } else {
        const cpx = px - cx, cpy = py - cy, cpz = pz - cz;
        const d5 = abx * cpx + aby * cpy + abz * cpz;
        const d6 = acx * cpx + acy * cpy + acz * cpz;
        if (d6 >= 0 && d5 <= d6) {
          qx = cx; qy = cy; qz = cz;
        } else {
          const vb = d5 * d2 - d1 * d6;
          if (vb <= 0 && d2 >= 0 && d6 <= 0) {
            const w = d2 / (d2 - d6);
            qx = ax + w * acx; qy = ay + w * acy; qz = az + w * acz;
          } else {
            const va = d3 * d6 - d5 * d4;
            if (va <= 0 && d4 - d3 >= 0 && d5 - d6 >= 0) {
              const w = (d4 - d3) / (d4 - d3 + (d5 - d6));
              qx = bx + w * (cx - bx); qy = by + w * (cy - by); qz = bz + w * (cz - bz);
            } else {
              const den = 1 / (va + vb + vc);
              const v = vb * den;
              const w = vc * den;
              qx = ax + abx * v + acx * w; qy = ay + aby * v + acy * w; qz = az + abz * v + acz * w;
            }
          }
        }
      }
    }
  }
  const dx = px - qx, dy = py - qy, dz = pz - qz;
  return dx * dx + dy * dy + dz * dz;
}

function origin(...arrs: Float32Array[]): [number, number, number] {
  const o: [number, number, number] = [Infinity, Infinity, Infinity];
  for (const a of arrs) for (let i = 0; i < a.length; i += 3) for (let k = 0; k < 3; k++) if (a[i + k] < o[k]) o[k] = a[i + k];
  return o.map((x) => (Number.isFinite(x) ? x : 0)) as [number, number, number];
}

function distances(verts: Float32Array, grid: Grid, cap: number, maxVerts: number) {
  const n = verts.length / 3;
  const out = new Float32Array(n);
  const stride = Math.max(1, Math.ceil(n / maxVerts));
  const cap2 = cap * cap;
  for (let i = 0; i < n; i++) {
    if (i % stride !== 0) {
      out[i] = out[i - (i % stride)];
      continue;
    }
    const d2 = grid.nearest2(verts[i * 3], verts[i * 3 + 1], verts[i * 3 + 2]);
    out[i] = d2 <= cap2 ? Math.sqrt(d2) : Infinity;
  }
  return { out, approx: stride > 1 };
}

export function diff(req: DiffRequest): DiffResponse {
  const o = origin(req.aTris, req.bTris);
  const gA = new Grid(req.aTris, req.cap, o);
  const gB = new Grid(req.bTris, req.cap, o);
  const a = distances(req.aVerts, gB, req.cap, req.maxVerts);
  const b = distances(req.bVerts, gA, req.cap, req.maxVerts);
  return { dA: a.out, dB: b.out, approx: a.approx || b.approx };
}

if (typeof self !== "undefined" && typeof (self as unknown as { importScripts?: unknown }).importScripts === "function") {
  self.onmessage = (e: MessageEvent<DiffRequest>) => {
    const r = diff(e.data);
    (self as unknown as Worker).postMessage(r, [r.dA.buffer, r.dB.buffer]);
  };
}
