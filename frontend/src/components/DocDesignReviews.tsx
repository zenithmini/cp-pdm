"use client";

import { Alert, Empty, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import DrActionTable from "@/components/DrActionTable";
import { api, DR_CONCLUSION, DR_STAGES, DR_STATUS, type DesignReview, type DocDesignReviews as Data } from "@/lib/api";

/** 文件頁「設計審查」分頁：這份文件參加過的審查會議與相關待辦。 */
export default function DocDesignReviews({ docId, canEditUser, onChanged }: { docId: number; canEditUser: boolean; onChanged?: () => void }) {
  const [data, setData] = useState<Data | null>(null);
  const load = useCallback(() => {
    api<Data>(`/api/documents/${docId}/design-reviews`)
      .then(setData)
      .catch(() => setData({ reviews: [], actions: [], open: 0, config: { enabled: true, on_submit: "warn", remind_days: 3 } }));
  }, [docId]);
  useEffect(load, [load]);

  if (data && !data.reviews.length && !data.actions.length)
    return (
      <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="這份文件還沒有設計審查紀錄">
        <Link href="/design-reviews">到設計審查頁新增會議</Link>
      </Empty>
    );

  return (
    <>
      {!!data?.open && data.config.enabled && data.config.on_submit !== "off" && (
        <Alert
          style={{ marginBottom: 12 }}
          type={data.config.on_submit === "block" ? "error" : "warning"}
          showIcon
          data-testid="doc-dr-open"
          message={`有 ${data.open} 項設計審查待辦未結案`}
          description={data.config.on_submit === "block" ? "管理員已設定：待辦未結案前不能送審。" : "送審時會提醒審核者。"}
        />
      )}
      <Typography.Title level={5}>審查會議</Typography.Title>
      <Table<DesignReview>
        rowKey="id"
        size="small"
        pagination={false}
        loading={data === null}
        dataSource={data?.reviews ?? []}
        data-testid="doc-dr-reviews"
        columns={[
          { title: "編號", width: 100, render: (_, r) => <Link href={`/design-reviews/${r.id}`}>{r.number}</Link> },
          { title: "階段", width: 140, render: (_, r) => DR_STAGES[r.stage] },
          { title: "會議名稱", dataIndex: "title" },
          { title: "日期", width: 110, render: (_, r) => r.held_on ?? "未定" },
          { title: "審查時版次", width: 100, render: (_, r) => r.reviewed_revision ?? "—" },
          {
            title: "結論",
            width: 110,
            render: (_, r) => (r.conclusion ? <Tag color={DR_CONCLUSION[r.conclusion].color}>{DR_CONCLUSION[r.conclusion].label}</Tag> : "—"),
          },
          { title: "狀態", width: 90, render: (_, r) => <Tag color={DR_STATUS[r.status].color}>{DR_STATUS[r.status].label}</Tag> },
        ]}
      />
      <Typography.Title level={5} style={{ marginTop: 16 }}>
        相關待辦
      </Typography.Title>
      <DrActionTable
        rows={data?.actions ?? []}
        loading={data === null}
        canEditUser={canEditUser}
        onChanged={() => {
          load();
          onChanged?.();
        }}
      />
      <Typography.Paragraph type="secondary" style={{ marginTop: 8, marginBottom: 0 }}>
        相關待辦包括指定這份文件的待辦，以及沒指定文件、但會議審查了這份文件的待辦。
      </Typography.Paragraph>
    </>
  );
}
