"use client";

// P96：公差疊加分析的蒙地卡羅直方圖、公差分配建議與墊片分級。
// 直方圖只有一個數列，用參考色盤的第一個分類色；超出設計要求的區間用狀態色（嚴重），並附圖例文字，不只靠顏色。

import { ExperimentOutlined } from "@ant-design/icons";
import { Alert, Button, Descriptions, Empty, Radio, Space, Table, Tabs, Tag, Tooltip, Typography } from "antd";
import { useState } from "react";
import { SERIES_COLORS } from "@/components/BarChart";
import { tsFmt, type TsAllocation, type TsAnalysis, type TsMc, type TsShim } from "@/lib/api";

const BAR = SERIES_COLORS[0];
const OUT = "#d03b3b"; // 狀態色：超出設計要求
const TEXT = "#191919";
const TEXT2 = "#666666";
const GRID = "#ececec";

const ppm = (v: number) => (v >= 100 ? v.toFixed(0) : v >= 1 ? v.toFixed(1) : v.toFixed(2));

/** 封閉尺寸分佈直方圖：40 格，上下限畫虛線。 */
export function McHistogram({ mc, reqLower, reqUpper, unit }: { mc: TsMc; reqLower: number | null; reqUpper: number | null; unit: string }) {
  const [hover, setHover] = useState<number | null>(null);
  const W = 640;
  const H = 220;
  const pad = { l: 44, r: 12, t: 22, b: 34 };
  const { counts, edges } = mc.histogram;
  const lo = Math.min(edges[0], reqLower ?? edges[0]);
  const hi = Math.max(edges[edges.length - 1], reqUpper ?? edges[edges.length - 1]);
  const span = hi - lo || 1;
  const x = (v: number) => pad.l + ((v - lo) / span) * (W - pad.l - pad.r);
  const maxC = Math.max(...counts, 1);
  const y = (c: number) => pad.t + (1 - c / maxC) * (H - pad.t - pad.b);
  const outside = (i: number) => (reqLower !== null && edges[i + 1] <= reqLower) || (reqUpper !== null && edges[i] >= reqUpper);
  const ticks = [lo, lo + span / 2, hi];
  const hasOut = counts.some((c, i) => c > 0 && outside(i));
  const close = reqLower !== null && reqUpper !== null && x(reqUpper) - x(reqLower) < 130;
  return (
    <div data-testid="ts-mc-chart">
      <Typography.Text strong style={{ color: TEXT }}>
        封閉尺寸分佈（{mc.runs.toLocaleString()} 次模擬，種子 {mc.seed}）
      </Typography.Text>
      <svg viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", maxWidth: W, display: "block" }} role="img" aria-label="蒙地卡羅模擬的封閉尺寸直方圖">
        <line x1={pad.l} x2={W - pad.r} y1={H - pad.b} y2={H - pad.b} stroke={GRID} />
        {counts.map((c, i) => {
          const x0 = x(edges[i]);
          const x1 = x(edges[i + 1]);
          const w = Math.max(1, x1 - x0 - 2);
          const top = y(c);
          const h = H - pad.b - top;
          return (
            <g key={i} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}>
              <rect x={x0} y={pad.t} width={Math.max(1, x1 - x0)} height={H - pad.t - pad.b} fill="transparent" />
              {c > 0 && (
                <path
                  d={`M${x0 + 1},${H - pad.b} v${-Math.max(0, h - 2)} q0,-2 2,-2 h${Math.max(0, w - 4)} q2,0 2,2 v${Math.max(0, h - 2)} z`}
                  fill={outside(i) ? OUT : BAR}
                  opacity={hover === null || hover === i ? 1 : 0.55}
                />
              )}
            </g>
          );
        })}
        {[
          { v: reqLower, t: "下限", side: "end" as const },
          { v: reqUpper, t: "上限", side: "start" as const },
        ].map(
          (r) =>
            r.v !== null && (
              <g key={r.t}>
                <line x1={x(r.v)} x2={x(r.v)} y1={pad.t - 6} y2={H - pad.b} stroke={TEXT} strokeDasharray="4 3" strokeWidth={1.5} />
                {/* 上下限靠近時標籤往外側對齊，避免重疊 */}
                <text
                  x={x(r.v) + (close ? (r.side === "end" ? -3 : 3) : 0)}
                  y={pad.t - 9}
                  fontSize={11}
                  textAnchor={close ? r.side : "middle"}
                  fill={TEXT}
                >
                  {r.t} {tsFmt(r.v)}
                </text>
              </g>
            ),
        )}
        {ticks.map((t, i) => (
          <text key={i} x={x(t)} y={H - pad.b + 16} fontSize={11} fill={TEXT2} textAnchor={i === 0 ? "start" : i === 2 ? "end" : "middle"}>
            {tsFmt(t)}
          </text>
        ))}
        <text x={W - pad.r} y={H - 4} fontSize={11} fill={TEXT2} textAnchor="end">
          {unit}
        </text>
        <text x={pad.l - 6} y={pad.t + 4} fontSize={11} fill={TEXT2} textAnchor="end">
          {maxC.toLocaleString()}
        </text>
        <text x={pad.l - 6} y={H - pad.b} fontSize={11} fill={TEXT2} textAnchor="end">
          0
        </text>
        {hover !== null && (
          <g pointerEvents="none">
            <rect
              x={Math.min(Math.max(x(edges[hover]) - 70, pad.l), W - pad.r - 150)}
              y={pad.t}
              width={150}
              height={36}
              rx={4}
              fill="#fff"
              stroke={GRID}
            />
            <text x={Math.min(Math.max(x(edges[hover]) - 62, pad.l + 8), W - pad.r - 142)} y={pad.t + 15} fontSize={11} fill={TEXT}>
              {tsFmt(edges[hover])} ～ {tsFmt(edges[hover + 1])}
            </text>
            <text x={Math.min(Math.max(x(edges[hover]) - 62, pad.l + 8), W - pad.r - 142)} y={pad.t + 29} fontSize={11} fill={TEXT2}>
              {counts[hover].toLocaleString()} 次（{((counts[hover] / mc.runs) * 100).toFixed(2)}%）
            </text>
          </g>
        )}
      </svg>
      <Space size={16} style={{ fontSize: 12, color: TEXT2 }}>
        <span>
          <span style={{ display: "inline-block", width: 10, height: 10, borderRadius: 2, background: BAR, marginRight: 6 }} />
          設計要求內
        </span>
        {hasOut && (
          <span>
            <span style={{ display: "inline-block", width: 10, height: 10, borderRadius: 2, background: OUT, marginRight: 6 }} />
            超出設計要求
          </span>
        )}
        <span>虛線：設計要求上下限</span>
      </Space>
    </div>
  );
}

function McPanel({
  mc,
  reqLower,
  reqUpper,
  unit,
  canRun,
  running,
  onRun,
}: {
  mc: TsMc | null | undefined;
  reqLower: number | null;
  reqUpper: number | null;
  unit: string;
  canRun: boolean;
  running: boolean;
  onRun: () => void;
}) {
  const run = canRun && (
    <Button icon={<ExperimentOutlined />} loading={running} onClick={onRun} type={mc ? "default" : "primary"} data-testid="ts-mc-run">
      {mc ? "重新模擬" : "執行蒙地卡羅模擬"}
    </Button>
  );
  if (!mc)
    return (
      <Empty description="依各項分佈抽樣加總，估計不良率（ppm）與封閉尺寸的 Cpk；會先儲存再模擬">
        {run}
      </Empty>
    );
  return (
    <Space direction="vertical" style={{ width: "100%" }}>
      {mc.outdated && <Alert type="warning" showIcon message="尺寸鏈或設定在模擬後有變更，結果可能不準，請重新模擬" data-testid="ts-mc-outdated" />}
      <McHistogram mc={mc} reqLower={reqLower} reqUpper={reqUpper} unit={unit} />
      <Descriptions size="small" bordered column={{ xs: 1, md: 3 }} data-testid="ts-mc-stats">
        <Descriptions.Item label="不良率">
          <Typography.Text strong data-testid="ts-mc-ppm">
            {ppm(mc.ppm)} ppm
          </Typography.Text>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {" "}
            （下 {ppm(mc.ppm_low)}／上 {ppm(mc.ppm_high)}）
          </Typography.Text>
        </Descriptions.Item>
        <Descriptions.Item label="封閉尺寸 Cpk">{mc.cpk === null ? "—" : mc.cpk.toFixed(2)}</Descriptions.Item>
        <Descriptions.Item label="平均／標準差">
          {tsFmt(mc.mean)}／{tsFmt(mc.std)}
        </Descriptions.Item>
        <Descriptions.Item label="0.135%～99.865%">
          {tsFmt(mc.q_low)} ～ {tsFmt(mc.q_high)}
        </Descriptions.Item>
        <Descriptions.Item label="模擬最小～最大">
          {tsFmt(mc.min)} ～ {tsFmt(mc.max)}
        </Descriptions.Item>
        {mc.hot ? (
          <Descriptions.Item label="運轉溫度不良率">
            {ppm(mc.hot.ppm)} ppm（Cpk {mc.hot.cpk === null ? "—" : mc.hot.cpk.toFixed(2)}）
          </Descriptions.Item>
        ) : (
          <Descriptions.Item label="模擬時間">{mc.at.slice(0, 16).replace("T", " ")}</Descriptions.Item>
        )}
      </Descriptions>
      {run}
    </Space>
  );
}

const ACTION: Record<string, { text: string; color: string }> = {
  tighten: { text: "收緊", color: "orange" },
  loosen: { text: "可放寬", color: "green" },
  keep: { text: "維持", color: "default" },
};

function AllocationPanel({
  a,
  method,
  onMethod,
  canApply,
  onApply,
}: {
  a: TsAllocation | undefined;
  method: "wc" | "rss";
  onMethod: (m: "wc" | "rss") => void;
  canApply: boolean;
  onApply: (a: TsAllocation) => void;
}) {
  if (!a) return <Empty description="載入中" />;
  return (
    <Space direction="vertical" style={{ width: "100%" }} data-testid="ts-alloc">
      <Space wrap>
        <Radio.Group value={method} onChange={(e) => onMethod(e.target.value)} optionType="button" size="small">
          <Radio value="wc">WC 保證互換</Radio>
          <Radio value="rss">統計 3σ</Radio>
        </Radio.Group>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          依 ISO 286 公差單位 i＝0.45∛D＋0.001D 乘上加工難度權重分配；幾何公差與調整項不分配
        </Typography.Text>
      </Space>
      {a.error ? (
        <Alert type="info" showIcon message={a.error} />
      ) : (
        <>
          {a.advice.map((t) => (
            <Alert key={t} type="warning" showIcon message={t} />
          ))}
          <Table
            size="small"
            rowKey="index"
            pagination={false}
            dataSource={a.items}
            columns={[
              { title: "尺寸名稱", dataIndex: "label" },
              { title: "公稱", dataIndex: "nominal", align: "right", render: (v: number) => tsFmt(v) },
              { title: "目前 ±", dataIndex: "current_half", align: "right", render: (v: number) => tsFmt(v) },
              {
                title: "建議 ±",
                dataIndex: "suggested_half",
                align: "right",
                render: (v: number) => <Typography.Text strong>{tsFmt(v)}</Typography.Text>,
              },
              {
                title: <Tooltip title="建議公差帶寬可以做到的 ISO 286 等級（500 mm 以下）">IT 等級</Tooltip>,
                dataIndex: "it_grade",
                align: "center",
                render: (v: number | null) => (v ? `IT${v}` : "—"),
              },
              {
                title: "貢獻",
                dataIndex: "contribution_pct",
                align: "right",
                render: (v: number | null) => (v === null || v === undefined ? "—" : `${v.toFixed(1)}%`),
              },
              {
                title: "建議",
                dataIndex: "action",
                render: (v: string, r) => (
                  <Space size={4}>
                    <Tag color={ACTION[v].color}>{ACTION[v].text}</Tag>
                    {a.priority[0] === r.index && <Typography.Text type="secondary">優先</Typography.Text>}
                  </Space>
                ),
              },
            ]}
          />
          {canApply && a.items.length > 0 && a.k > 0 && (
            <Space>
              <Button onClick={() => onApply(a)} data-testid="ts-alloc-apply">
                套用建議公差
              </Button>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                保留各項公差帶中心，只改寬度；套用後請儲存
              </Typography.Text>
            </Space>
          )}
        </>
      )}
    </Space>
  );
}

function ShimPanel({ shim, unit }: { shim: TsShim | null | undefined; unit: string }) {
  if (!shim) return <Empty description="尺寸鏈沒有調整項；在項目的統計設定勾選「調整項（墊片）」即可計算墊片分級" />;
  if (shim.error) return <Alert type="info" showIcon message={shim.error} />;
  return (
    <Space direction="vertical" style={{ width: "100%" }} data-testid="ts-shim">
      {shim.warning && <Alert type="warning" showIcon message={shim.warning} data-testid="ts-shim-warning" />}
      <Typography.Text>
        其他尺寸合計（WC）{tsFmt(shim.rest_min)} ～ {tsFmt(shim.rest_max)} {unit}，以級距 {tsFmt(shim.step)} 分成{" "}
        <Typography.Text strong data-testid="ts-shim-count">
          {shim.count}
        </Typography.Text>{" "}
        級（最大可用級距 {tsFmt(shim.max_step)}，可在頁首修改級距）。量測其他尺寸合計後，選對應厚度的「{shim.label}」。
      </Typography.Text>
      <Table
        size="small"
        rowKey={(_, i) => String(i)}
        pagination={false}
        dataSource={shim.classes}
        columns={[
          { title: "級別", render: (_, __, i) => `第 ${i + 1} 級` },
          { title: `其他尺寸合計（${unit}）`, render: (_, c) => `${tsFmt(c.from)} ～ ${tsFmt(c.to)}` },
          { title: `墊片厚度（${unit}）`, dataIndex: "thickness", align: "right", render: (v: number) => <Typography.Text strong>{tsFmt(v)}</Typography.Text> },
        ]}
      />
    </Space>
  );
}

export default function TsAdvanced({
  mc,
  analysis,
  method,
  onMethod,
  reqLower,
  reqUpper,
  unit,
  editable,
  running,
  onRun,
  onApply,
}: {
  mc: TsMc | null | undefined;
  analysis: TsAnalysis | null;
  method: "wc" | "rss";
  onMethod: (m: "wc" | "rss") => void;
  reqLower: number | null;
  reqUpper: number | null;
  unit: string;
  editable: boolean;
  running: boolean;
  onRun: () => void;
  onApply: (a: TsAllocation) => void;
}) {
  return (
    <Tabs
      size="small"
      items={[
        {
          key: "mc",
          label: "蒙地卡羅",
          children: <McPanel mc={mc} reqLower={reqLower} reqUpper={reqUpper} unit={unit} canRun={editable} running={running} onRun={onRun} />,
        },
        {
          key: "alloc",
          label: <span data-testid="ts-tab-alloc">公差分配</span>,
          children: <AllocationPanel a={analysis?.allocation} method={method} onMethod={onMethod} canApply={editable} onApply={onApply} />,
        },
        { key: "shim", label: <span data-testid="ts-tab-shim">墊片分級</span>, children: <ShimPanel shim={analysis?.shim} unit={unit} /> },
      ]}
    />
  );
}
