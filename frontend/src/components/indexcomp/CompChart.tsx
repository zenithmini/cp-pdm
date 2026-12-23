"use client";

// P98：雙向平均偏差曲線：補償前、預估、補償後再驗。依參考色盤的分類色固定順序，附圖例，滑過顯示數值。

import { Typography } from "antd";
import { useState } from "react";
import { SERIES_COLORS } from "@/components/BarChart";

const TEXT = "#191919";
const TEXT2 = "#666666";
const GRID = "#ececec";

export interface CompSeries {
  label: string;
  targets: number[];
  values: number[];
}

export default function CompChart({ series, title, unit = "″", hint = "雙向平均偏差（角秒）；滑過目標位置看數值", testid = "cj-chart" }: { series: CompSeries[]; title: string; unit?: string; hint?: string; testid?: string }) {
  const [hover, setHover] = useState<number | null>(null);
  const W = 640;
  const H = 230;
  const pad = { l: 48, r: 14, t: 30, b: 30 };
  const all = series.flatMap((s) => s.values);
  let lo = Math.min(...all, 0);
  let hi = Math.max(...all, 0);
  const span = hi - lo || 1;
  lo -= span * 0.1;
  hi += span * 0.1;
  const tg = series[0]?.targets ?? [];
  const t0 = Math.min(...tg);
  const t1 = Math.max(...tg);
  const x = (v: number) => pad.l + ((v - t0) / (t1 - t0 || 1)) * (W - pad.l - pad.r);
  const y = (v: number) => pad.t + (1 - (v - lo) / (hi - lo)) * (H - pad.t - pad.b);
  const step = tg.length > 1 ? (x(tg[1]) - x(tg[0])) / 2 : 20;
  return (
    <div data-testid={testid}>
      <Typography.Text strong style={{ color: TEXT }}>
        {title}
      </Typography.Text>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" style={{ maxWidth: W, display: "block" }} role="img" aria-label={title}>
        {[lo, (lo + hi) / 2, hi].map((v, i) => (
          <g key={i}>
            <line x1={pad.l} x2={W - pad.r} y1={y(v)} y2={y(v)} stroke={GRID} />
            <text x={pad.l - 6} y={y(v) + 4} fontSize={11} fill={TEXT2} textAnchor="end">
              {v.toFixed(1)}
            </text>
          </g>
        ))}
        <line x1={pad.l} x2={W - pad.r} y1={y(0)} y2={y(0)} stroke="#bfbfbf" strokeDasharray="3 3" />
        {tg.map((t) => (
          <text key={t} x={x(t)} y={H - 10} fontSize={11} fill={TEXT2} textAnchor="middle">
            {t}°
          </text>
        ))}
        {series.map((s, i) => (
          <g key={s.label}>
            <polyline points={s.targets.map((t, k) => `${x(t)},${y(s.values[k])}`).join(" ")} fill="none" stroke={SERIES_COLORS[i]} strokeWidth={2} />
            {s.targets.map((t, k) => (
              <circle key={t} cx={x(t)} cy={y(s.values[k])} r={4} fill={SERIES_COLORS[i]} stroke="#fff" strokeWidth={2} />
            ))}
          </g>
        ))}
        {hover !== null && <line x1={x(tg[hover])} x2={x(tg[hover])} y1={pad.t} y2={H - pad.b} stroke="#8c8c8c" strokeDasharray="2 2" />}
        {tg.map((t, i) => (
          <rect key={t} x={x(t) - step} y={pad.t} width={step * 2} height={H - pad.t - pad.b} fill="transparent" onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)} />
        ))}
        {series.map((s, i) => (
          <g key={s.label} transform={`translate(${W - pad.r - series.length * 112 + i * 112}, 12)`}>
            <line x1={0} x2={16} y1={0} y2={0} stroke={SERIES_COLORS[i]} strokeWidth={3} />
            <text x={22} y={4} fontSize={12} fill={TEXT}>
              {s.label}
            </text>
          </g>
        ))}
      </svg>
      <div style={{ minHeight: 20, fontSize: 12, color: TEXT2 }}>
        {hover !== null
          ? `${tg[hover]}°：` + series.map((s) => `${s.label} ${s.values[s.targets.indexOf(tg[hover])]?.toFixed(2) ?? "—"}${unit}`).join("、")
          : hint}
      </div>
    </div>
  );
}

export const biMean = (r: { mean_up: number[]; mean_down: number[] }) => r.mean_up.map((u, i) => (u + r.mean_down[i]) / 2);
