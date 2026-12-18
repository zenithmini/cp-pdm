"use client";

import { DownloadOutlined } from "@ant-design/icons";
import { App, Button, Select, Space, Table, Tag, Typography } from "antd";
import { useMemo, useState } from "react";
import { SERIES_COLORS } from "@/components/BarChart";
import LinePlot, { fmt, Legend, type Line } from "@/components/LinePlot";
import { auth, authUrl, type MechCam, type MechCamCompare, type MechValue } from "@/lib/api";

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
