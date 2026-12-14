"use client";

import { Tag } from "antd";
import { useState } from "react";
import { SERIES_COLORS } from "@/components/BarChart";
import type { FitZone } from "@/lib/api";

const W = 420;
const H = 220;
const PAD = { l: 48, r: 16, t: 26, b: 34 };
const INK = "rgba(0,0,0,0.88)";
const MUTED = "rgba(0,0,0,0.45)";
const GRID = "rgba(0,0,0,0.08)";
const KIND_COLOR = { clearance: "green", transition: "gold", interference: "volcano" } as const;

const sign = (v: number) => (v > 0 ? `+${v}` : `${v}`);

function niceStep(span: number) {
  const raw = span / 4;
  const p = 10 ** Math.floor(Math.log10(raw || 1));
  const n = raw / p;
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * p;
}

/** 一組孔軸的公差帶圖：零線（公稱尺寸）水平，孔、軸各一個色帶，同一個 μm 軸。 */
function Zone({ zone }: { zone: FitZone }) {
  const [hover, setHover] = useState<number | null>(null);
  const vals = zone.items.flatMap((i) => [i.upper, i.lower]).concat(0);
  const step = niceStep(Math.max(...vals) - Math.min(...vals) || 10);
  const top = Math.ceil((Math.max(...vals) + step * 0.3) / step) * step;
  const bot = Math.floor((Math.min(...vals) - step * 0.3) / step) * step;
  const y = (v: number) => PAD.t + ((top - v) / (top - bot)) * (H - PAD.t - PAD.b);
  const ticks: number[] = [];
  for (let v = bot; v <= top + 1e-9; v += step) ticks.push(Math.round(v * 10) / 10);
  const bw = 72;
  const xs = [PAD.l + 70, PAD.l + 70 + bw + 90];
  return (
    <div style={{ position: "relative", flex: "1 1 320px", maxWidth: W }} data-testid="fit-zone">
      <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 2 }}>
        <span style={{ fontSize: 13, fontWeight: 500, color: INK }}>{zone.title}</span>
        <Tag color={KIND_COLOR[zone.kind]} style={{ marginInlineEnd: 0 }}>
          {zone.kind_label}
        </Tag>
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height: "auto", display: "block" }} role="img" aria-label={`${zone.title} 公差帶圖`}>
        {ticks.map((v) => (
          <g key={v}>
            <line x1={PAD.l} x2={W - PAD.r} y1={y(v)} y2={y(v)} stroke={v === 0 ? "rgba(0,0,0,0.6)" : GRID} strokeWidth={v === 0 ? 1.5 : 1} />
            <text x={PAD.l - 6} y={y(v)} dy="0.32em" textAnchor="end" fontSize={11} fill={MUTED}>
              {sign(v)}
            </text>
          </g>
        ))}
        <text x={PAD.l + 4} y={y(0) - 5} textAnchor="start" fontSize={11} fill={MUTED}>
          零線
        </text>
        <text x={8} y={12} fontSize={11} fill={MUTED}>
          μm
        </text>
        {zone.items.map((it, i) => {
          const y1 = y(it.upper);
          const h = Math.max(y(it.lower) - y1, 2);
          const color = SERIES_COLORS[i];
          return (
            <g key={it.label} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)} data-testid={`fit-zone-${it.kind}`}>
              <rect x={xs[i] - 8} y={PAD.t} width={bw + 16} height={H - PAD.t - PAD.b} fill="transparent" />
              <rect x={xs[i]} y={y1} width={bw} height={h} fill={color} opacity={hover === null || hover === i ? 0.85 : 0.45} rx={2} />
              <text x={xs[i] + bw + 4} y={y1} dy="0.32em" fontSize={11} fill={INK}>
                {sign(it.upper)}
              </text>
              <text x={xs[i] + bw + 4} y={y1 + h} dy="0.32em" fontSize={11} fill={INK}>
                {sign(it.lower)}
              </text>
              <text x={xs[i] + bw / 2} y={H - 12} textAnchor="middle" fontSize={12} fill={INK}>
                {it.label}
              </text>
            </g>
          );
        })}
      </svg>
      {hover !== null && (
        <div
          style={{
            position: "absolute",
            left: `${((xs[hover] + 72) / W) * 100}%`,
            top: 40,
            background: "#fff",
            border: "1px solid rgba(0,0,0,0.12)",
            borderRadius: 6,
            padding: "4px 8px",
            fontSize: 12,
            color: INK,
            pointerEvents: "none",
            whiteSpace: "nowrap",
            boxShadow: "0 2px 8px rgba(0,0,0,0.08)",
            transform: hover === 1 ? "translateX(-110%)" : "translateX(8px)",
          }}
        >
          <div style={{ fontWeight: 500 }}>{zone.items[hover].label}</div>
          <div>
            上偏差 {sign(zone.items[hover].upper)} μm、下偏差 {sign(zone.items[hover].lower)} μm
          </div>
          <div style={{ color: MUTED }}>公差 {Math.round((zone.items[hover].upper - zone.items[hover].lower) * 10) / 10} μm</div>
        </div>
      )}
      <div style={{ fontSize: 12, color: MUTED, marginTop: 2 }}>
        最大間隙 {sign(zone.max_clearance)} μm、最小間隙 {sign(zone.min_clearance)} μm（負值為干涉）
      </div>
    </div>
  );
}

export default function FitZoneChart({ zones }: { zones: FitZone[] }) {
  return (
    <div style={{ display: "flex", flexWrap: "wrap", gap: 24 }} data-testid="fit-zone-chart">
      {zones.map((z) => (
        <Zone key={z.title} zone={z} />
      ))}
    </div>
  );
}
