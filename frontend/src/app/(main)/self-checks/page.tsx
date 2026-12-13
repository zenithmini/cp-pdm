"use client";

import { DownloadOutlined } from "@ant-design/icons";
import { App, Button, Card, Checkbox, Input, Select, Space, Table, Tabs, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { ScStateTag } from "@/components/DocSelfCheck";
import { api, SC_STATE, type ScStat, type SelfCheck } from "@/lib/api";

const STATE_FILTERS = [{ value: "", label: "全部狀態" }, ...Object.entries(SC_STATE).map(([value, s]) => ({ value, label: s.label }))];

function SheetList() {
  const { message } = App.useApp();
  const [rows, setRows] = useState<SelfCheck[] | null>(null);
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [mine, setMine] = useState(false);
  const query = useMemo(() => {
    const sp = new URLSearchParams();
    if (q.trim()) sp.set("q", q.trim());
    if (status) sp.set("status", status);
    if (mine) sp.set("mine", "true");
    return sp.toString();
  }, [q, status, mine]);
  const load = useCallback(() => {
    setRows(null);
    api<{ items: SelfCheck[] }>(`/api/self-checks?${query}`)
      .then((r) => setRows(r.items))
      .catch((e) => {
        message.error(e.message);
        setRows([]);
      });
  }, [query, message]);
  useEffect(load, [load]);

  return (
    <>
      <Space wrap style={{ marginBottom: 12 }}>
        <Input.Search allowClear placeholder="圖號、名稱" style={{ width: 220 }} onSearch={setQ} data-testid="sc-search" />
        <Select style={{ width: 120 }} value={status} onChange={setStatus} options={STATE_FILTERS} data-testid="sc-filter-state" />
        <Checkbox checked={mine} onChange={(e) => setMine(e.target.checked)}>
          我的文件
        </Checkbox>
      </Space>
      <Table<SelfCheck>
        rowKey={(r) => `${r.id ?? "d"}-${r.document.id}`}
        size="small"
        loading={rows === null}
        dataSource={rows ?? []}
        pagination={{ pageSize: 30, hideOnSinglePage: true }}
        tableLayout="fixed"
        scroll={{ x: 1080 }}
        data-testid="sc-list"
        columns={[
          {
            title: "文件",
            ellipsis: true,
            render: (_, r) => (
              <Link href={`/documents/${r.document.id}?tab=selfcheck`} title={r.document.title}>
                {r.document.full_number} {r.document.title}
              </Link>
            ),
          },
          { title: "專案", width: 120, ellipsis: true, render: (_, r) => r.project?.code ?? "—" },
          { title: "版本", width: 70, render: (_, r) => r.version?.label ?? "—" },
          {
            title: "狀態",
            width: 120,
            render: (_, r) => (
              <Space size={4}>
                <ScStateTag state={r.state} />
                {r.needs_sync && <Typography.Text type="warning" style={{ fontSize: 12 }}>需更新</Typography.Text>}
              </Space>
            ),
          },
          {
            title: "符合／不適用／待修正／未填",
            width: 200,
            render: (_, r) => `${r.counts.ok}／${r.counts.na}／${r.counts.fix}／${r.counts.blank}`,
          },
          {
            title: "完成",
            width: 170,
            render: (_, r) => (r.completed_by ? `${r.completed_by.display_name} ${r.completed_at?.slice(0, 16).replace("T", " ")}` : "—"),
          },
          {
            title: "審核單",
            width: 120,
            render: (_, r) => (r.review ? <Link href={`/reviews/${r.review.id}`}>{r.review.number}</Link> : "—"),
          },
        ]}
      />
    </>
  );
}

function Stats() {
  const [rows, setRows] = useState<ScStat[] | null>(null);
  useEffect(() => {
    api<{ items: ScStat[] }>("/api/self-checks/stats")
      .then((r) => setRows(r.items))
      .catch(() => setRows([]));
  }, []);
  return (
    <>
      <Space style={{ marginBottom: 12, width: "100%", justifyContent: "space-between" }}>
        <Typography.Text type="secondary">依送審檢查表項目統計，常被審核打回的項目排在前面，可回頭改寫項目說明或加強設計規範。</Typography.Text>
        <Button icon={<DownloadOutlined />} href="/api/self-checks/stats.xlsx" data-testid="sc-stats-export">
          匯出 Excel
        </Button>
      </Space>
      <Table<ScStat>
        rowKey={(r) => `${r.checklist_item_id ?? r.group}-${r.text}`}
        size="small"
        loading={rows === null}
        dataSource={rows ?? []}
        pagination={{ pageSize: 50, hideOnSinglePage: true }}
        tableLayout="fixed"
        scroll={{ x: 1080 }}
        data-testid="sc-stats"
        columns={[
          { title: "檢查表", dataIndex: "group", width: 150, ellipsis: true },
          { title: "項目", dataIndex: "text", ellipsis: true },
          { title: "使用", dataIndex: "used", width: 70, align: "right" },
          { title: "不適用", dataIndex: "na", width: 80, align: "right" },
          { title: "待修正", dataIndex: "fix", width: 80, align: "right" },
          { title: "打回次數", dataIndex: "rejected", width: 90, align: "right" },
          {
            title: "打回率",
            width: 220,
            render: (_, r) => (
              <Space size={8} style={{ width: "100%" }}>
                <div style={{ width: 140, height: 8, background: "#f0f0f0", borderRadius: 4 }} aria-hidden>
                  <div style={{ width: `${Math.min(100, r.reject_rate)}%`, height: 8, background: "#1677ff", borderRadius: 4 }} />
                </div>
                <span>{r.reject_rate}%</span>
              </Space>
            ),
          },
        ]}
      />
    </>
  );
}

export default function SelfChecksPage() {
  return (
    <Card title="圖面自檢">
      <Typography.Paragraph type="secondary">
        每份圖面送審前逐項自檢：項目來自送審檢查表，依料號的材質、熱處理、表面處理、BOM 與圖框檢查結果決定是否出現。審核人可以逐項確認或打回。
      </Typography.Paragraph>
      <Tabs items={[{ key: "list", label: "自檢清單", children: <SheetList /> }, { key: "stats", label: "項目統計", children: <Stats /> }]} />
    </Card>
  );
}
