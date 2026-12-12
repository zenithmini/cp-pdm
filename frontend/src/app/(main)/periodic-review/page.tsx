"use client";

import { SettingOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Checkbox, Form, InputNumber, Modal, Select, Space, Switch, Table, Tabs, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import PeriodicReviewTag from "@/components/PeriodicReviewTag";
import { api, DOC_TYPES, PERIODIC_REVIEW_TYPES, type PeriodicReviewDoc, type PeriodicReviewSettings } from "@/lib/api";
import { useCurrentUser } from "@/lib/session";

const TABS = [
  { key: "attention", label: "需處理" },
  { key: "overdue", label: "逾期" },
  { key: "due_soon", label: "即將到期" },
  { key: "revising", label: "改版中" },
  { key: "all", label: "全部" },
];

function SettingsModal({ open, onClose, onSaved }: { open: boolean; onClose: () => void; onSaved: () => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm<PeriodicReviewSettings>();
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (open)
      api<PeriodicReviewSettings>("/api/periodic-review/settings")
        .then((c) => form.setFieldsValue(c))
        .catch((e) => message.error(e.message));
  }, [open, form, message]);

  async function save() {
    const v = await form.validateFields();
    setSaving(true);
    try {
      await api("/api/periodic-review/settings", { method: "PUT", json: v });
      message.success("已儲存，並重新計算所有文件的到期日");
      onSaved();
      onClose();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal forceRender open={open} title="定期複審設定" okText="儲存" okButtonProps={{ loading: saving }} onOk={save} onCancel={onClose}>
      <Form form={form} layout="vertical">
        <Form.Item name="enabled" label="啟用定期複審" valuePropName="checked">
          <Switch aria-label="啟用定期複審" />
        </Form.Item>
        <Typography.Paragraph type="secondary">各類別的複審週期，從最新發行日或上次確認日起算；0 表示這類文件不需複審。個別文件可以另外設定。</Typography.Paragraph>
        <Space wrap>
          {PERIODIC_REVIEW_TYPES.map((t) => (
            <Form.Item key={t} name={["months", t]} label={DOC_TYPES[t]} rules={[{ required: true, message: "請填週期" }]}>
              <InputNumber min={0} max={120} addonAfter="個月" aria-label={`${DOC_TYPES[t]}週期`} style={{ width: 150 }} />
            </Form.Item>
          ))}
        </Space>
        <Form.Item name="remind_days" label="提前提醒" extra="到期前幾天通知負責人；逾期後每週再提醒，管理員每週收到彙總" rules={[{ required: true }]}>
          <InputNumber min={0} max={365} addonAfter="天" style={{ width: 150 }} />
        </Form.Item>
      </Form>
    </Modal>
  );
}

function List() {
  const user = useCurrentUser();
  const router = useRouter();
  const search = useSearchParams();
  const { message } = App.useApp();
  const [status, setStatus] = useState(search.get("status") ?? "attention");
  const [docType, setDocType] = useState<string | undefined>(undefined);
  const [mine, setMine] = useState(search.get("mine") === "1");
  const [page, setPage] = useState(1);
  const [data, setData] = useState<{ total: number; items: PeriodicReviewDoc[]; enabled: boolean } | null>(null);
  const [loading, setLoading] = useState(false);
  const [settings, setSettings] = useState(false);

  const load = useCallback(() => {
    const sp = new URLSearchParams({ page: String(page), status });
    if (docType) sp.set("doc_type", docType);
    if (mine) sp.set("mine", "true");
    setLoading(true);
    api<{ total: number; items: PeriodicReviewDoc[]; enabled: boolean }>(`/api/periodic-review?${sp}`)
      .then(setData)
      .catch((e) => message.error(e.message))
      .finally(() => setLoading(false));
  }, [status, docType, mine, page, message]);
  useEffect(load, [load]);

  return (
    <Card
      title="定期複審"
      extra={
        <Space wrap>
          <Select
            allowClear
            placeholder="全部類別"
            style={{ width: 140 }}
            value={docType}
            onChange={(v) => (setDocType(v), setPage(1))}
            options={PERIODIC_REVIEW_TYPES.map((t) => ({ value: t, label: DOC_TYPES[t] }))}
          />
          <Checkbox checked={mine} onChange={(e) => (setMine(e.target.checked), setPage(1))}>
            只看我負責的
          </Checkbox>
          {user.role === "admin" && (
            <Button icon={<SettingOutlined />} onClick={() => setSettings(true)}>
              設定
            </Button>
          )}
        </Space>
      }
    >
      <Typography.Paragraph type="secondary">
        設計規範、表單範本、外購件型錄發行後依週期複審。負責人在文件頁按「確認仍有效」或「需改版」；逾期只標示與提醒，照常可以下載。
      </Typography.Paragraph>
      {data && !data.enabled && <Alert type="info" showIcon style={{ marginBottom: 12 }} message="定期複審目前未啟用" />}
      <Tabs activeKey={status} onChange={(k) => (setStatus(k), setPage(1))} items={TABS} />
      <Table<PeriodicReviewDoc>
        rowKey="id"
        size="middle"
        loading={loading}
        dataSource={data?.items ?? []}
        onRow={(d) => ({ onClick: () => router.push(`/documents/${d.id}`), style: { cursor: "pointer" } })}
        pagination={{ current: page, pageSize: 50, total: data?.total ?? 0, onChange: setPage, showSizeChanger: false }}
        columns={[
          {
            title: "編號",
            dataIndex: "doc_number",
            width: 160,
            render: (v, d) => (
              <Link href={`/documents/${d.id}`} onClick={(e) => e.stopPropagation()}>
                {v || "—"}
              </Link>
            ),
          },
          { title: "名稱", dataIndex: "title" },
          { title: "類別", dataIndex: "doc_type", width: 110, render: (t: keyof typeof DOC_TYPES) => DOC_TYPES[t] },
          { title: "版次", dataIndex: "revision", width: 70 },
          { title: "發行日", dataIndex: "released_at", width: 110, render: (v) => (v ? dayjs(v).format("YYYY-MM-DD") : "—") },
          {
            title: "上次複審",
            width: 110,
            render: (_, d) => (d.periodic_review.last_reviewed_at ? dayjs(d.periodic_review.last_reviewed_at).format("YYYY-MM-DD") : "—"),
          },
          {
            title: "到期日",
            width: 190,
            render: (_, d) => (
              <Space size={4}>
                <span>{d.periodic_review.due ?? "—"}</span>
                <PeriodicReviewTag info={d.periodic_review} />
              </Space>
            ),
          },
          { title: "負責人", width: 110, render: (_, d) => d.periodic_review.owner.display_name },
        ]}
      />
      <SettingsModal open={settings} onClose={() => setSettings(false)} onSaved={load} />
    </Card>
  );
}

export default function PeriodicReviewPage() {
  return (
    <Suspense>
      <List />
    </Suspense>
  );
}
