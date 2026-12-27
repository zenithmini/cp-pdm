"use client";

import { PlusOutlined, SettingOutlined } from "@ant-design/icons";
import { App, Button, Card, Empty, Form, Grid, Input, InputNumber, Modal, Segmented, Select, Space, Spin, Table, Tag, Typography } from "antd";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import RequestDrawer from "@/components/sales/RequestDrawer";
import RequestForm from "@/components/sales/RequestForm";
import { api } from "@/lib/api";
import { daysText, REQUEST_STATUS, type SalesRequestList, type SalesRequestRow } from "@/lib/sales";
import { useCurrentUser } from "@/lib/session";

function Due({ r }: { r: SalesRequestRow }) {
  return (
    <span>
      {r.promised_on ?? r.wanted_on}
      {!r.promised_on && <Typography.Text type="secondary">（希望）</Typography.Text>}
      {r.days_left !== null && (
        <div>
          <Typography.Text type={r.overdue ? "danger" : "secondary"} style={{ fontSize: 12 }}>
            {daysText(r.days_left)}
          </Typography.Text>
        </div>
      )}
    </span>
  );
}

function SettingsModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm<{ kinds: string[]; confirm_days: number }>();
  useEffect(() => {
    if (open) api<{ kinds: string[]; confirm_days: number }>("/api/sales-requests/settings").then((s) => form.setFieldsValue(s)).catch((e) => message.error(e.message));
  }, [open, form, message]);
  return (
    <Modal
      title="需求單設定"
      open={open}
      onCancel={onClose}
      okText="儲存"
      onOk={async () => {
        try {
          await api("/api/sales-requests/settings", { method: "PUT", json: await form.validateFields() });
          message.success("已儲存");
          onClose();
        } catch (e) {
          if (e instanceof Error) message.error(e.message);
        }
      }}
    >
      <Form form={form} layout="vertical">
        <Form.Item name="kinds" label="需求類型" extra="輸入後按 Enter 新增；刪掉的類型不影響已開的需求單" rules={[{ required: true, message: "至少要有一種" }]}>
          <Select mode="tags" open={false} tokenSeparators={["、", ","]} />
        </Form.Item>
        <Form.Item name="confirm_days" label="完成後幾個工作天沒有確認就自動結案" rules={[{ required: true, message: "請填天數" }]}>
          <InputNumber min={1} max={60} addonAfter="個工作天" />
        </Form.Item>
      </Form>
    </Modal>
  );
}

function Requests() {
  const search = useSearchParams();
  const router = useRouter();
  const user = useCurrentUser();
  const { message } = App.useApp();
  const wide = Grid.useBreakpoint().md;
  const [data, setData] = useState<SalesRequestList | null>(null);
  const [q, setQ] = useState("");
  const [setting, setSetting] = useState(false);
  const tab = search.get("tab") ?? "open";
  const id = Number(search.get("id")) || null;
  const [adding, setAdding] = useState(search.get("new") === "1");
  const go = (next: { tab?: string; id?: number | null }) => {
    const p = new URLSearchParams();
    const t = next.tab ?? tab;
    if (t !== "open") p.set("tab", t);
    const i = next.id === undefined ? id : next.id;
    if (i) p.set("id", String(i));
    router.replace(`/sales-requests${p.size ? `?${p}` : ""}`, { scroll: false });
  };

  const load = useCallback(() => {
    api<SalesRequestList>(`/api/sales-requests?tab=${tab}&q=${encodeURIComponent(q)}`)
      .then(setData)
      .catch((e) => message.error(e.message));
  }, [tab, q, message]);
  useEffect(load, [load]);

  const c = data?.counts;
  const tabs = [
    { value: "open", label: `未結案${c ? ` ${c.open}` : ""}` },
    { value: "todo", label: `等我處理${c ? ` ${c.todo}` : ""}` },
    ...(["waiting", "need_info", "doing", "confirming"] as const).map((k) => ({ value: k, label: `${REQUEST_STATUS[k].label}${c ? ` ${c[k]}` : ""}` })),
    { value: "closed", label: "已結案" },
    { value: "all", label: "全部" },
  ];
  const empty = <Empty description={tab === "open" && !q ? "沒有未結案的需求單" : "沒有符合的需求單"} />;

  return (
    <Card
      title="需求單"
      extra={
        <Space>
          {user.role === "admin" && <Button icon={<SettingOutlined />} aria-label="需求單設定" onClick={() => setSetting(true)} />}
          {data?.can_create && (
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setAdding(true)} data-testid="sr-new">
              開需求單
            </Button>
          )}
        </Space>
      }
    >
      <Space direction="vertical" size={12} style={{ width: "100%" }}>
        <Space wrap>
          {wide ? (
            <Segmented value={tab} onChange={(v) => go({ tab: v as string, id: null })} options={tabs} />
          ) : (
            <Select value={tab} onChange={(v) => go({ tab: v, id: null })} options={tabs} style={{ width: 150 }} />
          )}
          <Input.Search allowClear placeholder="單號、客戶、說明" onSearch={setQ} style={{ width: wide ? 240 : 170 }} />
        </Space>
        {!data ? (
          <Spin />
        ) : wide ? (
          <Table<SalesRequestRow>
            rowKey="id"
            size="middle"
            dataSource={data.items}
            pagination={{ pageSize: 20, hideOnSinglePage: true }}
            locale={{ emptyText: empty }}
            scroll={{ x: 900 }}
            onRow={(r) => ({ onClick: () => go({ id: r.id }), style: { cursor: "pointer" }, "data-testid": `sr-row-${r.number}` }) as never}
            columns={[
              { title: "單號", width: 130, render: (_, r) => <Typography.Link>{r.number}</Typography.Link> },
              {
                title: "需求",
                render: (_, r) => (
                  <>
                    <div>
                      <Typography.Text strong>{r.kind}</Typography.Text>　{r.title}
                    </div>
                    <Typography.Text type="secondary">{[r.customer, r.order?.number].filter(Boolean).join("・")}</Typography.Text>
                  </>
                ),
              },
              ...(data.sees_all ? [{ title: "業務", width: 90, render: (_: unknown, r: SalesRequestRow) => r.requester.display_name }] : []),
              { title: "負責組員", width: 100, render: (_, r) => r.assignee?.display_name ?? "—" },
              { title: "預計完成", width: 130, render: (_, r) => <Due r={r} /> },
              { title: "狀態", width: 120, render: (_, r) => <Tag color={REQUEST_STATUS[r.status].color}>{r.status_label}</Tag> },
            ]}
          />
        ) : data.items.length ? (
          data.items.map((r) => (
            <Card key={r.id} size="small" hoverable onClick={() => go({ id: r.id })}>
              <Space direction="vertical" size={4} style={{ width: "100%" }}>
                <Space wrap size={6}>
                  <Typography.Text strong>{r.kind}</Typography.Text>
                  <Tag color={REQUEST_STATUS[r.status].color} style={{ marginRight: 0 }}>
                    {r.status_label}
                  </Tag>
                </Space>
                <span>{r.title}</span>
                <Typography.Text type="secondary">
                  {[r.number, r.customer, data.sees_all ? r.requester.display_name : "", r.assignee ? `由 ${r.assignee.display_name} 處理` : ""].filter(Boolean).join("・")}
                </Typography.Text>
                <Due r={r} />
              </Space>
            </Card>
          ))
        ) : (
          empty
        )}
      </Space>
      <RequestForm
        open={adding}
        onClose={() => setAdding(false)}
        onSaved={(r) => {
          setAdding(false);
          load();
          go({ id: r.id });
        }}
      />
      <RequestDrawer id={id} onClose={() => go({ id: null })} onChanged={load} />
      <SettingsModal open={setting} onClose={() => setSetting(false)} />
    </Card>
  );
}

export default function SalesRequestsPage() {
  return (
    <Suspense>
      <Requests />
    </Suspense>
  );
}
