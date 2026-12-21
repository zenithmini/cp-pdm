"use client";

import { DeleteOutlined, FileExcelOutlined, PlusOutlined, SaveOutlined, UploadOutlined } from "@ant-design/icons";
import {
  App,
  Button,
  Card,
  Checkbox,
  Form,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Select,
  Space,
  Switch,
  Table,
  Tag,
  Typography,
  Upload,
} from "antd";
import dayjs from "dayjs";
import { useCallback, useEffect, useState } from "react";
import DocPicker from "@/components/DocPicker";
import { api, apiForm, CNC_CONTROLLERS, type ParamTemplate, type ParamTemplateBrief, type ParamTemplateItem } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

const EMPTY: ParamTemplateItem = { param_no: "", axis: "", name: "", value: "", min_value: null, max_value: null, unit: "", critical: false };

export default function ParamTemplatesPage() {
  const { message } = App.useApp();
  const user = useCurrentUser();
  const editor = canEdit(user);
  const [rows, setRows] = useState<ParamTemplateBrief[]>([]);
  const [loading, setLoading] = useState(true);
  const [sel, setSel] = useState<ParamTemplate | null>(null);
  const [items, setItems] = useState<ParamTemplateItem[]>([]);
  const [dirty, setDirty] = useState(false);
  const [q, setQ] = useState("");
  const [creating, setCreating] = useState(false);
  const [busy, setBusy] = useState(false);
  const [requireAfter, setRequireAfter] = useState<boolean | null>(null);
  const [form] = Form.useForm();

  const load = useCallback(() => {
    setLoading(true);
    api<ParamTemplateBrief[]>("/api/param-templates")
      .then(setRows)
      .finally(() => setLoading(false));
  }, []);
  useEffect(load, [load]);
  useEffect(() => {
    api<{ require_after: boolean }>("/api/machine-params/settings").then((c) => setRequireAfter(c.require_after));
  }, []);

  const open = (id: number) =>
    api<ParamTemplate>(`/api/param-templates/${id}`).then((t) => {
      setSel(t);
      setItems(t.items);
      setDirty(false);
    });

  const edit = (i: number, patch: Partial<ParamTemplateItem>) => {
    setItems((xs) => xs.map((x, j) => (j === i ? { ...x, ...patch } : x)));
    setDirty(true);
  };

  async function save() {
    if (!sel) return;
    setBusy(true);
    try {
      const t = await api<ParamTemplate>(`/api/param-templates/${sel.id}`, {
        method: "PUT",
        json: { items: items.filter((x) => x.param_no.trim()), controller_model: sel.controller_model, name: sel.name, note: sel.note },
      });
      setSel(t);
      setItems(t.items);
      setDirty(false);
      message.success(`已存範本第 ${t.rev} 版`);
      load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function create() {
    const v = await form.validateFields();
    setBusy(true);
    try {
      const t = await api<ParamTemplate>("/api/param-templates", {
        method: "POST",
        json: { model_document_id: v.model[0], controller: v.controller, controller_model: v.controller_model, name: v.name },
      });
      setCreating(false);
      form.resetFields();
      load();
      open(t.id);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function importFile(file: File, replace: boolean) {
    if (!sel) return;
    const f = new FormData();
    f.append("file", file);
    f.append("replace", String(replace));
    setBusy(true);
    try {
      const r = await apiForm<{ added: number; updated: number; warnings: string[]; template: ParamTemplate }>(
        `/api/param-templates/${sel.id}/import`,
        f,
      );
      setSel(r.template);
      setItems(r.template.items);
      setDirty(false);
      message.success(`新增 ${r.added} 項、更新 ${r.updated} 項${r.warnings.length ? `；${r.warnings.length} 行無法解析` : ""}；請補上下限與重要參數`);
      load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const shown = items.map((x, i) => ({ ...x, _i: i })).filter((x) => !q || x.param_no.includes(q) || x.name.includes(q));
  return (
    <Space direction="vertical" style={{ width: "100%" }} size="middle">
      <Card
        title="控制器參數範本"
        data-testid="param-templates"
        extra={
          editor && (
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreating(true)} data-testid="tpl-new">
              新增範本
            </Button>
          )
        }
      >
        <Typography.Paragraph type="secondary">
          每個機種＋控制器一份標準參數：標準值、允許範圍、重要參數。機台存參數版本時會依範本檢查，重要參數超出範圍會通知；精度校正工單會比對校正前後。
          可以直接上傳一台調好機台的備份檔帶入，再補上下限。
        </Typography.Paragraph>
        <Table<ParamTemplateBrief>
          rowKey="id"
          size="small"
          loading={loading}
          dataSource={rows}
          pagination={false}
          onRow={(r) => ({ onClick: () => open(r.id), style: { cursor: "pointer" } })}
          rowClassName={(r) => (r.id === sel?.id ? "ant-table-row-selected" : "")}
          columns={[
            { title: "機種", render: (_, r) => `${r.model.number} ${r.model.title}` },
            { title: "控制器", render: (_, r) => `${r.controller_label}${r.controller_model ? ` ${r.controller_model}` : ""}`, width: 200 },
            { title: "名稱", dataIndex: "name" },
            { title: "項目", width: 110, render: (_, r) => `${r.item_count}（重要 ${r.critical_count}）` },
            { title: "版次", dataIndex: "rev", width: 60 },
            { title: "更新", width: 160, render: (_, r) => `${r.updated_by} ${dayjs(r.updated_at).format("YYYY-MM-DD")}` },
          ]}
        />
        {user.role === "admin" && requireAfter !== null && (
          <Space style={{ marginTop: 12 }}>
            <Switch
              checked={requireAfter}
              onChange={async (v) => {
                const c = await api<{ require_after: boolean }>("/api/machine-params/settings", { method: "PUT", json: { require_after: v } });
                setRequireAfter(c.require_after);
              }}
            />
            <Typography.Text>機台有參數紀錄時，精度校正工單完成前要存「校正後」參數版本</Typography.Text>
          </Space>
        )}
      </Card>

      {sel && (
        <Card
          title={`${sel.model.number} ${sel.model.title}・${sel.controller_label}（第 ${sel.rev} 版）`}
          data-testid="tpl-editor"
          extra={
            <Space wrap>
              <Button icon={<FileExcelOutlined />} href={`/api/param-templates/${sel.id}/export.xlsx`}>
                匯出 Excel
              </Button>
              {editor && (
                <>
                  <Upload accept=".txt,.ini,.arc,.prm,.com,.cmp,.xlsx,.TXT" showUploadList={false} beforeUpload={(f) => (importFile(f, false), false)}>
                    <Button icon={<UploadOutlined />} loading={busy} data-testid="tpl-import">
                      從備份檔／Excel 帶入
                    </Button>
                  </Upload>
                  <Popconfirm title="刪除這份範本？已存的機台版本不受影響。" onConfirm={async () => {
                    await api(`/api/param-templates/${sel.id}`, { method: "DELETE" });
                    setSel(null);
                    load();
                  }}>
                    <Button danger icon={<DeleteOutlined />}>
                      刪除
                    </Button>
                  </Popconfirm>
                  <Button type="primary" icon={<SaveOutlined />} disabled={!dirty} loading={busy} onClick={save} data-testid="tpl-save">
                    存檔
                  </Button>
                </>
              )}
            </Space>
          }
        >
          <Space style={{ marginBottom: 8 }} wrap>
            <Input.Search allowClear placeholder="找參數號或名稱" onChange={(e) => setQ(e.target.value)} style={{ width: 220 }} />
            {editor && (
              <Button
                icon={<PlusOutlined />}
                onClick={() => {
                  setItems((xs) => [{ ...EMPTY }, ...xs]);
                  setDirty(true);
                }}
              >
                加一項
              </Button>
            )}
            {dirty && <Tag color="orange">尚未存檔</Tag>}
          </Space>
          <Table
            rowKey="_i"
            size="small"
            dataSource={shown}
            pagination={{ pageSize: 20, size: "small" }}
            data-testid="tpl-items"
            columns={[
              {
                title: "參數號",
                width: 120,
                render: (_, r) =>
                  editor ? <Input size="small" value={r.param_no} onChange={(e) => edit(r._i, { param_no: e.target.value })} /> : r.param_no,
              },
              {
                title: "軸",
                width: 70,
                render: (_, r) => (editor ? <Input size="small" value={r.axis} onChange={(e) => edit(r._i, { axis: e.target.value })} /> : r.axis),
              },
              {
                title: "名稱",
                render: (_, r) =>
                  editor ? (
                    <Input size="small" value={r.name} onChange={(e) => edit(r._i, { name: e.target.value })} data-testid={`tpl-name-${r.param_no}-${r.axis}`} />
                  ) : (
                    r.name
                  ),
              },
              {
                title: "標準值",
                width: 120,
                render: (_, r) => (editor ? <Input size="small" value={r.value} onChange={(e) => edit(r._i, { value: e.target.value })} /> : r.value),
              },
              {
                title: "下限",
                width: 110,
                render: (_, r) =>
                  editor ? (
                    <InputNumber size="small" value={r.min_value} onChange={(v) => edit(r._i, { min_value: v })} data-testid={`tpl-min-${r.param_no}-${r.axis}`} />
                  ) : (
                    r.min_value ?? ""
                  ),
              },
              {
                title: "上限",
                width: 110,
                render: (_, r) =>
                  editor ? (
                    <InputNumber size="small" value={r.max_value} onChange={(v) => edit(r._i, { max_value: v })} data-testid={`tpl-max-${r.param_no}-${r.axis}`} />
                  ) : (
                    r.max_value ?? ""
                  ),
              },
              {
                title: "單位",
                width: 80,
                render: (_, r) => (editor ? <Input size="small" value={r.unit} onChange={(e) => edit(r._i, { unit: e.target.value })} /> : r.unit),
              },
              {
                title: "重要",
                width: 60,
                render: (_, r) => (
                  <Checkbox
                    checked={r.critical}
                    disabled={!editor}
                    onChange={(e) => edit(r._i, { critical: e.target.checked })}
                    data-testid={`tpl-crit-${r.param_no}-${r.axis}`}
                  />
                ),
              },
              ...(editor
                ? [
                    {
                      title: "",
                      width: 40,
                      render: (_: unknown, r: { _i: number }) => (
                        <Button
                          size="small"
                          type="text"
                          danger
                          icon={<DeleteOutlined />}
                          onClick={() => {
                            setItems((xs) => xs.filter((_x, j) => j !== r._i));
                            setDirty(true);
                          }}
                        />
                      ),
                    },
                  ]
                : []),
            ]}
          />
        </Card>
      )}

      <Modal open={creating} title="新增參數範本" onCancel={() => setCreating(false)} onOk={create} confirmLoading={busy} okButtonProps={{ "data-testid": "tpl-create-ok" } as never}>
        <Form form={form} layout="vertical" initialValues={{ controller: "fanuc" }}>
          <Form.Item name="model" label="機種（頂層組立）" rules={[{ required: true, type: "array", min: 1, message: "請選擇機種" }]}>
            <DocPicker maxCount={1} placeholder="輸入組立圖號或名稱" />
          </Form.Item>
          <Form.Item name="controller" label="控制器" rules={[{ required: true }]}>
            <Select options={CNC_CONTROLLERS} data-testid="tpl-controller" />
          </Form.Item>
          <Form.Item name="controller_model" label="控制器型號">
            <Input placeholder="例如 0i-MF Plus、840D sl、TNC 640、M80V" maxLength={60} />
          </Form.Item>
          <Form.Item name="name" label="名稱">
            <Input placeholder="空白時用「機種名稱 標準參數」" maxLength={200} />
          </Form.Item>
        </Form>
      </Modal>
    </Space>
  );
}
