"use client";

import { Empty, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { ProtoStatusTag, SeverityTag } from "@/components/ProtoIssueDrawer";
import { api, type ProtoIssue } from "@/lib/api";

/** 文件頁「試作問題」分頁（P51）：這個圖號與它在試作 BOM 下子件的問題。 */
export default function DocProtoIssues({ docId }: { docId: number }) {
  const [rows, setRows] = useState<ProtoIssue[] | null>(null);
  useEffect(() => {
    api<ProtoIssue[]>(`/api/documents/${docId}/prototype-issues`).then(setRows).catch(() => setRows([]));
  }, [docId]);
  if (rows && !rows.length) return <Empty description="沒有試作問題" />;
  return (
    <Table<ProtoIssue>
      rowKey="id"
      size="small"
      loading={rows === null}
      dataSource={rows ?? []}
      data-testid="doc-proto-issues"
      pagination={{ pageSize: 20, hideOnSinglePage: true }}
      columns={[
        {
          title: "編號",
          width: 130,
          render: (_, r) => <Link href={`/prototypes/${r.build.id}?issue=${r.id}`}>{r.number}</Link>,
        },
        { title: "試作", width: 70, render: (_, r) => r.build.code },
        { title: "嚴重度", width: 70, render: (_, r) => <SeverityTag s={r.severity} /> },
        { title: "分類", dataIndex: "category_label", width: 90 },
        {
          title: "標題",
          render: (_, r) => (
            <>
              {r.title}
              {r.via && (
                <Tag style={{ marginLeft: 6 }}>
                  {r.via} {r.document?.full_number}
                </Tag>
              )}
            </>
          ),
        },
        { title: "發現時版次", width: 90, render: (_, r) => r.document_version_label || "—" },
        { title: "狀態", width: 90, render: (_, r) => <ProtoStatusTag s={r.status} /> },
        {
          title: "ECR",
          width: 100,
          render: (_, r) => (r.ecr ? <Link href={`/changes/ecr/${r.ecr.id}`}>{r.ecr.number}</Link> : <Typography.Text type="secondary">—</Typography.Text>),
        },
      ]}
    />
  );
}
