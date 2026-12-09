"use client";

import { MinusCircleOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Form, Input, Modal, Select, Space, Table, Tag } from "antd";
import { useCallback, useEffect, useState } from "react";
import { api, SPEC_TYPES, type PartClass, type SpecField } from "@/lib/api";
import { useCurrentUser } from "@/lib/session";

type FieldRow = Omit<SpecField, "options"> & { options?: string };

export default function PartClassesPage() {
  const me = useCurrentUser();
  const { message } = App.useApp();
  const [classes, setClasses] = useState<PartClass[]>([]);
  const [editing, setEditing] = useState<PartClass | "new" | null>(null);
  const [form] = Form.useForm();

  const load = useCallback(async () => setClasses(await api("/api/part-classes")), []);
  useEffect(() => {
    load();
  }, [load]);

  if (me.role !== "admin") return <Card>只有管理員可以設定外購件分類。</Card>;

  function open(pc: PartClass | "new") {
    form.resetFields();
    if (pc !== "new") {
      form.setFieldsValue({
        name: pc.name,
        description: pc.description,
        spec_fields: pc.spec_fields.map((f) => ({ ...f, options: f.options.join("、") })),
      });
    }
    setEditing(pc);
  }

  async function save() {
    const v = await form.validateFields();
    const body = {
      name: v.name,
      description: v.description ?? "",
      spec_fields: ((v.spec_fields ?? []) as FieldRow[]).map((f) => ({
        ...f,
        unit: f.unit ?? "",
        options: f.type === "select" ? (f.options ?? "").split(/[、,，\n]/).map((o) => o.trim()).filter(Boolean) : [],
      })),
    };
    try {
      if (editing === "new") await api("/api/part-classes", { method: "POST", json: body });
      else if (editing) await api(`/api/part-classes/${editing.id}`, { method: "PUT", json: body });
      message.success("已儲存");
      setEditing(null);
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  return (
    <Card
      title="外購件分類"
      extra={
        <Button icon={<PlusOutlined />} onClick={() => open("new")}>
          新增分類
        </Button>
      }
    >
      <Table<PartClass>
        rowKey="id"
        dataSource={classes}
        pagination={false}
        onRow={(pc) => ({ onClick: () => open(pc), style: { cursor: "pointer" } })}
        columns={[
          { title: "分類", dataIndex: "name", width: 160 },
          {
            title: "規格欄位",
            render: (_, pc) => (
              <Space wrap size={4}>
                {pc.spec_fields.map((f) => (
                  <Tag key={f.key}>
                    {f.label}
                    {f.unit && `（${f.unit}）`}
                  </Tag>
                ))}
              </Space>
            ),
          },
          { title: "說明", dataIndex: "description" },
        ]}
      />

      <Modal title={editing === "new" ? "新增分類" : "編輯分類"} open={!!editing} onOk={save} onCancel={() => setEditing(null)} width={820} forceRender>
        <Form form={form} layout="vertical">
          <Form.Item name="name" label="分類名稱" rules={[{ required: true }]}>
            <Input placeholder="例：軸承" />
          </Form.Item>
          <Form.Item name="description" label="說明">
            <Input />
          </Form.Item>
          <Form.Item label="規格欄位" extra="欄位代號用英文（例：bore），建立後不要隨意更改；選項用頓號或逗號分隔">
            <Form.List name="spec_fields">
              {(fields, { add, remove }) => (
                <>
                  {fields.map(({ key, name }) => (
                    <Space key={key} align="baseline" wrap>
                      <Form.Item name={[name, "key"]} rules={[{ required: true, pattern: /^[A-Za-z0-9_]+$/, message: "英數字" }]}>
                        <Input placeholder="代號" style={{ width: 100 }} />
                      </Form.Item>
                      <Form.Item name={[name, "label"]} rules={[{ required: true, message: "必填" }]}>
                        <Input placeholder="名稱（例：內徑）" style={{ width: 130 }} />
                      </Form.Item>
                      <Form.Item name={[name, "type"]} initialValue="number">
                        <Select style={{ width: 90 }} options={Object.entries(SPEC_TYPES).map(([value, label]) => ({ value, label }))} />
                      </Form.Item>
                      <Form.Item name={[name, "unit"]}>
                        <Input placeholder="單位" style={{ width: 70 }} />
                      </Form.Item>
                      <Form.Item noStyle shouldUpdate>
                        {() =>
                          form.getFieldValue(["spec_fields", name, "type"]) === "select" && (
                            <Form.Item name={[name, "options"]} rules={[{ required: true, message: "請填選項" }]}>
                              <Input placeholder="選項：開放、ZZ、2RS" style={{ width: 200 }} />
                            </Form.Item>
                          )
                        }
                      </Form.Item>
                      <MinusCircleOutlined onClick={() => remove(name)} />
                    </Space>
                  ))}
                  <Button type="dashed" icon={<PlusOutlined />} onClick={() => add({ type: "number" })}>
                    新增欄位
                  </Button>
                </>
              )}
            </Form.List>
          </Form.Item>
        </Form>
      </Modal>
    </Card>
  );
}
