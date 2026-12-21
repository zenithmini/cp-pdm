"use client";

import { DeleteOutlined, PlusOutlined, SnippetsOutlined } from "@ant-design/icons";
import { App, Button, Input, Modal, Select, Space, Table, Tag, Tooltip, Typography } from "antd";
import FitNominalInput, { convertFitRows } from "@/components/FitInput";
import { GaugeSelect } from "@/components/Gauges";
import { inspectionKey, SpcLinkTag } from "@/components/Spc";
import { SpecialTag } from "@/components/ControlPlan";
import { useState } from "react";
import { qcJudgeItem, qcJudgeValue, qcLimits, type QcItem, type QcItemType, type QcMark, type SpcDocLink } from "@/lib/api";

/** 編輯中的一列：數字欄位用字串，方便輸入負號與小數點。 */
export interface QcDraft {
  balloon: string;
  characteristic: string;
  item_type: QcItemType;
  nominal: string;
  upper_tol: string;
  lower_tol: string;
  unit: string;
  instrument: string;
  gauge_id?: number | null;
  note: string;
  values: string[];
  /** P81：管制計畫的特殊特性（唯讀，不送回後端） */
  special?: string;
}

const s = (v: number | string | null | undefined) => (v === null || v === undefined ? "" : String(v));
const n = (v: string) => (v.trim() === "" || Number.isNaN(Number(v)) ? null : Number(v));

export function toDrafts(items: QcItem[]): QcDraft[] {
  return items.map((it) => ({
    balloon: it.balloon,
    characteristic: it.characteristic,
    item_type: it.item_type,
    nominal: s(it.nominal),
    upper_tol: s(it.upper_tol),
    lower_tol: s(it.lower_tol),
    unit: it.unit,
    instrument: it.instrument,
    gauge_id: it.gauge_id ?? null,
    note: it.note,
    values: it.values.map(s),
    special: it.special ?? "",
  }));
}

export function fromDrafts(rows: QcDraft[], sampleSize: number) {
  return rows.map(({ special: _special, ...r }) => ({
    ...r,
    nominal: r.item_type === "variable" ? r.nominal.trim() || null : null,
    upper_tol: r.item_type === "variable" ? r.upper_tol.trim() || null : null,
    lower_tol: r.item_type === "variable" ? r.lower_tol.trim() || null : null,
    values: r.values.slice(0, sampleSize).map((v) => (v.trim() === "" ? null : v.trim())),
  }));
}

function judgeRow(r: QcDraft, sampleSize: number): { marks: QcMark[]; judge: QcMark; lo: number | null; hi: number | null } {
  const it = { item_type: r.item_type, nominal: n(r.nominal), upper_tol: n(r.upper_tol), lower_tol: n(r.lower_tol) };
  const marks = Array.from({ length: sampleSize }, (_, j) => qcJudgeValue(it, r.values[j] ?? ""));
  const [lo, hi] = qcLimits(it);
  return { marks, judge: qcJudgeItem(marks), lo, hi };
}

const MARK_TAG: Record<QcMark, { color: string; text: string }> = {
  ok: { color: "green", text: "OK" },
  ng: { color: "red", text: "NG" },
  pending: { color: "default", text: "未量" },
};

const EMPTY: QcDraft = { balloon: "", characteristic: "", item_type: "variable", nominal: "", upper_tol: "", lower_tol: "", unit: "mm", instrument: "", note: "", values: [] };

/** 檢驗項目表格：泡泡號、規格、量具與各樣品量測值，判定即時顯示。 */
export default function InspectionItemsEditor({
  rows,
  sampleSize,
  editable,
  onChange,
  spc,
}: {
  rows: QcDraft[];
  sampleSize: number;
  editable: boolean;
  onChange: (rows: QcDraft[]) => void;
  /** P80：已完成的檢驗單顯示 SPC 連結 */
  spc?: { links: SpcDocLink[]; documentId: number; canCreate: boolean };
}) {
  const { message } = App.useApp();
  const [pasting, setPasting] = useState(false);
  const [pasteText, setPasteText] = useState("");

  const set = (i: number, patch: Partial<QcDraft>) => onChange(rows.map((r, k) => (k === i ? { ...r, ...patch } : r)));
  const setValue = (i: number, j: number, v: string) => {
    const values = [...rows[i].values];
    while (values.length < sampleSize) values.push("");
    values[j] = v;
    set(i, { values });
  };

  const applyPaste = async () => {
    const parsed = pasteText
      .split(/\r?\n/)
      .map((line) => line.split("\t").map((c) => c.trim()))
      .filter((c) => c.some((x) => x))
      .map(([balloon = "", characteristic = "", nominal = "", upper = "", lower = "", unit = "", instrument = ""]) => ({
        ...EMPTY,
        balloon,
        characteristic,
        item_type: (nominal ? "variable" : "attribute") as QcItemType,
        nominal,
        upper_tol: upper.replace("+", ""),
        lower_tol: lower,
        unit: nominal ? unit || "mm" : unit,
        instrument,
      }));
    onChange([...rows.filter((r) => r.characteristic || r.balloon), ...(await convertFitRows(parsed))]);
    setPasting(false);
    setPasteText("");
  };

  const ro = !editable;
  const sampleCols = Array.from({ length: sampleSize }, (_, j) => ({
    title: `樣品 ${j + 1}`,
    key: `v${j}`,
    width: 96,
    render: (_: unknown, r: QcDraft, i: number) => {
      const mark = judgeRow(r, sampleSize).marks[j];
      const v = r.values[j] ?? "";
      if (r.item_type === "attribute")
        return (
          <Select
            size="small"
            value={v || undefined}
            disabled={ro}
            allowClear
            placeholder="—"
            style={{ width: 80 }}
            status={mark === "ng" ? "error" : undefined}
            onChange={(x) => setValue(i, j, x ?? "")}
            data-testid={`qc-val-${i}-${j}`}
            options={[
              { value: "ok", label: "OK" },
              { value: "ng", label: "NG" },
            ]}
          />
        );
      return (
        <Input
          size="small"
          value={v}
          readOnly={ro}
          status={mark === "ng" ? "error" : undefined}
          style={mark === "ng" ? { color: "#cf1322", fontWeight: 600 } : undefined}
          onChange={(e) => setValue(i, j, e.target.value)}
          data-testid={`qc-val-${i}-${j}`}
        />
      );
    },
  }));

  return (
    <>
      <Table<QcDraft>
        rowKey={(_, i) => String(i)}
        size="small"
        pagination={false}
        dataSource={rows}
        scroll={{ x: 1000 + sampleSize * 96 }}
        data-testid="qc-items"
        columns={[
          {
            title: "泡泡號",
            width: 70,
            render: (_, r, i) => <Input size="small" value={r.balloon} readOnly={ro} onChange={(e) => set(i, { balloon: e.target.value })} data-testid={`qc-balloon-${i}`} />,
          },
          {
            title: "檢驗項目",
            width: 180,
            render: (_, r, i) => (
              <Space size={4} style={{ width: "100%" }}>
                <SpecialTag mark={r.special} />
                <Input size="small" value={r.characteristic} readOnly={ro} placeholder="例：軸徑 φ20 h7" onChange={(e) => set(i, { characteristic: e.target.value })} data-testid={`qc-name-${i}`} />
                {spc && r.item_type === "variable" && (r.balloon || r.characteristic) && (
                  <SpcLinkTag links={spc.links} source="inspection" documentId={spc.documentId} matchKey={inspectionKey(r)} canCreate={spc.canCreate} />
                )}
              </Space>
            ),
          },
          {
            title: "類型",
            width: 84,
            render: (_, r, i) => (
              <Select
                size="small"
                value={r.item_type}
                disabled={ro}
                style={{ width: 72 }}
                onChange={(t) => set(i, { item_type: t, values: [] })}
                data-testid={`qc-type-${i}`}
                options={[
                  { value: "variable", label: "計量" },
                  { value: "attribute", label: "計數" },
                ]}
              />
            ),
          },
          {
            title: "公稱",
            width: 96,
            render: (_, r, i) =>
              r.item_type === "variable" ? (
                <FitNominalInput
                  value={r.nominal}
                  readOnly={ro}
                  onChange={(v) => set(i, { nominal: v })}
                  onConvert={(t) => set(i, r.upper_tol.trim() || r.lower_tol.trim() ? { nominal: t.nominal } : t)}
                  onError={(m) => message.warning(m)}
                  testid={`qc-nominal-${i}`}
                />
              ) : (
                "—"
              ),
          },
          {
            title: "上公差",
            width: 80,
            render: (_, r, i) =>
              r.item_type === "variable" ? <Input size="small" value={r.upper_tol} readOnly={ro} placeholder="+0" onChange={(e) => set(i, { upper_tol: e.target.value })} data-testid={`qc-upper-${i}`} /> : "—",
          },
          {
            title: "下公差",
            width: 80,
            render: (_, r, i) =>
              r.item_type === "variable" ? <Input size="small" value={r.lower_tol} readOnly={ro} placeholder="-0" onChange={(e) => set(i, { lower_tol: e.target.value })} data-testid={`qc-lower-${i}`} /> : "—",
          },
          {
            title: "範圍",
            width: 130,
            render: (_, r) => {
              const { lo, hi } = judgeRow(r, sampleSize);
              return lo === null || hi === null ? (
                <Typography.Text type="secondary">—</Typography.Text>
              ) : (
                <Typography.Text style={{ fontSize: 12 }}>
                  {+lo.toFixed(6)} ～ {+hi.toFixed(6)} {r.unit}
                </Typography.Text>
              );
            },
          },
          {
            title: "量具",
            width: 170,
            render: (_, r, i) =>
              ro ? (
                <Typography.Text style={{ fontSize: 12 }}>{r.instrument}</Typography.Text>
              ) : (
                <Space direction="vertical" size={2} style={{ width: "100%" }}>
                  <GaugeSelect
                    size="small"
                    value={r.gauge_id}
                    style={{ width: "100%", minWidth: 0 }}
                    testid={`qc-gauge-${i}`}
                    onChange={(id, g) => set(i, { gauge_id: id, instrument: g ? `${g.number} ${g.name}` : r.gauge_id ? "" : r.instrument })}
                  />
                  {!r.gauge_id && (
                    <Input size="small" value={r.instrument} placeholder="或手填量具" onChange={(e) => set(i, { instrument: e.target.value })} />
                  )}
                </Space>
              ),
          },
          ...sampleCols,
          {
            title: "判定",
            width: 70,
            render: (_, r) => {
              const j = judgeRow(r, sampleSize).judge;
              return <Tag color={MARK_TAG[j].color}>{MARK_TAG[j].text}</Tag>;
            },
          },
          ...(editable
            ? [
                {
                  title: "",
                  key: "del",
                  width: 44,
                  render: (_: unknown, __: QcDraft, i: number) => (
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
          <Button size="small" icon={<PlusOutlined />} onClick={() => onChange([...rows, { ...EMPTY }])} data-testid="qc-add-item">
            新增項目
          </Button>
          <Button size="small" icon={<SnippetsOutlined />} onClick={() => setPasting(true)} data-testid="qc-paste">
            從 Excel 貼上
          </Button>
        </Space>
      )}
      <Modal title="從 Excel 貼上檢驗項目" open={pasting} onOk={applyPaste} okText="加入" onCancel={() => setPasting(false)} destroyOnHidden>
        <Typography.Paragraph type="secondary">
          每列一項，欄位依序：泡泡號、檢驗項目、公稱、上公差、下公差、單位、量具（Tab 分隔，從 Excel 複製即可）。公稱空白的列視為計數項目（例如外觀）；公稱可以寫配合（例如 20H7），上下公差空白時依 ISO 286 換算。
        </Typography.Paragraph>
        <Input.TextArea rows={8} value={pasteText} onChange={(e) => setPasteText(e.target.value)} data-testid="qc-paste-text" />
      </Modal>
    </>
  );
}
