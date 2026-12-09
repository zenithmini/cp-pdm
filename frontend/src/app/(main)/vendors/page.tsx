"use client";

import { PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Form, Input, Modal, Switch, Table, Tag } from "antd";
import { useCallback, useEffect, useState } from "react";
import { api, type Vendor } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

export default function VendorsPage() {
  const user = useCurrentUser();
  const { message } = App.useApp();
  const [vendors, setVendors] = useState<Vendor[]>([]);
  const [editing, setEditing] = useState<Vendor | "new" | null>(null);
  const [form] = Form.useForm();
  const editable = canEdit(user);

  const load = useCallback(async () => setVendors(await api("/api/vendors")), []);
  useEffect(() => {
    load();
  }, [load]);

  async function save() {
    const v = await form.validateFields();
    try {
      if (editing === "new") await api("/api/vendors", { method: "POST", json: v });
      else if (editing) await api(`/api/vendors/${editing.id}`, { method: "PUT", json: v });
      message.success("已儲存");
      setEditing(null);
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  return (
    <Card
      title="供應商"
      extra={
        editable && (
          <Button
            icon={<PlusOutlined />}
            onClick={() => {
              form.resetFields();
              setEditing("new");
            }}
          >
            新增供應商
          </Button>
        )
      }
    >
      <Table<Vendor>
        rowKey="id"
        dataSource={vendors}
        pagination={{ pageSize: 50 }}
        onRow={(v) =>
          editable
            ? {
                onClick: () => {
                  form.setFieldsValue(v);
                  setEditing(v);
                },
                style: { cursor: "pointer" },
              }
            : {}
        }
        columns={[
          { title: "代號", dataIndex: "code", width: 120 },
          { title: "名稱", dataIndex: "name" },
          { title: "聯絡人", dataIndex: "contact", width: 120 },
          { title: "電話", dataIndex: "phone", width: 150 },
          { title: "Email", dataIndex: "email" },
          { title: "狀態", dataIndex: "is_active", width: 90, render: (a) => (a ? <Tag color="green">往來中</Tag> : <Tag>停用</Tag>) },
        ]}
      />
      <Modal title={editing === "new" ? "新增供應商" : "編輯供應商"} open={!!editing} onOk={save} onCancel={() => setEditing(null)} forceRender>
        <Form form={form} layout="vertical" initialValues={{ is_active: true }}>
          <Form.Item name="code" label="代號" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item name="name" label="名稱" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item name="contact" label="聯絡人" initialValue="">
            <Input />
          </Form.Item>
          <Form.Item name="phone" label="電話" initialValue="">
            <Input />
          </Form.Item>
          <Form.Item name="email" label="Email" initialValue="">
            <Input />
          </Form.Item>
          <Form.Item name="website" label="網站" initialValue="">
            <Input />
          </Form.Item>
          <Form.Item name="notes" label="備註" initialValue="">
            <Input.TextArea rows={2} />
          </Form.Item>
          <Form.Item name="is_active" label="往來中" valuePropName="checked">
            <Switch />
          </Form.Item>
        </Form>
      </Modal>
    </Card>
  );
}
