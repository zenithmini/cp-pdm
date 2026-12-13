"use client";

import { PlusOutlined } from "@ant-design/icons";
import { Alert, Button, Space, Table, Typography } from "antd";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { NewToleranceStackModal } from "@/components/ToleranceStackModals";
import { TsResultTag, TsStatusTag } from "@/components/TsTags";
import { api, tsFmt, type DocToleranceStacksData, type ToleranceStack } from "@/lib/api";

/** 文件頁「公差」分頁：這份文件是組立或尺寸鏈零件的公差分析。 */
export default function DocToleranceStacks({ docId, canCreate }: { docId: number; canCreate: boolean }) {
  const router = useRouter();
  const [data, setData] = useState<DocToleranceStacksData | null>(null);
  const [creating, setCreating] = useState(false);
  const load = useCallback(() => {
    api<DocToleranceStacksData>(`/api/documents/${docId}/tolerance-stacks`)
      .then(setData)
      .catch(() => setData({ items: [], stale: 0, applicable: false }));
  }, [docId]);
  useEffect(load, [load]);

  return (
    <>
      {data && data.stale > 0 && (
        <Alert
          style={{ marginBottom: 12 }}
          type="warning"
          showIcon
          data-testid="doc-ts-stale"
          message={`${data.stale} 張已確認的公差分析用到的文件已改版發行，需要重新確認`}
        />
      )}
      <Space style={{ marginBottom: 8, width: "100%", justifyContent: "space-between" }}>
        <Typography.Text type="secondary">共 {data?.items.length ?? 0} 張公差分析</Typography.Text>
        {canCreate && data?.applicable && (
          <Button size="small" icon={<PlusOutlined />} onClick={() => setCreating(true)} data-testid="doc-ts-new">
            以此為組立新增分析
          </Button>
        )}
      </Space>
      <Table<ToleranceStack>
        rowKey="id"
        size="small"
        pagination={false}
        loading={data === null}
        dataSource={data?.items ?? []}
        data-testid="doc-ts-list"
        locale={{ emptyText: "沒有公差分析用到這份文件" }}
        columns={[
          { title: "編號", width: 100, render: (_, s) => <Link href={`/tolerance-stacks/${s.id}`}>{s.number}</Link> },
          { title: "標題", render: (_, s) => s.title },
          { title: "關係", width: 90, render: (_, s) => (s.role === "assembly" ? "組立" : "尺寸鏈零件") },
          { title: "組立", width: 130, render: (_, s) => s.document.doc_number },
          {
            title: "WC 範圍",
            width: 150,
            render: (_, s) => (s.calc.wc ? `${tsFmt(s.calc.wc.min)} ～ ${tsFmt(s.calc.wc.max)}` : "—"),
          },
          { title: "判定", width: 90, render: (_, s) => <TsResultTag s={s} /> },
          { title: "狀態", width: 170, render: (_, s) => <TsStatusTag s={s} /> },
        ]}
      />
      <NewToleranceStackModal
        open={creating}
        documentId={docId}
        onClose={() => setCreating(false)}
        onCreated={(s) => {
          setCreating(false);
          router.push(`/tolerance-stacks/${s.id}`);
        }}
      />
    </>
  );
}
