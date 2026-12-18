"use client";

import { DownloadOutlined } from "@ant-design/icons";
import { App, Button, Select, Space, Table, Tag, Typography } from "antd";
import { useMemo, useRef, useState } from "react";
import { SERIES_COLORS } from "@/components/BarChart";
import { auth, authUrl, type MechCam, type MechCamCompare, type MechValue } from "@/lib/api";

const H = 150;
const PAD = { l: 48, r: 56, t: 12, b: 24 };
const INK = "rgba(0,0,0,0.88)";
const MUTED = "rgba(0,0,0,0.45)";
const GRID = "rgba(0,0,0,0.08)";
const LIMIT = "#495057";

const fmt = (v: number | null | undefined, d = 2) => {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  const a = Math.abs(v);
  if (Number.isInteger(v)) return String(v);
  return a >= 1000 ? v.toFixed(0) : a >= 100 ? v.toFixed(1) : v.toFixed(d).replace(/\.?0+$/, "") || "0";
};

function niceRange(lo: number, hi: number): [number, number] {
  const nice = (v: number) => {
    if (v <= 0) return 0;
    const p = 10 ** Math.floor(Math.log10(v));
    const n = v / p;
    return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * p;
  };
  const top = hi > 0 ? nice(hi * 1.05) : 0;
  const bot = lo < 0 ? -nice(-lo * 1.05) : 0;
  return top === bot ? [bot, bot + 1] : [bot, top];
}

type Line = { name: string; color: string; values: (number | null)[] };

/** 單一 y 軸的線圖：可多條線（同單位）、可畫限值線；滑過顯示十字線與各線數值。 */
function LinePlot(props: {
  title: string;
  unit: string;
  x: number[];
  xUnit: string;
  lines: Line[];
  limit?: { value: number; label: string } | null;
  testid: string;
  height?: number;
  xTicks?: number[];
  width?: number;
}) {
  const { x, lines, limit } = props;
  const h = props.height ?? H;
  const W = props.width ?? 380;
  const ref = useRef<SVGSVGElement>(null);
  const [hi, setHi] = useState<number | null>(null);
  const x0 = x[0];
  const x1 = x[x.length - 1] || 1;
  const vals = lines.flatMap((l) => l.values.filter((v): v is number => v !== null && Number.isFinite(v)));
  if (limit) vals.push(limit.value);
  const [yMin, yMax] = niceRange(Math.min(0, ...vals), Math.max(0, ...vals));
  const sx = (v: number) => PAD.l + ((v - x0) / (x1 - x0 || 1)) * (W - PAD.l - PAD.r);
  const sy = (v: number) => PAD.t + (1 - (v - yMin) / (yMax - yMin || 1)) * (h - PAD.t - PAD.b);
  const yTicks = [yMin, ...(yMin < 0 && yMax > 0 ? [0] : []), yMax];
  const xTicks = props.xTicks ?? [0, 0.25, 0.5, 0.75, 1].map((f) => x0 + f * (x1 - x0));
  const path = (vs: (number | null)[]) => {
    let d = "";
    let pen = false;
    vs.forEach((v, i) => {
      if (v === null || !Number.isFinite(v)) {
        pen = false;
        return;
      }
      d += `${pen ? "L" : "M"}${sx(x[i]).toFixed(1)},${sy(v).toFixed(1)}`;
      pen = true;
    });
    return d;
  };
  const onMove = (e: React.MouseEvent) => {
    const r = ref.current!.getBoundingClientRect();
    const px = ((e.clientX - r.left) / r.width) * W;
    if (px < PAD.l || px > W - PAD.r) return setHi(null);
    const xv = x0 + ((px - PAD.l) / (W - PAD.l - PAD.r)) * (x1 - x0);
    let best = 0;
    x.forEach((v, i) => {
      if (Math.abs(v - xv) < Math.abs(x[best] - xv)) best = i;
    });
    setHi(best);
  };
  return (
    <div style={{ position: "relative" }} data-testid={props.testid}>
      <div style={{ fontSize: 13, color: INK, fontWeight: 500, marginBottom: 2 }}>
        {props.title}
        {props.unit && <span style={{ color: MUTED, fontWeight: 400 }}>（{props.unit}）</span>}
      </div>
      <svg
        ref={ref}
        viewBox={`0 0 ${W} ${h}`}
        style={{ width: "100%", height: "auto", display: "block" }}
        onMouseMove={onMove}
        onMouseLeave={() => setHi(null)}
        role="img"
        aria-label={props.title}
      >
        {yTicks.map((v) => (
          <g key={v}>
            <line x1={PAD.l} x2={W - PAD.r} y1={sy(v)} y2={sy(v)} stroke={v === 0 ? "rgba(0,0,0,0.25)" : GRID} />
            <text x={PAD.l - 6} y={sy(v)} dy="0.32em" textAnchor="end" fontSize={11} fill={MUTED}>
              {fmt(v)}
            </text>
          </g>
        ))}
        {xTicks.map((t) => (
          <text key={t} x={sx(t)} y={h - 7} textAnchor="middle" fontSize={11} fill={MUTED}>
            {fmt(t)}
            {props.xUnit}
          </text>
        ))}
        {limit && (
          <g>
            <line x1={PAD.l} x2={W - PAD.r} y1={sy(limit.value)} y2={sy(limit.value)} stroke={LIMIT} strokeDasharray="4 4" />
            <text x={W - PAD.r + 6} y={sy(limit.value)} dy="0.32em" fontSize={11} fill={MUTED}>
              {limit.label} {fmt(limit.value)}
            </text>
          </g>
        )}
        {lines.map((l) => (
          <path key={l.name} d={path(l.values)} fill="none" stroke={l.color} strokeWidth={2} strokeLinejoin="round" />
        ))}
        {hi != null && <line x1={sx(x[hi])} x2={sx(x[hi])} y1={PAD.t} y2={h - PAD.b} stroke="rgba(0,0,0,0.35)" strokeDasharray="3 3" />}
        {hi != null &&
          lines.map((l) =>
            l.values[hi] != null && Number.isFinite(l.values[hi]) ? (
              <circle key={l.name} cx={sx(x[hi])} cy={sy(l.values[hi] as number)} r={4} fill={l.color} stroke="#fff" strokeWidth={2} />
            ) : null,
          )}
      </svg>
      {hi != null && (
        <div
          style={{
            position: "absolute",
            left: `${(sx(x[hi]) / W) * 100}%`,
            top: 18,
            transform: sx(x[hi]) > W * 0.7 ? "translateX(calc(-100% - 8px))" : "translateX(8px)",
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
            {fmt(x[hi], 3)}
            {props.xUnit}
          </div>
          {lines.map((l) => (
            <div key={l.name}>
              {lines.length > 1 && <span style={{ display: "inline-block", width: 8, height: 8, borderRadius: 2, background: l.color, marginRight: 6 }} />}
              {lines.length > 1 && `${l.name} `}
              <b>{fmt(l.values[hi])}</b> {props.unit}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function Legend({ items }: { items: { name: string; color: string }[] }) {
  return (
    <Space size={14} wrap style={{ fontSize: 12, color: INK }}>
      {items.map((i) => (
        <span key={i.name}>
          <span style={{ display: "inline-block", width: 14, height: 3, background: i.color, verticalAlign: "middle", marginRight: 6, borderRadius: 2 }} />
          {i.name}
        </span>
      ))}
    </Space>
  );
}

/** 凸輪曲線：運動曲線比較表、選用曲線的位移／速度／加速度／躍度、無因次加速度比較、壓力角與曲率分布。 */
export default function CamCurveChart({ cam }: { cam: MechCam }) {
  const [others, setOthers] = useState<string[]>(() => (cam.curve === "ms" ? ["mt", "cycloidal"] : ["ms"]).filter((k) => k !== cam.curve));
  const color = SERIES_COLORS[0];
  const labels = useMemo(() => Object.fromEntries(cam.compare.map((r) => [r.key, r.label])), [cam.compare]);
  const tAxis = useMemo(() => (cam.dimless[cam.curve] ?? []).map((_, i, a) => i / (a.length - 1)), [cam.dimless, cam.curve]);
  const overlay: Line[] = [cam.curve, ...others.filter((k) => k !== cam.curve)].slice(0, 4).map((k, i) => ({
    name: labels[k] ?? k,
    color: SERIES_COLORS[i],
    values: cam.dimless[k] ?? [],
  }));
  const xTicks =
    cam.x_unit === "°"
      ? [0, 90, 180, 270, 360].filter((t) => t >= cam.x[0] && t <= cam.x[cam.x.length - 1])
      : undefined;
  return (
    <Space direction="vertical" size={14} style={{ width: "100%", maxWidth: 780 }} data-testid="cam-chart">
      <div>
        <Typography.Text strong>運動曲線比較</Typography.Text>
        <Typography.Text type="secondary" style={{ marginLeft: 8, fontSize: 12 }}>
          無因次最大值：Vm 速度、Am 加速度、Jm 躍度、(AV)m 影響驅動扭矩
        </Typography.Text>
        <Table<MechCamCompare>
          rowKey="key"
          size="small"
          pagination={false}
          dataSource={cam.compare}
          data-testid="cam-compare"
          style={{ marginTop: 6 }}
          rowClassName={(r) => (cam.curves.includes(r.key) ? "cam-row-selected" : "")}
          columns={[
            {
              title: "曲線",
              dataIndex: "label",
              render: (v, r) => (
                <Space size={6}>
                  <span style={{ fontWeight: cam.curves.includes(r.key) ? 600 : 400 }}>{v}</span>
                  {cam.curves.includes(r.key) && <Tag color="blue">使用中</Tag>}
                </Space>
              ),
            },
            { title: "Vm", dataIndex: "vm", align: "right", width: 90, render: (v) => fmt(v, 3) },
            { title: "Am", dataIndex: "am", align: "right", width: 90, render: (v) => fmt(v, 3) },
            { title: "Jm", dataIndex: "jm", align: "right", width: 90, render: (v) => (v == null ? "∞" : fmt(v, 1)) },
            { title: "(AV)m", dataIndex: "avm", align: "right", width: 90, render: (v) => fmt(v, 3) },
          ]}
        />
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(320px, 1fr))", gap: 12 }} data-testid="cam-series">
        {cam.series.map((s) => (
          <LinePlot
            key={s.key}
            title={s.label}
            unit={s.unit}
            x={cam.x}
            xUnit={cam.x_unit}
            xTicks={xTicks}
            lines={[{ name: s.label, color, values: s.values }]}
            testid={`cam-plot-${s.key}`}
          />
        ))}
      </div>
      <div data-testid="cam-overlay">
        <Space wrap style={{ marginBottom: 6 }}>
          <Typography.Text strong>無因次加速度比較</Typography.Text>
          <Select
            mode="multiple"
            size="small"
            style={{ minWidth: 280 }}
            placeholder="加入比較曲線（最多 3 條）"
            value={others}
            maxCount={3}
            onChange={setOthers}
            data-testid="cam-overlay-select"
            options={cam.compare.filter((r) => r.key !== cam.curve).map((r) => ({ value: r.key, label: r.label }))}
          />
        </Space>
        <Legend items={overlay} />
        <LinePlot title="" unit="" x={tAxis} xUnit="" lines={overlay} testid="cam-plot-overlay" height={190} width={640} />
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          橫軸 T = 時間 ÷ 動作時間；縱軸 A = 加速度 × 動作時間² ÷ 行程
        </Typography.Text>
      </div>
      {cam.pressure && (
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(320px, 1fr))", gap: 12 }}>
          <LinePlot
            title="壓力角"
            unit="°"
            x={cam.x}
            xUnit={cam.x_unit}
            xTicks={xTicks}
            lines={[{ name: "壓力角", color, values: cam.pressure }]}
            limit={cam.pressure_max != null ? { value: cam.pressure_max, label: "容許" } : null}
            testid="cam-plot-pressure"
          />
          {cam.rho && (
            <LinePlot
              title="節曲線曲率半徑"
              unit="mm"
              x={cam.x}
              xUnit={cam.x_unit}
              xTicks={xTicks}
              lines={[{ name: "曲率半徑", color, values: cam.rho }]}
              limit={cam.rho_min != null ? { value: cam.rho_min, label: "下限" } : null}
              testid="cam-plot-rho"
            />
          )}
        </div>
      )}
    </Space>
  );
}

/** 輪廓匯出：有紀錄時直接下載；試算中用目前輸入預覽。 */
export function CamExportButtons({ tool, runId, inputs, number }: { tool: string; runId?: number; inputs?: Record<string, MechValue>; number?: string }) {
  const { message } = App.useApp();
  const [busy, setBusy] = useState<string | null>(null);
  const preview = async (fmt: "csv" | "dxf") => {
    setBusy(fmt);
    try {
      const headers: Record<string, string> = { "Content-Type": "application/json" };
      if (auth.token) headers.Authorization = `Bearer ${auth.token}`;
      const res = await fetch(`/api/mech-calc/${tool}/cam-export?fmt=${fmt}`, { method: "POST", headers, body: JSON.stringify({ inputs }) });
      if (!res.ok) throw new Error((await res.json().catch(() => null))?.detail ?? `匯出失敗（${res.status}）`);
      const url = URL.createObjectURL(await res.blob());
      const a = document.createElement("a");
      a.href = url;
      a.download = `${number ?? tool}-cam.${fmt}`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  };
  const btn = (fmt: "csv" | "dxf", label: string) =>
    runId ? (
      <Button key={fmt} icon={<DownloadOutlined />} href={authUrl(`/api/mech-calc/runs/${runId}/cam.${fmt}`)} data-testid={`cam-export-${fmt}`}>
        {label}
      </Button>
    ) : (
      <Button key={fmt} icon={<DownloadOutlined />} loading={busy === fmt} onClick={() => preview(fmt)} data-testid={`cam-export-${fmt}`}>
        {label}
      </Button>
    );
  return (
    <Space wrap>
      {btn("csv", "匯出輪廓 CSV")}
      {btn("dxf", "匯出 DXF（展開圖）")}
    </Space>
  );
}
