"use client";

import { DownloadOutlined, FileAddOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Empty, Space, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import LangExportButton from "@/components/LangExport";
import LifecycleTag from "@/components/LifecycleTag";
import { api, SPARE_CATEGORY, type MachineSpares as Data, type SpareLine, type SpareQuote } from "@/lib/api";
import { gated } from "@/lib/session";

export const money = (v: number | null | undefined) => (v == null ? "—" : v.toLocaleString("zh-TW", { maximumFractionDigits: 2 }));

/** 機台頁「備品清單」卡片（P47）：依凍結組態套用機種的備品定義。 */
function MachineSpares({
  machineId,
  frozen,
  modelId,
  canEdit,
}: {
  machineId: number;
  frozen: boolean;
  modelId: number;
  canEdit: boolean;
}) {
  const { message } = App.useApp();
  const router = useRouter();
  const [data, setData] = useState<Data | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!frozen) return;
    setLoading(true);
    api<Data>(`/api/machines/${machineId}/spares`)
      .then(setData)
      .catch((e) => message.error((e as Error).message))
      .finally(() => setLoading(false));
  }, [machineId, frozen, message]);

  async function quote() {
    setBusy(true);
    try {
      const q = await api<SpareQuote>("/api/spare-quotes", { method: "POST", json: { machine_ids: [machineId] } });
      message.success(`已建立報價單 ${q.number}`);
      router.push(`/spare-quotes/${q.id}`);
    } catch (e) {
      message.error((e as Error).message);
      setBusy(false);
    }
  }

  const lines = data?.lines ?? [];
  return (
    <Card
      title={`備品清單${data ? `（${lines.length} 項）` : ""}`}
      data-testid="machine-spares"
      extra={
        frozen &&
        lines.length > 0 && (
          <Space>
            <LangExportButton url={`/api/machines/${machineId}/spares.xlsx`} testid="machine-spares-export" />
            {canEdit && (
              <Button type="primary" icon={<FileAddOutlined />} loading={busy} onClick={quote} data-testid="machine-spares-quote">
                建立報價單
              </Button>
            )}
          </Space>
        )
      }
    >
      {!frozen ? (
        <Empty description="組態凍結後才能產生備品清單" />
      ) : data && data.defined === 0 ? (
        <Empty
          description={
            <>
              機種還沒有定義備品，請到 <Link href={`/documents/${modelId}?tab=spares`}>機種文件的「備品」分頁</Link> 設定
            </>
          }
        />
      ) : (
        <Space direction="vertical" style={{ width: "100%" }}>
          {data && (data.warnings > 0 || data.missing_price > 0) && (
            <Alert
              type="warning"
              showIcon
              message={[data.warnings ? `${data.warnings} 項有版次或停產提醒` : "", data.missing_price ? `${data.missing_price} 項沒有單價` : ""]
                .filter(Boolean)
                .join("；")}
            />
          )}
          <Table<SpareLine>
            rowKey={(x) => `${x.kind}-${x.id}`}
            size="small"
            loading={loading}
            pagination={false}
            dataSource={lines}
            locale={{ emptyText: "這台機台沒有用到機種定義的備品" }}
            summary={() =>
              data && lines.length > 0 ? (
                <Table.Summary.Row>
                  <Table.Summary.Cell index={0} colSpan={6} align="right">
                    合計
                  </Table.Summary.Cell>
                  <Table.Summary.Cell index={1} align="right">
                    <span data-testid="machine-spares-total">{money(data.total)}</span>
                  </Table.Summary.Cell>
                  <Table.Summary.Cell index={2} colSpan={2} />
                </Table.Summary.Row>
              ) : null
            }
            columns={[
              { title: "類別", width: 90, render: (_, x) => <Tag color={SPARE_CATEGORY[x.category]?.color}>{x.category_label}</Tag> },
              {
                title: "圖號／料號",
                width: 240,
                render: (_, x) => (
                  <Space size={4} style={{ whiteSpace: "nowrap" }}>
                    <Link href={x.link}>{x.number}</Link>
                    {x.lifecycle && <LifecycleTag lifecycle={x.lifecycle} suggest={x.suggest} testid={`spare-life-${x.number}`} />}
                  </Space>
                ),
              },
              { title: "名稱", dataIndex: "name" },
              { title: "裝用量", width: 80, align: "right", render: (_, x) => x.installed ?? "—" },
              {
                title: "建議數量",
                width: 100,
                align: "right",
                render: (_, x) => (
                  <span data-testid={`spare-qty-${x.number}`}>
                    {x.quantity} {x.unit}
                  </span>
                ),
              },
              { title: "單價", width: 90, align: "right", render: (_, x) => money(x.unit_price) },
              { title: "金額", width: 100, align: "right", render: (_, x) => money(x.amount) },
              { title: "交期", width: 70, render: (_, x) => (x.lead_time_days != null ? `${x.lead_time_days} 天` : "—") },
              {
                title: "提醒",
                width: 260,
                render: (_, x) =>
                  x.warnings.length ? (
                    <Space direction="vertical" size={0} data-testid={`spare-warn-${x.number}`}>
                      {x.warnings.map((w) => (
                        <Typography.Text key={w} type="warning">
                          {w}
                        </Typography.Text>
                      ))}
                    </Space>
                  ) : null,
              },
            ]}
          />
          {data && data.unused.length > 0 && (
            <Typography.Text type="secondary">
              這台沒有用到、不計入：{data.unused.map((u) => u.number).join("、")}
            </Typography.Text>
          )}
        </Space>
      )}
    </Card>
  );
}

export default gated("service", MachineSpares);
