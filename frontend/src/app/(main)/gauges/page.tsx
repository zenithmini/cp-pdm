"use client";

import { DownloadOutlined, PlusOutlined, PrinterOutlined, UploadOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, DatePicker, Input, Modal, Select, Space, Table, Tabs, Tag, Typography, Upload } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import GaugeForm from "@/components/GaugeForm";
import { GaugeValidityTag } from "@/components/Gauges";
import { api, apiForm, authUrl, type GaugeBrief, type GaugeImportResult } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

const KINDS = [
  { value: "gauge", label: "量具" },
  { value: "instrument", label: "儀器" },
  { value: "fixture", label: "治具" },
  { value: "checking", label: "檢具" },
];
const measuring = (k: string) => k === "gauge" || k === "instrument";

function ImportModal({ open, onClose, onDone }: { open: boolean; onClose: () => void; onDone: () => void }) {
  const { message } = App.useApp();
  const [file, setFile] = useState<File | null>(null);
  const [res, setRes] = useState<GaugeImportResult | null>(null);
  const [busy, setBusy] = useState(false);
  async function run(apply: boolean) {
    if (!file) return;
    setBusy(true);
    try {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("apply", apply ? "true" : "false");
      const r = await apiForm<GaugeImportResult>("/api/gauges/import", fd);
      setRes(r);
      if (apply) {
        message.success(`已匯入：新增 ${r.created}、更新 ${r.updated}`);
        onDone();
      }
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal title="匯入量具清冊" open={open} onCancel={onClose} destroyOnClose width={560}
      footer={[
        <Button key="c" onClick={onClose}>關閉</Button>,
        <Button key="chk" onClick={() => run(false)} disabled={!file} loading={busy}>檢查</Button>,
        <Button key="ok" type="primary" onClick={() => run(true)} disabled={!file || !res} loading={busy} data-testid="gauge-import-apply">套用</Button>,
      ]}>
      <Space direction="vertical" style={{ width: "100%" }}>
        <Typography.Text type="secondary">Excel 第一列為標題，欄名同「匯出」（至少要有「名稱」）；有編號且已存在的會更新。先按「檢查」，沒問題再「套用」。</Typography.Text>
        <Upload beforeUpload={(f) => { setFile(f); setRes(null); return false; }} maxCount={1} accept=".xlsx" onRemove={() => setFile(null)}>
          <Button icon={<UploadOutlined />}>選擇檔案</Button>
        </Upload>
        {res && (
          <Alert type={res.errors.length ? "warning" : "success"} showIcon data-testid="gauge-import-result"
            message={`共 ${res.rows} 列：新增 ${res.created}、更新 ${res.updated}、錯誤 ${res.errors.length}`}
            description={res.errors.length ? res.errors.map((e) => <div key={e.row}>第 {e.row} 列：{e.message}</div>) : undefined} />
        )}
      </Space>
    </Modal>
  );
}

const columns = (opts: { borrow?: boolean } = {}) => [
  { title: "編號", width: 110, render: (_: unknown, g: GaugeBrief) => <Link href={`/gauges/${g.id}`}>{g.number}</Link> },
  { title: "名稱", render: (_: unknown, g: GaugeBrief) => <>{g.name}{g.is_standard && <Tag style={{ marginLeft: 6 }}>標準件</Tag>}</> },
  { title: "種類", width: 64, dataIndex: "kind_label" },
  { title: "規格", dataIndex: "spec", ellipsis: true },
  { title: "狀態", width: 90, render: (_: unknown, g: GaugeBrief) => (g.status === "active" ? <Tag>{g.status_label}</Tag> : <Tag color={g.status === "calibrating" ? "blue" : "default"}>{g.status_label}</Tag>) },
  { title: "效期", width: 90, render: (_: unknown, g: GaugeBrief) => <GaugeValidityTag g={g} /> },
  { title: "到期日", width: 110, render: (_: unknown, g: GaugeBrief) => g.due_on ?? (g.cal_type === "none" && measuring(g.kind) ? "免校正" : "—") },
  ...(opts.borrow
    ? [
        { title: "借用人", width: 90, render: (_: unknown, g: GaugeBrief) => g.borrowed_by?.name },
        { title: "預計歸還", width: 120, render: (_: unknown, g: GaugeBrief) => <>{g.due_back_on}{g.borrow_overdue && <Tag color="red" style={{ marginLeft: 4 }}>逾期</Tag>}</> },
      ]
    : [
        { title: "保管人", width: 90, render: (_: unknown, g: GaugeBrief) => g.owner?.name },
        { title: "借用", width: 90, render: (_: unknown, g: GaugeBrief) => (g.borrowed_by ? <Tag color={g.borrow_overdue ? "red" : "gold"}>{g.borrowed_by.name}</Tag> : "") },
      ]),
];

function List() {
  const me = useCurrentUser();
  const router = useRouter();
  const params = useSearchParams();
  const [kind, setKind] = useState(params.get("kind") ?? "");
  const [due, setDue] = useState(params.get("due") ?? "");
  const [q, setQ] = useState("");
  const [rows, setRows] = useState<GaugeBrief[] | null>(null);
  const [sel, setSel] = useState<number[]>([]);
  const [adding, setAdding] = useState(false);
  const [importing, setImporting] = useState(false);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    setRows(null);
    const p = new URLSearchParams();
    if (kind) p.set("kind", kind);
    if (due) p.set("due", due);
    if (q) p.set("q", q);
    api<GaugeBrief[]>(`/api/gauges?${p}`).then(setRows).catch(() => setRows([]));
  }, [kind, due, q, tick]);
  return (
    <>
      <Space wrap style={{ marginBottom: 12 }}>
        <Select value={kind} onChange={setKind} style={{ width: 140 }} data-testid="gauge-filter-kind"
          options={[{ value: "", label: "全部種類" }, { value: "measuring", label: "量具與儀器" }, { value: "tooling", label: "治具與檢具" }, ...KINDS]} />
        <Select value={due} onChange={setDue} style={{ width: 150 }} data-testid="gauge-filter-due"
          options={[{ value: "", label: "全部效期" }, { value: "attention", label: "需處理（將到期＋無效）" }, { value: "soon", label: "即將到期" }, { value: "invalid", label: "無效" }]} />
        <Input.Search allowClear placeholder="編號、名稱、規格、序號、位置" onSearch={setQ} style={{ width: 260 }} data-testid="gauge-search" />
        <span style={{ flex: 1 }} />
        {canEdit(me) && <Button icon={<UploadOutlined />} onClick={() => setImporting(true)} data-testid="gauge-import">匯入</Button>}
        <Button icon={<DownloadOutlined />} href={authUrl("/api/gauges/export.xlsx")}>匯出 Excel</Button>
        <Button icon={<PrinterOutlined />} disabled={!sel.length} href={authUrl(`/api/gauges/labels.pdf?ids=${sel.join(",")}`)} target="_blank" data-testid="gauge-labels">
          列印標籤{sel.length ? `（${sel.length}）` : ""}
        </Button>
        {canEdit(me) && (
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setAdding(true)} data-testid="gauge-new">新增</Button>
        )}
      </Space>
      <Table<GaugeBrief>
        className="pdm-sticky"
        rowKey="id"
        size="small"
        loading={!rows}
        dataSource={rows ?? []}
        columns={columns()}
        rowSelection={{ selectedRowKeys: sel, onChange: (k) => setSel(k as number[]) }}
        pagination={{ pageSize: 50, hideOnSinglePage: true }}
        data-testid="gauge-table"
      />
      <GaugeForm open={adding} onClose={() => setAdding(false)} onSaved={(g) => router.push(`/gauges/${g.id}`)} />
      <ImportModal open={importing} onClose={() => setImporting(false)} onDone={() => setTick((t) => t + 1)} />
    </>
  );
}

function Calendar() {
  const [month, setMonth] = useState<Dayjs>(dayjs());
  const [rows, setRows] = useState<GaugeBrief[] | null>(null);
  useEffect(() => {
    setRows(null);
    api<GaugeBrief[]>(`/api/gauges/calendar?month=${month.format("YYYY-MM")}`).then(setRows).catch(() => setRows([]));
  }, [month]);
  return (
    <>
      <Space style={{ marginBottom: 12 }}>
        <DatePicker picker="month" value={month} allowClear={false} onChange={(v) => v && setMonth(v)} data-testid="gauge-month" />
        <Typography.Text type="secondary">當月到期的校正與點檢；查看本月時也列出已過期未處理的</Typography.Text>
      </Space>
      <Table<GaugeBrief> rowKey="id" size="small" loading={!rows} dataSource={rows ?? []} columns={columns()} pagination={false}
        locale={{ emptyText: "這個月沒有到期項目" }} data-testid="gauge-calendar" />
    </>
  );
}

function Borrowed() {
  const [rows, setRows] = useState<GaugeBrief[] | null>(null);
  useEffect(() => {
    api<GaugeBrief[]>("/api/gauges?borrowed=true").then(setRows).catch(() => setRows([]));
  }, []);
  return <Table<GaugeBrief> rowKey="id" size="small" loading={!rows} dataSource={rows ?? []} columns={columns({ borrow: true })} pagination={false}
    locale={{ emptyText: "目前沒有借出" }} data-testid="gauge-borrowed" />;
}

function GaugesInner() {
  const router = useRouter();
  const params = useSearchParams();
  const tab = ["calendar", "borrowed"].includes(params.get("tab") ?? "") ? (params.get("tab") as string) : "list";
  return (
    <Card title="量具與治具" data-testid="gauges-page"
      extra={<Typography.Text type="secondary">校正、點檢、借用；檢驗與組裝量測時選量具會檢查效期</Typography.Text>}>
      <Tabs activeKey={tab} onChange={(k) => router.replace(k === "list" ? "/gauges" : `/gauges?tab=${k}`)}
        items={[
          { key: "list", label: "清單", children: <List /> },
          { key: "calendar", label: "校正行事曆", children: <Calendar /> },
          { key: "borrowed", label: "借用中", children: <Borrowed /> },
        ]} />
    </Card>
  );
}

export default function GaugesPage() {
  return (
    <Suspense>
      <GaugesInner />
    </Suspense>
  );
}
