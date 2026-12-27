"use client";

import { PaperClipOutlined } from "@ant-design/icons";
import { App, Button, Col, DatePicker, Form, Input, Modal, Row, Select, Upload, type UploadFile } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import { useEffect, useState } from "react";
import { CustomerInput } from "@/components/sales/shared";
import { api, apiForm } from "@/lib/api";
import type { OrderList, SalesPerson, SalesRequest } from "@/lib/sales";
import { can, useCurrentUser } from "@/lib/session";

interface Values {
  kind: string;
  note: string;
  wanted_on: Dayjs;
  customer?: string;
  order_id?: number | null;
  inquiry_id?: number | null;
  requester_id?: number;
}
type InquiryOption = { id: number; number: string; title: string; customer: string };

/** 開需求單：必填只有類型、說明、希望完成日。 */
export default function RequestForm({
  open,
  editing,
  preset,
  onClose,
  onSaved,
}: {
  open: boolean;
  editing?: SalesRequest | null;
  /** 從訂單頁開單時帶入 */
  preset?: { order: { id: number; number: string; customer: string } } | null;
  onClose: () => void;
  onSaved: (r: SalesRequest) => void;
}) {
  const user = useCurrentUser();
  const { message, modal } = App.useApp();
  const [form] = Form.useForm<Values>();
  const [kinds, setKinds] = useState<string[]>([]);
  const [orders, setOrders] = useState<{ id: number; number: string; customer: string }[]>([]);
  const [inquiries, setInquiries] = useState<InquiryOption[]>([]);
  const [people, setPeople] = useState<SalesPerson[]>([]);
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const design = can(user, "projects", "edit"); // 設計部代開時要選是哪位業務
  const customer = Form.useWatch("customer", form);

  useEffect(() => {
    if (!open) return;
    api<{ kinds: string[] }>("/api/sales-requests/settings").then((s) => setKinds(s.kinds)).catch(() => {});
    api<OrderList>("/api/sales-orders?tab=open").then((r) => setOrders(r.items)).catch(() => {});
    if (can(user, "inquiry"))
      api<{ items: InquiryOption[] } | InquiryOption[]>("/api/inquiries")
        .then((r) => setInquiries(Array.isArray(r) ? r : r.items))
        .catch(() => {});
    if (design && !editing) api<SalesPerson[]>("/api/sales-orders/sales-people").then(setPeople).catch(() => {});
    setFiles([]);
    form.resetFields();
    if (editing)
      form.setFieldsValue({
        kind: editing.kind,
        note: editing.note,
        wanted_on: dayjs(editing.wanted_on),
        customer: editing.customer,
        order_id: editing.order?.id,
        inquiry_id: editing.inquiry?.id,
      });
    else if (preset) form.setFieldsValue({ order_id: preset.order.id, customer: preset.order.customer });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, editing, preset]);

  async function save() {
    let v: Values;
    try {
      v = await form.validateFields();
    } catch {
      return;
    }
    const json = {
      kind: v.kind,
      note: v.note,
      wanted_on: v.wanted_on.format("YYYY-MM-DD"),
      customer: v.customer ?? "",
      order_id: v.order_id ?? null,
      inquiry_id: v.inquiry_id ?? null,
      ...(editing ? {} : { requester_id: v.requester_id }),
    };
    setBusy(true);
    try {
      const r = await api<SalesRequest>(editing ? `/api/sales-requests/${editing.id}` : "/api/sales-requests", { method: editing ? "PUT" : "POST", json });
      const failed: string[] = [];
      for (const f of files) {
        const body = new FormData();
        body.append("file", f);
        try {
          await apiForm(`/api/sales-requests/${r.id}/files`, body);
        } catch (e) {
          failed.push(`${f.name}：${(e as Error).message}`);
        }
      }
      if (failed.length) modal.warning({ title: "需求單已建立，但有附件沒有上傳成功", content: failed.map((x) => <div key={x}>{x}</div>) });
      else message.success(editing ? "已儲存" : `已送出 ${r.number}，設計主管會收到通知`);
      onSaved(r);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const orderOptions = [...(editing?.order ? [editing.order] : preset ? [preset.order] : []), ...orders].filter(
    (o, i, all) => all.findIndex((x) => x.id === o.id) === i,
  );
  return (
    <Modal
      title={editing ? `修改需求單 ${editing.number}` : "開需求單"}
      open={open}
      onCancel={onClose}
      onOk={save}
      okText={editing ? "儲存" : "送出"}
      confirmLoading={busy}
      okButtonProps={{ "data-testid": "sr-save" } as never}
      width={640}
      destroyOnClose
    >
      <Form form={form} layout="vertical">
        <Row gutter={12}>
          <Col xs={24} sm={12}>
            <Form.Item name="kind" label="需要什麼" rules={[{ required: true, message: "請選需求類型" }]}>
              <Select id="sr-kind" placeholder="選擇類型" options={kinds.map((k) => ({ value: k, label: k }))} />
            </Form.Item>
          </Col>
          <Col xs={24} sm={12}>
            <Form.Item name="wanted_on" label="希望完成日" rules={[{ required: true, message: "請選希望完成日" }]}>
              <DatePicker
                id="sr-wanted"
                style={{ width: "100%" }}
                disabledDate={(d) => d.isBefore(dayjs(), "day")}
                presets={[
                  { label: "3 天後", value: dayjs().add(3, "day") },
                  { label: "一週後", value: dayjs().add(7, "day") },
                  { label: "兩週後", value: dayjs().add(14, "day") },
                ]}
              />
            </Form.Item>
          </Col>
        </Row>
        <Form.Item name="note" label="說明" rules={[{ required: true, whitespace: true, message: "請寫需求說明" }]}>
          <Input.TextArea id="sr-note" rows={4} maxLength={5000} placeholder="要做什麼、用在哪裡、客戶特別在意的地方" />
        </Form.Item>
        {!editing && (
          <Form.Item label="附件">
            <Upload
              multiple
              beforeUpload={(f) => {
                setFiles((x) => [...x, f as File]);
                return false;
              }}
              fileList={files.map((f, i) => ({ uid: String(i), name: f.name, status: "done" }) as UploadFile)}
              onRemove={(f) => setFiles((x) => x.filter((_, i) => String(i) !== f.uid))}
            >
              <Button icon={<PaperClipOutlined />}>選擇檔案或拍照</Button>
            </Upload>
          </Form.Item>
        )}
        <Row gutter={12}>
          <Col xs={24} sm={12}>
            <Form.Item name="customer" label="客戶">
              <CustomerInput id="sr-customer" />
            </Form.Item>
          </Col>
          <Col xs={24} sm={12}>
            <Form.Item name="order_id" label="相關訂單">
              <Select
                allowClear
                showSearch
                optionFilterProp="label"
                placeholder="沒有就留空"
                options={orderOptions.map((o) => ({ value: o.id, label: `${o.number} ${o.customer}` }))}
                onChange={(id) => {
                  const o = orderOptions.find((x) => x.id === id);
                  if (o && !customer) form.setFieldValue("customer", o.customer);
                }}
              />
            </Form.Item>
          </Col>
        </Row>
        {can(user, "inquiry") && (
          <Form.Item name="inquiry_id" label="相關詢價">
            <Select
              allowClear
              showSearch
              optionFilterProp="label"
              placeholder="沒有就留空"
              options={inquiries.map((i) => ({ value: i.id, label: `${i.number} ${i.customer} ${i.title}` }))}
              onChange={(id) => {
                const i = inquiries.find((x) => x.id === id);
                if (i && !customer) form.setFieldValue("customer", i.customer);
              }}
            />
          </Form.Item>
        )}
        {design && !editing && (
          <Form.Item name="requester_id" label="代哪位業務開單" extra="做完後由這位業務確認">
            <Select
              allowClear
              showSearch
              optionFilterProp="label"
              placeholder={`不選就是${user.display_name}`}
              options={people.filter((p) => p.id !== user.id).map((p) => ({ value: p.id, label: p.display_name }))}
            />
          </Form.Item>
        )}
      </Form>
    </Modal>
  );
}
