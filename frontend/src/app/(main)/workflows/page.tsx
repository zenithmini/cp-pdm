"use client";

import { ArrowDownOutlined, ArrowUpOutlined, DeleteOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Checkbox, Form, Input, Modal, Popconfirm, Select, Space, Steps, Table, Tag, Typography } from "antd";
import { useCallback, useEffect, useState } from "react";
import {
  api,
  DOC_TYPES,
  REVIEW_KINDS,
  STEP_MODES,
  type Group,
  type Project,
  type StepCondition,
  type WorkflowStep,
  type WorkflowTemplate,
} from "@/lib/api";

const newStep = () => ({ name: "", groups: [{ mode: "any" }], condition: {} });

/** 關卡條件的文字說明，例如「僅 3D 模型・P-02」 */
function conditionText(c: StepCondition, projects: Project[]) {
  const parts = [
    c.kinds.map((k) => REVIEW_KINDS[k]).join("／"),
    c.doc_types.map((t) => DOC_TYPES[t]).join("／"),
    c.project_ids.map((id) => projects.find((p) => p.id === id)?.code ?? `#${id}`).join("／"),
    (c.attrs_filled ?? []).map((a) => `有填${a}`).join("、"),
    (c.attrs_empty ?? []).map((a) => `沒填${a}`).join("、"),
  ].filter(Boolean);
  return parts.length ? `僅 ${parts.join("・")}` : "";
}

function stepText(s: WorkflowStep) {
  return s.groups.map((g) => `${g.group.name}（${STEP_MODES[g.mode]}）`).join(" ＋ ");
}

export default function WorkflowsPage() {
  const { message } = App.useApp();
  const [templates, setTemplates] = useState<WorkflowTemplate[]>([]);
  const [groups, setGroups] = useState<Group[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [attrKeys, setAttrKeys] = useState<string[]>([]);
  const [editing, setEditing] = useState<WorkflowTemplate | "new" | null>(null);
  const [form] = Form.useForm();

  const load = useCallback(async () => {
    const [t, g, p] = await Promise.all([
      api<WorkflowTemplate[]>("/api/workflows"),
      api<Group[]>("/api/groups"),
      api<Project[]>("/api/projects"),
    ]);
    setTemplates(t);
    setGroups(g);
    setProjects(p);
    api<string[]>("/api/documents/attribute-keys")
      .then(setAttrKeys)
      .catch(() => {});
  }, []);
  useEffect(() => {
    load();
  }, [load]);

  function open(t: WorkflowTemplate | "new") {
    form.resetFields();
    if (t === "new") form.setFieldsValue({ is_default: false, steps: [newStep()] });
    else
      form.setFieldsValue({
        name: t.name,
        description: t.description,
        is_default: t.is_default,
        steps: t.steps.map((s) => ({
          name: s.name,
          groups: s.groups.map((g) => ({ group_id: g.group.id, mode: g.mode })),
          condition: s.condition,
        })),
      });
    setEditing(t);
  }

  async function save() {
    const v = await form.validateFields();
    const steps = (v.steps ?? []).map((s: { name: string; groups: unknown[]; condition?: Partial<StepCondition> }) => ({
      name: s.name,
      groups: s.groups,
      condition: {
        kinds: s.condition?.kinds ?? [],
        doc_types: s.condition?.doc_types ?? [],
        project_ids: s.condition?.project_ids ?? [],
        attrs_filled: s.condition?.attrs_filled ?? [],
        attrs_empty: s.condition?.attrs_empty ?? [],
      },
    }));
    const json = { name: v.name, description: v.description ?? "", is_default: !!v.is_default, steps };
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
        一關可以加入多個群組平行會簽（每個群組都通過才過關）；關卡也可以設定條件，例如只有 3D 模型或特定專案才需要這一關，不符合的送審會自動跳過。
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
                items={t.steps.map((s) => ({
                  title: s.name,
                  description: (
                    <>
                      <div>{stepText(s)}</div>
                      {conditionText(s.condition, projects) && <Tag color="orange">{conditionText(s.condition, projects)}</Tag>}
                    </>
                  ),
                }))}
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
        width={820}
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
                  <Card
                    key={f.key}
                    size="small"
                    style={{ marginTop: 8 }}
                    title={
                      <Space>
                        <Tag>{i + 1}</Tag>
                        <Form.Item name={[f.name, "name"]} rules={[{ required: true, message: "關卡名稱" }]} noStyle>
                          <Input placeholder="關卡名稱，例：主管審核" aria-label={`第 ${i + 1} 關名稱`} style={{ width: 220 }} />
                        </Form.Item>
                      </Space>
                    }
                    extra={
                      <Space size={4}>
                        <Button size="small" icon={<ArrowUpOutlined />} disabled={i === 0} onClick={() => move(i, i - 1)} />
                        <Button size="small" icon={<ArrowDownOutlined />} disabled={i === fields.length - 1} onClick={() => move(i, i + 1)} />
                        <Button size="small" danger icon={<DeleteOutlined />} aria-label={`刪除第 ${i + 1} 關`} onClick={() => remove(f.name)} />
                      </Space>
                    }
                  >
                    <Typography.Text type="secondary">審核群組（多個群組＝平行會簽，每個群組都要通過）</Typography.Text>
                    <Form.List
                      name={[f.name, "groups"]}
                      rules={[
                        {
                          validator: async (_, gs) => {
                            if (!gs || gs.length < 1) throw new Error("至少要有一個群組");
                          },
                        },
                      ]}
                    >
                      {(gFields, gOps, { errors: gErrors }) => (
                        <>
                          {gFields.map((g, j) => (
                            <Space key={g.key} align="baseline" style={{ display: "flex", marginTop: 6 }}>
                              <Form.Item name={[g.name, "group_id"]} rules={[{ required: true, message: "請選群組" }]} style={{ marginBottom: 0 }}>
                                <Select
                                  placeholder="審核群組"
                                  aria-label={`第 ${i + 1} 關群組 ${j + 1}`}
                                  style={{ width: 220 }}
                                  options={groups.map((x) => ({ value: x.id, label: `${x.name}（${x.members.length} 人）` }))}
                                />
                              </Form.Item>
                              <Form.Item name={[g.name, "mode"]} initialValue="any" style={{ marginBottom: 0 }}>
                                <Select
                                  aria-label={`第 ${i + 1} 關群組 ${j + 1} 核准方式`}
                                  style={{ width: 140 }}
                                  options={Object.entries(STEP_MODES).map(([value, label]) => ({ value, label }))}
                                />
                              </Form.Item>
                              {gFields.length > 1 && (
                                <Button size="small" type="text" danger icon={<DeleteOutlined />} onClick={() => gOps.remove(g.name)} />
                              )}
                            </Space>
                          ))}
                          <Button size="small" type="link" icon={<PlusOutlined />} onClick={() => gOps.add({ mode: "any" })}>
                            加入會簽群組
                          </Button>
                          <Form.ErrorList errors={gErrors} />
                        </>
                      )}
                    </Form.List>
                    <div style={{ marginTop: 8 }}>
                      <Typography.Text type="secondary">套用條件（都不選＝每次都要審；選了就只有符合時才走這一關）</Typography.Text>
                    </div>
                    <Space wrap style={{ marginTop: 6 }}>
                      <Form.Item name={[f.name, "condition", "kinds"]} style={{ marginBottom: 0 }}>
                        <Select
                          mode="multiple"
                          allowClear
                          placeholder="審核種類：不限"
                          aria-label={`第 ${i + 1} 關條件審核種類`}
                          style={{ width: 180 }}
                          options={Object.entries(REVIEW_KINDS).map(([value, label]) => ({ value, label }))}
                        />
                      </Form.Item>
                      <Form.Item name={[f.name, "condition", "doc_types"]} style={{ marginBottom: 0 }}>
                        <Select
                          mode="multiple"
                          allowClear
                          placeholder="文件類型：不限"
                          aria-label={`第 ${i + 1} 關條件文件類型`}
                          style={{ width: 200 }}
                          options={Object.entries(DOC_TYPES).map(([value, label]) => ({ value, label }))}
                        />
                      </Form.Item>
                      <Form.Item name={[f.name, "condition", "project_ids"]} style={{ marginBottom: 0 }}>
                        <Select
                          mode="multiple"
                          allowClear
                          placeholder="專案：不限"
                          aria-label={`第 ${i + 1} 關條件專案`}
                          style={{ width: 200 }}
                          optionFilterProp="label"
                          options={projects.map((p) => ({ value: p.id, label: `${p.code} ${p.name}` }))}
                        />
                      </Form.Item>
                      <Form.Item name={[f.name, "condition", "attrs_filled"]} style={{ marginBottom: 0 }}>
                        <Select
                          mode="tags"
                          allowClear
                          placeholder="屬性有填：不限"
                          aria-label={`第 ${i + 1} 關條件屬性有填`}
                          style={{ width: 200 }}
                          tokenSeparators={[",", "，"]}
                          options={attrKeys.map((k) => ({ value: k, label: k }))}
                        />
                      </Form.Item>
                      <Form.Item name={[f.name, "condition", "attrs_empty"]} style={{ marginBottom: 0 }}>
                        <Select
                          mode="tags"
                          allowClear
                          placeholder="屬性沒填：不限"
                          aria-label={`第 ${i + 1} 關條件屬性沒填`}
                          style={{ width: 200 }}
                          tokenSeparators={[",", "，"]}
                          options={attrKeys.map((k) => ({ value: k, label: k }))}
                        />
                      </Form.Item>
                    </Space>
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      屬性條件：送審的文件中有一份「有填」的屬性都填了、「沒填」的屬性都空白，就走這一關
                    </Typography.Text>
                  </Card>
                ))}
                <Button type="dashed" icon={<PlusOutlined />} style={{ marginTop: 12 }} onClick={() => add(newStep())}>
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
