"use client";

import { PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Form, Input, Modal, Select, Switch, Table, Tag } from "antd";
import { useCallback, useEffect, useState } from "react";
import { api, ROLES, type Role, type User } from "@/lib/api";
import { useCurrentUser } from "@/lib/session";

export default function UsersPage() {
  const me = useCurrentUser();
  const { message } = App.useApp();
  const [users, setUsers] = useState<User[]>([]);
  const [editing, setEditing] = useState<User | "new" | null>(null);
  const [form] = Form.useForm();

  const load = useCallback(async () => setUsers(await api("/api/users")), []);
  useEffect(() => {
    load();
  }, [load]);

  if (me.role !== "admin") return <Card>只有管理員可以管理使用者。</Card>;

  async function save() {
    const v = await form.validateFields();
    try {
      if (editing === "new") {
        await api("/api/users", { method: "POST", json: v });
      } else if (editing) {
        const body: Record<string, unknown> = {
          display_name: v.display_name,
          email: v.email ?? "",
          role: v.role,
          is_active: v.is_active,
        };
        if (v.password) body.password = v.password;
        await api(`/api/users/${editing.id}`, { method: "PATCH", json: body });
      }
      message.success("已儲存");
      setEditing(null);
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  const roleOptions = Object.entries(ROLES).map(([value, label]) => ({ value, label }));

  return (
    <Card
      title="使用者管理"
      extra={
        <Button
          icon={<PlusOutlined />}
          onClick={() => {
            form.resetFields();
            setEditing("new");
          }}
        >
          新增使用者
        </Button>
      }
    >
      <Table<User>
        rowKey="id"
        dataSource={users}
        pagination={false}
        onRow={(u) => ({
          onClick: () => {
            form.setFieldsValue({ ...u, password: "" });
            setEditing(u);
          },
          style: { cursor: "pointer" },
        })}
        columns={[
          { title: "帳號", dataIndex: "username" },
          { title: "姓名", dataIndex: "display_name" },
          { title: "Email", dataIndex: "email", render: (e) => e || "—" },
          { title: "角色", dataIndex: "role", render: (r: Role) => ROLES[r] },
          { title: "狀態", dataIndex: "is_active", render: (a) => (a ? <Tag color="green">啟用</Tag> : <Tag>停用</Tag>) },
        ]}
      />
      <Modal title={editing === "new" ? "新增使用者" : "編輯使用者"} open={!!editing} onOk={save} onCancel={() => setEditing(null)} forceRender>
        <Form form={form} layout="vertical" initialValues={{ role: "engineer", is_active: true, email: "" }}>
          <Form.Item name="username" label="帳號" rules={[{ required: true, pattern: /^[A-Za-z0-9_.-]{2,}$/, message: "英數字，至少 2 個字" }]}>
            <Input disabled={editing !== "new"} />
          </Form.Item>
          <Form.Item name="display_name" label="姓名" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item name="email" label="Email" extra="審核通知會寄到這裡（需要系統設定 SMTP）" rules={[{ type: "email", message: "Email 格式不正確" }]}>
            <Input />
          </Form.Item>
          <Form.Item
            name="password"
            label={editing === "new" ? "密碼" : "新密碼（不改請留空）"}
            rules={[{ required: editing === "new", min: 8, message: "至少 8 個字元" }]}
          >
            <Input.Password autoComplete="new-password" />
          </Form.Item>
          <Form.Item name="role" label="角色">
            <Select options={roleOptions} />
          </Form.Item>
          {editing !== "new" && (
            <Form.Item name="is_active" label="啟用" valuePropName="checked">
              <Switch />
            </Form.Item>
          )}
        </Form>
      </Modal>
    </Card>
  );
}
