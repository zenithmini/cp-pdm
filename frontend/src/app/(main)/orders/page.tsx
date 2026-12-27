"use client";

import { DownloadOutlined, PlusOutlined, TeamOutlined } from "@ant-design/icons";
import { App, Button, Card, Empty, Grid, Input, Modal, Segmented, Select, Space, Spin, Table, Tag, Typography } from "antd";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import OrderDetail from "@/components/sales/OrderDetail";
import OrderForm from "@/components/sales/OrderForm";
import { RiskTag, StageBar } from "@/components/sales/shared";
import { api, authUrl } from "@/lib/api";
import { CHECK, daysText, type CustomerRow, type OrderList, type OrderRow, type SalesPerson } from "@/lib/sales";

/** 客戶負責業務：新客戶預設帶出業務，也用來決定誰收客訴與維修通知。 */
function OwnersModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { message } = App.useApp();
  const [rows, setRows] = useState<CustomerRow[] | null>(null);
  const [people, setPeople] = useState<SalesPerson[]>([]);
  const [changed, setChanged] = useState<Record<string, number | null>>({});
  const [q, setQ] = useState("");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!open) return;
    setChanged({});
    setQ("");
    api<CustomerRow[]>("/api/sales-orders/customers").then(setRows).catch((e) => message.error((e as Error).message));
    api<SalesPerson[]>("/api/sales-orders/sales-people").then(setPeople).catch(() => {});
  }, [open, message]);
  const list = (rows ?? []).filter((r) => r.customer.toLowerCase().includes(q.trim().toLowerCase()));
  return (
    <Modal
      title="客戶負責業務"
      open={open}
      onCancel={onClose}
      okText="儲存"
      confirmLoading={busy}
      okButtonProps={{ disabled: !Object.keys(changed).length, "data-testid": "so-owners-ok" } as never}
      onOk={async () => {
        setBusy(true);
        try {
          await api("/api/sales-orders/customers", { method: "PUT", json: { items: Object.entries(changed).map(([customer, user_id]) => ({ customer, user_id })) } });
          message.success("已儲存");
          onClose();
        } catch (e) {
          message.error((e as Error).message);
        } finally {
          setBusy(false);
        }
      }}
    >
      <Typography.Paragraph type="secondary">登錄藍單時會自動帶出業務。沒有指定的客戶，以最近一張訂單的業務為準。</Typography.Paragraph>
      <Space direction="vertical" style={{ width: "100%" }}>
        <Input allowClear placeholder="搜尋客戶" value={q} onChange={(e) => setQ(e.target.value)} />
        <Table<CustomerRow>
          rowKey="customer"
          size="small"
          loading={!rows}
          dataSource={list}
          pagination={{ pageSize: 10, hideOnSinglePage: true, size: "small" }}
          locale={{ emptyText: "沒有客戶" }}
          columns={[
            { title: "客戶", dataIndex: "customer" },
            {
              title: "負責業務",
              width: 190,
              render: (_, r) => (
                <Select
                  allowClear
                  size="small"
                  style={{ width: "100%" }}
                  aria-label={`${r.customer} 的負責業務`}
                  placeholder={!r.assigned && r.sales ? `最近訂單：${r.sales.display_name}` : "未指定"}
                  value={r.customer in changed ? (changed[r.customer] ?? undefined) : r.assigned ? r.sales?.id : undefined}
                  onChange={(v) => setChanged((c) => ({ ...c, [r.customer]: v ?? null }))}
                  options={people.map((p) => ({ value: p.id, label: p.display_name }))}
                />
              ),
            },
          ]}
        />
        <Space.Compact style={{ width: "100%" }}>
          <Input value={name} maxLength={200} placeholder="清單沒有的客戶" onChange={(e) => setName(e.target.value)} />
          <Button
            disabled={!name.trim() || rows?.some((r) => r.customer.toLowerCase() === name.trim().toLowerCase())}
            onClick={() => {
              setRows((x) => [{ customer: name.trim(), sales: null, assigned: false }, ...(x ?? [])]);
              setName("");
              setQ("");
            }}
          >
            加入
          </Button>
        </Space.Compact>
      </Space>
    </Modal>
  );
}

function Due({ o }: { o: OrderRow }) {
  return (
    <span>
      {o.due_on}
      <div style={{ fontSize: 12 }}>
        {o.status === "shipped" ? (
          <Typography.Text type={o.shipped_on && o.shipped_on > o.due_on ? "danger" : "secondary"}>{o.shipped_on} 出貨</Typography.Text>
        ) : (
          <>
            {o.days_left !== null && <Typography.Text type={o.days_left < 0 ? "danger" : "secondary"}>{daysText(o.days_left)}</Typography.Text>}
            {o.expected_on && o.expected_on !== o.due_on && <div>預計 {o.expected_on} 出貨</div>}
          </>
        )}
      </div>
    </span>
  );
}

function Orders() {
  const search = useSearchParams();
  const router = useRouter();
  const { message } = App.useApp();
  const wide = Grid.useBreakpoint().md;
  const [data, setData] = useState<OrderList | null>(null);
  const [q, setQ] = useState("");
  const [sales, setSales] = useState<number>();
  const [people, setPeople] = useState<SalesPerson[]>([]);
  const [owners, setOwners] = useState(false);
  const inquiry = Number(search.get("inquiry")) || null;
  const [adding, setAdding] = useState(search.get("new") === "1");
  const tab = search.get("tab") ?? "open";
  const id = Number(search.get("id")) || null;
  const query = `tab=${tab}&q=${encodeURIComponent(q)}${sales ? `&sales_id=${sales}` : ""}`;
  const go = (next: { tab?: string; id?: number | null }) => {
    const p = new URLSearchParams();
    const t = next.tab ?? tab;
    if (t !== "open") p.set("tab", t);
    if (next.id) p.set("id", String(next.id));
    router.push(`/orders${p.size ? `?${p}` : ""}`, { scroll: !!next.id });
  };

  const load = useCallback(() => {
    api<OrderList>(`/api/sales-orders?${query}`)
      .then(setData)
      .catch((e) => message.error((e as Error).message));
  }, [query, message]);
  useEffect(load, [load]);
  useEffect(() => {
    if (data?.sees_all) api<SalesPerson[]>("/api/sales-orders/sales-people").then(setPeople).catch(() => {});
  }, [data?.sees_all]);

  const c = data?.counts;
  const tabs = [
    { value: "open", label: `進行中${c ? ` ${c.open}` : ""}` },
    { value: "risk", label: `有狀況${c ? ` ${c.late + c.risk}` : ""}` },
    { value: "check", label: `待核對${c ? ` ${c.check}` : ""}` },
    { value: "shipped", label: "已出貨" },
    { value: "cancelled", label: "已取消" },
    { value: "all", label: "全部" },
  ];
  const empty = <Empty description={tab === "open" && !q && !sales ? "沒有進行中的訂單" : "沒有符合的訂單"} />;

  if (id) return <OrderDetail id={id} onBack={() => go({ id: null })} onChanged={load} />;
  return (
    <Card
      title="訂單與交期"
      extra={
        <Space>
          {wide && data?.can_set_owners && (
            <Button icon={<TeamOutlined />} onClick={() => setOwners(true)} data-testid="so-owners">
              客戶負責業務
            </Button>
          )}
          {wide && (
            <Button icon={<DownloadOutlined />} href={authUrl(`/api/sales-orders/export.xlsx?${query}`)}>
              匯出
            </Button>
          )}
          {data?.can_register && (
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setAdding(true)} data-testid="so-new">
              登錄藍單
            </Button>
          )}
        </Space>
      }
    >
      <Space direction="vertical" size={12} style={{ width: "100%" }}>
        {c && c.open > 0 && (
          <Typography.Text type="secondary" data-testid="so-summary">
            已逾期 {c.late} 張・可能延誤 {c.risk} 張・14 天內到交期 {c.due_soon} 張
          </Typography.Text>
        )}
        <Space wrap>
          {wide ? (
            <Segmented value={tab} onChange={(v) => go({ tab: v as string })} options={tabs} />
          ) : (
            <Select value={tab} onChange={(v) => go({ tab: v })} options={tabs} style={{ width: 140 }} />
          )}
          <Input.Search allowClear placeholder="藍單號、客戶、機型" onSearch={setQ} style={{ width: wide ? 220 : 180 }} />
          {data?.sees_all && (
            <Select allowClear placeholder="負責業務" value={sales} onChange={setSales} style={{ width: 140 }} options={people.map((p) => ({ value: p.id, label: p.display_name }))} />
          )}
        </Space>
        {!data ? (
          <Spin />
        ) : wide ? (
          <Table<OrderRow>
            rowKey="id"
            size="middle"
            dataSource={data.items}
            pagination={{ pageSize: 20, hideOnSinglePage: true }}
            locale={{ emptyText: empty }}
            scroll={{ x: 1000 }}
            onRow={(o) => ({ onClick: () => go({ id: o.id }), style: { cursor: "pointer" }, "data-testid": `so-row-${o.number}` }) as never}
            columns={[
              { title: "藍單號", width: 130, render: (_, o) => <Typography.Link>{o.number}</Typography.Link> },
              {
                title: "客戶與機型",
                render: (_, o) => (
                  <>
                    <Typography.Text strong>{o.customer}</Typography.Text>
                    <div>{o.models}</div>
                  </>
                ),
              },
              ...(data.sees_all ? [{ title: "業務", width: 90, render: (_: unknown, o: OrderRow) => o.sales?.display_name ?? "—" }] : []),
              { title: "交期", width: 150, render: (_, o) => <Due o={o} /> },
              { title: "進度", width: 170, render: (_, o) => <StageBar o={o} /> },
              {
                title: "狀況",
                width: 210,
                render: (_, o) => (
                  <Space direction="vertical" size={2}>
                    <Space size={4} wrap>
                      <RiskTag o={o} />
                      {o.status === "open" && o.check_status !== "ok" && <Tag color={CHECK[o.check_status].color}>{o.check_label}</Tag>}
                    </Space>
                    {o.reasons[0] && <Typography.Text style={{ fontSize: 12 }}>{o.reasons[0]}</Typography.Text>}
                  </Space>
                ),
              },
            ]}
          />
        ) : data.items.length ? (
          data.items.map((o) => (
            <Card key={o.id} size="small" hoverable onClick={() => go({ id: o.id })}>
              <Space direction="vertical" size={6} style={{ width: "100%" }}>
                <Space wrap size={6}>
                  <Typography.Text strong>{o.customer}</Typography.Text>
                  <RiskTag o={o} />
                  {o.status === "open" && o.check_status !== "ok" && (
                    <Tag color={CHECK[o.check_status].color} style={{ marginRight: 0 }}>
                      {o.check_label}
                    </Tag>
                  )}
                </Space>
                <span>{o.models}</span>
                <Typography.Text type="secondary">{[o.number, data.sees_all ? o.sales?.display_name : ""].filter(Boolean).join("・")}</Typography.Text>
                <span>
                  交期 <Due o={o} />
                </span>
                <StageBar o={o} />
                {o.reasons[0] && <Typography.Text style={{ fontSize: 12 }}>{o.reasons[0]}</Typography.Text>}
              </Space>
            </Card>
          ))
        ) : (
          empty
        )}
      </Space>
      <OrderForm
        open={adding}
        inquiryId={inquiry}
        onClose={() => {
          setAdding(false);
          if (inquiry) go({});
        }}
        onSaved={(o) => {
          setAdding(false);
          load();
          go({ id: o.id });
        }}
      />
      <OwnersModal open={owners} onClose={() => setOwners(false)} />
    </Card>
  );
}

export default function OrdersPage() {
  return (
    <Suspense>
      <Orders />
    </Suspense>
  );
}
