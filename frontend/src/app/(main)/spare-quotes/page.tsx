"use client";

import { PlusOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Input, Modal, Select, Space, Table, Tag, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import LifecycleTag from "@/components/LifecycleTag";
import { money } from "@/components/MachineSpares";
import {
  api,
  SPARE_CATEGORY,
  SPARE_QUOTE_STATUS,
  type MachineList,
  type SpareLine,
  type SparePreview,
  type SpareQuote,
  type SpareQuoteStatus,
} from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

function NewQuote({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { message } = App.useApp();
  const router = useRouter();
  const [ml, setMl] = useState<MachineList | null>(null);
  const [customer, setCustomer] = useState<string | undefined>();
  const [ids, setIds] = useState<number[]>([]);
  const [pv, setPv] = useState<SparePreview | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    const p = new URLSearchParams();
    if (customer) p.set("customer", customer);
    api<MachineList>(`/api/machines?${p}`)
      .then(setMl)
      .catch((e) => message.error((e as Error).message));
  }, [open, customer, message]);

  useEffect(() => {
    setPv(null);
    setErr("");
    if (!ids.length) return;
    const p = new URLSearchParams();
    ids.forEach((i) => p.append("machine_ids", String(i)));
    api<SparePreview>(`/api/spares/preview?${p}`)
      .then(setPv)
      .catch((e) => setErr((e as Error).message));
  }, [ids]);

  async function create() {
    setBusy(true);
    try {
      const q = await api<SpareQuote>("/api/spare-quotes", { method: "POST", json: { machine_ids: ids, customer: customer ?? null } });
      message.success(`已建立報價單 ${q.number}`);
      router.push(`/spare-quotes/${q.id}`);
    } catch (e) {
      message.error((e as Error).message);
      setBusy(false);
    }
  }

  const machines = (ml?.items ?? []).filter((m) => m.config_frozen_at);
  return (
    <Modal
      title="新增備品報價單"
      width={1000}
      open={open}
      onCancel={onClose}
      onOk={create}
      okText="建立報價單"
      okButtonProps={{ disabled: !pv || !pv.lines.length, loading: busy, "data-testid": "sq-create-ok" } as never}
    >
      <Space direction="vertical" style={{ width: "100%" }}>
        <Space wrap>
          <span>客戶</span>
          <Select
            allowClear
            showSearch
            style={{ width: 220 }}
            placeholder="全部客戶"
            value={customer}
            options={(ml?.options.customers ?? []).map((c) => ({ value: c, label: c }))}
            onChange={(v) => {
              setCustomer(v);
              setIds([]);
            }}
            data-testid="sq-customer"
          />
          <Typography.Text type="secondary">只列出已凍結組態的機台；同料號同版次的數量會合併。</Typography.Text>
        </Space>
        <Table
          rowKey="id"
          size="small"
          dataSource={machines}
          pagination={false}
          scroll={{ y: 200 }}
          rowSelection={{
            selectedRowKeys: ids,
            onChange: (k) => setIds(k as number[]),
            getCheckboxProps: (m) => ({ "data-testid": `sq-machine-${m.serial}` }) as never,
          }}
          columns={[
            { title: "機台", dataIndex: "serial", width: 140 },
            { title: "機種", render: (_, m) => `${m.model.doc_number ?? m.model.full_number} ${m.model.title}` },
            { title: "客戶", dataIndex: "customer", width: 160 },
            { title: "狀態", dataIndex: "status_label", width: 90 },
            { title: "出貨日", dataIndex: "shipped_on", width: 110 },
          ]}
        />
        {err && <Alert type="error" showIcon message={err} />}
        {pv && (
          <Table<SpareLine>
            rowKey={(x) => `${x.kind}-${x.id}-${x.revision}`}
            size="small"
            dataSource={pv.lines}
            pagination={false}
            scroll={{ y: 260 }}
            locale={{ emptyText: "這些機台沒有定義備品" }}
            title={() => (
              <span data-testid="sq-preview-total">
                預覽：{pv.lines.length} 項，合計 {money(pv.total)}
              </span>
            )}
            columns={[
              { title: "類別", width: 90, render: (_, x) => <Tag color={SPARE_CATEGORY[x.category]?.color}>{x.category_label}</Tag> },
              {
                title: "圖號／料號",
                width: 180,
                render: (_, x) => (
                  <Space size={4}>
                    {x.number}
                    {x.lifecycle && <LifecycleTag lifecycle={x.lifecycle} suggest={x.suggest} />}
                  </Space>
                ),
              },
              { title: "名稱", dataIndex: "name", ellipsis: true },
              { title: "數量", width: 80, align: "right", render: (_, x) => `${x.quantity} ${x.unit}` },
              { title: "金額", width: 100, align: "right", render: (_, x) => money(x.amount) },
              { title: "機台", width: 180, render: (_, x) => x.machines?.join("、") },
            ]}
          />
        )}
      </Space>
    </Modal>
  );
}

function SpareQuotesInner() {
  const { message } = App.useApp();
  const sp = useSearchParams();
  const user = useCurrentUser();
  const [rows, setRows] = useState<SpareQuote[]>([]);
  const [loading, setLoading] = useState(false);
  const [q, setQ] = useState(sp.get("q") ?? "");
  const [status, setStatus] = useState<string | undefined>(sp.get("status") ?? undefined);
  const [creating, setCreating] = useState(sp.get("new") === "1");

  const load = useCallback(async () => {
    setLoading(true);
    const p = new URLSearchParams();
    if (q.trim()) p.set("q", q.trim());
    if (status) p.set("status", status);
    try {
      setRows(await api<SpareQuote[]>(`/api/spare-quotes?${p}`));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [q, status, message]);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <Card
      title="備品報價"
      extra={
        canEdit(user) && (
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreating(true)} data-testid="sq-new">
            新增報價單
          </Button>
        )
      }
    >
      <Typography.Paragraph type="secondary">
        依出貨機台的實際組態與機種的備品定義產生報價明細；已下單的報價單會送到 ERP。
      </Typography.Paragraph>
      <Space style={{ marginBottom: 12 }} wrap>
        <Input.Search placeholder="單號或客戶" allowClear defaultValue={q} onSearch={setQ} style={{ width: 220 }} />
        <Select
          allowClear
          placeholder="狀態"
          style={{ width: 130 }}
          value={status}
          onChange={setStatus}
          options={(Object.keys(SPARE_QUOTE_STATUS) as SpareQuoteStatus[]).map((k) => ({ value: k, label: SPARE_QUOTE_STATUS[k].label }))}
        />
      </Space>
      <Table<SpareQuote>
        rowKey="id"
        size="small"
        loading={loading}
        dataSource={rows}
        pagination={{ pageSize: 30, hideOnSinglePage: true }}
        locale={{ emptyText: "還沒有備品報價單" }}
        columns={[
          { title: "單號", dataIndex: "number", width: 110, render: (v: string, r) => <Link href={`/spare-quotes/${r.id}`}>{v}</Link> },
          { title: "客戶", dataIndex: "customer", width: 160, render: (v: string) => v || "—" },
          { title: "機台", render: (_, r) => r.machine_serials.join("、") },
          { title: "項數", dataIndex: "line_count", width: 70, align: "right" },
          {
            title: "金額",
            width: 130,
            align: "right",
            render: (_, r) => (
              <>
                {r.currency} {money(r.total)}
              </>
            ),
          },
          { title: "狀態", width: 90, render: (_, r) => <Tag color={SPARE_QUOTE_STATUS[r.status].color}>{r.status_label}</Tag> },
          { title: "有效期限", dataIndex: "valid_until", width: 110, render: (v: string | null) => v ?? "—" },
          { title: "建立", width: 160, render: (_, r) => `${r.created_by?.display_name ?? ""} ${dayjs(r.created_at).format("YYYY-MM-DD")}` },
        ]}
      />
      <NewQuote open={creating} onClose={() => setCreating(false)} />
    </Card>
  );
}

export default function SpareQuotesPage() {
  return (
    <Suspense>
      <SpareQuotesInner />
    </Suspense>
  );
}
