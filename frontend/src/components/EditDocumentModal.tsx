"use client";

import { App, Form, Input, Modal, Select } from "antd";
import { useState } from "react";
import ProjectSelect from "@/components/ProjectSelect";
import { api, DOC_TYPES, type Category, type Doc, type Project } from "@/lib/api";
import AttributesInput, { attrsToObject, objectToAttrs } from "./AttributesInput";

interface Props {
  doc: Doc;
  open: boolean;
  projects: Project[];
  categories: Category[];
  onClose: () => void;
  onSaved: (doc: Doc) => void;
}

export default function EditDocumentModal({ doc, open, projects, categories, onClose, onSaved }: Props) {
  const [form] = Form.useForm();
  const { message } = App.useApp();
  const [saving, setSaving] = useState(false);

  async function submit() {
    const v = await form.validateFields();
    setSaving(true);
    try {
      const saved = await api<Doc>(`/api/documents/${doc.id}`, {
        method: "PATCH",
        json: {
          title: v.title,
          doc_type: v.doc_type,
          description: v.description ?? "",
          project_id: v.project_id ?? null,
          category_id: v.category_id ?? null,
          attributes: attrsToObject(v.attrs),
        },
      });
      message.success("已儲存");
      onSaved(saved);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal title="編輯文件資料" open={open} onCancel={onClose} onOk={submit} confirmLoading={saving} width={640} destroyOnHidden>
      <Form
        form={form}
        layout="vertical"
        preserve={false}
        initialValues={{
          title: doc.title,
          doc_type: doc.doc_type,
          description: doc.description,
          project_id: doc.project?.id,
          category_id: doc.category?.id,
          attrs: objectToAttrs(doc.attributes),
        }}
      >
        <Form.Item name="title" label="名稱" rules={[{ required: true }]}>
          <Input />
        </Form.Item>
        <Form.Item name="doc_type" label="類型">
          <Select options={Object.entries(DOC_TYPES).map(([value, label]) => ({ value, label }))} />
        </Form.Item>
        <Form.Item name="project_id" label="專案">
          <ProjectSelect projects={projects} allowClear />
        </Form.Item>
        <Form.Item name="category_id" label="分類">
          <Select allowClear options={categories.map((c) => ({ value: c.id, label: c.name }))} />
        </Form.Item>
        <Form.Item name="description" label="說明">
          <Input.TextArea rows={2} />
        </Form.Item>
        <Form.Item label="自訂屬性">
          <AttributesInput />
        </Form.Item>
      </Form>
    </Modal>
  );
}
