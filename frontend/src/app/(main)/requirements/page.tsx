"use client";

import { DownloadOutlined, ExclamationCircleFilled, PlusOutlined, UploadOutlined } from "@ant-design/icons";
import { App, Button, Card, Checkbox, Col, Empty, Input, Row, Select, Space, Statistic, Table, Tabs, Tag, Tooltip, Typography } from "antd";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { ReqPriorityTag, ReqStatusTag, ReqVerifyTag, StaleTag } from "@/components/ReqTags";
import RequirementFormModal from "@/components/RequirementFormModal";
import RequirementImportModal from "@/components/RequirementImportModal";
import {
  api,
  REQ_LINK_STATUS,
  REQ_PRIORITY,
  REQ_VERIFY,
  type Project,
  type ReqMatrix,
  type ReqMatrixCell,
  type ReqMatrixRow,
  type ReqPriority,
  type ReqSettings,
  type ReqStatBucket,
  type ReqStats,
  type ReqVerify,
  type Requirement,
} from "@/lib/api";
import { projectFilterOptions } from "@/lib/projects";
import { canEdit, useCurrentUser } from "@/lib/session";

const VERIFY_ORDER: ReqVerify[] = ["verified", "verifying", "unverified", "failed"];

function RequirementList({ projectId }: { projectId: number | null }) {
  const user = useCurrentUser();
  const router = useRouter();
  const { message } = App.useApp();
  const [rows, setRows] = useState<Requirement[] | null>(null);
  const [cfg, setCfg] = useState<ReqSettings | null>(null);
  const [q, setQ] = useState("");
  const [category, setCategory] = useState("");
  const [priority, setPriority] = useState("");
  const [verify, setVerify] = useState("");
  const [status, setStatus] = useState("open");
  const [stale, setStale] = useState(false);
  const [creating, setCreating] = useState(false);
  const [importing, setImporting] = useState(false);
  const query = useMemo(() => {
    const sp = new URLSearchParams();
    if (projectId) sp.set("project_id", String(projectId));
    if (q.trim()) sp.set("q", q.trim());
    if (category) sp.set("category", category);
    if (priority) sp.set("priority", priority);
    if (verify) sp.set("verify", verify);
    if (status) sp.set("status", status);
    if (stale) sp.set("stale", "true");
    return sp.toString();
  }, [projectId, q, category, priority, verify, status, stale]);
  const load = useCallback(() => {
    setRows(null);
    api<{ items: Requirement[] }>(`/api/requirements?${query}`)
      .then((r) => setRows(r.items))
      .catch((e) => {
        message.error(e.message);
        setRows([]);
      });
  }, [query, message]);
  useEffect(load, [load]);
  useEffect(() => {
    api<ReqSettings>("/api/requirements/settings")
      .then(setCfg)
      .catch(() => undefined);
  }, []);

  return (
    <>
      <Space wrap style={{ marginBottom: 12, width: "100%", justifyContent: "space-between" }}>
        <Space wrap>
          <Input.Search allowClear placeholder="條號、標題、說明、來源" style={{ width: 220 }} onSearch={setQ} data-testid="req-search" />
          <Select
            style={{ width: 120 }}
            value={category}
            onChange={setCategory}
            options={[{ value: "", label: "全部類別" }, ...(cfg?.categories ?? []).map((c) => ({ value: c, label: c }))]}
          />
          <Select
            style={{ width: 110 }}
            value={priority}
            onChange={setPriority}
            options={[
              { value: "", label: "全部優先度" },
              ...(Object.keys(REQ_PRIORITY) as ReqPriority[]).map((k) => ({ value: k, label: REQ_PRIORITY[k].label })),
            ]}
          />
          <Select
            style={{ width: 110 }}
            value={verify}
            onChange={setVerify}
            data-testid="req-filter-verify"
            options={[{ value: "", label: "全部驗證" }, ...VERIFY_ORDER.map((k) => ({ value: k, label: REQ_VERIFY[k].label }))]}
          />
          <Select
            style={{ width: 110 }}
            value={status}
            onChange={setStatus}
            options={[
              { value: "open", label: "未取消" },
              { value: "draft", label: "草稿" },
              { value: "active", label: "已核定" },
              { value: "cancelled", label: "取消" },
              { value: "", label: "全部狀態" },
            ]}
          />
          <Checkbox checked={stale} onChange={(e) => setStale(e.target.checked)}>
            需重新確認
          </Checkbox>
        </Space>
        <Space wrap>
          {projectId && (
            <Button icon={<DownloadOutlined />} href={`/api/requirements/export.xlsx?project_id=${projectId}`}>
              匯出 Excel
            </Button>
          )}
          {canEdit(user) && (
            <>
              <Tooltip title={projectId ? "" : "請先選擇專案"}>
                <Button icon={<UploadOutlined />} disabled={!projectId} onClick={() => setImporting(true)} data-testid="req-import">
                  匯入 Excel
                </Button>
              </Tooltip>
              <Tooltip title={projectId ? "" : "請先選擇專案"}>
                <Button type="primary" icon={<PlusOutlined />} disabled={!projectId} onClick={() => setCreating(true)} data-testid="req-new">
                  新增需求
                </Button>
              </Tooltip>
            </>
          )}
        </Space>
      </Space>
      <Table<Requirement>
        rowKey="id"
        size="small"
        loading={rows === null}
        dataSource={rows ?? []}
        pagination={{ pageSize: 50, hideOnSinglePage: true }}
        tableLayout="fixed"
        scroll={{ x: 1180 }}
        data-testid="req-list"
        columns={[
          { title: "條號", dataIndex: "code", width: 70 },
          { title: "編號", width: 100, render: (_, r) => <Link href={`/requirements/${r.id}`}>{r.number}</Link> },
          {
            title: "標題",
            ellipsis: true,
            render: (_, r) => (
              <Link href={`/requirements/${r.id}`} style={{ color: "inherit" }}>
                {r.title}
              </Link>
            ),
          },
          ...(projectId ? [] : [{ title: "專案", width: 90, render: (_: unknown, r: Requirement) => r.project.code }]),
          { title: "類別", dataIndex: "category", width: 80 },
          { title: "優先度", width: 70, render: (_, r) => <ReqPriorityTag priority={r.priority} /> },
          { title: "目標", width: 140, ellipsis: true, render: (_, r) => r.target_text || <Typography.Text type="secondary">文字敘述</Typography.Text> },
          { title: "負責人", width: 80, render: (_, r) => r.owner?.display_name ?? "—" },
          {
            title: "狀態",
            width: 100,
            render: (_, r) => (
              <Space size={4}>
                <ReqStatusTag status={r.status} />
                <Typography.Text type="secondary">v{r.revision}</Typography.Text>
              </Space>
            ),
          },
          {
            title: "實現／驗證",
            width: 100,
            render: (_, r) => (
              <Tooltip title={`實現文件 ${r.realized}/${r.realize_links} 已發行；驗證 ${r.ok} 已驗證、${r.pending} 驗證中、${r.ng} 不符合`}>
                {r.realize_links} ／ {r.verify_links}
              </Tooltip>
            ),
          },
          {
            title: "驗證",
            width: 190,
            render: (_, r) => (
              <Space size={4}>
                <ReqVerifyTag verify={r.verify} testid={`req-verify-${r.code || r.id}`} />
                {r.stale > 0 && <StaleTag />}
              </Space>
            ),
          },
        ]}
      />
      {projectId && (
        <>
          <RequirementFormModal
            open={creating}
            projectId={projectId}
            onClose={() => setCreating(false)}
            onSaved={(r) => {
              setCreating(false);
              router.push(`/requirements/${r.id}`);
            }}
          />
          <RequirementImportModal open={importing} projectId={projectId} onClose={() => setImporting(false)} onDone={load} />
        </>
      )}
    </>
  );
}

function Cell({ c }: { c: ReqMatrixCell }) {
  const s = REQ_LINK_STATUS[c.status];
  return (
    <Tooltip title={`${c.title}：${c.summary}${c.stale ? "（需重新確認）" : ""}`}>
      <div style={{ display: "flex", alignItems: "center", gap: 4, marginBottom: 2, minWidth: 0 }}>
        <Tag color={s.color} style={{ marginInlineEnd: 0, flexShrink: 0 }}>
          {s.label}
        </Tag>
        {c.link ? (
          <Link href={c.link} style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
            {c.label}
            {c.result_name ? `・${c.result_name}` : ""}
          </Link>
        ) : (
          <Typography.Text type="secondary" delete>
            {c.label}
          </Typography.Text>
        )}
        {c.stale && <ExclamationCircleFilled style={{ color: "#d48806", flexShrink: 0 }} aria-label="需重新確認" />}
      </div>
    </Tooltip>
  );
}

function MatrixView({ projectId }: { projectId: number }) {
  const { message } = App.useApp();
  const [m, setM] = useState<ReqMatrix | null>(null);
  useEffect(() => {
    setM(null);
    api<ReqMatrix>(`/api/requirements/matrix?project_id=${projectId}`)
      .then(setM)
      .catch((e) => message.error(e.message));
  }, [projectId, message]);
  if (m && !m.rows.length) return <Empty description="這個專案還沒有需求" />;
  return (
    <>
      <Space wrap style={{ marginBottom: 8 }}>
        <Typography.Text type="secondary">實現文件只表示已實現或設計中；計算書、公差分析、DFMEA、檢驗決定驗證狀態。</Typography.Text>
        <Button size="small" icon={<DownloadOutlined />} href={`/api/requirements/export.xlsx?project_id=${projectId}`}>
          匯出 Excel
        </Button>
      </Space>
      <Table<ReqMatrixRow>
        rowKey="id"
        size="small"
        bordered
        loading={!m}
        dataSource={m?.rows ?? []}
        pagination={false}
        tableLayout="fixed"
        scroll={{ x: 1110 }}
        data-testid="req-matrix"
        columns={[
          {
            title: "需求",
            width: 210,
            fixed: "left",
            render: (_, r) => (
              <div style={{ minWidth: 0 }}>
                <Link href={`/requirements/${r.id}`}>
                  {r.code ? `${r.code} ` : ""}
                  {r.title}
                </Link>
                <div>
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    {r.number}・v{r.revision}・{r.priority_label}
                  </Typography.Text>
                </div>
              </div>
            ),
          },
          { title: "目標", width: 100, render: (_, r) => r.target_text || <Typography.Text type="secondary">文字</Typography.Text> },
          ...(m?.columns ?? []).map((col) => ({
            title: col.label,
            key: col.key,
            width: col.key === "document" ? 160 : col.key === "calc" ? 170 : col.key === "stack" ? 130 : 120,
            render: (_: unknown, r: ReqMatrixRow) =>
              r.cells[col.key].length ? (
                r.cells[col.key].map((c) => <Cell key={c.id} c={c} />)
              ) : (
                <span style={{ color: "#d9d9d9" }}>—</span>
              ),
          })),
          {
            title: "驗證",
            width: 100,
            fixed: "right",
            render: (_, r) => <ReqVerifyTag verify={r.verify} testid={`matrix-verify-${r.code || r.id}`} />,
          },
        ]}
      />
    </>
  );
}

/** 依驗證狀態的堆疊長條：每段之間留 2px，滑過顯示數量。 */
function VerifyBar({ b }: { b: ReqStatBucket }) {
  if (!b.total) return <span style={{ color: "#bfbfbf" }}>—</span>;
  return (
    <div style={{ display: "flex", gap: 2, height: 14, width: "100%" }} role="img" aria-label={VERIFY_ORDER.map((k) => `${REQ_VERIFY[k].label} ${b[k]}`).join("，")}>
      {VERIFY_ORDER.filter((k) => b[k] > 0).map((k, i, arr) => (
        <Tooltip key={k} title={`${REQ_VERIFY[k].label}：${b[k]} 條（${Math.round((b[k] / b.total) * 100)}%）`}>
          <div
            style={{
              flex: b[k],
              background: REQ_VERIFY[k].fill,
              borderRadius: `${i === 0 ? 4 : 0}px ${i === arr.length - 1 ? 4 : 0}px ${i === arr.length - 1 ? 4 : 0}px ${i === 0 ? 4 : 0}px`,
            }}
          />
        </Tooltip>
      ))}
    </div>
  );
}

function Legend() {
  return (
    <Space size={12} wrap>
      {VERIFY_ORDER.map((k) => (
        <Space key={k} size={4}>
          <span style={{ display: "inline-block", width: 10, height: 10, borderRadius: 2, background: REQ_VERIFY[k].fill }} />
          <Typography.Text type="secondary">{REQ_VERIFY[k].label}</Typography.Text>
        </Space>
      ))}
    </Space>
  );
}

function StatsView({ projectId }: { projectId: number | null }) {
  const { message } = App.useApp();
  const [s, setS] = useState<ReqStats | null>(null);
  useEffect(() => {
    setS(null);
    api<ReqStats>(`/api/requirements/stats${projectId ? `?project_id=${projectId}` : ""}`)
      .then(setS)
      .catch((e) => message.error(e.message));
  }, [projectId, message]);
  if (!s) return <Card loading />;
  const t = s.total;
  const bucketCols = [
    { title: "需求", dataIndex: "total", width: 60, align: "right" as const },
    { title: "驗證狀態", width: 240, render: (_: unknown, b: ReqStatBucket) => <VerifyBar b={b} /> },
    { title: "已驗證", dataIndex: "verified", width: 70, align: "right" as const },
    { title: "驗證中", dataIndex: "verifying", width: 70, align: "right" as const },
    { title: "未驗證", dataIndex: "unverified", width: 70, align: "right" as const },
    { title: "不符合", dataIndex: "failed", width: 70, align: "right" as const, render: (v: number) => (v ? <Typography.Text type="danger">{v}</Typography.Text> : 0) },
    { title: "需重新確認", dataIndex: "stale", width: 90, align: "right" as const },
    { title: "驗證率", dataIndex: "rate", width: 80, align: "right" as const, render: (v: number) => `${v}%` },
  ];
  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }} data-testid="req-stats">
      <Row gutter={16}>
        <Col xs={12} md={4}>
          <Statistic title="需求（不含取消）" value={t.total} />
        </Col>
        <Col xs={12} md={4}>
          <Statistic title="驗證率" value={t.rate} suffix="%" />
        </Col>
        <Col xs={12} md={4}>
          <Statistic title="不符合" value={t.failed} valueStyle={t.failed ? { color: "#cf1322" } : undefined} />
        </Col>
        <Col xs={12} md={4}>
          <Statistic title="必須但未驗證" value={s.must_open_count} />
        </Col>
        <Col xs={12} md={4}>
          <Statistic title="需重新確認" value={t.stale} />
        </Col>
        <Col xs={12} md={4}>
          <Statistic title="沒有實現文件" value={t.no_realization} />
        </Col>
      </Row>
      <Card size="small" title="依專案" extra={<Legend />}>
        <Table
          rowKey={(r) => r.project.id}
          size="small"
          pagination={false}
          tableLayout="fixed"
          dataSource={s.projects}
          columns={[{ title: "專案", width: 160, ellipsis: true, render: (_, r) => `${r.project.code} ${r.project.name}` }, ...bucketCols]}
        />
      </Card>
      <Row gutter={16}>
        <Col xs={24} lg={12}>
          <Card size="small" title="依類別">
            <Table
              rowKey="category"
              size="small"
              pagination={false}
              tableLayout="fixed"
              dataSource={s.categories}
              columns={[{ title: "類別", dataIndex: "category", width: 90 }, bucketCols[0], bucketCols[1], bucketCols[5], bucketCols[7]]}
            />
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card size="small" title="依優先度">
            <Table
              rowKey="priority"
              size="small"
              pagination={false}
              tableLayout="fixed"
              dataSource={s.priorities}
              columns={[{ title: "優先度", dataIndex: "label", width: 90 }, bucketCols[0], bucketCols[1], bucketCols[5], bucketCols[7]]}
            />
          </Card>
        </Col>
      </Row>
      <Card size="small" title={`「必須」但還沒驗證（${s.must_open_count}）`}>
        <Table
          rowKey="id"
          size="small"
          pagination={false}
          tableLayout="fixed"
          dataSource={s.must_open}
          locale={{ emptyText: "必須的需求都已驗證" }}
          columns={[
            { title: "專案", dataIndex: "project_code", width: 90 },
            { title: "條號", dataIndex: "code", width: 80 },
            { title: "需求", ellipsis: true, render: (_, r) => <Link href={`/requirements/${r.id}`}>{`${r.number} ${r.title}`}</Link> },
            { title: "驗證", width: 110, render: (_, r) => <ReqVerifyTag verify={r.verify} /> },
          ]}
        />
      </Card>
    </Space>
  );
}

function RequirementsPage() {
  const router = useRouter();
  const search = useSearchParams();
  const tab = search.get("tab") ?? "list";
  const projectId = search.get("project") ? Number(search.get("project")) : null;
  const [projects, setProjects] = useState<Project[]>([]);
  useEffect(() => {
    api<Project[]>("/api/projects")
      .then(setProjects)
      .catch(() => undefined);
  }, []);
  const go = (next: { tab?: string; project?: number | null }) => {
    const sp = new URLSearchParams(search.toString());
    if (next.tab !== undefined) sp.set("tab", next.tab);
    if (next.project !== undefined) {
      if (next.project) sp.set("project", String(next.project));
      else sp.delete("project");
    }
    router.replace(`/requirements?${sp}`);
  };

  return (
    <div>
      <Space style={{ width: "100%", justifyContent: "space-between", marginBottom: 8 }} wrap>
        <Typography.Title level={3} style={{ margin: 0 }}>
          需求追溯
        </Typography.Title>
        <Select
          style={{ width: 260 }}
          allowClear
          placeholder="全部專案"
          value={projectId ?? undefined}
          onChange={(v) => go({ project: v ?? null })}
          showSearch
          optionFilterProp="label"
          options={projectFilterOptions(projects)}
          data-testid="req-project"
        />
      </Space>
      <Typography.Paragraph type="secondary">
        把客戶規格書與內部設計規格的每一條需求，連到實現的圖面與驗證的計算書、公差分析、DFMEA、檢驗紀錄；驗證狀態直接讀取各模組的判定。
      </Typography.Paragraph>
      <Tabs
        activeKey={tab}
        onChange={(k) => go({ tab: k })}
        items={[
          { key: "list", label: "需求清單", children: tab === "list" ? <RequirementList projectId={projectId} /> : null },
          {
            key: "matrix",
            label: "追溯矩陣",
            children:
              tab === "matrix" ? projectId ? <MatrixView projectId={projectId} /> : <Empty description="請在右上角選擇專案" /> : null,
          },
          { key: "stats", label: "統計", children: tab === "stats" ? <StatsView projectId={projectId} /> : null },
        ]}
      />
    </div>
  );
}

export default function Page() {
  return (
    <Suspense>
      <RequirementsPage />
    </Suspense>
  );
}
