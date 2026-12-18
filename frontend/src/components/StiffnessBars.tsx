"use client";

import { Tag, Typography } from "antd";
import { SERIES_COLORS } from "@/components/BarChart";
import type { MechBars } from "@/lib/api";

const fmt = (v: number) => {
  const t = Math.abs(v) >= 100 ? v.toFixed(0) : Math.abs(v) >= 1 ? v.toFixed(2) : v.toFixed(3);
  // 只去掉小數點後多餘的 0（100 不能變成 1）
  return t.includes(".") ? t.replace(/\.?0+$/, "") : t;
};

/** 組成或占比橫條圖：長條長度為數值，右側直接標數值與占比（哪一項最大一眼看出）。 */
export default function StiffnessBars({ bars }: { bars: MechBars }) {
  const max = Math.max(...bars.items.map((i) => i.value), 1e-12);
  return (
    <div data-testid="mech-bars" style={{ maxWidth: 760 }}>
      <Typography.Text strong>{bars.title}</Typography.Text>
      <div style={{ display: "grid", gridTemplateColumns: "minmax(110px, max-content) 1fr", columnGap: 12, rowGap: 6, marginTop: 8 }}>
        {bars.items.map((i) => (
          <div key={i.label} style={{ display: "contents" }} data-testid="mech-bar-row">
            <div style={{ fontSize: 13, display: "flex", alignItems: "center", gap: 6, whiteSpace: "nowrap" }}>
              {i.label}
              {i.tag && (
                <Tag bordered={false} style={{ marginInlineEnd: 0, fontSize: 11 }}>
                  {i.tag}
                </Tag>
              )}
            </div>
            <div style={{ display: "flex", alignItems: "center", gap: 8 }} title={`${i.label}：${fmt(i.value)} ${bars.unit}${i.share != null ? `（${i.share}%）` : ""}`}>
              <div style={{ flex: 1, height: 14, background: "#f1f3f5", borderRadius: 4, position: "relative", minWidth: 80 }}>
                <div
                  style={{
                    position: "absolute",
                    left: 0,
                    top: 2,
                    height: 10,
                    width: `${Math.max(0.5, (i.value / max) * 100)}%`,
                    background: SERIES_COLORS[0],
                    borderRadius: "0 4px 4px 0",
                  }}
                />
              </div>
              <span style={{ fontSize: 12, minWidth: 120, color: "rgba(0,0,0,0.88)" }}>
                <b>{fmt(i.value)}</b> {bars.unit}
                {i.share != null && <span style={{ color: "rgba(0,0,0,0.45)" }}>（{i.share}%）</span>}
              </span>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
