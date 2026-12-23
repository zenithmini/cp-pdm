"use client";

import { Card, Input, Select, Space, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, PRECISION_RESULT, PRECISION_STATUS, type PrecisionStatus, type PrecisionTestBrief } from "@/lib/api";

export default function PrecisionTestsPage() {
  const [rows, setRows] = useState<PrecisionTestBrief[] | null>(null);
  const [status, setStatus] = useState<string>("");
  const [q, setQ] = useState("");
  useEffect(() => {
    const p = new URLSearchParams();
    if (status) p.set("status", status);
    if (q.trim()) p.set("q", q.trim());
    api<{ items: PrecisionTestBrief[] }>(`/api/precision-tests?${p}`)
      .then((r) => setRows(r.items))
      .catch(() => setRows([]));
  }, [status, q]);
  return (
    <Card title="出貨精度檢驗" data-testid="pt-list">
      <Typography.Paragraph type="secondary">
        依機種的精度檢驗範本量測分度（ISO 230-2）、幾何精度、背隙與剛性、運轉測試；品保核准後報告會放進出貨文件包。
        到機台頁的「精度檢驗」卡片建立檢驗單或編輯機種範本。
      </Typography.Paragraph>
      <Space style={{ marginBottom: 12 }} wrap>
        <Select
          value={status}
          onChange={setStatus}
          style={{ width: 140 }}
          options={[{ value: "", label: "全部狀態" }, ...Object.entries(PRECISION_STATUS).map(([value, s]) => ({ value, label: s.label }))]}
        />
        <Input.Search placeholder="單號、機台序號、客戶" allowClear onSearch={setQ} style={{ width: 260 }} />
      </Space>
      <Table<PrecisionTestBrief>
        rowKey="id"
        size="small"
        loading={rows === null}
        dataSource={rows ?? []}
        columns={[
          { title: "單號", dataIndex: "number", render: (v, r) => <Link href={`/precision-tests/${r.id}`}>{v}</Link> },
          { title: "機台", render: (_, r) => <Link href={`/machines/${r.machine.id}`}>{r.machine.serial}</Link> },
          { title: "機種", render: (_, r) => (r.machine.model ? `${r.machine.model.doc_number} ${r.machine.model.title}` : "") },
          { title: "客戶", render: (_, r) => r.machine.customer },
          { title: "檢驗日期", dataIndex: "tested_on" },
          { title: "進度", render: (_, r) => `${r.progress.done}/${r.progress.total}${r.progress.fail ? `（NG ${r.progress.fail}）` : ""}` },
          { title: "狀態", dataIndex: "status", render: (v: PrecisionStatus) => <Tag color={PRECISION_STATUS[v].color}>{PRECISION_STATUS[v].label}</Tag> },
          { title: "判定", dataIndex: "result", render: (v: string) => (v ? <Tag color={PRECISION_RESULT[v].color}>{PRECISION_RESULT[v].label}</Tag> : null) },
          { title: "核准", render: (_, r) => r.approved_by?.display_name ?? "" },
        ]}
      />
    </Card>
  );
}
