"use client";

import { ReloadOutlined } from "@ant-design/icons";
import { App, Button, Card, Empty, Segmented, Space, Table, Tabs, Tag, Typography } from "antd";
import dayjs from "dayjs";
import { useCallback, useEffect, useState } from "react";
import { api, type SlowRequestRoute, type SlowRequestRow, type SlowRequestSummary } from "@/lib/api";

/** P73：系統狀態頁的「慢請求」卡片：依功能（路由）彙總最近幾天超過門檻的請求。 */
export default function SlowRequestsCard() {
  const { message } = App.useApp();
  const [days, setDays] = useState(7);
  const [data, setData] = useState<SlowRequestSummary | null>(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setData(await api<SlowRequestSummary>(`/api/system/slow-requests?days=${days}`));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [days, message]);

  useEffect(() => {
    load();
  }, [load]);

  const ms = (v: number) => (v >= 1000 ? `${(v / 1000).toFixed(1)} 秒` : `${v} 毫秒`);
  const threshold = data ? ms(data.threshold_ms) : "";

  return (
    <Card
      title="慢請求"
      data-testid="slow-requests"
      extra={
        <Space>
          <Segmented<number>
            value={days}
            onChange={setDays}
            options={[
              { label: "1 天", value: 1 },
              { label: "7 天", value: 7 },
              { label: "30 天", value: 30 },
            ]}
          />
          <Button icon={<ReloadOutlined />} loading={loading} onClick={load}>
            重新整理
          </Button>
        </Space>
      }
    >
      {data && (
        <Typography.Paragraph type="secondary">
          記錄回應超過 {threshold} 的請求（門檻由 PDM_SLOW_REQUEST_MS 設定），只存功能路徑，不含文件編號與搜尋內容，保留 30 天。最近 24 小時{" "}
          <Tag color={data.last_24h > 50 ? "orange" : "default"}>{data.last_24h} 筆</Tag>
        </Typography.Paragraph>
      )}
      {data && data.total === 0 ? (
        <Empty description={`最近 ${data.days} 天沒有超過 ${threshold} 的請求`} />
      ) : (
        <Tabs
          items={[
            {
              key: "routes",
              label: `依功能（${data?.routes.length ?? 0}）`,
              children: (
                <Table<SlowRequestRoute>
                  size="small"
                  rowKey={(r) => `${r.method} ${r.route}`}
                  loading={loading}
                  dataSource={data?.routes ?? []}
                  pagination={{ pageSize: 10, hideOnSinglePage: true }}
                  columns={[
                    { title: "功能路徑", render: (_, r) => <Typography.Text code>{`${r.method} ${r.route}`}</Typography.Text> },
                    { title: "次數", dataIndex: "count", width: 80, align: "right" },
                    { title: "p95", dataIndex: "p95_ms", width: 100, align: "right", render: ms },
                    { title: "最慢", dataIndex: "max_ms", width: 100, align: "right", render: ms },
                    { title: "平均查詢數", dataIndex: "avg_queries", width: 110, align: "right" },
                    { title: "最近一次", dataIndex: "last_at", width: 150, render: (v: string) => dayjs(v).format("MM-DD HH:mm") },
                  ]}
                />
              ),
            },
            {
              key: "recent",
              label: "最近 50 筆",
              children: (
                <Table<SlowRequestRow>
                  size="small"
                  rowKey="id"
                  loading={loading}
                  dataSource={data?.recent ?? []}
                  pagination={{ pageSize: 10, hideOnSinglePage: true }}
                  columns={[
                    { title: "時間", dataIndex: "created_at", width: 150, render: (v: string) => dayjs(v).format("MM-DD HH:mm:ss") },
                    { title: "功能路徑", render: (_, r) => <Typography.Text code>{`${r.method} ${r.route}`}</Typography.Text> },
                    { title: "狀態", dataIndex: "status_code", width: 70 },
                    { title: "耗時", dataIndex: "duration_ms", width: 100, align: "right", render: ms },
                    { title: "資料庫", width: 140, align: "right", render: (_, r) => `${r.queries} 次／${ms(r.db_ms)}` },
                    { title: "使用者", dataIndex: "user", width: 120, render: (v: string | null) => v ?? "—" },
                  ]}
                />
              ),
            },
          ]}
        />
      )}
    </Card>
  );
}
