"use client";

import dayjs from "dayjs";
import type { CSSProperties, ReactNode } from "react";

const WEEK = ["一", "二", "三", "四", "五", "六", "日"];

/** 月曆格（週一開始）。off 決定哪些日子是放假的底色，render 畫每一天的內容。 */
export default function MonthGrid({
  month,
  off,
  render,
  onPick,
  minHeight = 92,
}: {
  month: string;
  off: (day: string) => boolean;
  render: (day: string) => ReactNode;
  onPick?: (day: string) => void;
  minHeight?: number;
}) {
  const first = dayjs(`${month}-01`);
  const lead = (first.day() + 6) % 7;
  const today = dayjs().format("YYYY-MM-DD");
  const cell: CSSProperties = { borderRight: "1px solid #f0f0f0", borderBottom: "1px solid #f0f0f0", padding: 4, minWidth: 0 };
  return (
    <div style={{ display: "grid", gridTemplateColumns: "repeat(7, minmax(0, 1fr))", borderTop: "1px solid #f0f0f0", borderLeft: "1px solid #f0f0f0" }}>
      {WEEK.map((w) => (
        <div key={w} style={{ ...cell, textAlign: "center", color: "#595959" }}>
          {w}
        </div>
      ))}
      {Array.from({ length: lead }, (_, i) => (
        <div key={`e${i}`} style={cell} />
      ))}
      {Array.from({ length: first.daysInMonth() }, (_, i) => {
        const d = first.add(i, "day").format("YYYY-MM-DD");
        return (
          <div
            key={d}
            data-testid={`day-${d}`}
            onClick={onPick && (() => onPick(d))}
            style={{ ...cell, minHeight, background: off(d) ? "#f7f7f7" : undefined, cursor: onPick ? "pointer" : undefined, overflow: "hidden" }}
          >
            <div style={{ fontWeight: d === today ? 700 : undefined, color: d === today ? "#d4540a" : off(d) ? "#8c8c8c" : undefined }}>{i + 1}</div>
            {render(d)}
          </div>
        );
      })}
    </div>
  );
}

/** 平常週一到週五上班，例外日以行事曆為準。 */
export function isOff(day: string, kind?: "holiday" | "workday") {
  return kind ? kind === "holiday" : [0, 6].includes(dayjs(day).day());
}
