"use client";

import { DiffOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Input, Select, Space, Table, Typography } from "antd";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import { EstimateModal, EstimateStatusTag } from "@/components/CostParts";
import { api, ESTIMATE_STATUS, fmtMoney, type CostEstimate, type DocRef, type EstimateStatus } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

function EstimatesPage() {
  const { message } = App.useApp();
  const router = useRouter();
  const search = useSearchParams();
  const user = useCurrentUser();
  const [rows, setRows] = useState<CostEstimate[]>([]);
  const [loading, setLoading] = useState(false);
  const [status, setStatus] = useState<string | undefined>();
  const [q, setQ] = useState("");
  const [picked, setPicked] = useState<number[]>([]);
  const [creating, setCreating] = useState(false);
  const [initialDoc, setInitialDoc] = useState<DocRef | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const sp = new URLSearchParams();
      if (status) sp.set("status", status);
      if (q) sp.set("q", q);
      setRows(await api<CostEstimate[]>(`/api/cost-estimates?${sp}`));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [status, q, message]);
  useEffect(() => {
    load();
  }, [load]);

  // 從 BOM 成本彙總帶整機過來：/estimates?new=<doc id>
  const newDoc = search.get("new");
  useEffect(() => {
    if (!newDoc) return;
    api<DocRef>(`/api/documents/${newDoc}`)
      .then((d) => {
        setInitialDoc(d);
        setCreating(true);
      })
      .catch(() => setCreating(true));
  }, [newDoc]);

  return (
    <Card
      title="成本估算"
      extra={
        <Space>
          <Button icon={<DiffOutlined />} disabled={picked.length !== 2} onClick={() => router.push(`/estimates/compare?a=${picked[0]}&b=${picked[1]}`)} data-testid="estimate-compare">
            比較勾選的兩張
          </Button>
          {canEdit(user) && (
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreating(true)} data-testid="estimate-add">
              新增估算單
            </Button>
          )}
        </Space>
      }
    >
      <Typography.Paragraph type="secondary">
        依整機 BOM（可套用選配）計算材料、熱處理與表面處理、加工途程、外購件與組裝成本，加上管銷、預備與利潤率得到建議售價。建立時凍結明細；資料改了可以重新計算，核定後不再變動。
      </Typography.Paragraph>
      <Space style={{ marginBottom: 12 }} wrap>
        <Input.Search placeholder="編號、標題或客戶" allowClear onSearch={setQ} style={{ width: 240 }} />
        <Select
          allowClear
          placeholder="狀態"
          value={status}
          onChange={setStatus}
          style={{ width: 120 }}
          options={Object.entries(ESTIMATE_STATUS).map(([value, s]) => ({ value, label: s.label }))}
        />
      </Space>
      <Table<CostEstimate>
        size="small"
        rowKey="id"
        loading={loading}
        dataSource={rows}
        data-testid="estimate-list"
        rowSelection={{
          selectedRowKeys: picked,
          onChange: (k) => setPicked((k as number[]).slice(-2)),
          hideSelectAll: true,
        }}
        columns={[
          {
            title: "編號",
            dataIndex: "number",
            width: 130,
            render: (v, e) => (
              <Link href={`/estimates/${e.id}`} data-testid={`estimate-${v}`}>
                {v}
              </Link>
            ),
          },
          { title: "標題", dataIndex: "title" },
          { title: "客戶", dataIndex: "customer", width: 120, render: (v: string) => v || "—" },
          {
            title: "選配",
            width: 160,
            render: (_, e) => (e.option_snapshot.length ? e.option_snapshot.map((o) => o.name).join("、") : "—"),
          },
          { title: "批量", dataIndex: "batch_qty", width: 60, align: "right" },
          { title: "每台總成本", width: 120, align: "right", render: (_, e) => fmtMoney(e.summary.total_cost) },
          { title: "建議售價", width: 120, align: "right", render: (_, e) => <b>{fmtMoney(e.summary.price)}</b> },
          { title: "利潤率", dataIndex: "margin_pct", width: 70, align: "right", render: (v: number) => `${v}%` },
          {
            title: "狀態",
            dataIndex: "status",
            width: 110,
            render: (s: EstimateStatus, e) => (
              <Space size={2}>
                <EstimateStatusTag status={s} />
                {e.missing_count > 0 && <Typography.Text type="warning">缺 {e.missing_count}</Typography.Text>}
              </Space>
            ),
          },
          { title: "建立", width: 100, render: (_, e) => (e.created_at ? new Date(e.created_at).toLocaleDateString("zh-TW") : "") },
        ]}
      />
      <EstimateModal
        open={creating}
        initialDoc={initialDoc}
        onClose={() => {
          setCreating(false);
          setInitialDoc(null);
        }}
        onSaved={(e) => router.push(`/estimates/${e.id}`)}
      />
    </Card>
  );
}

export default function Page() {
  return (
    <Suspense>
      <EstimatesPage />
    </Suspense>
  );
}
