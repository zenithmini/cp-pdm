"use client";

import {
  ArrowRightOutlined,
  BorderOutlined,
  CloudOutlined,
  DragOutlined,
  FontSizeOutlined,
  HighlightOutlined,
  LineOutlined,
  ZoomInOutlined,
  ZoomOutOutlined,
} from "@ant-design/icons";
import { Alert, App, Button, Checkbox, Input, Modal, Pagination, Select, Space, Spin, Tooltip, Typography } from "antd";
import dynamic from "next/dynamic";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import MarkupList, { type ListFilter } from "@/components/MarkupList";
import { api, type Markup, type MarkupCounts, type MarkupGeometry, type MarkupKind, type ModelInfo, type PageMeta } from "@/lib/api";

const Markups3D = dynamic(() => import("@/components/model3d/Markups3D"), { ssr: false });

type Tool = "select" | Exclude<MarkupKind, "pin3d">;
const TOOLS: { key: Tool; label: string; icon: React.ReactNode }[] = [
  { key: "select", label: "選取", icon: <DragOutlined /> },
  { key: "rect", label: "矩形", icon: <BorderOutlined /> },
  { key: "cloud", label: "雲形", icon: <CloudOutlined /> },
  { key: "arrow", label: "箭頭", icon: <ArrowRightOutlined /> },
  { key: "line", label: "直線", icon: <LineOutlined /> },
  { key: "text", label: "文字", icon: <FontSizeOutlined /> },
  { key: "pen", label: "手繪", icon: <HighlightOutlined /> },
];
const COLORS = ["#e5484d", "#1677ff", "#2f9e44", "#f08c00", "#7048e8"];

type Props = {
  docId: number;
  /** 可切換的版本 */
  versions: { id: number; label: string }[];
  defaultVersionId: number;
  /** 審核單模式：標註掛在這張審核單，清單只列這張審核單的標註 */
  reviewId?: number;
  /** 審核單模式由外部決定能不能加標註；文件模式由後端回傳 */
  canAdd?: boolean;
  onChanged?: (counts: MarkupCounts) => void;
  height?: number;
};

type Draft = { kind: MarkupKind; geometry: MarkupGeometry };

export type ViewerProps = Omit<Props, "defaultVersionId"> & { versionId: number; onVersion: (id: number) => void };

/** 審查標註：所選版本是 3D 模型時用 3D 標註（P94），否則標在 PDF／圖片頁面上 */
export default function MarkupViewer(props: Props) {
  const [versionId, setVersionId] = useState(props.defaultVersionId);
  const [info, setInfo] = useState<ModelInfo | null>(null);
  useEffect(() => {
    setInfo(null);
    api<ModelInfo>(`/api/documents/${props.docId}/versions/${versionId}/model`)
      .then(setInfo)
      .catch(() => setInfo({ is_model: false, version: { id: versionId, label: "" } }));
  }, [props.docId, versionId]);
  if (!info || info.version.id !== versionId)
    return (
      <div style={{ padding: 48, textAlign: "center" }}>
        <Spin />
      </div>
    );
  const p: ViewerProps = { ...props, versionId, onVersion: setVersionId };
  return info.is_model ? <Markups3D {...p} model={info} /> : <MarkupViewer2D {...p} />;
}

/** 雲形：沿矩形順時針畫一圈向外凸的小弧。 */
function cloudPath(x: number, y: number, w: number, h: number, unit: number) {
  const r = Math.max(unit * 0.6, Math.min(w, h) / 8);
  const edge = (x1: number, y1: number, x2: number, y2: number) => {
    const len = Math.hypot(x2 - x1, y2 - y1);
    const n = Math.max(1, Math.round(len / (r * 1.6)));
    let d = "";
    for (let i = 1; i <= n; i++) {
      const px = x1 + ((x2 - x1) * i) / n;
      const py = y1 + ((y2 - y1) * i) / n;
      const rr = len / n / 1.6;
      d += ` A ${rr} ${rr} 0 0 1 ${px} ${py}`;
    }
    return d;
  };
  return `M ${x} ${y}` + edge(x, y, x + w, y) + edge(x + w, y, x + w, y + h) + edge(x + w, y + h, x, y + h) + edge(x, y + h, x, y) + " Z";
}

function anchor(m: { kind: MarkupKind; geometry: MarkupGeometry }): [number, number] {
  const g = m.geometry;
  if (m.kind === "pen") return g.points?.[0] ?? [0, 0];
  if (m.kind === "arrow" || m.kind === "line") return [g.x1 ?? 0, g.y1 ?? 0];
  return [g.x ?? 0, g.y ?? 0];
}

function normRect(a: [number, number], b: [number, number]): MarkupGeometry {
  return { x: Math.min(a[0], b[0]), y: Math.min(a[1], b[1]), w: Math.abs(a[0] - b[0]), h: Math.abs(a[1] - b[1]) };
}

/** 圖面審查標註：頁面圖上疊 SVG，右側是意見清單。座標以頁面比例（0～1）存。 */
function MarkupViewer2D({ docId, versions, versionId, onVersion: setVersionId, reviewId, canAdd, onChanged, height = 680 }: ViewerProps) {
  const { message } = App.useApp();
  const [meta, setMeta] = useState<PageMeta | null>(null);
  const [metaError, setMetaError] = useState<string | null>(null);
  const [page, setPage] = useState(0);
  const [zoom, setZoom] = useState(1);
  const [items, setItems] = useState<Markup[]>([]);
  const [serverCanAdd, setServerCanAdd] = useState(false);
  const [tool, setTool] = useState<Tool>("select");
  const [color, setColor] = useState(COLORS[0]);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [pending, setPending] = useState<Draft | null>(null);
  const [comment, setComment] = useState("");
  const [saving, setSaving] = useState(false);
  const [selected, setSelected] = useState<number | null>(null);
  const [flash, setFlash] = useState(0);
  const [showOther, setShowOther] = useState(false);
  const [filter, setFilter] = useState<ListFilter>("unresolved");
  const [imgLoading, setImgLoading] = useState(true);
  const svgRef = useRef<SVGSVGElement>(null);
  const start = useRef<[number, number] | null>(null);
  const scroller = useRef<HTMLDivElement>(null);

  const allowed = reviewId !== undefined ? !!canAdd : serverCanAdd;
  const changed = useRef(onChanged);
  changed.current = onChanged;

  const loadItems = useCallback(async () => {
    if (reviewId !== undefined) {
      const res = await api<{ items: Markup[]; counts: MarkupCounts }>(`/api/reviews/${reviewId}/markups`);
      const mine = res.items.filter((m) => m.document_id === docId);
      setItems(mine);
      changed.current?.(res.counts);
    } else {
      const res = await api<{ items: Markup[]; counts: MarkupCounts; can_add: boolean }>(`/api/documents/${docId}/markups`);
      setItems(res.items);
      setServerCanAdd(res.can_add);
      changed.current?.(res.counts);
    }
  }, [docId, reviewId]);

  useEffect(() => {
    loadItems().catch((e) => message.error(e.message));
  }, [loadItems, message]);

  useEffect(() => {
    setMeta(null);
    setMetaError(null);
    api<PageMeta>(`/api/documents/${docId}/versions/${versionId}/pages`)
      .then((m) => {
        setMeta(m);
        setPage((p) => Math.min(p, m.pages.length - 1));
      })
      .catch((e) => setMetaError(e.message));
  }, [docId, versionId]);

  useEffect(() => setImgLoading(true), [docId, versionId, page]);

  const numbers = useMemo(() => new Map(items.map((m, i) => [m.id, i + 1])), [items]);
  const pageInfo = meta?.pages[page];
  const W = pageInfo?.width ?? 1;
  const H = pageInfo?.height ?? 1;
  const unit = Math.max(W, H) / 100; // 1% 長邊，畫箭頭與文字用

  const visible = items.filter(
    (m) =>
      m.kind !== "pin3d" &&
      m.page === page &&
      (m.version.id === versionId || showOther) &&
      (filter === "all" || (filter === "unresolved" ? m.status === "open" || m.status === "answered" : m.status === "closed" || m.status === "rejected") || m.id === selected),
  );

  function toPage(e: React.PointerEvent): [number, number] {
    const r = svgRef.current!.getBoundingClientRect();
    const x = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
    const y = Math.min(1, Math.max(0, (e.clientY - r.top) / r.height));
    return [Number(x.toFixed(5)), Number(y.toFixed(5))];
  }

  function geometryFor(kind: MarkupKind, a: [number, number], b: [number, number], prev?: MarkupGeometry): MarkupGeometry {
    if (kind === "rect" || kind === "cloud") return normRect(a, b);
    if (kind === "arrow" || kind === "line") return { x1: a[0], y1: a[1], x2: b[0], y2: b[1] };
    if (kind === "text") return { x: b[0], y: b[1] };
    return { points: [...(prev?.points ?? [a]), b] };
  }

  function onDown(e: React.PointerEvent) {
    if (tool === "select" || !allowed) return;
    e.preventDefault();
    (e.target as Element).setPointerCapture?.(e.pointerId);
    const p = toPage(e);
    start.current = p;
    setDraft({ kind: tool, geometry: geometryFor(tool, p, p) });
  }
  function onMove(e: React.PointerEvent) {
    if (!start.current || !draft) return;
    const p = toPage(e);
    setDraft({ kind: draft.kind, geometry: geometryFor(draft.kind, start.current, p, draft.geometry) });
  }
  function onUp() {
    if (!start.current || !draft) return;
    start.current = null;
    const g = draft.geometry;
    const tiny =
      ((draft.kind === "rect" || draft.kind === "cloud") && ((g.w ?? 0) < 0.004 || (g.h ?? 0) < 0.004)) ||
      ((draft.kind === "arrow" || draft.kind === "line") && Math.hypot((g.x2 ?? 0) - (g.x1 ?? 0), (g.y2 ?? 0) - (g.y1 ?? 0)) < 0.006) ||
      (draft.kind === "pen" && (g.points?.length ?? 0) < 3);
    if (tiny) {
      setDraft(null);
      return;
    }
    setComment("");
    setPending(draft);
  }

  async function save() {
    if (!pending) return;
    if (!comment.trim()) {
      message.warning("請填寫意見內容");
      return;
    }
    setSaving(true);
    try {
      const m = await api<Markup>(`/api/documents/${docId}/markups`, {
        method: "POST",
        json: { version_id: versionId, review_id: reviewId ?? null, page, kind: pending.kind, geometry: pending.geometry, color, comment },
      });
      setPending(null);
      setDraft(null);
      setSelected(m.id);
      if (filter === "resolved") setFilter("unresolved");
      await loadItems();
      message.success("已加入審查意見");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  function focus(m: Markup) {
    setSelected(m.id);
    setPage(m.page);
    if (m.version.id !== versionId) {
      if (versions.some((v) => v.id === m.version.id) && reviewId === undefined) setVersionId(m.version.id);
      else setShowOther(true);
    }
    setFlash((f) => f + 1);
    // 捲到標註位置
    requestAnimationFrame(() => {
      const s = scroller.current;
      const svg = svgRef.current;
      if (!s || !svg) return;
      const [ax, ay] = anchor(m);
      const r = svg.getBoundingClientRect();
      s.scrollTo({ left: Math.max(0, ax * r.width - s.clientWidth / 2), top: Math.max(0, ay * r.height - s.clientHeight / 2), behavior: "smooth" });
    });
  }

  function shape(m: { id?: number; kind: MarkupKind; geometry: MarkupGeometry; color: string; comment?: string }, opts: { dim?: boolean; active?: boolean }) {
    const g = m.geometry;
    const sw = opts.active ? 3.5 : 2;
    const common = {
      stroke: m.color,
      strokeWidth: sw,
      fill: "none",
      vectorEffect: "non-scaling-stroke" as const,
      strokeDasharray: opts.dim ? "6 4" : undefined,
      strokeLinejoin: "round" as const,
      strokeLinecap: "round" as const,
    };
    switch (m.kind) {
      case "rect":
        return <rect x={g.x! * W} y={g.y! * H} width={g.w! * W} height={g.h! * H} {...common} />;
      case "cloud":
        return <path d={cloudPath(g.x! * W, g.y! * H, g.w! * W, g.h! * H, unit)} {...common} />;
      case "line":
        return <line x1={g.x1! * W} y1={g.y1! * H} x2={g.x2! * W} y2={g.y2! * H} {...common} />;
      case "arrow": {
        const x1 = g.x1! * W,
          y1 = g.y1! * H,
          x2 = g.x2! * W,
          y2 = g.y2! * H;
        const a = Math.atan2(y2 - y1, x2 - x1);
        const s = unit * 1.6;
        const p1 = [x2 - s * Math.cos(a - 0.45), y2 - s * Math.sin(a - 0.45)];
        const p2 = [x2 - s * Math.cos(a + 0.45), y2 - s * Math.sin(a + 0.45)];
        return (
          <g>
            <line x1={x1} y1={y1} x2={x2} y2={y2} {...common} />
            <polygon points={`${x2},${y2} ${p1[0]},${p1[1]} ${p2[0]},${p2[1]}`} fill={m.color} stroke="none" opacity={opts.dim ? 0.6 : 1} />
          </g>
        );
      }
      case "pen":
        return <polyline points={(g.points ?? []).map(([x, y]) => `${x * W},${y * H}`).join(" ")} {...common} />;
      case "text": {
        const text = (m.comment ?? "").split("\n")[0].slice(0, 40) || "文字";
        return (
          <text
            x={g.x! * W}
            y={g.y! * H}
            fill={m.color}
            fontSize={unit * 1.8}
            fontWeight={600}
            stroke="#fff"
            strokeWidth={unit * 0.35}
            paintOrder="stroke"
            dominantBaseline="hanging"
            opacity={opts.dim ? 0.7 : 1}
          >
            {text}
          </text>
        );
      }
    }
  }

  if (metaError) return <Alert type="info" showIcon message="這個版本無法標註" description={metaError} />;

  return (
    <div style={{ display: "flex", gap: 12, alignItems: "stretch" }}>
      <div style={{ flex: 1, minWidth: 0, display: "flex", flexDirection: "column", gap: 8 }}>
        <Space wrap size={[8, 6]}>
          {allowed && (
            <Space.Compact>
              {TOOLS.map((t) => (
                <Tooltip key={t.key} title={t.label}>
                  <Button
                    aria-label={t.label}
                    aria-pressed={tool === t.key}
                    type={tool === t.key ? "primary" : "default"}
                    icon={t.icon}
                    onClick={() => setTool(t.key)}
                  />
                </Tooltip>
              ))}
            </Space.Compact>
          )}
          {allowed && (
            <Space size={4} aria-label="顏色">
              {COLORS.map((c) => (
                <button
                  key={c}
                  type="button"
                  aria-label={`顏色 ${c}`}
                  onClick={() => setColor(c)}
                  style={{
                    width: 20,
                    height: 20,
                    borderRadius: 10,
                    background: c,
                    border: color === c ? "2px solid #000" : "2px solid #fff",
                    boxShadow: "0 0 0 1px #d9d9d9",
                    cursor: "pointer",
                    padding: 0,
                  }}
                />
              ))}
            </Space>
          )}
          {versions.length > 1 && reviewId === undefined && (
            <Select
              aria-label="版本"
              size="middle"
              style={{ width: 120 }}
              value={versionId}
              onChange={(v) => setVersionId(v)}
              options={versions.map((v) => ({ value: v.id, label: v.label }))}
            />
          )}
          <Space.Compact>
            <Button aria-label="縮小" icon={<ZoomOutOutlined />} disabled={zoom <= 1} onClick={() => setZoom((z) => Math.max(1, z - 0.5))} />
            <Button onClick={() => setZoom(1)}>{Math.round(zoom * 100)}%</Button>
            <Button aria-label="放大" icon={<ZoomInOutlined />} disabled={zoom >= 4} onClick={() => setZoom((z) => Math.min(4, z + 0.5))} />
          </Space.Compact>
          <Checkbox checked={showOther} onChange={(e) => setShowOther(e.target.checked)}>
            疊上其他版本的標註
          </Checkbox>
          {meta && meta.pages.length > 1 && (
            <Pagination simple size="small" current={page + 1} total={meta.pages.length} pageSize={1} onChange={(p) => setPage(p - 1)} />
          )}
        </Space>
        {allowed && tool !== "select" && (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            在圖面上{tool === "text" ? "點一下放置文字" : "按住拖曳畫出標註"}，放開後填寫意見
          </Typography.Text>
        )}
        <div
          ref={scroller}
          style={{ height, overflow: "auto", background: "#f5f5f5", border: "1px solid #f0f0f0", borderRadius: 8, position: "relative" }}
        >
          {!meta ? (
            <div style={{ padding: 48, textAlign: "center" }}>
              <Spin />
            </div>
          ) : (
            <div style={{ position: "relative", width: `${zoom * 100}%`, margin: "0 auto" }}>
              <img
                key={`${versionId}-${page}`}
                src={`/api/documents/${docId}/versions/${versionId}/pages/${page}.png`}
                alt={`第 ${page + 1} 頁`}
                onLoad={() => setImgLoading(false)}
                style={{ width: "100%", display: "block", background: "#fff" }}
                draggable={false}
              />
              {imgLoading && (
                <div style={{ position: "absolute", top: 24, left: 0, right: 0, textAlign: "center" }}>
                  <Spin />
                </div>
              )}
              <svg
                ref={svgRef}
                data-testid="markup-canvas"
                viewBox={`0 0 ${W} ${H}`}
                preserveAspectRatio="none"
                onPointerDown={onDown}
                onPointerMove={onMove}
                onPointerUp={onUp}
                style={{
                  position: "absolute",
                  inset: 0,
                  width: "100%",
                  height: "100%",
                  cursor: allowed && tool !== "select" ? "crosshair" : "default",
                  touchAction: allowed && tool !== "select" ? "none" : "auto",
                }}
              >
                {visible.map((m) => {
                  const dim = m.version.id !== versionId;
                  const active = selected === m.id;
                  const [ax, ay] = anchor(m);
                  const n = numbers.get(m.id);
                  return (
                    <g
                      key={m.id}
                      data-testid={`markup-shape-${m.id}`}
                      style={{ cursor: "pointer", opacity: m.status === "closed" || m.status === "rejected" ? 0.55 : 1 }}
                      onPointerDown={(e) => {
                        if (tool !== "select") return;
                        e.stopPropagation();
                        setSelected(m.id);
                      }}
                    >
                      {active && <g key={flash} className="pdm-markup-flash">{shape({ ...m, color: "#ffd43b" }, { active: true })}</g>}
                      {shape(m, { dim, active })}
                      <circle cx={ax * W} cy={ay * H} r={unit * 1.1} fill={m.color} stroke="#fff" strokeWidth={unit * 0.2} />
                      <text
                        x={ax * W}
                        y={ay * H}
                        fill="#fff"
                        fontSize={unit * 1.2}
                        fontWeight={700}
                        textAnchor="middle"
                        dominantBaseline="central"
                        style={{ pointerEvents: "none" }}
                      >
                        {n}
                      </text>
                    </g>
                  );
                })}
                {(draft || pending) && <g>{shape({ ...(pending ?? draft)!, color, comment }, { dim: false })}</g>}
              </svg>
            </div>
          )}
        </div>
      </div>
      <div style={{ width: 340, flexShrink: 0, height: height + 40, overflow: "auto" }}>
        <MarkupList
          items={items}
          numbers={numbers}
          currentVersionId={versionId}
          selectedId={selected}
          filter={filter}
          onFilter={setFilter}
          onSelect={focus}
          onChanged={() => loadItems().catch((e) => message.error(e.message))}
        />
      </div>
      <Modal
        title="新增審查意見"
        open={!!pending}
        onOk={save}
        okText="加入"
        confirmLoading={saving}
        onCancel={() => {
          setPending(null);
          setDraft(null);
        }}
        destroyOnHidden
      >
        <Typography.Paragraph type="secondary">
          第 {page + 1} 頁・{TOOLS.find((t) => t.key === pending?.kind)?.label}
          {reviewId === undefined ? "" : "・會列入審核單的意見清單"}
        </Typography.Paragraph>
        <Input.TextArea
          aria-label="意見內容"
          rows={4}
          autoFocus
          maxLength={2000}
          value={comment}
          onChange={(e) => setComment(e.target.value)}
          placeholder="例：孔位尺寸缺公差，請補上 ±0.05"
        />
      </Modal>
      <style>{`.pdm-markup-flash{animation:pdmFlash 1.2s ease-out 2 forwards}@keyframes pdmFlash{0%{opacity:1}100%{opacity:0}}`}</style>
    </div>
  );
}
