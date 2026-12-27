"use client";

import { DownloadOutlined, ExclamationCircleOutlined } from "@ant-design/icons";
import {
  Alert,
  Button,
  Card,
  Col,
  DatePicker,
  Empty,
  InputNumber,
  Progress,
  Row,
  Segmented,
  Select,
  Space,
  Spin,
  Statistic,
  Table,
  Tag,
  Typography,
} from "antd";
import dayjs, { type Dayjs } from "dayjs";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { GroupedBarChart, StackedBar, StackedLegend } from "@/components/BarChart";
import FieldReportStatsCard from "@/components/FieldReportStatsCard";
import WorkloadTable from "@/components/WorkloadTable";
import {
  api,
  DELIVERABLE_STATUS,
  DOC_STATES,
  DOC_TYPES,
  type DocState,
  type DocType,
  ECR_STATUS,
  type ECRStatus,
  PRIORITIES,
  type Project,
  type ProjectProgress,
  type ReportSummary,
  type Workload,
  REVIEW_STATUS,
} from "@/lib/api";
import { projectFilterOptions } from "@/lib/projects";

const STATE_ORDER: DocState[] = ["in_work", "in_review", "released", "obsolete"];
const STATE_PARTS = STATE_ORDER.map((s) => ({ key: s, label: DOC_STATES[s].label, muted: s === "obsolete" }));
const PRIORITY_ORDER = ["urgent", "high", "normal", "low"] as const;
const ECR_ORDER: ECRStatus[] = ["draft", "in_review", "returned", "approved", "rejected", "closed"];
const TREND = [
  { key: "documents", label: "新增文件" },
  { key: "releases", label: "發行版次" },
  { key: "reviews", label: "送審單" },
  { key: "ecns", label: "ECN 開立" },
] as const;

function defaultRange(): [Dayjs, Dayjs] {
  const end = dayjs();
  return [end.startOf("month").subtract(5, "month"), end];
}

/** P73：清單只列前幾筆時的說明（完整內容在匯出的 Excel） */
function capNote(total: number, shown: number) {
  return total > shown ? `，只列前 ${shown} 筆，完整內容請匯出 Excel` : "";
}

function days(v: number | null | undefined) {
  return v == null ? "—" : `${v} 天`;
}

function ProgressTable({ rows }: { rows: ProjectProgress[] }) {
  return (
    <Table<ProjectProgress>
      rowKey="project_id"
      size="small"
      pagination={false}
      dataSource={rows}
      locale={{ emptyText: "沒有專案" }}
      expandable={{
        rowExpandable: (r) => r.total > 0,
        expandedRowRender: (r) => (
          <Space direction="vertical" style={{ width: "100%" }}>
            <Table
              size="small"
              pagination={false}
              rowKey="type"
              dataSource={Object.entries(r.types).map(([type, s]) => ({ type, ...s }))}
              columns={[
                { title: "類型", dataIndex: "type", render: (t: DocType) => DOC_TYPES[t] ?? t },
                ...STATE_ORDER.map((s) => ({ title: DOC_STATES[s].label, dataIndex: s, width: 80, align: "right" as const })),
              ]}
            />
            <Typography.Text strong>
              未發行文件（{r.states.in_work + r.states.in_review}
              {capNote(r.states.in_work + r.states.in_review, r.unreleased.length)}）
            </Typography.Text>
            <Table
              size="small"
              rowKey="id"
              pagination={{ pageSize: 10, hideOnSinglePage: true }}
              dataSource={r.unreleased}
              columns={[
                { title: "編號", dataIndex: "number", render: (v, d) => <Link href={`/documents/${d.id}`}>{v}</Link> },
                { title: "名稱", dataIndex: "title" },
                { title: "類型", dataIndex: "doc_type", render: (t: DocType) => DOC_TYPES[t] },
                { title: "版次", dataIndex: "revision", width: 70 },
                {
                  title: "狀態",
                  dataIndex: "state",
                  width: 90,
                  render: (s: DocState) => <Tag color={DOC_STATES[s].color}>{DOC_STATES[s].label}</Tag>,
                },
                { title: "最後更新", dataIndex: "updated_at", width: 120, render: (v: string) => dayjs(v).format("YYYY-MM-DD") },
              ]}
            />
          </Space>
        ),
      }}
      columns={[
        { title: "專案", render: (_, r) => (r.code ? `${r.code} ${r.name}` : r.name) },
        { title: "文件數", dataIndex: "total", width: 80, align: "right" },
        {
          title: "狀態分布",
          width: 240,
          render: (_, r) => <StackedBar parts={STATE_PARTS.map((p) => ({ ...p, value: r.states[p.key] }))} />,
        },
        ...STATE_ORDER.map((s) => ({
          title: DOC_STATES[s].label,
          width: 72,
          align: "right" as const,
          render: (_: unknown, r: ProjectProgress) => r.states[s],
        })),
        {
          title: "發行比例",
          width: 150,
          render: (_, r) =>
            r.release_ratio == null ? "—" : <Progress percent={Math.round(r.release_ratio * 100)} size="small" />,
        },
        {
          title: "交付完成",
          width: 150,
          render: (_, r) =>
            r.deliverables && r.deliverables.total ? (
              <Link href={`/projects/${r.project_id}?tab=deliverables`}>
                <Progress
                  percent={Math.round((r.deliverables.ratio ?? 0) * 100)}
                  size="small"
                  format={() => `${r.deliverables!.done}/${r.deliverables!.total}`}
                />
              </Link>
            ) : (
              "—"
            ),
        },
        {
          title: "交付逾期",
          width: 90,
          align: "right",
          render: (_, r) => (r.deliverables?.overdue ? <Tag color="red">逾期 {r.deliverables.overdue}</Tag> : "—"),
        },
      ]}
    />
  );
}

export default function ReportsPage() {
  const [range, setRange] = useState<[Dayjs, Dayjs]>(defaultRange);
  const [project, setProject] = useState<number | "all">("all");
  const [stuckDays, setStuckDays] = useState(3);
  const [projects, setProjects] = useState<Project[]>([]);
  const [data, setData] = useState<ReportSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [trendView, setTrendView] = useState<"chart" | "table">("chart");
  const [workload, setWorkload] = useState<Workload | null>(null);

  const query = useMemo(() => {
    const sp = new URLSearchParams({
      start: range[0].format("YYYY-MM-DD"),
      end: range[1].format("YYYY-MM-DD"),
      stuck_days: String(stuckDays),
    });
    if (project !== "all") sp.set("project_id", String(project));
    return sp.toString();
  }, [range, project, stuckDays]);

  useEffect(() => {
    api<Project[]>("/api/projects").then(setProjects).catch(() => {});
  }, []);

  useEffect(() => {
    setLoading(true);
    setError(null);
    api<ReportSummary>(`/api/reports/summary?${query}`)
      .then(setData)
      .catch((e) => setError(String(e?.message ?? e)))
      .finally(() => setLoading(false));
  }, [query]);

  useEffect(() => {
    api<Workload>(`/api/reports/workload${project === "all" ? "" : `?project_id=${project}`}`)
      .then(setWorkload)
      .catch(() => setWorkload(null));
  }, [project]);

  const rv = data?.reviews;
  const ch = data?.changes;
  const total = (key: string, shown: unknown[]) => data?.list_totals?.[key] ?? shown.length;

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card
        title="管理報表"
        extra={
          <Button icon={<DownloadOutlined />} href={`/api/reports/export.xlsx?${query}`}>
            匯出 Excel
          </Button>
        }
      >
        <Space wrap size={16}>
          <Space>
            期間
            <DatePicker.RangePicker
              value={range}
              allowClear={false}
              onChange={(v) => v?.[0] && v?.[1] && setRange([v[0], v[1]])}
            />
          </Space>
          <Space>
            專案
            <Select
              style={{ width: 220 }}
              value={project}
              onChange={setProject}
              showSearch
              optionFilterProp="label"
              options={[
                { value: "all", label: "全部專案" },
                ...projectFilterOptions(projects),
                { value: 0, label: "未指定專案" },
              ]}
            />
          </Space>
          <Space>
            卡關門檻
            <InputNumber min={0} max={365} value={stuckDays} onChange={(v) => setStuckDays(v ?? 0)} addonAfter="天" style={{ width: 110 }} />
          </Space>
          {data && (
            <Typography.Text type="secondary">
              日期依 {data.timezone} 時區計算；專案進度與卡關清單看目前狀態，不受期間影響。
            </Typography.Text>
          )}
        </Space>
      </Card>

      {!!data?.hidden?.length && (
        <Alert type="info" showIcon data-testid="report-hidden" message={`你的職務看不到：${data.hidden.join("、")}，相關統計以 0 或空白顯示`} />
      )}
      {error && <Alert type="error" message={`報表載入失敗：${error}`} />}
      {!data ? (
        <Spin />
      ) : (
        <Spin spinning={loading}>
          <Space direction="vertical" size={16} style={{ width: "100%" }}>
            <Card title="專案文件進度" extra={<StackedLegend parts={STATE_PARTS} />}>
              <ProgressTable rows={data.projects} />
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                發行比例 = 已發行 ÷（文件數 − 作廢）。展開一列可看各類型與未發行清單。
              </Typography.Text>
            </Card>

            {data.deliverables && (
              <Card title="交付與逾期">
                <Row gutter={[16, 16]}>
                  <Col xs={12} md={4}>
                    <Statistic title="期間到期" value={data.deliverables.due} suffix="項" />
                  </Col>
                  <Col xs={12} md={4}>
                    <Statistic
                      title="準時完成率"
                      value={data.deliverables.on_time_rate == null ? "—" : Math.round(data.deliverables.on_time_rate * 100)}
                      suffix={data.deliverables.on_time_rate == null ? "" : "%"}
                    />
                  </Col>
                  <Col xs={8} md={4}>
                    <Statistic title="準時完成" value={data.deliverables.on_time} />
                  </Col>
                  <Col xs={8} md={4}>
                    <Statistic title="逾期完成" value={data.deliverables.late} />
                  </Col>
                  <Col xs={8} md={4}>
                    <Statistic title="到期未完成" value={data.deliverables.open} />
                  </Col>
                </Row>
                <Typography.Text strong style={{ display: "block", marginTop: 16 }}>
                  目前逾期（{total("deliverables.overdue", data.deliverables.overdue)} 項，不受期間影響{capNote(total("deliverables.overdue", data.deliverables.overdue), data.deliverables.overdue.length)}）
                </Typography.Text>
                <Table
                  size="small"
                  rowKey="id"
                  data-testid="report-overdue"
                  pagination={{ pageSize: 10, hideOnSinglePage: true }}
                  dataSource={data.deliverables.overdue}
                  locale={{ emptyText: "沒有逾期的交付項目" }}
                  columns={[
                    {
                      title: "專案",
                      width: 160,
                      render: (_, r) => <Link href={`/projects/${r.project.id}?tab=deliverables`}>{r.project.code}</Link>,
                    },
                    { title: "編號", dataIndex: "doc_number", width: 140, render: (v: string) => v || "—" },
                    { title: "名稱", dataIndex: "title" },
                    { title: "負責人", dataIndex: "owner", width: 100, render: (v: string) => v || "—" },
                    { title: "預定日", dataIndex: "due_date", width: 110 },
                    {
                      title: "狀態",
                      dataIndex: "status",
                      width: 90,
                      render: (v: keyof typeof DELIVERABLE_STATUS) => <Tag color={DELIVERABLE_STATUS[v].color}>{DELIVERABLE_STATUS[v].label}</Tag>,
                    },
                    {
                      title: "逾期",
                      dataIndex: "overdue_days",
                      width: 100,
                      align: "right",
                      render: (v: number) => (
                        <Tag color="red" icon={<ExclamationCircleOutlined />}>
                          {v} 天
                        </Tag>
                      ),
                    },
                  ]}
                />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  準時完成率 = 期間內（到今天為止）到期的項目中，在預定日當天或之前完成的比例；不含「不需交付」。
                </Typography.Text>
              </Card>
            )}

            {workload && (
              <Card
                title="負責人工作量（未來 12 週）"
                extra={<Typography.Text type="secondary">{project === "all" ? "所有專案" : "依上方專案篩選"}，不受期間影響</Typography.Text>}
                data-testid="workload-card"
              >
                <WorkloadTable data={workload} linkProject />
              </Card>
            )}

            {rv && (
              <Card title="審核耗時與卡關">
                <Row gutter={[16, 16]}>
                  <Col xs={12} md={4}>
                    <Statistic title="期間送審" value={rv.total} suffix="件" />
                  </Col>
                  <Col xs={12} md={4}>
                    <Statistic
                      title="通過率"
                      value={rv.approval_rate == null ? "—" : Math.round(rv.approval_rate * 100)}
                      suffix={rv.approval_rate == null ? "" : "%"}
                    />
                  </Col>
                  <Col xs={8} md={4}>
                    <Statistic title="平均耗時" value={days(rv.duration.avg_days)} />
                  </Col>
                  <Col xs={8} md={4}>
                    <Statistic title="中位數" value={days(rv.duration.median_days)} />
                  </Col>
                  <Col xs={8} md={4}>
                    <Statistic title="最長" value={days(rv.duration.max_days)} />
                  </Col>
                  <Col xs={24} md={4}>
                    <Space wrap size={4} style={{ marginTop: 8 }}>
                      {(Object.keys(rv.status) as (keyof typeof rv.status)[]).map((k) => (
                        <Tag key={k} color={REVIEW_STATUS[k].color}>
                          {REVIEW_STATUS[k].label} {rv.status[k]}
                        </Tag>
                      ))}
                    </Space>
                  </Col>
                </Row>
                <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
                  <Col xs={24} lg={10}>
                    <Typography.Text strong>各關耗時（已完成的關卡）</Typography.Text>
                    <Table
                      size="small"
                      rowKey="step"
                      pagination={false}
                      dataSource={rv.steps}
                      locale={{ emptyText: "期間內沒有完成的關卡" }}
                      columns={[
                        { title: "關卡", dataIndex: "step" },
                        { title: "次數", dataIndex: "count", width: 60, align: "right" },
                        { title: "平均", dataIndex: "avg_days", width: 80, align: "right", render: days },
                        { title: "最長", dataIndex: "max_days", width: 80, align: "right", render: days },
                      ]}
                    />
                  </Col>
                  <Col xs={24} lg={14}>
                    <Typography.Text strong>
                      目前卡關（等待 ≥ {rv.stuck_days} 天，{total("reviews.stuck", rv.stuck)} 件{capNote(total("reviews.stuck", rv.stuck), rv.stuck.length)}）
                    </Typography.Text>
                    <Table
                      size="small"
                      rowKey="id"
                      pagination={{ pageSize: 10, hideOnSinglePage: true }}
                      dataSource={rv.stuck}
                      locale={{ emptyText: "沒有卡關的審核單" }}
                      columns={[
                        { title: "單號", dataIndex: "number", width: 120, render: (v, r) => <Link href={`/reviews/${r.id}`}>{v}</Link> },
                        { title: "標題", dataIndex: "title" },
                        { title: "關卡", dataIndex: "step", width: 100 },
                        { title: "待簽群組", dataIndex: "groups", render: (g: string[]) => g.join("、") || "—" },
                        {
                          title: "已等待",
                          dataIndex: "waiting_days",
                          width: 90,
                          align: "right",
                          render: (v: number) => <Tag color="orange">{v} 天</Tag>,
                        },
                      ]}
                    />
                  </Col>
                </Row>
              </Card>
            )}

            {ch && (
              <Card title="ECR／ECN 統計">
                <Row gutter={[16, 16]}>
                  <Col xs={24} lg={12}>
                    <Typography.Text strong>期間 ECR：{ch.ecr_total} 件（狀態 × 優先度）</Typography.Text>
                    <Table
                      size="small"
                      rowKey="status"
                      pagination={false}
                      dataSource={ECR_ORDER.map((s) => ({ status: s, ...ch.ecr_matrix[s] }))}
                      columns={[
                        {
                          title: "狀態",
                          dataIndex: "status",
                          render: (s: ECRStatus) => <Tag color={ECR_STATUS[s].color}>{ECR_STATUS[s].label}</Tag>,
                        },
                        ...PRIORITY_ORDER.map((p) => ({
                          title: PRIORITIES[p].label,
                          dataIndex: p,
                          width: 70,
                          align: "right" as const,
                          render: (v: number) => (v ? v : <Typography.Text type="secondary">0</Typography.Text>),
                        })),
                      ]}
                    />
                  </Col>
                  <Col xs={24} lg={12}>
                    <Row gutter={16}>
                      <Col span={8}>
                        <Statistic title="期間 ECN 開立" value={ch.ecn_opened} />
                      </Col>
                      <Col span={8}>
                        <Statistic title="期間 ECN 結案" value={ch.ecn_closed} />
                      </Col>
                      <Col span={8}>
                        <Statistic title="平均結案" value={days(ch.ecn_avg_close_days)} />
                      </Col>
                    </Row>
                    <Typography.Text strong style={{ display: "block", marginTop: 16 }}>
                      未結 ECN（{total("changes.open_ecns", ch.open_ecns)}{capNote(total("changes.open_ecns", ch.open_ecns), ch.open_ecns.length)}）
                    </Typography.Text>
                    <Table
                      size="small"
                      rowKey="id"
                      pagination={{ pageSize: 5, hideOnSinglePage: true }}
                      dataSource={ch.open_ecns}
                      locale={{ emptyText: "沒有未結 ECN" }}
                      columns={[
                        { title: "單號", dataIndex: "number", width: 120, render: (v, n) => <Link href={`/changes/ecn/${n.id}`}>{v}</Link> },
                        { title: "標題", dataIndex: "title" },
                        { title: "已發行／文件", width: 110, render: (_, n) => `${n.released} / ${n.documents}` },
                        { title: "開立", dataIndex: "age_days", width: 80, align: "right", render: (v: number) => `${v} 天` },
                      ]}
                    />
                  </Col>
                </Row>
                <Typography.Text strong style={{ display: "block", marginTop: 16 }}>
                  未結 ECR（{total("changes.open_ecrs", ch.open_ecrs)}{capNote(total("changes.open_ecrs", ch.open_ecrs), ch.open_ecrs.length)}）
                </Typography.Text>
                <Table
                  size="small"
                  rowKey="id"
                  pagination={{ pageSize: 10, hideOnSinglePage: true }}
                  dataSource={ch.open_ecrs}
                  locale={{ emptyText: "沒有未結 ECR" }}
                  columns={[
                    { title: "單號", dataIndex: "number", width: 120, render: (v, e) => <Link href={`/changes/ecr/${e.id}`}>{v}</Link> },
                    { title: "標題", dataIndex: "title" },
                    {
                      title: "優先度",
                      dataIndex: "priority",
                      width: 80,
                      render: (p: string) => <Tag color={PRIORITIES[p]?.color}>{PRIORITIES[p]?.label ?? p}</Tag>,
                    },
                    {
                      title: "狀態",
                      dataIndex: "status",
                      width: 100,
                      render: (s: ECRStatus) => <Tag color={ECR_STATUS[s].color}>{ECR_STATUS[s].label}</Tag>,
                    },
                    { title: "提出人", dataIndex: "raised_by", width: 100 },
                    { title: "已開立", dataIndex: "age_days", width: 80, align: "right", render: (v: number) => `${v} 天` },
                  ]}
                />
              </Card>
            )}

            {data.field_reports && <FieldReportStatsCard fr={data.field_reports} openTotal={data.list_totals?.["field_reports.open"]} />}

            <Card
              title="每月趨勢"
              extra={
                <Segmented
                  size="small"
                  value={trendView}
                  onChange={(v) => setTrendView(v as "chart" | "table")}
                  options={[
                    { value: "chart", label: "圖表" },
                    { value: "table", label: "表格" },
                  ]}
                />
              }
            >
              {data.trend.months.length === 0 ? (
                <Empty />
              ) : trendView === "chart" ? (
                <GroupedBarChart
                  categories={data.trend.months}
                  series={TREND.map((t) => ({ key: t.key, label: t.label, values: data.trend.series[t.key] }))}
                />
              ) : (
                <Table
                  size="small"
                  rowKey="month"
                  pagination={false}
                  dataSource={data.trend.months.map((m, i) => ({
                    month: m,
                    ...Object.fromEntries(TREND.map((t) => [t.key, data.trend.series[t.key][i]])),
                  }))}
                  columns={[
                    { title: "月份", dataIndex: "month" },
                    ...TREND.map((t) => ({ title: t.label, dataIndex: t.key, align: "right" as const })),
                  ]}
                />
              )}
            </Card>
          </Space>
        </Spin>
      )}
    </Space>
  );
}
