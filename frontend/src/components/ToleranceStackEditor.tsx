"use client";

import { DeleteOutlined, PlusOutlined, SnippetsOutlined, SelectOutlined } from "@ant-design/icons";
import { App, Button, Empty, Input, List, Modal, Select, Space, Table, Tooltip, Typography } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import DocPicker from "@/components/DocPicker";
import FitNominalInput, { convertFitRows } from "@/components/FitInput";
import { api, tsFmt, type TsContribution, type TsDim, type TsDocBrief, type TsItem } from "@/lib/api";

/** 編輯中的一列：數字欄位用字串，方便輸入負號與小數點。 */
export interface TsDraft {
  label: string;
  balloon: string;
  direction: 1 | -1;
  nominal: string;
  upper_tol: string;
  lower_tol: string;
  note: string;
  document: Pick<TsDocBrief, "id" | "doc_number" | "title"> | null;
}

const s = (v: number | null | undefined) => (v === null || v === undefined ? "" : String(v));
export const tsNum = (v: string) => (v.trim() === "" || Number.isNaN(Number(v)) ? null : Number(v));

export function toDrafts(items: TsItem[]): TsDraft[] {
  return items.map((it) => ({
    label: it.label,
    balloon: it.balloon,
    direction: it.direction,
    nominal: s(it.nominal),
    upper_tol: s(it.upper_tol),
    lower_tol: s(it.lower_tol),
    note: it.note,
    document: it.document,
  }));
}

export function fromDrafts(rows: TsDraft[]) {
  return rows.map((r) => ({
    label: r.label,
    balloon: r.balloon,
    direction: r.direction,
    nominal: r.nominal.trim() || null,
    upper_tol: r.upper_tol.trim() || null,
    lower_tol: r.lower_tol.trim() || null,
    note: r.note,
    document_id: r.document?.id ?? null,
  }));
}

/** 給 tsCalc 用的數字版本。 */
export function draftNumbers(rows: TsDraft[]) {
  return rows.map((r) => ({
    direction: r.direction,
    nominal: tsNum(r.nominal),
    upper_tol: tsNum(r.upper_tol) ?? 0,
    lower_tol: tsNum(r.lower_tol) ?? 0,
  }));
}

const EMPTY: TsDraft = { label: "", balloon: "", direction: 1, nominal: "", upper_tol: "", lower_tol: "", note: "", document: null };

function rowRange(r: TsDraft): [number, number] | null {
  const nom = tsNum(r.nominal);
  if (nom === null) return null;
  const hi = nom + (tsNum(r.upper_tol) ?? 0);
  const lo = nom + (tsNum(r.lower_tol) ?? 0);
  return r.direction === 1 ? [lo, hi] : [-hi, -lo];
}

/** 選零件並從它的首件檢驗項目帶入尺寸。 */
function PartDimModal({
  open,
  row,
  onClose,
  onApply,
}: {
  open: boolean;
  row: TsDraft | null;
  onClose: () => void;
  onApply: (patch: Partial<TsDraft>) => void;
}) {
  const [doc, setDoc] = useState<TsDraft["document"]>(null);
  const [dims, setDims] = useState<TsDim[] | null>(null);

  useEffect(() => {
    if (open) setDoc(row?.document ?? null);
  }, [open, row]);

  useEffect(() => {
    setDims(null);
    if (!open || !doc) return;
    api<{ items: TsDim[] }>(`/api/tolerance-stacks/dims?document_id=${doc.id}`)
      .then((r) => setDims(r.items))
      .catch(() => setDims([]));
  }, [open, doc]);

  return (
    <Modal
      title="零件與尺寸"
      open={open}
      onCancel={onClose}
      destroyOnHidden
      footer={
        <Space>
          <Button onClick={onClose}>取消</Button>
          <Button type="primary" onClick={() => onApply({ document: doc })} data-testid="ts-part-ok">
            只設定零件
          </Button>
        </Space>
      }
    >
      <Typography.Paragraph type="secondary" style={{ marginBottom: 8 }}>
        零件改版發行後，確認過的分析會標示「需重新確認」。外購件或手填尺寸可以不選。
      </Typography.Paragraph>
      <DocPicker
        maxCount={1}
        value={doc ? [doc.id] : []}
        initial={doc ? [{ id: doc.id, doc_number: doc.doc_number, title: doc.title, doc_type: "model_3d", state: "released", revision: "" }] : []}
        onChange={(ids) => {
          const id = ids[0];
          if (!id) return setDoc(null);
          api<TsDocBrief>(`/api/documents/${id}`)
            .then((d) => setDoc({ id: d.id, doc_number: d.doc_number, title: d.title }))
            .catch(() => undefined);
        }}
      />
      {doc && (
        <div style={{ marginTop: 12 }} data-testid="ts-dims">
          <Typography.Text strong>從首件檢驗帶入尺寸</Typography.Text>
          {dims && dims.length === 0 ? (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="這個零件還沒有含計量項目的檢驗單" />
          ) : (
            <List
              size="small"
              loading={dims === null}
              dataSource={dims ?? []}
              renderItem={(d, i) => (
                <List.Item
                  actions={[
                    <Button
                      key="use"
                      size="small"
                      data-testid={`ts-dim-${i}`}
                      onClick={() =>
                        onApply({
                          document: doc,
                          label: d.label,
                          balloon: d.balloon,
                          nominal: String(d.nominal),
                          upper_tol: String(d.upper_tol),
                          lower_tol: String(d.lower_tol),
                        })
                      }
                    >
                      帶入
                    </Button>,
                  ]}
                >
                  <span>
                    {d.balloon && <Typography.Text type="secondary">#{d.balloon} </Typography.Text>}
                    {d.label}　{tsFmt(d.nominal)}
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      {" "}
                      {d.upper_tol >= 0 ? "+" : ""}
                      {tsFmt(d.upper_tol)} / {d.lower_tol >= 0 ? "+" : ""}
                      {tsFmt(d.lower_tol)} {d.unit}・{d.source}
                    </Typography.Text>
                  </span>
                </List.Item>
              )}
            />
          )}
        </div>
      )}
    </Modal>
  );
}

/** 尺寸鏈表格：方向、公稱、上下公差，最大最小與貢獻度即時顯示。 */
export default function ToleranceStackEditor({
  rows,
  editable,
  unit,
  contributions,
  onChange,
}: {
  rows: TsDraft[];
  editable: boolean;
  unit: string;
  contributions: (TsContribution | null)[] | undefined;
  onChange: (rows: TsDraft[]) => void;
}) {
  const [pasting, setPasting] = useState(false);
  const [pasteText, setPasteText] = useState("");
  const [picking, setPicking] = useState<number | null>(null);

  const { message } = App.useApp();
  const set = (i: number, patch: Partial<TsDraft>) => onChange(rows.map((r, k) => (k === i ? { ...r, ...patch } : r)));

  const applyPaste = async () => {
    const parsed = pasteText
      .split(/\r?\n/)
      .map((line) => line.split("\t").map((c) => c.trim()))
      .filter((c) => c.some((x) => x))
      .map(([label = "", dir = "+", nominal = "", upper = "", lower = ""]) => ({
        ...EMPTY,
        label,
        direction: (/^(-|−|減|負)/.test(dir) ? -1 : 1) as 1 | -1,
        nominal,
        upper_tol: upper.replace("+", ""),
        lower_tol: lower.replace("+", ""),
      }));
    onChange([...rows.filter((r) => r.label || r.nominal), ...(await convertFitRows(parsed))]);
    setPasting(false);
    setPasteText("");
  };

  const ro = !editable;
  const num = (i: number, key: "nominal" | "upper_tol" | "lower_tol", placeholder: string) => (
    <Input
      size="small"
      value={rows[i][key]}
      readOnly={ro}
      placeholder={placeholder}
      status={rows[i][key].trim() !== "" && tsNum(rows[i][key]) === null ? "error" : undefined}
      onChange={(e) => set(i, { [key]: e.target.value })}
      data-testid={`ts-${key}-${i}`}
    />
  );

  return (
    <>
      <Table<TsDraft>
        rowKey={(_, i) => String(i)}
        size="small"
        pagination={false}
        dataSource={rows}
        tableLayout="fixed"
        scroll={{ x: 1180 }}
        data-testid="ts-items"
        columns={[
          { title: "#", width: 40, render: (_, __, i) => i + 1 },
          {
            title: "泡泡號",
            width: 70,
            render: (_, r, i) => <Input size="small" value={r.balloon} readOnly={ro} onChange={(e) => set(i, { balloon: e.target.value })} />,
          },
          {
            title: "尺寸名稱",
            width: 180,
            render: (_, r, i) => (
              <Input size="small" value={r.label} readOnly={ro} placeholder="例：軸承寬 B" onChange={(e) => set(i, { label: e.target.value })} data-testid={`ts-label-${i}`} />
            ),
          },
          {
            title: "零件",
            width: 170,
            render: (_, r, i) => (
              <Space size={4} style={{ width: "100%", justifyContent: "space-between" }}>
                {r.document ? (
                  <Tooltip title={r.document.title}>
                    <Link href={`/documents/${r.document.id}`} style={{ fontSize: 12 }}>
                      {r.document.doc_number}
                    </Link>
                  </Tooltip>
                ) : (
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    —
                  </Typography.Text>
                )}
                {editable && (
                  <Tooltip title="選零件／從檢驗帶入尺寸">
                    <Button size="small" type="text" icon={<SelectOutlined />} onClick={() => setPicking(i)} data-testid={`ts-pick-${i}`} />
                  </Tooltip>
                )}
              </Space>
            ),
          },
          {
            title: "方向",
            width: 76,
            render: (_, r, i) => (
              <Select
                size="small"
                value={r.direction}
                disabled={ro}
                style={{ width: 62 }}
                onChange={(d) => set(i, { direction: d })}
                data-testid={`ts-dir-${i}`}
                options={[
                  { value: 1, label: "＋" },
                  { value: -1, label: "−" },
                ]}
              />
            ),
          },
          {
            title: "公稱",
            width: 96,
            render: (_, r, i) => (
              <FitNominalInput
                value={r.nominal}
                readOnly={ro}
                onChange={(v) => set(i, { nominal: v })}
                onConvert={(t) => set(i, r.upper_tol.trim() || r.lower_tol.trim() ? { nominal: t.nominal } : t)}
                onError={(m) => message.warning(m)}
                testid={`ts-nominal-${i}`}
              />
            ),
          },
          { title: "上公差", width: 84, render: (_, __, i) => num(i, "upper_tol", "+0") },
          { title: "下公差", width: 84, render: (_, __, i) => num(i, "lower_tol", "-0") },
          {
            title: `最小～最大（${unit}）`,
            width: 150,
            render: (_, r) => {
              const rg = rowRange(r);
              return rg ? (
                <Typography.Text style={{ fontSize: 12, fontVariantNumeric: "tabular-nums" }}>
                  {tsFmt(rg[0])} ～ {tsFmt(rg[1])}
                </Typography.Text>
              ) : (
                <Typography.Text type="secondary">—</Typography.Text>
              );
            },
          },
          {
            title: <Tooltip title="RSS 貢獻度＝t²／Σt²（t 為半公差）">RSS 貢獻</Tooltip>,
            width: 84,
            align: "right",
            render: (_, __, i) => {
              const c = contributions?.[i];
              return c ? <span style={{ fontVariantNumeric: "tabular-nums" }}>{c.rss_pct.toFixed(1)}%</span> : "—";
            },
          },
          {
            title: "備註",
            width: 140,
            render: (_, r, i) => <Input size="small" value={r.note} readOnly={ro} onChange={(e) => set(i, { note: e.target.value })} />,
          },
          ...(editable
            ? [
                {
                  title: "",
                  key: "del",
                  width: 44,
                  render: (_: unknown, __: TsDraft, i: number) => (
                    <Tooltip title="刪除這一項">
                      <Button size="small" type="text" danger icon={<DeleteOutlined />} onClick={() => onChange(rows.filter((_, k) => k !== i))} />
                    </Tooltip>
                  ),
                },
              ]
            : []),
        ]}
      />
      {editable && (
        <Space style={{ marginTop: 8 }}>
          <Button size="small" icon={<PlusOutlined />} onClick={() => onChange([...rows, { ...EMPTY }])} data-testid="ts-add-item">
            新增尺寸
          </Button>
          <Button size="small" icon={<SnippetsOutlined />} onClick={() => setPasting(true)} data-testid="ts-paste">
            從 Excel 貼上
          </Button>
        </Space>
      )}
      <Modal title="從 Excel 貼上尺寸" open={pasting} onOk={applyPaste} okText="加入" onCancel={() => setPasting(false)} destroyOnHidden>
        <Typography.Paragraph type="secondary">
          每列一個尺寸，欄位依序：尺寸名稱、方向（+ 或 -）、公稱、上公差、下公差（Tab 分隔，從 Excel 複製即可）。公稱可以寫配合（例如 30H7），上下公差空白時依 ISO 286 換算。
        </Typography.Paragraph>
        <Input.TextArea rows={8} value={pasteText} onChange={(e) => setPasteText(e.target.value)} data-testid="ts-paste-text" />
      </Modal>
      <PartDimModal
        open={picking !== null}
        row={picking !== null ? rows[picking] : null}
        onClose={() => setPicking(null)}
        onApply={(patch) => {
          if (picking !== null) set(picking, patch);
          setPicking(null);
        }}
      />
    </>
  );
}
