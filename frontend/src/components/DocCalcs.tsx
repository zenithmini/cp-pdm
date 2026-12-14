"use client";

import { PlusOutlined } from "@ant-design/icons";
import { Alert, Button, Space, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { CalcLinkTable } from "@/components/CalcSheetPanel";
import { OkTag } from "@/components/MechCalcResult";
import { api, type CalcLink, type CalcSettings, type MechRunRow } from "@/lib/api";

export interface DocCalcsData {
  items: CalcLink[];
  pending: number;
  config: CalcSettings;
}

/** 一般文件頁「計算書」分頁：這份零件或組立背後的計算書、關鍵結果與狀態。 */
export default function DocCalcs({ docId, editable, onChanged }: { docId: number; editable: boolean; onChanged?: () => void }) {
  const [data, setData] = useState<DocCalcsData | null>(null);
  const load = useCallback(() => {
    api<DocCalcsData>(`/api/documents/${docId}/calcs`)
      .then(setData)
      .catch(() => setData({ items: [], pending: 0, config: { enabled: true, on_submit: "warn", notify_on_release: true } }));
  }, [docId]);
  useEffect(load, [load]);
  const [runs, setRuns] = useState<MechRunRow[] | null>(null);
  useEffect(() => {
    api<{ items: MechRunRow[] }>(`/api/documents/${docId}/mech-calc`)
      .then((r) => setRuns(r.items))
      .catch(() => setRuns([]));
  }, [docId]);

  const pending = data?.items.filter((x) => x.status === "pending").length ?? 0;
  return (
    <>
      {pending > 0 && (
        <Alert
          style={{ marginBottom: 12 }}
          type={data?.config.on_submit === "block" ? "error" : "warning"}
          showIcon
          data-testid="doc-calcs-pending"
          message={`有 ${pending} 份計算書待確認`}
          description={
            data?.config.on_submit === "block"
              ? "這份文件改版後還沒確認計算是否仍適用；管理員已設定待確認時不能送審。"
              : "這份文件改版後還沒確認計算是否仍適用；送審時會提醒審核者。"
          }
        />
      )}
      <CalcLinkTable
        rows={data?.items ?? []}
        loading={data === null}
        side="target"
        canEdit={editable}
        onChanged={() => {
          load();
          onChanged?.();
        }}
      />
      <Typography.Paragraph type="secondary" style={{ marginTop: 8, marginBottom: 0 }}>
        計算書在計算書文件的「計算資料」分頁關聯到零件或組立。<Link href="/calcs">看全部計算書</Link>
      </Typography.Paragraph>
      <Space style={{ marginTop: 20, marginBottom: 8 }} align="center">
        <Typography.Title level={5} style={{ margin: 0 }}>
          機構計算紀錄
        </Typography.Title>
        {editable && (
          <Link href={`/mech-calc?tool=shaft&document_id=${docId}`}>
            <Button size="small" icon={<PlusOutlined />} data-testid="doc-mech-new">
              新增計算
            </Button>
          </Link>
        )}
      </Space>
      <Table<MechRunRow>
        rowKey="id"
        size="small"
        pagination={false}
        loading={runs === null}
        dataSource={runs ?? []}
        data-testid="doc-mech-runs"
        locale={{ emptyText: "沒有以這份文件為對象的機構計算" }}
        columns={[
          { title: "編號", dataIndex: "number", width: 130, render: (v, r) => <Link href={`/mech-calc/runs/${r.id}`}>{v}</Link> },
          { title: "工具", dataIndex: "tool_label", width: 120 },
          { title: "標題", dataIndex: "title" },
          {
            title: "結果",
            width: 220,
            render: (_, r) => (
              <Space size={4} wrap>
                <OkTag ok={r.ok} />
                {r.stale && <Tag color="orange">需重新計算</Tag>}
              </Space>
            ),
          },
          {
            title: "計算書",
            width: 160,
            render: (_, r) => (r.calc_document ? <Link href={`/documents/${r.calc_document.id}`}>{r.calc_document.full_number}</Link> : "—"),
          },
        ]}
      />
    </>
  );
}
