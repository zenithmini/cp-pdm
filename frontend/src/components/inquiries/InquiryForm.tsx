"use client";

import { DeleteOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Col, DatePicker, Form, Input, InputNumber, Modal, Row, Select, Space, Table } from "antd";
import dayjs from "dayjs";
import { useEffect, useState } from "react";
import { api, PRODUCT_TYPES, type Inquiry, type InquiryItem, type SpecKey } from "@/lib/api";

const CRIT = [
  { value: ">=", label: "≥" },
  { value: "<=", label: "≤" },
  { value: "text", label: "文字" },
];

/** 需求項目編輯：從規格鍵選取後自動帶入名稱、單位與比較方向，也可以自訂文字項目。 */
export function ItemsEditor({ value, onChange, keys }: { value: InquiryItem[]; onChange: (v: InquiryItem[]) => void; keys: SpecKey[] }) {
  const set = (i: number, patch: Partial<InquiryItem>) => onChange(value.map((x, k) => (k === i ? { ...x, ...patch } : x)));
  const pick = (i: number, key: string) => {
    if (key === "") return set(i, { key: "", criterion: "text", value: null, unit: "" });
    const k = keys.find((x) => x.key === key)!;
    set(i, { key, label: k.label, unit: k.unit, criterion: k.criterion });
  };
  return (
    <>
      <Table<InquiryItem>
        size="small"
        rowKey={(_, i) => String(i)}
        dataSource={value}
        pagination={false}
        data-testid="iq-items"
        columns={[
          {
            title: "項目",
            width: 210,
            render: (_, r, i) =>
              r.key || r.criterion !== "text" ? (
                <Select
                  value={r.key || undefined}
                  showSearch
                  optionFilterProp="label"
                  placeholder="選規格項目"
                  style={{ width: "100%" }}
                  data-testid={`iq-item-key-${i}`}
                  options={[...keys.map((k) => ({ value: k.key, label: k.label })), { value: "", label: "自訂文字項目" }]}
                  onChange={(v) => pick(i, v)}
                />
              ) : (
                <Input value={r.label} placeholder="例如：控制器介面" data-testid={`iq-item-label-${i}`} onChange={(e) => set(i, { label: e.target.value })} />
              ),
          },
          {
            title: "判定",
            width: 80,
            render: (_, r, i) => (
              <Select value={r.criterion} options={CRIT} style={{ width: 72 }} disabled={!r.key} onChange={(v) => set(i, { criterion: v })} />
            ),
          },
          {
            title: "需求值",
            width: 150,
            render: (_, r, i) =>
              r.criterion === "text" ? (
                "—"
              ) : (
                <InputNumber
                  value={r.value ?? undefined}
                  style={{ width: "100%" }}
                  addonAfter={r.unit || undefined}
                  data-testid={`iq-item-value-${i}`}
                  onChange={(v) => set(i, { value: v ?? null })}
                />
              ),
          },
          {
            title: "優先度",
            width: 90,
            render: (_, r, i) => (
              <Select
                value={r.priority}
                style={{ width: 80 }}
                options={[
                  { value: "must", label: "必須" },
                  { value: "should", label: "希望" },
                ]}
                data-testid={`iq-item-priority-${i}`}
                onChange={(v) => set(i, { priority: v })}
              />
            ),
          },
          {
            title: "說明",
            render: (_, r, i) => <Input value={r.note} data-testid={`iq-item-note-${i}`} onChange={(e) => set(i, { note: e.target.value })} />,
          },
          {
            width: 40,
            render: (_, __, i) => <Button size="small" type="text" danger icon={<DeleteOutlined />} onClick={() => onChange(value.filter((_, k) => k !== i))} />,
          },
        ]}
      />
      <Space style={{ marginTop: 8 }}>
        <Button
          size="small"
          icon={<PlusOutlined />}
          data-testid="iq-add-item"
          onClick={() => onChange([...value, { key: "", label: "", unit: "", value: null, criterion: ">=", priority: "must", note: "" }])}
        >
          加規格項目
        </Button>
        <Button
          size="small"
          icon={<PlusOutlined />}
          data-testid="iq-add-text"
          onClick={() => onChange([...value, { key: "", label: "", unit: "", value: null, criterion: "text", priority: "must", note: "" }])}
        >
          加文字項目
        </Button>
      </Space>
    </>
  );
}

interface Values {
  title: string;
  customer: string;
  contact: string;
  product_type: string;
  quantity: number | null;
  reply_due: dayjs.Dayjs | null;
  application: string;
  notes: string;
  assignee_id: number | null;
  document_ids: number[];
}

/** 新增或修改詢價 */
export default function InquiryForm({ open, inquiry, onClose, onSaved }: { open: boolean; inquiry?: Inquiry | null; onClose: () => void; onSaved: (i: Inquiry) => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm<Values>();
  const [items, setItems] = useState<InquiryItem[]>([]);
  const [keys, setKeys] = useState<SpecKey[]>([]);
  const [people, setPeople] = useState<{ id: number; name: string }[]>([]);
  const [docs, setDocs] = useState<{ value: number; label: string }[]>([]);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    api<{ keys: SpecKey[] }>("/api/inquiries/spec-keys").then((r) => setKeys(r.keys)).catch(() => undefined);
    api<{ id: number; name: string }[]>("/api/inquiries/assignees").then(setPeople).catch(() => undefined);
    setItems(inquiry?.items ?? []);
    setDocs((inquiry?.documents ?? []).map((d) => ({ value: d.id, label: `${d.number} ${d.title}` })));
    form.setFieldsValue({
      title: inquiry?.title ?? "",
      customer: inquiry?.customer ?? "",
      contact: inquiry?.contact ?? "",
      product_type: inquiry?.product_type ?? "rotary4",
      quantity: inquiry?.quantity ?? null,
      reply_due: inquiry?.reply_due ? dayjs(inquiry.reply_due) : dayjs().add(7, "day"),
      application: inquiry?.application ?? "",
      notes: inquiry?.notes ?? "",
      assignee_id: inquiry?.assignee?.id ?? null,
      document_ids: (inquiry?.documents ?? []).map((d) => d.id),
    });
  }, [open, inquiry, form]);

  async function searchDocs(q: string) {
    if (!q.trim()) return;
    const r = await api<{ items: { id: number; full_number: string; title: string }[] }>(`/api/documents?limit=30&q=${encodeURIComponent(q)}`);
    setDocs((old) => {
      const seen = new Set(old.map((x) => x.value));
      return [...old, ...r.items.filter((d) => !seen.has(d.id)).map((d) => ({ value: d.id, label: `${d.full_number} ${d.title}` }))];
    });
  }

  async function save() {
    const v = await form.validateFields();
    setBusy(true);
    try {
      const body = { ...v, reply_due: v.reply_due ? v.reply_due.format("YYYY-MM-DD") : null, items };
      const r = await api<Inquiry>(inquiry ? `/api/inquiries/${inquiry.id}` : "/api/inquiries", { method: inquiry ? "PUT" : "POST", json: body });
      message.success("已儲存");
      onSaved(r);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open={open}
      title={inquiry ? `修改詢價 ${inquiry.number}` : "新增客戶詢價"}
      width={1000}
      onCancel={onClose}
      onOk={save}
      okText="儲存"
      confirmLoading={busy}
      okButtonProps={{ id: "iq-save" }}
      destroyOnClose
    >
      <Form form={form} layout="vertical">
        <Row gutter={12}>
          <Col span={8}>
            <Form.Item name="customer" label="客戶" rules={[{ required: true, message: "請填客戶" }]}>
              <Input data-testid="iq-customer" />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="contact" label="聯絡人">
              <Input />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="product_type" label="產品類型">
              <Select data-testid="iq-type" options={Object.entries(PRODUCT_TYPES).map(([value, label]) => ({ value, label }))} />
            </Form.Item>
          </Col>
        </Row>
        <Row gutter={12}>
          <Col span={12}>
            <Form.Item name="title" label="主旨" rules={[{ required: true, message: "請填主旨" }]}>
              <Input data-testid="iq-title" placeholder="例如：立式加工中心第四軸" />
            </Form.Item>
          </Col>
          <Col span={4}>
            <Form.Item name="quantity" label="數量">
              <InputNumber min={1} style={{ width: "100%" }} />
            </Form.Item>
          </Col>
          <Col span={4}>
            <Form.Item name="reply_due" label="回覆期限">
              <DatePicker style={{ width: "100%" }} data-testid="iq-due" />
            </Form.Item>
          </Col>
          <Col span={4}>
            <Form.Item name="assignee_id" label="評估工程師">
              <Select data-testid="iq-assignee" allowClear showSearch optionFilterProp="label" options={people.map((p) => ({ value: p.id, label: p.name }))} />
            </Form.Item>
          </Col>
        </Row>
        <Form.Item name="application" label="應用說明（工件、材質、加工方式）">
          <Input.TextArea rows={2} data-testid="iq-application" />
        </Form.Item>
        <Form.Item label="客戶需求">
          <ItemsEditor value={items} onChange={setItems} keys={keys} />
        </Form.Item>
        <Row gutter={12}>
          <Col span={12}>
            <Form.Item name="document_ids" label="關聯文件（客戶規格書、圖面）">
              <Select mode="multiple" showSearch filterOption={false} onSearch={searchDocs} options={docs} placeholder="輸入圖號或名稱搜尋" />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="notes" label="備註">
              <Input.TextArea rows={1} />
            </Form.Item>
          </Col>
        </Row>
      </Form>
    </Modal>
  );
}
