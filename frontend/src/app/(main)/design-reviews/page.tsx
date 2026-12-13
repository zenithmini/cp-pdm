"use client";

import { DownloadOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Checkbox, Input, Select, Space, Table, Tabs, Tag, Typography } from "antd";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { DesignReviewModal } from "@/components/DesignReviewModals";
import DrActionTable from "@/components/DrActionTable";
import { api, DR_CONCLUSION, DR_STAGES, DR_STATUS, type DesignReview, type DrAction, type DrStage, type DrStatus } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

function ReviewsTab() {
  const user = useCurrentUser();
  const router = useRouter();
  const { message } = App.useApp();
  const [rows, setRows] = useState<DesignReview[] | null>(null);
  const [q, setQ] = useState("");
  const [stage, setStage] = useState<DrStage | "">("");
  const [status, setStatus] = useState<DrStatus | "">("");
  const [mine, setMine] = useState(false);
  const [creating, setCreating] = useState(false);

  const query = useMemo(() => {
    const sp = new URLSearchParams();
    if (q.trim()) sp.set("q", q.trim());
    if (stage) sp.set("stage", stage);
    if (status) sp.set("status", status);
    if (mine) sp.set("mine", "true");
    return sp.toString();
  }, [q, stage, status, mine]);

  const load = useCallback(() => {
    setRows(null);
    api<{ items: DesignReview[] }>(`/api/design-reviews?${query}`)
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
          <Input.Search allowClear placeholder="編號、名稱、紀要" style={{ width: 220 }} onSearch={setQ} data-testid="dr-search" />
          <Select<DrStage | "">
            style={{ width: 170 }}
            value={stage}
            onChange={setStage}
            options={[{ value: "", label: "全部階段" }, ...Object.entries(DR_STAGES).map(([value, label]) => ({ value: value as DrStage, label }))]}
          />
          <Select<DrStatus | "">
            style={{ width: 120 }}
            value={status}
            onChange={setStatus}
            options={[{ value: "", label: "全部狀態" }, ...Object.entries(DR_STATUS).map(([value, s]) => ({ value: value as DrStatus, label: s.label }))]}
          />
          <Checkbox checked={mine} onChange={(e) => setMine(e.target.checked)}>
            我參加的
          </Checkbox>
        </Space>
        {canEdit(user) && (
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreating(true)} data-testid="dr-new">
            新增會議
          </Button>
        )}
      </Space>
      <Table<DesignReview>
        rowKey="id"
        size="small"
        loading={rows === null}
        dataSource={rows ?? []}
        pagination={{ pageSize: 30, hideOnSinglePage: true }}
        columns={[
          { title: "編號", width: 100, render: (_, r) => <Link href={`/design-reviews/${r.id}`}>{r.number}</Link> },
          { title: "階段", width: 140, render: (_, r) => DR_STAGES[r.stage] },
          { title: "會議名稱", dataIndex: "title" },
          { title: "專案", width: 110, render: (_, r) => r.project?.code ?? "—" },
          { title: "日期", width: 110, render: (_, r) => r.held_on ?? <Typography.Text type="secondary">未定</Typography.Text> },
          { title: "主持人", width: 90, render: (_, r) => r.chair?.display_name ?? "—" },
          {
            title: "結論",
            width: 110,
            render: (_, r) => (r.conclusion ? <Tag color={DR_CONCLUSION[r.conclusion].color}>{DR_CONCLUSION[r.conclusion].label}</Tag> : "—"),
          },
          {
            title: "待辦",
            width: 110,
            align: "center",
            render: (_, r) =>
              r.action_count ? (
                <Space size={4}>
                  <span>
                    {r.open_actions}／{r.action_count}
                  </span>
                  {r.overdue_actions > 0 && <Tag color="red">逾期 {r.overdue_actions}</Tag>}
                </Space>
              ) : (
                <Typography.Text type="secondary">0</Typography.Text>
              ),
          },
          { title: "狀態", width: 90, render: (_, r) => <Tag color={DR_STATUS[r.status].color}>{DR_STATUS[r.status].label}</Tag> },
        ]}
      />
      <DesignReviewModal
        open={creating}
        onClose={() => setCreating(false)}
        onSaved={(r) => {
          setCreating(false);
          router.push(`/design-reviews/${r.id}`);
        }}
      />
    </>
  );
}

const ACTION_FILTERS = [
  { value: "open", label: "未結案" },
  { value: "overdue", label: "已逾期" },
  { value: "closed", label: "已結案" },
  { value: "all", label: "全部" },
];

function ActionsTab() {
  const user = useCurrentUser();
  const { message } = App.useApp();
  const [rows, setRows] = useState<DrAction[] | null>(null);
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("open");
  const [mine, setMine] = useState(true);

  const query = useMemo(() => {
    const sp = new URLSearchParams({ status });
    if (q.trim()) sp.set("q", q.trim());
    if (mine) sp.set("mine", "true");
    return sp.toString();
  }, [q, status, mine]);

  const load = useCallback(() => {
    setRows(null);
    api<{ items: DrAction[] }>(`/api/dr-actions?${query}`)
      .then((r) => setRows(r.items))
      .catch((e) => {
        message.error(e.message);
        setRows([]);
      });
  }, [query, message]);
  useEffect(load, [load]);

  const overdue = (rows ?? []).filter((a) => a.overdue_days > 0).length;
  return (
    <>
      <Space wrap style={{ marginBottom: 12, width: "100%", justifyContent: "space-between" }}>
        <Space wrap>
          <Input.Search allowClear placeholder="待辦、說明、會議編號" style={{ width: 220 }} onSearch={setQ} />
          <Select style={{ width: 120 }} value={status} onChange={setStatus} options={ACTION_FILTERS} data-testid="dr-action-filter" />
          <Checkbox checked={mine} onChange={(e) => setMine(e.target.checked)} data-testid="dr-action-mine">
            我負責的
          </Checkbox>
          {overdue > 0 && <Tag color="red">{overdue} 項逾期</Tag>}
        </Space>
        <Button icon={<DownloadOutlined />} href={`/api/dr-actions/export.xlsx?${query}`}>
          匯出 Excel
        </Button>
      </Space>
      <DrActionTable rows={rows ?? []} loading={rows === null} showReview canEditUser={canEdit(user)} onChanged={load} />
    </>
  );
}

function DesignReviewsInner() {
  const params = useSearchParams();
  const router = useRouter();
  const tab = params.get("tab") === "actions" ? "actions" : "reviews";
  return (
    <Card title="設計審查">
      <Typography.Paragraph type="secondary">
        DR0 構想、DR1 基本設計、DR2 細部設計、DR3 試作檢討等審查會議。會中提出的問題記成待辦，指定負責人與期限，結案時要寫處理說明。
      </Typography.Paragraph>
      <Tabs
        activeKey={tab}
        onChange={(k) => router.replace(k === "actions" ? "/design-reviews?tab=actions" : "/design-reviews")}
        destroyOnHidden
        items={[
          { key: "reviews", label: "會議", children: <ReviewsTab /> },
          { key: "actions", label: "待辦", children: <ActionsTab /> },
        ]}
      />
    </Card>
  );
}

export default function DesignReviewsPage() {
  return (
    <Suspense>
      <DesignReviewsInner />
    </Suspense>
  );
}
