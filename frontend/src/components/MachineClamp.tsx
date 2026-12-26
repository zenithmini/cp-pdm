"use client";

// P100：機台頁的「夾緊與剎車測試」卡片：出廠與回廠的測試單、建立新測試、機種規格入口。

import { PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Empty, Space, Table, Tag } from "antd";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, CLAMP_STATUS, type ClampBrief, type ClampTest } from "@/lib/api";
import { canEdit, useCurrentUser, gated } from "@/lib/session";

function MachineClamp({ machineId, modelId }: { machineId: number; modelId: number | null }) {
  const { message } = App.useApp();
  const router = useRouter();
  const user = useCurrentUser();
  const [d, setD] = useState<{ items: ClampBrief[]; has_spec: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api<{ items: ClampBrief[]; has_spec: boolean }>(`/api/machines/${machineId}/clamp`).then(setD).catch(() => setD({ items: [], has_spec: false }));
  }, [machineId]);
  const open = d?.items.find((x) => x.status === "open" && x.kind !== "service");
  return (
    <Card
      title="夾緊與剎車測試"
      data-testid="machine-clamp"
      extra={
        <Space>
          {modelId && <Link href={`/clamp/specs/${modelId}`}>機種夾緊器規格</Link>}
          {canEdit(user) && d?.has_spec && !open && (
            <Button
              size="small"
              icon={<PlusOutlined />}
              loading={busy}
              data-testid="cl-create"
              onClick={async () => {
                setBusy(true);
                try {
                  const t = await api<ClampTest>(`/api/machines/${machineId}/clamp`, { method: "POST", json: {} });
                  router.push(`/clamp/${t.id}`);
                } catch (e) {
                  message.error((e as Error).message);
                  setBusy(false);
                }
              }}
            >
              建立出貨測試
            </Button>
          )}
        </Space>
      }
    >
      {!d ? null : !d.items.length ? (
        <Empty description={d.has_spec ? "還沒有夾緊測試；組裝時可從組裝紀錄的「夾緊測試」檢查項開始" : "機種還沒有夾緊器規格"} image={Empty.PRESENTED_IMAGE_SIMPLE} />
      ) : (
        <Table<ClampBrief>
          size="small"
          rowKey="id"
          pagination={false}
          dataSource={d.items}
          columns={[
            { title: "單號", dataIndex: "number", render: (v, r) => <Link href={`/clamp/${r.id}`}>{v}</Link> },
            { title: "種類", dataIndex: "kind_label" },
            { title: "摘要", dataIndex: "summary", render: (v: string) => v.split("、").slice(1).join("、") || "—" },
            {
              title: "狀態",
              render: (_, r) => (
                <Tag color={CLAMP_STATUS[r.status].color}>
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

export default gated("production", MachineClamp);
