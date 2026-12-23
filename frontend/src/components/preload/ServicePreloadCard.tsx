"use client";

// P99：服務工單的「凸輪預壓重調」：建立或開啟重調紀錄，對照出廠與之前的最終值。

import { App, Button, Card, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { FinalCell } from "@/components/preload/PreloadView";
import { api, PRELOAD_STATUS, type PreloadBrief, type PreloadRecord } from "@/lib/api";

export default function ServicePreloadCard({ orderId, canWork, tablet }: { orderId: number; canWork: boolean; tablet?: boolean }) {
  const { message } = App.useApp();
  const [d, setD] = useState<{ record: PreloadBrief | null; factory: PreloadBrief[] } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api<{ record: PreloadBrief | null; factory: PreloadBrief[] }>(`/api/service/orders/${orderId}/preload`).then(setD).catch(() => setD(null));
  }, [orderId]);
  if (!d || (!d.record && !canWork)) return null;
  const go = (id: number) => (window.location.href = tablet ? `/shop?pl=${id}` : `/preload/${id}`);
  const big = tablet ? { height: 56, fontSize: 18 } : undefined;
  return (
    <Card
      title="凸輪預壓重調"
      data-testid="service-preload"
      extra={
        d.record ? (
          <Button style={big} onClick={() => go(d.record!.id)} data-testid="service-preload-open">
            {d.record.status === "open" ? "繼續重調紀錄" : "查看重調紀錄"}
          </Button>
        ) : (
          <Button
            style={big}
            loading={busy}
            data-testid="service-preload-start"
            onClick={async () => {
              setBusy(true);
              try {
                const r = await api<PreloadRecord>(`/api/service/orders/${orderId}/preload`, { method: "POST" });
                go(r.id);
              } catch (e) {
                message.error((e as Error).message);
                setBusy(false);
              }
            }}
          >
            建立預壓重調紀錄
          </Button>
        )
      }
    >
      {d.record && (
        <Typography.Paragraph>
          重調紀錄 {tablet ? d.record.number : <Link href={`/preload/${d.record.id}`}>{d.record.number}</Link>}・{d.record.rounds} 回合・
          <Tag color={PRELOAD_STATUS[d.record.status].color}>{d.record.status_label}</Tag>
          {d.record.final && <FinalCell r={d.record} />}
        </Typography.Paragraph>
      )}
      {d.factory.length ? (
        <Table<PreloadBrief>
          size="small"
          rowKey="id"
          pagination={false}
          dataSource={d.factory.filter((x) => x.id !== d.record?.id)}
          columns={[
            { title: "之前的調整", dataIndex: "number" },
            { title: "種類", dataIndex: "kind_label" },
            { title: "日期", render: (_, x) => x.accepted_at?.slice(0, 10) },
            { title: "最終值", render: (_, x) => <FinalCell r={x} /> },
          ]}
        />
      ) : (
        <Typography.Text type="secondary">這台機台沒有出廠預壓調整紀錄可對照</Typography.Text>
      )}
    </Card>
  );
}
