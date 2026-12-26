"use client";

// P97：機台頁的「精度檢驗」卡片：目前的檢驗單、建立新單、機種範本入口。

import { PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Empty, Space, Table, Tag } from "antd";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, COMP_STATUS, type CompJobBrief, PRECISION_RESULT, PRECISION_STATUS, type MachinePrecision as MP, type PrecisionStatus, type PrecisionTest, type PrecisionTestBrief } from "@/lib/api";
import { canEdit, useCurrentUser, gated } from "@/lib/session";

function MachinePrecision({ machineId, modelId }: { machineId: number; modelId: number | null }) {
  const { message } = App.useApp();
  const router = useRouter();
  const user = useCurrentUser();
  const [d, setD] = useState<MP | null>(null);
  const [busy, setBusy] = useState(false);
  const [jobs, setJobs] = useState<CompJobBrief[]>([]);
  useEffect(() => {
    api<{ items: CompJobBrief[] }>(`/api/index-comp?machine_id=${machineId}`)
      .then((r) => setJobs(r.items))
      .catch(() => setJobs([]));
  }, [machineId]);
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
            {
              title: "單號",
              dataIndex: "number",
              render: (v, r) => (
                <>
                  <Link href={`/precision-tests/${r.id}`}>{v}</Link>
                  {r.comp_job_id ? <Tag color="purple" style={{ marginLeft: 6 }}>補償再驗</Tag> : null}
                </>
              ),
            },
            { title: "檢驗日期", dataIndex: "tested_on" },
            { title: "進度", render: (_, r) => `${r.progress.done}/${r.progress.total}${r.progress.fail ? `（NG ${r.progress.fail}）` : ""}` },
            { title: "狀態", dataIndex: "status", render: (v: PrecisionStatus) => <Tag color={PRECISION_STATUS[v].color}>{PRECISION_STATUS[v].label}</Tag> },
            { title: "判定", dataIndex: "result", render: (v: string) => (v ? <Tag color={PRECISION_RESULT[v].color}>{PRECISION_RESULT[v].label}</Tag> : null) },
            { title: "核准", render: (_, r) => r.approved_by?.display_name ?? "" },
          ]}
        />
      )}
      {jobs.length > 0 && (
        <div style={{ marginTop: 12 }} data-testid="machine-comp-jobs">
          <b>分度補償：</b>
          {jobs.map((x) => (
            <Link key={x.id} href={`/index-comp/${x.id}`} style={{ marginRight: 12 }}>
              {x.number}（{x.controller_label}／{x.axis}，A {x.before.a}→{x.predicted.a}″）
              <Tag color={COMP_STATUS[x.status].color} style={{ marginLeft: 4 }}>
                {COMP_STATUS[x.status].label}
              </Tag>
            </Link>
          ))}
        </div>
      )}
    </Card>
  );
}

export default gated("quality", MachinePrecision);
