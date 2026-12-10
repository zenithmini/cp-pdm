"use client";

import { App, Checkbox, Col, DatePicker, Form, Input, Modal, Row, Select } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import { useEffect, useState } from "react";
import DocPicker from "@/components/DocPicker";
import { api, DOC_TYPES, type Deliverable, type DocType, type User } from "@/lib/api";

interface FormValues {
  title: string;
  doc_number?: string;
  doc_type?: DocType | null;
  milestone?: string;
  owner_id?: number | null;
  start_date?: Dayjs | null;
  due_date?: Dayjs | null;
  document_ids?: number[];
  waived?: boolean;
  note?: string;
}

/** 交付項目新增／編輯視窗：交付清單與時程分頁共用。 */
export default function DeliverableEditModal({
  projectId,
  editing,
  users,
  milestones,
  onClose,
  onSaved,
}: {
  projectId: number;
  editing: Deliverable | "new" | null;
  users: User[];
  milestones: string[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const { message } = App.useApp();
  const [form] = Form.useForm<FormValues>();
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!editing) return;
    form.resetFields();
    if (editing !== "new")
      form.setFieldsValue({
        title: editing.title,
        doc_number: editing.doc_number,
        doc_type: editing.doc_type,
        milestone: editing.milestone,
        owner_id: editing.owner?.id ?? null,
        start_date: editing.start_date ? dayjs(editing.start_date) : null,
        due_date: editing.due_date ? dayjs(editing.due_date) : null,
        document_ids: editing.document ? [editing.document.id] : [],
        waived: editing.waived,
        note: editing.note,
      });
  }, [editing, form]);

  async function save() {
    const v = await form.validateFields();
    const body = {
      title: v.title,
      doc_number: v.doc_number ?? "",
      doc_type: v.doc_type ?? null,
      milestone: v.milestone ?? "",
      owner_id: v.owner_id ?? null,
      start_date: v.start_date ? v.start_date.format("YYYY-MM-DD") : null,
      due_date: v.due_date ? v.due_date.format("YYYY-MM-DD") : null,
      document_id: v.document_ids?.[v.document_ids.length - 1] ?? null,
      waived: !!v.waived,
      note: v.note ?? "",
    };
    setSaving(true);
    try {
      if (editing === "new") await api(`/api/projects/${projectId}/deliverables`, { method: "POST", json: body });
      else if (editing) await api(`/api/deliverables/${editing.id}`, { method: "PUT", json: body });
      message.success("已儲存");
      onClose();
      onSaved();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal
      title={editing === "new" ? "新增交付項目" : "編輯交付項目"}
      open={!!editing}
      onOk={save}
      confirmLoading={saving}
      onCancel={onClose}
      width={620}
      destroyOnClose
    >
      <Form form={form} layout="vertical" preserve={false}>
        <Row gutter={12}>
          <Col span={12}>
            <Form.Item name="doc_number" label="預定編號" extra="文件建立後依編號自動連結">
              <Input placeholder="例如 RSH320AB0000" />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="doc_type" label="類型" extra="不填時依編號找任何類型">
              <Select allowClear options={Object.entries(DOC_TYPES).map(([value, label]) => ({ value, label }))} />
            </Form.Item>
          </Col>
        </Row>
        <Form.Item name="title" label="名稱" rules={[{ required: true, message: "請輸入名稱" }]}>
          <Input />
        </Form.Item>
        <Row gutter={12}>
          <Col span={12}>
            <Form.Item name="milestone" label="階段">
              <Select
                showSearch
                allowClear
                options={milestones.filter(Boolean).map((m) => ({ value: m, label: m }))}
                onSearch={(t) => form.setFieldValue("milestone", t)}
                placeholder="例如 細部設計"
              />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="owner_id" label="負責人">
              <Select allowClear showSearch optionFilterProp="label" options={users.map((u) => ({ value: u.id, label: u.display_name }))} />
            </Form.Item>
          </Col>
        </Row>
        <Row gutter={12}>
          <Col span={12}>
            <Form.Item name="start_date" label="開始日期" extra="時程圖用；不填只在預定日畫標記">
              <DatePicker style={{ width: "100%" }} />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item
              name="due_date"
              label="預定日期"
              dependencies={["start_date"]}
              rules={[
                ({ getFieldValue }) => ({
                  validator(_, v: Dayjs | null) {
                    const s: Dayjs | null = getFieldValue("start_date");
                    if (s && v && s.isAfter(v, "day")) return Promise.reject(new Error("預定日期不能早於開始日期"));
                    return Promise.resolve();
                  },
                }),
              ]}
            >
              <DatePicker style={{ width: "100%" }} />
            </Form.Item>
          </Col>
        </Row>
        <Form.Item name="document_ids" label="連結文件" extra="通常自動連結；編號不同時可以手動選">
          <DocPicker
            initial={
              editing && editing !== "new" && editing.document
                ? [{ id: editing.document.id, doc_number: editing.document.number, title: editing.document.title } as never]
                : []
            }
          />
        </Form.Item>
        <Form.Item name="note" label="備註">
          <Input.TextArea rows={2} />
        </Form.Item>
        <Form.Item name="waived" valuePropName="checked">
          <Checkbox>不需交付（不計入完成率與逾期）</Checkbox>
        </Form.Item>
      </Form>
    </Modal>
  );
}
