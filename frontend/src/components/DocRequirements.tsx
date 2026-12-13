"use client";

import { Alert, App, Empty, Table, Typography } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { ReqPriorityTag, ReqStatusTag, ReqVerifyTag, StaleTag } from "@/components/ReqTags";
import { api, type Requirement } from "@/lib/api";

/** 文件頁「需求」分頁：這份文件實現或驗證的需求（含經由計算書、公差分析、DFMEA、檢驗單的關聯）。 */
export default function DocRequirements({ docId }: { docId: number }) {
  const { message } = App.useApp();
  const [items, setItems] = useState<Requirement[] | null>(null);

  useEffect(() => {
    api<{ items: Requirement[] }>(`/api/documents/${docId}/requirements`)
      .then((r) => setItems(r.items))
      .catch((e) => {
        message.error(e.message);
        setItems([]);
      });
  }, [docId, message]);

  if (items && !items.length)
    return <Empty description="還沒有需求關聯到這份文件。到「需求追溯」頁的需求明細可以新增關聯。" />;
  return (
    <>
      {items?.some((x) => x.verify === "failed" && x.status !== "cancelled") && (
        <Alert type="error" showIcon style={{ marginBottom: 12 }} message="有需求驗證結果不符合，請檢討設計或計算" />
      )}
      <Table<Requirement>
        rowKey="id"
        size="small"
        loading={items === null}
        dataSource={items ?? []}
        pagination={false}
        tableLayout="fixed"
        data-testid="doc-requirements"
        columns={[
          { title: "需求", width: 100, render: (_, r) => <Link href={`/requirements/${r.id}`}>{r.number}</Link> },
          { title: "條號", width: 70, dataIndex: "code" },
          {
            title: "標題",
            ellipsis: true,
            render: (_, r) => (
              <>
                {r.title} <Typography.Text type="secondary">{r.project.code}</Typography.Text>
              </>
            ),
          },
          { title: "目標", width: 130, dataIndex: "target_text" },
          { title: "優先度", width: 70, render: (_, r) => <ReqPriorityTag priority={r.priority} /> },
          { title: "關聯方式", width: 170, ellipsis: true, render: (_, r) => (r.via ?? []).join("、") },
          { title: "狀態", width: 80, render: (_, r) => <ReqStatusTag status={r.status} /> },
          {
            title: "驗證",
            width: 190,
            render: (_, r) => (
              <>
                <ReqVerifyTag verify={r.verify} /> {r.stale > 0 && <StaleTag />}
              </>
            ),
          },
        ]}
      />
    </>
  );
}
