"use client";

import { useRef, useState } from "react";
import { SERIES_COLORS } from "@/components/BarChart";
import type { MechProfile } from "@/lib/api";

const W = 640;
const H = 150;
const PAD = { l: 52, r: 76, t: 14, b: 26 };
const INK = "rgba(0,0,0,0.88)";
const MUTED = "rgba(0,0,0,0.45)";
const GRID = "rgba(0,0,0,0.08)";

/** 估算 11px 文字在 viewBox 中的寬度（中文約 11、其他約 6.5）。 */
const textW = (t: string) => Array.from(t).reduce((w, c) => w + (/[\u0000-\u00ff]/.test(c) ? 6.5 : 11), 0);

const fmt = (v: number, d = 2) => (Math.abs(v) >= 100 ? v.toFixed(0) : v.toFixed(d).replace(/\.?0+$/, ""));

function niceMax(v: number) {
  if (v <= 0) return 1;
  const p = 10 ** Math.floor(Math.log10(v));
  const n = v / p;
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * p;
}

/** 一張單數列小圖：x 為時間，y 由呼叫端給定範圍；hover 顯示十字線與該時間點的值。 */
function Plot(props: {
  title: string;
  unit: string;
  tEnd: number;
  yMin: number;
  yMax: number;
  valueAt: (t: number) => { value: number; label?: string };
  children: (x: (t: number) => number, y: (v: number) => number) => React.ReactNode;
  testid: string;
}) {
  const { tEnd, yMin, yMax } = props;
  const ref = useRef<SVGSVGElement>(null);
  const [hover, setHover] = useState<number | null>(null);
  const x = (t: number) => PAD.l + (t / tEnd) * (W - PAD.l - PAD.r);
  const y = (v: number) => PAD.t + (1 - (v - yMin) / (yMax - yMin || 1)) * (H - PAD.t - PAD.b);
  const ticks = [yMin, ...(yMin < 0 ? [0] : []), yMax].filter((v, i, a) => a.indexOf(v) === i);
  const tTicks = [0, tEnd / 4, tEnd / 2, (3 * tEnd) / 4, tEnd];
  const onMove = (e: React.MouseEvent) => {
    const r = ref.current!.getBoundingClientRect();
    const px = ((e.clientX - r.left) / r.width) * W;
    const t = ((px - PAD.l) / (W - PAD.l - PAD.r)) * tEnd;
    setHover(t < 0 || t > tEnd ? null : t);
  };
  const hv = hover != null ? props.valueAt(hover) : null;
  return (
    <div style={{ position: "relative" }} data-testid={props.testid}>
      <div style={{ fontSize: 13, color: INK, fontWeight: 500, marginBottom: 2 }}>
        {props.title}
        <span style={{ color: MUTED, fontWeight: 400 }}>（{props.unit}）</span>
      </div>
      <svg
        ref={ref}
        viewBox={`0 0 ${W} ${H}`}
        style={{ width: "100%", height: "auto", display: "block" }}
        onMouseMove={onMove}
        onMouseLeave={() => setHover(null)}
        role="img"
        aria-label={props.title}
      >
        {ticks.map((v) => (
          <g key={v}>
            <line x1={PAD.l} x2={W - PAD.r} y1={y(v)} y2={y(v)} stroke={v === 0 ? "rgba(0,0,0,0.25)" : GRID} />
            <text x={PAD.l - 6} y={y(v)} dy="0.32em" textAnchor="end" fontSize={11} fill={MUTED}>
              {fmt(v)}
            </text>
          </g>
        ))}
        {tTicks.map((t) => (
          <text key={t} x={x(t)} y={H - 8} textAnchor="middle" fontSize={11} fill={MUTED}>
            {fmt(t)} s
          </text>
        ))}
        {props.children(x, y)}
        {hover != null && <line x1={x(hover)} x2={x(hover)} y1={PAD.t} y2={H - PAD.b} stroke="rgba(0,0,0,0.35)" strokeDasharray="3 3" />}
        <rect x={PAD.l} y={PAD.t} width={W - PAD.l - PAD.r} height={H - PAD.t - PAD.b} fill="transparent" />
      </svg>
      {hover != null && hv && (
        <div
          style={{
            position: "absolute",
            left: `${(x(hover) / W) * 100}%`,
            top: 18,
            transform: x(hover) > W * 0.7 ? "translateX(calc(-100% - 8px))" : "translateX(8px)",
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
          <div style={{ color: MUTED }}>
            t = {fmt(hover, 3)} s{hv.label ? `・${hv.label}` : ""}
          </div>
          <div>
            <b>{fmt(hv.value)}</b> {props.unit}
          </div>
        </div>
      )}
    </div>
  );
}

/** 馬達運轉曲線：上為轉速、下為扭矩，各一張單數列圖（不用雙軸）。 */
export default function MotionChart({ profile }: { profile: MechProfile }) {
  const tEnd = profile.time[profile.time.length - 1] || 1;
  const color = SERIES_COLORS[0];
  const vPeak = Math.max(...profile.speed, 0);
  const speedAt = (t: number) => {
    const ts = profile.time;
    for (let i = 1; i < ts.length; i++) {
      if (t <= ts[i]) {
        const f = ts[i] === ts[i - 1] ? 1 : (t - ts[i - 1]) / (ts[i] - ts[i - 1]);
        return { value: profile.speed[i - 1] + f * (profile.speed[i] - profile.speed[i - 1]) };
      }
    }
    return { value: profile.speed[profile.speed.length - 1] };
  };
  const segAt = (t: number) => profile.torque.find((s) => t >= s.t0 && t <= s.t1) ?? profile.torque[profile.torque.length - 1];
  const tVals = profile.torque.map((s) => s.value);
  const tMax = niceMax(Math.max(...tVals, profile.max_t, 0) * 1.05);
  const tMinRaw = Math.min(...tVals, 0);
  const tMin = tMinRaw < 0 ? -niceMax(-tMinRaw * 1.05) : 0;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12, maxWidth: 760 }} data-testid="mech-motion-chart">
      <Plot title="馬達轉速" unit="rpm" tEnd={tEnd} yMin={0} yMax={niceMax(vPeak * 1.1)} valueAt={speedAt} testid="mech-chart-speed">
        {(x, y) => {
          const pts = profile.time.map((t, i) => `${x(t)},${y(profile.speed[i])}`).join(" ");
          const peakI = profile.speed.indexOf(vPeak);
          const mid = (profile.time[peakI] + (profile.time[peakI + 1] ?? profile.time[peakI])) / 2;
          return (
            <>
              <polygon points={`${x(0)},${y(0)} ${pts} ${x(tEnd)},${y(0)}`} fill={color} opacity={0.12} />
              <polyline points={pts} fill="none" stroke={color} strokeWidth={2} strokeLinejoin="round" />
              <text x={x(mid)} y={y(vPeak) - 6} textAnchor="middle" fontSize={11} fill={INK}>
                {fmt(vPeak)} rpm
              </text>
            </>
          );
        }}
      </Plot>
      <Plot
        title="馬達扭矩"
        unit="N·m"
        tEnd={tEnd}
        yMin={tMin}
        yMax={tMax}
        valueAt={(t) => {
          const s = segAt(t);
          return { value: s.value, label: s.label };
        }}
        testid="mech-chart-torque"
      >
        {(x, y) => (
          <>
            {[
              { v: profile.max_t, name: "最大" },
              { v: profile.rated_t, name: "額定" },
            ].map((r) => (
              <g key={r.name}>
                <line x1={x(0)} x2={x(tEnd)} y1={y(r.v)} y2={y(r.v)} stroke={MUTED} strokeDasharray="4 4" />
                <text x={x(tEnd) + 6} y={y(r.v)} dy="0.32em" fontSize={11} fill={MUTED}>
                  {r.name} {fmt(r.v)}
                </text>
              </g>
            ))}
            {profile.torque.map((s) => {
              const y0 = y(0);
              const y1 = y(s.value);
              const w = Math.max(x(s.t1) - x(s.t0) - 2, 1);
              const full = `${s.label} ${fmt(s.value)}`;
              const text = textW(full) + 4 < w ? full : textW(fmt(s.value)) + 4 < w ? fmt(s.value) : "";
              return (
                <g key={s.label}>
                  <rect x={x(s.t0) + 1} y={Math.min(y0, y1)} width={w} height={Math.max(Math.abs(y0 - y1), 1)} fill={color} opacity={0.85} rx={2} />
                  {text && (
                    <text x={x(s.t0) + 1 + w / 2} y={s.value >= 0 ? y1 - 4 : y1 + 12} textAnchor="middle" fontSize={11} fill={INK}>
                      {text}
                    </text>
                  )}
                </g>
              );
            })}
          </>
        )}
      </Plot>
    </div>
  );
}
