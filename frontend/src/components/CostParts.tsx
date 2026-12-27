"use client";

import { App, Col, Form, Input, InputNumber, Modal, Row, Table, Tag, Tooltip, Typography } from "antd";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import DocPicker from "@/components/DocPicker";
import OptionPicker from "@/components/OptionPicker";
import ProjectSelect from "@/components/ProjectSelect";
import {
  api,
  COST_CATS,
  ESTIMATE_STATUS,
  fmtMoney,
  type CostCat,
  type CostEstimate,
  type CostMissing,
  type CostPart,
  type CostRow,
  type CostSummary,
  type DocRef,
  type EstimateStatus,
  type Project,
} from "@/lib/api";

export const CAT5: CostCat[] = ["material", "treatment", "machining", "purchased", "assembly"];
const catOf = (k: CostPart) => COST_CATS.find((c) => c.key === k)!;

export function EstimateStatusTag({ status }: { status: EstimateStatus }) {
  const s = ESTIMATE_STATUS[status];
  return <Tag color={s.color}>{s.label}</Tag>;
}

/** 成本結構：一條水平堆疊條（固定類別順序與顏色、分段間 2px 間隙、hover 顯示金額），下方圖例表列出金額與占比。 */
export function CostBar({ summary, height = 18 }: { summary: CostSummary; height?: number }) {
  const parts = COST_CATS.filter((c) => (summary.categories[c.key] ?? 0) > 0);
  const total = parts.reduce((s, c) => s + summary.categories[c.key], 0);
  const [hover, setHover] = useState<CostPart | null>(null);
  if (!total) return <Typography.Text type="secondary">還沒有成本資料</Typography.Text>;
  return (
    <div data-testid="cost-bar">
      <div style={{ display: "flex", gap: 2, height, width: "100%" }}>
        {parts.map((c, i) => {
          const v = summary.categories[c.key];
          return (
            <Tooltip key={c.key} title={`${c.label}：${fmtMoney(v)} 元（${(summary.share[c.key] * 100).toFixed(1)}%）`}>
              <div
                onMouseEnter={() => setHover(c.key)}
                onMouseLeave={() => setHover(null)}
                style={{
                  flex: `${v} 0 0`,
                  minWidth: 3,
                  background: c.color,
                  opacity: hover && hover !== c.key ? 0.45 : 1,
                  borderRadius: i === 0 ? "4px 0 0 4px" : i === parts.length - 1 ? "0 4px 4px 0" : 0,
                  transition: "opacity .15s",
                }}
              />
            </Tooltip>
          );
        })}
      </div>
      <div
        style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(190px, 1fr))", gap: "6px 16px", marginTop: 10 }}
        data-testid="cost-legend"
      >
        {parts.map((c) => (
          <div
            key={c.key}
            onMouseEnter={() => setHover(c.key)}
            onMouseLeave={() => setHover(null)}
            style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 13, whiteSpace: "nowrap" }}
          >
            <span style={{ width: 10, height: 10, borderRadius: 2, background: c.color, flex: "none" }} />
            <span>{c.label}</span>
            <span style={{ marginLeft: "auto", fontVariantNumeric: "tabular-nums" }}>{fmtMoney(summary.categories[c.key])}</span>
            <Typography.Text type="secondary" style={{ fontSize: 12, width: 44, textAlign: "right" }}>
              {(summary.share[c.key] * 100).toFixed(1)}%
            </Typography.Text>
          </div>
        ))}
      </div>
    </div>
  );
}

type TreeRow = CostRow & { key: string; children?: TreeRow[] };

export function toTree(rows: CostRow[]): TreeRow[] {
  const root: TreeRow[] = [];
  const byPath = new Map<string, TreeRow>();
  for (const r of rows) {
    const node: TreeRow = { ...r, key: r.path };
    byPath.set(r.path, node);
    const parent = r.path.includes(".") ? byPath.get(r.path.slice(0, r.path.lastIndexOf("."))) : undefined;
    if (parent) (parent.children ??= []).push(node);
    else root.push(node);
  }
  return root;
}

const KIND: Record<CostRow["kind"], string> = { make: "自製", buy: "外購", assy: "組立", unknown: "未對應" };
const SOURCE: Record<string, string> = { estimate: "估", manual: "手填", part: "單價", sum: "加總" };

/** 成本明細樹表：每列的單件成本拆成五個類別，最後是單件與小計。 */
export function CostTree({ rows, testid = "cost-tree" }: { rows: CostRow[]; testid?: string }) {
  const data = useMemo(() => toTree(rows), [rows]);
  const allKeys = useMemo(() => rows.filter((r) => r.kind === "assy").map((r) => r.path), [rows]);
  const [expanded, setExpanded] = useState<React.Key[]>(allKeys);
  useEffect(() => setExpanded(allKeys), [allKeys]);
  return (
    <Table<TreeRow>
      size="small"
      rowKey="key"
      dataSource={data}
      pagination={false}
      scroll={{ x: 1180 }}
      data-testid={testid}
      expandable={{ expandedRowKeys: expanded, onExpandedRowsChange: (k) => setExpanded([...k]) }}
      columns={[
        { title: "項次", dataIndex: "path", width: 110 },
        {
          title: "圖號／料號",
          width: 240,
          render: (_, r) => (
            <span data-testid={`cost-row-${r.path}`}>
              {r.document_id ? <Link href={`/documents/${r.document_id}`}>{r.number}</Link> : r.part_id ? <Link href={`/parts/${r.part_id}`}>{r.number}</Link> : r.number}
              <Typography.Text type="secondary" style={{ marginLeft: 6 }}>
                {r.name}
              </Typography.Text>
            </span>
          ),
        },
        { title: "類型", dataIndex: "kind", width: 64, render: (k: CostRow["kind"]) => KIND[k] },
        { title: "總數", dataIndex: "total_quantity", width: 70, align: "right" },
        ...CAT5.map((k) => ({
          title: (
            <span style={{ whiteSpace: "nowrap" }}>
              <span style={{ display: "inline-block", width: 8, height: 8, borderRadius: 2, background: catOf(k).color, marginRight: 4 }} />
              {catOf(k).label.replace("熱處理／表面處理", "處理").replace("（含委外）", "")}
            </span>
          ),
          width: 86,
          align: "right" as const,
          render: (_: unknown, r: TreeRow) => (r.unit[k] ? fmtMoney(r.unit[k]) : <Typography.Text type="secondary">—</Typography.Text>),
        })),
        {
          title: "單件",
          width: 100,
          align: "right",
          render: (_, r) => (
            <span style={{ whiteSpace: "nowrap" }}>
              {r.partial && (
                <Tooltip title="部分資料缺，只加總有資料的部分">
                  <Tag color="gold" style={{ marginInlineEnd: 4 }}>
                    缺
                  </Tag>
                </Tooltip>
              )}
              {fmtMoney(r.unit_cost)}
            </span>
          ),
        },
        { title: "小計", dataIndex: "total_cost", width: 100, align: "right", render: (v: number) => <b>{fmtMoney(v)}</b> },
        {
          title: "來源",
          width: 140,
          render: (_, r) => (
            <span style={{ whiteSpace: "nowrap" }}>
              {r.source && <Tag style={{ marginInlineEnd: 4 }}>{SOURCE[r.source]}</Tag>}
              {r.ops.length > 0 && (
                <Tooltip
                  title={
                    <div>
                      {r.ops.map((o) => (
                        <div key={o.seq}>
                          {o.seq} {o.work_center || "委外"} {o.description}：{o.unit_cost == null ? "缺費率" : `${fmtMoney(o.unit_cost, 1)} 元`}
                        </div>
                      ))}
                    </div>
                  }
                >
                  <Tag color="blue">途程 {r.ops.length}</Tag>
                </Tooltip>
              )}
              {r.note && (
                <Tooltip title={r.note}>
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    {r.note.length > 10 ? `${r.note.slice(0, 10)}…` : r.note}
                  </Typography.Text>
                </Tooltip>
              )}
            </span>
          ),
        },
      ]}
    />
  );
}

/** 缺資料清單：連到料號或外購件補資料。 */
export function MissingTable({ rows }: { rows: CostMissing[] }) {
  return (
    <Table<CostMissing>
      size="small"
      rowKey={(r, i) => `${r.path}-${i}`}
      dataSource={rows}
      pagination={false}
      data-testid="cost-missing"
      locale={{ emptyText: "資料齊全" }}
      columns={[
        {
          title: "程度",
          dataIndex: "level",
          width: 70,
          render: (l: string) => (l === "error" ? <Tag color="red">缺</Tag> : <Tag color="gold">提醒</Tag>),
        },
        { title: "項次", dataIndex: "path", width: 90 },
        { title: "圖號／料號", dataIndex: "number", width: 200 },
        { title: "名稱", dataIndex: "name" },
        { title: "原因", dataIndex: "reason" },
        {
          title: "",
          width: 110,
          render: (_, r) =>
            r.part_id ? (
              <Link href={`/parts/${r.part_id}`}>補外購件單價</Link>
            ) : r.reason.includes("工作中心") || r.reason.includes("匯率") ? (
              <Link href="/work-centers">設定費率匯率</Link>
            ) : r.item_id || r.document_id ? (
              <Link href={`/items?q=${encodeURIComponent(r.number.split(" ")[0])}`}>補料號資料</Link>
            ) : null,
        },
      ]}
    />
  );
}

/** 新增估算單：整機、選配、批量、管銷、預備、利潤率。 */
export function EstimateModal({
  open,
  initialDoc,
  onClose,
  onSaved,
}: {
  open: boolean;
  initialDoc?: DocRef | null;
  onClose: () => void;
  onSaved: (e: CostEstimate) => void;
}) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [projects, setProjects] = useState<Project[]>([]);
  const top = Form.useWatch("top_document_id", form) as number[] | undefined;
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (open) api<Project[]>("/api/projects").then(setProjects).catch(() => undefined);
  }, [open]);
  async function ok() {
    const v = await form.validateFields();
    setSaving(true);
    try {
      const e = await api<CostEstimate>("/api/cost-estimates", {
        method: "POST",
        json: { ...v, top_document_id: v.top_document_id?.[0], option_value_ids: v.option_value_ids ?? [] },
      });
      message.success(`已建立 ${e.number}`);
      onSaved(e);
    } catch (err) {
      message.error((err as Error).message);
    } finally {
      setSaving(false);
    }
  }
  return (
    <Modal
      title="新增成本估算單"
      open={open}
      onOk={ok}
      onCancel={onClose}
      confirmLoading={saving}
      okText="計算並建立"
      okButtonProps={{ "data-testid": "estimate-save" } as never}
      destroyOnHidden
      width={680}
    >
      <Form
        form={form}
        layout="vertical"
        preserve={false}
        key={initialDoc?.id ?? 0}
        initialValues={{ top_document_id: initialDoc ? [initialDoc.id] : undefined, batch_qty: 1, overhead_pct: 15, contingency_pct: 3, margin_pct: 25 }}
      >
        <Row gutter={12}>
          <Col span={24}>
            <Form.Item name="top_document_id" label="整機組立圖號" rules={[{ required: true, message: "請選擇整機" }]}>
              <DocPicker maxCount={1} initial={initialDoc ? [initialDoc] : []} />
            </Form.Item>
          </Col>
          {top?.[0] && (
            <Col span={24}>
              <Form.Item name="option_value_ids" label="選配（P48）" style={{ marginBottom: 8 }}>
                <OptionPicker modelId={top[0]} />
              </Form.Item>
            </Col>
          )}
          <Col span={12}>
            <Form.Item name="title" label="標題（空白時用整機圖號）">
              <Input maxLength={200} data-testid="estimate-title" />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="customer" label="客戶">
              <Input maxLength={100} data-testid="estimate-customer" />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="project_id" label="專案">
              <ProjectSelect projects={projects} allowClear />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="batch_qty" label="批量（台）" tooltip="換線時間依一批要做的件數攤提" rules={[{ required: true }]}>
              <InputNumber min={1} style={{ width: "100%" }} data-testid="estimate-batch" />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="overhead_pct" label="管銷 %">
              <InputNumber min={0} max={500} style={{ width: "100%" }} />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="contingency_pct" label="預備 %">
              <InputNumber min={0} max={500} style={{ width: "100%" }} />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="margin_pct" label="利潤率 %" tooltip="建議售價 = 總成本 ÷（1 − 利潤率）">
              <InputNumber min={-100} max={99} style={{ width: "100%" }} data-testid="estimate-margin" />
            </Form.Item>
          </Col>
        </Row>
      </Form>
    </Modal>
  );
}
