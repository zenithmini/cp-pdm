"use client";

import { DeleteOutlined, PlusOutlined } from "@ant-design/icons";
import { Alert, App, Button, Checkbox, Input, InputNumber, Modal, Select, Space, Table, Typography } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, fmtMoney, WC_KINDS, type Item, type ItemOperationRow, type ItemOperations, type WorkCenter } from "@/lib/api";

type Row = ItemOperationRow & { key: number };
let seq = 0;
const blank = (): Row => ({
  key: ++seq,
  work_center_id: null,
  description: "",
  setup_min: 0,
  cycle_min: 0,
  outsourced: false,
  outsource_price: null,
  outsource_currency: "TWD",
});

/** 料號加工途程（P52）：工作中心、換線分鐘（每批一次）、每件分鐘、委外單價；儲存後顯示單件加工費。 */
export default function ItemOperationsModal({ item, editable, onClose }: { item: Item | null; editable: boolean; onClose: () => void }) {
  const { message } = App.useApp();
  const [wcs, setWcs] = useState<WorkCenter[]>([]);
  const [rows, setRows] = useState<Row[]>([]);
  const [units, setUnits] = useState(1);
  const [result, setResult] = useState<ItemOperations | null>(null);
  const [saving, setSaving] = useState(false);

  async function load(u = units) {
    if (!item) return;
    const r = await api<ItemOperations>(`/api/items/${item.id}/operations?units=${u}`);
    setResult(r);
    return r;
  }

  useEffect(() => {
    if (!item) return;
    setUnits(1);
    setResult(null);
    api<WorkCenter[]>("/api/work-centers").then(setWcs).catch(() => setWcs([]));
    api<ItemOperations>(`/api/items/${item.id}/operations`)
      .then((r) => {
        setResult(r);
        setRows(r.operations.map((o) => ({ ...o, key: ++seq })));
      })
      .catch((e) => message.error(e.message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [item]);

  const set = (key: number, patch: Partial<Row>) => setRows((rs) => rs.map((r) => (r.key === key ? { ...r, ...patch } : r)));

  async function save() {
    if (!item) return;
    setSaving(true);
    try {
      await api(`/api/items/${item.id}/operations`, {
        method: "PUT",
        json: {
          operations: rows.map((r, i) => ({
            seq: (i + 1) * 10,
            work_center_id: r.outsourced ? (r.work_center_id ?? null) : r.work_center_id,
            description: r.description,
            setup_min: r.setup_min ?? 0,
            cycle_min: r.cycle_min ?? 0,
            outsourced: r.outsourced,
            outsource_price: r.outsourced ? r.outsource_price : null,
            outsource_currency: r.outsource_currency || "TWD",
          })),
        },
      });
      const r = await load();
      if (r) setRows(r.operations.map((o) => ({ ...o, key: ++seq })));
      message.success("已儲存加工途程");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  const active = wcs.filter((w) => w.is_active || rows.some((r) => r.work_center_id === w.id));
  return (
    <Modal
      title={item ? `加工途程：${item.number} ${item.name}` : ""}
      open={!!item}
      onCancel={onClose}
      width={980}
      destroyOnHidden
      footer={
        editable
          ? [
              <Button key="c" onClick={onClose}>
                關閉
              </Button>,
              <Button key="s" type="primary" loading={saving} onClick={save} data-testid="ops-save">
                儲存
              </Button>,
            ]
          : null
      }
    >
      <Space direction="vertical" style={{ width: "100%" }} size={12}>
        <Typography.Text type="secondary">
          自製件的加工費 =Σ（換線分鐘 ÷ 一批件數 × 換線費率 ＋ 每件分鐘 × 費率）÷ 60；委外工序直接用委外單價（依匯率換算）。組立料號的途程（組裝、試車）算成組裝費。
          費率在 <Link href="/work-centers">工作中心與匯率</Link> 設定。
        </Typography.Text>
        <Table<Row>
          size="small"
          rowKey="key"
          pagination={false}
          dataSource={rows}
          data-testid="ops-table"
          locale={{ emptyText: "還沒有工序" }}
          columns={[
            { title: "序", width: 44, render: (_, __, i) => (i + 1) * 10 },
            {
              title: "工作中心",
              width: 180,
              render: (_, r, i) => (
                <Select
                  value={r.work_center_id ?? undefined}
                  onChange={(v) => set(r.key, { work_center_id: v ?? null })}
                  allowClear={r.outsourced}
                  disabled={!editable}
                  placeholder={r.outsourced ? "委外（可不選）" : "選擇"}
                  style={{ width: "100%" }}
                  data-testid={`ops-wc-${i}`}
                  options={active.map((w) => ({
                    value: w.id,
                    label: `${w.name}${w.hourly_rate == null ? "（未設費率）" : ""}`,
                    title: `${WC_KINDS[w.kind]}・${w.hourly_rate ?? "—"} 元/時`,
                  }))}
                />
              ),
            },
            {
              title: "說明",
              render: (_, r, i) => (
                <Input value={r.description} disabled={!editable} maxLength={200} onChange={(e) => set(r.key, { description: e.target.value })} data-testid={`ops-desc-${i}`} />
              ),
            },
            {
              title: "換線(分)",
              width: 90,
              render: (_, r, i) => (
                <InputNumber value={r.setup_min} min={0} disabled={!editable || r.outsourced} onChange={(v) => set(r.key, { setup_min: v ?? 0 })} style={{ width: "100%" }} data-testid={`ops-setup-${i}`} />
              ),
            },
            {
              title: "每件(分)",
              width: 90,
              render: (_, r, i) => (
                <InputNumber value={r.cycle_min} min={0} disabled={!editable || r.outsourced} onChange={(v) => set(r.key, { cycle_min: v ?? 0 })} style={{ width: "100%" }} data-testid={`ops-cycle-${i}`} />
              ),
            },
            {
              title: "委外",
              width: 190,
              render: (_, r, i) => (
                <Space size={4}>
                  <Checkbox checked={r.outsourced} disabled={!editable} onChange={(e) => set(r.key, { outsourced: e.target.checked })} data-testid={`ops-out-${i}`} />
                  {r.outsourced && (
                    <>
                      <InputNumber value={r.outsource_price ?? undefined} min={0} placeholder="單價" disabled={!editable} onChange={(v) => set(r.key, { outsource_price: v ?? null })} style={{ width: 84 }} data-testid={`ops-price-${i}`} />
                      <Input value={r.outsource_currency} disabled={!editable} maxLength={8} onChange={(e) => set(r.key, { outsource_currency: e.target.value.toUpperCase() })} style={{ width: 60 }} />
                    </>
                  )}
                </Space>
              ),
            },
            {
              title: "單件費用",
              width: 96,
              align: "right",
              render: (_, r) => {
                const saved = result?.operations.find((o) => o.id === r.id);
                if (!saved) return <Typography.Text type="secondary">儲存後計算</Typography.Text>;
                return saved.unit_cost == null ? <Typography.Text type="danger">{saved.missing}</Typography.Text> : fmtMoney(saved.unit_cost, 1);
              },
            },
            ...(editable
              ? [
                  {
                    title: "",
                    width: 40,
                    render: (_: unknown, r: Row) => (
                      <Button type="text" size="small" icon={<DeleteOutlined />} aria-label="刪除工序" onClick={() => setRows((rs) => rs.filter((x) => x.key !== r.key))} />
                    ),
                  },
                ]
              : []),
          ]}
        />
        {editable && (
          <Button icon={<PlusOutlined />} onClick={() => setRows((rs) => [...rs, blank()])} data-testid="ops-add">
            新增工序
          </Button>
        )}
        {result && result.operations.length > 0 && (
          <Space wrap>
            <Typography.Text>
              一批做
              <InputNumber
                size="small"
                min={1}
                value={units}
                onChange={(v) => {
                  const u = v ?? 1;
                  setUnits(u);
                  load(u);
                }}
                style={{ width: 80, margin: "0 6px" }}
                data-testid="ops-units"
              />
              件時，單件加工費
            </Typography.Text>
            <Typography.Text strong style={{ fontSize: 16 }} data-testid="ops-total">
              {fmtMoney(result.unit_cost, 1)} 元
            </Typography.Text>
            {!result.complete && <Alert type="warning" showIcon message={`有工序缺資料：${result.missing.join("、")}`} style={{ padding: "2px 8px" }} />}
          </Space>
        )}
      </Space>
    </Modal>
  );
}
