"use client";

import { DownloadOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Checkbox, Input, Select, Space, Table, Typography } from "antd";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { NewToleranceStackModal } from "@/components/ToleranceStackModals";
import { TsResultTag, TsStatusTag } from "@/components/TsTags";
import { api, tsFmt, type ToleranceStack } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

const RESULT_FILTERS = [
  { value: "", label: "全部" },
  { value: "draft", label: "編輯中" },
  { value: "pass", label: "合格" },
  { value: "statistical", label: "統計合格" },
];

function req(s: ToleranceStack) {
  if (s.req_lower === null && s.req_upper === null) return "—";
  if (s.req_upper === null) return `≥ ${tsFmt(s.req_lower)}`;
  if (s.req_lower === null) return `≤ ${tsFmt(s.req_upper)}`;
  return `${tsFmt(s.req_lower)} ～ ${tsFmt(s.req_upper)}`;
}

export default function ToleranceStacksPage() {
  const user = useCurrentUser();
  const router = useRouter();
  const { message } = App.useApp();
  const [rows, setRows] = useState<ToleranceStack[] | null>(null);
  const [q, setQ] = useState("");
  const [result, setResult] = useState("");
  const [stale, setStale] = useState(false);
  const [mine, setMine] = useState(false);
  const [creating, setCreating] = useState(false);

  const query = useMemo(() => {
    const sp = new URLSearchParams();
    if (q.trim()) sp.set("q", q.trim());
    if (result) sp.set("result", result);
    if (stale) sp.set("stale", "true");
    if (mine) sp.set("mine", "true");
    return sp.toString();
  }, [q, result, stale, mine]);

  const load = useCallback(() => {
    setRows(null);
    api<{ items: ToleranceStack[] }>(`/api/tolerance-stacks?${query}`)
      .then((r) => setRows(r.items))
      .catch((e) => {
        message.error(e.message);
        setRows([]);
      });
  }, [query, message]);
  useEffect(load, [load]);

  return (
    <Card title="公差分析">
      <Typography.Paragraph type="secondary">
        組立的一維尺寸鏈：逐項列出零件尺寸與公差，計算最差狀況（WC）與統計法（RSS）的封閉尺寸範圍，對照設計要求判定。確認後零件改版發行，會標示需重新確認。
      </Typography.Paragraph>
      <Space wrap style={{ marginBottom: 12, width: "100%", justifyContent: "space-between" }}>
        <Space wrap>
          <Input.Search allowClear placeholder="編號、標題、組立圖號" style={{ width: 240 }} onSearch={setQ} data-testid="ts-search" />
          <Select style={{ width: 110 }} value={result} onChange={setResult} options={RESULT_FILTERS} data-testid="ts-filter-result" />
          <Checkbox checked={stale} onChange={(e) => setStale(e.target.checked)} data-testid="ts-filter-stale">
            需重新確認
          </Checkbox>
          <Checkbox checked={mine} onChange={(e) => setMine(e.target.checked)}>
            我建立的
          </Checkbox>
        </Space>
        <Space>
          <Button icon={<DownloadOutlined />} href={`/api/tolerance-stacks/export.xlsx?${query}`}>
            匯出 Excel
          </Button>
          {canEdit(user) && (
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreating(true)} data-testid="ts-new">
              新增分析
            </Button>
          )}
        </Space>
      </Space>
      <Table<ToleranceStack>
        rowKey="id"
        size="small"
        loading={rows === null}
        dataSource={rows ?? []}
        pagination={{ pageSize: 30, hideOnSinglePage: true }}
        tableLayout="fixed"
        scroll={{ x: 1080 }}
        data-testid="ts-list"
        columns={[
          { title: "編號", width: 90, render: (_, s) => <Link href={`/tolerance-stacks/${s.id}`}>{s.number}</Link> },
          { title: "標題", ellipsis: true, render: (_, s) => s.title },
          {
            title: "組立",
            width: 160,
            ellipsis: true,
            render: (_, s) => (
              <Link href={`/documents/${s.document.id}?tab=ts`} title={s.document.title}>
                {s.document.doc_number} {s.document.title}
              </Link>
            ),
          },
          { title: "項數", width: 50, align: "right", dataIndex: "item_count" },
          { title: "要求", width: 110, render: (_, s) => req(s) },
          { title: "WC", width: 130, render: (_, s) => (s.calc.wc ? `${tsFmt(s.calc.wc.min)} ～ ${tsFmt(s.calc.wc.max)}` : "—") },
          { title: "RSS", width: 150, render: (_, s) => (s.calc.rss ? `${tsFmt(s.calc.rss.min)} ～ ${tsFmt(s.calc.rss.max)}` : "—") },
          { title: "判定", width: 80, render: (_, s) => <TsResultTag s={s} /> },
          { title: "狀態", width: 170, render: (_, s) => <TsStatusTag s={s} /> },
        ]}
      />
      <NewToleranceStackModal
        open={creating}
        onClose={() => setCreating(false)}
        onCreated={(s) => {
          setCreating(false);
          router.push(`/tolerance-stacks/${s.id}`);
        }}
      />
    </Card>
  );
}
