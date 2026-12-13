"use client";

import { PlusOutlined } from "@ant-design/icons";
import { Alert, Button, Space, Table, Typography } from "antd";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { ApCounts, FmeaStatusTag } from "@/components/FmeaTags";
import NewFmeaModal from "@/components/NewFmeaModal";
import { api, type Fmea } from "@/lib/api";

interface Data {
  items: Fmea[];
  open_h: number;
  needs_review: number;
  applicable: boolean;
}

/** 文件頁「DFMEA」分頁：以這份文件為分析對象，或對策關聯到這份文件的 DFMEA。 */
export default function DocFmeas({ docId, canCreate, onChanged }: { docId: number; canCreate: boolean; onChanged?: () => void }) {
  const router = useRouter();
  const [data, setData] = useState<Data | null>(null);
  const [creating, setCreating] = useState(false);
  const load = useCallback(() => {
    api<Data>(`/api/documents/${docId}/fmeas`)
      .then((d) => {
        setData(d);
        onChanged?.();
      })
      .catch(() => setData({ items: [], open_h: 0, needs_review: 0, applicable: false }));
  }, [docId, onChanged]);
  useEffect(load, [load]);

  return (
    <>
      {data && data.open_h > 0 && (
        <Alert style={{ marginBottom: 12 }} type="error" showIcon message={`還有 ${data.open_h} 項 AP＝H 的失效模式對策未完成`} data-testid="doc-fmea-open-h" />
      )}
      {data && data.needs_review > 0 && (
        <Alert style={{ marginBottom: 12 }} type="warning" showIcon message={`${data.needs_review} 份 DFMEA 用到的文件已改版發行，需要重新檢討`} />
      )}
      <Space style={{ marginBottom: 8, width: "100%", justifyContent: "space-between" }}>
        <Typography.Text type="secondary">共 {data?.items.length ?? 0} 份 DFMEA</Typography.Text>
        {canCreate && data?.applicable && (
          <Button size="small" icon={<PlusOutlined />} onClick={() => setCreating(true)} data-testid="doc-fmea-new">
            新增 DFMEA
          </Button>
        )}
      </Space>
      <Table<Fmea>
        rowKey="id"
        size="small"
        pagination={false}
        loading={data === null}
        dataSource={data?.items ?? []}
        tableLayout="fixed"
        data-testid="doc-fmea-list"
        locale={{ emptyText: "沒有 DFMEA 用到這份文件" }}
        columns={[
          { title: "編號", width: 100, render: (_, f) => <Link href={`/fmeas/${f.id}`}>{f.number}</Link> },
          { title: "標題", ellipsis: true, render: (_, f) => f.title },
          { title: "關係", width: 110, render: (_, f) => (f.role === "target" ? "分析對象" : "對策關聯") },
          { title: "AP 分布", width: 240, render: (_, f) => <ApCounts f={f} /> },
          { title: "未結案 H", width: 90, align: "right", render: (_, f) => f.counts.open_h || "—" },
          { title: "狀態", width: 180, render: (_, f) => <FmeaStatusTag f={f} /> },
        ]}
      />
      <NewFmeaModal
        open={creating}
        documentId={docId}
        onClose={() => setCreating(false)}
        onCreated={(f) => {
          setCreating(false);
          router.push(`/fmeas/${f.id}`);
        }}
      />
    </>
  );
}
