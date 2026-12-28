"use client";

import { DownloadOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Checkbox, DatePicker, Empty, Input, Modal, Select, Space, Statistic, Table, Tabs, Tag, Tooltip, Typography } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import DocPicker from "@/components/DocPicker";
import { qiColumns } from "@/components/QualityTags";
import {
  api,
  authUrl,
  QI_CATEGORIES,
  QI_RESP,
  QI_SEVERITY,
  type QiBrief,
  type QiDetail,
  type QiGroupRow,
  type QiStats,
  type QiVendorRow,
} from "@/lib/api";
import { HEADER_H } from "@/lib/brand";
import { canEdit, useCurrentUser } from "@/lib/session";

const STATUS = [
  { value: "open", label: "未結案" },
  { value: "", label: "全部" },
  { value: "pending_approval", label: "待核准" },
  { value: "closed", label: "已結案" },
  { value: "cancelled", label: "已作廢" },
];
const opts = (m: Record<string, string>) => Object.entries(m).map(([value, label]) => ({ value, label }));
const SEV_OPTS = Object.entries(QI_SEVERITY).map(([value, v]) => ({ value, label: v.label }));
const money = (v: number) => (v ? v.toLocaleString("zh-TW", { maximumFractionDigits: 0 }) : "—");

function NewIssue({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { message } = App.useApp();
  const router = useRouter();
  const [f, setF] = useState<Record<string, unknown>>({ severity: "major", category: "other" });
  const [saving, setSaving] = useState(false);
  const [vendors, setVendors] = useState<{ id: number; name: string }[]>([]);
  useEffect(() => {
    if (open) api<{ id: number; name: string }[]>("/api/vendors").then(setVendors).catch(() => {});
  }, [open]);
  const set = (k: string, v: unknown) => setF((p) => ({ ...p, [k]: v }));
  async function save() {
    setSaving(true);
    try {
      const x = await api<QiDetail>("/api/quality/issues", { method: "POST", json: f });
      message.success(`已建立 ${x.number}`);
      router.push(`/quality/${x.id}`);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }
  return (
    <Modal title="新增品質異常" open={open} onCancel={onClose} onOk={save} okText="建立" confirmLoading={saving} width={640} destroyOnClose>
      <Space direction="vertical" style={{ width: "100%" }}>
        <Input placeholder="標題" onChange={(e) => set("title", e.target.value)} data-testid="qi-new-title" />
        <Space wrap>
          <Select style={{ width: 110 }} value={f.severity as string} options={SEV_OPTS} onChange={(v) => set("severity", v)} />
          <Select style={{ width: 110 }} value={f.category as string} options={opts(QI_CATEGORIES)} onChange={(v) => set("category", v)} />
          <Select
            style={{ width: 120 }}
            placeholder="責任歸屬"
            allowClear
            options={opts(QI_RESP)}
            onChange={(v) => set("responsibility", v ?? "unknown")}
          />
          <Select
            style={{ width: 180 }}
            placeholder="責任廠商"
            allowClear
            showSearch
            optionFilterProp="label"
            options={vendors.map((v) => ({ value: v.id, label: v.name }))}
            onChange={(v) => set("vendor_id", v ?? null)}
          />
        </Space>
        <DocPicker placeholder="相關文件（選填，只取第一份）" onChange={(ids) => set("document_id", ids[0] ?? null)} />
        <Input.TextArea rows={4} placeholder="D2 問題描述：何時、何地、什麼零件、什麼不良、數量" onChange={(e) => set("description", e.target.value)} data-testid="qi-new-desc" />
      </Space>
    </Modal>
  );
}

function Issues() {
  const user = useCurrentUser();
  const params = useSearchParams();
  const [status, setStatus] = useState(params.get("status") ?? "open");
  const [severity, setSeverity] = useState<string | undefined>();
  const [category, setCategory] = useState<string | undefined>();
  const [resp, setResp] = useState<string | undefined>();
  const [mine, setMine] = useState(params.get("mine") === "1");
  const [overdue, setOverdue] = useState(false);
  const [q, setQ] = useState(params.get("q") ?? "");
  const [rows, setRows] = useState<QiBrief[] | null>(null);
  const [adding, setAdding] = useState(false);
  const vendorId = params.get("vendor_id");

  useEffect(() => {
    const sp = new URLSearchParams();
    if (status) sp.set("status", status);
    if (severity) sp.set("severity", severity);
    if (category) sp.set("category", category);
    if (resp) sp.set("responsibility", resp);
    if (mine) sp.set("mine", "true");
    if (overdue) sp.set("overdue", "true");
    if (q) sp.set("q", q);
    if (vendorId) sp.set("vendor_id", vendorId);
    setRows(null);
    api<QiBrief[]>(`/api/quality/issues?${sp}`)
      .then(setRows)
      .catch(() => setRows([]));
  }, [status, severity, category, resp, mine, overdue, q, vendorId]);

  return (
    <>
      <Space wrap style={{ marginBottom: 12 }}>
        <Input.Search allowClear defaultValue={q} placeholder="單號、標題、描述、批號、來源" style={{ width: 260 }} onSearch={setQ} />
        <Select style={{ width: 110 }} value={status} options={STATUS} onChange={setStatus} data-testid="qi-filter" />
        <Select style={{ width: 100 }} placeholder="嚴重度" allowClear value={severity} options={SEV_OPTS} onChange={setSeverity} />
        <Select style={{ width: 100 }} placeholder="類別" allowClear value={category} options={opts(QI_CATEGORIES)} onChange={setCategory} />
        <Select style={{ width: 100 }} placeholder="責任" allowClear value={resp} options={opts(QI_RESP)} onChange={setResp} />
        <Checkbox checked={mine} onChange={(e) => setMine(e.target.checked)}>
          我負責的
        </Checkbox>
        <Checkbox checked={overdue} onChange={(e) => setOverdue(e.target.checked)}>
          逾期
        </Checkbox>
        <span style={{ flex: 1 }} />
        {canEdit(user) && (
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setAdding(true)} data-testid="qi-new">
            新增
          </Button>
        )}
      </Space>
      <Table<QiBrief>
        rowKey="id"
        size="small"
        sticky={{ offsetHeader: HEADER_H }}
        loading={!rows}
        dataSource={rows ?? []}
        pagination={{ pageSize: 50, hideOnSinglePage: true }}
        scroll={{ x: 1080 }}
        columns={[
          ...qiColumns,
          { title: "來源", width: 120, ellipsis: true, render: (_, x) => (x.source.type === "manual" ? "手動" : `${x.source.label} ${x.source.number}`) },
          {
            title: "對象",
            width: 140,
            ellipsis: true,
            render: (_, x) => x.machine?.serial ?? (x.document ? `${x.document.full_number} ${x.document.title}` : "—"),
          },
          { title: "責任", width: 90, ellipsis: true, render: (_, x) => (x.vendor ? x.vendor.name : x.responsibility_label) },
          { title: "負責人", width: 76, render: (_, x) => x.owner?.name ?? "—" },
          { title: "期限", dataIndex: "due_on", width: 104 },
          { title: "損失", width: 80, align: "right", render: (_, x) => money(x.cost) },
        ]}
      />
      <NewIssue open={adding} onClose={() => setAdding(false)} />
    </>
  );
}

/** 單一數列的橫條：長度表示件數，旁邊寫數字，不只靠顏色。 */
function GroupTable({ title, rows, unit = "件" }: { title: string; rows: QiGroupRow[]; unit?: string }) {
  const max = Math.max(1, ...rows.map((r) => r.count));
  return (
    <Card size="small" title={title} style={{ height: "100%" }}>
      {rows.length === 0 ? (
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="沒有資料" />
      ) : (
        <table style={{ width: "100%", fontSize: 13, borderCollapse: "collapse" }}>
          <thead>
            <tr style={{ color: "#666", textAlign: "left" }}>
              <th style={{ fontWeight: 400, width: "34%" }} />
              <th style={{ fontWeight: 400 }}>件數</th>
              <th style={{ fontWeight: 400, textAlign: "right", width: 50 }}>未結</th>
              <th style={{ fontWeight: 400, textAlign: "right", width: 90 }}>損失</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={String(r.key)}>
                <td style={{ padding: "3px 8px 3px 0", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", maxWidth: 160 }}>
                  <Tooltip title={r.label}>{r.label}</Tooltip>
                </td>
                <td>
                  <span style={{ display: "inline-flex", alignItems: "center", gap: 6, width: "100%" }}>
                    <span style={{ height: 10, borderRadius: "0 4px 4px 0", background: "#257de0", width: `${(r.count / max) * 80}%`, minWidth: 2 }} />
                    <span>
                      {r.count}
                      {unit === "件" ? "" : unit}
                    </span>
                  </span>
                </td>
                <td style={{ textAlign: "right" }}>{r.open || ""}</td>
                <td style={{ textAlign: "right" }}>{money(r.cost)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}

function useRange() {
  const [range, setRange] = useState<[Dayjs, Dayjs] | null>([dayjs().subtract(1, "year").add(1, "day"), dayjs()]);
  const qs = range ? `?since=${range[0].format("YYYY-MM-DD")}&until=${range[1].format("YYYY-MM-DD")}` : "";
  const picker = (
    <DatePicker.RangePicker
      value={range}
      onChange={(v) => setRange(v && v[0] && v[1] ? [v[0], v[1]] : null)}
      allowClear
      presets={[
        { label: "近 3 個月", value: [dayjs().subtract(3, "month"), dayjs()] },
        { label: "近 1 年", value: [dayjs().subtract(1, "year").add(1, "day"), dayjs()] },
        { label: "今年", value: [dayjs().startOf("year"), dayjs()] },
      ]}
    />
  );
  return { qs, picker };
}

function Stats() {
  const { qs, picker } = useRange();
  const [st, setSt] = useState<QiStats | null>(null);
  useEffect(() => {
    setSt(null);
    api<QiStats>(`/api/quality/stats${qs}`).then(setSt).catch(() => {});
  }, [qs]);
  return (
    <Space direction="vertical" style={{ width: "100%" }} size={12} data-testid="qi-stats">
      <Space wrap>
        {picker}
        <Button icon={<DownloadOutlined />} href={authUrl(`/api/quality/export.xlsx${qs}`)}>
          匯出 Excel
        </Button>
      </Space>
      {st && (
        <>
          <Space size={32} wrap>
            <Statistic title="件數" value={st.total} />
            <Statistic title="未結案" value={st.open} />
            <Statistic title="逾期" value={st.overdue} valueStyle={st.overdue ? { color: "#cf1322" } : undefined} />
            <Statistic title="平均結案天數" value={st.avg_close_days ?? "—"} />
            <Statistic title="損失成本" value={st.cost.total} precision={0} />
            <Statistic title="可求償／已求償" value={`${money(st.cost.recoverable)}／${money(st.cost.recovered)}`} />
          </Space>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(340px, 1fr))", gap: 12 }}>
            <GroupTable title="依類別" rows={st.by_category} />
            <GroupTable title="依責任歸屬" rows={st.by_responsibility} />
            <GroupTable title="依來源" rows={st.by_source} />
            <GroupTable title="依嚴重度" rows={st.by_severity} />
            <GroupTable title="依機種" rows={st.by_model} />
            <GroupTable title="依廠商" rows={st.by_vendor} />
            <GroupTable title="依文件（前 20）" rows={st.by_document} />
          </div>
          <Card size="small" title="重複發生（同文件或同廠商、同類別，90 天內 2 次以上）">
            <Table
              rowKey={(r) => `${r.kind}-${r.id}-${r.category}`}
              size="small"
              pagination={false}
              dataSource={st.repeats}
              locale={{ emptyText: "沒有重複發生" }}
              columns={[
                { title: "對象", width: 70, dataIndex: "kind_label" },
                { title: "名稱", dataIndex: "label" },
                { title: "類別", width: 80, dataIndex: "category_label" },
                { title: "次數", width: 70, dataIndex: "count" },
                { title: "單號", render: (_, r) => r.numbers.join("、") },
              ]}
            />
          </Card>
        </>
      )}
    </Space>
  );
}

function Vendors() {
  const { qs, picker } = useRange();
  const [rows, setRows] = useState<QiVendorRow[] | null>(null);
  useEffect(() => {
    setRows(null);
    api<QiVendorRow[]>(`/api/quality/vendors${qs}`)
      .then(setRows)
      .catch(() => setRows([]));
  }, [qs]);
  return (
    <>
      <Space style={{ marginBottom: 12 }}>{picker}</Space>
      <Table<QiVendorRow>
        rowKey={(r) => r.vendor.id}
        size="small"
        loading={!rows}
        dataSource={rows ?? []}
        pagination={false}
        data-testid="qi-vendors"
        columns={[
          { title: "廠商", render: (_, r) => <Link href={`/quality?status=&vendor_id=${r.vendor.id}`}>{r.vendor.name}</Link> },
          { title: "件數", dataIndex: "count", width: 70, align: "right" },
          { title: "未結案", dataIndex: "open", width: 70, align: "right" },
          { title: "廠商責任", dataIndex: "vendor_responsible", width: 80, align: "right" },
          { title: "重複發生", dataIndex: "repeats", width: 80, align: "right", render: (v: number) => (v ? <Tag color="orange">{v}</Tag> : "") },
          {
            title: "8D 回覆",
            width: 130,
            render: (_, r) => (r.requested ? `${r.replied}/${r.requested}（${Math.round((r.reply_rate ?? 0) * 100)}%）` : "未請回覆"),
          },
          { title: "平均回覆天數", dataIndex: "avg_reply_days", width: 110, align: "right", render: (v: number | null) => v ?? "—" },
          { title: "損失成本", dataIndex: "cost", width: 100, align: "right", render: money },
          { title: "可求償", dataIndex: "recoverable", width: 100, align: "right", render: money },
          { title: "已求償", dataIndex: "recovered", width: 100, align: "right", render: money },
          {
            title: "製程能力",
            width: 130,
            render: (_, r) =>
              r.cpk_items ? (
                <Link href="/spc?tab=vendors">
                  {r.cpk_low ? <Tag color="red">Cpk 不足 {r.cpk_low}/{r.cpk_items}</Tag> : <Tag color="green">Cpk 達標 {r.cpk_items} 項</Tag>}
                </Link>
              ) : (
                "—"
              ),
          },
        ]}
      />
      <Typography.Text type="secondary">廠商線上回覆 8D 是選填的；回覆率只計算有請廠商回覆的單。製程能力來自 SPC 進料檢驗管制項目。</Typography.Text>
    </>
  );
}

function QualityPageInner() {
  const router = useRouter();
  const params = useSearchParams();
  const tab = ["stats", "vendors"].includes(params.get("tab") ?? "") ? (params.get("tab") as string) : "list";
  return (
    <Card
      title="品質異常與 8D"
      extra={<Typography.Text type="secondary">組裝、檢驗、現場回報、服務工單、試作問題頁都可以直接開單</Typography.Text>}
      data-testid="quality-page"
    >
      <Tabs
        activeKey={tab}
        onChange={(k) => router.replace(k === "list" ? "/quality" : `/quality?tab=${k}`)}
        items={[
          { key: "list", label: "品質異常", children: <Issues /> },
          { key: "stats", label: "統計", children: <Stats /> },
          { key: "vendors", label: "廠商品質", children: <Vendors /> },
        ]}
      />
    </Card>
  );
}

export default function QualityPage() {
  return (
    <Suspense>
      <QualityPageInner />
    </Suspense>
  );
}
