"use client";

import { Space, Table, Typography } from "antd";
import { useRef, useState } from "react";
import { SERIES_COLORS } from "@/components/BarChart";
import type { MechIso230 } from "@/lib/api";

const W = 720;
const H = 280;
const PAD = { l: 48, r: 20, t: 14, b: 30 };
const INK = "rgba(0,0,0,0.88)";
const MUTED = "rgba(0,0,0,0.45)";
const GRID = "rgba(0,0,0,0.08)";
const UP = SERIES_COLORS[0];
const DOWN = SERIES_COLORS[1];

const f2 = (v: number) => (Math.round(v * 100) / 100).toString();

function niceStep(span: number) {
  const raw = span / 5;
  const p = 10 ** Math.floor(Math.log10(raw || 1));
  const n = raw / p;
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * p;
}

/** ISO 230-2 偏差圖：正向與反向平均線、±2s 區帶、各次量測點；滑過顯示該位置統計。 */
export default function Iso230Chart({ iso }: { iso: MechIso230 }) {
  const ref = useRef<SVGSVGElement>(null);
  const [hi, setHi] = useState<number | null>(null);
  const t = iso.targets;
  const n = t.length;
  const lo = Math.min(...iso.mean_up.map((m, i) => m - 2 * iso.s_up[i]), ...iso.mean_down.map((m, i) => m - 2 * iso.s_down[i]), ...iso.up.flat(), ...iso.down.flat(), 0);
  const hiV = Math.max(...iso.mean_up.map((m, i) => m + 2 * iso.s_up[i]), ...iso.mean_down.map((m, i) => m + 2 * iso.s_down[i]), ...iso.up.flat(), ...iso.down.flat(), 0);
  const step = niceStep(hiV - lo || 1);
  const yMin = Math.floor(lo / step) * step;
  const yMax = Math.ceil(hiV / step) * step || step;
  const x0 = t[0];
  const x1 = t[n - 1];
  const sx = (v: number) => PAD.l + ((v - x0) / (x1 - x0 || 1)) * (W - PAD.l - PAD.r);
  const sy = (v: number) => PAD.t + (1 - (v - yMin) / (yMax - yMin || 1)) * (H - PAD.t - PAD.b);
  const yTicks: number[] = [];
  for (let v = yMin; v <= yMax + 1e-9; v += step) yTicks.push(Math.round(v * 1e6) / 1e6);
  const xEvery = Math.max(1, Math.ceil(n / 10));
  const line = (m: number[]) => m.map((v, i) => `${i ? "L" : "M"}${sx(t[i]).toFixed(1)},${sy(v).toFixed(1)}`).join("");
  const band = (m: number[], s: number[]) =>
    `${m.map((v, i) => `${i ? "L" : "M"}${sx(t[i]).toFixed(1)},${sy(v + 2 * s[i]).toFixed(1)}`).join("")}` +
    `${m.map((_, j) => n - 1 - j).map((i) => `L${sx(t[i]).toFixed(1)},${sy(m[i] - 2 * s[i]).toFixed(1)}`).join("")}Z`;
  const onMove = (e: React.MouseEvent) => {
    const r = ref.current!.getBoundingClientRect();
    const px = ((e.clientX - r.left) / r.width) * W;
    let best = 0;
    t.forEach((v, i) => {
      if (Math.abs(sx(v) - px) < Math.abs(sx(t[best]) - px)) best = i;
    });
    setHi(best);
  };
  const rows = t.map((v, i) => ({
    key: i,
    target: v,
    mu: iso.mean_up[i],
    md: iso.mean_down[i],
    su: iso.s_up[i],
    sd: iso.s_down[i],
    b: iso.b[i],
    r: iso.r_i[i],
  }));
  return (
    <Space direction="vertical" size={8} style={{ width: "100%", maxWidth: 780 }} data-testid="iso230-chart">
      <Typography.Text strong>
        分度偏差（″）<Typography.Text type="secondary" style={{ fontWeight: 400, fontSize: 12, marginLeft: 8 }}>橫軸為目標角度；區帶為平均 ± 2s</Typography.Text>
      </Typography.Text>
      <Space size={16} style={{ fontSize: 12 }}>
        {[
          { c: UP, l: "正向 ↑" },
          { c: DOWN, l: "反向 ↓" },
        ].map((x) => (
          <span key={x.l}>
            <span style={{ display: "inline-block", width: 14, height: 3, background: x.c, verticalAlign: "middle", marginRight: 6, borderRadius: 2 }} />
            {x.l}
          </span>
        ))}
      </Space>
      <div style={{ position: "relative" }}>
        <svg
          ref={ref}
          viewBox={`0 0 ${W} ${H}`}
          style={{ width: "100%", height: "auto", display: "block" }}
          onMouseMove={onMove}
          onMouseLeave={() => setHi(null)}
          role="img"
          aria-label="分度偏差圖"
          data-testid="iso230-svg"
        >
          {yTicks.map((v) => (
            <g key={v}>
              <line x1={PAD.l} x2={W - PAD.r} y1={sy(v)} y2={sy(v)} stroke={v === 0 ? "rgba(0,0,0,0.3)" : GRID} />
              <text x={PAD.l - 6} y={sy(v)} dy="0.32em" textAnchor="end" fontSize={11} fill={MUTED}>
                {f2(v)}
              </text>
            </g>
          ))}
          {t.map((v, i) =>
            i % xEvery === 0 || i === n - 1 ? (
              <text key={v} x={sx(v)} y={H - 10} textAnchor="middle" fontSize={11} fill={MUTED}>
                {f2(v)}°
              </text>
            ) : null,
          )}
          <path d={band(iso.mean_up, iso.s_up)} fill={UP} opacity={0.12} />
          <path d={band(iso.mean_down, iso.s_down)} fill={DOWN} opacity={0.12} />
          {iso.up.map((run, k) =>
            run.map((v, i) => <circle key={`u${k}-${i}`} cx={sx(t[i])} cy={sy(v)} r={2.5} fill={UP} opacity={0.5} />),
          )}
          {iso.down.map((run, k) =>
            run.map((v, i) => <circle key={`d${k}-${i}`} cx={sx(t[i])} cy={sy(v)} r={2.5} fill={DOWN} opacity={0.5} />),
          )}
          <path d={line(iso.mean_up)} fill="none" stroke={UP} strokeWidth={2} strokeLinejoin="round" />
          <path d={line(iso.mean_down)} fill="none" stroke={DOWN} strokeWidth={2} strokeLinejoin="round" />
          {hi != null && (
            <>
              <line x1={sx(t[hi])} x2={sx(t[hi])} y1={PAD.t} y2={H - PAD.b} stroke="rgba(0,0,0,0.35)" strokeDasharray="3 3" />
              <circle cx={sx(t[hi])} cy={sy(iso.mean_up[hi])} r={4.5} fill={UP} stroke="#fff" strokeWidth={2} />
              <circle cx={sx(t[hi])} cy={sy(iso.mean_down[hi])} r={4.5} fill={DOWN} stroke="#fff" strokeWidth={2} />
            </>
          )}
          <rect x={PAD.l} y={PAD.t} width={W - PAD.l - PAD.r} height={H - PAD.t - PAD.b} fill="transparent" />
        </svg>
        {hi != null && (
          <div
            data-testid="iso230-tip"
            style={{
              position: "absolute",
              left: `${(sx(t[hi]) / W) * 100}%`,
              top: 8,
              transform: sx(t[hi]) > W * 0.65 ? "translateX(calc(-100% - 10px))" : "translateX(10px)",
              background: "#fff",
              border: "1px solid rgba(0,0,0,0.12)",
              borderRadius: 6,
              padding: "4px 8px",
              fontSize: 12,
              color: INK,
              pointerEvents: "none",
              whiteSpace: "nowrap",
              boxShadow: "0 2px 8px rgba(0,0,0,0.08)",
            }}
          >
            <div style={{ color: MUTED }}>目標 {f2(t[hi])}°</div>
            <div>
              正向 x̄ <b>{f2(iso.mean_up[hi])}″</b>，s {f2(iso.s_up[hi])}
            </div>
            <div>
              反向 x̄ <b>{f2(iso.mean_down[hi])}″</b>，s {f2(iso.s_down[hi])}
            </div>
            <div>
              反向差 B {f2(iso.b[hi])}″，重複 R {f2(iso.r_i[hi])}″
            </div>
          </div>
        )}
      </div>
      <Table
        size="small"
        pagination={false}
        dataSource={rows}
        data-testid="iso230-table"
        scroll={{ y: 260 }}
        columns={[
          { title: "目標", dataIndex: "target", render: (v) => `${f2(v)}°` },
          { title: "x̄↑", dataIndex: "mu", align: "right", render: f2 },
          { title: "s↑", dataIndex: "su", align: "right", render: f2 },
          { title: "x̄↓", dataIndex: "md", align: "right", render: f2 },
          { title: "s↓", dataIndex: "sd", align: "right", render: f2 },
          { title: "B", dataIndex: "b", align: "right", render: f2 },
          { title: "R", dataIndex: "r", align: "right", render: f2 },
        ]}
      />
    </Space>
  );
}
