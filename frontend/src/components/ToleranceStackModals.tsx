"use client";

import { App, Checkbox, Col, Form, Input, InputNumber, Modal, Row, Select, Typography } from "antd";
import { useEffect, useState } from "react";
import DocPicker from "@/components/DocPicker";
import { api, type ToleranceStack, type TsTemplate } from "@/lib/api";

/** 新增公差分析：組立、標題、設計要求；可從組立 BOM 帶入子件。 */
export function NewToleranceStackModal({
  open,
  documentId,
  onClose,
  onCreated,
}: {
  open: boolean;
  documentId?: number | null;
  onClose: () => void;
  onCreated: (s: ToleranceStack) => void;
}) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [saving, setSaving] = useState(false);
  const [templates, setTemplates] = useState<TsTemplate[]>([]);
  const template = Form.useWatch("template", form) as string | undefined;
  const tpl = templates.find((t) => t.code === template);

  useEffect(() => {
    if (open && !templates.length)
      api<{ items: TsTemplate[] }>("/api/tolerance-stacks/templates")
        .then((r) => setTemplates(r.items))
        .catch(() => undefined);
  }, [open, templates.length]);

  useEffect(() => {
    if (!open) return;
    form.resetFields();
    form.setFieldsValue({ document_ids: documentId ? [documentId] : [], from_bom: true, unit: "mm" });
  }, [open, documentId, form]);

  async function save() {
    const v = await form.validateFields();
    setSaving(true);
    try {
      const { document_ids, ...rest } = v;
      const s = await api<ToleranceStack>("/api/tolerance-stacks", {
        method: "POST",
        json: {
          ...rest,
          document_id: document_ids[0],
          req_lower: v.req_lower ?? null,
          req_upper: v.req_upper ?? null,
          from_bom: !!v.from_bom,
          template: v.template ?? "",
        },
      });
      message.success(`已建立 ${s.number}`);
      onCreated(s);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal title="新增公差分析" open={open} width={620} onOk={save} okText="建立" confirmLoading={saving} onCancel={onClose} destroyOnHidden>
      <Form form={form} layout="vertical" data-testid="ts-new-form">
        <Form.Item name="document_ids" label="組立" rules={[{ required: true, type: "array", min: 1, message: "請選擇組立文件" }]}>
          <DocPicker maxCount={1} />
        </Form.Item>
        <Form.Item name="template" label="範本（轉台與搖擺頭常用尺寸鏈）" extra={tpl?.description}>
          <Select
            allowClear
            placeholder="不使用範本"
            data-testid="ts-template"
            options={templates.map((t) => ({ value: t.code, label: t.name }))}
            onChange={(code) => {
              const t = templates.find((x) => x.code === code);
              if (t) form.setFieldsValue({ from_bom: false, title: form.getFieldValue("title") || t.name });
            }}
          />
        </Form.Item>
        {tpl && (
          <Typography.Paragraph type="secondary" style={{ marginTop: -8, fontSize: 12 }}>
            會帶入：{tpl.items.map((x) => `${x.direction === 1 ? "＋" : "−"}${x.label}${x.adjust ? "（調整項）" : ""}`).join("、")}
          </Typography.Paragraph>
        )}
        <Form.Item name="title" label="標題" rules={[{ required: true, whitespace: true, message: "請填寫標題" }]}>
          <Input maxLength={255} placeholder="例：軸承座與傳動軸軸向間隙" data-testid="ts-title" />
        </Form.Item>
        <Row gutter={12}>
          <Col span={9}>
            <Form.Item name="req_lower" label="設計要求下限" extra="例：間隙至少 0.05">
              <InputNumber style={{ width: "100%" }} step={0.01} data-testid="ts-req-lower" />
            </Form.Item>
          </Col>
          <Col span={9}>
            <Form.Item
              name="req_upper"
              label="設計要求上限"
              dependencies={["req_lower"]}
              rules={[
                ({ getFieldValue }) => ({
                  validator: (_, val) => {
                    const lo = getFieldValue("req_lower");
                    return val === null || val === undefined || lo === null || lo === undefined || val >= lo
                      ? Promise.resolve()
                      : Promise.reject(new Error("上限不能小於下限"));
                  },
                }),
              ]}
            >
              <InputNumber style={{ width: "100%" }} step={0.01} data-testid="ts-req-upper" />
            </Form.Item>
          </Col>
          <Col span={6}>
            <Form.Item name="unit" label="單位">
              <Input maxLength={16} />
            </Form.Item>
          </Col>
        </Row>
        <Form.Item name="from_bom" valuePropName="checked" style={{ marginBottom: 0 }}>
          <Checkbox data-testid="ts-from-bom">從組立 BOM 帶入子件（每個子件一列，尺寸再補填）</Checkbox>
        </Form.Item>
      </Form>
    </Modal>
  );
}
