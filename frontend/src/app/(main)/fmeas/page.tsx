"use client";

import { DownloadOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Checkbox, Col, Input, Row, Select, Space, Statistic, Table, Tabs, Typography } from "antd";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { ApCounts, ApTag, FmeaActionTag, FmeaStatusTag } from "@/components/FmeaTags";
import NewFmeaModal from "@/components/NewFmeaModal";
import { api, FMEA_AP, type Fmea, type FmeaAction, type FmeaStats } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

const AP_FILTERS = [
  { value: "", label: "全部" },
  { value: "open_h", label: "有未結案 H" },
  { value: "H", label: "有 H 項目" },
];

function FmeaList() {
  const user = useCurrentUser();
  const router = useRouter();
  const { message } = App.useApp();
  const [rows, setRows] = useState<Fmea[] | null>(null);
  const [q, setQ] = useState("");
  const [ap, setAp] = useState("");
  const [review, setReview] = useState(false);
  const [mine, setMine] = useState(false);
  const [creating, setCreating] = useState(false);
  const query = useMemo(() => {
    const sp = new URLSearchParams();
    if (q.trim()) sp.set("q", q.trim());
    if (ap) sp.set("ap", ap);
    if (review) sp.set("needs_review", "true");
    if (mine) sp.set("mine", "true");
    return sp.toString();
  }, [q, ap, review, mine]);
  const load = useCallback(() => {
    setRows(null);
    api<{ items: Fmea[] }>(`/api/fmeas?${query}`)
      .then((r) => setRows(r.items))
      .catch((e) => {
        message.error(e.message);
        setRows([]);
      });
  }, [query, message]);
  useEffect(load, [load]);

  return (
    <>
      <Space wrap style={{ marginBottom: 12, width: "100%", justifyContent: "space-between" }}>
        <Space wrap>
          <Input.Search allowClear placeholder="編號、標題、圖號" style={{ width: 220 }} onSearch={setQ} data-testid="fmea-search" />
          <Select style={{ width: 130 }} value={ap} onChange={setAp} options={AP_FILTERS} />
          <Checkbox checked={review} onChange={(e) => setReview(e.target.checked)}>
            需重新檢討
          </Checkbox>
          <Checkbox checked={mine} onChange={(e) => setMine(e.target.checked)}>
            我建立的
          </Checkbox>
        </Space>
        {canEdit(user) && (
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreating(true)} data-testid="fmea-new">
            新增 DFMEA
          </Button>
        )}
      </Space>
      <Table<Fmea>
        rowKey="id"
        size="small"
        loading={rows === null}
        dataSource={rows ?? []}
        pagination={{ pageSize: 30, hideOnSinglePage: true }}
        tableLayout="fixed"
        scroll={{ x: 1080 }}
        data-testid="fmea-list"
        columns={[
          { title: "編號", width: 90, render: (_, f) => <Link href={`/fmeas/${f.id}`}>{f.number}</Link> },
          { title: "標題", ellipsis: true, render: (_, f) => f.title },
          {
            title: "分析對象",
            width: 180,
            ellipsis: true,
            render: (_, f) => (
              <Link href={`/documents/${f.document.id}?tab=fmea`} title={f.document.title}>
                {f.document.full_number} {f.document.title}
              </Link>
            ),
          },
          { title: "列數", width: 55, align: "right", render: (_, f) => f.counts.rows },
          { title: "AP 分布", width: 230, render: (_, f) => <ApCounts f={f} /> },
          { title: "未結案 H", width: 80, align: "right", render: (_, f) => f.counts.open_h || "—" },
          { title: "狀態", width: 170, render: (_, f) => <FmeaStatusTag f={f} /> },
        ]}
      />
      <NewFmeaModal
        open={creating}
        onClose={() => setCreating(false)}
        onCreated={(f) => {
          setCreating(false);
          router.push(`/fmeas/${f.id}`);
        }}
      />
    </>
  );
}

function ActionList() {
  const { message } = App.useApp();
  const [rows, setRows] = useState<FmeaAction[] | null>(null);
  const [owner, setOwner] = useState("me");
  const [status, setStatus] = useState("open");
  const [overdue, setOverdue] = useState(false);
  const query = useMemo(() => {
    const sp = new URLSearchParams({ owner, status });
    if (overdue) sp.set("overdue", "true");
    return sp.toString();
  }, [owner, status, overdue]);
  useEffect(() => {
    setRows(null);
    api<{ items: FmeaAction[] }>(`/api/fmeas/actions?${query}`)
      .then((r) => setRows(r.items))
      .catch((e) => {
        message.error(e.message);
        setRows([]);
      });
  }, [query, message]);

  return (
    <>
      <Space wrap style={{ marginBottom: 12, width: "100%", justifyContent: "space-between" }}>
        <Space wrap>
          <Select
            style={{ width: 120 }}
            value={owner}
            onChange={setOwner}
            options={[
              { value: "me", label: "我負責的" },
              { value: "", label: "所有人" },
            ]}
            data-testid="fmea-actions-owner"
          />
          <Select
            style={{ width: 110 }}
            value={status}
            onChange={setStatus}
            options={[
              { value: "open", label: "進行中" },
              { value: "done", label: "已完成" },
              { value: "cancelled", label: "不採取" },
              { value: "all", label: "全部" },
            ]}
          />
          <Checkbox checked={overdue} onChange={(e) => setOverdue(e.target.checked)}>
            只看逾期
          </Checkbox>
        </Space>
        <Button icon={<DownloadOutlined />} href={`/api/fmeas/actions.xlsx?${query}`}>
          匯出 Excel
        </Button>
      </Space>
      <Table<FmeaAction>
        rowKey="id"
        size="small"
        loading={rows === null}
        dataSource={rows ?? []}
        pagination={{ pageSize: 30, hideOnSinglePage: true }}
        tableLayout="fixed"
        scroll={{ x: 1080 }}
        data-testid="fmea-actions"
        onRow={(r) => ({ style: r.overdue_days ? { background: "#fff1f0" } : undefined })}
        locale={{ emptyText: "沒有對策" }}
        columns={[
          { title: "DFMEA", width: 90, render: (_, r) => <Link href={`/fmeas/${r.fmea.id}`}>{r.fmea.number}</Link> },
          { title: "分析對象", width: 160, ellipsis: true, render: (_, r) => `${r.for_document.full_number} ${r.for_document.title}` },
          { title: "失效模式", width: 150, ellipsis: true, render: (_, r) => r.failure_mode },
          { title: "AP", width: 70, render: (_, r) => <ApTag ap={r.ap} /> },
          { title: "建議對策", ellipsis: true, render: (_, r) => r.action },
          { title: "負責人", width: 90, render: (_, r) => r.owner?.display_name ?? "—" },
          { title: "期限", width: 100, render: (_, r) => r.due_date ?? "—" },
          { title: "狀態", width: 150, render: (_, r) => <FmeaActionTag status={r.action_status} overdue={r.overdue_days} /> },
          { title: "對策後", width: 70, render: (_, r) => (r.new_ap ? <ApTag ap={r.new_ap} /> : "—") },
        ]}
      />
    </>
  );
}

function Bars({ before, after }: { before: FmeaStats["before"]; after: FmeaStats["after"] }) {
  const max = Math.max(1, ...Object.values(before), ...Object.values(after));
  return (
    <Space direction="vertical" style={{ width: "100%" }} data-testid="fmea-stats-bars">
      {(["H", "M", "L"] as const).map((k) => (
        <div key={k} style={{ display: "grid", gridTemplateColumns: "84px 64px 1fr 40px", alignItems: "center", rowGap: 4 }}>
          <span>
            <ApTag ap={k} />
          </span>
          <Typography.Text type="secondary">對策前</Typography.Text>
          <div style={{ height: 10, background: "#f0f0f0", borderRadius: 4 }}>
            <div style={{ width: `${(before[k] / max) * 100}%`, height: 10, background: "#91caff", borderRadius: 4 }} />
          </div>
          <span style={{ textAlign: "right" }}>{before[k]}</span>
          <span />
          <Typography.Text type="secondary">對策後</Typography.Text>
          <div style={{ height: 10, background: "#f0f0f0", borderRadius: 4 }}>
            <div style={{ width: `${(after[k] / max) * 100}%`, height: 10, background: "#1677ff", borderRadius: 4 }} />
          </div>
          <span style={{ textAlign: "right" }}>{after[k]}</span>
        </div>
      ))}
    </Space>
  );
}

function Stats() {
  const [s, setS] = useState<FmeaStats | null>(null);
  useEffect(() => {
    api<FmeaStats>("/api/fmeas/stats").then(setS).catch(() => undefined);
  }, []);
  if (!s) return <Card loading />;
  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Row gutter={16}>
        <Col span={6}>
          <Statistic title="DFMEA" value={s.fmeas} suffix="份" />
        </Col>
        <Col span={6}>
          <Statistic title="對策完成率" value={s.actions.completion_rate} suffix="%" />
        </Col>
        <Col span={6}>
          <Statistic title="進行中對策" value={s.actions.open} />
        </Col>
        <Col span={6}>
          <Statistic title="逾期對策" value={s.actions.overdue} valueStyle={s.actions.overdue ? { color: FMEA_AP.H.color } : undefined} />
        </Col>
      </Row>
      <Row gutter={16}>
        <Col xs={24} lg={12}>
          <Card size="small" title="AP 分布（對策前／後）">
            <Bars before={s.before} after={s.after} />
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card size="small" title="常見失效原因（前 10）">
            <Table
              rowKey="cause"
              size="small"
              pagination={false}
              dataSource={s.causes}
              tableLayout="fixed"
              columns={[
                { title: "失效原因", dataIndex: "cause", ellipsis: true },
                { title: "次數", dataIndex: "count", width: 70, align: "right" },
              ]}
            />
          </Card>
        </Col>
      </Row>
      <Card size="small" title="依專案">
        <Table
          rowKey={(r) => r.project?.id ?? 0}
          size="small"
          pagination={false}
          dataSource={s.projects}
          tableLayout="fixed"
          columns={[
            { title: "專案", render: (_, r) => (r.project ? `${r.project.code} ${r.project.name}` : "未指定專案") },
            { title: "DFMEA", dataIndex: "fmeas", width: 90, align: "right" },
            { title: "失效模式", dataIndex: "rows", width: 100, align: "right" },
            { title: "AP 高", dataIndex: "H", width: 90, align: "right" },
            { title: "未結案 H", dataIndex: "open_h", width: 100, align: "right" },
            { title: "進行中對策", dataIndex: "actions_open", width: 110, align: "right" },
          ]}
        />
      </Card>
    </Space>
  );
}

export default function FmeasPage() {
  return (
    <Card title="DFMEA 設計失效分析">
      <Typography.Paragraph type="secondary">
        逐項列出組立或零件的失效模式、影響、原因與現行管制，以嚴重度 S、發生度 O、偵測度 D 評分，依 AIAG-VDA 對照表算出行動優先度 AP。AP＝H 的項目要有對策並追蹤到完成；文件改版發行後提醒重新檢討。
      </Typography.Paragraph>
      <Tabs
        items={[
          { key: "list", label: "分析清單", children: <FmeaList /> },
          { key: "actions", label: "對策待辦", children: <ActionList /> },
          { key: "stats", label: "統計", children: <Stats /> },
        ]}
      />
    </Card>
  );
}
