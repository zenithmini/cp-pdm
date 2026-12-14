"use client";

import { DeleteOutlined, EditOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Form, Input, InputNumber, Modal, Popconfirm, Select, Space, Switch, Table, Tag, Typography } from "antd";
import { useCallback, useEffect, useState } from "react";
import { api, type BearingFitRow, type CommonFit } from "@/lib/api";

const KIND_COLOR = { clearance: "green", transition: "gold", interference: "volcano" } as const;

/** 公司常用配合表：配合查表與干涉配合工具優先列出。管理員可新增、修改、停用。 */
export function CommonFitsAdmin({ admin }: { admin: boolean }) {
  const { message } = App.useApp();
  const [items, setItems] = useState<CommonFit[]>([]);
  const [editing, setEditing] = useState<CommonFit | "new" | null>(null);
  const [form] = Form.useForm();
  const load = useCallback(() => {
    api<{ items: CommonFit[] }>("/api/fits/common")
      .then((r) => setItems(r.items))
      .catch((e) => message.error(e.message));
  }, [message]);
  useEffect(load, [load]);

  const open = (row: CommonFit | "new") => {
    setEditing(row);
    form.setFieldsValue(row === "new" ? { hole: "H7", shaft: "", usage: "", sort: (items.at(-1)?.sort ?? 0) + 10, is_active: true } : row);
  };
  const save = async () => {
    const v = await form.validateFields();
    try {
      await api(editing === "new" ? "/api/fits/common" : `/api/fits/common/${(editing as CommonFit).id}`, {
        method: editing === "new" ? "POST" : "PUT",
        json: v,
      });
      message.success("已儲存常用配合");
      setEditing(null);
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  };
  const remove = async (id: number) => {
    try {
      await api(`/api/fits/common/${id}`, { method: "DELETE" });
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  };

  return (
    <Card
      size="small"
      title="公司常用配合"
      style={{ marginTop: 16 }}
      extra={
        admin && (
          <Button size="small" icon={<PlusOutlined />} onClick={() => open("new")} data-testid="fit-common-add">
            新增
          </Button>
        )
      }
    >
      <Typography.Paragraph type="secondary" style={{ marginBottom: 8 }}>
        配合查表與干涉配合工具會把這些配合列在最前面；用途寫上公司常見的部位，例如轉盤定位、凸輪軸軸承座、熱裝轉盤。類別依 25 mm 判定，大尺寸可能不同。
      </Typography.Paragraph>
      <Table<CommonFit>
        size="small"
        rowKey="id"
        pagination={false}
        dataSource={items}
        data-testid="fit-common-table"
        columns={[
          { title: "配合", key: "fit", width: 110, render: (_, r) => <b>{`${r.hole}/${r.shaft}`}</b> },
          { title: "類別", dataIndex: "kind_label", width: 100, render: (v, r) => (r.kind ? <Tag color={KIND_COLOR[r.kind]}>{v}</Tag> : "—") },
          { title: "用途", dataIndex: "usage" },
          { title: "排序", dataIndex: "sort", width: 70 },
          { title: "啟用", dataIndex: "is_active", width: 70, render: (v) => (v ? "是" : <Typography.Text type="secondary">停用</Typography.Text>) },
          ...(admin
            ? [
                {
                  title: "",
                  key: "op",
                  width: 90,
                  render: (_: unknown, r: CommonFit) => (
                    <Space size={4}>
                      <Button size="small" type="text" icon={<EditOutlined />} onClick={() => open(r)} data-testid={`fit-common-edit-${r.hole}-${r.shaft}`} />
                      <Popconfirm title="刪除這個常用配合？" onConfirm={() => remove(r.id)}>
                        <Button size="small" type="text" danger icon={<DeleteOutlined />} />
                      </Popconfirm>
                    </Space>
                  ),
                },
              ]
            : []),
        ]}
      />
      <Modal title={editing === "new" ? "新增常用配合" : "修改常用配合"} open={editing !== null} onOk={save} okText="儲存" onCancel={() => setEditing(null)} destroyOnHidden>
        <Form form={form} layout="vertical" preserve={false}>
          <Space>
            <Form.Item name="hole" label="孔公差" rules={[{ required: true, pattern: /^(JS|[A-HJKMNPRSTU])\d{1,2}$/, message: "大寫，例：H7" }]}>
              <Input style={{ width: 120 }} data-testid="fit-common-hole" />
            </Form.Item>
            <Form.Item name="shaft" label="軸公差" rules={[{ required: true, pattern: /^(js|[a-hjkmnprstu])\d{1,2}$/, message: "小寫，例：g6" }]}>
              <Input style={{ width: 120 }} data-testid="fit-common-shaft" />
            </Form.Item>
            <Form.Item name="sort" label="排序">
              <InputNumber style={{ width: 90 }} />
            </Form.Item>
            <Form.Item name="is_active" label="啟用" valuePropName="checked">
              <Switch />
            </Form.Item>
          </Space>
          <Form.Item name="usage" label="用途">
            <Input maxLength={255} data-testid="fit-common-usage" />
          </Form.Item>
        </Form>
      </Modal>
    </Card>
  );
}

const GROUPS = [
  { value: "ball", label: "滾珠（深溝、角接觸）" },
  { value: "roller", label: "滾子（圓錐、圓柱）" },
  { value: "crossed", label: "交叉滾子" },
];
const ROTATE = [
  { value: "inner", label: "內圈旋轉" },
  { value: "outer", label: "外圈旋轉" },
];
const LOAD = [
  { value: "light", label: "輕" },
  { value: "normal", label: "一般" },
  { value: "heavy", label: "重" },
  { value: "any", label: "不分" },
];

/** 軸承配合建議表：依軸承種類、旋轉圈、負荷與內徑上限查建議的軸與殼孔公差。 */
export function BearingFitTable({ admin }: { admin: boolean }) {
  const { message } = App.useApp();
  const [rows, setRows] = useState<(BearingFitRow & { _k: number })[]>([]);
  const [defaults, setDefaults] = useState<BearingFitRow[]>([]);
  const [saving, setSaving] = useState(false);
  const keyed = (rs: BearingFitRow[]) => rs.map((r, i) => ({ ...r, _k: Date.now() + i }));
  useEffect(() => {
    api<{ rows: BearingFitRow[]; defaults: BearingFitRow[] }>("/api/fits/bearing-table")
      .then((r) => {
        setRows(keyed(r.rows));
        setDefaults(r.defaults);
      })
      .catch((e) => message.error(e.message));
  }, [message]);
  const set = (k: number, patch: Partial<BearingFitRow>) => setRows((rs) => rs.map((r) => (r._k === k ? { ...r, ...patch } : r)));
  const save = async () => {
    setSaving(true);
    try {
      const r = await api<{ rows: BearingFitRow[] }>("/api/fits/bearing-table", {
        method: "PUT",
        json: { rows: rows.map(({ _k, ...x }) => x) },
      });
      setRows(keyed(r.rows));
      message.success("已儲存軸承配合建議表");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  };
  const sel = (k: number, field: keyof BearingFitRow, opts: { value: string; label: string }[], v: string, w: number) =>
    admin ? (
      <Select size="small" style={{ width: w }} value={v} options={opts} onChange={(x) => set(k, { [field]: x })} />
    ) : (
      opts.find((o) => o.value === v)?.label ?? v
    );
  return (
    <Card size="small" title="軸承配合建議表" style={{ marginTop: 16 }} data-testid="bearing-fit-table">
      <Typography.Paragraph type="secondary" style={{ marginBottom: 8 }}>
        依 JIS B 1566 與一般軸承型錄整理的常用建議；同一組條件依「內徑上限」由小到大取第一列，空白代表不限。交叉滾子軸承與特殊用途請以廠商型錄為準。
      </Typography.Paragraph>
      <Table
        size="small"
        rowKey="_k"
        pagination={false}
        dataSource={rows}
        scroll={{ y: 360 }}
        columns={[
          { title: "軸承", dataIndex: "group", width: 190, render: (v, r) => sel(r._k, "group", GROUPS, v, 170) },
          { title: "旋轉", dataIndex: "rotate", width: 120, render: (v, r) => sel(r._k, "rotate", ROTATE, v, 100) },
          { title: "負荷", dataIndex: "load", width: 90, render: (v, r) => sel(r._k, "load", LOAD, v, 75) },
          {
            title: "內徑上限 mm",
            dataIndex: "d_max",
            width: 120,
            render: (v, r) =>
              admin ? (
                <InputNumber size="small" style={{ width: 100 }} placeholder="不限" value={v} onChange={(x) => set(r._k, { d_max: x ?? null })} />
              ) : (
                v ?? "不限"
              ),
          },
          {
            title: "軸",
            dataIndex: "shaft",
            width: 90,
            render: (v, r) => (admin ? <Input size="small" style={{ width: 70 }} value={v} onChange={(e) => set(r._k, { shaft: e.target.value })} /> : v),
          },
          {
            title: "殼孔",
            dataIndex: "housing",
            width: 90,
            render: (v, r) => (admin ? <Input size="small" style={{ width: 70 }} value={v} onChange={(e) => set(r._k, { housing: e.target.value })} /> : v),
          },
          ...(admin
            ? [
                {
                  title: "",
                  key: "op",
                  width: 50,
                  render: (_: unknown, r: BearingFitRow & { _k: number }) => (
                    <Button size="small" type="text" danger icon={<DeleteOutlined />} onClick={() => setRows((rs) => rs.filter((x) => x._k !== r._k))} />
                  ),
                },
              ]
            : []),
        ]}
      />
      {admin && (
        <Space style={{ marginTop: 8 }}>
          <Button
            size="small"
            icon={<PlusOutlined />}
            onClick={() => setRows((rs) => [...rs, { group: "ball", rotate: "inner", load: "normal", d_max: null, shaft: "k5", housing: "H7", _k: Date.now() }])}
          >
            新增一列
          </Button>
          <Button size="small" onClick={() => setRows(keyed(defaults))}>
            還原預設
          </Button>
          <Button size="small" type="primary" loading={saving} onClick={save} data-testid="bearing-fit-save">
            儲存建議表
          </Button>
        </Space>
      )}
    </Card>
  );
}
