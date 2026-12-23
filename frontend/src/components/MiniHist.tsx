"use client";

// 小型直方圖（P99 預壓、P100 夾緊統計共用）：分箱長條，滑過看各區間台數。

import { Typography } from "antd";
import { useState } from "react";
import { SERIES_COLORS } from "@/components/BarChart";

export default function MiniHist({ title, values, unit, bins = 8, testid = "pl-hist" }: { title: string; values: number[]; unit: string; bins?: number; testid?: string }) {
  const [hover, setHover] = useState<number | null>(null);
  if (!values.length) return null;
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const w = (hi - lo) / bins || 1;
  const counts = Array(bins).fill(0);
  values.forEach((v) => counts[Math.min(bins - 1, Math.floor((v - lo) / w))]++);
  const W = 300;
  const H = 140;
  const pad = { l: 26, b: 22, t: 8 };
  const top = Math.max(...counts);
  const bw = (W - pad.l) / bins;
  return (
    <div data-testid={testid}>
      <Typography.Text strong>{title}</Typography.Text>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" style={{ maxWidth: W, display: "block" }} role="img" aria-label={title}>
        <line x1={pad.l} x2={W} y1={H - pad.b} y2={H - pad.b} stroke="#bfbfbf" />
        <text x={pad.l - 4} y={pad.t + 8} fontSize={10} fill="#666" textAnchor="end">
          {top}
        </text>
        {counts.map((c, i) => {
          const h = ((H - pad.b - pad.t) * c) / top;
          return (
            <g key={i} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}>
              <rect x={pad.l + i * bw} y={pad.t} width={bw} height={H - pad.b - pad.t} fill="transparent" />
              <rect x={pad.l + i * bw + 1} y={H - pad.b - h} width={bw - 2} height={h} rx={3} fill={SERIES_COLORS[0]} />
            </g>
          );
        })}
        <text x={pad.l} y={H - 6} fontSize={10} fill="#666">
          {lo.toFixed(1)}
        </text>
        <text x={W} y={H - 6} fontSize={10} fill="#666" textAnchor="end">
          {hi.toFixed(1)} {unit}
        </text>
      </svg>
      <div style={{ minHeight: 18, fontSize: 12, color: "#666" }}>
        {hover !== null ? `${(lo + hover * w).toFixed(1)}～${(lo + (hover + 1) * w).toFixed(1)} ${unit}：${counts[hover]} 台` : `${values.length} 筆；滑過看各區間台數`}
      </div>
    </div>
  );
}
