"use client";

import { PlusOutlined } from "@ant-design/icons";
import { Alert, Button, Space, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { NewInspectionModal } from "@/components/InspectionModals";
import QcResultTag from "@/components/QcResultTag";
import { api, QC_KINDS, type DocInspectionsData, type Inspection } from "@/lib/api";

/** 文件頁「檢驗」分頁：各版次的首件／試作／進料檢驗紀錄。 */
export default function DocInspections({ docId, canCreate }: { docId: number; canCreate: boolean }) {
  const router = useRouter();
  const [data, setData] = useState<DocInspectionsData | null>(null);
  const [creating, setCreating] = useState(false);
  const load = useCallback(() => {
    api<DocInspectionsData>(`/api/documents/${docId}/inspections`)
      .then(setData)
      .catch(() => setData({ items: [], applicable: false, released_revision: null, first_article_done: false, latest_result: "" }));
  }, [docId]);
  useEffect(load, [load]);

  if (data && !data.applicable) return <Typography.Text type="secondary">只有 3D 模型與 2D 圖面有檢驗紀錄。</Typography.Text>;

  return (
    <>
      {data && data.released_revision && !data.first_article_done && (
        <Alert
          style={{ marginBottom: 12 }}
          type="info"
          showIcon
          data-testid="doc-qc-pending"
          message={`${data.released_revision} 版已發行，還沒有完成首件檢驗`}
          action={
            canCreate && (
              <Button size="small" type="primary" icon={<PlusOutlined />} onClick={() => setCreating(true)}>
                建立首件檢驗
              </Button>
            )
          }
        />
      )}
      <Space style={{ marginBottom: 8, width: "100%", justifyContent: "space-between" }}>
        <Typography.Text type="secondary">共 {data?.items.length ?? 0} 張檢驗單</Typography.Text>
        {canCreate && (data?.first_article_done || !data?.released_revision) && (
          <Button size="small" icon={<PlusOutlined />} onClick={() => setCreating(true)}>
            新增檢驗單
          </Button>
        )}
      </Space>
      <Table<Inspection>
        rowKey="id"
        size="small"
        pagination={false}
        loading={data === null}
        dataSource={data?.items ?? []}
        data-testid="doc-qc-list"
        columns={[
          { title: "編號", width: 100, render: (_, x) => <Link href={`/inspections/${x.id}`}>{x.number}</Link> },
          {
            title: "版次",
            width: 90,
            render: (_, x) => (
              <Space size={4}>
                <span>{x.revision}</span>
                {!x.version_released && <Tag>未發行</Tag>}
              </Space>
            ),
          },
          { title: "種類", width: 90, render: (_, x) => QC_KINDS[x.kind] },
          { title: "廠商", dataIndex: "supplier" },
          { title: "批號", dataIndex: "lot_no", width: 110 },
          { title: "日期", dataIndex: "inspected_on", width: 100 },
          { title: "OK／NG", width: 80, render: (_, x) => `${x.summary.ok}／${x.summary.ng}` },
          { title: "結果", width: 80, render: (_, x) => <QcResultTag x={x} /> },
          { title: "ECR", width: 100, render: (_, x) => (x.ecr ? <Link href={`/changes/ecr/${x.ecr.id}`}>{x.ecr.number}</Link> : "—") },
        ]}
      />
      <NewInspectionModal
        open={creating}
        documentId={docId}
        onClose={() => setCreating(false)}
        onCreated={(x) => {
          setCreating(false);
          router.push(`/inspections/${x.id}`);
        }}
      />
    </>
  );
}
