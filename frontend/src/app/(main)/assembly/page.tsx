"use client";

import { Card, Checkbox, Input, Progress, Select, Space, Table, Tabs, Tag, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { api, type AssemblyRecordBrief, type WorkInstructionBrief } from "@/lib/api";

const WI_COLOR: Record<string, string> = { draft: "default", released: "green", obsolete: "red" };

function Instructions() {
  const [rows, setRows] = useState<WorkInstructionBrief[] | null>(null);
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [stale, setStale] = useState(false);
  useEffect(() => {
    const sp = new URLSearchParams();
    if (q) sp.set("q", q);
    if (status) sp.set("status", status);
    if (stale) sp.set("stale", "true");
    setRows(null);
    api<WorkInstructionBrief[]>(`/api/assembly/instructions?${sp}`)
      .then(setRows)
      .catch(() => setRows([]));
  }, [q, status, stale]);
  return (
    <>
      <Space wrap style={{ marginBottom: 12 }}>
        <Input.Search allowClear placeholder="編號、名稱、圖號" style={{ width: 240 }} onSearch={setQ} />
        <Select
          style={{ width: 120 }}
          value={status}
          onChange={setStatus}
          options={[
            { value: "", label: "使用中" },
            { value: "released", label: "已發行" },
            { value: "draft", label: "草稿" },
            { value: "obsolete", label: "已作廢" },
          ]}
        />
        <Checkbox checked={stale} onChange={(e) => setStale(e.target.checked)}>
          只看文件已改版待確認
        </Checkbox>
      </Space>
      <Table<WorkInstructionBrief>
        className="pdm-sticky"
        rowKey="id"
        size="small"
        loading={!rows}
        dataSource={rows ?? []}
        pagination={{ pageSize: 50, hideOnSinglePage: true }}
        locale={{ emptyText: "還沒有作業指導書。到組立文件的「作業指導書」分頁建立。" }}
        columns={[
          { title: "編號", width: 130, render: (_, w) => <Link href={`/documents/${w.document.id}?tab=wi&kind=${w.kind}`}>{w.number}</Link> },
          { title: "種類", width: 90, render: (_, w) => <Tag color={w.kind === "final_test" ? "purple" : "blue"}>{w.kind_label}</Tag> },
          { title: "版", dataIndex: "rev", width: 50 },
          { title: "名稱", dataIndex: "title" },
          { title: "文件", width: 220, render: (_, w) => `${w.document.full_number} ${w.document.title}` },
          {
            title: "狀態",
            width: 170,
            render: (_, w) => (
              <Space size={4}>
                <Tag color={WI_COLOR[w.status]}>{w.status_label}</Tag>
                {w.stale && <Tag color="orange">文件已改版</Tag>}
              </Space>
            ),
          },
          { title: "步驟／檢查項", width: 110, render: (_, w) => `${w.step_count}／${w.check_count}` },
          { title: "發行", width: 160, render: (_, w) => (w.released_at ? `${w.released_by} ${dayjs(w.released_at).format("YYYY-MM-DD")}` : "—") },
        ]}
      />
    </>
  );
}

function Records() {
  const [rows, setRows] = useState<AssemblyRecordBrief[] | null>(null);
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [failOnly, setFailOnly] = useState(false);
  useEffect(() => {
    const sp = new URLSearchParams();
    if (q) sp.set("q", q);
    if (status) sp.set("status", status);
    if (failOnly) sp.set("fail", "true");
    setRows(null);
    api<AssemblyRecordBrief[]>(`/api/assembly/records?${sp}`)
      .then(setRows)
      .catch(() => setRows([]));
  }, [q, status, failOnly]);
  return (
    <>
      <Space wrap style={{ marginBottom: 12 }}>
        <Input.Search allowClear placeholder="紀錄編號、機台序號、圖號" style={{ width: 240 }} onSearch={setQ} data-testid="asm-search" />
        <Select
          style={{ width: 120 }}
          value={status}
          onChange={setStatus}
          options={[
            { value: "", label: "全部" },
            { value: "in_progress", label: "進行中" },
            { value: "completed", label: "已完成" },
          ]}
        />
        <Checkbox checked={failOnly} onChange={(e) => setFailOnly(e.target.checked)}>
          只看有 NG
        </Checkbox>
      </Space>
      <Table<AssemblyRecordBrief>
        className="pdm-sticky"
        rowKey="id"
        size="small"
        loading={!rows}
        dataSource={rows ?? []}
        pagination={{ pageSize: 50, hideOnSinglePage: true }}
        locale={{ emptyText: "還沒有組裝紀錄。現場在平板 /shop 輸入機台序號後開始組裝。" }}
        columns={[
          { title: "紀錄", width: 130, render: (_, r) => <Link href={`/assembly/records/${r.id}`}>{r.number}</Link> },
          { title: "機台", width: 130, render: (_, r) => <Link href={`/machines/${r.machine.id}`}>{r.machine.serial}</Link> },
          { title: "種類", width: 90, render: (_, r) => <Tag color={r.kind === "final_test" ? "purple" : "blue"}>{r.kind_label}</Tag> },
          { title: "文件", render: (_, r) => `${r.document.full_number} ${r.document.title}` },
          { title: "指導書", width: 140, render: (_, r) => `${r.wi.number} 第 ${r.wi.rev} 版` },
          {
            title: "進度",
            width: 150,
            render: (_, r) => (
              <Progress size="small" percent={Math.round((100 * r.done) / Math.max(1, r.step_total))} format={() => `${r.done}/${r.step_total}`} status={r.fail ? "exception" : undefined} />
            ),
          },
          { title: "NG", width: 50, render: (_, r) => (r.fail ? <Tag color="red">{r.fail}</Tag> : "") },
          {
            title: "狀態",
            width: 140,
            render: (_, r) => (
              <Space size={4}>
                <Tag color={r.status === "completed" ? "green" : "processing"}>{r.status_label}</Tag>
                {r.deviation && <Tag color="orange">特採</Tag>}
              </Space>
            ),
          },
          { title: "開始", width: 150, render: (_, r) => `${r.started_by} ${r.started_at ? dayjs(r.started_at).format("MM-DD HH:mm") : ""}` },
        ]}
      />
    </>
  );
}

function Inner() {
  const search = useSearchParams();
  const router = useRouter();
  const tab = search.get("tab") ?? "records";
  return (
    <Card title="作業指導書／組裝紀錄">
      <Typography.Paragraph type="secondary">
        工程師在組立文件的「作業指導書」分頁撰寫並發行；現場在平板 /shop 輸入機台序號，依指導書逐步填寫扭力、量測值與照片。
      </Typography.Paragraph>
      <Tabs
        activeKey={tab}
        onChange={(k) => router.replace(`/assembly?tab=${k}`)}
        items={[
          { key: "records", label: "組裝紀錄", children: tab === "records" ? <Records /> : null },
          { key: "instructions", label: "作業指導書", children: tab === "instructions" ? <Instructions /> : null },
        ]}
      />
    </Card>
  );
}

export default function AssemblyPage() {
  return (
    <Suspense>
      <Inner />
    </Suspense>
  );
}
