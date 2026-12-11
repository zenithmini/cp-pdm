"use client";

import { App, AutoComplete, Col, Form, Input, InputNumber, Modal, Row } from "antd";
import { useEffect, useState } from "react";
import { api, type Item, type ItemFieldsIn } from "@/lib/api";

type Values = ItemFieldsIn & { number?: string };

/** 料號新增／編輯。新增時 initial 可帶建議值（文件頁）。 */
export default function ItemFormModal({
  open,
  item,
  initial,
  categories = [],
  onClose,
  onSaved,
}: {
  open: boolean;
  item: Item | null;
  initial?: Values | null;
  categories?: string[];
  onClose: () => void;
  onSaved: (i: Item) => void;
}) {
  const { message } = App.useApp();
  const [form] = Form.useForm<Values>();
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    form.resetFields();
    form.setFieldsValue(item ? { ...item } : { unit: "PCS", ...(initial ?? {}) });
  }, [open, item, initial, form]);

  async function save() {
    const v = await form.validateFields();
    const body = {
      name: v.name?.trim() ?? "",
      spec: v.spec ?? "",
      material: v.material ?? "",
      unit: v.unit || "PCS",
      category: v.category ?? "",
      weight: v.weight ?? null,
      note: v.note ?? "",
    };
    setSaving(true);
    try {
      const r = item
        ? await api<Item>(`/api/items/${item.id}`, { method: "PUT", json: body })
        : await api<Item>("/api/items", { method: "POST", json: { ...body, number: v.number } });
      message.success(item ? "已儲存" : `已建立料號 ${r.number}`);
      r.warnings?.forEach((w) => message.warning(w));
      onClose();
      onSaved(r);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal title={item ? `編輯料號 ${item.number}` : "建立料號"} open={open} onOk={save} confirmLoading={saving} onCancel={onClose} width={620}>
      <Form form={form} layout="vertical">
        {!item && (
          <Form.Item
            name="number"
            label="料號（圖號主體）"
            extra="輸入圖號主體或完整圖號都可以，例如 RSH320AB00 或 RSH320AB0000；必須已有這個圖號的圖面或 3D"
            rules={[{ required: true, whitespace: true, message: "請輸入料號" }]}
          >
            <Input placeholder="RSH320AB00" maxLength={40} />
          </Form.Item>
        )}
        <Form.Item name="name" label="品名" rules={[{ required: !!item, whitespace: true, message: "請輸入品名" }]} extra={item ? undefined : "空白時用圖面標題"}>
          <Input maxLength={200} />
        </Form.Item>
        <Row gutter={12}>
          <Col span={12}>
            <Form.Item name="spec" label="規格">
              <Input maxLength={255} placeholder="例如 t=2, 300×200" />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="material" label="材質">
              <Input maxLength={100} placeholder="例如 SPCC" />
            </Form.Item>
          </Col>
        </Row>
        <Row gutter={12}>
          <Col span={8}>
            <Form.Item name="unit" label="單位">
              <AutoComplete options={["PCS", "SET", "KG", "M"].map((u) => ({ value: u }))} maxLength={16} />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="category" label="類別">
              <AutoComplete options={categories.map((c) => ({ value: c }))} filterOption maxLength={100} placeholder="例如 鈑金件" />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="weight" label="重量（kg）">
              <InputNumber min={0} step={0.1} style={{ width: "100%" }} />
            </Form.Item>
          </Col>
        </Row>
        <Form.Item name="note" label="備註">
          <Input.TextArea rows={2} />
        </Form.Item>
      </Form>
    </Modal>
  );
}
