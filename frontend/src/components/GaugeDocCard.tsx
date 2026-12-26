"use client";

import { Card, Table, Tag } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { GaugeValidityTag } from "@/components/Gauges";
import { api, type GaugeBrief } from "@/lib/api";
import { gated } from "@/lib/session";

/** 文件頁「檢驗」分頁：依這份圖面製作的治具與檢具（P79）。沒有資料時不顯示。 */
function GaugeDocCard({ documentId }: { documentId: number }) {
  const [rows, setRows] = useState<GaugeBrief[] | null>(null);
  useEffect(() => {
    api<GaugeBrief[]>(`/api/gauges?document_id=${documentId}`)
      .then(setRows)
      .catch(() => setRows([]));
  }, [documentId]);
  if (!rows?.length) return null;
  return (
    <Card size="small" title={`治具與檢具（${rows.length}）`} extra={<Link href="/gauges?kind=tooling">量具與治具</Link>} data-testid="gauge-doc-card">
      <Table<GaugeBrief>
        rowKey="id"
        size="small"
        pagination={false}
        dataSource={rows}
        columns={[
          { title: "編號", width: 110, render: (_, g) => <Link href={`/gauges/${g.id}`}>{g.number}</Link> },
          { title: "名稱", dataIndex: "name" },
          { title: "依版次", width: 80, render: (_, g) => g.revision || "—" },
          {
            title: "狀態",
            width: 160,
            render: (_, g) => (
              <>
                <GaugeValidityTag g={g} />
                {g.needs_review && <Tag color="orange">改版待確認</Tag>}
              </>
            ),
          },
          { title: "下次點檢", width: 110, render: (_, g) => g.next_check_due_on ?? "—" },
        ]}
      />
    </Card>
  );
}

export default gated("quality", GaugeDocCard);
