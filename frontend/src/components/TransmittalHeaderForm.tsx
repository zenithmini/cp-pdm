"use client";

import { PlusOutlined } from "@ant-design/icons";
import { App, Button, Col, DatePicker, Divider, Form, type FormInstance, Input, Modal, Row, Select, Space, Switch } from "antd";
import type { Dayjs } from "dayjs";
import { useCallback, useEffect, useState } from "react";
import { api, type Project, type Recipient, TRANSMITTAL_FORMATS, TRANSMITTAL_PURPOSE, type TransmittalPurpose } from "@/lib/api";

export interface HeaderValues {
  project_id?: number | null;
  recipient_id?: number | null;
  purpose: TransmittalPurpose;
  subject?: string;
  note?: string;
  file_format: string;
  stamp: boolean;
  reply_due?: Dayjs | null;
}

export function headerBody(v: HeaderValues) {
  return {
    project_id: v.project_id ?? null,
    recipient_id: v.recipient_id ?? null,
    purpose: v.purpose,
    subject: v.subject ?? "",
    note: v.note ?? "",
    file_format: v.file_format,
    stamp: v.stamp,
    reply_due: v.reply_due ? v.reply_due.format("YYYY-MM-DD") : null,
  };
}

/** 收件單位新增／編輯視窗。 */
export function RecipientModal({
  open,
  editing,
  onClose,
  onSaved,
}: {
  open: boolean;
  editing?: Recipient | null;
  onClose: () => void;
  onSaved: (r: Recipient) => void;
}) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (!open) return;
    form.resetFields();
    if (editing) form.setFieldsValue(editing);
  }, [open, editing, form]);

  async function save() {
    const v = await form.validateFields();
    setSaving(true);
    try {
      const body = { contact: "", email: "", phone: "", note: "", is_active: true, ...v };
      const r = editing
        ? await api<Recipient>(`/api/recipients/${editing.id}`, { method: "PUT", json: body })
        : await api<Recipient>("/api/recipients", { method: "POST", json: body });
      message.success("已儲存收件單位");
      onSaved(r);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal title={editing ? "編輯收件單位" : "新增收件單位"} open={open} onOk={save} confirmLoading={saving} onCancel={onClose} destroyOnClose>
      <Form form={form} layout="vertical">
        <Form.Item name="name" label="單位名稱" rules={[{ required: true, message: "請輸入單位名稱" }]}>
          <Input placeholder="例如 大成機械股份有限公司" />
        </Form.Item>
        <Row gutter={12}>
          <Col span={12}>
            <Form.Item name="contact" label="聯絡人">
              <Input />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="phone" label="電話">
              <Input />
            </Form.Item>
          </Col>
        </Row>
        <Form.Item name="email" label="Email">
          <Input />
        </Form.Item>
        <Form.Item name="note" label="備註">
          <Input.TextArea rows={2} />
        </Form.Item>
        {editing && (
          <Form.Item name="is_active" label="使用中" valuePropName="checked">
            <Switch />
          </Form.Item>
        )}
      </Form>
    </Modal>
  );
}

/** 發圖單表頭欄位（新增與草稿編輯共用）。 */
export default function TransmittalHeaderForm({ form, editable = true }: { form: FormInstance<HeaderValues>; editable?: boolean }) {
  const [projects, setProjects] = useState<Project[]>([]);
  const [recipients, setRecipients] = useState<Recipient[]>([]);
  const [adding, setAdding] = useState(false);
  const purpose = Form.useWatch("purpose", form);

  const loadRecipients = useCallback(() => api<Recipient[]>("/api/recipients").then(setRecipients).catch(() => {}), []);
  useEffect(() => {
    api<Project[]>("/api/projects").then(setProjects).catch(() => {});
    loadRecipients();
  }, [loadRecipients]);

  return (
    <Form form={form} layout="vertical" disabled={!editable} initialValues={{ purpose: "for_approval", file_format: "pdf", stamp: true }}>
      <Row gutter={12}>
        <Col xs={24} md={12}>
          <Form.Item name="recipient_id" label="收件單位" rules={[{ required: true, message: "請選擇收件單位" }]}>
            <Select
              showSearch
              optionFilterProp="label"
              placeholder="選擇收件單位"
              options={recipients.map((r) => ({ value: r.id, label: r.contact ? `${r.name}（${r.contact}）` : r.name }))}
              dropdownRender={(menu) => (
                <>
                  {menu}
                  <Divider style={{ margin: "6px 0" }} />
                  <Button type="text" block icon={<PlusOutlined />} onClick={() => setAdding(true)}>
                    新增收件單位
                  </Button>
                </>
              )}
            />
          </Form.Item>
        </Col>
        <Col xs={24} md={12}>
          <Form.Item name="project_id" label="專案">
            <Select
              allowClear
              showSearch
              optionFilterProp="label"
              placeholder="不指定"
              options={projects.map((p) => ({ value: p.id, label: `${p.code} ${p.name}` }))}
            />
          </Form.Item>
        </Col>
        <Col xs={24} md={12}>
          <Form.Item
            name="purpose"
            label="用途"
            extra={
              purpose === "for_construction"
                ? "只能發各文件的最新發行版"
                : purpose === "for_approval"
                  ? "需要對方回覆；只能發已發行的版本"
                  : "可以發未發行的版本（會在封面註明）"
            }
          >
            <Select options={Object.entries(TRANSMITTAL_PURPOSE).map(([value, label]) => ({ value, label }))} />
          </Form.Item>
        </Col>
        <Col xs={24} md={12}>
          <Form.Item name="reply_due" label="期望回覆日" extra={purpose === "for_approval" ? "逾期未回覆會每天提醒發出人" : undefined}>
            <DatePicker style={{ width: "100%" }} />
          </Form.Item>
        </Col>
      </Row>
      <Form.Item name="subject" label="主旨">
        <Input placeholder="例如 輸送機主架組立圖第一批" maxLength={255} />
      </Form.Item>
      <Row gutter={12}>
        <Col xs={24} md={12}>
          <Form.Item name="file_format" label="檔案包內容" extra="CAD 檔的 PDF 由 CAD Worker 轉出；唯讀帳號只能拿 PDF">
            <Select options={Object.entries(TRANSMITTAL_FORMATS).map(([value, label]) => ({ value, label }))} />
          </Form.Item>
        </Col>
        <Col xs={24} md={12}>
          <Form.Item label="PDF 加發圖浮水印" extra="中央印用途字樣，頁尾印收件單位與單號">
            <Space>
              <Form.Item name="stamp" valuePropName="checked" noStyle>
                <Switch />
              </Form.Item>
            </Space>
          </Form.Item>
        </Col>
      </Row>
      <Form.Item name="note" label="說明">
        <Input.TextArea rows={2} />
      </Form.Item>
      <RecipientModal
        open={adding}
        onClose={() => setAdding(false)}
        onSaved={(r) => {
          setAdding(false);
          loadRecipients().then(() => form.setFieldValue("recipient_id", r.id));
        }}
      />
    </Form>
  );
}
