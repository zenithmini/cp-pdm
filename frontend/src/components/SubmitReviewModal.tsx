"use client";

import { App, Form, Input, List, Modal, Tag } from "antd";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { api, DOC_TYPES, type Review } from "@/lib/api";

export interface SubmitDoc {
  id: number;
  doc_number: string;
  title: string;
  doc_type: keyof typeof DOC_TYPES;
  version: string;
}

/** 送審文件發行：可以一次送多份。 */
export default function SubmitReviewModal({
  docs,
  open,
  onClose,
}: {
  docs: SubmitDoc[];
  open: boolean;
  onClose: () => void;
}) {
  const router = useRouter();
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [saving, setSaving] = useState(false);

  async function submit() {
    const v = await form.validateFields();
    setSaving(true);
    try {
      const r = await api<Review>("/api/reviews", {
        method: "POST",
        json: { document_ids: docs.map((d) => d.id), title: v.title ?? "", comment: v.comment ?? "" },
      });
      message.success(`已送審：${r.number}，目前在「${r.current_step_name}」`);
      form.resetFields();
      onClose();
      router.push(`/reviews/${r.id}`);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal title="送審發行" open={open} onOk={submit} okText="送出" confirmLoading={saving} onCancel={onClose} destroyOnHidden>
      <List
        size="small"
        bordered
        style={{ marginBottom: 16 }}
        dataSource={docs}
        renderItem={(d) => (
          <List.Item>
            <span>
              <strong>{d.doc_number}</strong> {d.title}
            </span>
            <span>
              <Tag>{DOC_TYPES[d.doc_type]}</Tag>
              <Tag color="blue">{d.version}</Tag>
            </span>
          </List.Item>
        )}
      />
      <Form form={form} layout="vertical">
        <Form.Item name="title" label="審核單標題" extra="留空則用第一份文件的圖號與名稱">
          <Input maxLength={255} />
        </Form.Item>
        <Form.Item name="comment" label="送審說明">
          <Input.TextArea rows={3} placeholder="例如：修改內容、注意事項" />
        </Form.Item>
      </Form>
      <div style={{ color: "#888", fontSize: 12 }}>送審後文件會鎖定，直到審核通過（自動發行）、退回或撤回。</div>
    </Modal>
  );
}
