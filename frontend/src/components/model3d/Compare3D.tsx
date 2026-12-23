"use client";

import { PushpinOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Checkbox, Col, Input, InputNumber, Modal, Row, Segmented, Space, Spin, Table, Tag, Typography } from "antd";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import { fetchModel, fmt } from "@/components/ModelViewer";
import { api, type Markup, type ModelInfo } from "@/lib/api";
import type { DiffRequest, DiffResponse } from "@/lib/diff3d.worker";
import { collectTriangles, signatureFromTriangles } from "@/lib/geometry";
import { partName, Viewer3D } from "@/lib/viewer3d";

type Mode = "diff" | "overlay" | "side";
const GRAY = new THREE.Color(0xc4cad3);
const GREEN = new THREE.Color(0x2f9e44);
const RED = new THREE.Color(0xe03131);

interface Region {
  center: THREE.Vector3;
  size: number[];
  added: number;
  removed: number;
}
interface PartDiff {
  name: string;
  kind: "added" | "removed" | "changed";
  before: string;
  after: string;
}

/** 收集模型所有網格（固定順序），頂點轉成世界座標 */
function meshList(obj: THREE.Object3D): THREE.Mesh[] {
  const out: THREE.Mesh[] = [];
  obj.updateMatrixWorld(true);
  obj.traverse((o) => {
    if ((o as THREE.Mesh).isMesh) out.push(o as THREE.Mesh);
  });
  return out;
}

function worldVerts(meshes: THREE.Mesh[]): Float32Array {
  let n = 0;
  for (const m of meshes) n += m.geometry.getAttribute("position").count;
  const out = new Float32Array(n * 3);
  const p = new THREE.Vector3();
  let k = 0;
  for (const m of meshes) {
    const pos = m.geometry.getAttribute("position");
    for (let i = 0; i < pos.count; i++) {
      p.fromBufferAttribute(pos, i).applyMatrix4(m.matrixWorld);
      out[k++] = p.x;
      out[k++] = p.y;
      out[k++] = p.z;
    }
  }
  return out;
}

/** 依名稱彙總零件外框（同名多個實例合在一起） */
function partsOf(obj: THREE.Object3D): Map<string, { n: number; dims: number[] }> {
  const out = new Map<string, { n: number; dims: number[] }>();
  for (const m of meshList(obj)) {
    const name = partName(m) || "（未命名）";
    const s = new THREE.Box3().setFromObject(m).getSize(new THREE.Vector3());
    const dims = [s.x, s.y, s.z].sort((a, b) => b - a);
    const cur = out.get(name);
    if (cur) {
      cur.n++;
      cur.dims = cur.dims.map((d, i) => Math.max(d, dims[i]));
    } else out.set(name, { n: 1, dims });
  }
  return out;
}

function runDiff(req: DiffRequest): Promise<DiffResponse> {
  return new Promise((resolve, reject) => {
    const w = new Worker(new URL("../../lib/diff3d.worker.ts", import.meta.url));
    w.onmessage = (e: MessageEvent<DiffResponse>) => {
      resolve(e.data);
      w.terminate();
    };
    w.onerror = (e) => {
      reject(new Error(e.message || "差異計算失敗"));
      w.terminate();
    };
    w.postMessage(req, [req.aTris.buffer, req.bTris.buffer, req.aVerts.buffer, req.bVerts.buffer]);
  });
}

/** 依距離上色：在容差內灰色，超過依距離由淺到深 */
function paint(meshes: THREE.Mesh[], d: Float32Array, tol: number, strong: THREE.Color, side: "A" | "B") {
  let k = 0;
  for (const m of meshes) (m.material as THREE.Material).dispose();
  const light = GRAY.clone().lerp(strong, 0.45);
  for (const m of meshes) {
    const pos = m.geometry.getAttribute("position");
    const col = new Float32Array(pos.count * 3);
    const c = new THREE.Color();
    for (let i = 0; i < pos.count; i++, k++) {
      const v = d[k];
      if (v <= tol) c.copy(GRAY);
      else c.copy(light).lerp(strong, Number.isFinite(v) ? Math.min(1, (v - tol) / (9 * tol)) : 1);
      col[i * 3] = c.r;
      col[i * 3 + 1] = c.g;
      col[i * 3 + 2] = c.b;
    }
    m.geometry.setAttribute("color", new THREE.BufferAttribute(col, 3));
    m.material = new THREE.MeshStandardMaterial({
      vertexColors: true,
      metalness: 0.1,
      roughness: 0.7,
      side: THREE.DoubleSide,
      // 舊版往後推，重疊（沒變）的面由新版蓋過
      polygonOffset: side === "A",
      polygonOffsetFactor: 1,
      polygonOffsetUnits: 1,
    });
    m.userData.side = side;
  }
}

function tint(meshes: THREE.Mesh[], color: THREE.Color, side: "A" | "B", opacity: number) {
  for (const m of meshes) {
    (m.material as THREE.Material).dispose();
    m.geometry.deleteAttribute("color");
    m.material = new THREE.MeshStandardMaterial({ color, transparent: opacity < 1, opacity, depthWrite: opacity >= 1, side: THREE.DoubleSide, metalness: 0.1, roughness: 0.7 });
    m.userData.side = side;
  }
}

/** 變更三角形的外框：任一頂點超出容差就算變更（每 6 個數字一個外框：min xyz、max xyz） */
function changedBoxes(meshes: THREE.Mesh[], v: Float32Array, d: Float32Array, tol: number): Float32Array {
  const out: number[] = [];
  let base = 0;
  for (const m of meshes) {
    const pos = m.geometry.getAttribute("position");
    const idx = m.geometry.getIndex();
    const n = idx ? idx.count : pos.count;
    for (let t = 0; t + 2 < n; t += 3) {
      const ks = [0, 1, 2].map((q) => base + (idx ? idx.getX(t + q) : t + q));
      if (!ks.some((k) => d[k] > tol)) continue;
      const lo = [Infinity, Infinity, Infinity];
      const hi = [-Infinity, -Infinity, -Infinity];
      for (const k of ks)
        for (let a = 0; a < 3; a++) {
          lo[a] = Math.min(lo[a], v[k * 3 + a]);
          hi[a] = Math.max(hi[a], v[k * 3 + a]);
        }
      out.push(...lo, ...hi);
    }
    base += pos.count;
  }
  return Float32Array.from(out);
}

/** 變更區域：變更三角形依外框所在的格子連成一區（相鄰或重疊的格子屬於同一區） */
function regions(added: Float32Array, removed: Float32Array, cell: number): Region[] {
  const n = added.length / 6 + removed.length / 6;
  const parent = Int32Array.from({ length: n }, (_, i) => i);
  const find = (x: number): number => (parent[x] === x ? x : (parent[x] = find(parent[x])));
  const owner = new Map<string, number>();
  const box = (i: number) => (i < added.length / 6 ? added.subarray(i * 6, i * 6 + 6) : removed.subarray((i - added.length / 6) * 6, (i - added.length / 6) * 6 + 6));
  for (let i = 0; i < n; i++) {
    const b = box(i);
    const lo = [0, 1, 2].map((a) => Math.floor(b[a] / cell));
    const hi = [0, 1, 2].map((a) => Math.floor(b[a + 3] / cell));
    // 很大的三角形只取外框的 8 個角與中心，避免格子太多
    const big = (hi[0] - lo[0] + 1) * (hi[1] - lo[1] + 1) * (hi[2] - lo[2] + 1) > 512;
    const keys: string[] = [];
    if (big) {
      for (const x of [lo[0], hi[0]]) for (const y of [lo[1], hi[1]]) for (const z of [lo[2], hi[2]]) keys.push(`${x},${y},${z}`);
      keys.push([0, 1, 2].map((a) => Math.floor((lo[a] + hi[a]) / 2)).join(","));
    } else for (let x = lo[0]; x <= hi[0]; x++) for (let y = lo[1]; y <= hi[1]; y++) for (let z = lo[2]; z <= hi[2]; z++) keys.push(`${x},${y},${z}`);
    for (const k of keys) {
      const o = owner.get(k);
      if (o === undefined) owner.set(k, i);
      else parent[find(i)] = find(o);
    }
  }
  const groups = new Map<number, Region & { min: number[]; max: number[] }>();
  for (let i = 0; i < n; i++) {
    const r = find(i);
    const b = box(i);
    let g = groups.get(r);
    if (!g) groups.set(r, (g = { center: new THREE.Vector3(), size: [], added: 0, removed: 0, min: [Infinity, Infinity, Infinity], max: [-Infinity, -Infinity, -Infinity] }));
    if (i < added.length / 6) g.added++;
    else g.removed++;
    for (let a = 0; a < 3; a++) {
      g.min[a] = Math.min(g.min[a], b[a]);
      g.max[a] = Math.max(g.max[a], b[a + 3]);
    }
  }
  return [...groups.values()]
    .map((g) => ({
      center: new THREE.Vector3((g.min[0] + g.max[0]) / 2, (g.min[1] + g.max[1]) / 2, (g.min[2] + g.max[2]) / 2),
      size: [0, 1, 2].map((a) => g.max[a] - g.min[a]),
      added: g.added,
      removed: g.removed,
    }))
    .sort((a, b) => b.size[0] * b.size[1] + b.size[1] * b.size[2] + b.size[0] * b.size[2] - (a.size[0] * a.size[1] + a.size[1] * a.size[2] + a.size[0] * a.size[2]))
    .slice(0, 12);
}

/** 兩版 3D 差異比對：差異著色、重疊、並排，附尺寸與零件差異摘要（P94） */
export default function Compare3D({
  docId,
  from,
  to,
  canMarkup,
}: {
  docId: number;
  from: ModelInfo;
  to: ModelInfo;
  canMarkup: boolean;
}) {
  const { message } = App.useApp();
  const mainRef = useRef<HTMLDivElement>(null);
  const sideRef = useRef<HTMLDivElement>(null);
  const [objs, setObjs] = useState<{ a: THREE.Object3D; b: THREE.Object3D } | null>(null);
  const [err, setErr] = useState("");
  const [mode, setMode] = useState<Mode>("diff");
  const [showA, setShowA] = useState(true);
  const [showB, setShowB] = useState(true);
  const [tol, setTol] = useState<number | null>(null);
  const [res, setRes] = useState<(DiffResponse & { tol: number; regions: Region[] }) | null>(null);
  const [busy, setBusy] = useState(false);
  const [pinMode, setPinMode] = useState(false);
  const [pending, setPending] = useState<{ p: number[]; n?: number[]; view: { pos: number[]; target: number[] }; part: string } | null>(null);
  const [comment, setComment] = useState("");
  const viewers = useRef<Viewer3D[]>([]);

  // 下載兩版
  useEffect(() => {
    let off = false;
    setObjs(null);
    setRes(null);
    Promise.all([fetchModel({ url: from.url!, ext: from.ext!, fallback: from.fallback }), fetchModel({ url: to.url!, ext: to.ext!, fallback: to.fallback })])
      .then(([a, b]) => {
        if (off) return;
        setObjs({ a, b });
        const box = new THREE.Box3().setFromObject(a).union(new THREE.Box3().setFromObject(b));
        setTol(Number((box.getSize(new THREE.Vector3()).length() * 0.001).toPrecision(2)));
      })
      .catch((e) => !off && setErr((e as Error).message));
    return () => {
      off = true;
    };
  }, [from.url, from.ext, from.fallback, to.url, to.ext, to.fallback]);

  const meshes = useMemo(() => (objs ? { a: meshList(objs.a), b: meshList(objs.b) } : null), [objs]);
  const verts = useMemo(() => (meshes ? { a: worldVerts(meshes.a), b: worldVerts(meshes.b) } : null), [meshes]);
  const diag = useMemo(() => {
    if (!objs) return 1;
    return new THREE.Box3().setFromObject(objs.a).union(new THREE.Box3().setFromObject(objs.b)).getSize(new THREE.Vector3()).length() || 1;
  }, [objs]);

  // 計算差異
  useEffect(() => {
    if (!objs || !verts || !tol) return;
    let off = false;
    setBusy(true);
    const t = Math.max(tol, diag / 50000);
    runDiff({
      aTris: Float32Array.from(collectTriangles(objs.a)),
      bTris: Float32Array.from(collectTriangles(objs.b)),
      aVerts: verts.a.slice(),
      bVerts: verts.b.slice(),
      cap: Math.max(t * 10, diag / 200),
      maxVerts: 500000,
    })
      .then((r) => {
        if (off) return;
        setRes({ ...r, tol: t, regions: regions(changedBoxes(meshes!.b, verts.b, r.dB, t), changedBoxes(meshes!.a, verts.a, r.dA, t), diag / 30) });
      })
      .catch((e) => !off && setErr((e as Error).message))
      .finally(() => !off && setBusy(false));
    return () => {
      off = true;
    };
  }, [objs, meshes, verts, tol, diag]);

  // 依模式建立檢視器
  useEffect(() => {
    if (!objs || !meshes || !mainRef.current) return;
    const a = objs.a;
    const b = objs.b;
    if (mode === "diff") {
      if (res) {
        paint(meshes.a, res.dA, res.tol, RED, "A");
        paint(meshes.b, res.dB, res.tol, GREEN, "B");
      } else {
        tint(meshes.a, GRAY, "A", 1);
        tint(meshes.b, GRAY, "B", 1);
      }
    } else if (mode === "overlay") {
      tint(meshes.a, RED, "A", 0.45);
      tint(meshes.b, GREEN, "B", 0.45);
    } else {
      tint(meshes.a, GRAY, "A", 1);
      tint(meshes.b, GRAY, "B", 1);
    }
    const v1 = new Viewer3D(mainRef.current);
    const list = [v1];
    if (mode === "side" && sideRef.current) {
      v1.add(a);
      const v2 = new Viewer3D(sideRef.current);
      v2.add(b);
      v2.controls.enabled = false;
      v1.onChange = () => v2.follow(v1);
      list.push(v2);
    } else {
      v1.add(a);
      v1.add(b, false);
      v1.view("iso", false);
    }
    viewers.current = list;
    window.__viewers = [...(window.__viewers ?? []), ...list];
    return () => {
      // 模型物件留著給下一個模式用：先拿出來再釋放檢視器
      for (const v of list) {
        for (const o of [...v.root.children]) v.root.remove(o);
        v.dispose();
      }
      window.__viewers = (window.__viewers ?? []).filter((x) => !list.includes(x));
      viewers.current = [];
    };
  }, [objs, meshes, mode, res]);

  useEffect(() => {
    if (!objs) return;
    objs.a.visible = mode === "side" || showA;
    objs.b.visible = mode === "side" || showB;
  }, [objs, showA, showB, mode]);

  const summary = useMemo(() => {
    if (!objs) return null;
    const sa = signatureFromTriangles(collectTriangles(objs.a));
    const sb = signatureFromTriangles(collectTriangles(objs.b));
    const ba = new THREE.Box3().setFromObject(objs.a).getSize(new THREE.Vector3());
    const bb = new THREE.Box3().setFromObject(objs.b).getSize(new THREE.Vector3());
    const rows = [
      { key: "x", label: "外框 X", a: ba.x, b: bb.x },
      { key: "y", label: "外框 Y", a: ba.y, b: bb.y },
      { key: "z", label: "外框 Z", a: ba.z, b: bb.z },
      { key: "vol", label: "體積", a: sa?.volume ?? 0, b: sb?.volume ?? 0 },
      { key: "area", label: "表面積", a: sa?.area ?? 0, b: sb?.area ?? 0 },
      { key: "parts", label: "網格（零件實例）數", a: meshList(objs.a).length, b: meshList(objs.b).length },
    ];
    const pa = partsOf(objs.a);
    const pb = partsOf(objs.b);
    const t = tol ?? 0;
    const parts: PartDiff[] = [];
    const desc = (x: { n: number; dims: number[] }) => `${x.dims.map(fmt).join("×")}${x.n > 1 ? `（${x.n} 個）` : ""}`;
    for (const [name, x] of pb) {
      const o = pa.get(name);
      if (!o) parts.push({ name, kind: "added", before: "—", after: desc(x) });
      else if (o.n !== x.n || o.dims.some((d, i) => Math.abs(d - x.dims[i]) > t)) parts.push({ name, kind: "changed", before: desc(o), after: desc(x) });
    }
    for (const [name, x] of pa) if (!pb.has(name)) parts.push({ name, kind: "removed", before: desc(x), after: "—" });
    return { rows, parts, named: pa.size > 1 || pb.size > 1 };
  }, [objs, tol]);

  const onClick = useCallback(
    (e: React.MouseEvent) => {
      if (!pinMode) return;
      const v = viewers.current[0];
      if (!v) return;
      const hit = v.pick(e.clientX, e.clientY);
      if (!hit) return;
      if (hit.mesh.userData.side !== "B") {
        message.info("請點在新版（綠色）的表面上");
        return;
      }
      const r = (x: THREE.Vector3) => [x.x, x.y, x.z].map((n) => Math.round(n * 1e4) / 1e4);
      setComment(`與 ${from.version.label} 比較：`);
      setPending({ p: r(hit.point), n: hit.normal ? r(hit.normal) : undefined, view: v.getView(), part: hit.part });
    },
    [pinMode, from.version.label, message],
  );

  async function savePin() {
    if (!pending || !comment.trim()) return;
    try {
      await api<Markup>(`/api/documents/${docId}/markups`, { method: "POST", json: { version_id: to.version.id, kind: "pin3d", geometry: pending, comment } });
      message.success(`已加為 ${to.version.label} 的 3D 審查意見`);
      setPending(null);
      setPinMode(false);
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  if (err) return <Alert type="error" message="無法比對 3D 模型" description={err} />;
  const kindTag = { added: <Tag color="green">新增</Tag>, removed: <Tag color="red">移除</Tag>, changed: <Tag color="gold">外框改變</Tag> };

  return (
    <Space direction="vertical" style={{ width: "100%" }} data-testid="m3-compare">
      <Space wrap>
        <Segmented
          value={mode}
          onChange={(x) => setMode(x as Mode)}
          data-testid="m3-compare-mode"
          options={[
            { value: "diff", label: "差異著色" },
            { value: "overlay", label: "重疊" },
            { value: "side", label: "並排" },
          ]}
        />
        {mode !== "side" && (
          <>
            <Checkbox checked={showA} onChange={(e) => setShowA(e.target.checked)}>
              <Typography.Text style={{ color: "#e03131" }}>舊版 {from.version.label}</Typography.Text>
            </Checkbox>
            <Checkbox checked={showB} onChange={(e) => setShowB(e.target.checked)}>
              <Typography.Text style={{ color: "#2f9e44" }}>新版 {to.version.label}</Typography.Text>
            </Checkbox>
          </>
        )}
        {mode === "diff" && (
          <Space size={4}>
            <Typography.Text style={{ fontSize: 12 }}>容差</Typography.Text>
            <InputNumber size="small" min={0} step={0.01} value={tol ?? undefined} onChange={(v) => v && setTol(v)} style={{ width: 100 }} />
            {busy && <Spin size="small" />}
          </Space>
        )}
        {canMarkup && mode !== "side" && (
          <Button size="small" icon={<PushpinOutlined />} type={pinMode ? "primary" : "default"} onClick={() => setPinMode((x) => !x)} data-testid="m3-compare-pin">
            把差異加為 3D 標註
          </Button>
        )}
      </Space>
      {mode === "diff" && (
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          綠色：新版多出的材料；紅色：舊版有、新版沒有；灰色：在容差內沒有變。顏色越深差越多。
          {res?.approx && " 模型很大，結果為取樣近似。"}
        </Typography.Text>
      )}
      {mode === "side" && (
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          左邊舊版、右邊新版；操作左邊，右邊跟著轉
        </Typography.Text>
      )}
      {pinMode && <Alert type="info" showIcon message="在新版表面點一下，加一則 3D 審查意見" />}
      <Row gutter={12}>
        <Col span={16}>
          <div style={{ display: "flex", gap: 8, height: 520 }}>
            <div
              ref={mainRef}
              onClick={onClick}
              data-testid="m3-compare-canvas"
              style={{ position: "relative", flex: 1, border: "1px solid #f0f0f0", borderRadius: 6, overflow: "hidden", cursor: pinMode ? "crosshair" : "grab" }}
            >
              {!objs && (
                <div style={{ position: "absolute", inset: 0, display: "grid", placeItems: "center" }}>
                  <Spin tip="載入兩個版本…">
                    <div style={{ width: 160 }} />
                  </Spin>
                </div>
              )}
            </div>
            {mode === "side" && <div ref={sideRef} style={{ position: "relative", flex: 1, border: "1px solid #f0f0f0", borderRadius: 6, overflow: "hidden" }} />}
          </div>
        </Col>
        <Col span={8}>
          {summary && (
            <Space direction="vertical" style={{ width: "100%" }}>
              <Card size="small" title="尺寸比較">
                <Table
                  size="small"
                  pagination={false}
                  rowKey="key"
                  dataSource={summary.rows}
                  data-testid="m3-compare-dims"
                  columns={[
                    { title: "", dataIndex: "label" },
                    { title: from.version.label, render: (_, r) => (r.key === "parts" ? r.a : fmt(r.a)) },
                    { title: to.version.label, render: (_, r) => (r.key === "parts" ? r.b : fmt(r.b)) },
                    {
                      title: "差",
                      render: (_, r) => {
                        const d = r.b - r.a;
                        return Math.abs(d) <= (r.key === "parts" ? 0 : Math.max(1e-6, Math.abs(r.a) * 1e-4)) ? (
                          <Typography.Text type="secondary">—</Typography.Text>
                        ) : (
                          <Typography.Text type={d > 0 ? "success" : "danger"}>
                            {d > 0 ? "+" : ""}
                            {r.key === "parts" ? d : fmt(d)}
                          </Typography.Text>
                        );
                      },
                    },
                  ]}
                />
              </Card>
              {summary.named && (
                <Card size="small" title={`零件差異（${summary.parts.length}）`} data-testid="m3-compare-parts">
                  {summary.parts.length === 0 ? (
                    <Typography.Text type="secondary">零件名稱與外框都一樣</Typography.Text>
                  ) : (
                    summary.parts.map((p) => (
                      <div key={p.kind + p.name} style={{ marginBottom: 4 }}>
                        {kindTag[p.kind]}
                        <b>{p.name}</b>
                        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                          　{p.before} → {p.after}
                        </Typography.Text>
                      </div>
                    ))
                  )}
                </Card>
              )}
              {mode === "diff" && res && (
                <Card size="small" title={`變更區域（${res.regions.length}）`} data-testid="m3-compare-regions">
                  {res.regions.length === 0 ? (
                    <Typography.Text type="secondary">在容差 {fmt(res.tol)} 內沒有差異</Typography.Text>
                  ) : (
                    res.regions.map((r, i) => (
                      <div key={i}>
                        <a onClick={() => viewers.current[0]?.focus(r.center, Math.max(...r.size, diag / 10) * 2.5)}>區域 {i + 1}</a>
                        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                          　約 {r.size.map(fmt).join("×")}　{r.added ? `新版 ${r.added} 面` : ""}
                          {r.added && r.removed ? "、" : ""}
                          {r.removed ? `舊版 ${r.removed} 面` : ""}
                        </Typography.Text>
                      </div>
                    ))
                  )}
                </Card>
              )}
            </Space>
          )}
        </Col>
      </Row>
      <Modal title={`新增 3D 審查意見（${to.version.label}）`} open={!!pending} onOk={savePin} okText="加入" okButtonProps={{ id: "m3-compare-pin-save" }} onCancel={() => setPending(null)} destroyOnHidden>
        <Typography.Paragraph type="secondary">3D{pending?.part ? `・${pending.part}` : ""}</Typography.Paragraph>
        <Input.TextArea rows={4} autoFocus maxLength={2000} value={comment} onChange={(e) => setComment(e.target.value)} />
      </Modal>
    </Space>
  );
}
