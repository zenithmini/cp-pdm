"use client";

import { PlusOutlined } from "@ant-design/icons";
import { Button, Space, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { RegisterModal } from "@/components/PaperCopyModals";
import PaperCopyTable from "@/components/PaperCopyTable";
import { api, type PaperCopyBrief } from "@/lib/api";

/** 文件頁「紙本」：各版次發出的紙本、資料室正本與借閱。 */
export default function DocPaperCopies({
  doc,
  editable,
  onChanged,
}: {
  doc: { id: number; doc_number: string; title: string };
  editable: boolean;
  onChanged?: () => void;
}) {
  const [data, setData] = useState<{ items: PaperCopyBrief[]; enabled: boolean; loan_days: number } | null>(null);
  const [creating, setCreating] = useState(false);
  const load = useCallback(() => {
    api<{ items: PaperCopyBrief[]; enabled: boolean; loan_days: number }>(`/api/documents/${doc.id}/paper-copies`)
      .then(setData)
      .catch(() => setData({ items: [], enabled: true, loan_days: 7 }));
  }, [doc.id]);
  useEffect(load, [load]);
  const changed = () => {
    load();
    onChanged?.();
  };
  const open = data?.items.filter((c) => c.status === "active" || c.status === "recall") ?? [];
  return (
    <div data-testid="doc-paper">
      <Space style={{ marginBottom: 8, width: "100%", justifyContent: "space-between" }} wrap>
        <Typography.Text type="secondary">
          在外 {open.reduce((n, c) => n + c.copies, 0)} 份（{open.length} 筆），發圖單發出時自動登記；文件出新版或作廢時，舊版紙本會列為待回收。
          <Link href={`/paper-copies?tab=all&document_id=${doc.id}`}> 到紙本圖清單</Link>
        </Typography.Text>
        {editable && data?.enabled && (
          <Button icon={<PlusOutlined />} onClick={() => setCreating(true)}>
            登記紙本
          </Button>
        )}
      </Space>
      <PaperCopyTable rows={data?.items ?? []} loading={data === null} editable={editable} showDocument={false} selectable loanDays={data?.loan_days} onChanged={changed} />
      <RegisterModal
        open={creating}
        doc={doc}
        onClose={() => setCreating(false)}
        onSaved={() => {
          setCreating(false);
          changed();
        }}
      />
    </div>
  );
}
