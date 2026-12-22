"use client";

import { DownloadOutlined } from "@ant-design/icons";
import { App, Button, Card, Col, DatePicker, Empty, Row, Space, Statistic, Table, Typography } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type KnowledgeStats as Stats } from "@/lib/api";

const pct = (v: number | null) => (v === null ? "—" : `${Math.round(v * 100)}%`);

/** 設計知識搜尋統計（P86，工程師以上） */
export default function KnowledgeStats({ onSearch }: { onSearch: (q: string) => void }) {
  const { message } = App.useApp();
  const [range, setRange] = useState<[Dayjs, Dayjs]>([dayjs().subtract(89, "day"), dayjs()]);
  const [data, setData] = useState<Stats | null>(null);
  const [loading, setLoading] = useState(false);
  const qs = `since=${range[0].format("YYYY-MM-DD")}&until=${range[1].format("YYYY-MM-DD")}`;

  useEffect(() => {
    setLoading(true);
    api<Stats>(`/api/knowledge/stats?${qs}`)
      .then(setData)
      .catch((e) => message.error((e as Error).message))
      .finally(() => setLoading(false));
  }, [qs, message]);

  const qLink = (q: string) => (
    <Typography.Link onClick={() => onSearch(q)} data-testid="stats-q">
      {q}
    </Typography.Link>
  );
  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Space wrap>
        <DatePicker.RangePicker allowClear={false} value={range} onChange={(v) => v?.[0] && v[1] && setRange([v[0], v[1]])} />
        <Button icon={<DownloadOutlined />} href={`/api/knowledge/stats/export.xlsx?${qs}`}>
          匯出 Excel
        </Button>
      </Space>
      <Row gutter={[16, 16]}>
        {[
          ["搜尋次數", data?.searches ?? "—"],
          ["使用人數", data?.users ?? "—"],
          ["找不到資料", data?.zero_count ?? "—"],
          ["點擊率", pct(data?.click_rate ?? null)],
          ["平均點擊名次", data?.avg_rank ?? "—"],
          ["用到語意比對", pct(data?.semantic_rate ?? null)],
        ].map(([t, v]) => (
          <Col key={t as string} xs={12} md={4}>
            <Card size="small" loading={loading}>
              <Statistic title={t as string} value={v as string | number} />
            </Card>
          </Col>
        ))}
      </Row>
      <Row gutter={16}>
        <Col xs={24} lg={12}>
          <Card title="找不到資料的查詢" size="small" data-testid="stats-zero">
            <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
              補一篇設計經驗，或把慣用說法加進同義詞庫，下次就找得到。
            </Typography.Paragraph>
            <Table
              rowKey="q"
              size="small"
              pagination={false}
              loading={loading}
              dataSource={data?.zero ?? []}
              locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="沒有零結果的查詢" /> }}
              columns={[
                { title: "查詢", dataIndex: "q", render: qLink },
                { title: "次數", dataIndex: "count", width: 70, align: "right" },
                {
                  title: "",
                  width: 170,
                  render: (_, x) => (
                    <Space size={8}>
                      <Link href={`/lessons?new=1&title=${encodeURIComponent(x.q)}`}>建立設計經驗</Link>
                      <Link href={`/knowledge?tab=synonyms&q=${encodeURIComponent(x.q)}`}>加同義詞</Link>
                    </Space>
                  ),
                },
              ]}
            />
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card title="熱門查詢" size="small">
            <Table
              rowKey="q"
              size="small"
              pagination={false}
              loading={loading}
              dataSource={data?.top ?? []}
              columns={[
                { title: "查詢", dataIndex: "q", render: qLink },
                { title: "次數", dataIndex: "count", width: 70, align: "right" },
                { title: "其中零結果", dataIndex: "zero", width: 100, align: "right" },
              ]}
            />
          </Card>
        </Col>
      </Row>
      <Row gutter={16}>
        <Col xs={24} lg={12}>
          <Card title="各來源被點次數" size="small">
            <Table
              rowKey="type"
              size="small"
              pagination={false}
              loading={loading}
              dataSource={data?.by_source ?? []}
              columns={[
                { title: "來源", dataIndex: "label" },
                { title: "點擊次數", dataIndex: "count", width: 100, align: "right" },
              ]}
            />
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card title="每週搜尋量" size="small">
            <Table
              rowKey="week"
              size="small"
              pagination={false}
              loading={loading}
              dataSource={data?.weekly ?? []}
              columns={[
                { title: "週（週一）", dataIndex: "week" },
                { title: "搜尋次數", dataIndex: "count", width: 100, align: "right" },
              ]}
            />
          </Card>
        </Col>
      </Row>
    </Space>
  );
}
