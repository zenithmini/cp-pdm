"use client";

import { ArrowDownOutlined, ArrowUpOutlined, DeleteOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Checkbox, Form, Input, Modal, Popconfirm, Select, Space, Steps, Table, Tag, Typography } from "antd";
import { useCallback, useEffect, useState } from "react";
import { api, STEP_MODES, type Group, type WorkflowTemplate } from "@/lib/api";

export default function WorkflowsPage() {
  const { message } = App.useApp();
  const [templates, setTemplates] = useState<WorkflowTemplate[]>([]);
  const [groups, setGroups] = useState<Group[]>([]);
  const [editing, setEditing] = useState<WorkflowTemplate | "new" | null>(null);
  const [form] = Form.useForm();

  const load = useCallback(async () => {
    const [t, g] = await Promise.all([api<WorkflowTemplate[]>("/api/workflows"), api<Group[]>("/api/groups")]);
    setTemplates(t);
    setGroups(g);
  }, []);
  useEffect(() => {
    load();
  }, [load]);

  function open(t: WorkflowTemplate | "new") {
    form.resetFields();
    if (t === "new") form.setFieldsValue({ is_default: false, steps: [{ name: "", mode: "any" }] });
    else
      form.setFieldsValue({
        name: t.name,
        description: t.description,
        is_default: t.is_default,
        steps: t.steps.map((s) => ({ name: s.name, group_id: s.group.id, mode: s.mode })),
      });
    setEditing(t);
  }

  async function save() {
    const v = await form.validateFields();
    const json = { name: v.name, description: v.description ?? "", is_default: !!v.is_default, steps: v.steps ?? [] };
    try {
      if (editing === "new") await api("/api/workflows", { method: "POST", json });
      else if (editing) await api(`/api/workflows/${editing.id}`, { method: "PUT", json });
      message.success("已儲存；進行中的審核單沿用送審當時的關卡");
      setEditing(null);
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function remove(t: WorkflowTemplate) {
    try {
      await api(`/api/workflows/${t.id}`, { method: "DELETE" });
      message.success("已刪除");
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  return (
    <Card
      title="審核流程範本"
      extra={
        <Button type="primary" icon={<PlusOutlined />} onClick={() => open("new")}>
          新增範本
        </Button>
      }
    >
      <Typography.Paragraph type="secondary">
        專案可以在「專案與分類」指定範本；沒有指定的專案使用預設範本。關卡依序進行，任何一關退回就整張退回。
      </Typography.Paragraph>
      <Table<WorkflowTemplate>
        rowKey="id"
        dataSource={templates}
        pagination={false}
        columns={[
          {
            title: "範本",
            width: 180,
            render: (_, t) => (
              <Space direction="vertical" size={0}>
                <Space size={4}>
                  <strong>{t.name}</strong>
                  {t.is_default && <Tag color="blue">預設</Tag>}
                </Space>
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  {t.description}
                </Typography.Text>
              </Space>
            ),
          },
          {
            title: "關卡",
            render: (_, t) => (
              <Steps
                size="small"
                progressDot
                current={t.steps.length}
                items={t.steps.map((s) => ({ title: s.name, description: `${s.group.name}・${STEP_MODES[s.mode]}` }))}
              />
            ),
          },
          { title: "指定的專案", width: 160, render: (_, t) => (t.projects.length ? t.projects.join("、") : "—") },
          {
            title: "",
            width: 120,
            render: (_, t) => (
              <Space size={0}>
                <Button type="link" size="small" onClick={() => open(t)}>
                  編輯
                </Button>
                {!t.is_default && (
                  <Popconfirm title={`刪除範本「${t.name}」？`} onConfirm={() => remove(t)}>
                    <Button type="link" size="small" danger>
                      刪除
                    </Button>
                  </Popconfirm>
                )}
              </Space>
            ),
          },
        ]}
      />

      <Modal
        title={editing === "new" ? "新增審核流程範本" : "編輯審核流程範本"}
        open={!!editing}
        onOk={save}
        onCancel={() => setEditing(null)}
        width={720}
        destroyOnHidden
      >
        <Form form={form} layout="vertical">
          <Form.Item name="name" label="名稱" rules={[{ required: true, message: "請輸入名稱" }]}>
            <Input />
          </Form.Item>
          <Form.Item name="description" label="說明">
            <Input />
          </Form.Item>
          <Form.Item name="is_default" valuePropName="checked">
            <Checkbox>設為預設範本（沒有指定流程的專案使用）</Checkbox>
          </Form.Item>
          <Typography.Text strong>關卡（依序進行）</Typography.Text>
          <Form.List
            name="steps"
            rules={[
              {
                validator: async (_, steps) => {
                  if (!steps || steps.length < 1) throw new Error("至少要有一關");
                },
              },
            ]}
          >
            {(fields, { add, remove, move }, { errors }) => (
              <>
                {fields.map((f, i) => (
                  <Space key={f.key} align="baseline" style={{ display: "flex", marginTop: 8 }}>
                    <Tag>{i + 1}</Tag>
                    <Form.Item name={[f.name, "name"]} rules={[{ required: true, message: "關卡名稱" }]} style={{ marginBottom: 0 }}>
                      <Input placeholder="關卡名稱，例：主管審核" aria-label={`第 ${i + 1} 關名稱`} style={{ width: 180 }} />
                    </Form.Item>
                    <Form.Item name={[f.name, "group_id"]} rules={[{ required: true, message: "請選群組" }]} style={{ marginBottom: 0 }}>
                      <Select
                        placeholder="審核群組"
                        aria-label={`第 ${i + 1} 關群組`}
                        style={{ width: 180 }}
                        options={groups.map((g) => ({ value: g.id, label: `${g.name}（${g.members.length} 人）` }))}
                      />
                    </Form.Item>
                    <Form.Item name={[f.name, "mode"]} initialValue="any" style={{ marginBottom: 0 }}>
                      <Select
                        aria-label={`第 ${i + 1} 關核准方式`}
                        style={{ width: 140 }}
                        options={Object.entries(STEP_MODES).map(([value, label]) => ({ value, label }))}
                      />
                    </Form.Item>
                    <Button size="small" icon={<ArrowUpOutlined />} disabled={i === 0} onClick={() => move(i, i - 1)} />
                    <Button size="small" icon={<ArrowDownOutlined />} disabled={i === fields.length - 1} onClick={() => move(i, i + 1)} />
                    <Button size="small" danger icon={<DeleteOutlined />} onClick={() => remove(f.name)} />
                  </Space>
                ))}
                <Button type="dashed" icon={<PlusOutlined />} style={{ marginTop: 12 }} onClick={() => add({ name: "", mode: "any" })}>
                  新增關卡
                </Button>
                <Form.ErrorList errors={errors} />
              </>
            )}
          </Form.List>
        </Form>
      </Modal>
    </Card>
  );
}
