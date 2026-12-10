"use client";

// 報表用的小型圖表（不額外安裝圖表套件）。
// 配色依 dataviz 參考色盤的分類色，固定順序指派（已用驗證腳本檢查：相鄰色在色盲模擬下仍可區分）。
// 淺色系色塊對白底的對比不足 3:1，所以圖旁一定有數值表格或標籤，資訊不只靠顏色。

import { Tooltip } from "antd";
import { useState } from "react";

export const SERIES_COLORS = ["#257de0", "#f47230", "#00b894", "#f2a600"];
const MUTED = "#c8c8c8"; // 作廢等「不計入」的部分
const TEXT = "#191919";
const TEXT2 = "#666666";
const GRID = "#ececec";

export interface Series {
  key: string;
  label: string;
  values: number[];
}

function Legend({ items }: { items: { label: string; color: string }[] }) {
  return (
    <div style={{ display: "flex", gap: 16, flexWrap: "wrap", fontSize: 12, color: TEXT2 }}>
      {items.map((it) => (
        <span key={it.label} style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
          <span style={{ width: 10, height: 10, borderRadius: 2, background: it.color, display: "inline-block" }} />
          {it.label}
        </span>
      ))}
    </div>
  );
}

/** 件數用的整數刻度：間距取 1、2、5、10…，最多 5 格。 */
function niceTicks(v: number) {
  let step = 1;
  for (let pow = 1; ; pow *= 10) {
    const s = [1, 2, 5].map((m) => m * pow).find((x) => Math.ceil(v / x) <= 5);
    if (s) {
      step = s;
      break;
    }
  }
  const n = Math.max(1, Math.ceil(v / step));
  return Array.from({ length: n + 1 }, (_, i) => i * step);
}

/** 分組長條圖：每個類別（月份）一組，每個系列一根長條。 */
export function GroupedBarChart({ categories, series, height = 220 }: { categories: string[]; series: Series[]; height?: number }) {
  const [hover, setHover] = useState<{ ci: number; si: number } | null>(null);
  const ticks = niceTicks(Math.max(0, ...series.flatMap((s) => s.values)));
  const max = ticks[ticks.length - 1];
  const left = 32;
  const bottom = 22;
  const top = 8;
  // 長條 18px、間隔 2px、組間至少 24px；月份少時把組距拉開，圖寬約 720px
  const groupW = Math.max(18 * series.length + 2 * (series.length - 1) + 24, Math.floor(680 / Math.max(categories.length, 1)));
  const width = Math.max(left + categories.length * groupW + 8, 320);
  const plotH = height - top - bottom;
  const y = (v: number) => top + plotH - (v / max) * plotH;
  const barW = 18;
  const barsW = series.length * (barW + 2) - 2;
  const groupX = (ci: number) => left + ci * groupW + (groupW - barsW) / 2; // 長條置中於各組

  return (
    <div>
      <Legend items={series.map((s, i) => ({ label: s.label, color: SERIES_COLORS[i % SERIES_COLORS.length] }))} />
      <div style={{ overflowX: "auto", marginTop: 8, position: "relative" }}>
        <svg width={width} height={height} role="img" aria-label={`每月趨勢：${series.map((s) => s.label).join("、")}`}>
          {ticks.map((t) => (
            <g key={t}>
              <line x1={left} x2={width - 4} y1={y(t)} y2={y(t)} stroke={GRID} />
              <text x={left - 6} y={y(t) + 4} fontSize={11} fill={TEXT2} textAnchor="end">
                {t}
              </text>
            </g>
          ))}
          {categories.map((c, ci) => {
            const gx = groupX(ci);
            return (
              <g key={c}>
                {series.map((s, si) => {
                  const v = s.values[ci] ?? 0;
                  const x = gx + si * (barW + 2);
                  const h = Math.max(0, y(0) - y(v));
                  const r = Math.min(4, h); // 4px 圓角只在資料端，底部貼齊基線
                  const color = SERIES_COLORS[si % SERIES_COLORS.length];
                  const active = hover?.ci === ci && hover?.si === si;
                  return (
                    <g
                      key={s.key}
                      onMouseEnter={() => setHover({ ci, si })}
                      onMouseLeave={() => setHover(null)}
                      style={{ cursor: "default" }}
                    >
                      {/* 感應範圍比長條大 */}
                      <rect x={x - 1} y={top} width={barW + 2} height={plotH} fill="transparent" />
                      {h > 0 && (
                        <path
                          d={`M${x},${y(0)} V${y(v) + r} Q${x},${y(v)} ${x + r},${y(v)} H${x + barW - r} Q${x + barW},${y(v)} ${x + barW},${y(v) + r} V${y(0)} Z`}
                          fill={color}
                          opacity={hover && !active ? 0.45 : 1}
                        />
                      )}
                    </g>
                  );
                })}
                <text x={gx + barsW / 2} y={height - 6} fontSize={11} fill={TEXT2} textAnchor="middle">
                  {c}
                </text>
              </g>
            );
          })}
          <line x1={left} x2={width - 4} y1={y(0)} y2={y(0)} stroke="#bfbfbf" />
        </svg>
        {hover && (
          <div
            style={{
              position: "absolute",
              left: Math.min(groupX(hover.ci) + hover.si * (barW + 2) + barW + 6, width - 150),
              top: Math.max(0, y(series[hover.si].values[hover.ci] ?? 0) - 10),
              background: "#fff",
              border: "1px solid #e5e5e5",
              borderRadius: 6,
              boxShadow: "0 2px 8px rgba(0,0,0,.12)",
              padding: "6px 10px",
              fontSize: 12,
              color: TEXT,
              pointerEvents: "none",
              whiteSpace: "nowrap",
            }}
          >
            <div style={{ color: TEXT2 }}>{categories[hover.ci]}</div>
            <div>
              <span
                style={{
                  display: "inline-block",
                  width: 8,
                  height: 8,
                  borderRadius: 2,
                  marginRight: 6,
                  background: SERIES_COLORS[hover.si % SERIES_COLORS.length],
                }}
              />
              {series[hover.si].label}：<b>{series[hover.si].values[hover.ci] ?? 0}</b>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

/** 單列堆疊比例條：各段之間留 2px 白色間隔，懸停顯示件數與比例。 */
export function StackedBar({
  parts,
  width = 220,
}: {
  parts: { key: string; label: string; value: number; muted?: boolean }[];
  width?: number;
}) {
  const total = parts.reduce((a, p) => a + p.value, 0);
  if (!total) return <span style={{ color: TEXT2, fontSize: 12 }}>沒有文件</span>;
  let colorIdx = 0;
  return (
    <div style={{ display: "flex", gap: 2, width, height: 12 }}>
      {parts.map((p) => {
        const color = p.muted ? MUTED : SERIES_COLORS[colorIdx++ % SERIES_COLORS.length];
        if (!p.value) return null;
        return (
          <Tooltip key={p.key} title={`${p.label}：${p.value} 件（${Math.round((p.value / total) * 100)}%）`}>
            <div style={{ flex: p.value, background: color, borderRadius: 4, minWidth: 4 }} />
          </Tooltip>
        );
      })}
    </div>
  );
}

/** 堆疊條的圖例：顏色順序與 StackedBar 相同。 */
export function StackedLegend({ parts }: { parts: { label: string; muted?: boolean }[] }) {
  let colorIdx = 0;
  return (
    <Legend items={parts.map((p) => ({ label: p.label, color: p.muted ? MUTED : SERIES_COLORS[colorIdx++ % SERIES_COLORS.length] }))} />
  );
}
