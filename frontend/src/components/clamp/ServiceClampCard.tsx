"use client";

// P100：服務工單的「夾緊回廠複測」：建立或開啟複測，對照出廠與之前的保持扭矩。

import { App, Button, Card, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, CLAMP_STATUS, type ClampBrief, type ClampTest } from "@/lib/api";

export default function ServiceClampCard({ orderId, canWork, tablet }: { orderId: number; canWork: boolean; tablet?: boolean }) {
  const { message } = App.useApp();
  const [d, setD] = useState<{ test: ClampBrief | null; factory: ClampBrief[] } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api<{ test: ClampBrief | null; factory: ClampBrief[] }>(`/api/service/orders/${orderId}/clamp`).then(setD).catch(() => setD(null));
  }, [orderId]);
  if (!d || (!d.test && !canWork)) return null;
  const go = (id: number) => (window.location.href = tablet ? `/shop?ct=${id}` : `/clamp/${id}`);
  const big = tablet ? { height: 56, fontSize: 18 } : undefined;
  const prev = d.factory.filter((x) => x.id !== d.test?.id);
  return (
    <Card
      title="夾緊回廠複測"
      data-testid="service-clamp"
      extra={
        d.test ? (
          <Button style={big} onClick={() => go(d.test!.id)} data-testid="service-clamp-open">
            {d.test.status === "open" ? "繼續複測" : "查看複測"}
          </Button>
        ) : (
          <Button
            style={big}
            loading={busy}
            data-testid="service-clamp-start"
            onClick={async () => {
              setBusy(true);
              try {
                const t = await api<ClampTest>(`/api/service/orders/${orderId}/clamp`, { method: "POST" });
                go(t.id);
              } catch (e) {
                message.error((e as Error).message);
                setBusy(false);
              }
            }}
          >
            建立夾緊複測
          </Button>
        )
      }
    >
      {d.test && (
        <Typography.Paragraph>
          複測 {tablet ? d.test.number : <Link href={`/clamp/${d.test.id}`}>{d.test.number}</Link>}・
          <Tag color={CLAMP_STATUS[d.test.status].color}>{d.test.status_label}</Tag>
          {d.test.summary.split("、").slice(1).join("、")}
        </Typography.Paragraph>
      )}
      {prev.length ? (
        <Table<ClampBrief>
          size="small"
          rowKey="id"
          pagination={false}
          dataSource={prev}
          columns={[
            { title: "之前的測試", dataIndex: "number" },
            { title: "種類", dataIndex: "kind_label" },
            { title: "日期", render: (_, x) => x.accepted_at?.slice(0, 10) },
            { title: "保持扭矩", dataIndex: "summary", render: (v: string) => v.split("、").slice(1).join("、") },
          ]}
        />
      ) : (
        <Typography.Text type="secondary">這台機台沒有出廠夾緊測試可對照</Typography.Text>
      )}
    </Card>
  );
}
