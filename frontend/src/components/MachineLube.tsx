"use client";

// P101：機台頁的「潤滑與加注」卡片：各潤滑點的換油到期、加注／換油／回廠檢查紀錄、潤滑保養表、建立保養工單。

import { FilePdfOutlined, PlusOutlined, ToolOutlined } from "@ant-design/icons";
import { App, Button, Card, Empty, Space, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, authUrl, LUBE_DUE, LUBE_STATUS, type LubeBrief, type LubeDue, type LubeMachine, type LubeRecord } from "@/lib/api";
import { canEdit, useCurrentUser, gated } from "@/lib/session";

export function DueTable({ rows, testid = "lb-due" }: { rows: LubeDue[]; testid?: string }) {
  return (
    <Table<LubeDue>
      size="small"
      rowKey="key"
      pagination={false}
      dataSource={rows}
      data-testid={testid}
      columns={[
        { title: "潤滑點", dataIndex: "name" },
        { title: "油品", render: (_, d) => `${d.oil}，${d.qty} ${d.unit}` },
        {
          title: "週期",
          render: (_, d) => [d.months && `${d.months} 個月`, d.hours && `${d.hours} h`].filter(Boolean).join(" 或 ") + (d.first_change ? "（首次換油）" : ""),
        },
        { title: "基準", render: (_, d) => (d.base_date ? `${d.base_date}・${d.base_hours ?? 0} h${d.base_record ? `（${d.base_record}）` : ""}` : "—") },
        { title: "預估目前", render: (_, d) => (d.est_hours === null ? "—" : `${d.est_hours} h`) },
        {
          title: "下次換油",
          render: (_, d) =>
            d.due_date ? (
              <span>
                {d.due_date}
                {d.due_hours !== null && `・${d.due_hours} h`}
                <Typography.Text type="secondary">（{d.by === "hours" ? "依時數" : "依時間"}）</Typography.Text>
              </span>
            ) : (
              "—"
            ),
        },
        {
          title: "狀態",
          render: (_, d) => (
            <Tag color={LUBE_DUE[d.state]?.color} data-testid="lb-due-state">
              {LUBE_DUE[d.state]?.label}
              {d.days !== null && d.state !== "ok" && (d.days > 0 ? `（${d.days} 天）` : `（逾 ${-d.days} 天）`)}
            </Tag>
          ),
        },
      ]}
    />
  );
}

function MachineLube({ machineId, modelId }: { machineId: number; modelId: number | null }) {
  const { message } = App.useApp();
  const router = useRouter();
  const user = useCurrentUser();
  const [d, setD] = useState<LubeMachine | null>(null);
  const [busy, setBusy] = useState("");
  useEffect(() => {
    api<LubeMachine>(`/api/machines/${machineId}/lube`).then(setD).catch(() => setD(null));
  }, [machineId]);
  const fillOpen = d?.items.find((x) => x.status === "open" && (x.kind === "ship" || x.kind === "assembly"));
  const filled = d?.items.some((x) => x.status === "accepted" && (x.kind === "ship" || x.kind === "assembly"));
  const dueSoon = d?.due.some((x) => x.state === "due_soon" || x.state === "overdue");

  async function create(kind: "ship" | "change") {
    setBusy(kind);
    try {
      const r = await api<LubeRecord>(`/api/machines/${machineId}/lube`, { method: "POST", json: { kind } });
      router.push(`/lube/${r.id}`);
    } catch (e) {
      message.error((e as Error).message);
      setBusy("");
    }
  }

  async function order() {
    setBusy("order");
    try {
      const o = await api<{ id: number; number: string }>(`/api/machines/${machineId}/lube/maintenance-order`, { method: "POST" });
      message.success(`已建立保養工單 ${o.number}`);
      router.push(`/service/${o.id}`);
    } catch (e) {
      message.error((e as Error).message);
      setBusy("");
    }
  }

  return (
    <Card
      title="潤滑與加注"
      data-testid="machine-lube"
      extra={
        <Space wrap>
          {modelId && <Link href={`/lube/specs/${modelId}`}>機種潤滑點</Link>}
          {d?.has_spec && (
            <Button size="small" icon={<FilePdfOutlined />} href={authUrl(`/api/machines/${machineId}/lube/chart.pdf`)} target="_blank" data-testid="lb-chart">
              潤滑保養表
            </Button>
          )}
          {canEdit(user) && d?.has_spec && !fillOpen && !filled && (
            <Button size="small" icon={<PlusOutlined />} loading={busy === "ship"} onClick={() => create("ship")} data-testid="lb-create">
              建立出貨加注
            </Button>
          )}
          {canEdit(user) && d?.has_spec && d.shipped && (
            <Button size="small" loading={busy === "change"} onClick={() => create("change")} data-testid="lb-change">
              登記換油
            </Button>
          )}
          {canEdit(user) && dueSoon && (
            <Button size="small" type="primary" icon={<ToolOutlined />} loading={busy === "order"} onClick={order} data-testid="lb-order">
              建立保養工單
            </Button>
          )}
        </Space>
      }
    >
      {!d ? null : !d.has_spec ? (
        <Empty description="機種還沒有設定潤滑點" image={Empty.PRESENTED_IMAGE_SIMPLE} />
      ) : (
        <>
          <DueTable rows={d.due} />
          {d.items.length > 0 && (
            <Table<LubeBrief>
              style={{ marginTop: 12 }}
              size="small"
              rowKey="id"
              pagination={false}
              dataSource={d.items}
              columns={[
                { title: "單號", dataIndex: "number", render: (v, r) => <Link href={`/lube/${r.id}`}>{v}</Link> },
                { title: "種類", dataIndex: "kind_label" },
                { title: "日期", dataIndex: "done_on" },
                { title: "運轉時數", render: (_, r) => (r.run_hours === null ? "—" : `${r.run_hours} h`) },
                { title: "摘要", dataIndex: "summary", render: (v: string) => v.split("、").slice(1).join("、") || "—" },
                {
                  title: "狀態",
                  render: (_, r) => (
                    <Tag color={LUBE_STATUS[r.status].color}>
                      {r.status_label}
                      {r.result_label && `（${r.result_label}）`}
                    </Tag>
                  ),
                },
              ]}
            />
          )}
        </>
      )}
    </Card>
  );
}

export default gated("production", MachineLube);
