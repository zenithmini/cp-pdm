"use client";

import { Empty, Spin, Table, Tag } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, DOC_STATES, type WhereUsedEntry } from "@/lib/api";

type Row = WhereUsedEntry & { key: string; children?: Row[] };

function toRows(list: WhereUsedEntry[], prefix = ""): Row[] {
  return list.map((e, i) => {
    const key = `${prefix}${i}-${e.id}`;
    return { ...e, key, children: e.used_in.length ? toRows(e.used_in, `${key}/`) : undefined };
  });
}

/** 被引用（Where-used）：哪些組立用到這份文件／外購件，可以往上展開到頂層。 */
export default function WhereUsed({ docId, partId }: { docId?: number; partId?: number }) {
  const [data, setData] = useState<Row[] | null>(null);

  useEffect(() => {
    const path = docId ? `/api/documents/${docId}/where-used` : `/api/parts/${partId}/where-used`;
    api<WhereUsedEntry[]>(path).then((r) => setData(toRows(r)));
  }, [docId, partId]);

  if (!data) return <Spin />;
  if (data.length === 0) return <Empty description="沒有組立的 BOM 用到它" />;
  return (
    <Table<Row>
      rowKey="key"
      size="small"
      pagination={false}
      dataSource={data}
      expandable={{ defaultExpandAllRows: false }}
      columns={[
        {
          title: "組立圖號",
          render: (_, r) => (
            <span>
              <Link href={`/documents/${r.id}`}>{r.number}</Link>
              {r.cycle && (
                <Tag color="red" style={{ marginLeft: 6 }}>
                  循環參照
                </Tag>
              )}
            </span>
          ),
        },
        { title: "名稱", dataIndex: "title" },
        { title: "版次", width: 140, render: (_, r) => `${r.version_label}${r.version_released ? "（發行版）" : "（工作中）"}` },
        {
          title: "狀態",
          width: 90,
          render: (_, r) => <Tag color={DOC_STATES[r.state].color}>{DOC_STATES[r.state].label}</Tag>,
        },
        { title: "用量", width: 100, render: (_, r) => `${r.quantity} ${r.unit}` },
      ]}
    />
  );
}
