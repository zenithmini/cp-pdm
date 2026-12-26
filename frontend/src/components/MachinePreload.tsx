"use client";

// P99：機台頁的「預壓調整」卡片：出廠與回廠的調整紀錄、建立新紀錄、機種規格入口。

import { PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Empty, Space, Table, Tag } from "antd";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { FinalCell } from "@/components/preload/PreloadView";
import { api, PRELOAD_STATUS, type PreloadBrief, type PreloadRecord } from "@/lib/api";
import { canEdit, useCurrentUser, gated } from "@/lib/session";

function MachinePreload({ machineId, modelId }: { machineId: number; modelId: number | null }) {
  const { message } = App.useApp();
  const router = useRouter();
  const user = useCurrentUser();
  const [d, setD] = useState<{ items: PreloadBrief[]; has_spec: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api<{ items: PreloadBrief[]; has_spec: boolean }>(`/api/machines/${machineId}/preload`).then(setD).catch(() => setD({ items: [], has_spec: false }));
  }, [machineId]);
  const open = d?.items.find((x) => x.status === "open");
  return (
    <Card
      title="凸輪預壓調整"
      data-testid="machine-preload"
      extra={
        <Space>
          {modelId && <Link href={`/preload/specs/${modelId}`}>機種預壓規格</Link>}
          {canEdit(user) && d?.has_spec && !open && (
            <Button
              size="small"
              icon={<PlusOutlined />}
              loading={busy}
              data-testid="pl-create"
              onClick={async () => {
                setBusy(true);
                try {
                  const r = await api<PreloadRecord>(`/api/machines/${machineId}/preload`, { method: "POST", json: {} });
                  router.push(`/preload/${r.id}`);
                } catch (e) {
                  message.error((e as Error).message);
                  setBusy(false);
                }
              }}
            >
              建立調整紀錄
            </Button>
          )}
        </Space>
      }
    >
      {!d ? null : !d.items.length ? (
        <Empty
          description={d.has_spec ? "還沒有預壓調整紀錄；組裝時從組裝紀錄的「預壓調整」檢查項開始" : "機種還沒有預壓規格"}
          image={Empty.PRESENTED_IMAGE_SIMPLE}
        />
      ) : (
        <Table<PreloadBrief>
          size="small"
          rowKey="id"
          pagination={false}
          dataSource={d.items}
          columns={[
            { title: "單號", dataIndex: "number", render: (v, r) => <Link href={`/preload/${r.id}`}>{v}</Link> },
            { title: "種類", dataIndex: "kind_label" },
            { title: "回合", dataIndex: "rounds" },
            { title: "最終值", render: (_, r) => <FinalCell r={r} /> },
            {
              title: "狀態",
              render: (_, r) => (
                <Tag color={PRELOAD_STATUS[r.status].color}>
                  {r.status_label}
                  {r.result_label && `（${r.result_label}）`}
                </Tag>
              ),
            },
            { title: "日期", render: (_, r) => (r.accepted_at ?? r.created_at)?.slice(0, 10) },
          ]}
        />
      )}
    </Card>
  );
}

export default gated("production", MachinePreload);
