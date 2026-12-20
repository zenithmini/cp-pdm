"use client";

import { Card, Input, Select, Space, Table, Tag, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { api, SHIP_PACKAGE_STATUS, type ShipPackageBrief } from "@/lib/api";

const FILTERS = [
  { value: "", label: "全部" },
  { value: "draft", label: "待核准" },
  { value: "approved", label: "已核准" },
  { value: "changed", label: "內容已變更" },
  { value: "cancelled", label: "已作廢" },
];

function Packages() {
  const router = useRouter();
  const params = useSearchParams();
  const filter = params.get("f") ?? "";
  const [q, setQ] = useState("");
  const [rows, setRows] = useState<ShipPackageBrief[] | null>(null);

  useEffect(() => {
    const sp = new URLSearchParams();
    if (q) sp.set("q", q);
    if (filter === "changed") sp.set("changed", "true");
    else if (filter) sp.set("status", filter);
    setRows(null);
    api<ShipPackageBrief[]>(`/api/ship-docs/packages?${sp}`)
      .then(setRows)
      .catch(() => setRows([]));
  }, [q, filter]);

  return (
    <Card
      title="出貨文件包"
      extra={<Typography.Text type="secondary">在機台頁建立；隨機文件清單在機種文件頁設定</Typography.Text>}
      data-testid="ship-packages"
    >
      <Space wrap style={{ marginBottom: 12 }}>
        <Input.Search allowClear placeholder="文件包編號、機台序號、客戶" style={{ width: 260 }} onSearch={setQ} />
        <Select style={{ width: 140 }} value={filter} options={FILTERS} onChange={(v) => router.replace(v ? `/ship-packages?f=${v}` : "/ship-packages")} data-testid="ship-filter" />
      </Space>
      <Table<ShipPackageBrief>
        rowKey="id"
        size="small"
        loading={!rows}
        dataSource={rows ?? []}
        pagination={{ pageSize: 50, hideOnSinglePage: true }}
        columns={[
          { title: "編號", width: 130, dataIndex: "number" },
          {
            title: "機台",
            width: 140,
            render: (_, p) => <Link href={`/machines/${p.machine.id}`}>{p.machine.serial}</Link>,
          },
          { title: "機種", render: (_, p) => `${p.machine.model.doc_number} ${p.machine.model.title}` },
          { title: "客戶", width: 160, render: (_, p) => p.machine.customer || "—" },
          { title: "出貨日", width: 110, render: (_, p) => p.machine.shipped_on ?? "—" },
          {
            title: "狀態",
            width: 150,
            render: (_, p) => (
              <Space size={4} wrap>
                <Tag color={SHIP_PACKAGE_STATUS[p.status].color}>{p.status_label}</Tag>
                {p.changes.length > 0 && (
                  <Tag color="red" title={p.changes.join("；")}>
                    內容已變更
                  </Tag>
                )}
              </Space>
            ),
          },
          {
            title: "核准",
            width: 170,
            render: (_, p) => (p.approved_at ? `${p.approved_by} ${dayjs(p.approved_at).format("YYYY-MM-DD")}` : "—"),
          },
          {
            title: "客戶連結",
            width: 150,
            render: (_, p) =>
              p.link.state === "none" ? (
                "—"
              ) : (
                <span>
                  <Tag color={p.link.state === "active" ? "green" : "red"}>{p.link.state === "active" ? "有效" : "已到期"}</Tag>
                  下載 {p.downloads}
                </span>
              ),
          },
        ]}
      />
    </Card>
  );
}

export default function ShipPackagesPage() {
  return (
    <Suspense>
      <Packages />
    </Suspense>
  );
}
