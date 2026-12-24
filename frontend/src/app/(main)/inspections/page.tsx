"use client";

import { DownloadOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Checkbox, Input, Progress, Select, Space, Table, Tabs, Tag, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { NewInspectionModal } from "@/components/InspectionModals";
import QcResultTag from "@/components/QcResultTag";
import { api, QC_KINDS, type Inspection, type QcKind, type QcPending, type QcSupplierRow } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

const RESULT_FILTERS = [
  { value: "", label: "全部結果" },
  { value: "draft", label: "檢驗中" },
  { value: "pass", label: "合格" },
  { value: "conditional", label: "特採" },
  { value: "fail", label: "不合格" },
];

function ListTab() {
  const user = useCurrentUser();
  const router = useRouter();
  const { message } = App.useApp();
  const [rows, setRows] = useState<Inspection[] | null>(null);
  const [q, setQ] = useState("");
  const [kind, setKind] = useState<QcKind | "">("");
  const [result, setResult] = useState("");
  const [mine, setMine] = useState(false);
  const [creating, setCreating] = useState(false);

  const query = useMemo(() => {
    const sp = new URLSearchParams();
    if (q.trim()) sp.set("q", q.trim());
    if (kind) sp.set("kind", kind);
    if (result) sp.set("result", result);
    if (mine) sp.set("mine", "true");
    return sp.toString();
  }, [q, kind, result, mine]);

  const load = useCallback(() => {
    setRows(null);
    api<{ items: Inspection[] }>(`/api/inspections?${query}`)
      .then((r) => setRows(r.items))
      .catch((e) => {
        message.error(e.message);
        setRows([]);
      });
  }, [query, message]);
  useEffect(load, [load]);

  return (
    <>
      <Space wrap style={{ marginBottom: 12, width: "100%", justifyContent: "space-between" }}>
        <Space wrap>
          <Input.Search allowClear placeholder="編號、圖號、名稱、廠商、批號" style={{ width: 240 }} onSearch={setQ} data-testid="qc-search" />
          <Select<QcKind | "">
            style={{ width: 120 }}
            value={kind}
            onChange={setKind}
            options={[{ value: "", label: "全部種類" }, ...Object.entries(QC_KINDS).map(([value, label]) => ({ value: value as QcKind, label }))]}
          />
          <Select style={{ width: 110 }} value={result} onChange={setResult} options={RESULT_FILTERS} data-testid="qc-filter-result" />
          <Checkbox checked={mine} onChange={(e) => setMine(e.target.checked)}>
            我建立或檢驗的
          </Checkbox>
        </Space>
        <Space>
          <Button icon={<DownloadOutlined />} href={`/api/inspections/export.xlsx?${query}`}>
            匯出 Excel
          </Button>
          {canEdit(user) && (
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreating(true)} data-testid="qc-new">
              新增檢驗單
            </Button>
          )}
        </Space>
      </Space>
      <Table<Inspection>
        className="pdm-sticky"
        rowKey="id"
        size="small"
        loading={rows === null}
        dataSource={rows ?? []}
        pagination={{ pageSize: 30, hideOnSinglePage: true }}
        data-testid="qc-list"
        columns={[
          { title: "編號", width: 100, render: (_, x) => <Link href={`/inspections/${x.id}`}>{x.number}</Link> },
          {
            title: "圖號",
            width: 170,
            render: (_, x) => (
              <Space size={4}>
                <Link href={`/documents/${x.document.id}?tab=qc`}>{x.version_number}</Link>
                {!x.version_released && <Tag>未發行</Tag>}
              </Space>
            ),
          },
          { title: "名稱", render: (_, x) => x.document.title },
          { title: "種類", width: 90, render: (_, x) => QC_KINDS[x.kind] },
          { title: "廠商", dataIndex: "supplier", width: 120 },
          { title: "批號", dataIndex: "lot_no", width: 100 },
          { title: "日期", dataIndex: "inspected_on", width: 100 },
          { title: "檢驗人", width: 80, render: (_, x) => x.inspector?.display_name ?? "—" },
          {
            title: "OK／NG",
            width: 90,
            align: "center",
            render: (_, x) => (
              <Space size={4}>
                <Typography.Text type="success">{x.summary.ok}</Typography.Text>／
                <Typography.Text type={x.summary.ng ? "danger" : "secondary"}>{x.summary.ng}</Typography.Text>
              </Space>
            ),
          },
          { title: "結果", width: 80, render: (_, x) => <QcResultTag x={x} /> },
        ]}
      />
      <NewInspectionModal
        open={creating}
        onClose={() => setCreating(false)}
        onCreated={(x) => {
          setCreating(false);
          router.push(`/inspections/${x.id}`);
        }}
      />
    </>
  );
}

function PendingTab() {
  const user = useCurrentUser();
  const router = useRouter();
  const [rows, setRows] = useState<QcPending[] | null>(null);
  const [docId, setDocId] = useState<number | null>(null);
  useEffect(() => {
    api<{ items: QcPending[] }>("/api/inspections/pending")
      .then((r) => setRows(r.items))
      .catch(() => setRows([]));
  }, []);
  return (
    <>
      <Typography.Paragraph type="secondary">3D 模型與 2D 圖面的最新發行版，還沒有完成的首件檢驗。</Typography.Paragraph>
      <Table<QcPending>
        rowKey="document_id"
        size="small"
        loading={rows === null}
        dataSource={rows ?? []}
        pagination={{ pageSize: 30, hideOnSinglePage: true }}
        data-testid="qc-pending"
        columns={[
          { title: "圖號", width: 170, render: (_, r) => <Link href={`/documents/${r.document_id}?tab=qc`}>{r.full_number}</Link> },
          { title: "名稱", dataIndex: "title" },
          { title: "專案", width: 100, render: (_, r) => r.project?.code ?? "—" },
          { title: "發行日", width: 110, render: (_, r) => dayjs(r.released_at).format("YYYY-MM-DD") },
          { title: "發行人", dataIndex: "released_by", width: 90 },
          {
            title: "",
            width: 150,
            render: (_, r) =>
              r.draft ? (
                <Link href={`/inspections/${r.draft.id}`}>檢驗中：{r.draft.number}</Link>
              ) : (
                canEdit(user) && (
                  <Button size="small" type="primary" onClick={() => setDocId(r.document_id)} data-testid={`qc-start-${r.document_id}`}>
                    建立檢驗單
                  </Button>
                )
              ),
          },
        ]}
      />
      <NewInspectionModal
        open={docId !== null}
        documentId={docId}
        onClose={() => setDocId(null)}
        onCreated={(x) => {
          setDocId(null);
          router.push(`/inspections/${x.id}`);
        }}
      />
    </>
  );
}

function SupplierTab() {
  const [rows, setRows] = useState<QcSupplierRow[] | null>(null);
  useEffect(() => {
    api<{ items: QcSupplierRow[] }>("/api/inspections/suppliers")
      .then((r) => setRows(r.items))
      .catch(() => setRows([]));
  }, []);
  return (
    <>
      <Typography.Paragraph type="secondary">已完成檢驗單依加工廠統計；特採不算合格。</Typography.Paragraph>
      <Table<QcSupplierRow>
        rowKey="supplier"
        size="small"
        loading={rows === null}
        dataSource={rows ?? []}
        pagination={false}
        data-testid="qc-suppliers"
        columns={[
          { title: "廠商", dataIndex: "supplier" },
          { title: "件數", dataIndex: "total", width: 80, align: "right" },
          { title: "合格", dataIndex: "pass", width: 80, align: "right" },
          { title: "特採", dataIndex: "conditional", width: 80, align: "right" },
          { title: "不合格", dataIndex: "fail", width: 80, align: "right" },
          {
            title: "合格率",
            width: 220,
            render: (_, r) =>
              r.pass_rate === null ? "—" : (
                <Space>
                  <Progress percent={r.pass_rate} size="small" showInfo={false} style={{ width: 120 }} />
                  <span>{r.pass_rate}%</span>
                </Space>
              ),
          },
        ]}
      />
    </>
  );
}

function InspectionsInner() {
  const params = useSearchParams();
  const router = useRouter();
  const tab = params.get("tab") ?? "list";
  return (
    <Card title="首件檢驗">
      <Typography.Paragraph type="secondary">
        零件試作與首件回來時，依圖面逐項記錄量測值；系統依公差判定 OK／NG。不合格或特採可以轉成 ECR 或設計經驗。
      </Typography.Paragraph>
      <Tabs
        activeKey={tab}
        onChange={(k) => router.replace(k === "list" ? "/inspections" : `/inspections?tab=${k}`)}
        destroyOnHidden
        items={[
          { key: "list", label: "檢驗單", children: <ListTab /> },
          { key: "pending", label: "待首件檢驗", children: <PendingTab /> },
          { key: "suppliers", label: "廠商統計", children: <SupplierTab /> },
        ]}
      />
    </Card>
  );
}

export default function InspectionsPage() {
  return (
    <Suspense>
      <InspectionsInner />
    </Suspense>
  );
}
