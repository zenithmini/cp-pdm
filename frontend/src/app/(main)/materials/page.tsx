"use client";

import { DownloadOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Col, Form, Input, InputNumber, Modal, Popconfirm, Row, Select, Space, Switch, Table, Tabs, Tag, Typography } from "antd";
import { useCallback, useEffect, useState } from "react";
import { api, PROCESS_KINDS, type Material, type ProcessKind, type ProcessOption } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

const price = (v: number | null) => (v == null ? <Typography.Text type="secondary">未填</Typography.Text> : `${v.toLocaleString()} 元/kg`);

function MaterialModal({
  open,
  item,
  categories,
  onClose,
  onSaved,
}: {
  open: boolean;
  item: Material | null;
  categories: string[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (!open) return;
    form.resetFields();
    form.setFieldsValue(item ?? { is_active: true });
  }, [open, item, form]);
  const save = async () => {
    const v = await form.validateFields();
    setSaving(true);
    try {
      const json = {
        ...v,
        price_per_kg: v.price_per_kg ?? null,
        name: v.name ?? "",
        standard: v.standard ?? "",
        note: v.note ?? "",
        category: v.category ?? "",
        yield_strength: v.yield_strength ?? null,
        tensile_strength: v.tensile_strength ?? null,
        elastic_modulus: v.elastic_modulus ?? null,
        shear_modulus: v.shear_modulus ?? null,
      };
      await api(item ? `/api/materials/${item.id}` : "/api/materials", { method: item ? "PUT" : "POST", json });
      message.success("已儲存材料");
      onSaved();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  };
  return (
    <Modal title={item ? `編輯材料 ${item.code}` : "新增材料"} open={open} onOk={save} onCancel={onClose} okText="儲存" confirmLoading={saving} destroyOnClose width={640}>
      <Form form={form} layout="vertical" data-testid="material-form">
        <Row gutter={12}>
          <Col span={12}>
            <Form.Item
              name="code"
              label="代號"
              rules={[{ required: true, whitespace: true, message: "請填寫代號" }]}
              extra={item?.used ? "已有料號使用，代號不能修改" : "料號材質欄填這個"}
            >
              <Input maxLength={40} disabled={!!item?.used} placeholder="例如 S45C" />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="name" label="名稱">
              <Input maxLength={100} placeholder="例如 機械構造用碳鋼" />
            </Form.Item>
          </Col>
        </Row>
        <Row gutter={12}>
          <Col span={8}>
            <Form.Item name="category" label="分類">
              <Select allowClear options={categories.map((c) => ({ value: c, label: c }))} />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="density" label="密度（g/cm³）" rules={[{ required: true, message: "請填寫密度" }]}>
              <InputNumber min={0.01} step={0.01} style={{ width: "100%" }} />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="price_per_kg" label="每公斤單價（元）">
              <InputNumber min={0} step={1} style={{ width: "100%" }} data-testid="material-price" />
            </Form.Item>
          </Col>
        </Row>
        <Typography.Text type="secondary" style={{ display: "block", marginBottom: 8 }}>
          強度資料（機構計算帶入用；預設為典型值，以材料證明或規範為準）
        </Typography.Text>
        <Row gutter={12}>
          {(
            [
              ["yield_strength", "降伏強度 MPa"],
              ["tensile_strength", "抗拉強度 MPa"],
              ["elastic_modulus", "楊氏係數 GPa"],
              ["shear_modulus", "剛性係數 GPa"],
            ] as const
          ).map(([k, label]) => (
            <Col span={6} key={k}>
              <Form.Item name={k} label={label}>
                <InputNumber min={0.01} style={{ width: "100%" }} data-testid={`material-${k}`} />
              </Form.Item>
            </Col>
          ))}
        </Row>
        <Form.Item name="standard" label="標準">
          <Input maxLength={100} placeholder="例如 JIS G4051" />
        </Form.Item>
        <Form.Item name="note" label="備註">
          <Input.TextArea rows={2} />
        </Form.Item>
        <Form.Item name="is_active" label="使用中" valuePropName="checked">
          <Switch />
        </Form.Item>
      </Form>
    </Modal>
  );
}

function OptionModal({ open, kind, item, onClose, onSaved }: { open: boolean; kind: ProcessKind; item: ProcessOption | null; onClose: () => void; onSaved: () => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (!open) return;
    form.resetFields();
    form.setFieldsValue(item ?? { is_active: true });
  }, [open, item, form]);
  const save = async () => {
    const v = await form.validateFields();
    setSaving(true);
    try {
      const json = { ...v, kind, price_per_kg: v.price_per_kg ?? null, note: v.note ?? "" };
      await api(item ? `/api/process-options/${item.id}` : "/api/process-options", { method: item ? "PUT" : "POST", json });
      message.success("已儲存");
      onSaved();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  };
  const label = PROCESS_KINDS[kind];
  return (
    <Modal title={item ? `編輯${label}` : `新增${label}`} open={open} onOk={save} onCancel={onClose} okText="儲存" confirmLoading={saving} destroyOnClose>
      <Form form={form} layout="vertical" data-testid="option-form">
        <Form.Item name="name" label="名稱" rules={[{ required: true, whitespace: true, message: "請填寫名稱" }]} extra={item?.used ? "改名時已使用的料號會一起更新" : undefined}>
          <Input maxLength={100} />
        </Form.Item>
        <Form.Item name="price_per_kg" label="每公斤單價（元）" extra="估價時加在材料每公斤單價上；空白則不計入">
          <InputNumber min={0} step={1} style={{ width: "100%" }} />
        </Form.Item>
        <Form.Item name="note" label="備註">
          <Input.TextArea rows={2} />
        </Form.Item>
        <Form.Item name="is_active" label="使用中" valuePropName="checked">
          <Switch />
        </Form.Item>
      </Form>
    </Modal>
  );
}

export default function MaterialsPage() {
  const user = useCurrentUser();
  const editable = canEdit(user);
  const { message } = App.useApp();
  const [tab, setTab] = useState<"materials" | ProcessKind>("materials");
  const [materials, setMaterials] = useState<Material[]>([]);
  const [categories, setCategories] = useState<string[]>([]);
  const [options, setOptions] = useState<ProcessOption[]>([]);
  const [loading, setLoading] = useState(false);
  const [editMat, setEditMat] = useState<Material | null | undefined>(undefined);
  const [editOpt, setEditOpt] = useState<ProcessOption | null | undefined>(undefined);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [m, o] = await Promise.all([api<{ items: Material[]; categories: string[] }>("/api/materials"), api<ProcessOption[]>("/api/process-options")]);
      setMaterials(m.items);
      setCategories(m.categories);
      setOptions(o);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [message]);
  useEffect(() => {
    load();
  }, [load]);

  const remove = async (path: string) => {
    try {
      const r = await api<{ result: string }>(path, { method: "DELETE" });
      message.success(r.result === "deleted" ? "已刪除" : "已有料號使用，改為停用");
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  };

  const actions = (onEdit: () => void, path: string) =>
    editable && (
      <Space>
        <Button size="small" onClick={onEdit}>
          編輯
        </Button>
        <Popconfirm title="刪除？已被料號使用的會改為停用" onConfirm={() => remove(path)}>
          <Button size="small" danger>
            刪除
          </Button>
        </Popconfirm>
      </Space>
    );

  const materialTable = (
    <Table<Material>
      rowKey="id"
      size="middle"
      loading={loading}
      dataSource={materials}
      pagination={false}
      columns={[
        {
          title: "代號",
          dataIndex: "code",
          width: 120,
          render: (v, m) => (
            <Space>
              <Typography.Text strong>{v}</Typography.Text>
              {!m.is_active && <Tag>停用</Tag>}
            </Space>
          ),
        },
        { title: "名稱", dataIndex: "name" },
        { title: "分類", dataIndex: "category", width: 90 },
        { title: "密度 g/cm³", dataIndex: "density", width: 100, align: "right" },
        { title: "標準", dataIndex: "standard", width: 120 },
        { title: "每公斤單價", dataIndex: "price_per_kg", width: 120, align: "right", render: price },
        { title: "降伏 MPa", dataIndex: "yield_strength", width: 90, align: "right", render: (v) => v ?? "—" },
        { title: "抗拉 MPa", dataIndex: "tensile_strength", width: 90, align: "right", render: (v) => v ?? "—" },
        { title: "E GPa", dataIndex: "elastic_modulus", width: 80, align: "right", render: (v) => v ?? "—" },
        { title: "料號數", dataIndex: "used", width: 80, align: "right" },
        { title: "", width: 140, render: (_, m) => actions(() => setEditMat(m), `/api/materials/${m.id}`) },
      ]}
    />
  );

  const optionTable = (kind: ProcessKind) => (
    <>
      {editable && (
        <Button icon={<PlusOutlined />} style={{ marginBottom: 12 }} onClick={() => setEditOpt(null)} data-testid={`option-new-${kind}`}>
          新增{PROCESS_KINDS[kind]}
        </Button>
      )}
      <Table<ProcessOption>
        rowKey="id"
        size="middle"
        loading={loading}
        dataSource={options.filter((o) => o.kind === kind)}
        pagination={false}
        columns={[
          {
            title: "名稱",
            dataIndex: "name",
            render: (v, o) => (
              <Space>
                {v}
                {!o.is_active && <Tag>停用</Tag>}
              </Space>
            ),
          },
          { title: "每公斤單價", dataIndex: "price_per_kg", width: 140, align: "right", render: price },
          { title: "備註", dataIndex: "note" },
          { title: "料號數", dataIndex: "used", width: 80, align: "right" },
          { title: "", width: 140, render: (_, o) => actions(() => setEditOpt(o), `/api/process-options/${o.id}`) },
        ]}
      />
    </>
  );

  return (
    <Card
      title="材料與處理"
      extra={
        <Space>
          <Button icon={<DownloadOutlined />} href="/api/materials/export.xlsx">
            匯出
          </Button>
          {editable && tab === "materials" && (
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setEditMat(null)} data-testid="material-new">
              新增材料
            </Button>
          )}
        </Space>
      }
    >
      <Typography.Paragraph type="secondary">
        料號的材質選這裡的代號，就能用體積換算重量；每公斤單價用來估算自製件成本（BOM「重量與成本」）。處理單價加在材料單價上。
      </Typography.Paragraph>
      <Tabs
        activeKey={tab}
        onChange={(k) => setTab(k as typeof tab)}
        items={[
          { key: "materials", label: `材料（${materials.filter((m) => m.is_active).length}）`, children: materialTable },
          { key: "heat", label: "熱處理", children: optionTable("heat") },
          { key: "surface", label: "表面處理", children: optionTable("surface") },
        ]}
      />
      <MaterialModal
        open={editMat !== undefined}
        item={editMat ?? null}
        categories={categories}
        onClose={() => setEditMat(undefined)}
        onSaved={() => {
          setEditMat(undefined);
          load();
        }}
      />
      <OptionModal
        open={editOpt !== undefined}
        kind={tab === "materials" ? "surface" : tab}
        item={editOpt ?? null}
        onClose={() => setEditOpt(undefined)}
        onSaved={() => {
          setEditOpt(undefined);
          load();
        }}
      />
    </Card>
  );
}
