"use client";

import { DownloadOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Checkbox, Form, Input, Modal, Select, Space, Table, Tabs, Tag, Typography } from "antd";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import SubmittalFields, { submittalBody, type SubmittalFormValues } from "@/components/SubmittalFields";
import { RecipientModal } from "@/components/TransmittalHeaderForm";
import {
  api,
  type Project,
  type Recipient,
  type Submittal,
  type SubmittalBrief,
  SUBMITTAL_CODES,
  SUBMITTAL_STATUS,
  type SubmittalList,
  type SubmittalStatus,
  type User,
} from "@/lib/api";
import { projectFilterOptions } from "@/lib/projects";
import { canEdit, useCurrentUser } from "@/lib/session";

function dueCell(s: SubmittalBrief) {
  if (s.status === "reviewing" && s.review_due)
    return <Typography.Text type={s.overdue === "review" ? "danger" : undefined}>審查 {s.review_due}</Typography.Text>;
  if ((s.status === "waiting" || s.status === "revise") && s.due_date)
    return <Typography.Text type={s.overdue === "vendor" ? "danger" : undefined}>應送 {s.due_date}</Typography.Text>;
  return <Typography.Text type="secondary">—</Typography.Text>;
}

function SubmittalListPage() {
  const user = useCurrentUser();
  const editable = canEdit(user);
  const router = useRouter();
  const search = useSearchParams();
  const { message } = App.useApp();
  const [data, setData] = useState<SubmittalList | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [recipients, setRecipients] = useState<Recipient[]>([]);
  const [users, setUsers] = useState<User[]>([]);
  const [status, setStatus] = useState("open");
  const [filters, setFilters] = useState<Record<string, string>>({ mine: search.get("mine") ? "true" : "" });
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(false);
  const [newRcp, setNewRcp] = useState(false);
  const [saving, setSaving] = useState(false);
  const [form] = Form.useForm<SubmittalFormValues>();

  const query = useMemo(() => {
    const sp = new URLSearchParams();
    for (const [k, v] of Object.entries(filters)) if (v) sp.set(k, v);
    if (q) sp.set("q", q);
    return sp;
  }, [filters, q]);

  const load = useCallback(() => {
    setLoading(true);
    const sp = new URLSearchParams(query);
    if (status !== "all") sp.set("status", status);
    sp.set("page", String(page));
    api<SubmittalList>(`/api/submittals?${sp}`)
      .then(setData)
      .catch((e) => message.error(e.message))
      .finally(() => setLoading(false));
  }, [query, status, page, message]);
  useEffect(load, [load]);
  useEffect(() => {
    api<Project[]>("/api/projects").then(setProjects).catch(() => {});
    api<Recipient[]>("/api/recipients").then(setRecipients).catch(() => {});
    api<User[]>("/api/users").then(setUsers).catch(() => {});
  }, []);

  async function create() {
    const v = await form.validateFields();
    setSaving(true);
    try {
      const s = await api<Submittal>("/api/submittals", { method: "POST", json: submittalBody(v) });
      router.push(`/submittals/${s.id}`);
    } catch (e) {
      message.error((e as Error).message);
      setSaving(false);
    }
  }

  const setF = (k: string) => (v: string | number | boolean | undefined) => {
    setPage(1);
    setFilters((f) => ({ ...f, [k]: v == null || v === false ? "" : String(v) }));
  };
  const c = data?.counts;
  const openCount = c ? c.waiting + c.reviewing + c.revise : 0;

  return (
    <Card
      title="廠商送審"
      extra={
        <Space>
          <Button icon={<DownloadOutlined />} href={`/api/submittals/export.xlsx?${query}${status !== "all" ? `&status=${status}` : ""}`}>
            匯出送審登記表
          </Button>
          {editable && (
            <Button
              type="primary"
              icon={<PlusOutlined />}
              onClick={() => {
                form.resetFields();
                setCreating(true);
              }}
            >
              新增送審項目
            </Button>
          )}
        </Space>
      }
    >
      <Tabs
        activeKey={status}
        onChange={(k) => (setPage(1), setStatus(k))}
        items={[
          { key: "open", label: `未結（${openCount}）` },
          ...(["reviewing", "revise", "waiting", "approved", "cancelled"] as SubmittalStatus[]).map((k) => ({
            key: k,
            label: `${SUBMITTAL_STATUS[k].label}（${c?.[k] ?? 0}）`,
          })),
          { key: "all", label: "全部" },
        ]}
      />
      <Space wrap style={{ marginBottom: 12 }}>
        <Input.Search placeholder="單號、標題、廠商、依據" allowClear style={{ width: 220 }} onSearch={(v) => (setPage(1), setQ(v))} />
        <Select
          style={{ width: 200 }}
          placeholder="專案"
          allowClear
          showSearch
          optionFilterProp="label"
          onChange={setF("project_id")}
          options={projectFilterOptions(projects, String)}
        />
        <Select
          style={{ width: 180 }}
          placeholder="廠商"
          allowClear
          showSearch
          optionFilterProp="label"
          onChange={setF("recipient_id")}
          options={recipients.map((r) => ({ value: String(r.id), label: r.name }))}
        />
        <Select
          style={{ width: 140 }}
          placeholder="主審"
          allowClear
          showSearch
          optionFilterProp="label"
          onChange={setF("reviewer_id")}
          options={users.filter((u) => u.role !== "viewer").map((u) => ({ value: String(u.id), label: u.display_name }))}
        />
        <Checkbox checked={!!filters.mine} onChange={(e) => setF("mine")(e.target.checked)}>
          與我有關
        </Checkbox>
        <Checkbox checked={!!filters.overdue} onChange={(e) => setF("overdue")(e.target.checked)}>
          只看逾期
        </Checkbox>
      </Space>
      <Table<SubmittalBrief>
        rowKey="id"
        size="small"
        loading={loading}
        dataSource={data?.items ?? []}
        scroll={{ x: 1000 }}
        locale={{ emptyText: "沒有送審項目" }}
        pagination={{ current: page, pageSize: 50, total: data?.total ?? 0, onChange: setPage, hideOnSinglePage: true }}
        onRow={(s) => ({ onClick: () => router.push(`/submittals/${s.id}`), style: { cursor: "pointer" } })}
        columns={[
          { title: "單號", dataIndex: "number", width: 100, render: (v, s) => <Link href={`/submittals/${s.id}`}>{v}</Link> },
          { title: "標題", dataIndex: "title", ellipsis: true },
          { title: "廠商", dataIndex: "vendor_name", width: 160 },
          { title: "專案", width: 100, render: (_, s) => s.project?.code ?? "—" },
          { title: "主審", width: 90, render: (_, s) => s.reviewer?.name ?? "—" },
          { title: "次數", dataIndex: "round_count", width: 60, align: "right" },
          {
            title: "狀態",
            width: 210,
            render: (_, s) => (
              <Space size={4} wrap>
                <Tag color={SUBMITTAL_STATUS[s.status].color}>{SUBMITTAL_STATUS[s.status].label}</Tag>
                {s.last_code && <Tag color={SUBMITTAL_CODES[s.last_code].color}>{SUBMITTAL_CODES[s.last_code].label}</Tag>}
                {s.overdue === "review" && <Tag color="red">審查逾期</Tag>}
                {s.overdue === "vendor" && <Tag color="orange">廠商逾期</Tag>}
              </Space>
            ),
          },
          { title: "期限", width: 130, render: (_, s) => dueCell(s) },
        ]}
      />
      <Modal title="新增送審項目" open={creating} onOk={create} confirmLoading={saving} onCancel={() => setCreating(false)} width={600} okText="建立">
        <Typography.Paragraph type="secondary">建立後系統會產生廠商專屬連結；收件單位有 Email 且有設定寄信時自動寄出。</Typography.Paragraph>
        <Form form={form} layout="vertical">
          <SubmittalFields projects={projects} recipients={recipients} users={users} onNewRecipient={() => setNewRcp(true)} />
        </Form>
      </Modal>
      <RecipientModal
        open={newRcp}
        onClose={() => setNewRcp(false)}
        onSaved={(r) => {
          setRecipients((xs) => [...xs, r]);
          form.setFieldValue("recipient_id", r.id);
          setNewRcp(false);
        }}
      />
    </Card>
  );
}

export default function Page() {
  return (
    <Suspense>
      <SubmittalListPage />
    </Suspense>
  );
}
