"use client";

import { App, Form, Input, Modal, Radio, Typography } from "antd";
import { useEffect, useState } from "react";
import DocPicker from "@/components/DocPicker";
import { api, type ToleranceStack } from "@/lib/api";

/** 公差分析結果寫入計算書：新建一份（附 Excel 報告），或寫入既有、工作中的計算書。 */
export default function ToCalcModal({
  open,
  stack,
  onClose,
  onDone,
}: {
  open: boolean;
  stack: ToleranceStack;
  onClose: () => void;
  onDone: (s: ToleranceStack) => void;
}) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [saving, setSaving] = useState(false);
  const mode = Form.useWatch("mode", form) as "new" | "existing" | undefined;

  useEffect(() => {
    if (!open) return;
    form.resetFields();
    form.setFieldsValue(
      stack.calc_document
        ? { mode: "existing", calc_ids: [stack.calc_document.id] }
        : { mode: "new", title: `${stack.title}公差分析計算書`, calc_ids: [] },
    );
  }, [open, stack, form]);

  async function save() {
    const v = await form.validateFields();
    setSaving(true);
    try {
      const r = await api<{ calc_document: { full_number: string }; stack: ToleranceStack }>(`/api/tolerance-stacks/${stack.id}/to-calc`, {
        method: "POST",
        json: v.mode === "existing" ? { calc_document_id: v.calc_ids[0] } : { title: v.title, doc_number: v.doc_number || null },
      });
      message.success(`已寫入計算書 ${r.calc_document.full_number}`);
      onDone(r.stack);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal title="寫入計算書" open={open} onOk={save} okText="寫入" confirmLoading={saving} onCancel={onClose} destroyOnHidden>
      <Typography.Paragraph type="secondary">
        寫入 WC、統計 3σ 範圍（含判定基準）、合格率、蒙地卡羅不良率與 Cpk；結果名稱前面加分析編號 {stack.number}，重寫時取代同編號的項目，並建立和組立的關聯。
      </Typography.Paragraph>
      <Form form={form} layout="vertical" data-testid="ts-calc-form">
        <Form.Item name="mode">
          <Radio.Group>
            <Radio value="new" data-testid="ts-calc-new">
              新建計算書（附 Excel 報告）
            </Radio>
            <Radio value="existing">寫入既有計算書</Radio>
          </Radio.Group>
        </Form.Item>
        {mode === "existing" ? (
          <Form.Item
            name="calc_ids"
            label="計算書（要是工作中的版次）"
            rules={[{ required: true, type: "array", min: 1, message: "請選擇計算書" }]}
          >
            <DocPicker
              maxCount={1}
              initial={
                stack.calc_document
                  ? [{ id: stack.calc_document.id, doc_number: stack.calc_document.doc_number, title: stack.calc_document.title, doc_type: "calculation", state: "in_work", revision: "" }]
                  : []
              }
            />
          </Form.Item>
        ) : (
          <>
            <Form.Item name="title" label="計算書名稱" rules={[{ required: true, whitespace: true, message: "請填寫名稱" }]}>
              <Input maxLength={255} data-testid="ts-calc-title" />
            </Form.Item>
            <Form.Item name="doc_number" label="文件編號" extra="空白時依編碼規則自動給號">
              <Input maxLength={64} />
            </Form.Item>
          </>
        )}
      </Form>
    </Modal>
  );
}
