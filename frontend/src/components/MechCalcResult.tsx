"use client";

import { CheckCircleFilled, CloseCircleFilled } from "@ant-design/icons";
import { Alert, Space, Table, Typography } from "antd";
import { SERIES_COLORS } from "@/components/BarChart";
import CamCurveChart from "@/components/CamCurveChart";
import CurveCharts from "@/components/CurveCharts";
import FitZoneChart from "@/components/FitZoneChart";
import Iso230Chart from "@/components/Iso230Chart";
import MotionChart from "@/components/MotionChart";
import StiffnessBars from "@/components/StiffnessBars";
import type { MechCheck, MechOutput, MechResult } from "@/lib/api";

const OK_COLOR = "#2f9e44";
const NG_COLOR = "#d6336c";

export const fmtNum = (v: number | null | undefined, minDigits = 0) => {
  if (v === null || v === undefined) return "—";
  const a = Math.abs(v);
  const digits = Math.max(minDigits, a >= 1000 ? 0 : a >= 100 ? 1 : a >= 1 ? 2 : 4);
  return v.toLocaleString("zh-TW", { maximumFractionDigits: digits });
};

export function OkTag({ ok, testid }: { ok: boolean; testid?: string }) {
  return (
    <Space size={4} data-testid={testid} style={{ color: ok ? OK_COLOR : NG_COLOR, fontWeight: 500 }}>
      {ok ? <CheckCircleFilled /> : <CloseCircleFilled />}
      {ok ? "合格" : "不合格"}
    </Space>
  );
}

/** 數值與限值的對照長條：長條是數值，直線是限值，標籤直接寫數字。 */
function LimitBar({ c }: { c: MechCheck }) {
  const max = Math.max(Math.abs(c.value), Math.abs(c.limit), 1e-9) * 1.25;
  const w = Math.max(0, Math.min(1, Math.abs(c.value) / max)) * 100;
  const lim = Math.min(1, Math.abs(c.limit) / max) * 100;
  return (
    <div style={{ position: "relative", height: 14, background: "#f1f3f5", borderRadius: 4, minWidth: 120 }}>
      <div style={{ position: "absolute", left: 0, top: 3, height: 8, width: `${w}%`, background: SERIES_COLORS[0], borderRadius: "0 4px 4px 0" }} />
      <div
        title={`限值 ${c.criterion === ">=" ? "≥" : "≤"} ${fmtNum(c.limit)}`}
        style={{ position: "absolute", left: `calc(${lim}% - 1px)`, top: 0, height: 14, width: 2, background: "#495057" }}
      />
    </div>
  );
}

export function CheckTable({ checks }: { checks: MechCheck[] }) {
  return (
    <Table<MechCheck>
      rowKey="name"
      size="small"
      pagination={false}
      dataSource={checks}
      data-testid="mech-checks"
      locale={{ emptyText: "沒有判定項目" }}
      columns={[
        {
          title: "判定項目",
          dataIndex: "name",
          render: (v, c) => (
            <Space direction="vertical" size={0}>
              <span>{v}</span>
              {c.note && (
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  {c.note}
                </Typography.Text>
              )}
            </Space>
          ),
        },
        { title: "數值", width: 110, align: "right", render: (_, c) => `${fmtNum(c.value)} ${c.unit}` },
        { title: "限值", width: 110, align: "right", render: (_, c) => `${c.criterion === ">=" ? "≥" : "≤"} ${fmtNum(c.limit)} ${c.unit}` },
        { title: "對照", width: 160, render: (_, c) => <LimitBar c={c} /> },
        { title: "結果", width: 90, render: (_, c) => <OkTag ok={c.ok} /> },
      ]}
    />
  );
}

export function OutputTable({ outputs }: { outputs: MechOutput[] }) {
  return (
    <Table<MechOutput>
      rowKey="key"
      size="small"
      pagination={false}
      dataSource={outputs}
      data-testid="mech-outputs"
      columns={[
        { title: "中間值", dataIndex: "label", width: 180 },
        {
          title: "數值",
          width: 130,
          align: "right",
          render: (_, o) => (o.value === null ? "" : <Typography.Text strong>{`${fmtNum(o.value, o.unit === "mm" && /_(max|min)$/.test(o.key) ? 3 : 0)} ${o.unit}`}</Typography.Text>),
        },
        { title: "公式／說明", dataIndex: "formula", render: (v) => <Typography.Text type="secondary">{v}</Typography.Text> },
      ]}
    />
  );
}

/** 計算結果：判定總結、判定項目、中間值與公式、注意事項。 */
export default function MechCalcResult({ result, error }: { result: MechResult | null; error?: string }) {
  if (error) return <Alert type="warning" showIcon message={error} data-testid="mech-error" />;
  if (!result) return null;
  const ng = result.checks.filter((c) => !c.ok);
  return (
    <Space direction="vertical" style={{ width: "100%" }} size={12}>
      <Alert
        data-testid="mech-verdict"
        type={!result.checks.length ? "info" : result.ok ? "success" : "error"}
        showIcon
        message={
          !result.checks.length
            ? "查表結果（沒有判定條件；需要時可填要求範圍）"
            : result.ok
              ? `全部 ${result.checks.length} 項合格`
              : `${ng.length} 項不合格：${ng.map((c) => c.name).join("、")}`
        }
      />
      {result.notes.map((n) => (
        <Alert key={n} type="info" showIcon message={n} />
      ))}
      {result.extra?.max_work_mass != null && (
        <div data-testid="mech-max-mass" style={{ border: "1px solid rgba(0,0,0,0.08)", borderRadius: 8, padding: "10px 14px" }}>
          <Typography.Text type="secondary">可裝最大工件質量（目前偏心與切削條件、滿足靜安全係數）</Typography.Text>
          <div style={{ fontSize: 28, fontWeight: 600, lineHeight: 1.3 }}>
            {fmtNum(result.extra.max_work_mass)} <span style={{ fontSize: 14, fontWeight: 400 }}>kg</span>
          </div>
        </div>
      )}
      {result.extra?.zones && <FitZoneChart zones={result.extra.zones} />}
      {result.checks.length > 0 && <CheckTable checks={result.checks} />}
      {result.extra?.profile && <MotionChart profile={result.extra.profile} />}
      {result.extra?.cam && <CamCurveChart cam={result.extra.cam} />}
      {result.extra?.bars?.map((b) => <StiffnessBars key={b.title} bars={b} />)}
      {result.extra?.iso230 && <Iso230Chart iso={result.extra.iso230} />}
      {result.extra?.curves && result.extra.curves.length > 0 && <CurveCharts curves={result.extra.curves} />}
      <OutputTable outputs={result.outputs} />
    </Space>
  );
}
