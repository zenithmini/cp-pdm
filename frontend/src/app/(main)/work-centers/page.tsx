"use client";

import { PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Col, Form, Input, InputNumber, Modal, Popconfirm, Row, Select, Space, Switch, Table, Tag, Typography } from "antd";
import { useCallback, useEffect, useState } from "react";
import { api, WC_KINDS, type ExchangeRateRow, type WorkCenter, type WorkCenterKind } from "@/lib/api";
import { useCurrentUser } from "@/lib/session";

function WcModal({ open, wc, onClose, onSaved }: { open: boolean; wc: WorkCenter | null; onClose: () => void; onSaved: () => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  async function ok() {
    const v = await form.validateFields();
    try {
      await api(wc ? `/api/work-centers/${wc.id}` : "/api/work-centers", {
        method: wc ? "PUT" : "POST",
        json: { ...v, hourly_rate: v.hourly_rate ?? null, setup_rate: v.setup_rate ?? null, note: v.note ?? "" },
      });
      message.success("已儲存工作中心");
      onSaved();
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  return (
    <Modal
      title={wc ? `編輯工作中心 ${wc.code}` : "新增工作中心"}
      open={open}
      onOk={ok}
      onCancel={onClose}
      destroyOnHidden
      okButtonProps={{ "data-testid": "wc-save" } as never}
    >
      <Form form={form} layout="vertical" preserve={false} key={wc?.id ?? 0} initialValues={wc ?? { kind: "machining", is_active: true }}>
        <Row gutter={12}>
          <Col span={10}>
            <Form.Item name="code" label="代號" rules={[{ required: true, message: "請填寫代號" }]}>
              <Input maxLength={32} />
            </Form.Item>
          </Col>
          <Col span={14}>
            <Form.Item name="name" label="名稱" rules={[{ required: true, message: "請填寫名稱" }]}>
              <Input maxLength={100} />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="kind" label="種類">
              <Select options={Object.entries(WC_KINDS).map(([value, label]) => ({ value, label }))} />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="hourly_rate" label="費率（元/時）">
              <InputNumber min={0} style={{ width: "100%" }} data-testid="wc-rate" />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="setup_rate" label="換線費率" tooltip="空白時用每小時費率">
              <InputNumber min={0} style={{ width: "100%" }} />
            </Form.Item>
          </Col>
          <Col span={18}>
            <Form.Item name="note" label="備註">
              <Input />
            </Form.Item>
          </Col>
          <Col span={6}>
            <Form.Item name="is_active" label="啟用" valuePropName="checked">
              <Switch />
            </Form.Item>
          </Col>
        </Row>
      </Form>
    </Modal>
  );
}

function Rates({ admin }: { admin: boolean }) {
  const { message } = App.useApp();
  const [rows, setRows] = useState<ExchangeRateRow[]>([]);
  const [adding, setAdding] = useState("");
  const load = useCallback(() => api<ExchangeRateRow[]>("/api/exchange-rates").then(setRows), []);
  useEffect(() => {
    load().catch((e) => message.error(e.message));
  }, [load, message]);
  async function save(next: ExchangeRateRow[]) {
    try {
      setRows(await api<ExchangeRateRow[]>("/api/exchange-rates", { method: "PUT", json: { rates: next.filter((r) => r.rate_to_twd != null) } }));
      message.success("已儲存匯率");
    } catch (e) {
      message.error((e as Error).message);
      load();
    }
  }
  return (
    <Card title="匯率（換成新台幣）" size="small">
      <Typography.Paragraph type="secondary">外購件與委外工序的外幣單價依此換算。外購件用到但還沒設定的幣別會列出來提醒補上。</Typography.Paragraph>
      <Table<ExchangeRateRow>
        size="small"
        rowKey="currency"
        pagination={false}
        dataSource={rows}
        data-testid="rate-table"
        locale={{ emptyText: "還沒有匯率" }}
        columns={[
          { title: "幣別", dataIndex: "currency", width: 80 },
          {
            title: "1 單位 = 新台幣",
            width: 160,
            render: (_, r) =>
              admin ? (
                <InputNumber
                  min={0}
                  step={0.01}
                  defaultValue={r.rate_to_twd ?? undefined}
                  placeholder="未設定"
                  status={r.rate_to_twd == null ? "warning" : undefined}
                  style={{ width: 130 }}
                  data-testid={`rate-${r.currency}`}
                  onBlur={(e) => {
                    const v = e.target.value === "" ? null : Number(e.target.value);
                    if (v === r.rate_to_twd) return;
                    save(rows.map((x) => (x.currency === r.currency ? { ...x, rate_to_twd: v } : x)));
                  }}
                />
              ) : r.rate_to_twd == null ? (
                <Tag color="gold">未設定</Tag>
              ) : (
                r.rate_to_twd
              ),
          },
          { title: "外購件數", dataIndex: "parts", width: 90, align: "right" },
          { title: "更新時間", dataIndex: "updated_at", render: (v: string | null) => (v ? new Date(v).toLocaleString("zh-TW") : "—") },
        ]}
      />
      {admin && (
        <Space style={{ marginTop: 10 }}>
          <Input placeholder="新增幣別，例如 EUR" value={adding} maxLength={8} onChange={(e) => setAdding(e.target.value.toUpperCase())} style={{ width: 180 }} data-testid="rate-new" />
          <Button
            icon={<PlusOutlined />}
            disabled={!adding.trim() || rows.some((r) => r.currency === adding.trim())}
            onClick={() => {
              setRows([...rows, { currency: adding.trim(), rate_to_twd: null, updated_at: null, parts: 0 }]);
              setAdding("");
            }}
          >
            新增
          </Button>
        </Space>
      )}
    </Card>
  );
}

export default function WorkCentersPage() {
  const { message } = App.useApp();
  const user = useCurrentUser();
  const admin = user.role === "admin";
  const [rows, setRows] = useState<WorkCenter[]>([]);
  const [editing, setEditing] = useState<WorkCenter | "new" | null>(null);
  const load = useCallback(() => api<WorkCenter[]>("/api/work-centers").then(setRows), []);
  useEffect(() => {
    load().catch((e) => message.error(e.message));
  }, [load, message]);
  async function remove(w: WorkCenter) {
    try {
      const r = await api<{ result: string }>(`/api/work-centers/${w.id}`, { method: "DELETE" });
      message.success(r.result === "deleted" ? "已刪除" : "有料號途程在用，已改為停用");
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card
        title="工作中心與費率"
        extra={
          admin && (
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setEditing("new")}>
              新增工作中心
            </Button>
          )
        }
      >
        <Typography.Paragraph type="secondary">
          料號的加工途程依工作中心費率計算加工費與組裝費（成本估算單使用）。費率含人工與機台折舊；換線費率空白時用每小時費率。只有管理員可以修改。
        </Typography.Paragraph>
        <Table<WorkCenter>
          size="small"
          rowKey="id"
          pagination={false}
          dataSource={rows}
          data-testid="wc-table"
          columns={[
            { title: "代號", dataIndex: "code", width: 100 },
            { title: "名稱", dataIndex: "name", render: (v, w) => <span data-testid={`wc-${w.code}`}>{v}</span> },
            { title: "種類", dataIndex: "kind", width: 80, render: (k: WorkCenterKind) => WC_KINDS[k] },
            {
              title: "費率（元/時）",
              dataIndex: "hourly_rate",
              width: 120,
              align: "right",
              render: (v: number | null) => (v == null ? <Tag color="gold">未設定</Tag> : v.toLocaleString()),
            },
            { title: "換線費率", dataIndex: "setup_rate", width: 100, align: "right", render: (v: number | null) => v ?? "同費率" },
            { title: "使用料號", dataIndex: "used", width: 90, align: "right" },
            { title: "狀態", dataIndex: "is_active", width: 70, render: (v: boolean) => (v ? <Tag color="green">啟用</Tag> : <Tag>停用</Tag>) },
            { title: "備註", dataIndex: "note" },
            ...(admin
              ? [
                  {
                    title: "",
                    width: 120,
                    render: (_: unknown, w: WorkCenter) => (
                      <Space size={0}>
                        <Button type="link" size="small" onClick={() => setEditing(w)} data-testid={`wc-edit-${w.code}`}>
                          編輯
                        </Button>
                        <Popconfirm title={`刪除 ${w.name}？`} description="有料號途程在用時會改為停用。" onConfirm={() => remove(w)}>
                          <Button type="link" size="small" danger>
                            刪除
                          </Button>
                        </Popconfirm>
                      </Space>
                    ),
                  },
                ]
              : []),
          ]}
        />
      </Card>
      <Rates admin={admin} />
      <WcModal
        open={!!editing}
        wc={editing === "new" ? null : editing}
        onClose={() => setEditing(null)}
        onSaved={() => {
          setEditing(null);
          load();
        }}
      />
    </Space>
  );
}
