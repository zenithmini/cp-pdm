"use client";

import { ArrowDownOutlined, ArrowUpOutlined, DeleteOutlined, DownloadOutlined, FilePdfOutlined, ImportOutlined, PlusOutlined } from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  Empty,
  Input,
  InputNumber,
  List,
  Modal,
  Popconfirm,
  Progress,
  Select,
  Space,
  Spin,
  Table,
  Tabs,
  Tag,
  Tooltip,
  Typography,
} from "antd";
import type { ButtonProps } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import {
  api,
  authUrl,
  CP_PHASES,
  type ControlPlan,
  type CpCandidates,
  type CpGap,
  type CpPhase,
  type CpFmeaCoverage,
  type CpRow,
  type DocumentControlPlan,
  type FmeaRow,
  type SpecialMark,
} from "@/lib/api";
import { GaugeSelect } from "@/components/Gauges";

const STATUS_COLOR: Record<string, string> = { draft: "default", released: "green", obsolete: "red" };
export const SPECIAL_LABEL: Record<string, string> = { CC: "關鍵特性：影響安全或法規", SC: "重要特性：影響功能、精度或組裝" };

/** 特殊特性標記：CC 紅色 ◆、SC 橘色 ▲（檢驗單、指導書、組裝紀錄、SPC、DFMEA 共用）。 */
export function SpecialTag({ mark, style }: { mark?: SpecialMark | string | null; style?: React.CSSProperties }) {
  if (mark !== "CC" && mark !== "SC") return null;
  return (
    <Tooltip title={SPECIAL_LABEL[mark]}>
      <Tag color={mark === "CC" ? "red" : "orange"} style={{ fontWeight: 600, marginInlineEnd: 4, ...style }} data-testid={`special-${mark}`}>
        {mark === "CC" ? "◆ CC" : "▲ SC"}
      </Tag>
    </Tooltip>
  );
}

export function GapList({ gaps, compact }: { gaps: ControlPlan["gaps"]; compact?: boolean }) {
  const items = gaps.items;
  return (
    <Card
      size="small"
      data-testid="cp-gaps"
      title={
        <Space wrap>
          <span>覆蓋率與缺口</span>
          <Progress percent={gaps.coverage_pct} size="small" style={{ width: 140, margin: 0 }} status={gaps.blocking ? "exception" : undefined} />
          <Typography.Text type="secondary">
            已列入 {gaps.covered}／{gaps.total}
          </Typography.Text>
          {gaps.blocking > 0 ? <Tag color="red">必須處理 {gaps.blocking}</Tag> : <Tag color="green">沒有必須處理的缺口</Tag>}
          {gaps.warnings > 0 && <Tag color="gold">提醒 {gaps.warnings}</Tag>}
        </Space>
      }
      style={{ marginBottom: 12 }}
    >
      {items.length === 0 ? (
        <Typography.Text type="secondary">沒有缺口</Typography.Text>
      ) : (
        <List<CpGap>
          size="small"
          dataSource={compact ? items.slice(0, 8) : items}
          renderItem={(g) => (
            <List.Item style={{ padding: "4px 0" }} data-testid={`cp-gap-${g.kind}`}>
              <Space align="start">
                <Tag color={g.level === "block" ? "red" : "gold"}>{g.level === "block" ? "必須處理" : "提醒"}</Tag>
                <span>{g.message}</span>
              </Space>
            </List.Item>
          )}
        />
      )}
    </Card>
  );
}

function specOf(r: CpRow) {
  return r.spec || r.spec_text || "—";
}

/** 唯讀表格（發行版、草稿無權限時）。 */
function ReadTable({ rows }: { rows: CpRow[] }) {
  return (
    <Table<CpRow>
      rowKey={(r) => String(r.id ?? r.seq)}
      size="small"
      pagination={false}
      dataSource={rows}
      scroll={{ x: 1300 }}
      data-testid="cp-read-table"
      columns={[
        { title: "序", dataIndex: "seq", width: 44 },
        { title: "工序／步驟", dataIndex: "process", width: 150 },
        {
          title: "特性",
          width: 200,
          render: (_, r) => (
            <span>
              <SpecialTag mark={r.special} />
              {r.characteristic}
            </span>
          ),
        },
        { title: "類別", width: 60, render: (_, r) => (r.char_type === "process" ? "製程" : "產品") },
        { title: "規格／公差", width: 160, render: (_, r) => specOf(r) },
        { title: "量測技術", dataIndex: "method", width: 110 },
        {
          title: "量具",
          width: 150,
          render: (_, r) =>
            r.gauge ? (
              <Space size={4}>
                <Link href={`/gauges/${r.gauge.id}`}>{r.gauge.number}</Link>
                {r.gauge.validity !== "valid" && <Tag color={r.gauge.validity === "invalid" ? "red" : "gold"}>{r.gauge.validity === "invalid" ? "無效" : "將到期"}</Tag>}
              </Space>
            ) : (
              "—"
            ),
        },
        { title: "樣本數", dataIndex: "sample_size", width: 70 },
        { title: "頻率", dataIndex: "frequency", width: 80 },
        { title: "管制方法", dataIndex: "control_method", width: 160 },
        { title: "反應計畫", dataIndex: "reaction_plan", width: 200, render: (v) => <span style={{ whiteSpace: "pre-wrap" }}>{v}</span> },
        { title: "來源", width: 100, render: (_, r) => <Tag>{r.source_label}</Tag> },
      ]}
    />
  );
}

function blankRow(): CpRow {
  return {
    process: "",
    characteristic: "",
    char_type: "product",
    special: "",
    nominal: null,
    usl: null,
    lsl: null,
    unit: "",
    spec_text: "",
    method: "",
    gauge_id: null,
    sample_size: "",
    frequency: "",
    control_method: "",
    reaction_plan: "",
    source: "manual",
    match_key: "",
    fmea_row_id: null,
    note: "",
  };
}

/** 帶入特性：DFMEA、檢驗項目、指導書量測項三個分頁勾選。 */
function ImportModal({ plan, open, onClose, onAdd }: { plan: ControlPlan; open: boolean; onClose: () => void; onAdd: (rows: CpRow[]) => void }) {
  const { message } = App.useApp();
  const [data, setData] = useState<CpCandidates | null>(null);
  const [sel, setSel] = useState<Record<string, string[]>>({ fmea: [], inspection: [], assembly: [] });
  useEffect(() => {
    if (!open || !plan.document) return;
    setSel({ fmea: [], inspection: [], assembly: [] });
    api<CpCandidates>(`/api/control-plans/candidates?document_id=${plan.document.id}&plan_id=${plan.id}`)
      .then(setData)
      .catch((e) => message.error(e.message));
  }, [open, plan, message]);
  const ok = () => {
    if (!data) return;
    const rows: CpRow[] = [];
    (["fmea", "inspection", "assembly"] as const).forEach((k) => {
      for (const c of data[k] as { key: string; row: Partial<CpRow> }[]) if (sel[k].includes(c.key)) rows.push({ ...blankRow(), ...c.row } as CpRow);
    });
    onAdd(rows);
    onClose();
  };
  const n = sel.fmea.length + sel.inspection.length + sel.assembly.length;
  const rs = (k: string) => ({
    selectedRowKeys: sel[k],
    onChange: (keys: React.Key[]) => setSel((s) => ({ ...s, [k]: keys.map(String) })),
    getCheckboxProps: (r: { in_plan: boolean }) => ({ disabled: r.in_plan }),
  });
  const inPlan = (v: boolean) => (v ? <Tag color="green">已列入</Tag> : null);
  return (
    <Modal
      title="帶入特性"
      open={open}
      onCancel={onClose}
      onOk={ok}
      okText={`加入 ${n} 項`}
      okButtonProps={{ disabled: n === 0, "data-testid": "cp-import-ok" } as ButtonProps}
      width={980}
      destroyOnClose
    >
      {!data ? (
        <Spin />
      ) : (
        <Tabs
          items={[
            {
              key: "fmea",
              label: `DFMEA（${data.fmea.length}）`,
              children: (
                <Table
                  rowKey="key"
                  size="small"
                  pagination={false}
                  dataSource={data.fmea}
                  rowSelection={rs("fmea")}
                  data-testid="cp-cand-fmea"
                  locale={{ emptyText: "這份文件沒有 DFMEA" }}
                  columns={[
                    { title: "項目／功能", dataIndex: "item" },
                    { title: "失效模式", dataIndex: "failure_mode" },
                    { title: "影響", dataIndex: "effect" },
                    { title: "S", dataIndex: "severity", width: 40 },
                    { title: "AP", dataIndex: "ap", width: 44, render: (v) => (v ? <Tag color={v === "H" ? "red" : v === "M" ? "gold" : "default"}>{v}</Tag> : "—") },
                    { title: "建議", width: 80, render: (_, c) => <SpecialTag mark={c.suggest} /> },
                    { title: "", width: 80, render: (_, c) => inPlan(c.in_plan) || (c.high_risk ? <Tag color="volcano">高風險</Tag> : null) },
                  ]}
                />
              ),
            },
            {
              key: "inspection",
              label: `檢驗項目（${data.inspection.length}）`,
              children: (
                <Table
                  rowKey="key"
                  size="small"
                  pagination={false}
                  dataSource={data.inspection}
                  rowSelection={rs("inspection")}
                  data-testid="cp-cand-inspection"
                  locale={{ emptyText: "這份文件還沒有檢驗單" }}
                  columns={[
                    { title: "泡泡號", dataIndex: "balloon", width: 70 },
                    { title: "檢驗項目", dataIndex: "characteristic" },
                    { title: "類型", width: 60, render: (_, c) => (c.item_type === "variable" ? "計量" : "計數") },
                    { title: "規格", dataIndex: "spec" },
                    { title: "", width: 80, render: (_, c) => inPlan(c.in_plan) },
                  ]}
                />
              ),
            },
            {
              key: "assembly",
              label: `指導書量測項（${data.assembly.length}）`,
              children: (
                <Table
                  rowKey="key"
                  size="small"
                  pagination={false}
                  dataSource={data.assembly}
                  rowSelection={rs("assembly")}
                  data-testid="cp-cand-assembly"
                  locale={{ emptyText: "沒有發行中的作業指導書扭力或量測項" }}
                  columns={[
                    { title: "指導書", width: 160, render: (_, c) => `${c.wi.kind_label} ${c.wi.number}` },
                    { title: "步驟", width: 160, render: (_, c) => `${c.step} ${c.step_title}` },
                    { title: "量測項", dataIndex: "label" },
                    { title: "規格", dataIndex: "spec" },
                    { title: "", width: 80, render: (_, c) => inPlan(c.in_plan) },
                  ]}
                />
              ),
            },
          ]}
        />
      )}
    </Modal>
  );
}

function Editor({ plan, fmeas, onSaved }: { plan: ControlPlan; fmeas: DocumentControlPlan["fmeas"]; onSaved: () => void }) {
  const { message } = App.useApp();
  const [title, setTitle] = useState(plan.title);
  const [phase, setPhase] = useState<CpPhase>(plan.phase);
  const [team, setTeam] = useState(plan.team);
  const [fmeaId, setFmeaId] = useState<number | null>(plan.fmea_id);
  const [rows, setRows] = useState<CpRow[]>(plan.rows);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [importing, setImporting] = useState(false);
  const change = (next: CpRow[]) => {
    setRows(next);
    setDirty(true);
  };
  const set = (i: number, patch: Partial<CpRow>) => change(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  const move = (i: number, d: -1 | 1) => {
    const next = [...rows];
    [next[i], next[i + d]] = [next[i + d], next[i]];
    change(next);
  };
  const save = async (quiet = false) => {
    setBusy(true);
    try {
      await api(`/api/control-plans/${plan.id}`, { method: "PUT", json: { title, phase, team, fmea_id: fmeaId, rows } });
      setDirty(false);
      if (!quiet) message.success("已儲存");
      onSaved();
      return true;
    } catch (e) {
      message.error((e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  };
  const release = async () => {
    if (dirty && !(await save(true))) return;
    try {
      await api(`/api/control-plans/${plan.id}/release`, { method: "POST" });
      message.success("已發行");
      onSaved();
    } catch (e) {
      message.error((e as Error).message);
    }
  };
  const remove = async () => {
    try {
      await api(`/api/control-plans/${plan.id}/obsolete`, { method: "POST" });
      onSaved();
    } catch (e) {
      message.error((e as Error).message);
    }
  };
  return (
    <Space direction="vertical" style={{ width: "100%" }} data-testid="cp-editor">
      <Space wrap>
        <Input addonBefore="名稱" value={title} onChange={(e) => (setTitle(e.target.value), setDirty(true))} style={{ width: 340 }} />
        <Select
          value={phase}
          onChange={(v) => (setPhase(v), setDirty(true))}
          style={{ width: 110 }}
          options={(Object.keys(CP_PHASES) as CpPhase[]).map((k) => ({ value: k, label: CP_PHASES[k] }))}
          data-testid="cp-phase"
        />
        <Input addonBefore="核心小組" value={team} onChange={(e) => (setTeam(e.target.value), setDirty(true))} style={{ width: 280 }} placeholder="設計、品保、製造、組裝" />
        <Select
          allowClear
          placeholder="對應 DFMEA"
          value={fmeaId ?? undefined}
          onChange={(v) => (setFmeaId(v ?? null), setDirty(true))}
          style={{ width: 220 }}
          options={fmeas.map((f) => ({ value: f.id, label: `${f.number} ${f.title}` }))}
        />
      </Space>
      <Space wrap>
        <Button icon={<ImportOutlined />} onClick={() => setImporting(true)} disabled={dirty} data-testid="cp-import">
          帶入特性
        </Button>
        <Button icon={<PlusOutlined />} onClick={() => change([...rows, blankRow()])} data-testid="cp-add-row">
          新增一列
        </Button>
        <Button type="primary" loading={busy} onClick={() => save()} disabled={!dirty} data-testid="cp-save">
          儲存
        </Button>
        <Popconfirm title="發行後舊版會作廢，確定發行？" onConfirm={release}>
          <Button disabled={plan.gaps.blocking > 0 && !dirty} data-testid="cp-release">
            發行
          </Button>
        </Popconfirm>
        <Popconfirm title="刪除這份草稿？" onConfirm={remove}>
          <Button danger>刪除草稿</Button>
        </Popconfirm>
        {dirty && <Typography.Text type="warning">尚未儲存（帶入特性前請先儲存）</Typography.Text>}
      </Space>
      {plan.problems.length > 0 && !dirty && (
        <Alert type="info" showIcon message="發行前還要補齊" description={plan.problems.slice(0, 8).join("；")} data-testid="cp-problems" />
      )}
      <Table<CpRow>
        rowKey={(_, i) => String(i)}
        size="small"
        pagination={false}
        dataSource={rows}
        scroll={{ x: 1900 }}
        data-testid="cp-edit-table"
        columns={[
          { title: "序", width: 44, fixed: "left", render: (_, __, i) => i + 1 },
          {
            title: "工序／步驟",
            width: 150,
            render: (_, r, i) => <Input.TextArea autoSize value={r.process} onChange={(e) => set(i, { process: e.target.value })} />,
          },
          {
            title: "特性",
            width: 190,
            render: (_, r, i) => (
              <Input.TextArea autoSize value={r.characteristic} onChange={(e) => set(i, { characteristic: e.target.value })} data-testid={`cp-row-${i}-char`} />
            ),
          },
          {
            title: "類別",
            width: 80,
            render: (_, r, i) => (
              <Select
                size="small"
                value={r.char_type}
                onChange={(v) => set(i, { char_type: v })}
                options={[
                  { value: "product", label: "產品" },
                  { value: "process", label: "製程" },
                ]}
              />
            ),
          },
          {
            title: "特殊",
            width: 90,
            render: (_, r, i) => (
              <Select
                size="small"
                value={r.special}
                onChange={(v) => set(i, { special: v })}
                style={{ width: 80 }}
                data-testid={`cp-row-${i}-special`}
                options={[
                  { value: "", label: "—" },
                  { value: "CC", label: "◆ CC" },
                  { value: "SC", label: "▲ SC" },
                ]}
              />
            ),
          },
          {
            title: "規格（下限～上限／文字）",
            width: 230,
            render: (_, r, i) => (
              <Space direction="vertical" size={2}>
                <Space size={2}>
                  <InputNumber size="small" placeholder="下限" value={r.lsl} onChange={(v) => set(i, { lsl: v })} style={{ width: 80 }} />
                  <span>～</span>
                  <InputNumber size="small" placeholder="上限" value={r.usl} onChange={(v) => set(i, { usl: v })} style={{ width: 80 }} />
                  <Input size="small" placeholder="單位" value={r.unit} onChange={(e) => set(i, { unit: e.target.value })} style={{ width: 54 }} />
                </Space>
                {r.usl == null && r.lsl == null && (
                  <Input size="small" placeholder="非數值規格" value={r.spec_text} onChange={(e) => set(i, { spec_text: e.target.value })} />
                )}
              </Space>
            ),
          },
          { title: "量測技術", width: 120, render: (_, r, i) => <Input size="small" value={r.method} onChange={(e) => set(i, { method: e.target.value })} /> },
          {
            title: "量具",
            width: 200,
            render: (_, r, i) => <GaugeSelect size="small" value={r.gauge_id} onChange={(id) => set(i, { gauge_id: id })} testid={`cp-row-${i}-gauge`} />,
          },
          { title: "樣本數", width: 80, render: (_, r, i) => <Input size="small" value={r.sample_size} onChange={(e) => set(i, { sample_size: e.target.value })} /> },
          { title: "頻率", width: 90, render: (_, r, i) => <Input size="small" value={r.frequency} onChange={(e) => set(i, { frequency: e.target.value })} /> },
          {
            title: "管制方法",
            width: 170,
            render: (_, r, i) => (
              <Input.TextArea autoSize value={r.control_method} onChange={(e) => set(i, { control_method: e.target.value })} data-testid={`cp-row-${i}-control`} />
            ),
          },
          {
            title: "反應計畫",
            width: 200,
            render: (_, r, i) => (
              <Input.TextArea autoSize value={r.reaction_plan} onChange={(e) => set(i, { reaction_plan: e.target.value })} data-testid={`cp-row-${i}-reaction`} />
            ),
          },
          { title: "來源", width: 100, render: (_, r) => <Tag>{r.source_label ?? (r.source === "manual" ? "手動" : r.source)}</Tag> },
          {
            title: "",
            width: 100,
            fixed: "right",
            render: (_, __, i) => (
              <Space size={0}>
                <Button size="small" type="text" icon={<ArrowUpOutlined />} disabled={i === 0} onClick={() => move(i, -1)} />
                <Button size="small" type="text" icon={<ArrowDownOutlined />} disabled={i === rows.length - 1} onClick={() => move(i, 1)} />
                <Button size="small" type="text" danger icon={<DeleteOutlined />} onClick={() => change(rows.filter((_, j) => j !== i))} />
              </Space>
            ),
          },
        ]}
      />
      <ImportModal
        plan={plan}
        open={importing}
        onClose={() => setImporting(false)}
        onAdd={(add) => {
          if (add.length) change([...rows, ...add]);
        }}
      />
    </Space>
  );
}

function Exports({ plan }: { plan: ControlPlan }) {
  return (
    <Space size={4}>
      <Button size="small" icon={<DownloadOutlined />} href={authUrl(`/api/control-plans/${plan.id}/export.xlsx`)} data-testid="cp-export-xlsx">
        Excel
      </Button>
      <Button size="small" icon={<FilePdfOutlined />} href={authUrl(`/api/control-plans/${plan.id}/report.pdf`)} target="_blank" data-testid="cp-export-pdf">
        PDF
      </Button>
    </Space>
  );
}

/** 文件頁「管制計畫」分頁。 */
export default function ControlPlanTab({ docId }: { docId: number }) {
  const { message, modal } = App.useApp();
  const [data, setData] = useState<DocumentControlPlan | null>(null);
  const [loading, setLoading] = useState(true);
  const [phase, setPhase] = useState<CpPhase>("production");
  const load = useCallback(() => {
    setLoading(true);
    api<DocumentControlPlan>(`/api/documents/${docId}/control-plan`)
      .then(setData)
      .catch((e) => message.error(e.message))
      .finally(() => setLoading(false));
  }, [docId, message]);
  useEffect(load, [load]);
  if (!data) return <Spin spinning={loading} />;
  const { released, draft } = data;
  const editable = data.can_edit;
  const run = async (fn: () => Promise<unknown>) => {
    try {
      await fn();
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  };
  const keep = () => {
    let note = "";
    modal.confirm({
      title: "確認沿用管制計畫",
      content: (
        <Space direction="vertical" style={{ width: "100%" }}>
          <Typography.Text type="secondary">{released?.review_reason}</Typography.Text>
          <Input.TextArea rows={3} placeholder="說明為什麼內容仍適用（例如：改版只改倒角，不影響管制特性）" onChange={(e) => (note = e.target.value)} data-testid="cp-keep-note" />
        </Space>
      ),
      okText: "確認沿用",
      okButtonProps: { "data-testid": "cp-keep-ok" } as ButtonProps,
      onOk: async () => {
        await api(`/api/control-plans/${released!.id}/keep`, { method: "POST", json: { note } }).catch((e) => {
          message.error((e as Error).message);
          throw e;
        });
        message.success("已確認沿用");
        load();
      },
    });
  };
  return (
    <Spin spinning={loading}>
      <Space direction="vertical" style={{ width: "100%" }} data-testid="cp-tab">
        <Typography.Text type="secondary">
          管制計畫整理每個產品與製程特性的規格、量測方法、量具、頻率、管制方法與反應計畫；◆ CC 關鍵特性、▲ SC 重要特性會顯示在檢驗單、作業指導書、組裝紀錄與 SPC。
        </Typography.Text>
        {!data.applicable && <Empty description="只有 3D 模型與 2D 圖面可以建立管制計畫" />}
        {data.applicable && !released && !draft && (
          <Empty description="這份文件還沒有管制計畫">
            {editable && (
              <Space>
                <Select
                  value={phase}
                  onChange={setPhase}
                  style={{ width: 100 }}
                  options={(Object.keys(CP_PHASES) as CpPhase[]).map((k) => ({ value: k, label: CP_PHASES[k] }))}
                />
                <Button type="primary" onClick={() => run(() => api("/api/control-plans", { method: "POST", json: { document_id: docId, phase } }))} data-testid="cp-create">
                  建立管制計畫
                </Button>
              </Space>
            )}
          </Empty>
        )}
        {released && (
          <Card
            size="small"
            data-testid="cp-released"
            title={
              <Space wrap>
                <span>
                  {released.number} 第 {released.rev} 版　{released.title}
                </span>
                <Tag color="green">發行中</Tag>
                <Tag>{released.phase_label}</Tag>
                {released.cc > 0 && <Tag color="red">CC {released.cc}</Tag>}
                {released.sc > 0 && <Tag color="orange">SC {released.sc}</Tag>}
              </Space>
            }
            extra={
              <Space wrap>
                <Typography.Text type="secondary">
                  {released.released_by} {released.released_at ? dayjs(released.released_at).format("YYYY-MM-DD") : ""} 發行・依 {released.based_on_revision} 版
                </Typography.Text>
                <Exports plan={released} />
                {editable && !draft && (
                  <Button size="small" onClick={() => run(() => api(`/api/control-plans/${released.id}/revise`, { method: "POST" }))} data-testid="cp-revise">
                    開新版
                  </Button>
                )}
              </Space>
            }
          >
            {released.needs_review && (
              <Alert
                type="warning"
                showIcon
                style={{ marginBottom: 12 }}
                data-testid="cp-needs-review"
                message="需重新確認"
                description={released.review_reason}
                action={
                  editable && (
                    <Space direction="vertical">
                      <Button size="small" onClick={keep} data-testid="cp-keep">
                        確認沿用
                      </Button>
                      {!draft && (
                        <Button size="small" onClick={() => run(() => api(`/api/control-plans/${released.id}/revise`, { method: "POST" }))}>
                          開新版修改
                        </Button>
                      )}
                    </Space>
                  )
                }
              />
            )}
            {released.team && <Typography.Paragraph type="secondary">核心小組：{released.team}</Typography.Paragraph>}
            <GapList gaps={released.gaps} compact />
            <ReadTable rows={released.rows} />
          </Card>
        )}
        {draft && (
          <Card size="small" title={`草稿：${draft.number} 第 ${draft.rev} 版`} extra={<Exports plan={draft} />} data-testid="cp-draft">
            <GapList gaps={draft.gaps} />
            {editable ? <Editor key={`${draft.id}-${draft.updated_at}`} plan={draft} fmeas={data.fmeas} onSaved={load} /> : <ReadTable rows={draft.rows} />}
          </Card>
        )}
        {data.history.length > 1 && (
          <Table
            rowKey="id"
            size="small"
            pagination={false}
            dataSource={data.history}
            columns={[
              { title: "版", dataIndex: "rev", width: 50 },
              { title: "名稱", dataIndex: "title" },
              { title: "階段", dataIndex: "phase_label", width: 70 },
              { title: "狀態", width: 90, render: (_, p) => <Tag color={STATUS_COLOR[p.status]}>{p.status_label}</Tag> },
              { title: "列數", dataIndex: "row_count", width: 60 },
              { title: "發行", width: 160, render: (_, p) => (p.released_at ? `${p.released_by} ${dayjs(p.released_at).format("YYYY-MM-DD")}` : "—") },
            ]}
          />
        )}
      </Space>
    </Spin>
  );
}

/** DFMEA 頁：每個失效模式被哪份管制計畫涵蓋（高風險未列入時提醒）。 */
export function FmeaCoverage({ fmeaId, documentId, rows }: { fmeaId: number; documentId: number; rows: FmeaRow[] }) {
  const [cov, setCov] = useState<CpFmeaCoverage | null>(null);
  useEffect(() => {
    api<CpFmeaCoverage>(`/api/control-plans/by-fmea/${fmeaId}`)
      .then(setCov)
      .catch(() => setCov(null));
  }, [fmeaId]);
  if (!cov || rows.length === 0) return null;
  const risky = (r: FmeaRow) => (r.severity ?? 0) >= 9 || r.ap === "H";
  const missing = rows.filter((r) => r.id && risky(r) && !cov[String(r.id)]).length;
  return (
    <Card
      size="small"
      data-testid="fmea-cp-coverage"
      title={
        <Space>
          <span>管制計畫涵蓋</span>
          {missing > 0 ? <Tag color="red">高風險未列入 {missing}</Tag> : <Tag color="green">高風險都已列入</Tag>}
        </Space>
      }
      extra={<Link href={`/documents/${documentId}?tab=cp`}>開啟管制計畫</Link>}
    >
      <Table<FmeaRow>
        rowKey={(r) => String(r.id)}
        size="small"
        pagination={false}
        dataSource={rows.filter((r) => r.id)}
        columns={[
          { title: "失效模式", render: (_, r) => r.failure_mode || r.item },
          { title: "S", dataIndex: "severity", width: 40 },
          { title: "AP", dataIndex: "ap", width: 44 },
          {
            title: "管制計畫",
            render: (_, r) => {
              const hits = cov[String(r.id)] ?? [];
              if (!hits.length) return risky(r) ? <Tag color="red">未列入</Tag> : <Typography.Text type="secondary">—</Typography.Text>;
              return (
                <Space size={4} wrap>
                  {hits.map((h) => (
                    <Link key={`${h.id}`} href={`/documents/${h.document_id}?tab=cp`}>
                      <SpecialTag mark={h.special} />
                      {h.number} 第 {h.rev} 版{h.status === "draft" ? "（草稿）" : ""}
                    </Link>
                  ))}
                </Space>
              );
            },
          },
        ]}
      />
    </Card>
  );
}
