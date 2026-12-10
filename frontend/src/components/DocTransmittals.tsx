"use client";

import { Table, Tag } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type DocTransmittal, REPLY_CODES, TRANSMITTAL_PURPOSE, TRANSMITTAL_STATUS } from "@/lib/api";

/** 文件頁「發圖紀錄」：這份文件哪一版發給了誰。 */
export default function DocTransmittals({ docId }: { docId: number }) {
  const [rows, setRows] = useState<DocTransmittal[] | null>(null);
  useEffect(() => {
    api<DocTransmittal[]>(`/api/documents/${docId}/transmittals`)
      .then(setRows)
      .catch(() => setRows([]));
  }, [docId]);
  return (
    <Table<DocTransmittal>
      rowKey="transmittal_id"
      size="small"
      loading={rows === null}
      dataSource={rows ?? []}
      pagination={{ pageSize: 20, hideOnSinglePage: true }}
      locale={{ emptyText: "這份文件還沒有發給外部單位" }}
      columns={[
        { title: "發圖單", dataIndex: "number", width: 110, render: (v, r) => <Link href={`/transmittals/${r.transmittal_id}`}>{v}</Link> },
        { title: "發出日", dataIndex: "issued_on", width: 110, render: (v: string | null) => v ?? "—" },
        { title: "收件單位", dataIndex: "recipient_name" },
        { title: "用途", dataIndex: "purpose", width: 100, render: (v: keyof typeof TRANSMITTAL_PURPOSE) => TRANSMITTAL_PURPOSE[v] },
        {
          title: "版次",
          dataIndex: "revision",
          width: 150,
          render: (v: string, r) => (
            <>
              {v}
              {r.newer_revision && (
                <Tag color="purple" style={{ marginLeft: 6 }}>
                  已有新版 {r.newer_revision}
                </Tag>
              )}
            </>
          ),
        },
        { title: "份數", dataIndex: "copies", width: 60, align: "right" },
        {
          title: "狀態",
          width: 220,
          render: (_, r) => (
            <>
              <Tag color={TRANSMITTAL_STATUS[r.status].color}>{TRANSMITTAL_STATUS[r.status].label}</Tag>
              {r.reply_code && <Tag color={REPLY_CODES[r.reply_code].color}>{REPLY_CODES[r.reply_code].label}</Tag>}
            </>
          ),
        },
      ]}
    />
  );
}
