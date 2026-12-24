"use client";

import { DownloadOutlined, PlusOutlined, UploadOutlined } from "@ant-design/icons";
import { App, Button, Card, Checkbox, Input, Select, Space, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import MachineFormModal from "@/components/MachineFormModal";
import MachineImportModal from "@/components/MachineImportModal";
import { api, MACHINE_STATUS_COLOR, type Machine, type MachineList, type ModelOptions } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

function MachinesInner() {
  const { message } = App.useApp();
  const router = useRouter();
  const sp = useSearchParams();
  const user = useCurrentUser();
  const [data, setData] = useState<MachineList | null>(null);
  const [loading, setLoading] = useState(false);
  const [q, setQ] = useState(sp.get("q") ?? "");
  const [status, setStatus] = useState<string | undefined>(sp.get("status") ?? undefined);
  const [model, setModel] = useState<number | undefined>(sp.get("model") ? Number(sp.get("model")) : undefined);
  const [customer, setCustomer] = useState<string | undefined>(sp.get("customer") ?? undefined);
  const [attention, setAttention] = useState(sp.get("attention") === "1");
  const [option, setOption] = useState<number | undefined>(sp.get("option") ? Number(sp.get("option")) : undefined);
  const [modelOpts, setModelOpts] = useState<ModelOptions | null>(null);
  const [creating, setCreating] = useState(false);
  const [importing, setImporting] = useState(false);

  const params = useCallback(() => {
    const p = new URLSearchParams();
    if (q.trim()) p.set("q", q.trim());
    if (status) p.set("status", status);
    if (model) p.set("model_document_id", String(model));
    if (customer) p.set("customer", customer);
    if (attention) p.set("attention", "true");
    if (model && option) p.set("option_value_id", String(option));
    return p;
  }, [q, status, model, customer, attention, option]);

  useEffect(() => {
    setModelOpts(null);
    if (!model) return;
    api<ModelOptions>(`/api/documents/${model}/options`)
      .then(setModelOpts)
      .catch(() => setModelOpts(null));
  }, [model]);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setData(await api<MachineList>(`/api/machines?${params()}`));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [params, message]);

  useEffect(() => {
    load();
  }, [load]);

  const editable = canEdit(user);
  return (
    <Card
      title="出貨機台"
      extra={
        <Space>
          <Button icon={<DownloadOutlined />} href={`/api/machines/export.xlsx?${params()}`}>
            匯出 Excel
          </Button>
          {editable && (
            <>
              <Button icon={<UploadOutlined />} onClick={() => setImporting(true)} data-testid="machine-import">
                匯入 Excel
              </Button>
              <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreating(true)} data-testid="machine-new">
                新增機台
              </Button>
            </>
          )}
        </Space>
      }
    >
      <Typography.Paragraph type="secondary">
        每台機台出貨時凍結當時各圖面的發行版（實際組態）。ECN 執行後可以查哪些機台還是舊版、哪些要回收改裝；現場回報填了機台序號會對應到這裡。
      </Typography.Paragraph>
      <Space wrap style={{ marginBottom: 12 }}>
        <Input.Search
          placeholder="序號、客戶、訂單"
          allowClear
          value={q}
          onChange={(e) => setQ(e.target.value)}
          onSearch={load}
          style={{ width: 220 }}
          data-testid="machine-search"
        />
        <Select
          allowClear
          placeholder="狀態"
          value={status}
          onChange={setStatus}
          style={{ width: 130 }}
          options={data?.options.statuses ?? []}
        />
        <Select
          allowClear
          showSearch
          optionFilterProp="label"
          placeholder="機種"
          value={model}
          onChange={(v) => {
            setModel(v);
            setOption(undefined);
          }}
          style={{ width: 240 }}
          options={(data?.options.models ?? []).map((m) => ({ value: m.id, label: `${m.full_number} ${m.title}` }))}
        />
        {!!modelOpts?.groups.length && (
          <Select
            allowClear
            placeholder="選配"
            value={option}
            onChange={setOption}
            style={{ width: 200 }}
            data-testid="machine-option-filter"
            options={modelOpts.groups.map((g) => ({
              label: g.name,
              options: g.values.map((v) => ({ value: v.id, label: `${g.name}：${v.name}` })),
            }))}
          />
        )}
        <Select
          allowClear
          showSearch
          placeholder="客戶"
          value={customer}
          onChange={setCustomer}
          style={{ width: 160 }}
          options={(data?.options.customers ?? []).map((c) => ({ value: c, label: c }))}
        />
        <Checkbox checked={attention} onChange={(e) => setAttention(e.target.checked)} data-testid="machine-attention">
          只看待改裝或不符
        </Checkbox>
      </Space>
      <Table<Machine>
        className="pdm-sticky"
        rowKey="id"
        size="middle"
        loading={loading}
        dataSource={data?.items ?? []}
        pagination={{ pageSize: 50, hideOnSinglePage: true }}
        data-testid="machine-table"
        columns={[
          {
            title: "序號",
            dataIndex: "serial",
            width: 140,
            render: (s: string, m) => <Link href={`/machines/${m.id}`}>{s}</Link>,
          },
          {
            title: "機種",
            render: (_, m) => (
              <>
                <Link href={`/documents/${m.model.id}`}>{m.model.doc_number}</Link> {m.model.title}
                {m.config_revision && <Typography.Text type="secondary">（{m.config_revision} 版）</Typography.Text>}
              </>
            ),
          },
          { title: "客戶", dataIndex: "customer", width: 140 },
          {
            title: "選配",
            width: 180,
            render: (_, m) => m.options_label || <Typography.Text type="secondary">—</Typography.Text>,
          },
          {
            title: "狀態",
            dataIndex: "status",
            width: 100,
            render: (_, m) => <Tag color={MACHINE_STATUS_COLOR[m.status]}>{m.status_label}</Tag>,
          },
          { title: "出貨日", dataIndex: "shipped_on", width: 110, render: (v: string | null) => v ?? "—" },
          {
            title: "組態",
            width: 90,
            render: (_, m) => (m.config_frozen_at ? `${m.line_count} 項` : <Typography.Text type="secondary">未凍結</Typography.Text>),
          },
          {
            title: "落後版次",
            dataIndex: "lag_lines",
            width: 90,
            align: "right",
            render: (v: number) => (v ? <Typography.Text type="warning">{v} 項</Typography.Text> : "—"),
          },
          {
            title: "待改裝／不符",
            width: 120,
            render: (_, m) => (
              <Space size={4}>
                {m.pending_retrofits > 0 && <Tag color="orange">待改裝 {m.pending_retrofits}</Tag>}
                {m.mismatch > 0 && <Tag color="red">不符 {m.mismatch}</Tag>}
                {!m.pending_retrofits && !m.mismatch && "—"}
              </Space>
            ),
          },
        ]}
      />
      <MachineFormModal
        open={creating}
        machine={null}
        onClose={() => setCreating(false)}
        onSaved={(m) => {
          setCreating(false);
          router.push(`/machines/${m.id}`);
        }}
      />
      <MachineImportModal open={importing} onClose={() => setImporting(false)} onDone={load} />
    </Card>
  );
}

export default function MachinesPage() {
  return (
    <Suspense>
      <MachinesInner />
    </Suspense>
  );
}
