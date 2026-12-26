"use client";

import { PlusOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Form, Input, Modal, Popconfirm, Select, Space, Table, Tag, Typography } from "antd";
import { useCallback, useEffect, useState } from "react";
import PermissionEditor from "@/components/PermissionEditor";
import { api, type Group, type ModuleKey, type PermissionModules, type User } from "@/lib/api";

export default function GroupsPage() {
  const { message } = App.useApp();
  const [groups, setGroups] = useState<Group[]>([]);
  const [users, setUsers] = useState<User[]>([]);
  const [editing, setEditing] = useState<Group | "new" | null>(null);
  const [form] = Form.useForm();
  const [ldap, setLdap] = useState(false);
  const [meta, setMeta] = useState<PermissionModules | null>(null);
  const mapped = (Form.useWatch("ldap_group", form) ?? "").trim() !== "";

  const load = useCallback(async () => {
    const [g, u] = await Promise.all([api<Group[]>("/api/groups"), api<User[]>("/api/users")]);
    setGroups(g);
    setUsers(u);
  }, []);
  useEffect(() => {
    load();
    api<PermissionModules>("/api/groups/modules").then(setMeta).catch((e) => message.error(e.message));
    api<{ ldap_enabled: boolean }>("/api/auth/config").then((c) => setLdap(c.ldap_enabled));
  }, [load, message]);

  async function save() {
    const v = await form.validateFields();
    const json = {
      name: v.name,
      description: v.description ?? "",
      member_ids: v.member_ids ?? [],
      ldap_group: (v.ldap_group ?? "").trim() || null,
      ...(meta ? { permissions: v.permissions ?? {} } : {}),
    };
    try {
      if (editing === "new") await api("/api/groups", { method: "POST", json });
      else if (editing) await api(`/api/groups/${editing.id}`, { method: "PUT", json });
      message.success("已儲存");
      setEditing(null);
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function remove(g: Group) {
    try {
      await api(`/api/groups/${g.id}`, { method: "DELETE" });
      message.success("已刪除");
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  return (
    <Card
      title="群組／職務"
      extra={
        <Button
          type="primary"
          icon={<PlusOutlined />}
          onClick={() => {
            form.resetFields();
            setEditing("new");
          }}
        >
          新增群組
        </Button>
      }
    >
      <Typography.Paragraph type="secondary">
        審核流程的每一關指定群組（例如設計主管、品保）。人員異動時只要調整群組成員，不用改流程；啟用 AD 登入時，群組也可以對應 AD 群組自動同步成員。
        有設定模組權限的群組就是「職務」：成員只能使用職務範圍內的功能，一人有多個職務時取最高等級，管理員不受限制。沒有設定權限的群組只用於審核流程。
      </Typography.Paragraph>
      <Table<Group>
        rowKey="id"
        dataSource={groups}
        pagination={false}
        columns={[
          {
            title: "群組",
            dataIndex: "name",
            width: 180,
            render: (n, g) => (
              <Space direction="vertical" size={0}>
                <span>{n}</span>
                {g.ldap_group && (
                  <Tag color="blue" title={g.ldap_group}>
                    AD 同步
                  </Tag>
                )}
              </Space>
            ),
          },
          { title: "說明", dataIndex: "description", width: 180 },
          {
            title: "職務權限",
            render: (_, g) => {
              const ks = Object.keys(g.permissions) as ModuleKey[];
              if (!ks.length || !meta) return <Typography.Text type="secondary">只用於審核流程</Typography.Text>;
              return (
                <Space direction="vertical" size={2} data-testid={`group-perms-${g.id}`}>
                  {meta.levels
                    .filter((l) => l.key !== "none")
                    .reverse()
                    .map((l) => ({ l, names: meta.modules.filter((m) => g.permissions[m.key] === l.key).map((m) => m.label) }))
                    .filter((x) => x.names.length)
                    .map(({ l, names }) => (
                      <span key={l.key}>
                        <Tag color={l.key === "manage" ? "orange" : l.key === "edit" ? "green" : "default"}>{l.label}</Tag>
                        {names.join("、")}
                      </span>
                    ))}
                </Space>
              );
            },
          },
          {
            title: "成員",
            render: (_, g) =>
              g.members.length ? (
                <Space wrap size={4}>
                  {g.members.map((m) => (
                    <Tag key={m.id}>{m.display_name}</Tag>
                  ))}
                </Space>
              ) : (
                <Typography.Text type="danger">沒有成員</Typography.Text>
              ),
          },
          {
            title: "",
            width: 140,
            render: (_, g) => (
              <Space size={0}>
                <Button
                  type="link"
                  size="small"
                  onClick={() => {
                    form.setFieldsValue({ ...g, member_ids: g.members.map((m) => m.id) });
                    setEditing(g);
                  }}
                >
                  編輯
                </Button>
                <Popconfirm title={`刪除群組「${g.name}」？`} onConfirm={() => remove(g)}>
                  <Button type="link" size="small" danger>
                    刪除
                  </Button>
                </Popconfirm>
              </Space>
            ),
          },
        ]}
      />
      <Modal title={editing === "new" ? "新增群組" : "編輯群組"} open={!!editing} onOk={save} onCancel={() => setEditing(null)} destroyOnHidden width={720} style={{ top: 24 }}>
        <Form form={form} layout="vertical">
          <Form.Item name="name" label="名稱" rules={[{ required: true, message: "請輸入名稱" }]}>
            <Input placeholder="例：設計主管、品保" />
          </Form.Item>
          <Form.Item name="description" label="說明">
            <Input />
          </Form.Item>
          {ldap && (
            <Form.Item
              name="ldap_group"
              label="對應 AD 群組（選填）"
              extra="填 AD 群組的 DN，例：CN=QA-Team,OU=Groups,DC=company,DC=local。設定後成員由 AD 自動同步（登入時與每天一次），不能手動修改。"
            >
              <Input allowClear placeholder="不填＝手動管理成員" />
            </Form.Item>
          )}
          <Form.Item name="member_ids" label="成員" extra={mapped ? "由 AD 群組同步" : undefined}>
            <Select
              disabled={mapped}
              mode="multiple"
              optionFilterProp="label"
              options={users
                .filter((u) => u.is_active)
                .map((u) => ({ value: u.id, label: `${u.display_name}（${u.username}）` }))}
            />
          </Form.Item>
          {meta && (
            <Form.Item name="permissions" label="職務權限" extra="檢視者角色的帳號就算給「可編輯」也只能看；「可管理」目前和「可編輯」相同，之後的新模組會用到。">
              <PermissionEditor meta={meta} />
            </Form.Item>
          )}
          <Alert type="info" showIcon message="全部選「不可看」時，這個群組只用於審核流程，成員仍然需要另外指定職務。" />
        </Form>
      </Modal>
    </Card>
  );
}
