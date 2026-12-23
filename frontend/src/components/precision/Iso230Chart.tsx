"use client";

// P97：ISO 230-2 各目標位置的正反向平均偏差與 ±2s 帶。
// 兩個數列用參考色盤前兩個分類色，附圖例（名稱不只靠顏色）；滑過目標位置顯示數值。

import { Typography } from "antd";
import { useState } from "react";
import { SERIES_COLORS } from "@/components/BarChart";
import type { PrecisionIsoResults } from "@/lib/api";

const TEXT = "#191919";
const TEXT2 = "#666666";
const GRID = "#ececec";

export default function Iso230Chart({ r, specA, unit }: { r: PrecisionIsoResults; specA: number | null; unit: string }) {
  const [hover, setHover] = useState<number | null>(null);
  const W = 640;
  const H = 230;
  const pad = { l: 48, r: 14, t: 26, b: 30 };
  const tg = r.targets;
  const series = [
    { label: "正向", m: r.mean_up, s: r.s_up, color: SERIES_COLORS[0] },
    { label: "反向", m: r.mean_down, s: r.s_down, color: SERIES_COLORS[1] },
  ];
  let lo = Math.min(...series.flatMap((x) => x.m.map((v, i) => v - 2 * x.s[i])));
  let hi = Math.max(...series.flatMap((x) => x.m.map((v, i) => v + 2 * x.s[i])));
  if (specA !== null) {
    const mid = (lo + hi) / 2;
    lo = Math.min(lo, mid - specA / 2);
    hi = Math.max(hi, mid + specA / 2);
  }
  const span = hi - lo || 1;
  lo -= span * 0.08;
  hi += span * 0.08;
  const t0 = Math.min(...tg);
  const t1 = Math.max(...tg);
  const x = (v: number) => pad.l + ((v - t0) / (t1 - t0 || 1)) * (W - pad.l - pad.r);
  const y = (v: number) => pad.t + (1 - (v - lo) / (hi - lo)) * (H - pad.t - pad.b);
  const ticks = [lo, (lo + hi) / 2, hi];
  const step = tg.length > 1 ? (x(tg[1]) - x(tg[0])) / 2 : 20;
  return (
    <div data-testid="pt-iso-chart">
      <Typography.Text strong style={{ color: TEXT }}>
        各目標位置的平均偏差與 ±2s（{r.runs} 次往返，{unit}）
      </Typography.Text>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" style={{ maxWidth: W, display: "block" }} role="img" aria-label="ISO 230-2 偏差圖">
        {ticks.map((v, i) => (
          <g key={i}>
            <line x1={pad.l} x2={W - pad.r} y1={y(v)} y2={y(v)} stroke={GRID} />
            <text x={pad.l - 6} y={y(v) + 4} fontSize={11} fill={TEXT2} textAnchor="end">
              {v.toFixed(1)}
            </text>
          </g>
        ))}
        {lo < 0 && hi > 0 && <line x1={pad.l} x2={W - pad.r} y1={y(0)} y2={y(0)} stroke="#bfbfbf" strokeDasharray="3 3" />}
        {tg.map((t) => (
          <text key={t} x={x(t)} y={H - 10} fontSize={11} fill={TEXT2} textAnchor="middle">
            {t}°
          </text>
        ))}
        {series.map((sr) => {
          const band = [...tg.map((t, i) => `${x(t)},${y(sr.m[i] + 2 * sr.s[i])}`), ...[...tg].reverse().map((t, j) => {
            const i = tg.length - 1 - j;
            return `${x(t)},${y(sr.m[i] - 2 * sr.s[i])}`;
          })].join(" ");
          return (
            <g key={sr.label}>
              <polygon points={band} fill={sr.color} fillOpacity={0.14} />
              <polyline points={tg.map((t, i) => `${x(t)},${y(sr.m[i])}`).join(" ")} fill="none" stroke={sr.color} strokeWidth={2} />
              {tg.map((t, i) => (
                <circle key={t} cx={x(t)} cy={y(sr.m[i])} r={4} fill={sr.color} stroke="#fff" strokeWidth={2} />
              ))}
            </g>
          );
        })}
        {hover !== null && <line x1={x(tg[hover])} x2={x(tg[hover])} y1={pad.t} y2={H - pad.b} stroke="#8c8c8c" strokeDasharray="2 2" />}
        {tg.map((t, i) => (
          <rect key={t} x={x(t) - step} y={pad.t} width={step * 2} height={H - pad.t - pad.b} fill="transparent"
            onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)} />
        ))}
        {series.map((sr, i) => (
          <g key={sr.label} transform={`translate(${W - pad.r - 210 + i * 104}, 10)`}>
            <line x1={0} x2={16} y1={0} y2={0} stroke={sr.color} strokeWidth={3} />
            <text x={22} y={4} fontSize={12} fill={TEXT}>
              {sr.label} x̄ ± 2s
            </text>
          </g>
        ))}
      </svg>
      <div style={{ minHeight: 20, fontSize: 12, color: TEXT2 }}>
        {hover !== null
          ? `${tg[hover]}°：正向 ${r.mean_up[hover].toFixed(2)}（s ${r.s_up[hover].toFixed(2)}）、反向 ${r.mean_down[hover].toFixed(2)}（s ${r.s_down[hover].toFixed(2)}）、反向差 ${(r.mean_up[hover] - r.mean_down[hover]).toFixed(2)}`
          : "滑過目標位置看數值"}
      </div>
    </div>
  );
}
