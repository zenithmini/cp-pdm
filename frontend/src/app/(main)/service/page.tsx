"use client";

import { Card, Checkbox, Input, Select, Space, Table, Tabs, Tag, Typography } from "antd";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { typeOptions } from "@/components/ServiceOrderView";
import { api, SERVICE_STATUS, WARRANTY_COLOR, type ServiceOrderBrief, type WarrantyRow } from "@/lib/api";

const STATUS = [
  { value: "open", label: "未完成" },
  { value: "", label: "全部" },
  { value: "done", label: "已完成" },
  { value: "cancelled", label: "已作廢" },
];
const WSTATE = [
  { value: "", label: "全部出貨機台" },
  { value: "expiring", label: "即將到期" },
  { value: "active", label: "保固中" },
  { value: "expired", label: "已過期" },
  { value: "none", label: "未起算" },
];

function Orders() {
  const [status, setStatus] = useState("open");
  const [type, setType] = useState<string | undefined>();
  const [warranty, setWarranty] = useState<string | undefined>();
  const [mine, setMine] = useState(false);
  const [overdue, setOverdue] = useState(false);
  const [q, setQ] = useState("");
  const [rows, setRows] = useState<ServiceOrderBrief[] | null>(null);

  useEffect(() => {
    const sp = new URLSearchParams();
    if (status) sp.set("status", status);
    if (type) sp.set("type", type);
    if (warranty) sp.set("warranty", warranty);
    if (mine) sp.set("mine", "true");
    if (overdue) sp.set("overdue", "true");
    if (q) sp.set("q", q);
    setRows(null);
    api<ServiceOrderBrief[]>(`/api/service/orders?${sp}`)
      .then(setRows)
      .catch(() => setRows([]));
  }, [status, type, warranty, mine, overdue, q]);

  return (
    <>
      <Space wrap style={{ marginBottom: 12 }}>
        <Input.Search allowClear placeholder="工單、機台序號、客戶、問題" style={{ width: 260 }} onSearch={setQ} />
        <Select style={{ width: 110 }} value={status} options={STATUS} onChange={setStatus} data-testid="service-filter" />
        <Select style={{ width: 120 }} placeholder="類型" allowClear value={type} options={typeOptions} onChange={setType} />
        <Select
          style={{ width: 110 }}
          placeholder="保固"
          allowClear
          value={warranty}
          onChange={setWarranty}
          options={[
            { value: "in", label: "保固內" },
            { value: "out", label: "保固外" },
          ]}
        />
        <Checkbox checked={mine} onChange={(e) => setMine(e.target.checked)}>
          指派給我
        </Checkbox>
        <Checkbox checked={overdue} onChange={(e) => setOverdue(e.target.checked)}>
          逾期
        </Checkbox>
      </Space>
      <Table<ServiceOrderBrief>
        className="pdm-sticky"
        rowKey="id"
        size="small"
        loading={!rows}
        dataSource={rows ?? []}
        pagination={{ pageSize: 50, hideOnSinglePage: true }}
        columns={[
          { title: "工單", width: 130, render: (_, o) => <Link href={`/service/${o.id}`}>{o.number}</Link> },
          { title: "機台", width: 130, render: (_, o) => <Link href={`/machines/${o.machine.id}`}>{o.machine.serial}</Link> },
          { title: "客戶", width: 140, render: (_, o) => o.machine.customer || "—" },
          { title: "類型", dataIndex: "type_label", width: 80 },
          {
            title: "狀態",
            width: 110,
            render: (_, o) => (
              <>
                <Tag color={SERVICE_STATUS[o.status].color}>{o.status_label}</Tag>
                {o.overdue && <Tag color="red">逾期</Tag>}
              </>
            ),
          },
          { title: "保固", width: 80, render: (_, o) => (o.in_warranty ? "保固內" : <Tag color="orange">保固外</Tag>) },
          { title: "問題", dataIndex: "problem", ellipsis: true },
          { title: "負責人", width: 100, render: (_, o) => o.assignee?.name ?? "—" },
          { title: "預定", dataIndex: "scheduled_on", width: 110 },
          { title: "報價", width: 110, render: (_, o) => (o.quote ? <Link href={`/spare-quotes/${o.quote.id}`}>{o.quote.number}</Link> : "") },
        ]}
      />
    </>
  );
}

function Warranties() {
  const [state, setState] = useState("expiring");
  const [rows, setRows] = useState<WarrantyRow[] | null>(null);
  useEffect(() => {
    setRows(null);
    api<WarrantyRow[]>(`/api/service/warranties${state ? `?state=${state}` : ""}`)
      .then(setRows)
      .catch(() => setRows([]));
  }, [state]);
  return (
    <>
      <Space style={{ marginBottom: 12 }}>
        <Select style={{ width: 150 }} value={state} options={WSTATE} onChange={setState} data-testid="warranty-filter" />
      </Space>
      <Table<WarrantyRow>
        className="pdm-sticky"
        rowKey={(r) => r.machine.id}
        size="small"
        loading={!rows}
        dataSource={rows ?? []}
        pagination={{ pageSize: 50, hideOnSinglePage: true }}
        columns={[
          { title: "機台", width: 130, render: (_, r) => <Link href={`/machines/${r.machine.id}`}>{r.machine.serial}</Link> },
          { title: "機種", render: (_, r) => `${r.machine.model.doc_number} ${r.machine.model.title}` },
          { title: "客戶", width: 150, render: (_, r) => r.machine.customer || "—" },
          { title: "出貨", dataIndex: "shipped_on", width: 110 },
          { title: "到期", dataIndex: "end", width: 110 },
          { title: "狀態", width: 150, render: (_, r) => <><Tag color={WARRANTY_COLOR[r.state]}>{r.state_label}</Tag>{r.days_left !== null && r.days_left >= 0 ? `剩 ${r.days_left} 天` : ""}</> },
          { title: "依據", width: 220, render: (_, r) => (r.source === "override" ? `個別設定：${r.override_note}` : `${r.source_label} ${r.months} 個月・${r.basis_label}`) },
        ]}
      />
    </>
  );
}

function ServicePageInner() {
  const router = useRouter();
  const params = useSearchParams();
  const tab = params.get("tab") === "warranty" ? "warranty" : "orders";
  return (
    <Card
      title="服務工單"
      extra={<Typography.Text type="secondary">在機台頁或現場回報建立工單；機種保固規則在機種文件的「備品」分頁設定</Typography.Text>}
      data-testid="service-page"
    >
      <Tabs
        activeKey={tab}
        onChange={(k) => router.replace(k === "warranty" ? "/service?tab=warranty" : "/service")}
        items={[
          { key: "orders", label: "服務工單", children: <Orders /> },
          { key: "warranty", label: "保固到期", children: <Warranties /> },
        ]}
      />
    </Card>
  );
}

export default function ServicePage() {
  return (
    <Suspense>
      <ServicePageInner />
    </Suspense>
  );
}
