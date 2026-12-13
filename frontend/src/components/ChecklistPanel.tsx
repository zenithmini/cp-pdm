"use client";

import { ArrowDownOutlined, ArrowUpOutlined, DeleteOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Form, Input, Modal, Popconfirm, Select, Space, Switch, Table, Tag, Typography } from "antd";
import { useCallback, useEffect, useState } from "react";
import { api, CHECKLIST_CONDITIONS, DOC_TYPES, type Category, type Checklist, type ChecklistCondition, type Project } from "@/lib/api";

interface ItemValue {
  text: string;
  hint?: string;
  condition?: ChecklistCondition;
}

interface Values {
  name: string;
  description: string;
  doc_types: string[];
  category_id?: number | null;
  project_id?: number | null;
  is_active: boolean;
  items: ItemValue[];
}

function ChecklistModal({ open, item, onClose, onSaved }: { open: boolean; item: Checklist | null; onClose: () => void; onSaved: () => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm<Values>();
  const [saving, setSaving] = useState(false);
  const [projects, setProjects] = useState<Project[]>([]);
  const [categories, setCategories] = useState<Category[]>([]);

  useEffect(() => {
    if (!open) return;
    api<Project[]>("/api/projects").then(setProjects).catch(() => {});
    api<Category[]>("/api/categories").then(setCategories).catch(() => {});
    form.resetFields();
    form.setFieldsValue(
      item
        ? { ...item, category_id: item.category?.id ?? null, project_id: item.project?.id ?? null, items: item.items.map((i) => ({ text: i.text, hint: i.hint, condition: i.condition })) }
        : { doc_types: [], is_active: true, items: [{ text: "" }, { text: "" }] },
    );
  }, [open, item, form]);

  const save = async () => {
    const v = await form.validateFields();
    setSaving(true);
    try {
      const json = { ...v, category_id: v.category_id ?? null, project_id: v.project_id ?? null, items: v.items.filter((t) => t?.text && t.text.trim()).map((t) => ({ text: t.text, hint: t.hint ?? "", condition: t.condition ?? "" })) };
      await api(item ? `/api/checklists/${item.id}` : "/api/checklists", { method: item ? "PUT" : "POST", json });
      message.success("已儲存檢查表");
      onSaved();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal title={item ? "編輯送審檢查表" : "新增送審檢查表"} open={open} onCancel={onClose} onOk={save} okText="儲存" confirmLoading={saving} width={860} destroyOnClose>
      <Form form={form} layout="vertical" data-testid="checklist-form">
        <Form.Item name="name" label="名稱" rules={[{ required: true, whitespace: true, message: "請填寫名稱" }]}>
          <Input maxLength={100} />
        </Form.Item>
        <Form.Item name="description" label="說明">
          <Input />
        </Form.Item>
        <Space.Compact block style={{ gap: 12 }}>
          <Form.Item name="doc_types" label="適用文件類型" style={{ flex: 1 }} extra="空白＝所有類型">
            <Select mode="multiple" allowClear options={Object.entries(DOC_TYPES).map(([value, label]) => ({ value, label }))} />
          </Form.Item>
          <Form.Item name="category_id" label="適用類別" style={{ flex: 1 }} extra="含下層類別">
            <Select allowClear options={categories.map((c) => ({ value: c.id, label: c.name }))} />
          </Form.Item>
          <Form.Item name="project_id" label="適用專案" style={{ flex: 1 }}>
            <Select allowClear showSearch optionFilterProp="label" options={projects.map((p) => ({ value: p.id, label: `${p.code} ${p.name}` }))} />
          </Form.Item>
        </Space.Compact>
        <Form.Item name="is_active" label="啟用" valuePropName="checked">
          <Switch />
        </Form.Item>
        <Typography.Text strong>檢查項目</Typography.Text>
        <Form.List name="items">
          {(fields, { add, remove, move }) => (
            <div style={{ marginTop: 8 }}>
              {fields.map((f, i) => (
                <Space key={f.key} align="start" style={{ display: "flex", marginBottom: 8 }}>
                  <Typography.Text type="secondary" style={{ display: "inline-block", width: 20, lineHeight: "32px" }}>
                    {i + 1}.
                  </Typography.Text>
                  <div style={{ width: 600 }}>
                    <Space.Compact block>
                      <Form.Item name={[f.name, "text"]} style={{ marginBottom: 0, flex: 1 }}>
                        <Input placeholder="例如：圖框欄位與標題欄一致" data-testid={`checklist-item-${i}`} />
                      </Form.Item>
                      <Form.Item name={[f.name, "condition"]} style={{ marginBottom: 0, width: 150 }}>
                        <Select
                          placeholder="一律出現"
                          allowClear
                          data-testid={`checklist-cond-${i}`}
                          options={Object.entries(CHECKLIST_CONDITIONS)
                            .filter(([k]) => k)
                            .map(([value, label]) => ({ value, label }))}
                        />
                      </Form.Item>
                    </Space.Compact>
                    <Form.Item name={[f.name, "hint"]} style={{ marginBottom: 0, marginTop: 4 }}>
                      <Input size="small" placeholder="說明或判斷依據（選填），例如：依 CNS 標示表面粗糙度" data-testid={`checklist-hint-${i}`} />
                    </Form.Item>
                  </div>
                  <Button icon={<ArrowUpOutlined />} disabled={i === 0} onClick={() => move(i, i - 1)} aria-label="上移" />
                  <Button icon={<ArrowDownOutlined />} disabled={i === fields.length - 1} onClick={() => move(i, i + 1)} aria-label="下移" />
                  <Button icon={<DeleteOutlined />} danger disabled={fields.length <= 1} onClick={() => remove(f.name)} aria-label="刪除" />
                </Space>
              ))}
              <Button type="dashed" icon={<PlusOutlined />} onClick={() => add({ text: "" })} block data-testid="checklist-add-item">
                新增項目
              </Button>
            </div>
          )}
        </Form.List>
      </Form>
    </Modal>
  );
}

/** 送審檢查表清單與編輯。 */
export default function ChecklistPanel({ editable }: { editable: boolean }) {
  const { message } = App.useApp();
  const [rows, setRows] = useState<Checklist[]>([]);
  const [loading, setLoading] = useState(false);
  const [editing, setEditing] = useState<Checklist | null | undefined>(undefined);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setRows(await api<Checklist[]>("/api/checklists"));
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => {
    load();
  }, [load]);

  const remove = async (c: Checklist) => {
    try {
      const r = await api<{ result: string }>(`/api/checklists/${c.id}`, { method: "DELETE" });
      message.success(r.result === "deleted" ? "已刪除檢查表" : "已有審核單用過這份檢查表，改為停用");
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  };

  return (
    <>
      {editable && (
        <Button type="primary" icon={<PlusOutlined />} style={{ marginBottom: 12 }} onClick={() => setEditing(null)} data-testid="checklist-new">
          新增檢查表
        </Button>
      )}
      <Table<Checklist>
        rowKey="id"
        size="middle"
        loading={loading}
        dataSource={rows}
        pagination={false}
        expandable={{
          expandedRowRender: (c) => (
            <ol style={{ margin: 0, paddingLeft: 20 }}>
              {c.items.map((i) => (
                <li key={i.id}>
                  {i.text} {i.condition && <Tag color="blue">{i.condition_label}才出現</Tag>}
                  {i.hint && <Typography.Text type="secondary"> — {i.hint}</Typography.Text>}
                </li>
              ))}
            </ol>
          ),
        }}
        columns={[
          {
            title: "名稱",
            dataIndex: "name",
            render: (v, c) => (
              <Space direction="vertical" size={0}>
                <span>
                  {v} {!c.is_active && <Tag>停用</Tag>}
                </span>
                {c.description && <Typography.Text type="secondary">{c.description}</Typography.Text>}
              </Space>
            ),
          },
          { title: "適用範圍", dataIndex: "scope", width: 260 },
          { title: "項目數", width: 80, render: (_, c) => c.items.length },
          { title: "建立人", dataIndex: "created_by", width: 100 },
          ...(editable
            ? [
                {
                  title: "",
                  width: 150,
                  render: (_: unknown, c: Checklist) => (
                    <Space>
                      <Button size="small" onClick={() => setEditing(c)}>
                        編輯
                      </Button>
                      <Popconfirm title="刪除這份檢查表？已被審核單用過的會改為停用" onConfirm={() => remove(c)}>
                        <Button size="small" danger>
                          刪除
                        </Button>
                      </Popconfirm>
                    </Space>
                  ),
                },
              ]
            : []),
        ]}
      />
      <ChecklistModal
        open={editing !== undefined}
        item={editing ?? null}
        onClose={() => setEditing(undefined)}
        onSaved={() => {
          setEditing(undefined);
          load();
        }}
      />
    </>
  );
}
