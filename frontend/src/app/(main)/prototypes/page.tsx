"use client";

import { DownloadOutlined, PlusOutlined } from "@ant-design/icons";
import { Button, Card, Col, Empty, Input, Progress, Row, Select, Space, Statistic, Table, Tabs, Tag, Tooltip, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import ProtoIssueDrawer from "@/components/ProtoIssueDrawer";
import { BuildModal, IssueTable } from "@/components/ProtoParts";
import {
  api,
  PROTO_BUILD_STATUS,
  PROTO_CATEGORIES,
  PROTO_STATUS,
  type ProtoBuild,
  type ProtoIssue,
  type ProtoStats,
} from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

const C1 = "#257de0"; // 累計發現
const C2 = "#f47230"; // 累計結案
const SEV_COLOR: Record<string, string> = { A: "#0b4a8f", B: "#257de0", C: "#9cc4f2" };

function BuildsTab() {
  const router = useRouter();
  const user = useCurrentUser();
  const [rows, setRows] = useState<ProtoBuild[] | null>(null);
  const [open, setOpen] = useState(false);
  const load = useCallback(() => api<ProtoBuild[]>("/api/prototypes").then(setRows), []);
  useEffect(() => {
    load().catch(() => setRows([]));
  }, [load]);
  return (
    <>
      {canEdit(user) && (
        <Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)} style={{ marginBottom: 12 }} data-testid="build-add">
          新增試作
        </Button>
      )}
      {rows && !rows.length && <Empty description="還沒有試作" />}
      <Row gutter={[16, 16]}>
        {(rows ?? []).map((b) => (
          <Col key={b.id} xs={24} md={12} xl={8}>
            <Card
              size="small"
              hoverable
              onClick={() => router.push(`/prototypes/${b.id}`)}
              data-testid={`build-card-${b.code}`}
              title={
                <Space>
                  <span>{b.code}</span>
                  <Tag color={PROTO_BUILD_STATUS[b.status]?.color}>{b.status_label}</Tag>
                </Space>
              }
              extra={<Typography.Text type="secondary">第 {b.seq} 台</Typography.Text>}
            >
              <div>{b.name || "—"}</div>
              <Typography.Text type="secondary">{b.top_document ? `${b.top_document.full_number} ${b.top_document.title}` : "未指定整機"}</Typography.Text>
              <Row style={{ marginTop: 8 }} align="middle">
                <Col flex="auto">
                  <Space size={4}>
                    <span>未結</span>
                    {(["A", "B", "C"] as const).map((s) => (
                      <Tooltip key={s} title={`${s} 級未結 ${b.counts.open_by_severity[s]} 件`}>
                        <Tag>
                          {s} {b.counts.open_by_severity[s]}
                        </Tag>
                      </Tooltip>
                    ))}
                  </Space>
                </Col>
                <Col>
                  {b.counts.total ? (
                    <Tooltip title={`共 ${b.counts.total} 件，已結 ${b.counts.closed} 件`}>
                      <Progress type="circle" size={44} percent={b.counts.closed_rate ?? 0} format={(p) => `${p}%`} />
                    </Tooltip>
                  ) : (
                    <Typography.Text type="secondary">尚無問題</Typography.Text>
                  )}
                </Col>
              </Row>
              {b.to_verify > 0 && <Tag color="blue">待驗證 {b.to_verify}</Tag>}
            </Card>
          </Col>
        ))}
      </Row>
      <BuildModal
        open={open}
        onClose={() => setOpen(false)}
        onSaved={(b) => {
          setOpen(false);
          router.push(`/prototypes/${b.id}`);
        }}
      />
    </>
  );
}

function IssuesTab() {
  const [rows, setRows] = useState<ProtoIssue[]>([]);
  const [status, setStatus] = useState<string>("active");
  const [severity, setSeverity] = useState<string | undefined>();
  const [category, setCategory] = useState<string | undefined>();
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<number | null>(null);
  const load = useCallback(() => {
    const sp = new URLSearchParams();
    if (status) sp.set("status", status);
    if (severity) sp.set("severity", severity);
    if (category) sp.set("category", category);
    if (q) sp.set("q", q);
    return api<ProtoIssue[]>(`/api/prototypes/issues?${sp}`).then(setRows);
  }, [status, severity, category, q]);
  useEffect(() => {
    load().catch(() => setRows([]));
  }, [load]);
  return (
    <>
      <Space wrap style={{ marginBottom: 12, width: "100%", justifyContent: "space-between" }}>
        <Space wrap>
          <Select
            value={status}
            onChange={setStatus}
            style={{ width: 130 }}
            options={[{ value: "", label: "全部狀態" }, { value: "active", label: "未結" }, ...Object.entries(PROTO_STATUS).map(([value, x]) => ({ value, label: x.label }))]}
          />
          <Select allowClear placeholder="嚴重度" value={severity} onChange={setSeverity} style={{ width: 100 }} options={["A", "B", "C"].map((v) => ({ value: v, label: v }))} />
          <Select allowClear placeholder="分類" value={category} onChange={setCategory} style={{ width: 120 }} options={Object.entries(PROTO_CATEGORIES).map(([value, label]) => ({ value, label }))} />
          <Input.Search allowClear placeholder="編號、標題" onSearch={setQ} style={{ width: 200 }} />
        </Space>
        <Button icon={<DownloadOutlined />} href={`/api/prototypes/issues.xlsx${status ? `?status=${status}` : ""}`}>
          匯出 Excel
        </Button>
      </Space>
      <IssueTable rows={rows} onOpen={setOpen} testid="all-issues" />
      <ProtoIssueDrawer issueId={open} onClose={() => setOpen(null)} onChanged={() => load()} />
    </>
  );
}

/** 收斂曲線：累計發現與累計結案兩條線，線尾直接標名稱與數值。 */
function ConvergenceChart({ curve }: { curve: ProtoStats["curve"] }) {
  const [hover, setHover] = useState<number | null>(null);
  const W = 640, H = 240, L = 36, R = 96, T = 12, B = 28;
  const geo = useMemo(() => {
    if (!curve.length) return null;
    const t0 = dayjs(curve[0].date).valueOf();
    const t1 = Math.max(dayjs(curve[curve.length - 1].date).valueOf(), t0 + 86400000);
    const max = Math.max(1, ...curve.map((c) => c.found));
    const x = (d: string) => L + ((dayjs(d).valueOf() - t0) / (t1 - t0)) * (W - L - R);
    const y = (v: number) => T + (1 - v / max) * (H - T - B);
    // 階梯線：累計值在當天跳上去
    const step = (key: "found" | "closed") =>
      curve.map((c, i) => `${i === 0 ? "M" : `H${x(c.date)} V`}${i === 0 ? `${x(c.date)},${y(c[key])}` : y(c[key])}`).join(" ") + ` H${W - R}`;
    const ticks = Array.from(new Set([0, Math.round(max / 2), max]));
    return { x, y, step, ticks, max };
  }, [curve]);
  if (!geo) return <Empty description="還沒有資料" image={Empty.PRESENTED_IMAGE_SIMPLE} />;
  const last = curve[curve.length - 1];
  const h = hover !== null ? curve[hover] : null;
  return (
    <div style={{ position: "relative" }} data-testid="proto-curve">
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img" aria-label="試作問題收斂曲線：累計發現與累計結案">
        {geo.ticks.map((t) => (
          <g key={t}>
            <line x1={L} x2={W - R} y1={geo.y(t)} y2={geo.y(t)} stroke="#eee" />
            <text x={L - 6} y={geo.y(t) + 4} fontSize={11} textAnchor="end" fill="rgba(0,0,0,0.55)">
              {t}
            </text>
          </g>
        ))}
        <text x={L} y={H - 8} fontSize={11} fill="rgba(0,0,0,0.55)">
          {curve[0].date}
        </text>
        <text x={W - R} y={H - 8} fontSize={11} textAnchor="end" fill="rgba(0,0,0,0.55)">
          {last.date}
        </text>
        <path d={geo.step("found")} fill="none" stroke={C1} strokeWidth={2} />
        <path d={geo.step("closed")} fill="none" stroke={C2} strokeWidth={2} />
        <text x={W - R + 6} y={geo.y(last.found) + 4} fontSize={12} fill="rgba(0,0,0,0.85)">
          累計發現 {last.found}
        </text>
        <text x={W - R + 6} y={geo.y(last.closed) + (Math.abs(geo.y(last.closed) - geo.y(last.found)) < 18 ? 22 : 4)} fontSize={12} fill="rgba(0,0,0,0.85)">
          累計結案 {last.closed}
        </text>
        {h && <line x1={geo.x(h.date)} x2={geo.x(h.date)} y1={T} y2={H - B} stroke="#bbb" />}
        {curve.map((c, i) => (
          <rect
            key={c.date}
            x={geo.x(c.date) - 8}
            y={T}
            width={16}
            height={H - T - B}
            fill="transparent"
            onMouseEnter={() => setHover(i)}
            onMouseLeave={() => setHover(null)}
          />
        ))}
      </svg>
      <Space size={16} style={{ fontSize: 12 }}>
        <span>
          <span style={{ display: "inline-block", width: 14, height: 2, background: C1, verticalAlign: "middle", marginRight: 4 }} />
          累計發現
        </span>
        <span>
          <span style={{ display: "inline-block", width: 14, height: 2, background: C2, verticalAlign: "middle", marginRight: 4 }} />
          累計結案
        </span>
        <Typography.Text type="secondary">兩線之間的距離就是未結數</Typography.Text>
      </Space>
      {h && (
        <div style={{ position: "absolute", top: 8, left: 48, background: "#fff", border: "1px solid #ddd", borderRadius: 4, padding: "4px 8px", fontSize: 12 }}>
          {h.date}：發現 {h.found}、結案 {h.closed}、未結 {h.open}
        </div>
      )}
    </div>
  );
}

function SeverityBars({ builds }: { builds: ProtoStats["builds"] }) {
  if (!builds.length) return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} />;
  const max = Math.max(1, ...builds.map((b) => b.total));
  return (
    <div data-testid="proto-sev-bars">
      {builds.map((b) => (
        <div key={b.id} style={{ display: "flex", alignItems: "center", gap: 8, padding: "4px 0" }}>
          <div style={{ width: 60 }}>{b.code}</div>
          <div style={{ flex: 1, display: "flex", gap: 2 }}>
            {(["A", "B", "C"] as const).map((s) =>
              b.by_severity[s] ? (
                <Tooltip key={s} title={`${b.code} ${s} 級 ${b.by_severity[s]} 件`}>
                  <div style={{ height: 14, width: `${(b.by_severity[s] / max) * 100}%`, background: SEV_COLOR[s], borderRadius: s === "C" || !b.by_severity.C ? "0 4px 4px 0" : 0 }} />
                </Tooltip>
              ) : null,
            )}
          </div>
          <div style={{ width: 120, whiteSpace: "nowrap", fontVariantNumeric: "tabular-nums" }}>
            {b.total} 件（未結 {b.open}）
          </div>
        </div>
      ))}
      <Space size={12} style={{ fontSize: 12, marginTop: 4 }}>
        {(["A", "B", "C"] as const).map((s) => (
          <span key={s}>
            <span style={{ display: "inline-block", width: 10, height: 10, background: SEV_COLOR[s], marginRight: 4, borderRadius: 2 }} />
            {s} 級
          </span>
        ))}
      </Space>
    </div>
  );
}

function StatsTab() {
  const [s, setS] = useState<ProtoStats | null>(null);
  useEffect(() => {
    api<ProtoStats>("/api/prototypes/stats").then(setS).catch(() => setS(null));
  }, []);
  if (!s) return null;
  return (
    <div data-testid="proto-stats">
      <Row gutter={16} style={{ marginBottom: 16 }}>
        <Col xs={12} md={6}>
          <Statistic title="問題總數" value={s.total} />
        </Col>
        <Col xs={12} md={6}>
          <Statistic title="未結" value={s.open} />
        </Col>
        <Col xs={12} md={6}>
          <Statistic title="結案率" value={s.closed_rate ?? "—"} suffix={s.closed_rate !== null ? "%" : undefined} />
        </Col>
        <Col xs={12} md={6}>
          <Statistic title="平均處理天數" value={s.avg_days ?? "—"} />
        </Col>
      </Row>
      <Row gutter={16}>
        <Col xs={24} lg={14}>
          <Card size="small" title="收斂曲線（累計件數）" style={{ marginBottom: 16 }}>
            <ConvergenceChart curve={s.curve} />
          </Card>
        </Col>
        <Col xs={24} lg={10}>
          <Card size="small" title="各次試作問題數（依嚴重度）" style={{ marginBottom: 16 }}>
            <SeverityBars builds={s.builds} />
          </Card>
          <Card size="small" title="分類" style={{ marginBottom: 16 }}>
            <Space size={[4, 4]} wrap>
              {s.by_category.map((c) => (
                <Tag key={c.category}>
                  {c.label} {c.count}
                </Tag>
              ))}
            </Space>
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card size="small" title="問題最多的零件" style={{ marginBottom: 16 }}>
            <Table
              rowKey="number"
              size="small"
              pagination={false}
              dataSource={s.top_parts}
              columns={[
                { title: "圖號", render: (_, r) => <Link href={`/documents/${r.document_id}?tab=prototypes`}>{r.number}</Link> },
                { title: "名稱", dataIndex: "title" },
                { title: "問題", dataIndex: "count", width: 60, align: "right" },
                { title: "未結", dataIndex: "open", width: 60, align: "right" },
              ]}
            />
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card size="small" title="負責人未結" style={{ marginBottom: 16 }}>
            <Table
              rowKey="name"
              size="small"
              pagination={false}
              dataSource={s.owners}
              columns={[
                { title: "負責人", dataIndex: "name" },
                { title: "未結", dataIndex: "open", width: 60, align: "right" },
                { title: "逾期", dataIndex: "overdue", width: 60, align: "right" },
              ]}
            />
          </Card>
        </Col>
      </Row>
    </div>
  );
}

function PrototypesPage() {
  const search = useSearchParams();
  const router = useRouter();
  const tab = search.get("tab") || "builds";
  return (
    <Card title="試作問題">
      <Typography.Paragraph type="secondary">
        每次樣機組裝建立一筆試作並凍結整機 BOM；組裝與試車發現的問題連到 BOM 位置與圖號，分析原因、擬定對策、必要時轉 ECR，再到下一台樣機驗證。
      </Typography.Paragraph>
      <Tabs
        activeKey={tab}
        onChange={(k) => router.replace(`/prototypes?tab=${k}`)}
        items={[
          { key: "builds", label: "試作", children: tab === "builds" ? <BuildsTab /> : null },
          { key: "issues", label: "問題", children: tab === "issues" ? <IssuesTab /> : null },
          { key: "stats", label: "統計", children: tab === "stats" ? <StatsTab /> : null },
        ]}
      />
    </Card>
  );
}

export default function Page() {
  return (
    <Suspense>
      <PrototypesPage />
    </Suspense>
  );
}
