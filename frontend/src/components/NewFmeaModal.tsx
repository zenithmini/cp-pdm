"use client";

import { App, Checkbox, Form, Input, Modal } from "antd";
import { useEffect, useState } from "react";
import DocPicker from "@/components/DocPicker";
import { api, type Fmea } from "@/lib/api";

/** 新增 DFMEA：分析對象、標題、範圍與團隊；可從組立 BOM 帶入子件作為項目。 */
export default function NewFmeaModal({
  open,
  documentId,
  onClose,
  onCreated,
}: {
  open: boolean;
  documentId?: number | null;
  onClose: () => void;
  onCreated: (f: Fmea) => void;
}) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    form.resetFields();
    form.setFieldsValue({ document_ids: documentId ? [documentId] : [], from_bom: true });
  }, [open, documentId, form]);

  async function save() {
    const v = await form.validateFields();
    setSaving(true);
    try {
      const { document_ids, ...rest } = v;
      const f = await api<Fmea>("/api/fmeas", { method: "POST", json: { ...rest, document_id: document_ids[0], from_bom: !!v.from_bom } });
      message.success(`已建立 ${f.number}`);
      onCreated(f);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal title="新增 DFMEA" open={open} width={620} onOk={save} okText="建立" confirmLoading={saving} onCancel={onClose} destroyOnHidden>
      <Form form={form} layout="vertical" data-testid="fmea-new-form">
        <Form.Item name="document_ids" label="分析對象（組立或零件）" rules={[{ required: true, type: "array", min: 1, message: "請選擇文件" }]}>
          <DocPicker maxCount={1} />
        </Form.Item>
        <Form.Item name="title" label="標題" rules={[{ required: true, whitespace: true, message: "請填寫標題" }]}>
          <Input maxLength={255} placeholder="例：輸送機驅動組立 DFMEA" data-testid="fmea-title" />
        </Form.Item>
        <Form.Item name="scope" label="分析範圍">
          <Input.TextArea rows={2} placeholder="例：馬達到滾筒之間的動力傳遞，不含電控" />
        </Form.Item>
        <Form.Item name="team" label="團隊成員">
          <Input maxLength={255} placeholder="例：王工程（設計）、李品保（品保）、陳課長（製造）" />
        </Form.Item>
        <Form.Item name="from_bom" valuePropName="checked" style={{ marginBottom: 0 }}>
          <Checkbox data-testid="fmea-from-bom">從組立 BOM 帶入子件作為項目（每個子件一列）</Checkbox>
        </Form.Item>
      </Form>
    </Modal>
  );
}
