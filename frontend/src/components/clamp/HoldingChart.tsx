"use client";

// P100：保持扭矩曲線：橫軸角位移（″），縱軸扭矩（N·m）；滑動門檻為紅色虛線，滑動扭矩以水平虛線標示。滑過點看數值。

import { Typography } from "antd";
import { useState } from "react";
import { SERIES_COLORS } from "@/components/BarChart";

const TEXT = "#191919";
const TEXT2 = "#666666";
const GRID = "#ececec";

export interface HoldingSeries {
  label: string;
  curve: number[][]; // [扭矩, 角位移″]
  threshold: number;
  slip?: number | null;
}

export default function HoldingChart({ series, title = "保持扭矩曲線", testid = "cl-chart" }: { series: HoldingSeries[]; title?: string; testid?: string }) {
  const [hover, setHover] = useState<{ s: number; i: number } | null>(null);
  const W = 560;
  const H = 240;
  const pad = { l: 56, r: 14, t: 30, b: 32 };
  const pts = series.flatMap((s) => s.curve.map((p) => ({ a: Math.abs(p[1]), t: p[0] })));
  if (!pts.length) return null;
  const th = series[0].threshold;
  const xmax = Math.max(...pts.map((p) => p.a), th * 1.2) * 1.08 || 1;
  const ymax = Math.max(...pts.map((p) => p.t)) * 1.1 || 1;
  const x = (v: number) => pad.l + (v / xmax) * (W - pad.l - pad.r);
  const y = (v: number) => pad.t + (1 - v / ymax) * (H - pad.t - pad.b);
  const hv = hover ? series[hover.s].curve[hover.i] : null;
  return (
    <div data-testid={testid}>
      <Typography.Text strong style={{ color: TEXT }}>
        {title}
      </Typography.Text>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" style={{ maxWidth: W, display: "block" }} role="img" aria-label={title}>
        {[0, ymax / 2, ymax].map((v, i) => (
          <g key={i}>
            <line x1={pad.l} x2={W - pad.r} y1={y(v)} y2={y(v)} stroke={GRID} />
            <text x={pad.l - 6} y={y(v) + 4} fontSize={11} fill={TEXT2} textAnchor="end">
              {Math.round(v)}
            </text>
          </g>
        ))}
        {[0, xmax / 2, xmax].map((v, i) => (
          <text key={i} x={x(v)} y={H - 12} fontSize={11} fill={TEXT2} textAnchor="middle">
            {v.toFixed(1)}″
          </text>
        ))}
        <text x={4} y={14} fontSize={11} fill={TEXT2}>
          N·m
        </text>
        <line x1={x(th)} x2={x(th)} y1={pad.t} y2={H - pad.b} stroke="#d9534f" strokeDasharray="4 3" />
        <text x={x(th) + 4} y={pad.t + 10} fontSize={11} fill={TEXT2}>
          滑動門檻 {th}″
        </text>
        {series.map((s, i) => (
          <g key={s.label}>
            {s.slip != null && <line x1={pad.l} x2={W - pad.r} y1={y(s.slip)} y2={y(s.slip)} stroke={SERIES_COLORS[i % 4]} strokeDasharray="2 3" strokeOpacity={0.6} />}
            <polyline points={s.curve.map((p) => `${x(Math.abs(p[1]))},${y(p[0])}`).join(" ")} fill="none" stroke={SERIES_COLORS[i % 4]} strokeWidth={2} />
            {s.curve.map((p, k) => (
              <g key={k}>
                <circle cx={x(Math.abs(p[1]))} cy={y(p[0])} r={4} fill={SERIES_COLORS[i % 4]} stroke="#fff" strokeWidth={2} />
                <circle cx={x(Math.abs(p[1]))} cy={y(p[0])} r={10} fill="transparent" onMouseEnter={() => setHover({ s: i, i: k })} onMouseLeave={() => setHover(null)} />
              </g>
            ))}
          </g>
        ))}
        {series.length > 1 &&
          series.map((s, i) => (
            <g key={s.label} transform={`translate(${W - pad.r - series.length * 120 + i * 120}, 12)`}>
              <line x1={0} x2={16} y1={0} y2={0} stroke={SERIES_COLORS[i % 4]} strokeWidth={3} />
              <text x={22} y={4} fontSize={12} fill={TEXT}>
                {s.label}
              </text>
            </g>
          ))}
      </svg>
      <div style={{ minHeight: 20, fontSize: 12, color: TEXT2 }}>
        {hv && hover ? `${series[hover.s].label}：${hv[0]} N·m、${Math.abs(hv[1]).toFixed(2)}″` : "滑過資料點看扭矩與角位移；虛線為滑動門檻與滑動扭矩"}
      </div>
    </div>
  );
}
