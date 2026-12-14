"use client";

import { DeleteOutlined, EditOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Checkbox, Form, Input, Modal, Popconfirm, Select, Space, Switch, Table, Tag, Typography } from "antd";
import { useCallback, useEffect, useState } from "react";
import { api, type GateCheckType, type GateStageDef, type GateTemplate } from "@/lib/api";

const DR_OPTS = [
  { value: "dr0", label: "DR0 構想審查" },
  { value: "dr1", label: "DR1 基本設計審查" },
  { value: "dr2", label: "DR2 細部設計審查" },
  { value: "dr3", label: "DR3 試作檢討" },
];

interface CheckForm {
  on?: boolean;
  required?: boolean;
  stages?: string[];
  severities?: string[];
}
interface StageForm {
  key?: string;
  name?: string;
  dr_stage?: string;
  milestone?: string;
  checks?: Record<string, CheckForm>;
  manual?: { text?: string; hint?: string }[];
}
interface TplForm {
  name: string;
  description?: string;
  is_default?: boolean;
  is_active?: boolean;
  stages: StageForm[];
}

function toForm(t: GateTemplate | null, types: GateCheckType[]): TplForm {
  const stages: GateStageDef[] = t?.stages ?? [{ key: "dr1", name: "DR1 基本設計", dr_stage: "dr1", milestone: "基本設計", checks: [], manual: [] }];
  return {
    name: t?.name ?? "",
    description: t?.description ?? "",
    is_default: t?.is_default ?? false,
    is_active: t?.is_active ?? true,
    stages: stages.map((s) => ({
      key: s.key,
      name: s.name,
      dr_stage: s.dr_stage || undefined,
      milestone: s.milestone,
      checks: Object.fromEntries(
        types.map((ct) => {
          const c = s.checks.find((x) => x.type === ct.type);
          return [ct.type, { on: !!c, required: c ? c.required : true, stages: c?.params.stages ?? [], severities: c?.params.severities ?? ["A", "B"] }];
        }),
      ),
      manual: s.manual,
    })),
  };
}

function fromForm(v: TplForm, types: GateCheckType[]) {
  return {
    name: v.name,
    description: v.description ?? "",
    is_default: !!v.is_default,
    is_active: v.is_active !== false,
    stages: (v.stages ?? []).map((s) => ({
      key: s.key ?? "",
      name: s.name ?? "",
      dr_stage: s.dr_stage ?? "",
      milestone: s.milestone ?? "",
      checks: types
        .filter((ct) => s.checks?.[ct.type]?.on)
        .map((ct) => {
          const c = s.checks![ct.type];
          const params: Record<string, string[]> = {};
          if ("stages" in ct.params) params.stages = c.stages ?? [];
          if ("severities" in ct.params) params.severities = c.severities ?? [];
          return { type: ct.type, required: c.required !== false, params };
        }),
      manual: (s.manual ?? []).filter((m) => m.text?.trim()).map((m) => ({ text: m.text, hint: m.hint ?? "" })),
    })),
  };
}

export default function GateTemplateEditor({ admin }: { admin: boolean }) {
  const { message } = App.useApp();
  const [rows, setRows] = useState<GateTemplate[]>([]);
  const [types, setTypes] = useState<GateCheckType[]>([]);
  const [editing, setEditing] = useState<GateTemplate | null | "new">(null);
  const [form] = Form.useForm<TplForm>();

  const load = useCallback(() => {
    api<GateTemplate[]>("/api/gates/templates").then(setRows).catch((e) => message.error((e as Error).message));
  }, [message]);
  useEffect(() => {
    load();
    api<GateCheckType[]>("/api/gates/checks").then(setTypes).catch(() => undefined);
  }, [load]);

  function open(t: GateTemplate | "new") {
    form.resetFields();
    form.setFieldsValue(toForm(t === "new" ? null : t, types));
    setEditing(t);
  }

  async function save() {
    const v = await form.validateFields();
    const body = fromForm(form.getFieldsValue(true) as TplForm, types);
    body.name = v.name;
    try {
      if (editing === "new") await api("/api/gates/templates", { method: "POST", json: body });
      else if (editing) await api(`/api/gates/templates/${editing.id}`, { method: "PUT", json: body });
      message.success("已儲存閘門範本");
      setEditing(null);
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  const label = (t: string) => types.find((x) => x.type === t)?.label ?? t;

  return (
    <Space direction="vertical" style={{ width: "100%" }}>
      <Typography.Paragraph type="secondary" style={{ marginBottom: 0 }}>
        每個範本定義專案的閘門階段：對應的設計審查階段、交付清單的階段名稱、自動檢查（必要或只提醒）與人工確認項目。專案在「階段閘門」分頁選用範本，沒選時用預設範本。
      </Typography.Paragraph>
      {admin && (
        <Button icon={<PlusOutlined />} onClick={() => open("new")} data-testid="gate-tpl-add">
          新增範本
        </Button>
      )}
      <Table<GateTemplate>
        rowKey="id"
        size="small"
        pagination={false}
        dataSource={rows}
        data-testid="gate-templates"
        columns={[
          {
            title: "範本",
            width: 240,
            render: (_, t) => (
              <Space direction="vertical" size={0}>
                <span>
                  <Typography.Text strong>{t.name}</Typography.Text>
                  {t.is_default && <Tag color="blue" style={{ marginInlineStart: 6 }}>預設</Tag>}
                  {!t.is_active && <Tag>停用</Tag>}
                </span>
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  {t.project_count ?? 0} 個專案指定使用
                </Typography.Text>
              </Space>
            ),
          },
          {
            title: "階段與檢查",
            render: (_, t) => (
              <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                {t.stages.map((s) => (
                  <div key={s.key}>
                    <Typography.Text strong>{s.name}</Typography.Text>
                    <Typography.Text type="secondary">（交付階段 {s.milestone || "—"}）：</Typography.Text>
                    {s.checks.map((c) => label(c.type) + (c.required ? "" : "（提醒）")).join("、")}
                    {s.manual.length > 0 && <Typography.Text type="secondary">；人工 {s.manual.length} 項</Typography.Text>}
                  </div>
                ))}
              </div>
            ),
          },
          ...(admin
            ? [
                {
                  title: "",
                  width: 90,
                  render: (_: unknown, t: GateTemplate) => (
                    <Space>
                      <Button size="small" type="text" icon={<EditOutlined />} onClick={() => open(t)} data-testid={`gate-tpl-edit-${t.id}`} />
                      <Popconfirm
                        title="刪除這個範本？"
                        onConfirm={() =>
                          api(`/api/gates/templates/${t.id}`, { method: "DELETE" })
                            .then(load)
                            .catch((e) => message.error((e as Error).message))
                        }
                      >
                        <Button size="small" type="text" danger icon={<DeleteOutlined />} />
                      </Popconfirm>
                    </Space>
                  ),
                },
              ]
            : []),
        ]}
      />

      <Modal
        title={editing === "new" ? "新增閘門範本" : "編輯閘門範本"}
        open={editing !== null}
        onOk={save}
        onCancel={() => setEditing(null)}
        okText="儲存"
        width={960}
        destroyOnClose
      >
        <Form form={form} layout="vertical">
          <Space style={{ display: "flex" }} align="start" wrap>
            <Form.Item name="name" label="名稱" rules={[{ required: true, whitespace: true }]} style={{ width: 320 }}>
              <Input data-testid="gate-tpl-name" />
            </Form.Item>
            <Form.Item name="is_default" label="預設範本" valuePropName="checked">
              <Switch />
            </Form.Item>
            <Form.Item name="is_active" label="啟用" valuePropName="checked">
              <Switch />
            </Form.Item>
          </Space>
          <Form.Item name="description" label="說明">
            <Input.TextArea rows={2} />
          </Form.Item>
          <Form.List name="stages">
            {(fields, { add, remove, move }) => (
              <Space direction="vertical" style={{ width: "100%" }}>
                {fields.map((f, i) => (
                  <Card
                    key={f.key}
                    size="small"
                    title={`第 ${i + 1} 階段`}
                    data-testid={`gate-tpl-stage-${i}`}
                    extra={
                      <Space>
                        <Button size="small" disabled={i === 0} onClick={() => move(i, i - 1)}>
                          上移
                        </Button>
                        <Button size="small" danger disabled={fields.length === 1} onClick={() => remove(f.name)}>
                          刪除階段
                        </Button>
                      </Space>
                    }
                  >
                    <Space wrap align="start">
                      <Form.Item name={[f.name, "name"]} label="名稱" rules={[{ required: true, whitespace: true }]} style={{ width: 180 }}>
                        <Input />
                      </Form.Item>
                      <Form.Item name={[f.name, "key"]} label="代碼" style={{ width: 100 }} extra="英數，不可重複">
                        <Input />
                      </Form.Item>
                      <Form.Item name={[f.name, "dr_stage"]} label="設計審查階段" style={{ width: 180 }}>
                        <Select allowClear options={DR_OPTS} />
                      </Form.Item>
                      <Form.Item name={[f.name, "milestone"]} label="交付階段名稱" style={{ width: 180 }} extra="對應交付清單的「階段」">
                        <Input />
                      </Form.Item>
                    </Space>
                    <Typography.Text strong style={{ display: "block" }}>
                      自動檢查
                    </Typography.Text>
                    <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(420px, 1fr))", gap: "4px 16px", marginTop: 6 }}>
                      {types.map((ct) => (
                        <Space key={ct.type} wrap size={6} style={{ minHeight: 32 }}>
                          <Form.Item name={[f.name, "checks", ct.type, "on"]} valuePropName="checked" noStyle>
                            <Checkbox data-testid={`gate-tpl-${i}-${ct.type}`}>{ct.label}</Checkbox>
                          </Form.Item>
                          <Form.Item noStyle shouldUpdate>
                            {({ getFieldValue }) =>
                              getFieldValue(["stages", f.name, "checks", ct.type, "on"]) ? (
                                <Space size={6}>
                                  <Form.Item name={[f.name, "checks", ct.type, "required"]} valuePropName="checked" noStyle>
                                    <Switch size="small" checkedChildren="必要" unCheckedChildren="提醒" />
                                  </Form.Item>
                                  {"stages" in ct.params && (
                                    <Form.Item name={[f.name, "checks", ct.type, "stages"]} noStyle>
                                      <Select
                                        size="small"
                                        mode="multiple"
                                        placeholder="本階段"
                                        style={{ minWidth: 150 }}
                                        options={[...DR_OPTS.map((o) => ({ value: o.value, label: o.value.toUpperCase() })), { value: "all", label: "全部" }]}
                                      />
                                    </Form.Item>
                                  )}
                                  {"severities" in ct.params && (
                                    <Form.Item name={[f.name, "checks", ct.type, "severities"]} noStyle>
                                      <Select size="small" mode="multiple" style={{ minWidth: 110 }} options={["A", "B", "C"].map((x) => ({ value: x, label: x }))} />
                                    </Form.Item>
                                  )}
                                </Space>
                              ) : null
                            }
                          </Form.Item>
                        </Space>
                      ))}
                    </div>
                    <Typography.Text strong style={{ display: "block", marginTop: 12 }}>
                      人工確認項目
                    </Typography.Text>
                    <Form.List name={[f.name, "manual"]}>
                      {(mf, { add: addM, remove: removeM }) => (
                        <>
                          {mf.map((m) => (
                            <Space key={m.key} style={{ display: "flex", marginTop: 6 }} align="start">
                              <Form.Item name={[m.name, "text"]} noStyle>
                                <Input placeholder="確認事項" style={{ width: 380 }} />
                              </Form.Item>
                              <Form.Item name={[m.name, "hint"]} noStyle>
                                <Input placeholder="依據／說明" style={{ width: 300 }} />
                              </Form.Item>
                              <Button type="text" danger icon={<DeleteOutlined />} onClick={() => removeM(m.name)} />
                            </Space>
                          ))}
                          <Button size="small" type="dashed" style={{ marginTop: 6 }} onClick={() => addM({ text: "", hint: "" })}>
                            加一項
                          </Button>
                        </>
                      )}
                    </Form.List>
                  </Card>
                ))}
                <Button
                  type="dashed"
                  icon={<PlusOutlined />}
                  onClick={() =>
                    add({ name: "", key: `s${fields.length + 1}`, checks: Object.fromEntries(types.map((ct) => [ct.type, { on: false, required: true, stages: [], severities: ["A", "B"] }])), manual: [] })
                  }
                >
                  新增階段
                </Button>
              </Space>
            )}
          </Form.List>
        </Form>
      </Modal>
    </Space>
  );
}
