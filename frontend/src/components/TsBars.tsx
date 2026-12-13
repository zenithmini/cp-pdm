"use client";

import { WarningOutlined } from "@ant-design/icons";
import { Tooltip, Typography } from "antd";
import { SERIES_COLORS } from "@/components/BarChart";

// 設計工時（P43）用的細長條。實際用分類色第一色，超出預算的部分用警示色並附文字。
export const OVER = "#d4380d";
const TRACK = "#f0f0f0";

export function h(x: number) {
  return `${Number(x.toFixed(2))} h`;
}

/** 依時數畫的細長條；超出預算的部分用警示色，並附文字，不只靠顏色。 */
export function BudgetBar({ hours, budget, width = 260 }: { hours: number; budget: number | null; width?: number }) {
  if (!budget) {
    return <Typography.Text type="secondary">未設預算</Typography.Text>;
  }
  const max = Math.max(hours, budget);
  const used = Math.min(hours, budget);
  const over = Math.max(0, hours - budget);
  return (
    <Tooltip title={`實際 ${h(hours)}／預算 ${h(budget)}`}>
      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
        <div style={{ width, height: 10, background: TRACK, borderRadius: 4, display: "flex", overflow: "hidden" }}>
          <div style={{ width: `${(used / max) * 100}%`, background: SERIES_COLORS[0] }} />
          {over > 0 && <div style={{ width: `${(over / max) * 100}%`, background: OVER, marginLeft: 2 }} />}
        </div>
        <span style={{ fontSize: 12, whiteSpace: "nowrap" }}>
          {Math.round((hours / budget) * 1000) / 10}%
          {over > 0 && (
            <Typography.Text type="danger" style={{ fontSize: 12, marginLeft: 6 }}>
              <WarningOutlined /> 超出 {h(over)}
            </Typography.Text>
          )}
        </span>
      </div>
    </Tooltip>
  );
}

/** 表格內的比例長條（單一系列，數值另外以文字標示）。 */
export function ShareBar({ value, max, width = 160 }: { value: number; max: number; width?: number }) {
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
      <div style={{ width, height: 8, background: TRACK, borderRadius: 4 }}>
        <div style={{ width: `${max ? (value / max) * 100 : 0}%`, height: 8, background: SERIES_COLORS[0], borderRadius: 4 }} />
      </div>
      <span style={{ fontSize: 12 }}>{h(value)}</span>
    </div>
  );
}

