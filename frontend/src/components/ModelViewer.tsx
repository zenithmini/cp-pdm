"use client";

import { ApartmentOutlined, CameraOutlined, ClearOutlined, ColumnWidthOutlined, DragOutlined, EyeOutlined } from "@ant-design/icons";
import { Alert, Button, Checkbox, Dropdown, Segmented, Select, Slider, Space, Spin, Tooltip, Typography } from "antd";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import AssemblyTree, { leafKeys } from "@/components/model3d/AssemblyTree";
import { api } from "@/lib/api";
import { collectTriangles, signatureFromTriangles } from "@/lib/geometry";
import { loadModel } from "@/lib/modelLoader";
import { type Axis, type PartNode, type Pick, type StepState, Viewer3D, type ViewPreset } from "@/lib/viewer3d";

/** 伺服器沒有這個檔案的外形特徵時，由瀏覽器計算後回寫（相似件搜尋用）；失敗不影響檢視 */
async function writeBackGeometry(geometryUrl: string, obj: THREE.Object3D) {
  try {
    const r = await api<{ exists: boolean }>(geometryUrl);
    if (r.exists) return;
    const sig = signatureFromTriangles(collectTriangles(obj));
    if (sig) await api(geometryUrl, { method: "PUT", json: sig });
  } catch {
    // 忽略
  }
}

export interface ModelSource {
  url: string;
  ext: string;
  fallback?: { url: string; ext: string } | null;
}

/** 下載並解析模型；STEP 解析失敗時改用 CAD Worker 轉出的 STL */
export async function fetchModel(src: ModelSource): Promise<THREE.Object3D> {
  const get = async (u: string, x: string) => {
    const res = await fetch(u);
    if (!res.ok) throw new Error(`下載失敗（${res.status}）`);
    return loadModel(await res.arrayBuffer(), x);
  };
  try {
    return await get(src.url, src.ext);
  } catch (e) {
    if (!src.fallback) throw e;
    return get(src.fallback.url, src.fallback.ext);
  }
}

export const fmt = (v: number) => (Math.abs(v) >= 100 ? v.toFixed(1) : Math.abs(v) >= 1 ? v.toFixed(2) : v.toFixed(3));

/** 外部加的點選工具（例如 3D 標註） */
export interface CustomTool {
  key: string;
  label: string;
  icon: React.ReactNode;
  hint: string;
  onPick: (p: Pick, v: Viewer3D) => void;
}

interface Measure {
  a: THREE.Vector3;
  b: THREE.Vector3;
  na: THREE.Vector3 | null;
  nb: THREE.Vector3 | null;
}

function findNode(nodes: PartNode[], key: string): PartNode | null {
  for (const n of nodes) {
    if (n.key === key) return n;
    const c = n.children ? findNode(n.children, key) : null;
    if (c) return c;
  }
  return null;
}

declare global {
  interface Window {
    __viewers?: Viewer3D[];
  }
}

/** 3D 模型檢視：旋轉縮放、視角、組立樹、爆炸圖、剖面、量測、截圖（STEP / STL / glTF） */
export default function ModelViewer({
  url,
  ext,
  geometryUrl,
  fallback,
  height = 520,
  tool,
  onReady,
  state,
}: {
  url: string;
  ext: string;
  geometryUrl?: string;
  fallback?: { url: string; ext: string } | null;
  height?: number;
  tool?: CustomTool;
  onReady?: (v: Viewer3D) => void;
  /** P95：套用作業指導書步驟畫面（物件換掉時重新套用） */
  state?: StepState | null;
}) {
  const fallbackUrl = fallback?.url;
  const fallbackExt = fallback?.ext;
  const mountRef = useRef<HTMLDivElement>(null);
  const viewer = useRef<Viewer3D | null>(null);
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const [error, setError] = useState("");
  const [mode, setMode] = useState<string>("orbit");
  const [nodes, setNodes] = useState<PartNode[]>([]);
  const [checked, setChecked] = useState<string[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [treeOpen, setTreeOpen] = useState(false);
  const [axis, setAxis] = useState<Axis | "off">("off");
  const [secPos, setSecPos] = useState(50);
  const [flip, setFlip] = useState(false);
  const [explode, setExplode] = useState(0);
  const [level, setLevel] = useState<"top" | "all">("top");
  const [wire, setWire] = useState(false);
  const [ghost, setGhost] = useState(false);
  const [measures, setMeasures] = useState<Measure[]>([]);
  const pending = useRef<{ p: THREE.Vector3; n: THREE.Vector3 | null } | null>(null);
  const down = useRef<[number, number] | null>(null);
  const toolRef = useRef(tool);
  toolRef.current = tool;
  const readyRef = useRef(onReady);
  readyRef.current = onReady;

  const leaves = useMemo(() => leafKeys(nodes), [nodes]);

  useEffect(() => {
    const v = new Viewer3D(mountRef.current!);
    viewer.current = v;
    window.__viewers = [...(window.__viewers ?? []), v];
    let disposed = false;
    setStatus("loading");
    (async () => {
      try {
        const obj = await fetchModel({ url, ext, fallback: fallbackUrl && fallbackExt ? { url: fallbackUrl, ext: fallbackExt } : null });
        if (disposed) return;
        v.add(obj);
        const t = v.tree();
        setNodes(t);
        setChecked(leafKeys(t));
        setStatus("ready");
        readyRef.current?.(v);
        if (geometryUrl && ext !== "stl") writeBackGeometry(geometryUrl, obj);
      } catch (e) {
        if (!disposed) {
          setError((e as Error).message);
          setStatus("error");
        }
      }
    })();
    return () => {
      disposed = true;
      window.__viewers = (window.__viewers ?? []).filter((x) => x !== v);
      v.dispose();
      viewer.current = null;
    };
  }, [url, ext, geometryUrl, fallbackUrl, fallbackExt]);

  // 剖面、爆炸、外觀
  useEffect(() => {
    viewer.current?.setSection(axis === "off" || status !== "ready" ? null : { axis, pos: secPos / 100, flip });
  }, [axis, secPos, flip, status]);
  useEffect(() => {
    if (status === "ready") viewer.current?.explode(explode / 100, level);
    // 爆炸後剖面要跟著零件走：重設一次
    const v = viewer.current;
    if (v && axis !== "off" && status === "ready") v.setSection({ axis, pos: secPos / 100, flip });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [explode, level, status]);
  useEffect(() => {
    viewer.current?.setWireframe(wire);
  }, [wire, status]);

  // 步驟畫面：顯示零件、爆炸、剖面與視角同步到工具列
  useEffect(() => {
    const v = viewer.current;
    if (!v || status !== "ready" || !state) return;
    v.applyState(state, false);
    setChecked(leaves.filter((k) => v.isShown(k)));
    setExplode(Math.round((state.explode?.f ?? 0) * 100));
    setLevel(state.explode?.level ?? "top");
    if (state.section) {
      setAxis(state.section.axis);
      setSecPos(Math.round(state.section.pos * 100));
      setFlip(state.section.flip);
    } else setAxis("off");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state, status]);
  useEffect(() => {
    viewer.current?.setOpacity(ghost ? 0.35 : 1);
  }, [ghost, status]);

  // 量測線與標籤
  useEffect(() => {
    const v = viewer.current;
    if (!v) return;
    v.clear("measure");
    measures.forEach((m, i) => {
      v.dot(m.a, "measure");
      v.dot(m.b, "measure");
      v.line(m.a, m.b, "measure");
      const el = document.createElement("div");
      el.className = "m3-label";
      el.textContent = `${i + 1}. ${fmt(m.a.distanceTo(m.b))}`;
      v.label(m.a.clone().add(m.b).multiplyScalar(0.5), el, "measure");
    });
  }, [measures]);

  const leafOf = useCallback(
    (mesh: THREE.Object3D): string | null => {
      const set = new Set(leaves);
      let o: THREE.Object3D | null = mesh;
      while (o) {
        if (set.has(o.uuid)) return o.uuid;
        o = o.parent;
      }
      return null;
    },
    [leaves],
  );

  function select(key: string | null) {
    setSelected(key);
    viewer.current?.highlight(key);
  }

  function applyChecked(keys: string[]) {
    const set = new Set(keys);
    for (const k of leaves) viewer.current?.setVisible(k, set.has(k));
    setChecked(keys);
  }

  function onClick(e: React.PointerEvent) {
    const v = viewer.current;
    if (!v || status !== "ready") return;
    const hit = v.pick(e.clientX, e.clientY);
    if (mode === "measure") {
      if (!hit) return;
      if (!pending.current) {
        pending.current = { p: hit.point, n: hit.normal };
        v.clear("measure-a");
        v.dot(hit.point, "measure-a", 0xe5484d);
        return;
      }
      const a = pending.current;
      pending.current = null;
      v.clear("measure-a");
      setMeasures((ms) => [...ms, { a: a.p, b: hit.point, na: a.n, nb: hit.normal }]);
      return;
    }
    if (mode !== "orbit" && toolRef.current && mode === toolRef.current.key) {
      if (hit) toolRef.current.onPick(hit, v);
      return;
    }
    select(hit ? leafOf(hit.mesh) : null);
  }

  const sel = selected ? viewer.current?.object(selected) : undefined;
  const selDims = sel ? viewer.current!.dims(sel) : null;
  const selName = selected ? findNode(nodes, selected)?.title : null;
  const views: { key: ViewPreset | "fit"; label: string }[] = [
    { key: "iso", label: "等角" },
    { key: "front", label: "正視" },
    { key: "top", label: "上視" },
    { key: "right", label: "右視" },
  ];

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }} data-testid="m3-viewer">
      <Space wrap size={[8, 6]}>
        <Segmented
          size="small"
          value={mode}
          data-testid="m3-mode"
          onChange={(k) => {
            pending.current = null;
            viewer.current?.clear("measure-a");
            setMode(String(k));
          }}
          options={[
            { value: "orbit", label: "旋轉選取", icon: <DragOutlined /> },
            { value: "measure", label: "量測", icon: <ColumnWidthOutlined /> },
            ...(tool ? [{ value: tool.key, label: tool.label, icon: tool.icon }] : []),
          ]}
        />
        <Dropdown
          menu={{ items: views.map((x) => ({ key: x.key, label: x.label })), onClick: ({ key }) => viewer.current?.view(key as ViewPreset) }}
        >
          <Button size="small" icon={<EyeOutlined />}>
            視角
          </Button>
        </Dropdown>
        <Button
          size="small"
          icon={<ApartmentOutlined />}
          type={treeOpen ? "primary" : "default"}
          onClick={() => setTreeOpen((x) => !x)}
          data-testid="m3-tree-btn"
        >
          組立樹
        </Button>
        <Space size={4}>
          <Typography.Text style={{ fontSize: 12 }}>剖面</Typography.Text>
          <Select
            size="small"
            style={{ width: 64 }}
            value={axis}
            data-testid="m3-sec-axis"
            onChange={setAxis}
            options={[
              { value: "off", label: "關" },
              { value: "x", label: "X" },
              { value: "y", label: "Y" },
              { value: "z", label: "Z" },
            ]}
          />
          {axis !== "off" && (
            <>
              <Slider style={{ width: 110, margin: "0 6px" }} value={secPos} onChange={setSecPos} tooltip={{ formatter: (x) => `${x}%` }} />
              <Checkbox checked={flip} onChange={(e) => setFlip(e.target.checked)}>
                反向
              </Checkbox>
            </>
          )}
        </Space>
        <Space size={4}>
          <Typography.Text style={{ fontSize: 12 }}>爆炸</Typography.Text>
          <span data-testid="m3-explode" style={{ display: "inline-block" }}>
            <Slider style={{ width: 110, margin: "0 6px" }} value={explode} onChange={setExplode} tooltip={{ formatter: (x) => `${x}%` }} />
          </span>
          {explode > 0 && (
            <Segmented
              size="small"
              value={level}
              onChange={(x) => setLevel(x as "top" | "all")}
              options={[
                { value: "top", label: "第一層" },
                { value: "all", label: "全部零件" },
              ]}
            />
          )}
        </Space>
        <Checkbox checked={wire} onChange={(e) => setWire(e.target.checked)}>
          線框
        </Checkbox>
        <Checkbox checked={ghost} onChange={(e) => setGhost(e.target.checked)}>
          半透明
        </Checkbox>
        <Tooltip title="下載目前畫面">
          <Button
            size="small"
            icon={<CameraOutlined />}
            data-testid="m3-shot"
            onClick={() => {
              const a = document.createElement("a");
              a.href = viewer.current!.screenshot();
              a.download = "3D 檢視.png";
              a.click();
            }}
          />
        </Tooltip>
      </Space>
      {mode !== "orbit" && (
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          {mode === "measure" ? "依序點兩個表面點量距離；兩點都在平面上時會一併顯示兩面夾角" : tool?.hint}
        </Typography.Text>
      )}
      <div style={{ position: "relative", width: "100%", height, border: "1px solid #f0f0f0", borderRadius: 6, overflow: "hidden" }}>
        <div
          ref={mountRef}
          data-testid="m3-canvas"
          style={{ position: "absolute", inset: 0, cursor: mode === "orbit" ? "grab" : "crosshair" }}
          onPointerDown={(e) => {
            down.current = [e.clientX, e.clientY];
          }}
          onPointerUp={(e) => {
            const d = down.current;
            down.current = null;
            if (d && Math.hypot(e.clientX - d[0], e.clientY - d[1]) < 5) onClick(e);
          }}
        />
        {treeOpen && status === "ready" && (
          <div
            style={{ position: "absolute", top: 8, left: 8, bottom: 8, width: 260, background: "rgba(255,255,255,.96)", borderRadius: 6, padding: 8, boxShadow: "0 2px 8px rgba(0,0,0,.12)" }}
          >
            <AssemblyTree
              nodes={nodes}
              checked={checked}
              selected={selected}
              onCheck={applyChecked}
              onSelect={(k) => {
                select(k);
                const o = k ? viewer.current?.object(k) : undefined;
                if (o) viewer.current!.focus(new THREE.Box3().setFromObject(o).getCenter(new THREE.Vector3()), viewer.current!.size * 0.6);
              }}
              onIsolate={(k) => {
                const n = findNode(nodes, k);
                if (n) applyChecked(leafKeys([n]));
              }}
            />
          </div>
        )}
        {(selName || measures.length > 0) && (
          <div
            data-testid="m3-info"
            style={{ position: "absolute", right: 8, bottom: 8, maxWidth: 360, background: "rgba(255,255,255,.96)", borderRadius: 6, padding: "6px 10px", fontSize: 12, boxShadow: "0 2px 8px rgba(0,0,0,.12)" }}
          >
            {selName && selDims && (
              <div data-testid="m3-part">
                <b>{selName}</b>　外框 {selDims.map(fmt).join(" × ")}
              </div>
            )}
            {measures.map((m, i) => {
              const d = m.b.clone().sub(m.a);
              const ang = m.na && m.nb ? (m.na.angleTo(m.nb) * 180) / Math.PI : null;
              return (
                <div key={i} data-testid="m3-measure">
                  {i + 1}. 距離 <b>{fmt(d.length())}</b>（ΔX {fmt(d.x)}、ΔY {fmt(d.y)}、ΔZ {fmt(d.z)}）
                  {ang !== null && `・兩面夾角 ${ang.toFixed(1)}°`}
                </div>
              );
            })}
            {measures.length > 0 && (
              <Button size="small" type="link" icon={<ClearOutlined />} style={{ padding: 0 }} onClick={() => setMeasures([])}>
                清除量測
              </Button>
            )}
          </div>
        )}
        {status === "loading" && (
          <div style={{ position: "absolute", inset: 0, display: "grid", placeItems: "center" }}>
            <Spin tip="載入 3D 模型中…">
              <div style={{ width: 160 }} />
            </Spin>
          </div>
        )}
        {status === "error" && (
          <div style={{ position: "absolute", inset: 16 }}>
            <Alert type="error" message="無法顯示 3D 模型" description={error} />
          </div>
        )}
      </div>
      <style>{`.m3-label{background:#1d4ed8;color:#fff;padding:1px 6px;border-radius:4px;font-size:12px;white-space:nowrap}
.m3-pin{width:22px;height:22px;border-radius:11px;color:#fff;font-size:12px;font-weight:700;display:grid;place-items:center;border:2px solid #fff;box-shadow:0 1px 4px rgba(0,0,0,.4);pointer-events:auto;cursor:pointer;transform:translateY(-11px)}
.m3-pin.active{outline:3px solid #ffd43b}`}</style>
    </div>
  );
}
