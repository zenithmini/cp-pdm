"use client";

import { AppstoreAddOutlined, MinusCircleOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Checkbox, Divider, Form, Input, Modal, Select, Space, Table, Tag, Typography } from "antd";
import { useCallback, useEffect, useState } from "react";
import { api, SPEC_TYPES, type PartClass, type SpecField, type StdBuiltin } from "@/lib/api";
import { useCurrentUser } from "@/lib/session";

type FieldRow = Omit<SpecField, "options"> & { options?: string };

export default function PartClassesPage() {
  const me = useCurrentUser();
  const { message } = App.useApp();
  const [classes, setClasses] = useState<PartClass[]>([]);
  const [editing, setEditing] = useState<PartClass | "new" | null>(null);
  const [form] = Form.useForm();
  const [builtin, setBuiltin] = useState<StdBuiltin[] | null>(null);
  const [pick, setPick] = useState<string[]>([]);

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
        code: pc.code ?? "",
        keywords: pc.keywords ?? "",
        name_template: pc.name_template ?? "",
        model_template: pc.model_template ?? "",
        series_values: Object.fromEntries(Object.entries(pc.series?.values ?? {}).map(([k, v]) => [k, v.map(String)])),
        parse_patterns: (pc.parse_patterns ?? []).join("\n"),
      });
    }
    setEditing(pc);
  }

  async function openBuiltin() {
    const r = await api<{ items: StdBuiltin[] }>("/api/std-parts/builtin");
    setBuiltin(r.items);
    setPick(r.items.filter((b) => !b.exists).map((b) => b.code));
  }

  async function loadBuiltin() {
    try {
      await api("/api/std-parts/builtin", { method: "POST", json: { codes: pick } });
      message.success(`已載入 ${pick.length} 個內建分類`);
      setBuiltin(null);
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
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
        required: !!f.required,
      })),
      code: v.code ?? "",
      keywords: v.keywords ?? "",
      name_template: v.name_template ?? "",
      model_template: v.model_template ?? "",
      series: {
        values: Object.fromEntries(
          Object.entries((v.series_values ?? {}) as Record<string, string[] | undefined>).filter(([, x]) => x && x.length),
        ),
        rows: editing && editing !== "new" ? (editing.series?.rows ?? []) : [],
      },
      parse_patterns: String(v.parse_patterns ?? "")
        .split("\n")
        .map((x) => x.trim())
        .filter(Boolean),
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
        <Space>
          <Button icon={<AppstoreAddOutlined />} onClick={openBuiltin} data-testid="std-builtin">
            載入內建標準件範本
          </Button>
          <Button icon={<PlusOutlined />} onClick={() => open("new")}>
            新增分類
          </Button>
        </Space>
      }
    >
      <Table<PartClass>
        rowKey="id"
        dataSource={classes}
        pagination={false}
        onRow={(pc) => ({ onClick: () => open(pc), style: { cursor: "pointer" } })}
        columns={[
          {
            title: "分類",
            width: 180,
            render: (_, pc) => (
              <Space size={4} wrap>
                {pc.name}
                {pc.code && <Tag>{pc.code}</Tag>}
                {pc.is_builtin && <Tag color="blue">內建</Tag>}
              </Space>
            ),
          },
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
          {
            title: "命名規則",
            width: 260,
            render: (_, pc) => <Typography.Text code={!!pc.name_template}>{pc.name_template || "—"}</Typography.Text>,
          },
          { title: "說明", dataIndex: "description" },
        ]}
      />

      <Modal
        title="載入內建標準件範本"
        open={!!builtin}
        onOk={loadBuiltin}
        okButtonProps={{ disabled: !pick.length, "data-testid": "std-builtin-ok" } as never}
        onCancel={() => setBuiltin(null)}
        width={720}
      >
        <Typography.Paragraph type="secondary">
          同名分類已存在時只補上缺少的規格欄位，空白的代號、命名規則、標準系列才會填入，不覆蓋既有設定。
        </Typography.Paragraph>
        <Table<StdBuiltin>
          rowKey="code"
          size="small"
          pagination={false}
          dataSource={builtin ?? []}
          rowSelection={{ selectedRowKeys: pick, onChange: (k) => setPick(k as string[]) }}
          columns={[
            { title: "分類", dataIndex: "name", width: 140 },
            { title: "代號", dataIndex: "code", width: 90 },
            { title: "說明", dataIndex: "description" },
            { title: "", width: 80, render: (_, b) => (b.exists ? <Tag>已存在</Tag> : null) },
          ]}
        />
      </Modal>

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
                      <Form.Item name={[name, "required"]} valuePropName="checked">
                        <Checkbox>必填</Checkbox>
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
          <Divider orientation="left" plain>
            標準件規格化
          </Divider>
          <Space wrap align="start">
            <Form.Item name="code" label="分類代號" style={{ width: 140 }}>
              <Input placeholder="BRG" />
            </Form.Item>
            <Form.Item name="keywords" label="品名關鍵字（猜分類用，逗號分隔）" style={{ width: 560 }}>
              <Input placeholder="深溝,滾珠軸承,bearing" />
            </Form.Item>
          </Space>
          <Form.Item
            name="name_template"
            label="品名命名規則"
            extra="{代號} 代入規格；{d:bore} 軸承內徑代號；{seal|OPEN=,ZZ=ZZ,2RS=-2RS} 選項對照"
          >
            <Input placeholder="深溝滾珠軸承 {series}{d:bore}{seal|OPEN=,ZZ=ZZ,2RS=-2RS}" data-testid="pc-name-template" />
          </Form.Item>
          <Form.Item name="model_template" label="型號命名規則（空白＝不檢查型號）">
            <Input placeholder="{series}{d:bore}{seal|OPEN=,ZZ=ZZ,2RS=-2RS}" />
          </Form.Item>
          <Form.Item noStyle shouldUpdate>
            {() => {
              const fs = ((form.getFieldValue("spec_fields") ?? []) as FieldRow[]).filter((f) => f?.key && f.type !== "select");
              const rows = editing && editing !== "new" ? (editing.series?.rows ?? []) : [];
              return (
                <Form.Item
                  label="標準系列值（不在系列內的值算非標準；留空＝不限）"
                  extra={rows.length ? `另有 ${rows.length} 組標準尺寸組合（內建表），規格要對得到其中一組` : undefined}
                >
                  {fs.map((f) => (
                    <Form.Item key={f.key} name={["series_values", f.key]} label={`${f.label || f.key}${f.unit ? `（${f.unit}）` : ""}`} style={{ marginBottom: 8 }}>
                      <Select mode="tags" tokenSeparators={[",", "、", " "]} placeholder="輸入後按 Enter" data-testid={`pc-series-${f.key}`} />
                    </Form.Item>
                  ))}
                  {!fs.length && <Typography.Text type="secondary">先新增數字或文字欄位</Typography.Text>}
                </Form.Item>
              );
            }}
          </Form.Item>
          <Form.Item name="parse_patterns" label="文字解析樣式（每行一個正規表示式，用 (?P<代號>…) 指定欄位；內建分類另有內建解析）">
            <Input.TextArea rows={2} placeholder={"銷\\s*(?P<d>\\d+)\\s*長\\s*(?P<L>\\d+)"} />
          </Form.Item>
        </Form>
      </Modal>
    </Card>
  );
}
