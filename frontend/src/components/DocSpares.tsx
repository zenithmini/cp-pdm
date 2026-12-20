"use client";

import WarrantyPolicyCard from "@/components/WarrantyPolicyCard";
import { DeleteOutlined, EditOutlined, ImportOutlined } from "@ant-design/icons";
import { Alert, App, Button, Form, Input, InputNumber, Modal, Popconfirm, Select, Space, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import LifecycleTag from "@/components/LifecycleTag";
import {
  api,
  SPARE_CATEGORY,
  SPARE_QTY_MODE,
  type SpareCandidate,
  type SpareCategory,
  type SpareDef,
  type SpareQtyMode,
} from "@/lib/api";

const catOptions = (Object.keys(SPARE_CATEGORY) as SpareCategory[]).map((k) => ({ value: k, label: SPARE_CATEGORY[k].label }));
const modeOptions = (Object.keys(SPARE_QTY_MODE) as SpareQtyMode[]).map((k) => ({ value: k, label: SPARE_QTY_MODE[k] }));

type SparePick = { checked: boolean; category: SpareCategory; qty_mode: SpareQtyMode; qty_value: number };
const key = (c: { kind: string; id: number }) => `${c.kind}-${c.id}`;

/** 文件頁「備品」分頁（P47）：機種（頂層組立）的建議備品，可從 BOM 帶入。 */
export default function DocSpares({ docId, editable }: { docId: number; editable: boolean }) {
  const { message } = App.useApp();
  const [rows, setRows] = useState<SpareDef[]>([]);
  const [loading, setLoading] = useState(true);
  const [cands, setCands] = useState<SpareCandidate[] | null>(null);
  const [picks, setPicks] = useState<Record<string, SparePick>>({});
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<SpareDef | null>(null);
  const [form] = Form.useForm();

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setRows(await api<SpareDef[]>(`/api/documents/${docId}/spares`));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [docId, message]);

  useEffect(() => {
    load();
  }, [load]);

  async function openBulk() {
    try {
      const cs = await api<SpareCandidate[]>(`/api/documents/${docId}/spares/candidates`);
      setPicks(
        Object.fromEntries(
          cs.map((c) => [
            key(c),
            { checked: c.suggested, category: c.default_category, qty_mode: c.kind === "part" && c.quantity > 1 ? "ratio" : "fixed", qty_value: c.kind === "part" && c.quantity > 1 ? 0.5 : 1 },
          ]),
        ),
      );
      setCands(cs);
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  function setPick(k: string, patch: Partial<SparePick>) {
    setPicks((p) => ({ ...p, [k]: { ...p[k], ...patch } }));
  }

  async function saveBulk() {
    if (!cands) return;
    const items = cands
      .filter((c) => !c.defined && picks[key(c)]?.checked)
      .map((c) => {
        const p = picks[key(c)];
        return {
          [c.kind === "part" ? "part_id" : "document_id"]: c.id,
          category: p.category,
          qty_mode: p.qty_mode,
          qty_value: p.qty_value,
        };
      });
    setBusy(true);
    try {
      const r = await api<{ added: number; items: SpareDef[] }>(`/api/documents/${docId}/spares/bulk`, { method: "POST", json: { items } });
      setRows(r.items);
      message.success(`已加入 ${r.added} 項備品`);
      setCands(null);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function saveEdit() {
    if (!editing) return;
    const v = await form.validateFields();
    setBusy(true);
    try {
      setRows(await api<SpareDef[]>(`/api/spares/defs/${editing.id}`, { method: "PUT", json: { ...v, interval_months: v.interval_months ?? null } }));
      setEditing(null);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function remove(d: SpareDef) {
    try {
      setRows(await api<SpareDef[]>(`/api/spares/defs/${d.id}`, { method: "DELETE" }));
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  const checked = cands ? cands.filter((c) => !c.defined && picks[key(c)]?.checked).length : 0;
  return (
    <Space direction="vertical" style={{ width: "100%" }} data-testid="doc-spares">
      <WarrantyPolicyCard docId={docId} editable={editable} />
      <Space style={{ justifyContent: "space-between", width: "100%" }}>
        <Typography.Text type="secondary">
          這個機種出貨後建議客戶準備的備品。機台頁會依每台實際組態（含改裝後的版次）算出數量與價格。
        </Typography.Text>
        {editable && (
          <Button icon={<ImportOutlined />} onClick={openBulk} data-testid="spares-from-bom">
            從 BOM 帶入
          </Button>
        )}
      </Space>
      <Table<SpareDef>
        rowKey="id"
        size="small"
        loading={loading}
        dataSource={rows}
        pagination={false}
        locale={{ emptyText: "還沒有定義備品" }}
        columns={[
          {
            title: "圖號／料號",
            width: 170,
            render: (_, d) => (
              <Space size={4}>
                <Link href={d.link}>{d.number}</Link>
                <LifecycleTag lifecycle={d.lifecycle} />
              </Space>
            ),
          },
          { title: "名稱", dataIndex: "name" },
          { title: "類別", width: 100, render: (_, d) => <Tag color={SPARE_CATEGORY[d.category]?.color}>{d.category_label}</Tag> },
          { title: "建議數量", dataIndex: "rule_text", width: 150 },
          { title: "更換週期", width: 90, render: (_, d) => (d.interval_months ? `${d.interval_months} 個月` : "—") },
          { title: "說明", dataIndex: "note", ellipsis: true },
          ...(editable
            ? [
                {
                  title: "",
                  width: 90,
                  render: (_: unknown, d: SpareDef) => (
                    <Space size={0}>
                      <Button
                        type="text"
                        size="small"
                        icon={<EditOutlined />}
                        data-testid={`spare-edit-${d.number}`}
                        onClick={() => setEditing(d)}
                      />
                      <Popconfirm title={`刪除備品 ${d.number}？`} onConfirm={() => remove(d)}>
                        <Button type="text" size="small" danger icon={<DeleteOutlined />} />
                      </Popconfirm>
                    </Space>
                  ),
                },
              ]
            : []),
        ]}
      />

      <Modal
        title="從 BOM 帶入備品"
        width={960}
        open={!!cands}
        onCancel={() => setCands(null)}
        onOk={saveBulk}
        okText={`加入 ${checked} 項`}
        okButtonProps={{ disabled: !checked, loading: busy, "data-testid": "spares-bulk-ok" } as never}
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message="依機種最新發行版的多階 BOM 列出；外購件有設定「預設備品類別」的已預先勾選。比例是「機台裝用量 × 比例」，無條件進位、最少 1。"
        />
        <Table<SpareCandidate>
          rowKey={key}
          size="small"
          dataSource={cands ?? []}
          pagination={false}
          scroll={{ y: 420 }}
          rowSelection={{
            selectedRowKeys: (cands ?? []).filter((c) => c.defined || picks[key(c)]?.checked).map(key),
            getCheckboxProps: (c) => ({ disabled: c.defined, "data-testid": `cand-check-${c.number}` }) as never,
            onSelect: (c, sel) => setPick(key(c), { checked: sel }),
            onSelectAll: (sel) => (cands ?? []).filter((c) => !c.defined).forEach((c) => setPick(key(c), { checked: sel })),
          }}
          columns={[
            {
              title: "圖號／料號",
              width: 160,
              render: (_, c) => (
                <Space size={4}>
                  {c.number}
                  {c.defined && <Tag>已定義</Tag>}
                </Space>
              ),
            },
            { title: "名稱", dataIndex: "name", ellipsis: true },
            { title: "類型", width: 70, render: (_, c) => (c.kind === "part" ? "外購件" : "零件") },
            { title: "裝用量", width: 80, align: "right", render: (_, c) => `${c.quantity} ${c.unit}` },
            {
              title: "類別",
              width: 120,
              render: (_, c) =>
                c.defined ? null : (
                  <Select
                    size="small"
                    style={{ width: 105 }}
                    value={picks[key(c)]?.category}
                    options={catOptions}
                    onChange={(v) => setPick(key(c), { category: v })}
                  />
                ),
            },
            {
              title: "建議數量",
              width: 230,
              render: (_, c) =>
                c.defined ? null : (
                  <Space size={4}>
                    <Select
                      size="small"
                      style={{ width: 125 }}
                      value={picks[key(c)]?.qty_mode}
                      options={modeOptions}
                      onChange={(v) => setPick(key(c), { qty_mode: v, qty_value: v === "ratio" ? 0.5 : 1 })}
                      data-testid={`cand-mode-${c.number}`}
                    />
                    <InputNumber
                      size="small"
                      style={{ width: 80 }}
                      min={0.01}
                      step={picks[key(c)]?.qty_mode === "ratio" ? 0.1 : 1}
                      value={picks[key(c)]?.qty_value}
                      onChange={(v) => setPick(key(c), { qty_value: v ?? 1 })}
                      data-testid={`cand-value-${c.number}`}
                    />
                  </Space>
                ),
            },
          ]}
        />
      </Modal>

      <Modal
        title={`修改備品 ${editing?.number ?? ""}`}
        open={!!editing}
        onCancel={() => setEditing(null)}
        onOk={saveEdit}
        destroyOnClose
        okButtonProps={{ loading: busy, "data-testid": "spare-edit-ok" } as never}
      >
        <Form form={form} layout="vertical" preserve={false} initialValues={editing ?? undefined}>
          <Form.Item name="category" label="類別" rules={[{ required: true }]}>
            <Select options={catOptions} />
          </Form.Item>
          <Space>
            <Form.Item name="qty_mode" label="數量規則" rules={[{ required: true }]}>
              <Select options={modeOptions} style={{ width: 160 }} />
            </Form.Item>
            <Form.Item name="qty_value" label="數量或比例" rules={[{ required: true }]}>
              <InputNumber min={0.01} style={{ width: 120 }} data-testid="spare-edit-value" />
            </Form.Item>
            <Form.Item name="interval_months" label="更換週期（月）">
              <InputNumber min={1} max={240} style={{ width: 120 }} />
            </Form.Item>
          </Space>
          <Form.Item name="note" label="說明">
            <Input.TextArea rows={2} maxLength={1000} />
          </Form.Item>
        </Form>
      </Modal>
    </Space>
  );
}
