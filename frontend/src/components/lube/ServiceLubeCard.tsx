"use client";

// P101：服務工單的「潤滑回廠檢查」：建立或開啟檢查，顯示各潤滑點的換油到期。

import { App, Button, Card, Tag, Typography } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { DueTable } from "@/components/MachineLube";
import { api, LUBE_STATUS, type LubeBrief, type LubeDue, type LubeRecord } from "@/lib/api";

export default function ServiceLubeCard({ orderId, canWork, tablet }: { orderId: number; canWork: boolean; tablet?: boolean }) {
  const { message } = App.useApp();
  const [d, setD] = useState<{ record: LubeBrief | null; due: LubeDue[] } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api<{ record: LubeBrief | null; due: LubeDue[] }>(`/api/service/orders/${orderId}/lube`).then(setD).catch(() => setD(null));
  }, [orderId]);
  if (!d || (!d.record && (!canWork || !d.due.length))) return null;
  const go = (id: number) => (window.location.href = tablet ? `/shop?lb=${id}` : `/lube/${id}`);
  const big = tablet ? { height: 56, fontSize: 18 } : undefined;
  return (
    <Card
      title="潤滑回廠檢查"
      data-testid="service-lube"
      extra={
        d.record ? (
          <Button style={big} onClick={() => go(d.record!.id)} data-testid="service-lube-open">
            {d.record.status === "open" ? "繼續檢查" : "查看檢查"}
          </Button>
        ) : (
          <Button
            style={big}
            loading={busy}
            data-testid="service-lube-start"
            onClick={async () => {
              setBusy(true);
              try {
                const r = await api<LubeRecord>(`/api/service/orders/${orderId}/lube`, { method: "POST" });
                go(r.id);
              } catch (e) {
                message.error((e as Error).message);
                setBusy(false);
              }
            }}
          >
            建立潤滑檢查
          </Button>
        )
      }
    >
      {d.record && (
        <Typography.Paragraph>
          檢查 {tablet ? d.record.number : <Link href={`/lube/${d.record.id}`}>{d.record.number}</Link>}・
          <Tag color={LUBE_STATUS[d.record.status].color}>{d.record.status_label}</Tag>
          {d.record.summary.split("、").slice(1).join("、")}
        </Typography.Paragraph>
      )}
      {d.due.length > 0 && <DueTable rows={d.due} testid="service-lube-due" />}
    </Card>
  );
}
