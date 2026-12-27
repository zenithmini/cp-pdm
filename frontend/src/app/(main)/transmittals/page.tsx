"use client";

import { DownloadOutlined, EditOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Form, Input, Modal, Select, Space, Table, Tabs, Tag, Tooltip, Typography } from "antd";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import TransmittalFlags from "@/components/TransmittalFlags";
import TransmittalHeaderForm, { headerBody, type HeaderValues, RecipientModal } from "@/components/TransmittalHeaderForm";
import {
  api,
  type Project,
  type Recipient,
  REPLY_CODES,
  TRANSMITTAL_PURPOSE,
  TRANSMITTAL_STATUS,
  type Transmittal,
  type TransmittalBrief,
  type TransmittalList,
  type TransmittalStatus,
} from "@/lib/api";
import { projectFilterOptions } from "@/lib/projects";
import { HEADER_H } from "@/lib/brand";
import { canEdit, useCurrentUser } from "@/lib/session";

function List() {
  const user = useCurrentUser();
  const editable = canEdit(user);
  const router = useRouter();
  const search = useSearchParams();
  const { message } = App.useApp();
  const [data, setData] = useState<TransmittalList | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [recipients, setRecipients] = useState<Recipient[]>([]);
  const [filters, setFilters] = useState<Record<string, string>>({ project_id: search.get("project") ?? "", flag: search.get("flag") ?? "" });
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(search.get("new") === "1");
  const [saving, setSaving] = useState(false);
  const [form] = Form.useForm<HeaderValues>();

  const query = useMemo(() => {
    const sp = new URLSearchParams();
    for (const [k, v] of Object.entries(filters)) if (v) sp.set(k, v);
    if (q) sp.set("q", q);
    return sp;
  }, [filters, q]);

  const load = useCallback(() => {
    setLoading(true);
    const sp = new URLSearchParams(query);
    sp.set("page", String(page));
    api<TransmittalList>(`/api/transmittals?${sp}`)
      .then(setData)
      .catch((e) => message.error(e.message))
      .finally(() => setLoading(false));
  }, [query, page, message]);
  useEffect(load, [load]);
  useEffect(() => {
    api<Project[]>("/api/projects").then(setProjects).catch(() => {});
    api<Recipient[]>("/api/recipients?include_inactive=true").then(setRecipients).catch(() => {});
  }, []);
  useEffect(() => {
    if (creating) {
      form.resetFields();
      const p = search.get("project");
      if (p) form.setFieldValue("project_id", Number(p));
    }
  }, [creating, form, search]);

  async function create() {
    const v = await form.validateFields();
    setSaving(true);
    try {
      const t = await api<Transmittal>("/api/transmittals", { method: "POST", json: headerBody(v) });
      router.push(`/transmittals/${t.id}`);
    } catch (e) {
      message.error((e as Error).message);
      setSaving(false);
    }
  }

  const setF = (k: string) => (v: string | number | undefined) => {
    setPage(1);
    setFilters((f) => ({ ...f, [k]: v == null ? "" : String(v) }));
  };

  return (
    <Card
      title="發圖單"
      extra={
        <Space>
          <Button icon={<DownloadOutlined />} href={`/api/transmittals/export.xlsx?${query}`}>
            匯出發圖登記表
          </Button>
          {editable && (
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreating(true)}>
              新增發圖單
            </Button>
          )}
        </Space>
      }
    >
      <Space wrap style={{ marginBottom: 12 }}>
        <Input.Search placeholder="單號、主旨、收件單位" allowClear style={{ width: 220 }} onSearch={(v) => (setPage(1), setQ(v))} />
        <Select
          style={{ width: 200 }}
          placeholder="專案"
          allowClear
          showSearch
          optionFilterProp="label"
          value={filters.project_id || undefined}
          onChange={setF("project_id")}
          options={[...projectFilterOptions(projects, String), { value: "0", label: "未指定專案" }]}
        />
        <Select
          style={{ width: 180 }}
          placeholder="收件單位"
          allowClear
          showSearch
          optionFilterProp="label"
          onChange={setF("recipient_id")}
          options={recipients.map((r) => ({ value: String(r.id), label: r.name }))}
        />
        <Select
          style={{ width: 120 }}
          placeholder="用途"
          allowClear
          onChange={setF("purpose")}
          options={Object.entries(TRANSMITTAL_PURPOSE).map(([value, label]) => ({ value, label }))}
        />
        <Select
          style={{ width: 110 }}
          placeholder="狀態"
          allowClear
          onChange={setF("status")}
          options={(Object.keys(TRANSMITTAL_STATUS) as TransmittalStatus[]).map((k) => ({ value: k, label: TRANSMITTAL_STATUS[k].label }))}
        />
        <Select
          style={{ width: 130 }}
          placeholder="提醒"
          allowClear
          value={filters.flag || undefined}
          onChange={setF("flag")}
          options={[
            { value: "pending", label: "待回覆" },
            { value: "overdue", label: "回覆逾期" },
            { value: "superseded", label: "已有新版" },
          ]}
        />
      </Space>
      <Table<TransmittalBrief>
        sticky={{ offsetHeader: HEADER_H }}
        rowKey="id"
        size="small"
        loading={loading}
        dataSource={data?.items ?? []}
        scroll={{ x: 1100 }}
        locale={{ emptyText: "沒有發圖單" }}
        pagination={{ current: page, pageSize: 50, total: data?.total ?? 0, onChange: setPage, hideOnSinglePage: true }}
        onRow={(t) => ({ onClick: () => router.push(`/transmittals/${t.id}`), style: { cursor: "pointer" } })}
        columns={[
          { title: "單號", dataIndex: "number", width: 110, render: (v, t) => <Link href={`/transmittals/${t.id}`}>{v}</Link> },
          { title: "發出日", dataIndex: "issued_on", width: 105, render: (v: string | null) => v ?? "—" },
          { title: "收件單位", dataIndex: "recipient_name", width: 170, render: (v: string) => v || "—" },
          { title: "主旨", dataIndex: "subject", ellipsis: true, render: (v: string) => v || "—" },
          { title: "專案", width: 110, render: (_, t) => t.project?.code ?? "—" },
          { title: "用途", dataIndex: "purpose", width: 95, render: (v: keyof typeof TRANSMITTAL_PURPOSE) => TRANSMITTAL_PURPOSE[v] },
          { title: "文件", dataIndex: "item_count", width: 60, align: "right" },
          {
            title: "狀態",
            width: 230,
            render: (_, t) => (
              <Space size={4} wrap>
                <Tag color={TRANSMITTAL_STATUS[t.status].color}>{TRANSMITTAL_STATUS[t.status].label}</Tag>
                {t.reply_code && <Tag color={REPLY_CODES[t.reply_code].color}>{REPLY_CODES[t.reply_code].label}</Tag>}
                <TransmittalFlags t={t} />
                {t.status === "issued" && t.acknowledged_at && <Tag color="cyan">已簽收</Tag>}
                {t.status === "issued" && !t.acknowledged_at && t.portal_link && !t.portal_opened_at && <Tag>廠商未開啟</Tag>}
                {t.reply_source === "portal" && t.reply_code && <Tag color="blue">線上回覆</Tag>}
              </Space>
            ),
          },
          {
            title: "期望回覆",
            dataIndex: "reply_due",
            width: 105,
            render: (v: string | null, t) => (t.needs_reply && v ? v : <Typography.Text type="secondary">{v ?? "—"}</Typography.Text>),
          },
        ]}
      />
      <Modal title="新增發圖單" open={creating} onOk={create} okText="建立草稿" confirmLoading={saving} onCancel={() => setCreating(false)} width={720}>
        <TransmittalHeaderForm form={form} />
      </Modal>
    </Card>
  );
}

function Recipients() {
  const user = useCurrentUser();
  const editable = canEdit(user);
  const [rows, setRows] = useState<Recipient[]>([]);
  const [editing, setEditing] = useState<Recipient | "new" | null>(null);
  const load = useCallback(() => {
    api<Recipient[]>("/api/recipients?include_inactive=true").then(setRows).catch(() => {});
  }, []);
  useEffect(load, [load]);
  return (
    <Card
      title="收件單位"
      extra={
        editable && (
          <Button icon={<PlusOutlined />} onClick={() => setEditing("new")}>
            新增收件單位
          </Button>
        )
      }
    >
      <Table<Recipient>
        rowKey="id"
        size="small"
        dataSource={rows}
        pagination={false}
        locale={{ emptyText: "還沒有收件單位" }}
        columns={[
          { title: "名稱", dataIndex: "name" },
          { title: "聯絡人", dataIndex: "contact", width: 120 },
          { title: "電話", dataIndex: "phone", width: 140 },
          { title: "Email", dataIndex: "email", width: 220 },
          { title: "備註", dataIndex: "note", ellipsis: true },
          { title: "狀態", dataIndex: "is_active", width: 80, render: (v: boolean) => (v ? "使用中" : <Tag>停用</Tag>) },
          ...(editable
            ? [
                {
                  title: "",
                  width: 48,
                  render: (_: unknown, r: Recipient) => (
                    <Tooltip title="編輯">
                      <Button type="text" size="small" icon={<EditOutlined />} aria-label="編輯" onClick={() => setEditing(r)} />
                    </Tooltip>
                  ),
                },
              ]
            : []),
        ]}
      />
      <RecipientModal
        open={!!editing}
        editing={editing === "new" ? null : editing}
        onClose={() => setEditing(null)}
        onSaved={() => {
          setEditing(null);
          load();
        }}
      />
    </Card>
  );
}

function Page() {
  const search = useSearchParams();
  const router = useRouter();
  const tab = search.get("tab") ?? "list";
  return (
    <Tabs
      activeKey={tab}
      onChange={(k) => router.replace(`/transmittals?tab=${k}`)}
      items={[
        { key: "list", label: "發圖單", children: <List /> },
        { key: "recipients", label: "收件單位", children: <Recipients /> },
      ]}
    />
  );
}

export default function TransmittalsPage() {
  return (
    <Suspense>
      <Page />
    </Suspense>
  );
}
