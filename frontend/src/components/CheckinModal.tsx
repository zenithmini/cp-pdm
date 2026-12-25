"use client";

import { InboxOutlined } from "@ant-design/icons";
import { App, Checkbox, Form, Input, Modal, Upload } from "antd";
import type { UploadFile } from "antd";
import { useState } from "react";
import FilenameWarning from "./FilenameWarning";
import { api, type Doc, type Version } from "@/lib/api";

export default function CheckinModal({ doc, open, onClose, onDone }: { doc: Doc; open: boolean; onClose: () => void; onDone: (v: Version) => void }) {
  const [form] = Form.useForm();
  const { message } = App.useApp();
  const [files, setFiles] = useState<UploadFile[]>([]);
  const [saving, setSaving] = useState(false);

  async function submit() {
    const values = await form.validateFields();
    const file = files[0]?.originFileObj;
    if (!file) {
      message.warning("請選擇要簽入的檔案");
      return;
    }
    const body = new FormData();
    body.append("file", file);
    body.append("comment", values.comment);
    body.append("keep_checked_out", values.keep ? "true" : "false");
    setSaving(true);
    try {
      const v = await api<Version>(`/api/documents/${doc.id}/checkin`, { method: "POST", body });
      message.success(`已簽入 ${v.label}`);
      form.resetFields();
      setFiles([]);
      onDone(v);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal title={`簽入 ${doc.doc_number}`} open={open} onCancel={onClose} onOk={submit} okText="簽入" confirmLoading={saving} destroyOnHidden>
      <Form form={form} layout="vertical">
        <Form.Item label="新版檔案" required>
          <Upload.Dragger
            fileList={files}
            maxCount={1}
            beforeUpload={(f) => {
              setFiles([{ uid: f.uid, name: f.name, originFileObj: f } as UploadFile]);
              return false;
            }}
            onRemove={() => setFiles([])}
          >
            <p className="ant-upload-drag-icon">
              <InboxOutlined />
            </p>
            <p>點選或拖曳檔案到這裡</p>
          </Upload.Dragger>
        </Form.Item>
        <FilenameWarning
          filename={files[0]?.name}
          number={doc.doc_number}
          docType={doc.doc_type}
          hint="如果是改版，請先取消簽出，等目前版次發行後按「開新版次」，再簽入新檔名。確定沒有選錯檔案，也可以直接簽入。"
        />
        <Form.Item name="comment" label="變更說明" rules={[{ required: true, message: "請說明這次修改了什麼" }]}>
          <Input.TextArea rows={3} />
        </Form.Item>
        <Form.Item name="keep" valuePropName="checked">
          <Checkbox>簽入後保持簽出（繼續編輯）</Checkbox>
        </Form.Item>
      </Form>
    </Modal>
  );
}
