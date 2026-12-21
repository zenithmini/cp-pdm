"use client";

import { Card, Col, Row, Statistic, Tag, Tooltip, Typography } from "antd";
import Link from "next/link";
import { useMemo, useRef, useState } from "react";
import type { SpcCapability, SpcDetail, SpcDocLink, SpcPoint } from "@/lib/api";

/** P80 SPC 圖表元件：管制圖、直方圖、能力指標。自製 SVG，單一座標軸、細線；異常點以紅色＋菱形標示（顏色加形狀雙重標示）。 */

const C = {
  data: "#2f6fdb",
  cl: "#475467",
  limit: "#667085",
  spec: "#7a3fc8",
  alarm: "#d92d20",
  excluded: "#98a2b3",
  grid: "#eaecf0",
  text: "#344054",
  muted: "#667085",
  bar: "#9db8ef",
  curve: "#1d3f8f",
};

export function fmt(v: number | null | undefined, nd = 4): string {
  if (v === null || v === undefined) return "—";
  const a = Math.abs(v);
  if (a >= 1e6) return v.toExponential(2);
  if (a !== 0 && a < 0.001) return String(Number(v.toPrecision(3)));
  return String(Number(v.toFixed(nd)));
}

export function cpkColor(cpk: number | null, target: number, enough = true): string | undefined {
  if (cpk === null || !enough) return undefined;
  if (cpk < 1) return "red";
  if (cpk < target) return "orange";
  return "green";
}

export function CpkTag({ cpk, target, enough }: { cpk: number | null; target: number; enough: boolean }) {
  if (cpk === null) return <Typography.Text type="secondary">—</Typography.Text>;
  if (!enough)
    return (
      <Tooltip title="資料點數不足，僅供參考">
        <Tag>{cpk.toFixed(2)}（資料不足）</Tag>
      </Tooltip>
    );
  return <Tag color={cpkColor(cpk, target)}>{cpk.toFixed(2)}</Tag>;
}

interface Line {
  y: number | null | undefined;
  label: string;
  color: string;
  dash?: string;
}

const W = 860;
const PAD = { l: 64, r: 92, t: 12, b: 26 };

/** 管制圖：X̄／I 或 R／MR。excluded 的點畫空心灰點、不連線。 */
export function ControlChart({
  points,
  value,
  lines,
  height = 240,
  title,
  testId,
  unit = "",
  flag = (p) => p.rules.length > 0,
}: {
  points: SpcPoint[];
  value: (p: SpcPoint) => number | null;
  /** 這張圖要標成判異的點（R／MR 圖只看 r6） */
  flag?: (p: SpcPoint) => boolean;
  lines: Line[];
  height?: number;
  title: string;
  testId?: string;
  unit?: string;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const shown = points.filter((p) => !p.short);
  const vals = shown.map(value);
  const ref = lines.map((l) => l.y).filter((y): y is number => y !== null && y !== undefined);
  const nums = vals.filter((v): v is number => v !== null);
  if (!nums.length) return <Typography.Text type="secondary">沒有資料</Typography.Text>;
  let lo = Math.min(...nums, ...ref);
  let hi = Math.max(...nums, ...ref);
  if (hi - lo < 1e-12) {
    lo -= 1;
    hi += 1;
  }
  const pad = (hi - lo) * 0.08;
  lo = lo >= 0 ? Math.max(0, lo - pad) : lo - pad; // 全距、移動全距不會是負的
  hi += pad;
  const iw = W - PAD.l - PAD.r;
  const ih = height - PAD.t - PAD.b;
  const xs = (i: number) => PAD.l + (shown.length <= 1 ? iw / 2 : (iw * i) / (shown.length - 1));
  const ys = (v: number) => PAD.t + ih - ((v - lo) / (hi - lo)) * ih;
  const ticks = Array.from({ length: 5 }, (_, i) => lo + ((hi - lo) * i) / 4);
  const step = shown.length <= 1 ? iw : iw / (shown.length - 1);
  // 連線：排除的點斷開
  const segs: string[] = [];
  let cur: string[] = [];
  shown.forEach((p, i) => {
    const v = vals[i];
    if (v === null || p.excluded) {
      if (cur.length > 1) segs.push(cur.join(" "));
      cur = [];
      return;
    }
    cur.push(`${xs(i).toFixed(1)},${ys(v).toFixed(1)}`);
  });
  if (cur.length > 1) segs.push(cur.join(" "));
  const labelEvery = Math.max(1, Math.ceil(shown.length / 12));
  const hp = hover !== null ? shown[hover] : null;
  const hv = hover !== null ? vals[hover] : null;
  return (
    <div ref={box} style={{ position: "relative" }} data-testid={testId}>
      <Typography.Text strong style={{ fontSize: 13 }}>
        {title}
      </Typography.Text>
      <svg viewBox={`0 0 ${W} ${height}`} width="100%" role="img" aria-label={title} style={{ display: "block", overflow: "visible" }} onMouseLeave={() => setHover(null)}>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={PAD.l} x2={PAD.l + iw} y1={ys(t)} y2={ys(t)} stroke={C.grid} strokeWidth={1} />
            <text x={PAD.l - 6} y={ys(t) + 4} textAnchor="end" fontSize={11} fill={C.muted}>
              {fmt(t)}
            </text>
          </g>
        ))}
        {lines.map((l) =>
          l.y === null || l.y === undefined ? null : (
            <g key={l.label}>
              <line x1={PAD.l} x2={PAD.l + iw} y1={ys(l.y)} y2={ys(l.y)} stroke={l.color} strokeWidth={1.25} strokeDasharray={l.dash} />
              <text x={PAD.l + iw + 6} y={ys(l.y) + 4} fontSize={11} fill={C.text}>
                {l.label} {fmt(l.y)}
              </text>
            </g>
          ),
        )}
        {segs.map((s, i) => (
          <polyline key={i} points={s} fill="none" stroke={C.data} strokeWidth={2} strokeLinejoin="round" />
        ))}
        {shown.map((p, i) => {
          const v = vals[i];
          if (v === null) return null;
          const x = xs(i);
          const y = ys(v);
          const bad = flag(p) && !p.excluded;
          if (p.excluded) return <circle key={p.key} cx={x} cy={y} r={4} fill="#fff" stroke={C.excluded} strokeWidth={1.5} />;
          if (bad)
            return (
              <path key={p.key} d={`M${x} ${y - 6} L${x + 6} ${y} L${x} ${y + 6} L${x - 6} ${y} Z`} fill={C.alarm} stroke="#fff" strokeWidth={2} data-testid="spc-alarm-point" />
            );
          return <circle key={p.key} cx={x} cy={y} r={hover === i ? 5 : 4} fill={C.data} stroke="#fff" strokeWidth={2} />;
        })}
        {shown.map((p, i) =>
          i % labelEvery === 0 ? (
            <text key={`l${p.key}`} x={xs(i)} y={height - 6} textAnchor="middle" fontSize={10} fill={C.muted}>
              {p.label.length > 10 ? p.label.slice(0, 10) + "…" : p.label}
            </text>
          ) : null,
        )}
        {hover !== null && <line x1={xs(hover)} x2={xs(hover)} y1={PAD.t} y2={PAD.t + ih} stroke={C.limit} strokeWidth={1} strokeDasharray="2 3" />}
        {/* 滑鼠感應區：比點大，整欄 */}
        {shown.map((p, i) => (
          <rect key={`h${p.key}`} x={xs(i) - step / 2} y={PAD.t} width={Math.max(step, 6)} height={ih} fill="transparent" onMouseEnter={() => setHover(i)} />
        ))}
      </svg>
      {hp && hv !== null && (
        <div
          style={{
            position: "absolute",
            left: `${(xs(hover!) / W) * 100}%`,
            top: 20,
            transform: xs(hover!) > W * 0.6 ? "translateX(-105%)" : "translateX(12px)",
            background: "#fff",
            border: "1px solid #d0d5dd",
            borderRadius: 6,
            padding: "6px 10px",
            fontSize: 12,
            boxShadow: "0 4px 12px rgba(16,24,40,.12)",
            pointerEvents: "none",
            whiteSpace: "nowrap",
            zIndex: 5,
          }}
          data-testid="spc-tooltip"
        >
          <div style={{ fontWeight: 600 }}>{hp.label}</div>
          <div>
            {fmt(hv, 6)} {unit}　{hp.date}
          </div>
          {hp.values.length > 1 && <div style={{ color: C.muted }}>樣品：{hp.values.map((v) => fmt(v, 6)).join("、")}</div>}
          {hp.supplier && <div style={{ color: C.muted }}>廠商：{hp.supplier}</div>}
          {hp.excluded && <div style={{ color: C.muted }}>已排除：{hp.exclude_reason}</div>}
          {flag(hp) && !hp.excluded && <div style={{ color: C.alarm }}>◆ 判異：{hp.rules.map((r) => r.toUpperCase()).join("、")}</div>}
        </div>
      )}
    </div>
  );
}

/** 直方圖＋常態曲線＋規格線。 */
export function Histogram({ d }: { d: SpcDetail }) {
  const { bins, curve } = d.histogram;
  const height = 220;
  const w = 520;
  const pad = { l: 40, r: 14, t: 22, b: 30 };
  const [hover, setHover] = useState<number | null>(null);
  const geo = useMemo(() => {
    if (!bins.length) return null;
    const lo = Math.min(bins[0].lo, ...(d.lsl !== null ? [d.lsl] : []));
    const hi = Math.max(bins[bins.length - 1].hi, ...(d.usl !== null ? [d.usl] : []));
    const top = Math.max(...bins.map((b) => b.count), ...curve.map((c) => c.y), 1);
    return { lo, hi, top };
  }, [bins, curve, d.lsl, d.usl]);
  if (!geo) return <Typography.Text type="secondary">沒有資料</Typography.Text>;
  const iw = w - pad.l - pad.r;
  const ih = height - pad.t - pad.b;
  const xs = (v: number) => pad.l + ((v - geo.lo) / (geo.hi - geo.lo || 1)) * iw;
  const ys = (v: number) => pad.t + ih - (v / geo.top) * ih;
  const spec: Line[] = [
    { y: d.lsl, label: "LSL", color: C.spec, dash: "5 4" },
    { y: d.usl, label: "USL", color: C.spec, dash: "5 4" },
    { y: d.capability.mean, label: "平均", color: C.cl },
  ];
  const hb = hover !== null ? bins[hover] : null;
  return (
    <div style={{ position: "relative" }} data-testid="spc-histogram">
      <Typography.Text strong style={{ fontSize: 13 }}>
        分布（{d.capability.count} 個值）
      </Typography.Text>
      <svg viewBox={`0 0 ${w} ${height}`} width="100%" role="img" aria-label="量測值分布直方圖" style={{ display: "block" }} onMouseLeave={() => setHover(null)}>
        <line x1={pad.l} x2={pad.l + iw} y1={pad.t + ih} y2={pad.t + ih} stroke={C.grid} />
        {bins.map((b, i) => {
          const x0 = xs(b.lo) + 1;
          const x1 = xs(b.hi) - 1;
          const y = ys(b.count);
          return (
            <g key={i} onMouseEnter={() => setHover(i)}>
              <path
                d={`M${x0} ${pad.t + ih} L${x0} ${Math.min(y + 4, pad.t + ih)} Q${x0} ${y} ${x0 + 4} ${y} L${x1 - 4} ${y} Q${x1} ${y} ${x1} ${Math.min(y + 4, pad.t + ih)} L${x1} ${pad.t + ih} Z`}
                fill={hover === i ? C.data : C.bar}
                opacity={b.count ? 1 : 0}
              />
              <rect x={x0 - 1} y={pad.t} width={Math.max(x1 - x0 + 2, 4)} height={ih} fill="transparent" />
            </g>
          );
        })}
        {curve.length > 1 && (
          <polyline points={curve.map((c) => `${xs(c.x).toFixed(1)},${ys(c.y).toFixed(1)}`).join(" ")} fill="none" stroke={C.curve} strokeWidth={2} />
        )}
        {spec.map((l) =>
          l.y === null || l.y === undefined ? null : (
            <g key={l.label}>
              <line x1={xs(l.y)} x2={xs(l.y)} y1={pad.t - 4} y2={pad.t + ih} stroke={l.color} strokeWidth={1.25} strokeDasharray={l.dash} />
              <text x={xs(l.y)} y={pad.t - 8} textAnchor="middle" fontSize={11} fill={C.text}>
                {l.label}
              </text>
            </g>
          ),
        )}
        {[geo.lo, (geo.lo + geo.hi) / 2, geo.hi].map((t) => (
          <text key={t} x={xs(t)} y={height - 8} textAnchor="middle" fontSize={10} fill={C.muted}>
            {fmt(t)}
          </text>
        ))}
      </svg>
      {hb && (
        <div style={{ position: "absolute", right: 8, top: 0, fontSize: 12, background: "#fff", border: "1px solid #d0d5dd", borderRadius: 6, padding: "4px 8px" }}>
          {fmt(hb.lo)}～{fmt(hb.hi)}：{hb.count} 個
        </div>
      )}
    </div>
  );
}

export function CapabilityCards({ cap, unit }: { cap: SpcCapability; unit: string }) {
  const color = (v: number | null) => (v === null || !cap.enough ? undefined : v < 1 ? "#b42318" : v < cap.target ? "#b54708" : "#067647");
  const idx = (label: string, v: number | null, hint: string) => (
    <Col xs={12} sm={8} md={4}>
      <Tooltip title={hint}>
        <Statistic title={label} value={v === null ? "—" : v.toFixed(2)} valueStyle={{ color: color(v), fontSize: 22 }} />
      </Tooltip>
    </Col>
  );
  return (
    <Card size="small" data-testid="spc-capability">
      <Row gutter={[12, 12]}>
        {idx("Cp", cap.cp, "規格寬度 ÷ 6 倍組內 σ（只看分散）")}
        {idx("Cpk", cap.cpk, "考慮偏移的組內能力，與目標比較")}
        {idx("Pp", cap.pp, "規格寬度 ÷ 6 倍整體 σ")}
        {idx("Ppk", cap.ppk, "考慮偏移的整體能力")}
        <Col xs={12} sm={8} md={4}>
          <Statistic title="估計不良" value={cap.ppm === null ? "—" : Math.round(cap.ppm).toLocaleString()} suffix={cap.ppm === null ? undefined : "ppm"} valueStyle={{ fontSize: 22 }} />
        </Col>
        <Col xs={12} sm={8} md={4}>
          <Statistic title="超規格" value={cap.out_of_spec} suffix={`/ ${cap.count}`} valueStyle={{ fontSize: 22, color: cap.out_of_spec ? "#b42318" : undefined }} />
        </Col>
      </Row>
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        平均 {fmt(cap.mean, 6)} {unit}　整體 σ {fmt(cap.std, 6)}　組內 σ {fmt(cap.sigma_within, 6)}　範圍 {fmt(cap.min, 6)}～{fmt(cap.max, 6)}　Cpk 目標 {cap.target}
        {!cap.enough && <Tag style={{ marginLeft: 8 }}>資料不足（至少 {cap.min_points} 個值），指標僅供參考</Tag>}
        {cap.enough && cap.low && (
          <Tag color="red" style={{ marginLeft: 8 }}>
            Cpk 不足
          </Tag>
        )}
      </Typography.Text>
    </Card>
  );
}

/** 檢驗單與指導書頁的 SPC 連結：有管制項目就連過去，沒有就給建立連結。 */
export function SpcLinkTag({ links, source, documentId, matchKey, canCreate }: {
  links: SpcDocLink[];
  source: "inspection" | "assembly" | "calibration";
  documentId: number;
  matchKey: string;
  canCreate: boolean;
}) {
  const hit = links.find((l) => l.source === source && l.match_key === matchKey);
  if (hit)
    return (
      <Link href={`/spc/${hit.id}`} data-testid="spc-link">
        <Tag color="blue" style={{ cursor: "pointer" }}>
          SPC
        </Tag>
      </Link>
    );
  if (!canCreate) return null;
  return (
    <Link href={`/spc?tab=suggest&source=${source}&document_id=${documentId}&match_key=${encodeURIComponent(matchKey)}`} data-testid="spc-create-link">
      <Tag style={{ cursor: "pointer", borderStyle: "dashed" }}>＋SPC</Tag>
    </Link>
  );
}

export function inspectionKey(it: { balloon?: string; characteristic?: string }): string {
  return it.balloon ? `b:${it.balloon}` : `n:${it.characteristic ?? ""}`;
}

export const SPC_COLORS = C;
