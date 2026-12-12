"use client";

import { CameraOutlined, WarningOutlined } from "@ant-design/icons";
import { App, Card, Checkbox, Space, Table, Tabs, Tag, Tooltip, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import { api, FIELD_REPORT_STATUS, type FieldReport } from "@/lib/api";

const TABS = [
  { key: "open", label: "未結" },
  { key: "acknowledged", label: "處理中" },
  { key: "closed", label: "已結案" },
  { key: "all", label: "全部" },
];

function List() {
  const router = useRouter();
  const search = useSearchParams();
  const { message } = App.useApp();
  const [status, setStatus] = useState(search.get("status") ?? "open");
  const [mine, setMine] = useState(search.get("mine") === "1");
  const documentId = search.get("document");
  const [page, setPage] = useState(1);
  const [data, setData] = useState<{ total: number; items: FieldReport[] } | null>(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(() => {
    const sp = new URLSearchParams({ page: String(page) });
    if (status !== "all") sp.set("status", status);
    if (mine) sp.set("mine", "true");
    if (documentId) sp.set("document_id", documentId);
    setLoading(true);
    api<{ total: number; items: FieldReport[] }>(`/api/field-reports?${sp}`)
      .then(setData)
      .catch((e) => message.error(e.message))
      .finally(() => setLoading(false));
  }, [status, mine, documentId, page, message]);
  useEffect(load, [load]);

  return (
    <Card
      title="現場回報"
      extra={
        <Space>
          <Link href="/reports#field-reports">統計</Link>
          <Checkbox checked={mine} onChange={(e) => (setMine(e.target.checked), setPage(1))}>
            只看我負責的
          </Checkbox>
        </Space>
      }
    >
      <Typography.Paragraph type="secondary">
        現場人員掃描圖面 QR 碼回報的問題。圖面負責人與「現場回報處理」群組會收到通知；可以認領、回覆、結案，或轉成 ECR。
      </Typography.Paragraph>
      {documentId && data?.items[0] && (
        <Typography.Paragraph>
          只顯示文件 <Link href={`/documents/${documentId}`}>{data.items[0].document.doc_number ?? data.items[0].document.title}</Link> 的回報，
          <Link href="/field-reports">顯示全部</Link>
        </Typography.Paragraph>
      )}
      <Tabs activeKey={status} onChange={(k) => (setStatus(k), setPage(1))} items={TABS} />
      <Table<FieldReport>
        rowKey="id"
        size="middle"
        loading={loading}
        dataSource={data?.items ?? []}
        onRow={(r) => ({ onClick: () => router.push(`/field-reports/${r.id}`), style: { cursor: "pointer" } })}
        pagination={{ current: page, pageSize: 50, total: data?.total ?? 0, onChange: setPage, showSizeChanger: false }}
        columns={[
          { title: "單號", dataIndex: "number", width: 100, render: (v, r) => <Link href={`/field-reports/${r.id}`}>{v}</Link> },
          {
            title: "圖面",
            width: 260,
            render: (_, r) => (
              <Space size={4} wrap>
                <span>{r.version.full_number || r.document.doc_number}</span>
                <span>{r.document.title}</span>
                <Tag>{r.version.revision} 版</Tag>
                {r.old_version && (
                  <Tooltip title={`回報的是舊版，最新版是 ${r.latest_revision}`}>
                    <Tag color="orange" icon={<WarningOutlined />}>
                      舊版
                    </Tag>
                  </Tooltip>
                )}
              </Space>
            ),
          },
          { title: "類別", dataIndex: "category_label", width: 120 },
          {
            title: "說明",
            dataIndex: "description",
            ellipsis: true,
            render: (v, r) => (
              <Space size={4}>
                {r.photo_count > 0 && (
                  <Tooltip title={`${r.photo_count} 張照片`}>
                    <CameraOutlined />
                  </Tooltip>
                )}
                <span>{v}</span>
              </Space>
            ),
          },
          {
            title: "回報者",
            width: 160,
            render: (_, r) => r.reporter.user?.display_name ?? `${r.reporter.name}${r.reporter.company ? `（${r.reporter.company}）` : ""}`,
          },
          { title: "時間", dataIndex: "created_at", width: 140, render: (v) => dayjs(v).format("YYYY-MM-DD HH:mm") },
          { title: "處理人", width: 100, render: (_, r) => r.assignee?.display_name ?? "—" },
          {
            title: "狀態",
            dataIndex: "status",
            width: 100,
            render: (s: FieldReport["status"]) => <Tag color={FIELD_REPORT_STATUS[s].color}>{FIELD_REPORT_STATUS[s].label}</Tag>,
          },
        ]}
      />
    </Card>
  );
}

export default function FieldReportsPage() {
  return (
    <Suspense>
      <List />
    </Suspense>
  );
}
