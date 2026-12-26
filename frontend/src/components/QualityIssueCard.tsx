"use client";

import { Card, Table } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { qiColumns } from "@/components/QualityTags";
import { api, type QiBrief } from "@/lib/api";
import { gated } from "@/lib/session";

/** 機台頁、文件頁的「品質異常」小卡（P78）。沒有資料時不顯示。 */
function QualityIssueCard({ machineId, documentId }: { machineId?: number; documentId?: number }) {
  const [rows, setRows] = useState<QiBrief[] | null>(null);
  const q = machineId ? `machine_id=${machineId}` : `document_id=${documentId}`;
  useEffect(() => {
    api<QiBrief[]>(`/api/quality/issues?${q}`)
      .then(setRows)
      .catch(() => setRows([]));
  }, [q]);
  if (!rows?.length) return null;
  const open = rows.filter((r) => !["closed", "cancelled"].includes(r.status)).length;
  return (
    <Card size="small" title={`品質異常（${rows.length} 件${open ? `，未結案 ${open}` : ""}）`} extra={<Link href="/quality">品質異常清單</Link>} data-testid="qi-card">
      <Table<QiBrief>
        rowKey="id"
        size="small"
        pagination={{ pageSize: 10, hideOnSinglePage: true }}
        dataSource={rows}
        columns={[...qiColumns, { title: "建立", width: 110, render: (_, x) => x.created_at.slice(0, 10) }]}
      />
    </Card>
  );
}

export default gated("quality", QualityIssueCard);
