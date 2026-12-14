"use client";

import { DownloadOutlined } from "@ant-design/icons";
import { App, Button, Card, Col, Row, Space, Spin, Statistic, Table, Tag, Tooltip, Typography } from "antd";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { EstimateStatusTag } from "@/components/CostParts";
import { api, authUrl, fmtMoney, type CostCompare, type CostCompareRow } from "@/lib/api";

const UP = "#f47230"; // 成本增加
const DOWN = "#257de0"; // 成本減少
const CHANGE: Record<string, { label: string; color: string }> = {
  added: { label: "新增", color: "green" },
  removed: { label: "刪除", color: "red" },
  quantity: { label: "數量", color: "blue" },
  price: { label: "單價", color: "orange" },
  revision: { label: "版次", color: "purple" },
};

const signed = (v: number) => `${v > 0 ? "+" : v < 0 ? "−" : ""}${fmtMoney(Math.abs(v))}`;

/** 各類別差額：以 0 為中線的分歧長條，增加往右（橘）、減少往左（藍），數值直接標在條尾。 */
function DeltaBars({ rows }: { rows: CostCompare["categories"] }) {
  const shown = rows.filter((r) => r.a || r.b);
  const max = Math.max(...shown.map((r) => Math.abs(r.delta)), 1);
  return (
    <div data-testid="compare-delta-bars">
      {shown.map((r) => {
        const w = (Math.abs(r.delta) / max) * 50;
        return (
          <Tooltip key={r.category} title={`${r.label}：${fmtMoney(r.a)} → ${fmtMoney(r.b)}（${signed(r.delta)}）`}>
            <div style={{ display: "grid", gridTemplateColumns: "130px 1fr 110px", alignItems: "center", gap: 10, height: 26, cursor: "default" }}>
              <Typography.Text style={{ fontSize: 13, whiteSpace: "nowrap" }}>{r.label}</Typography.Text>
              <div style={{ position: "relative", height: 10 }}>
                <div style={{ position: "absolute", left: "50%", top: -6, bottom: -6, width: 1, background: "#d9d9d9" }} />
                {r.delta !== 0 && (
                  <div
                    style={{
                      position: "absolute",
                      top: 0,
                      height: 10,
                      width: `${Math.max(w, 0.6)}%`,
                      left: r.delta > 0 ? "50%" : `${50 - w}%`,
                      background: r.delta > 0 ? UP : DOWN,
                      borderRadius: r.delta > 0 ? "0 4px 4px 0" : "4px 0 0 4px",
                    }}
                  />
                )}
              </div>
              <Typography.Text style={{ fontSize: 13, textAlign: "right", fontVariantNumeric: "tabular-nums" }} type={r.delta === 0 ? "secondary" : undefined}>
                {r.delta === 0 ? "不變" : signed(r.delta)}
              </Typography.Text>
            </div>
          </Tooltip>
        );
      })}
      <Space size={16} style={{ marginTop: 8, fontSize: 12 }}>
        <span>
          <span style={{ display: "inline-block", width: 10, height: 10, background: DOWN, borderRadius: 2, marginRight: 4 }} />
          成本減少
        </span>
        <span>
          <span style={{ display: "inline-block", width: 10, height: 10, background: UP, borderRadius: 2, marginRight: 4 }} />
          成本增加
        </span>
      </Space>
    </div>
  );
}

function ComparePage() {
  const { message } = App.useApp();
  const sp = useSearchParams();
  const a = sp.get("a");
  const b = sp.get("b");
  const [data, setData] = useState<CostCompare | null>(null);
  useEffect(() => {
    if (!a || !b) return;
    api<CostCompare>(`/api/cost-estimates/compare?a=${a}&b=${b}`)
      .then(setData)
      .catch((e) => message.error(e.message));
  }, [a, b, message]);
  if (!a || !b) return <Typography.Text>請從估算單清單勾選兩張比較。</Typography.Text>;
  if (!data) return <Spin />;
  const stat = (label: string, key: "total_cost" | "price" | "profit") => (
    <Col span={8}>
      <Card size="small">
        <Statistic title={label} value={data.b.summary[key]} precision={0} suffix="元" />
        <Typography.Text type="secondary">
          {data.a.number}：{fmtMoney(data.a.summary[key])}・差 <b>{signed(data.delta[key])}</b>
        </Typography.Text>
      </Card>
    </Col>
  );
  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card
        title={
          <Space>
            估算單比較
            <Link href={`/estimates/${data.a.id}`}>{data.a.number}</Link>
            <EstimateStatusTag status={data.a.status} />→
            <Link href={`/estimates/${data.b.id}`}>{data.b.number}</Link>
            <EstimateStatusTag status={data.b.status} />
          </Space>
        }
        extra={
          <Button icon={<DownloadOutlined />} href={authUrl(`/api/cost-estimates/compare.xlsx?a=${a}&b=${b}`)}>
            匯出
          </Button>
        }
      >
        <Row gutter={16}>
          {stat("每台總成本", "total_cost")}
          {stat("建議售價", "price")}
          {stat("每台利潤", "profit")}
        </Row>
      </Card>
      <Card size="small" title={`各類別差額（${data.b.number} − ${data.a.number}，每台）`}>
        <DeltaBars rows={data.categories} />
      </Card>
      <Card size="small" title={`明細差異（${data.rows.length} 項，依差額大小排序）`}>
        <Table<CostCompareRow>
          size="small"
          rowKey={(r) => r.number}
          dataSource={data.rows}
          pagination={{ pageSize: 50, hideOnSinglePage: true }}
          data-testid="compare-rows"
          locale={{ emptyText: "兩張估算單的明細相同" }}
          columns={[
            { title: "圖號／料號", dataIndex: "number", width: 200 },
            { title: "名稱", dataIndex: "name" },
            {
              title: "差異",
              dataIndex: "change",
              width: 140,
              render: (c: string) => (
                <Space size={2}>
                  {c.split("+").map((k) => (
                    <Tag key={k} color={CHANGE[k]?.color}>
                      {CHANGE[k]?.label ?? k}
                    </Tag>
                  ))}
                </Space>
              ),
            },
            { title: "版次", width: 80, render: (_, r) => (r.revision_a === r.revision_b ? r.revision_b || "—" : `${r.revision_a || "—"} → ${r.revision_b || "—"}`) },
            { title: "數量", width: 90, align: "right", render: (_, r) => (r.quantity_a === r.quantity_b ? r.quantity_b : `${r.quantity_a} → ${r.quantity_b}`) },
            {
              title: "單價",
              width: 150,
              align: "right",
              render: (_, r) => (r.unit_a === r.unit_b ? fmtMoney(r.unit_b) : `${fmtMoney(r.unit_a)} → ${fmtMoney(r.unit_b)}`),
            },
            { title: "小計", width: 170, align: "right", render: (_, r) => `${fmtMoney(r.cost_a)} → ${fmtMoney(r.cost_b)}` },
            {
              title: "差額",
              dataIndex: "delta",
              width: 110,
              align: "right",
              render: (v: number) => <b style={{ color: v > 0 ? "#c4501b" : v < 0 ? "#1b64be" : undefined }}>{signed(v)}</b>,
            },
          ]}
        />
      </Card>
    </Space>
  );
}

export default function Page() {
  return (
    <Suspense>
      <ComparePage />
    </Suspense>
  );
}
