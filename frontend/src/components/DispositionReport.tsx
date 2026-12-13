"use client";

import { DownloadOutlined } from "@ant-design/icons";
import { App, Button, Card, DatePicker, Empty, Space, Statistic, Table, Tag, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useEffect, useState } from "react";
import { GroupedBarChart } from "@/components/BarChart";
import { money } from "@/components/EcnEffectivityPanel";
import { api, type DispositionReport as Report, type DispositionRow } from "@/lib/api";

/** 變更管理「處置與成本」分頁（P44）。 */
export default function DispositionReport() {
  const { message } = App.useApp();
  const [range, setRange] = useState<[dayjs.Dayjs, dayjs.Dayjs]>([dayjs().subtract(5, "month").startOf("month"), dayjs()]);
  const [r, setR] = useState<Report | null>(null);
  const qs = `start=${range[0].format("YYYY-MM-DD")}&end=${range[1].format("YYYY-MM-DD")}`;

  useEffect(() => {
    api<Report>(`/api/changes/dispositions/report?${qs}`)
      .then(setR)
      .catch((e) => message.error(e.message));
  }, [qs, message]);

  const ecnLink = (e: { id: number; number: string; title: string }) => <Link href={`/changes/ecn/${e.id}`}>{`${e.number} ${e.title}`}</Link>;
  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }} data-testid="disp-report">
      <Space wrap>
        <DatePicker.RangePicker
          picker="month"
          value={range}
          allowClear={false}
          onChange={(v) => v && v[0] && v[1] && setRange([v[0].startOf("month"), v[1].endOf("month")])}
        />
        <Button icon={<DownloadOutlined />} href={`/api/changes/dispositions/report.xlsx?${qs}`}>
          匯出 Excel
        </Button>
        <Typography.Text type="secondary">依 ECN 執行日歸月；成本＝報廢數量 × 單價＋重工、改裝、退回的每單位費用 × 數量</Typography.Text>
      </Space>
      {!r ? (
        <Card loading />
      ) : (
        <>
          <Space size={48} wrap>
            <Statistic title="報廢數量" value={r.totals.scrap_qty} />
            <Statistic title="報廢成本" value={money(r.totals.scrap_cost)} />
            <Statistic title="重工／改裝成本" value={money(r.totals.rework_cost)} />
            <Statistic title="有處置的 ECN" value={r.totals.ecns} />
            <Statistic title="未完成處置" value={r.open.length} suffix={r.overdue ? <Tag color="red">逾期 {r.overdue}</Tag> : null} />
          </Space>
          <Card size="small" title="每月處置成本（千元）">
            <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 2fr) minmax(0, 1fr)", gap: 16, alignItems: "start" }}>
              <GroupedBarChart
                categories={r.months.map((m) => m.month.slice(2))}
                series={[
                  { key: "scrap", label: "報廢", values: r.months.map((m) => Math.round(m.scrap_cost / 100) / 10) },
                  { key: "rework", label: "重工／改裝", values: r.months.map((m) => Math.round(m.rework_cost / 100) / 10) },
                ]}
              />
              <Table
                size="small"
                rowKey="month"
                pagination={false}
                dataSource={r.months}
                columns={[
                  { title: "月份", dataIndex: "month", width: 80 },
                  { title: "報廢", dataIndex: "scrap_cost", align: "right", render: (v: number) => money(v) },
                  { title: "重工／改裝", dataIndex: "rework_cost", align: "right", render: (v: number) => money(v) },
                ]}
              />
            </div>
          </Card>
          <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr) minmax(0, 1fr)", gap: 16 }}>
            <Card size="small" title="處置成本最高的 ECN">
              <Table
                size="small"
                rowKey="id"
                pagination={false}
                dataSource={r.top}
                locale={{ emptyText: <Empty description="期間內沒有處置成本" /> }}
                columns={[
                  { title: "ECN", ellipsis: true, render: (_, x) => ecnLink(x) },
                  { title: "報廢", dataIndex: "scrap_qty", width: 60, align: "right" },
                  { title: "合計", dataIndex: "cost", width: 100, align: "right", render: (v: number) => money(v) },
                  { title: "未完成", dataIndex: "open", width: 70, align: "right" },
                ]}
              />
            </Card>
            <Space direction="vertical" size={16} style={{ width: "100%" }}>
              <Card size="small" title="30 天內生效">
                <Table
                  size="small"
                  rowKey={(x) => `${x.ecn.id}-${x.document}`}
                  pagination={false}
                  dataSource={r.upcoming}
                  locale={{ emptyText: "沒有" }}
                  columns={[
                    { title: "ECN", ellipsis: true, render: (_, x) => ecnLink(x.ecn) },
                    { title: "文件", dataIndex: "document", width: 150 },
                    {
                      title: "生效日",
                      width: 140,
                      render: (_, x) => (
                        <span>
                          {x.effective_date}（{x.days <= 0 ? "今天" : `${x.days} 天後`}）
                        </span>
                      ),
                    },
                  ]}
                />
              </Card>
              <Card size="small" title="已生效、ERP 尚未確認">
                {r.effective_unacked.length ? (
                  <Space wrap>
                    {r.effective_unacked.map((e) => (
                      <Tag key={e.id} color="orange">
                        <Link href={`/changes/ecn/${e.id}`}>{e.number}</Link>
                      </Tag>
                    ))}
                  </Space>
                ) : (
                  <Typography.Text type="secondary">沒有</Typography.Text>
                )}
              </Card>
            </Space>
          </div>
          <Card size="small" title={`未完成的處置（${r.open.length}）`}>
            <Table<DispositionRow>
              size="small"
              rowKey="id"
              pagination={{ pageSize: 20, hideOnSinglePage: true }}
              dataSource={r.open}
              data-testid="disp-open"
              columns={[
                { title: "ECN", width: 220, ellipsis: true, render: (_, x) => ecnLink(x.ecn) },
                { title: "文件", width: 220, ellipsis: true, render: (_, x) => `${x.document.full_number} ${x.document.title}` },
                { title: "地點", dataIndex: "location_label", width: 110 },
                { title: "處置", dataIndex: "action_label", width: 90 },
                { title: "數量", dataIndex: "qty", width: 70, align: "right" },
                { title: "負責人", width: 90, render: (_, x) => x.owner?.display_name ?? "—" },
                {
                  title: "預定完成",
                  render: (_, x) => (
                    <span>
                      {x.due_date ?? "—"}
                      {x.overdue_days > 0 && (
                        <Typography.Text type="danger" style={{ marginLeft: 6 }}>
                          逾期 {x.overdue_days} 天
                        </Typography.Text>
                      )}
                    </span>
                  ),
                },
              ]}
            />
          </Card>
        </>
      )}
    </Space>
  );
}
