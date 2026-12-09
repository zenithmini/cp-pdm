"use client";

import { Table, Tag } from "antd";
import Link from "next/link";
import { DOC_STATES, DOC_TYPES, type DocRef } from "@/lib/api";

/** 文件清單（ECR、ECN 使用）。 */
export default function DocRefTable({ docs }: { docs: DocRef[] }) {
  return (
    <Table<DocRef>
      rowKey="id"
      size="small"
      pagination={false}
      dataSource={docs}
      columns={[
        { title: "圖號", dataIndex: "doc_number", render: (v, d) => <Link href={`/documents/${d.id}`}>{v}</Link> },
        { title: "名稱", dataIndex: "title" },
        { title: "類型", dataIndex: "doc_type", width: 110, render: (t: DocRef["doc_type"]) => DOC_TYPES[t] },
        { title: "版次", dataIndex: "revision", width: 80 },
        {
          title: "狀態",
          dataIndex: "state",
          width: 100,
          render: (s: DocRef["state"]) => <Tag color={DOC_STATES[s].color}>{DOC_STATES[s].label}</Tag>,
        },
      ]}
    />
  );
}
