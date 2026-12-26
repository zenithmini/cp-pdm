"use client";

import { Alert, Card, Empty, Space, Statistic, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import RetrofitActions from "@/components/RetrofitActions";
import { api, MACHINE_CATEGORY_COLOR, MACHINE_STATUS_COLOR, type EcnMachineRow, type EcnMachines as Data } from "@/lib/api";
import { canEdit, useCurrentUser, gated } from "@/lib/session";

/** ECN 頁「影響的機台」：實際組態用舊版的機台，依生效點判定舊版機台／不符／無法判斷，並追蹤回收改裝。 */
function EcnMachines({ ecnId, refreshKey }: { ecnId: number; refreshKey?: string }) {
  const user = useCurrentUser();
  const [data, setData] = useState<Data | null>(null);

  const load = useCallback(() => {
    api<Data>(`/api/changes/ecn/${ecnId}/machines`)
      .then(setData)
      .catch(() => setData(null));
  }, [ecnId]);

  useEffect(load, [load, refreshKey]);

  if (!data) return null;
  const editable = canEdit(user);
  return (
    <Card title="影響的機台" data-testid="ecn-machines">
      {!data.executed ? (
        <Typography.Text type="secondary">ECN 執行後列出實際組態用到舊版的出貨機台。</Typography.Text>
      ) : data.total === 0 ? (
        <Empty description="沒有已凍結組態的機台用到這些文件的舊版" />
      ) : (
        <Space direction="vertical" size="middle" style={{ width: "100%" }}>
          <Space size="large" data-testid="ecn-machines-totals">
            <Statistic title="用舊版的機台" value={data.total} />
            <Statistic title="不符生效點" value={data.mismatch} valueStyle={data.mismatch ? { color: "#cf1322" } : undefined} />
            <Statistic title="待改裝" value={data.pending} />
          </Space>
          {data.items
            .filter((it) => it.rows.length > 0 || it.warning)
            .map((it) => (
              <Card
                key={it.id}
                size="small"
                type="inner"
                data-testid={`ecn-machines-${it.document.full_number}`}
                title={
                  <Space>
                    <Link href={`/documents/${it.document.id}`}>{it.document.full_number}</Link>
                    {it.document.title}
                    <Typography.Text type="secondary">
                      {it.from_revision} → {it.to_revision}
                    </Typography.Text>
                  </Space>
                }
                extra={
                  it.retrofit.total > 0 && (
                    <Typography.Text type="secondary">
                      改裝 {it.retrofit.done + it.retrofit.not_needed} / {it.retrofit.total}
                    </Typography.Text>
                  )
                }
              >
                {it.warning && <Alert type="warning" showIcon message={it.warning} style={{ marginBottom: 8 }} />}
                <Table<EcnMachineRow>
                  rowKey={(r) => r.machine.id}
                  size="small"
                  pagination={false}
                  dataSource={it.rows}
                  columns={[
                    {
                      title: "機台",
                      width: 140,
                      render: (_, r) => <Link href={`/machines/${r.machine.id}`}>{r.machine.serial}</Link>,
                    },
                    { title: "客戶", width: 140, render: (_, r) => r.machine.customer || "—" },
                    {
                      title: "狀態",
                      width: 90,
                      render: (_, r) => <Tag color={MACHINE_STATUS_COLOR[r.machine.status]}>{r.machine.status_label}</Tag>,
                    },
                    { title: "出貨日", width: 110, render: (_, r) => r.machine.shipped_on ?? "—" },
                    { title: "機台版次", dataIndex: "revision", width: 80 },
                    {
                      title: "判定",
                      width: 100,
                      render: (_, r) => <Tag color={MACHINE_CATEGORY_COLOR[r.category]}>{r.category_label}</Tag>,
                    },
                    {
                      title: "改裝",
                      render: (_, r) => (
                        <RetrofitActions retrofit={r.retrofit} editable={editable} testId={`ecn-retrofit-${r.machine.serial}`} onDone={load} />
                      ),
                    },
                  ]}
                />
              </Card>
            ))}
          <Typography.Text type="secondary">
            指定機台序號起：序號在起點之前是舊版機台，在起點之後（含）還是舊版就是「不符」；序號前綴不同時無法判斷。
            處置有「已出貨／回收改裝」時，替每台已出貨的舊版機台建立改裝紀錄；改裝完成後機台組態更新成新版。
          </Typography.Text>
        </Space>
      )}
    </Card>
  );
}

export default gated("production", EcnMachines);
