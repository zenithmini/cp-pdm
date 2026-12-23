"use client";

import { DeleteOutlined, PlusOutlined, SnippetsOutlined, SelectOutlined } from "@ant-design/icons";
import { App, Button, Checkbox, Empty, Input, List, Modal, Select, Space, Table, Tag, Tooltip, Typography } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import DocPicker from "@/components/DocPicker";
import FitNominalInput, { convertFitRows } from "@/components/FitInput";
import {
  api,
  tsFmt,
  TS_DISTS,
  TS_GENERAL,
  TS_KINDS,
  type TsContribution,
  type TsDim,
  type TsDist,
  type TsDocBrief,
  type TsGdtType,
  type TsItem,
  type TsKind,
  type TsSpc,
  type TsStat,
} from "@/lib/api";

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
  /** P96 */
  kind: TsKind;
  gdt_type: string;
  gdt_value: string;
  general_class: string;
  dist: TsDist;
  cpk: string;
  mean_shift: string;
  spc_id: number | null;
  adjust: boolean;
  cost_grade: 1 | 2 | 3;
  alpha: string;
}

/** 線膨脹係數常用值（×10⁻⁶/K）。 */
export const ALPHA_PRESETS = [
  { label: "鋼 11.5", value: "11.5" },
  { label: "鑄鐵 10.5", value: "10.5" },
  { label: "鋁合金 23", value: "23" },
  { label: "不鏽鋼 17.3", value: "17.3" },
];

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
    kind: it.kind ?? "dim",
    gdt_type: it.gdt_type ?? "",
    gdt_value: s(it.gdt_value),
    general_class: it.general_class || "m",
    dist: it.dist ?? "normal",
    cpk: s(it.cpk ?? 1),
    mean_shift: s(it.mean_shift ?? 0),
    spc_id: it.spc_id ?? null,
    adjust: !!it.adjust,
    cost_grade: it.cost_grade ?? 2,
    alpha: s(it.alpha),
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
    kind: r.kind,
    gdt_type: r.kind === "gdt" ? r.gdt_type : "",
    gdt_value: r.kind === "gdt" ? r.gdt_value.trim() || null : null,
    general_class: r.kind === "general" ? r.general_class : "",
    dist: r.dist,
    cpk: r.cpk.trim() || null,
    mean_shift: r.mean_shift.trim() || null,
    spc_id: r.spc_id,
    adjust: r.adjust,
    cost_grade: r.cost_grade,
    alpha: r.alpha.trim() || null,
  }));
}

/** 這一列是否有統計或熱膨脹設定（用來在表格標示）。 */
function statTags(r: TsDraft) {
  const t: string[] = [];
  if (r.dist !== "normal") t.push(TS_DISTS[r.dist]);
  if (r.cpk.trim() && Number(r.cpk) !== 1) t.push(`Cpk ${r.cpk}`);
  if (r.mean_shift.trim() && Number(r.mean_shift) !== 0) t.push(`偏移 ${r.mean_shift}%`);
  if (r.spc_id) t.push("SPC");
  if (r.alpha.trim()) t.push(`α ${r.alpha}`);
  if (r.cost_grade !== 2) t.push(r.cost_grade === 1 ? "容易" : "困難");
  return t;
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

export const EMPTY: TsDraft = {
  label: "",
  balloon: "",
  direction: 1,
  nominal: "",
  upper_tol: "",
  lower_tol: "",
  note: "",
  document: null,
  kind: "dim",
  gdt_type: "",
  gdt_value: "",
  general_class: "m",
  dist: "normal",
  cpk: "1",
  mean_shift: "0",
  spc_id: null,
  adjust: false,
  cost_grade: 2,
  alpha: "",
};

function rowRange(r: TsDraft, conv?: TsConverted | null): [number, number] | null {
  const nom = conv ? conv.nominal : tsNum(r.nominal);
  if (nom === null || nom === undefined) return null;
  const hi = nom + (conv ? conv.upper_tol : (tsNum(r.upper_tol) ?? 0));
  const lo = nom + (conv ? conv.lower_tol : (tsNum(r.lower_tol) ?? 0));
  return r.direction === 1 ? [lo, hi] : [-hi, -lo];
}

/** 後端換算後的上下限（一般公差、幾何公差）。 */
export interface TsConverted {
  nominal: number | null;
  upper_tol: number;
  lower_tol: number;
}

/** 統計與熱膨脹設定（展開列）。 */
function StatRow({
  r,
  ro,
  stat,
  spc,
  spcOptions,
  onChange,
  i,
}: {
  r: TsDraft;
  ro: boolean;
  stat?: TsStat | null;
  spc?: TsSpc | null;
  spcOptions: { value: number; label: string }[];
  onChange: (patch: Partial<TsDraft>) => void;
  i: number;
}) {
  return (
    <Space wrap size={[16, 8]} style={{ padding: "4px 0" }} data-testid={`ts-stat-${i}`}>
      <span>
        分佈{" "}
        <Select
          size="small"
          value={r.dist}
          disabled={ro || !!r.spc_id}
          style={{ width: 90 }}
          onChange={(v) => onChange({ dist: v })}
          options={Object.entries(TS_DISTS).map(([value, label]) => ({ value, label }))}
          data-testid={`ts-dist-${i}`}
        />
      </span>
      <span>
        <Tooltip title="常態分佈時 σ＝半公差 ÷（3 × Cpk）；1.0 等於 ±3σ，量產穩定的製程可用 1.33">Cpk</Tooltip>{" "}
        <Input
          size="small"
          value={r.cpk}
          readOnly={ro}
          disabled={r.dist !== "normal" || !!r.spc_id}
          style={{ width: 64 }}
          onChange={(e) => onChange({ cpk: e.target.value })}
          data-testid={`ts-cpk-${i}`}
        />
      </span>
      <span>
        <Tooltip title="平均值往上限（正）或下限（負）偏移半公差的百分比，例如刀具磨耗、留料加工">平均偏移 %</Tooltip>{" "}
        <Input
          size="small"
          value={r.mean_shift}
          readOnly={ro}
          disabled={!!r.spc_id}
          style={{ width: 64 }}
          onChange={(e) => onChange({ mean_shift: e.target.value })}
        />
      </span>
      <span>
        SPC 實績{" "}
        <Select
          size="small"
          allowClear
          showSearch
          optionFilterProp="label"
          value={r.spc_id ?? undefined}
          disabled={ro}
          placeholder="不使用"
          style={{ width: 220 }}
          onChange={(v) => onChange({ spc_id: v ?? null })}
          options={spcOptions}
          data-testid={`ts-spc-${i}`}
        />
        {spc && !spc.enough && <Typography.Text type="warning"> 資料點不足，改用分佈設定</Typography.Text>}
        {spc?.low && <Tag color="orange" style={{ marginLeft: 4 }}>製程能力不足</Tag>}
      </span>
      <span>
        <Tooltip title="公差分配時，困難的項目分到比較寬的公差">加工難度</Tooltip>{" "}
        <Select
          size="small"
          value={r.cost_grade}
          disabled={ro}
          style={{ width: 80 }}
          onChange={(v) => onChange({ cost_grade: v })}
          options={[
            { value: 1, label: "容易" },
            { value: 2, label: "一般" },
            { value: 3, label: "困難" },
          ]}
        />
      </span>
      <span>
        <Tooltip title="填了才做熱膨脹修正（頁首填溫度差 ΔT）">線膨脹係數 ×10⁻⁶/K</Tooltip>{" "}
        <Select
          size="small"
          allowClear
          value={r.alpha || undefined}
          disabled={ro || r.kind === "gdt"}
          style={{ width: 120 }}
          placeholder="不修正"
          onChange={(v) => onChange({ alpha: v ?? "" })}
          options={ALPHA_PRESETS}
          data-testid={`ts-alpha-${i}`}
        />
      </span>
      <Checkbox checked={r.adjust} disabled={ro} onChange={(e) => onChange({ adjust: e.target.checked })} data-testid={`ts-adjust-${i}`}>
        <Tooltip title="墊片或選配件：用來算墊片分級，公差分配時不調整">調整項（墊片）</Tooltip>
      </Checkbox>
      {stat && (
        <Typography.Text type="secondary" style={{ fontSize: 12, fontVariantNumeric: "tabular-nums" }}>
          平均 {tsFmt(stat.mean)}，σ {tsFmt(stat.sigma)}
          {stat.source === "spc" ? "（SPC 實績）" : ""}
        </Typography.Text>
      )}
    </Space>
  );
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
  converted,
  stats,
  spcInfo,
  gdtTypes,
  onChange,
}: {
  rows: TsDraft[];
  editable: boolean;
  unit: string;
  contributions: (TsContribution | null)[] | undefined;
  converted?: (TsConverted | null)[];
  stats?: (TsStat | null)[];
  spcInfo?: (TsSpc | null)[];
  gdtTypes: TsGdtType[];
  onChange: (rows: TsDraft[]) => void;
}) {
  const [pasting, setPasting] = useState(false);
  const [spcOptions, setSpcOptions] = useState<{ value: number; label: string }[]>([]);
  useEffect(() => {
    api<{ id: number; number: string; name: string }[]>("/api/spc")
      .then((r) => setSpcOptions(r.map((c) => ({ value: c.id, label: `${c.number} ${c.name}` }))))
      .catch(() => undefined);
  }, []);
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
  const conv = (i: number) => (rows[i].kind !== "dim" ? (converted?.[i] ?? null) : null);
  const num = (i: number, key: "nominal" | "upper_tol" | "lower_tol", placeholder: string) =>
    rows[i].kind !== "dim" ? (
      <Typography.Text type="secondary" style={{ fontSize: 12, fontVariantNumeric: "tabular-nums" }} data-testid={`ts-${key}-${i}`}>
        {conv(i) ? `${(conv(i)?.[key] ?? 0) >= 0 ? "+" : ""}${tsFmt(conv(i)?.[key] ?? 0)}` : "—"}
      </Typography.Text>
    ) : (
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
  const gdtSym = (t: string) => gdtTypes.find((g) => g.value === t);

  return (
    <>
      <Table<TsDraft>
        rowKey={(_, i) => String(i)}
        size="small"
        pagination={false}
        dataSource={rows}
        tableLayout="fixed"
        scroll={{ x: 1300 }}
        data-testid="ts-items"
        expandable={{
          columnWidth: 32,
          expandedRowRender: (r, i) => (
            <StatRow r={r} i={i} ro={ro} stat={stats?.[i]} spc={spcInfo?.[i]} spcOptions={spcOptions} onChange={(patch) => set(i, patch)} />
          ),
        }}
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
            title: <Tooltip title="尺寸；幾何公差（JIS B 0021／ISO 1101，折成 ± 值）；一般公差（JIS B 0405／ISO 2768-1）">種類</Tooltip>,
            width: 190,
            render: (_, r, i) => (
              <Space size={4} direction="vertical" style={{ width: "100%" }}>
                <Select
                  size="small"
                  value={r.kind}
                  disabled={ro}
                  style={{ width: "100%" }}
                  onChange={(k) => set(i, { kind: k, ...(k === "gdt" ? { gdt_type: r.gdt_type || "position", nominal: "" } : {}) })}
                  options={Object.entries(TS_KINDS).map(([value, label]) => ({ value, label }))}
                  data-testid={`ts-kind-${i}`}
                />
                {r.kind === "gdt" && (
                  <Space.Compact size="small" style={{ width: "100%" }}>
                    <Select
                      size="small"
                      value={r.gdt_type || undefined}
                      disabled={ro}
                      style={{ width: "62%" }}
                      onChange={(v) => set(i, { gdt_type: v })}
                      options={gdtTypes.map((g) => ({ value: g.value, label: `${g.symbol} ${g.label}` }))}
                      data-testid={`ts-gdt-type-${i}`}
                    />
                    <Input
                      size="small"
                      value={r.gdt_value}
                      readOnly={ro}
                      placeholder="t"
                      style={{ width: "38%" }}
                      status={r.gdt_value.trim() !== "" && !(Number(r.gdt_value) > 0) ? "error" : undefined}
                      onChange={(e) => set(i, { gdt_value: e.target.value })}
                      data-testid={`ts-gdt-value-${i}`}
                    />
                  </Space.Compact>
                )}
                {r.kind === "gdt" && gdtSym(r.gdt_type) && (
                  <Typography.Text type="secondary" style={{ fontSize: 11 }}>
                    {gdtSym(r.gdt_type)?.note}
                  </Typography.Text>
                )}
                {r.kind === "general" && (
                  <Select
                    size="small"
                    value={r.general_class}
                    disabled={ro}
                    style={{ width: "100%" }}
                    onChange={(v) => set(i, { general_class: v })}
                    options={Object.entries(TS_GENERAL).map(([value, label]) => ({ value, label: `${label}（JIS B 0405）` }))}
                    data-testid={`ts-general-${i}`}
                  />
                )}
                {(statTags(r).length > 0 || r.adjust) && (
                  <Space size={2} wrap>
                    {r.adjust && <Tag color="blue">調整項</Tag>}
                    {statTags(r).map((t) => (
                      <Tag key={t}>{t}</Tag>
                    ))}
                  </Space>
                )}
              </Space>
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
            render: (_, r, i) =>
              r.kind === "gdt" ? (
                <Typography.Text type="secondary">0</Typography.Text>
              ) : (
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
            render: (_, r, i) => {
              const rg = rowRange(r, conv(i));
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
            title: <Tooltip title="統計貢獻度＝σ²／Σσ²（依各項分佈與 Cpk 換算 σ）">統計貢獻</Tooltip>,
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
