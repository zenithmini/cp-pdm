// 3D 外形特徵（與後端 app/services/ai/similar.py 相同算法）：主軸外框、體積、表面積、D2 形狀分布。
// STEP 等伺服器無法解析的格式，由 3D 檢視器載入後計算並回寫，供相似件搜尋使用。
import * as THREE from "three";

const BINS = 32;
const SAMPLES = 4096;

export interface GeometrySignature {
  dims: number[];
  volume: number;
  area: number;
  d2: number[];
}

function mulberry32(seed: number) {
  return () => {
    seed |= 0;
    seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** 3x3 對稱矩陣的特徵向量（Jacobi 法），回傳欄向量組成的矩陣 [[x],[y],[z]] */
function eigenVectors(m: number[][]): number[][] {
  const a = m.map((r) => [...r]);
  const v = [
    [1, 0, 0],
    [0, 1, 0],
    [0, 0, 1],
  ];
  for (let sweep = 0; sweep < 50; sweep++) {
    let off = 0;
    for (let p = 0; p < 3; p++) for (let q = p + 1; q < 3; q++) off += a[p][q] ** 2;
    if (off < 1e-18) break;
    for (let p = 0; p < 3; p++) {
      for (let q = p + 1; q < 3; q++) {
        if (Math.abs(a[p][q]) < 1e-30) continue;
        const theta = (a[q][q] - a[p][p]) / (2 * a[p][q]);
        const t = Math.sign(theta || 1) / (Math.abs(theta) + Math.sqrt(theta * theta + 1));
        const c = 1 / Math.sqrt(t * t + 1);
        const s = t * c;
        for (let k = 0; k < 3; k++) {
          const akp = a[k][p];
          const akq = a[k][q];
          a[k][p] = c * akp - s * akq;
          a[k][q] = s * akp + c * akq;
        }
        for (let k = 0; k < 3; k++) {
          const apk = a[p][k];
          const aqk = a[q][k];
          a[p][k] = c * apk - s * aqk;
          a[q][k] = s * apk + c * aqk;
        }
        for (let k = 0; k < 3; k++) {
          const vkp = v[k][p];
          const vkq = v[k][q];
          v[k][p] = c * vkp - s * vkq;
          v[k][q] = s * vkp + c * vkq;
        }
      }
    }
  }
  return v;
}

/** 收集物件內所有網格的三角形（世界座標），每 9 個數字一個三角形 */
export function collectTriangles(obj: THREE.Object3D): Float64Array {
  const out: number[] = [];
  obj.updateMatrixWorld(true);
  const p = new THREE.Vector3();
  obj.traverse((o) => {
    const mesh = o as THREE.Mesh;
    if (!mesh.isMesh) return;
    const geom = mesh.geometry as THREE.BufferGeometry;
    const pos = geom.getAttribute("position");
    if (!pos) return;
    const idx = geom.getIndex();
    const n = idx ? idx.count : pos.count;
    for (let i = 0; i < n; i++) {
      p.fromBufferAttribute(pos, idx ? idx.getX(i) : i).applyMatrix4(mesh.matrixWorld);
      out.push(p.x, p.y, p.z);
    }
  });
  return Float64Array.from(out);
}

export function signatureFromTriangles(t: Float64Array): GeometrySignature | null {
  const n = Math.floor(t.length / 9);
  if (n === 0) return null;
  const areas = new Float64Array(n);
  let total = 0;
  let vol = 0;
  const center = [0, 0, 0];
  const m2 = [
    [0, 0, 0],
    [0, 0, 0],
    [0, 0, 0],
  ];
  for (let i = 0; i < n; i++) {
    const o = i * 9;
    const a = [t[o], t[o + 1], t[o + 2]];
    const b = [t[o + 3], t[o + 4], t[o + 5]];
    const c = [t[o + 6], t[o + 7], t[o + 8]];
    const u = [b[0] - a[0], b[1] - a[1], b[2] - a[2]];
    const w = [c[0] - a[0], c[1] - a[1], c[2] - a[2]];
    const cx = u[1] * w[2] - u[2] * w[1];
    const cy = u[2] * w[0] - u[0] * w[2];
    const cz = u[0] * w[1] - u[1] * w[0];
    const area = 0.5 * Math.hypot(cx, cy, cz);
    areas[i] = area;
    total += area;
    vol += a[0] * (b[1] * c[2] - b[2] * c[1]) + a[1] * (b[2] * c[0] - b[0] * c[2]) + a[2] * (b[0] * c[1] - b[1] * c[0]);
    const s = [a[0] + b[0] + c[0], a[1] + b[1] + c[1], a[2] + b[2] + c[2]];
    for (let r = 0; r < 3; r++) {
      center[r] += (area * s[r]) / 3;
      for (let k = 0; k < 3; k++) m2[r][k] += (area / 12) * (a[r] * a[k] + b[r] * b[k] + c[r] * c[k] + s[r] * s[k]);
    }
  }
  if (total <= 0) return null;
  for (let r = 0; r < 3; r++) center[r] /= total;
  const cov = m2.map((row, r) => row.map((x, k) => x / total - center[r] * center[k]));
  const vecs = eigenVectors(cov);

  // 主軸外框
  const mins = [Infinity, Infinity, Infinity];
  const maxs = [-Infinity, -Infinity, -Infinity];
  for (let i = 0; i < t.length; i += 3) {
    const d = [t[i] - center[0], t[i + 1] - center[1], t[i + 2] - center[2]];
    for (let k = 0; k < 3; k++) {
      const pr = d[0] * vecs[0][k] + d[1] * vecs[1][k] + d[2] * vecs[2][k];
      mins[k] = Math.min(mins[k], pr);
      maxs[k] = Math.max(maxs[k], pr);
    }
  }
  const dims = [0, 1, 2].map((k) => maxs[k] - mins[k]).sort((x, y) => y - x);

  // 依面積取樣表面點
  const rand = mulberry32(12345);
  const cdf = new Float64Array(n);
  let acc = 0;
  for (let i = 0; i < n; i++) cdf[i] = acc += areas[i] / total;
  const pts = new Float64Array(SAMPLES * 3);
  for (let j = 0; j < SAMPLES; j++) {
    const r = rand();
    let lo = 0;
    let hi = n - 1;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (cdf[mid] < r) lo = mid + 1;
      else hi = mid;
    }
    const o = lo * 9;
    const s = Math.sqrt(rand());
    const r2 = rand();
    const wa = 1 - s;
    const wb = s * (1 - r2);
    const wc = s * r2;
    for (let k = 0; k < 3; k++) pts[j * 3 + k] = wa * t[o + k] + wb * t[o + 3 + k] + wc * t[o + 6 + k];
  }
  const dist = new Float64Array(SAMPLES * 2);
  let maxD = 1e-12;
  for (let j = 0; j < dist.length; j++) {
    const p = Math.floor(rand() * SAMPLES) * 3;
    const q = Math.floor(rand() * SAMPLES) * 3;
    dist[j] = Math.hypot(pts[p] - pts[q], pts[p + 1] - pts[q + 1], pts[p + 2] - pts[q + 2]);
    maxD = Math.max(maxD, dist[j]);
  }
  const hist = new Array(BINS).fill(0);
  for (const d of dist) hist[Math.min(BINS - 1, Math.floor((d / maxD) * BINS))]++;
  return { dims, volume: Math.abs(vol) / 6, area: total, d2: hist.map((h) => h / dist.length) };
}
