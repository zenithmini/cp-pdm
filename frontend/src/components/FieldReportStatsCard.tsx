"use client";

import { WarningOutlined } from "@ant-design/icons";
import { Alert, Card, Col, Empty, Row, Segmented, Space, Statistic, Table, Tag, Tooltip, Typography } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { GroupedBarChart, SERIES_COLORS, StackedBar, StackedLegend } from "@/components/BarChart";
import { FIELD_REPORT_STATUS, type FieldReportStats, type FieldReportStatus } from "@/lib/api";

const STATUS_ORDER: FieldReportStatus[] = ["open", "acknowledged", "resolved", "converted"];
const OLD_WARN = 0.2;

function pct(x: number | null) {
  return x == null ? "—" : `${Math.round(x * 100)}%`;
}
function days(x: number | null) {
  return x == null ? "—" : `${x} 天`;
}

/** 類別件數：單一色相的橫條（量的大小），數字直接標在條尾。 */
function CategoryBars({ items }: { items: FieldReportStats["categories"] }) {
  const max = Math.max(1, ...items.map((c) => c.count));
  return (
    <div data-testid="fr-categories" style={{ display: "grid", gridTemplateColumns: "auto 1fr auto", gap: "8px 12px", alignItems: "center" }}>
      {items.map((c) => (
        <div key={c.category} style={{ display: "contents" }}>
          <span>{c.label}</span>
          <Tooltip title={`${c.label}：${c.count} 件，轉 ECR ${c.converted} 件，平均結案 ${days(c.avg_resolve_days)}`}>
            <div style={{ height: 12, display: "flex" }}>
              {c.count > 0 && (
                <div style={{ width: `${(c.count / max) * 100}%`, minWidth: 4, background: SERIES_COLORS[0], borderRadius: "0 4px 4px 0" }} />
              )}
            </div>
          </Tooltip>
          <span style={{ textAlign: "right", minWidth: 32 }}>{c.count}</span>
        </div>
      ))}
    </div>
  );
}

/** 管理報表：現場回報統計（P28）。 */
export default function FieldReportStatsCard({ fr, openTotal }: { fr: FieldReportStats; openTotal?: number }) {
  const open = openTotal ?? fr.open.length; // P73：畫面只列前幾筆時，總數另外給
  const [trendView, setTrendView] = useState<"chart" | "table">("chart");
  useEffect(() => {
    if (window.location.hash === "#field-reports") document.getElementById("field-reports")?.scrollIntoView({ block: "start" });
  }, []);
  const statusParts = STATUS_ORDER.map((s) => ({ key: s, label: FIELD_REPORT_STATUS[s].label, value: fr.status[s] }));

  return (
    <Card title="現場回報統計" id="field-reports" data-testid="fr-stats" extra={<Link href="/field-reports?status=all">回報清單</Link>}>
      {fr.total === 0 && fr.open.length === 0 ? (
        <Empty description="期間內沒有現場回報" />
      ) : (
        <Space direction="vertical" size={20} style={{ width: "100%" }}>
          <Row gutter={[16, 16]}>
            <Col xs={12} md={8} xl={4}>
              <Statistic title="期間回報" value={fr.total} suffix="件" />
            </Col>
            <Col xs={12} md={8} xl={4}>
              <Statistic title="目前未結" value={open} suffix="件" />
            </Col>
            <Col xs={12} md={8} xl={4}>
              <Statistic title="轉 ECR 比例" value={pct(fr.converted_ratio)} />
            </Col>
            <Col xs={12} md={8} xl={4}>
              <Statistic
                title="回報舊版比例"
                value={pct(fr.old_version_ratio)}
                valueStyle={fr.old_version_ratio != null && fr.old_version_ratio > OLD_WARN ? { color: "#d46b08" } : undefined}
              />
            </Col>
            <Col xs={12} md={8} xl={4}>
              <Statistic title="首次回應平均" value={days(fr.response.avg_days)} />
            </Col>
            <Col xs={12} md={8} xl={4}>
              <Statistic title="結案平均" value={days(fr.resolve.avg_days)} />
            </Col>
          </Row>
          {fr.old_version_ratio != null && fr.old_version_ratio > OLD_WARN && (
            <Alert
              type="warning"
              showIcon
              icon={<WarningOutlined />}
              message={`現場可能在用舊圖：期間 ${fr.old_version} 件回報（${pct(fr.old_version_ratio)}）掃描的是已被新版取代的圖面`}
              description="建議確認發圖單與現場圖面回收流程，或在新版發行時通知現場。"
            />
          )}
          {fr.slow_response > 0 && (
            <Typography.Text type="secondary">
              有 {fr.slow_response} 件超過 {fr.slow_response_days} 天才回應或至今未回應；首次回應中位數 {days(fr.response.median_days)}，結案中位數{" "}
              {days(fr.resolve.median_days)}、最長 {days(fr.resolve.max_days)}。
            </Typography.Text>
          )}

          <Row gutter={[24, 24]}>
            <Col xs={24} lg={10}>
              <Typography.Text strong>處理狀態</Typography.Text>
              <div style={{ margin: "8px 0" }}>
                <StackedBar parts={statusParts} width={320} />
              </div>
              <StackedLegend parts={statusParts} />
              <Typography.Text strong style={{ display: "block", marginTop: 20, marginBottom: 8 }}>
                問題類別
              </Typography.Text>
              <CategoryBars items={fr.categories} />
            </Col>
            <Col xs={24} lg={14}>
              <Typography.Text strong>問題最多的圖面</Typography.Text>
              <Table
                size="small"
                rowKey="id"
                pagination={false}
                data-testid="fr-top-docs"
                dataSource={fr.documents}
                locale={{ emptyText: "期間內沒有回報" }}
                style={{ marginTop: 8 }}
                columns={[
                  { title: "圖號", dataIndex: "doc_number", width: 150, render: (v, d) => <Link href={`/documents/${d.id}`}>{v || "—"}</Link> },
                  { title: "名稱", dataIndex: "title", ellipsis: true },
                  { title: "件數", dataIndex: "count", width: 60, align: "right" },
                  { title: "未結", dataIndex: "open", width: 60, align: "right" },
                  { title: "轉 ECR", dataIndex: "converted", width: 70, align: "right" },
                  {
                    title: "舊版",
                    dataIndex: "old_version",
                    width: 60,
                    align: "right",
                    render: (v: number) => (v ? <Tag color="orange">{v}</Tag> : 0),
                  },
                ]}
              />
            </Col>
          </Row>

          <Row gutter={[24, 24]}>
            <Col xs={24} lg={12}>
              <Typography.Text strong>回報來源</Typography.Text>
              <Table
                size="small"
                rowKey="source"
                pagination={{ pageSize: 8, hideOnSinglePage: true }}
                dataSource={fr.sources}
                style={{ marginTop: 8 }}
                columns={[
                  { title: "公司", dataIndex: "source" },
                  { title: "件數", dataIndex: "count", width: 70, align: "right" },
                  { title: "轉 ECR", dataIndex: "converted", width: 80, align: "right" },
                ]}
              />
            </Col>
            <Col xs={24} lg={12}>
              <Typography.Text strong>處理人</Typography.Text>
              <Table
                size="small"
                rowKey="user"
                pagination={{ pageSize: 8, hideOnSinglePage: true }}
                dataSource={[...fr.handlers, ...(fr.unassigned ? [{ user: "（未指派）", count: fr.unassigned, open: -1, avg_resolve_days: null }] : [])]}
                style={{ marginTop: 8 }}
                columns={[
                  { title: "處理人", dataIndex: "user" },
                  { title: "件數", dataIndex: "count", width: 70, align: "right" },
                  { title: "未結", dataIndex: "open", width: 70, align: "right", render: (v: number) => (v < 0 ? "—" : v) },
                  { title: "平均結案", dataIndex: "avg_resolve_days", width: 90, align: "right", render: (v: number | null) => days(v) },
                ]}
              />
            </Col>
          </Row>

          <div>
            <Space style={{ justifyContent: "space-between", width: "100%" }}>
              <Typography.Text strong>每月趨勢</Typography.Text>
              <Segmented
                size="small"
                value={trendView}
                onChange={(v) => setTrendView(v as "chart" | "table")}
                options={[
                  { value: "chart", label: "圖表" },
                  { value: "table", label: "表格" },
                ]}
              />
            </Space>
            {trendView === "chart" ? (
              <GroupedBarChart
                categories={fr.trend.months}
                series={[
                  { key: "new", label: "新回報", values: fr.trend.new },
                  { key: "closed", label: "結案（含轉 ECR）", values: fr.trend.closed },
                ]}
              />
            ) : (
              <Table
                size="small"
                rowKey="month"
                pagination={false}
                dataSource={fr.trend.months.map((m, i) => ({ month: m, new: fr.trend.new[i], closed: fr.trend.closed[i] }))}
                columns={[
                  { title: "月份", dataIndex: "month" },
                  { title: "新回報", dataIndex: "new", align: "right" },
                  { title: "結案（含轉 ECR）", dataIndex: "closed", align: "right" },
                ]}
              />
            )}
          </div>

          <div>
            <Typography.Text strong>目前未結（{open}{open > fr.open.length ? `，只列前 ${fr.open.length} 筆，完整內容請匯出 Excel` : ""}）</Typography.Text>
            <Table
              size="small"
              rowKey="id"
              pagination={{ pageSize: 10, hideOnSinglePage: true }}
              dataSource={fr.open}
              locale={{ emptyText: "沒有未結回報" }}
              style={{ marginTop: 8 }}
              columns={[
                { title: "單號", dataIndex: "number", width: 100, render: (v, r) => <Link href={`/field-reports/${r.id}`}>{v}</Link> },
                {
                  title: "圖面",
                  render: (_, r) => (
                    <Space size={4} wrap>
                      <span>
                        {r.doc_number} {r.title}（{r.revision} 版）
                      </span>
                      {r.old_version && <Tag color="orange">舊版</Tag>}
                    </Space>
                  ),
                },
                { title: "類別", dataIndex: "category_label", width: 120 },
                {
                  title: "狀態",
                  dataIndex: "status",
                  width: 90,
                  render: (s: FieldReportStatus) => <Tag color={FIELD_REPORT_STATUS[s].color}>{FIELD_REPORT_STATUS[s].label}</Tag>,
                },
                { title: "處理人", dataIndex: "assignee", width: 90, render: (v: string | null) => v ?? "—" },
                { title: "已開", dataIndex: "age_days", width: 80, align: "right", render: (v: number) => `${v} 天` },
              ]}
            />
          </div>
        </Space>
      )}
    </Card>
  );
}
