"use client";

import { Space } from "antd";
import { SERIES_COLORS } from "@/components/BarChart";
import LinePlot, { Legend } from "@/components/LinePlot";
import type { MechCurve } from "@/lib/api";

/** 整齊的 x 軸刻度：1、2、5 × 10ⁿ 的間距，約 4～6 個。 */
function niceTicks(lo: number, hi: number): number[] {
  const span = hi - lo;
  if (!(span > 0)) return [lo];
  const raw = span / 6;
  const p = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map((m) => m * p).find((s) => s >= raw) ?? 10 * p;
  const out: number[] = [];
  for (let t = Math.ceil((lo - step * 0.01) / step) * step; t <= hi + step * 1e-6; t += step) out.push(Math.round(t * 1e6) / 1e6);
  return out;
}

/** 計算結果的曲線（extra.curves）：每張圖一個 y 軸；多條線時附圖例；限值線與標記點。 */
export default function CurveCharts({ curves }: { curves: MechCurve[] }) {
  return (
    <div
      style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(360px, 440px))", gap: 16 }}
      data-testid="mech-curves"
    >
      {curves.map((c, ci) => {
        const lines = c.lines.slice(0, 4).map((l, i) => ({ name: l.name, color: SERIES_COLORS[i], values: l.values }));
        const short = c.x_unit.length <= 1;
        const x = c.x.map((v) => v ?? 0);
        return (
          <div key={c.title} data-testid={`mech-curve-${ci}`}>
            <LinePlot
              title={c.title}
              unit={c.unit}
              x={x}
              xUnit={short ? c.x_unit : ""}
              xLabel={c.x_label}
              xTicks={niceTicks(x[0], x[x.length - 1])}
              lines={lines}
              limits={c.limits}
              markers={c.markers}
              testid={`mech-curve-plot-${ci}`}
              height={190}
              width={420}
              padRight={72}
            />
            <Space style={{ width: "100%", justifyContent: "space-between", marginTop: 2 }} wrap>
              {lines.length > 1 ? <Legend items={lines} /> : <span />}
              <span style={{ fontSize: 12, color: "rgba(0,0,0,0.45)" }}>
                橫軸：{c.x_label}
                {c.x_unit && `（${c.x_unit}）`}
              </span>
            </Space>
          </div>
        );
      })}
    </div>
  );
}
