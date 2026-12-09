"use client";

import { PlusOutlined, SyncOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Form, Input, Modal, Popconfirm, Select, Space, Switch, Table, Tag } from "antd";
import dayjs from "dayjs";
import { useCallback, useEffect, useState } from "react";
import { api, ROLES, type Role, type User } from "@/lib/api";
import { useCurrentUser } from "@/lib/session";

export default function UsersPage() {
  const me = useCurrentUser();
  const { message } = App.useApp();
  const [users, setUsers] = useState<User[]>([]);
  const [editing, setEditing] = useState<User | "new" | null>(null);
  const [form] = Form.useForm();
  const [ldap, setLdap] = useState(false);
  const [syncing, setSyncing] = useState(false);

  const load = useCallback(async () => setUsers(await api("/api/users")), []);
  useEffect(() => {
    load();
    api<{ ldap_enabled: boolean }>("/api/auth/config").then((c) => setLdap(c.ldap_enabled));
  }, [load]);
  const current = editing && editing !== "new" ? editing : null;
  const isLdap = current?.auth_source === "ldap";
  const syncedAt = current?.synced_at;

  async function syncNow() {
    setSyncing(true);
    try {
      const r = await api<{ created: number; updated: number; disabled: number; errors: string[] }>("/api/system/ldap-sync", { method: "POST" });
      message.success(`同步完成：新增 ${r.created}、更新 ${r.updated}、停用 ${r.disabled} 人${r.errors.length ? `，${r.errors.length} 筆錯誤` : ""}`);
      load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSyncing(false);
    }
  }

  async function useLdap(u: User) {
    try {
      await api(`/api/users/${u.id}/use-ldap`, { method: "POST" });
      message.success(`${u.username} 已改用 AD 登入，原本的 PDM 密碼失效`);
      setEditing(null);
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  if (me.role !== "admin") return <Card>只有管理員可以管理使用者。</Card>;

  async function save() {
    const v = await form.validateFields();
    try {
      if (editing === "new") {
        await api("/api/users", { method: "POST", json: v });
      } else if (editing && editing.auth_source === "ldap") {
        await api(`/api/users/${editing.id}`, { method: "PATCH", json: { is_active: v.is_active } });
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
        <Space>
          {ldap && (
            <Button icon={<SyncOutlined />} loading={syncing} onClick={syncNow}>
              立即同步 AD
            </Button>
          )}
        <Button
          icon={<PlusOutlined />}
          onClick={() => {
            form.resetFields();
            setEditing("new");
          }}
        >
          {ldap ? "新增本機帳號" : "新增使用者"}
        </Button>
        </Space>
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
          {
            title: "來源",
            dataIndex: "auth_source",
            render: (a: string, u) =>
              a === "ldap" ? (
                <Tag color="blue" title={u.synced_at ? `最後同步 ${dayjs(u.synced_at).format("YYYY-MM-DD HH:mm")}` : undefined}>
                  AD
                </Tag>
              ) : (
                <Tag>本機</Tag>
              ),
          },
          { title: "狀態", dataIndex: "is_active", render: (a) => (a ? <Tag color="green">啟用</Tag> : <Tag>停用</Tag>) },
        ]}
      />
      <Modal title={editing === "new" ? "新增使用者" : "編輯使用者"} open={!!editing} onOk={save} onCancel={() => setEditing(null)} forceRender>
        {isLdap && (
          <Alert
            type="info"
            showIcon
            style={{ marginBottom: 16 }}
            message="AD 帳號：姓名、Email、密碼由 AD 管理，角色依 AD 的 PDM 群組決定"
            description={`這裡只能停用；停用後即使 AD 帳號仍有效也不能登入。${
              syncedAt ? `最後同步：${dayjs(syncedAt).format("YYYY-MM-DD HH:mm")}` : ""
            }`}
          />
        )}
        {ldap && editing && editing !== "new" && editing.auth_source !== "ldap" && editing.id !== me.id && (
          <Alert
            type="warning"
            style={{ marginBottom: 16 }}
            message="這是 PDM 本機帳號"
            action={
              <Popconfirm
                title={`把 ${editing.username} 改成用 AD 登入？`}
                description="帳號名稱必須與 AD 登入名稱相同；改完後原本的 PDM 密碼失效"
                onConfirm={() => useLdap(editing)}
              >
                <Button size="small">改用 AD 登入</Button>
              </Popconfirm>
            }
          />
        )}
        <Form form={form} layout="vertical" initialValues={{ role: "engineer", is_active: true, email: "" }}>
          <Form.Item name="username" label="帳號" rules={[{ required: true, pattern: /^[A-Za-z0-9_.-]{2,}$/, message: "英數字，至少 2 個字" }]}>
            <Input disabled={editing !== "new"} />
          </Form.Item>
          <Form.Item name="display_name" label="姓名" rules={[{ required: true }]}>
            <Input disabled={isLdap} />
          </Form.Item>
          <Form.Item name="email" label="Email" extra="審核通知會寄到這裡（需要系統設定 SMTP）" rules={[{ type: "email", message: "Email 格式不正確" }]}>
            <Input disabled={isLdap} />
          </Form.Item>
          {!isLdap && (
            <Form.Item
              name="password"
              label={editing === "new" ? "密碼" : "新密碼（不改請留空）"}
              rules={[{ required: editing === "new", min: 8, message: "至少 8 個字元" }]}
            >
              <Input.Password autoComplete="new-password" />
            </Form.Item>
          )}
          <Form.Item name="role" label="角色" extra={isLdap ? "由 AD 群組決定" : undefined}>
            <Select options={roleOptions} disabled={isLdap} />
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
