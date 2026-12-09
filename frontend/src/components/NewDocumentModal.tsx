"use client";

import { InboxOutlined } from "@ant-design/icons";
import { App, Form, Input, Modal, Select, Upload } from "antd";
import type { UploadFile } from "antd";
import { useState } from "react";
import { api, DOC_TYPES, type Category, type Doc, type DocType, type Project } from "@/lib/api";
import AttributesInput, { attrsToObject } from "./AttributesInput";

interface Props {
  open: boolean;
  projects: Project[];
  categories: Category[];
  onClose: () => void;
  onCreated: (doc: Doc) => void;
  defaultType?: DocType;
}

export default function NewDocumentModal({ open, projects, categories, onClose, onCreated, defaultType }: Props) {
  const [form] = Form.useForm();
  const { message } = App.useApp();
  const [files, setFiles] = useState<UploadFile[]>([]);
  const [saving, setSaving] = useState(false);

  async function submit() {
    const values = await form.validateFields();
    const file = files[0]?.originFileObj;
    if (!file) {
      message.warning("請選擇檔案");
      return;
    }
    const body = new FormData();
    body.append("file", file);
    body.append("title", values.title);
    body.append("doc_type", values.doc_type);
    body.append("description", values.description ?? "");
    body.append("comment", values.comment ?? "");
    body.append("doc_number", values.doc_number ?? "");
    body.append("attributes", JSON.stringify(attrsToObject(values.attrs)));
    if (values.project_id) body.append("project_id", String(values.project_id));
    if (values.category_id) body.append("category_id", String(values.category_id));
    setSaving(true);
    try {
      const doc = await api<Doc>("/api/documents", { method: "POST", body });
      message.success(`已建立 ${doc.doc_number}（${doc.latest_version?.label}）`);
      form.resetFields();
      setFiles([]);
      onCreated(doc);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal title="新增文件" open={open} onCancel={onClose} onOk={submit} okText="上傳" confirmLoading={saving} width={640} destroyOnHidden>
      <Form form={form} layout="vertical" initialValues={{ doc_type: defaultType ?? "model_3d" }}>
        <Form.Item label="檔案" required>
          <Upload.Dragger
            fileList={files}
            beforeUpload={(f) => {
              setFiles([{ uid: f.uid, name: f.name, originFileObj: f } as UploadFile]);
              if (!form.getFieldValue("title")) form.setFieldValue("title", f.name.replace(/\.[^.]+$/, ""));
              return false;
            }}
            onRemove={() => setFiles([])}
            maxCount={1}
          >
            <p className="ant-upload-drag-icon">
              <InboxOutlined />
            </p>
            <p>點擊或拖曳檔案到這裡</p>
            <p style={{ color: "#888" }}>支援 SolidWorks、Inventor、DWG、STEP、STL、glTF、PDF、Office、圖片等</p>
          </Upload.Dragger>
        </Form.Item>
        <Form.Item
          name="doc_number"
          label="文件編號"
          extra="依公司現有編碼規則填寫；圖面與 3D 請填完整圖號，末兩碼是版次（RSH320AB0003 = 03 版）。留空由系統自動編號"
        >
          <Input placeholder="例：RSH320AB0000" />
        </Form.Item>
        <Form.Item name="title" label="名稱" rules={[{ required: true, message: "請輸入名稱" }]}>
          <Input />
        </Form.Item>
        <Form.Item name="doc_type" label="類型" rules={[{ required: true }]}>
          <Select options={Object.entries(DOC_TYPES).map(([value, label]) => ({ value, label }))} />
        </Form.Item>
        <Form.Item name="project_id" label="專案">
          <Select allowClear options={projects.map((p) => ({ value: p.id, label: `${p.code} ${p.name}` }))} />
        </Form.Item>
        <Form.Item name="category_id" label="分類">
          <Select allowClear options={categories.map((c) => ({ value: c.id, label: c.name }))} />
        </Form.Item>
        <Form.Item name="description" label="說明">
          <Input.TextArea rows={2} />
        </Form.Item>
        <Form.Item name="comment" label="版本備註">
          <Input placeholder="預設為「初版」" />
        </Form.Item>
        <Form.Item label="自訂屬性">
          <AttributesInput />
        </Form.Item>
      </Form>
    </Modal>
  );
}
