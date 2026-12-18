"use client";

import { Space } from "antd";
import { useRef, useState } from "react";

const H = 150;
const BASE_PAD = { l: 48, r: 56, t: 12, b: 24 };
const INK = "rgba(0,0,0,0.88)";
const MUTED = "rgba(0,0,0,0.45)";
const GRID = "rgba(0,0,0,0.08)";
const LIMIT = "#495057";

export const fmt = (v: number | null | undefined, d = 2) => {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  const a = Math.abs(v);
  if (Number.isInteger(v)) return String(v);
  return a >= 1000 ? v.toFixed(0) : a >= 100 ? v.toFixed(1) : v.toFixed(d).replace(/\.?0+$/, "") || "0";
};

function niceRange(lo: number, hi: number): [number, number] {
  const nice = (v: number) => {
    if (v <= 0) return 0;
    const p = 10 ** Math.floor(Math.log10(v));
    const n = v / p;
    return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * p;
  };
  const top = hi > 0 ? nice(hi * 1.05) : 0;
  const bot = lo < 0 ? -nice(-lo * 1.05) : 0;
  return top === bot ? [bot, bot + 1] : [bot, top];
}

export type Line = { name: string; color: string; values: (number | null)[] };

export type Limit = { value: number; label: string };
export type Marker = { x: number; y: number; label: string };

/** 單一 y 軸的線圖：可多條線（同單位）、可畫多條限值線與標記點；滑過顯示十字線與各線數值。 */
export default function LinePlot(props: {
  title: string;
  unit: string;
  x: number[];
  xUnit: string;
  lines: Line[];
  limit?: Limit | null;
  limits?: Limit[];
  markers?: Marker[];
  xLabel?: string;
  padRight?: number;
  testid: string;
  height?: number;
  xTicks?: number[];
  width?: number;
}) {
  const { x, lines } = props;
  const limits = props.limits ?? (props.limit ? [props.limit] : []);
  const markers = props.markers ?? [];
  const h = props.height ?? H;
  const W = props.width ?? 380;
  const PAD = { ...BASE_PAD, r: props.padRight ?? BASE_PAD.r };
  const ref = useRef<SVGSVGElement>(null);
  const [hi, setHi] = useState<number | null>(null);
  const x0 = x[0];
  const x1 = x[x.length - 1] || 1;
  const vals = lines.flatMap((l) => l.values.filter((v): v is number => v !== null && Number.isFinite(v)));
  limits.forEach((l) => vals.push(l.value));
  markers.forEach((m) => vals.push(m.y));
  const [yMin, yMax] = niceRange(Math.min(0, ...vals), Math.max(0, ...vals));
  const sx = (v: number) => PAD.l + ((v - x0) / (x1 - x0 || 1)) * (W - PAD.l - PAD.r);
  const sy = (v: number) => PAD.t + (1 - (v - yMin) / (yMax - yMin || 1)) * (h - PAD.t - PAD.b);
  const yTicks = [yMin, ...(yMin < 0 && yMax > 0 ? [0] : []), yMax];
  const xTicks = props.xTicks ?? [0, 0.25, 0.5, 0.75, 1].map((f) => x0 + f * (x1 - x0));
  const path = (vs: (number | null)[]) => {
    let d = "";
    let pen = false;
    vs.forEach((v, i) => {
      if (v === null || !Number.isFinite(v)) {
        pen = false;
        return;
      }
      d += `${pen ? "L" : "M"}${sx(x[i]).toFixed(1)},${sy(v).toFixed(1)}`;
      pen = true;
    });
    return d;
  };
  const onMove = (e: React.MouseEvent) => {
    const r = ref.current!.getBoundingClientRect();
    const px = ((e.clientX - r.left) / r.width) * W;
    if (px < PAD.l || px > W - PAD.r) return setHi(null);
    const xv = x0 + ((px - PAD.l) / (W - PAD.l - PAD.r)) * (x1 - x0);
    let best = 0;
    x.forEach((v, i) => {
      if (Math.abs(v - xv) < Math.abs(x[best] - xv)) best = i;
    });
    setHi(best);
  };
  return (
    <div style={{ position: "relative" }} data-testid={props.testid}>
      <div style={{ fontSize: 13, color: INK, fontWeight: 500, marginBottom: 2 }}>
        {props.title}
        {props.unit && <span style={{ color: MUTED, fontWeight: 400 }}>（{props.unit}）</span>}
      </div>
      <svg
        ref={ref}
        viewBox={`0 0 ${W} ${h}`}
        style={{ width: "100%", height: "auto", display: "block" }}
        onMouseMove={onMove}
        onMouseLeave={() => setHi(null)}
        role="img"
        aria-label={props.title}
      >
        {yTicks.map((v) => (
          <g key={v}>
            <line x1={PAD.l} x2={W - PAD.r} y1={sy(v)} y2={sy(v)} stroke={v === 0 ? "rgba(0,0,0,0.25)" : GRID} />
            <text x={PAD.l - 6} y={sy(v)} dy="0.32em" textAnchor="end" fontSize={11} fill={MUTED}>
              {fmt(v)}
            </text>
          </g>
        ))}
        {xTicks.map((t) => (
          <text key={t} x={sx(t)} y={h - 7} textAnchor="middle" fontSize={11} fill={MUTED}>
            {fmt(t)}
            {props.xUnit}
          </text>
        ))}
        {limits.map((l) => (
          <g key={`${l.label}${l.value}`} data-testid={`${props.testid}-limit`}>
            <line x1={PAD.l} x2={W - PAD.r} y1={sy(l.value)} y2={sy(l.value)} stroke={LIMIT} strokeDasharray="4 4" />
            <text x={W - PAD.r + 6} y={sy(l.value)} dy="0.32em" fontSize={11} fill={MUTED}>
              {l.label} {fmt(l.value)}
            </text>
          </g>
        ))}
        {lines.map((l) => (
          <path key={l.name} d={path(l.values)} fill="none" stroke={l.color} strokeWidth={2} strokeLinejoin="round" />
        ))}
        {markers.map((m, i) => {
          const right = sx(m.x) > W * 0.7;
          // 與前一個標記太近時，標籤改放在點的下方，避免重疊
          const near = i > 0 && Math.abs(sx(m.x) - sx(markers[i - 1].x)) < 70 && Math.abs(sy(m.y) - sy(markers[i - 1].y)) < 20;
          return (
            <g key={m.label} data-testid={`${props.testid}-marker`}>
              <circle cx={sx(m.x)} cy={sy(m.y)} r={5} fill={INK} stroke="#fff" strokeWidth={2} />
              <text x={sx(m.x) + (right ? -8 : 8)} y={sy(m.y) + (near ? 18 : -8)} textAnchor={right ? "end" : "start"} fontSize={11} fill={INK}>
                {m.label} {fmt(m.y)}
              </text>
            </g>
          );
        })}
        {hi != null && <line x1={sx(x[hi])} x2={sx(x[hi])} y1={PAD.t} y2={h - PAD.b} stroke="rgba(0,0,0,0.35)" strokeDasharray="3 3" />}
        {hi != null &&
          lines.map((l) =>
            l.values[hi] != null && Number.isFinite(l.values[hi]) ? (
              <circle key={l.name} cx={sx(x[hi])} cy={sy(l.values[hi] as number)} r={4} fill={l.color} stroke="#fff" strokeWidth={2} />
            ) : null,
          )}
      </svg>
      {hi != null && (
        <div
          style={{
            position: "absolute",
            left: `${(sx(x[hi]) / W) * 100}%`,
            top: 18,
            transform: sx(x[hi]) > W * 0.7 ? "translateX(calc(-100% - 8px))" : "translateX(8px)",
            background: "#fff",
            border: "1px solid rgba(0,0,0,0.12)",
            borderRadius: 6,
            padding: "4px 8px",
            fontSize: 12,
            color: INK,
            pointerEvents: "none",
            whiteSpace: "nowrap",
            boxShadow: "0 2px 8px rgba(0,0,0,0.08)",
          }}
        >
          <div style={{ color: MUTED }}>
            {props.xLabel ? `${props.xLabel} ` : ""}
            {fmt(x[hi], 3)}
            {props.xUnit}
          </div>
          {lines.map((l) => (
            <div key={l.name}>
              {lines.length > 1 && <span style={{ display: "inline-block", width: 8, height: 8, borderRadius: 2, background: l.color, marginRight: 6 }} />}
              {lines.length > 1 && `${l.name} `}
              <b>{fmt(l.values[hi])}</b> {props.unit}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function Legend({ items }: { items: { name: string; color: string }[] }) {
  return (
    <Space size={14} wrap style={{ fontSize: 12, color: INK }}>
      {items.map((i) => (
        <span key={i.name}>
          <span style={{ display: "inline-block", width: 14, height: 3, background: i.color, verticalAlign: "middle", marginRight: 6, borderRadius: 2 }} />
          {i.name}
        </span>
      ))}
    </Space>
  );
}

