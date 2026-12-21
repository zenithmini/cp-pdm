"use client";

import { Card, Input, Select, Space, Switch, Table, Tag, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import { api, type CpBrief } from "@/lib/api";

const STATUS_COLOR: Record<string, string> = { draft: "default", released: "green", obsolete: "red" };

function ControlPlans() {
  const params = useSearchParams();
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<string | undefined>(undefined);
  const [needsReview, setNeedsReview] = useState(params.get("needs_review") === "1");
  const [gaps, setGaps] = useState(false);
  const [cc, setCc] = useState(false);
  const [rows, setRows] = useState<CpBrief[]>([]);
  const [loading, setLoading] = useState(true);
  const load = useCallback(() => {
    setLoading(true);
    const qs = new URLSearchParams({ q });
    if (status) qs.set("status", status);
    if (needsReview) qs.set("needs_review", "true");
    if (gaps) qs.set("gaps", "true");
    if (cc) qs.set("cc", "true");
    api<{ items: CpBrief[] }>(`/api/control-plans?${qs}`)
      .then((r) => setRows(r.items))
      .finally(() => setLoading(false));
  }, [q, status, needsReview, gaps, cc]);
  useEffect(load, [load]);
  return (
    <Card title="管制計畫" data-testid="cp-list">
      <Typography.Paragraph type="secondary">
        每份零件或組立圖面的管制計畫：特性、規格、量測方法、量具、頻率、管制方法與反應計畫。在文件頁的「管制計畫」分頁建立與編輯。
      </Typography.Paragraph>
      <Space wrap style={{ marginBottom: 12 }}>
        <Input.Search allowClear placeholder="編號、名稱、圖號" onSearch={setQ} style={{ width: 240 }} data-testid="cp-q" />
        <Select
          allowClear
          placeholder="狀態"
          value={status}
          onChange={setStatus}
          style={{ width: 120 }}
          options={[
            { value: "draft", label: "草稿" },
            { value: "released", label: "已發行" },
            { value: "obsolete", label: "已作廢" },
          ]}
        />
        <Space size={4}>
          <Switch size="small" checked={needsReview} onChange={setNeedsReview} data-testid="cp-filter-review" />
          需重新確認
        </Space>
        <Space size={4}>
          <Switch size="small" checked={gaps} onChange={setGaps} />
          有必須處理的缺口
        </Space>
        <Space size={4}>
          <Switch size="small" checked={cc} onChange={setCc} />
          有 CC 關鍵特性
        </Space>
      </Space>
      <Table<CpBrief>
        rowKey="id"
        size="small"
        loading={loading}
        dataSource={rows}
        pagination={{ pageSize: 50 }}
        columns={[
          {
            title: "編號",
            width: 150,
            render: (_, p) => (
              <Link href={`/documents/${p.document?.id}?tab=cp`}>
                {p.number} 第 {p.rev} 版
              </Link>
            ),
          },
          { title: "名稱", dataIndex: "title" },
          { title: "圖號", width: 200, render: (_, p) => (p.document ? `${p.document.full_number} ${p.document.title}` : "—") },
          { title: "階段", dataIndex: "phase_label", width: 64 },
          {
            title: "狀態",
            width: 170,
            render: (_, p) => (
              <Space size={4} wrap>
                <Tag color={STATUS_COLOR[p.status]}>{p.status_label}</Tag>
                {p.needs_review && <Tag color="orange">需重新確認</Tag>}
              </Space>
            ),
          },
          {
            title: "特殊特性",
            width: 120,
            render: (_, p) => (
              <Space size={4}>
                {p.cc > 0 && <Tag color="red">CC {p.cc}</Tag>}
                {p.sc > 0 && <Tag color="orange">SC {p.sc}</Tag>}
                {!p.cc && !p.sc && "—"}
              </Space>
            ),
          },
          { title: "列數", dataIndex: "row_count", width: 60 },
          { title: "覆蓋率", width: 80, render: (_, p) => `${p.coverage_pct ?? 0}%` },
          {
            title: "缺口",
            width: 130,
            render: (_, p) => (
              <Space size={4}>
                {p.blocking ? <Tag color="red">必須處理 {p.blocking}</Tag> : null}
                {p.warnings ? <Tag color="gold">提醒 {p.warnings}</Tag> : null}
                {!p.blocking && !p.warnings && <Tag color="green">無</Tag>}
              </Space>
            ),
          },
          { title: "發行", width: 150, render: (_, p) => (p.released_at ? `${p.released_by} ${dayjs(p.released_at).format("YYYY-MM-DD")}` : "—") },
        ]}
      />
    </Card>
  );
}

export default function ControlPlansPage() {
  return (
    <Suspense>
      <ControlPlans />
    </Suspense>
  );
}
