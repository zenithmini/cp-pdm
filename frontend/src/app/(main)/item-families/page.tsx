"use client";

import { DeleteOutlined, EditOutlined, MinusCircleOutlined, PlusOutlined } from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  Checkbox,
  Form,
  Input,
  Modal,
  Popconfirm,
  Progress,
  Select,
  Space,
  Statistic,
  Switch,
  Table,
  Tabs,
  Tag,
  Typography,
} from "antd";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import ReuseThumb from "@/components/ReuseThumb";
import {
  api,
  FAMILY_FIELD_TYPES,
  fmtDims,
  type FamilyField,
  type FamilyFieldType,
  type FamilyOverview,
  type ItemFamily,
  type UnclassifiedItem,
} from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

const BBOX = [
  { value: -1, label: "不對應" },
  { value: 0, label: "最大尺寸" },
  { value: 1, label: "第 2 大" },
  { value: 2, label: "最小尺寸" },
];

interface FieldRow extends Omit<FamilyField, "bbox"> {
  bbox: number;
}
interface FamilyForm {
  code: string;
  name: string;
  keywords: string;
  description: string;
  fields: FieldRow[];
}

function FamilyModal({ editing, onClose, onSaved }: { editing: ItemFamily | "new" | null; onClose: () => void; onSaved: () => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm<FamilyForm>();
  const [saving, setSaving] = useState(false);
  const fam = editing && editing !== "new" ? editing : null;
  const initial: FamilyForm = fam
    ? { code: fam.code, name: fam.name, keywords: fam.keywords, description: fam.description, fields: fam.fields.map((f) => ({ ...f, bbox: f.bbox ?? -1 })) }
    : { code: "", name: "", keywords: "", description: "", fields: [{ key: "", label: "", unit: "mm", type: "number", required: true, bbox: -1 }] };

  async function save() {
    const v = await form.validateFields();
    setSaving(true);
    try {
      const body = {
        ...v,
        fields: (v.fields ?? []).map((f) => ({ ...f, bbox: f.type === "number" && f.bbox >= 0 ? f.bbox : null, options: f.type === "select" ? f.options : undefined })),
      };
      if (fam) await api(`/api/item-families/${fam.id}`, { method: "PUT", json: body });
      else await api("/api/item-families", { method: "POST", json: body });
      message.success(fam ? "已修改零件族" : "已新增零件族");
      onSaved();
      onClose();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal
      title={fam ? `修改零件族：${fam.name}` : "新增零件族"}
      open={!!editing}
      onCancel={onClose}
      onOk={save}
      confirmLoading={saving}
      width={920}
      destroyOnClose
      okButtonProps={{ "data-testid": "fam-ok" } as never}
    >
      <Form form={form} layout="vertical" preserve={false} initialValues={initial}>
        <Space wrap align="start">
          <Form.Item name="code" label="代碼" rules={[{ required: true, message: "請填代碼" }]}>
            <Input style={{ width: 140 }} placeholder="SHAFT" data-testid="fam-code" />
          </Form.Item>
          <Form.Item name="name" label="名稱" rules={[{ required: true, message: "請填名稱" }]}>
            <Input style={{ width: 160 }} placeholder="軸" data-testid="fam-name" />
          </Form.Item>
          <Form.Item name="keywords" label="品名關鍵字（建議零件族用，逗號分隔）">
            <Input style={{ width: 420 }} placeholder="軸,心軸,主軸" data-testid="fam-keywords" />
          </Form.Item>
        </Space>
        <Form.Item name="description" label="說明">
          <Input.TextArea autoSize={{ minRows: 1, maxRows: 3 }} />
        </Form.Item>
        <Typography.Text strong>參數範本</Typography.Text>
        <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginBottom: 8 }}>
          外框對應：3D 外框尺寸由大到小排序，例如軸的長度是最大尺寸、外徑是第 2 大；平板的長、寬、厚依序是最大、第 2 大、最小。設定後可以從 3D「帶入」參數。
        </Typography.Paragraph>
        <Form.List name="fields">
          {(rows, { add, remove }) => (
            <Space direction="vertical" size={0} style={{ width: "100%" }}>
              {rows.map((r) => (
                <Space key={r.key} align="baseline" wrap>
                  <Form.Item name={[r.name, "key"]} rules={[{ required: true, message: "代號" }]}>
                    <Input placeholder="代號 D" style={{ width: 90 }} data-testid={`fam-field-key-${r.name}`} />
                  </Form.Item>
                  <Form.Item name={[r.name, "label"]} rules={[{ required: true, message: "名稱" }]}>
                    <Input placeholder="名稱 外徑" style={{ width: 110 }} data-testid={`fam-field-label-${r.name}`} />
                  </Form.Item>
                  <Form.Item name={[r.name, "type"]}>
                    <Select
                      style={{ width: 80 }}
                      options={(Object.keys(FAMILY_FIELD_TYPES) as FamilyFieldType[]).map((k) => ({ value: k, label: FAMILY_FIELD_TYPES[k] }))}
                      data-testid={`fam-field-type-${r.name}`}
                    />
                  </Form.Item>
                  <Form.Item noStyle shouldUpdate>
                    {() => {
                      const t = form.getFieldValue(["fields", r.name, "type"]);
                      return t === "select" ? (
                        <Form.Item name={[r.name, "options"]} rules={[{ required: true, message: "選項" }]}>
                          <Select mode="tags" placeholder="選項（Enter 新增）" style={{ width: 260 }} data-testid={`fam-field-options-${r.name}`} />
                        </Form.Item>
                      ) : t === "number" ? (
                        <Space>
                          <Form.Item name={[r.name, "unit"]}>
                            <Input placeholder="單位" style={{ width: 70 }} />
                          </Form.Item>
                          <Form.Item name={[r.name, "bbox"]}>
                            <Select style={{ width: 110 }} options={BBOX} data-testid={`fam-field-bbox-${r.name}`} />
                          </Form.Item>
                        </Space>
                      ) : null;
                    }}
                  </Form.Item>
                  <Form.Item name={[r.name, "required"]} valuePropName="checked">
                    <Checkbox>必填</Checkbox>
                  </Form.Item>
                  <MinusCircleOutlined onClick={() => remove(r.name)} />
                </Space>
              ))}
              <Button
                type="dashed"
                icon={<PlusOutlined />}
                onClick={() => add({ key: "", label: "", unit: "mm", type: "number", required: false, bbox: -1 })}
                data-testid="fam-field-add"
              >
                加參數
              </Button>
            </Space>
          )}
        </Form.List>
      </Form>
    </Modal>
  );
}

function FamiliesTab({ data, reload, admin }: { data: FamilyOverview | null; reload: () => void; admin: boolean }) {
  const { message } = App.useApp();
  const [editing, setEditing] = useState<ItemFamily | "new" | null>(null);

  async function patch(f: ItemFamily, body: Record<string, unknown>) {
    try {
      await api(`/api/item-families/${f.id}`, { method: "PUT", json: body });
      reload();
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  async function remove(f: ItemFamily) {
    try {
      await api(`/api/item-families/${f.id}`, { method: "DELETE" });
      message.success("已刪除");
      reload();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }}>
      {data && (
        <Space size={32} wrap>
          <Statistic title="有效料號" value={data.items} />
          <Statistic title="已分零件族" value={data.classified} suffix={data.items ? `（${Math.round((data.classified / data.items) * 100)}%）` : ""} />
          <Statistic title="未分類" value={data.unclassified} />
          {admin && (
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setEditing("new")} data-testid="fam-add">
              新增零件族
            </Button>
          )}
        </Space>
      )}
      <Table<ItemFamily>
        size="small"
        rowKey="id"
        pagination={false}
        dataSource={data?.families ?? []}
        columns={[
          { title: "代碼", dataIndex: "code", width: 100, render: (v: string) => <span style={{ fontFamily: "monospace" }}>{v}</span> },
          {
            title: "名稱",
            dataIndex: "name",
            width: 110,
            render: (v: string, f) => (
              <Space size={4}>
                <Link href={`/part-search?family=${f.id}`}>{v}</Link>
                {!f.active && <Tag>停用</Tag>}
              </Space>
            ),
          },
          {
            title: "參數",
            render: (_, f) => (
              <Space size={[4, 4]} wrap data-testid={`fam-fields-${f.code}`}>
                {f.fields.map((x) => (
                  <Tag key={x.key} color={x.required ? "blue" : undefined} style={{ marginInlineEnd: 0 }}>
                    {x.label}（{x.key}）{x.type === "select" ? `：${(x.options ?? []).join("／")}` : x.unit ? ` ${x.unit}` : ""}
                    {x.bbox !== null ? " ⬚" : ""}
                  </Tag>
                ))}
              </Space>
            ),
          },
          { title: "關鍵字", dataIndex: "keywords", width: 180, render: (v: string) => <Typography.Text type="secondary">{v.split(",").join("、") || "—"}</Typography.Text> },
          {
            title: "料號",
            width: 150,
            render: (_, f) =>
              f.item_count ? (
                <Space direction="vertical" size={0} style={{ width: 130 }}>
                  <Link href={`/items?family=${f.id}`}>{f.item_count} 個</Link>
                  <Progress size="small" percent={Math.round((f.complete_count / f.item_count) * 100)} format={(p) => `參數完整 ${p}%`} />
                </Space>
              ) : (
                <Typography.Text type="secondary">0</Typography.Text>
              ),
          },
          ...(admin
            ? [
                {
                  title: "",
                  width: 150,
                  render: (_: unknown, f: ItemFamily) => (
                    <Space size={4}>
                      <Button type="text" size="small" icon={<EditOutlined />} onClick={() => setEditing(f)} data-testid={`fam-edit-${f.code}`} />
                      <Switch size="small" checked={f.active} onChange={(v) => patch(f, { active: v })} checkedChildren="使用" unCheckedChildren="停用" />
                      <Popconfirm title={`刪除零件族「${f.name}」？`} onConfirm={() => remove(f)}>
                        <Button type="text" size="small" danger icon={<DeleteOutlined />} />
                      </Popconfirm>
                    </Space>
                  ),
                },
              ]
            : []),
        ]}
      />
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        藍色是必填參數；⬚ 表示可以從 3D 外框帶入。
      </Typography.Text>
      <FamilyModal editing={editing} onClose={() => setEditing(null)} onSaved={reload} />
    </Space>
  );
}

function UnclassifiedTab({ families, onApplied }: { families: ItemFamily[]; onApplied: () => void }) {
  const { message } = App.useApp();
  const [data, setData] = useState<{ total: number; items: UnclassifiedItem[] } | null>(null);
  const [choice, setChoice] = useState<Record<number, number | undefined>>({});
  const [selected, setSelected] = useState<number[]>([]);
  const [loading, setLoading] = useState(false);

  const load = useCallback(() => {
    setLoading(true);
    api<{ total: number; items: UnclassifiedItem[] }>("/api/item-families/unclassified")
      .then((d) => {
        setData(d);
        setChoice(Object.fromEntries(d.items.map((i) => [i.id, i.suggested_family?.id])));
        setSelected(d.items.filter((i) => i.suggested_family).map((i) => i.id));
      })
      .catch((e) => message.error(e.message))
      .finally(() => setLoading(false));
  }, [message]);
  useEffect(load, [load]);

  const famById = Object.fromEntries(families.map((f) => [f.id, f]));
  const paramsFor = (i: UnclassifiedItem) => {
    const fid = choice[i.id];
    const f = fid ? famById[fid] : undefined;
    if (!f || !i.dims) return {};
    const out: Record<string, number> = {};
    for (const x of f.fields) if (x.type === "number" && x.bbox !== null && x.bbox < i.dims.length) out[x.key] = Math.round(i.dims[x.bbox] * 10) / 10;
    return out;
  };

  async function apply() {
    const rows = (data?.items ?? []).filter((i) => selected.includes(i.id) && choice[i.id]).map((i) => ({ item_id: i.id, family_id: choice[i.id], params: paramsFor(i) }));
    if (!rows.length) return message.warning("請勾選要套用的料號，並選好零件族");
    try {
      const r = await api<{ changed: number }>("/api/item-families/bulk-apply", { method: "POST", json: { rows } });
      message.success(`已套用 ${r.changed} 個料號，缺的參數請到料號頁補齊`);
      load();
      onApplied();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }}>
      <Alert
        type="info"
        showIcon
        message="依品名關鍵字建議零件族，有 3D 外形特徵的料號會一併帶入外框尺寸對應的參數。勾選確認後批次套用；必填參數沒有帶到的之後再補。"
      />
      <Space>
        <Button type="primary" onClick={apply} disabled={!selected.length} data-testid="uncl-apply">
          套用勾選的 {selected.length} 個料號
        </Button>
        {data && <Typography.Text type="secondary">未分類 {data.total} 個（最多列出 300 個）</Typography.Text>}
      </Space>
      <Table<UnclassifiedItem>
        size="small"
        rowKey="id"
        loading={loading}
        dataSource={data?.items ?? []}
        pagination={{ pageSize: 50, hideOnSinglePage: true }}
        rowSelection={{ selectedRowKeys: selected, onChange: (k) => setSelected(k as number[]) }}
        columns={[
          { title: "", width: 52, render: (_, i) => <ReuseThumb c={{ kind: "item", ...i }} size={36} /> },
          {
            title: "料號",
            width: 130,
            render: (_, i) =>
              i.document_id ? (
                <Link href={`/documents/${i.document_id}`} style={{ fontFamily: "monospace" }}>
                  {i.number}
                </Link>
              ) : (
                i.number
              ),
          },
          { title: "品名", dataIndex: "name", width: 140 },
          { title: "材質", dataIndex: "material", width: 80, render: (v: string) => v || "—" },
          { title: "3D 外框", width: 150, render: (_, i) => (i.dims ? fmtDims(i.dims) : <Typography.Text type="secondary">—</Typography.Text>) },
          {
            title: "零件族",
            width: 150,
            render: (_, i) => (
              <Select
                allowClear
                size="small"
                style={{ width: 130 }}
                value={choice[i.id]}
                onChange={(v) => setChoice({ ...choice, [i.id]: v })}
                options={families.filter((f) => f.active).map((f) => ({ value: f.id, label: f.name }))}
                data-testid={`uncl-family-${i.number}`}
              />
            ),
          },
          {
            title: "帶入參數",
            render: (_, i) => {
              const p = paramsFor(i);
              return Object.keys(p).length ? (
                <Typography.Text style={{ fontSize: 12 }}>
                  {Object.entries(p)
                    .map(([k, v]) => `${k}=${v}`)
                    .join("；")}
                </Typography.Text>
              ) : (
                <Typography.Text type="secondary">—</Typography.Text>
              );
            },
          },
        ]}
      />
    </Space>
  );
}

function FamiliesInner() {
  const user = useCurrentUser();
  const router = useRouter();
  const sp = useSearchParams();
  const tab = sp.get("tab") ?? "families";
  const [data, setData] = useState<FamilyOverview | null>(null);
  const { message } = App.useApp();
  const reload = useCallback(() => {
    api<FamilyOverview>("/api/item-families")
      .then(setData)
      .catch((e) => message.error(e.message));
  }, [message]);
  useEffect(reload, [reload]);

  return (
    <Card
      title="零件族與參數範本"
      extra={
        <Link href="/part-search">
          <Button>相似件搜尋</Button>
        </Link>
      }
    >
      <Typography.Paragraph type="secondary">
        把自製件分成軸、軸套、法蘭、平板等零件族，每一族定義參數（外徑、長度、厚度……）。料號填好參數後，就能用範圍找現成的零件，申請圖號時也會依參數推薦相近的料號。
      </Typography.Paragraph>
      <Tabs
        activeKey={tab}
        onChange={(k) => router.replace(`/item-families?tab=${k}`)}
        items={[
          { key: "families", label: "零件族", children: <FamiliesTab data={data} reload={reload} admin={user.role === "admin"} /> },
          ...(canEdit(user)
            ? [
                {
                  key: "unclassified",
                  label: `未分類料號${data ? `（${data.unclassified}）` : ""}`,
                  children: <UnclassifiedTab families={data?.families ?? []} onApplied={reload} />,
                },
              ]
            : []),
        ]}
      />
    </Card>
  );
}

export default function ItemFamiliesPage() {
  return (
    <Suspense>
      <FamiliesInner />
    </Suspense>
  );
}
