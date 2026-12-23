"use client";

// P97：機台頁的「精度檢驗」卡片：目前的檢驗單、建立新單、機種範本入口。

import { PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Empty, Space, Table, Tag } from "antd";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, PRECISION_RESULT, PRECISION_STATUS, type MachinePrecision as MP, type PrecisionStatus, type PrecisionTest, type PrecisionTestBrief } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

export default function MachinePrecision({ machineId, modelId }: { machineId: number; modelId: number | null }) {
  const { message } = App.useApp();
  const router = useRouter();
  const user = useCurrentUser();
  const [d, setD] = useState<MP | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api<MP>(`/api/machines/${machineId}/precision-tests`).then(setD).catch(() => setD({ has_template: false, tests: [] }));
  }, [machineId]);
  const open = d?.tests.find((x) => x.status !== "cancelled");
  return (
    <Card
      title="出貨精度檢驗"
      data-testid="machine-precision"
      extra={
        <Space>
          {modelId && <Link href={`/precision-tests/templates/${modelId}`} data-testid="pt-template-link">機種範本</Link>}
          {canEdit(user) && d?.has_template && (
            <Button
              size="small"
              icon={<PlusOutlined />}
              loading={busy}
              data-testid="pt-create"
              onClick={async () => {
                setBusy(true);
                try {
                  const t = await api<PrecisionTest>(`/api/machines/${machineId}/precision-tests`, { method: "POST" });
                  router.push(`/precision-tests/${t.id}`);
                } catch (e) {
                  message.error((e as Error).message);
                  setBusy(false);
                }
              }}
            >
              {open ? "重驗（建立新單）" : "建立精度檢驗單"}
            </Button>
          )}
        </Space>
      }
    >
      {!d ? null : !d.has_template && !d.tests.length ? (
        <Empty description="機種還沒有精度檢驗範本，請先到「機種範本」建立" image={Empty.PRESENTED_IMAGE_SIMPLE} />
      ) : (
        <Table<PrecisionTestBrief>
          size="small"
          rowKey="id"
          pagination={false}
          dataSource={d.tests}
          locale={{ emptyText: "還沒有檢驗單" }}
          columns={[
            { title: "單號", dataIndex: "number", render: (v, r) => <Link href={`/precision-tests/${r.id}`}>{v}</Link> },
            { title: "檢驗日期", dataIndex: "tested_on" },
            { title: "進度", render: (_, r) => `${r.progress.done}/${r.progress.total}${r.progress.fail ? `（NG ${r.progress.fail}）` : ""}` },
            { title: "狀態", dataIndex: "status", render: (v: PrecisionStatus) => <Tag color={PRECISION_STATUS[v].color}>{PRECISION_STATUS[v].label}</Tag> },
            { title: "判定", dataIndex: "result", render: (v: string) => (v ? <Tag color={PRECISION_RESULT[v].color}>{PRECISION_RESULT[v].label}</Tag> : null) },
            { title: "核准", render: (_, r) => r.approved_by?.display_name ?? "" },
          ]}
        />
      )}
    </Card>
  );
}
