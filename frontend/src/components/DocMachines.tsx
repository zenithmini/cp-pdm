"use client";

import { Segmented, Space, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, MACHINE_STATUS_COLOR, type MachineUsing } from "@/lib/api";
import { gated } from "@/lib/session";

/** 文件頁「出貨機台」分頁與外購件頁：實際組態用到這份文件（或外購件）的機台與版次。 */
function DocMachines({ documentId, partId }: { documentId?: number; partId?: number }) {
  const [rows, setRows] = useState<MachineUsing[]>([]);
  const [revisions, setRevisions] = useState<Record<string, number>>({});
  const [rev, setRev] = useState<string>("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const p = new URLSearchParams();
    if (documentId) p.set("document_id", String(documentId));
    if (partId) p.set("part_id", String(partId));
    if (rev) p.set("revision", rev);
    setLoading(true);
    api<{ items: MachineUsing[]; revisions: Record<string, number> }>(`/api/machines/using?${p}`)
      .then((r) => {
        setRows(r.items);
        if (!rev) setRevisions(r.revisions);
      })
      .catch(() => setRows([]))
      .finally(() => setLoading(false));
  }, [documentId, partId, rev]);

  const revs = Object.keys(revisions);
  return (
    <Space direction="vertical" style={{ width: "100%" }} data-testid="doc-machines">
      {documentId && revs.length > 0 && (
        <Space>
          <Typography.Text type="secondary">版次：</Typography.Text>
          <Segmented
            value={rev}
            onChange={(v) => setRev(v as string)}
            options={[
              { value: "", label: "全部" },
              ...revs.map((r) => ({ value: r, label: `${r} 版（${revisions[r]} 台）` })),
            ]}
          />
        </Space>
      )}
      <Table<MachineUsing>
        rowKey="id"
        size="small"
        loading={loading}
        dataSource={rows}
        pagination={{ pageSize: 20, hideOnSinglePage: true }}
        locale={{ emptyText: "沒有已凍結組態的機台用到" }}
        columns={[
          { title: "機台", width: 140, render: (_, m) => <Link href={`/machines/${m.id}`}>{m.serial}</Link> },
          { title: "機種", render: (_, m) => (m.model ? `${m.model.doc_number} ${m.model.title}` : "—") },
          { title: "客戶", dataIndex: "customer", width: 140 },
          { title: "狀態", width: 90, render: (_, m) => <Tag color={MACHINE_STATUS_COLOR[m.status]}>{m.status_label}</Tag> },
          { title: "出貨日", dataIndex: "shipped_on", width: 110, render: (v: string | null) => v ?? "—" },
          ...(documentId ? [{ title: "版次", width: 80, render: (_: unknown, m: MachineUsing) => m.revisions.join("、") || "—" }] : []),
          { title: "數量", dataIndex: "quantity", width: 70, align: "right" as const },
        ]}
      />
    </Space>
  );
}

export default gated("production", DocMachines);
