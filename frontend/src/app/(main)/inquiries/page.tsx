"use client";

import { DownloadOutlined, PlusOutlined, SettingOutlined } from "@ant-design/icons";
import { App, Button, Card, Form, Input, InputNumber, Modal, Select, Space, Statistic, Table, Tabs, Tag } from "antd";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import InquiryForm from "@/components/inquiries/InquiryForm";
import { api, authUrl, INQUIRY_STATUS, INQUIRY_VERDICT, type InquiryRow, type InquiryStats } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

function SettingsModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [users, setUsers] = useState<{ id: number; name: string }[]>([]);
  useEffect(() => {
    if (!open) return;
    api<{ margin_tight: number; remind_days: number; assignee_ids: number[] }>("/api/inquiries/settings").then((s) => form.setFieldsValue(s));
    api<{ id: number; display_name: string; role: string; is_active: boolean }[]>("/api/users")
      .then((u) => setUsers(u.filter((x) => x.is_active && x.role !== "viewer").map((x) => ({ id: x.id, name: x.display_name }))))
      .catch(() => undefined);
  }, [open, form]);
  async function save() {
    try {
      await api("/api/inquiries/settings", { method: "PUT", json: await form.validateFields() });
      message.success("已儲存");
      onClose();
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  return (
    <Modal open={open} title="詢價設定" onCancel={onClose} onOk={save} okText="儲存">
      <Form form={form} layout="vertical">
        <Form.Item name="margin_tight" label="勉強門檻（餘裕低於此 % 標示勉強）">
          <InputNumber min={0} max={50} addonAfter="%" />
        </Form.Item>
        <Form.Item name="remind_days" label="回覆期限前幾天提醒">
          <InputNumber min={0} max={30} addonAfter="天" />
        </Form.Item>
        <Form.Item name="assignee_ids" label="評估工程師名單（空白＝所有工程師）">
          <Select mode="multiple" optionFilterProp="label" options={users.map((u) => ({ value: u.id, label: u.name }))} />
        </Form.Item>
      </Form>
    </Modal>
  );
}

export default function InquiriesPage() {
  const user = useCurrentUser();
  const eng = canEdit(user);
  const router = useRouter();
  const sp = useSearchParams();
  const [tab, setTab] = useState(sp.get("tab") || (eng ? "todo" : "mine"));
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("all");
  const [rows, setRows] = useState<InquiryRow[]>([]);
  const [stats, setStats] = useState<InquiryStats | null>(null);
  const [creating, setCreating] = useState(false);
  const [settings, setSettings] = useState(false);

  const load = useCallback(() => {
    const p = new URLSearchParams({ tab: tab === "all" ? "" : tab, q, status });
    api<InquiryRow[]>(`/api/inquiries?${p}`).then(setRows);
    api<InquiryStats>("/api/inquiries/stats").then(setStats);
  }, [tab, q, status]);
  useEffect(load, [load]);

  return (
    <Card
      title="客戶詢價"
      extra={
        <Space>
          <Button icon={<DownloadOutlined />} href={authUrl("/api/inquiries/export.xlsx")}>
            匯出
          </Button>
          {user.role === "admin" && (
            <Button icon={<SettingOutlined />} onClick={() => setSettings(true)} data-testid="iq-settings">
              設定
            </Button>
          )}
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreating(true)} data-testid="iq-new">
            新增詢價
          </Button>
        </Space>
      }
    >
      {stats && (
        <Space size={40} style={{ marginBottom: 12 }} data-testid="iq-stats">
          <Statistic title="評估中" value={stats.by_status.evaluating} />
          <Statistic title="回覆逾期" value={stats.overdue} valueStyle={stats.overdue ? { color: "#cf1322" } : undefined} />
          <Statistic title="已回覆" value={stats.by_status.replied} />
          <Statistic title="接單" value={stats.by_status.won} />
          <Statistic title="接單率" value={stats.win_rate ?? "—"} suffix={stats.win_rate !== null ? "%" : undefined} />
          <Statistic title="平均回覆天數" value={stats.avg_reply_days ?? "—"} />
        </Space>
      )}
      <Tabs
        activeKey={tab}
        onChange={setTab}
        items={[
          ...(eng ? [{ key: "todo", label: "待我評估" }] : []),
          { key: "mine", label: eng ? "我的" : "我的詢價" },
          ...(eng ? [{ key: "all", label: "全部" }] : []),
        ]}
        tabBarExtraContent={
          <Space>
            <Select
              value={status}
              onChange={setStatus}
              style={{ width: 110 }}
              options={[{ value: "all", label: "全部狀態" }, ...Object.entries(INQUIRY_STATUS).map(([value, s]) => ({ value, label: s.label }))]}
            />
            <Input.Search placeholder="編號、客戶、主旨" allowClear onSearch={setQ} style={{ width: 220 }} />
          </Space>
        }
      />
      <Table<InquiryRow>
        className="pdm-sticky"
        rowKey="id"
        size="small"
        dataSource={rows}
        data-testid="iq-list"
        pagination={rows.length > 20 ? { pageSize: 20 } : false}
        onRow={(r) => ({ onClick: () => router.push(`/inquiries/${r.id}`), style: { cursor: "pointer" } })}
        columns={[
          { title: "編號", dataIndex: "number", width: 130, render: (v, r) => <a data-testid={`iq-row-${r.id}`}>{v}</a> },
          { title: "客戶", dataIndex: "customer", width: 160 },
          { title: "主旨", dataIndex: "title" },
          { title: "產品", dataIndex: "product_label", width: 90 },
          { title: "需求", dataIndex: "item_count", width: 60 },
          { title: "評估工程師", width: 100, render: (_, r) => r.assignee?.name ?? "—" },
          {
            title: "回覆期限",
            width: 140,
            render: (_, r) =>
              r.reply_due ? (
                <span style={r.days_left !== null && r.days_left < 0 ? { color: "#cf1322" } : undefined}>
                  {r.reply_due}
                  {r.days_left !== null && r.days_left < 0 ? `（逾期 ${-r.days_left} 天）` : ""}
                </span>
              ) : (
                "—"
              ),
          },
          { title: "結論", width: 110, render: (_, r) => (r.verdict ? <Tag color={INQUIRY_VERDICT[r.verdict].color}>{INQUIRY_VERDICT[r.verdict].label}</Tag> : "—") },
          { title: "狀態", width: 90, render: (_, r) => <Tag color={INQUIRY_STATUS[r.status].color}>{r.status_label}</Tag> },
          { title: "專案", width: 100, render: (_, r) => r.project?.code ?? "" },
        ]}
      />
      <InquiryForm
        open={creating}
        onClose={() => setCreating(false)}
        onSaved={(i) => {
          setCreating(false);
          router.push(`/inquiries/${i.id}`);
        }}
      />
      <SettingsModal open={settings} onClose={() => setSettings(false)} />
    </Card>
  );
}
