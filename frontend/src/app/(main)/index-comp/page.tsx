"use client";

import { Card, Select, Space, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, COMP_STATUS, type CompJobBrief, type CompStatus } from "@/lib/api";

export default function IndexCompList() {
  const [rows, setRows] = useState<CompJobBrief[] | null>(null);
  const [status, setStatus] = useState("");
  useEffect(() => {
    api<{ items: CompJobBrief[] }>(`/api/index-comp${status ? `?status=${status}` : ""}`)
      .then((r) => setRows(r.items))
      .catch(() => setRows([]));
  }, [status]);
  return (
    <Card title="分度補償" data-testid="cj-list">
      <Typography.Paragraph type="secondary">
        由出貨精度檢驗的 ISO 230-2 實測產生旋轉軸的螺距與反向間隙補償，輸出 FANUC、Siemens、Heidenhain、三菱格式，寫入機台參數後建立再驗單確認效果。
        到精度檢驗單的「分度定位與重複精度」項目按「產生分度補償」。
      </Typography.Paragraph>
      <Space style={{ marginBottom: 12 }}>
        <Select value={status} onChange={setStatus} style={{ width: 140 }} options={[{ value: "", label: "全部狀態" }, ...Object.entries(COMP_STATUS).map(([value, s]) => ({ value, label: s.label }))]} />
      </Space>
      <Table<CompJobBrief>
        rowKey="id"
        size="small"
        loading={rows === null}
        dataSource={rows ?? []}
        columns={[
          { title: "單號", dataIndex: "number", render: (v, r) => <Link href={`/index-comp/${r.id}`}>{v}</Link> },
          { title: "機台", render: (_, r) => <Link href={`/machines/${r.machine.id}`}>{r.machine.serial}</Link> },
          { title: "控制器／軸", render: (_, r) => `${r.controller_label}／${r.axis}` },
          { title: "來源檢驗單", render: (_, r) => (r.source_test ? <Link href={`/precision-tests/${r.source_test.id}`}>{r.source_test.number}</Link> : "") },
          { title: "A 補償前 → 預估（″）", render: (_, r) => `${r.before.a} → ${r.predicted.a}` },
          { title: "B（″）", render: (_, r) => `${r.before.b} → ${r.predicted.b}` },
          { title: "參數版次", dataIndex: "param_set_version" },
          { title: "狀態", dataIndex: "status", render: (v: CompStatus) => <Tag color={COMP_STATUS[v].color}>{COMP_STATUS[v].label}</Tag> },
          { title: "建立", render: (_, r) => `${r.created_by ?? ""} ${r.created_at?.slice(0, 10) ?? ""}` },
        ]}
      />
    </Card>
  );
}
