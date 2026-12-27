"use client";

import { Alert, Card, Col, Empty, Grid, Progress, Row, Space, Spin, Statistic, Table, Tag, Tooltip, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import TaskDrawer from "@/components/TaskDrawer";
import { TaskDue, TaskTags } from "@/components/TaskTags";
import { api, type OverviewItem, type WorkOverview } from "@/lib/api";

const RED = "#cf1322";

function ItemTitle({ i, onOpen }: { i: OverviewItem; onOpen: (id: number) => void }) {
  return i.kind === "task" ? (
    <Typography.Link onClick={() => onOpen(i.id)}>{i.title}</Typography.Link>
  ) : (
    <Space size={4}>
      <Link href={`/projects/${i.project!.id}?tab=deliverables`}>{i.title}</Link>
      <Typography.Text type="secondary">交付項目</Typography.Text>
    </Space>
  );
}

/** 需要處理的原因：卡住、逾期、送審太久。 */
function Reason({ i }: { i: OverviewItem }) {
  return (
    <Space direction="vertical" size={2}>
      {i.blocked && <span>卡住：{i.blocked}</span>}
      {i.overdue && (
        <span style={{ color: RED }}>
          完成日 {i.due_date}，逾期 {i.overdue_days} 天
        </span>
      )}
      {i.stuck_review && (
        <span>
          {i.stuck_review.id ? <Link href={`/reviews/${i.stuck_review.id}`}>{i.stuck_review.number}</Link> : "審核單"} 送審 {i.stuck_review.days}{" "}
          個工作天還沒簽完
        </span>
      )}
    </Space>
  );
}

function Items({ rows, onOpen, empty }: { rows: OverviewItem[]; onOpen: (id: number) => void; empty: string }) {
  return (
    <Table<OverviewItem>
      rowKey={(i) => `${i.kind}-${i.id}`}
      size="small"
      dataSource={rows}
      pagination={{ pageSize: 10, hideOnSinglePage: true, size: "small" }}
      locale={{ emptyText: empty }}
      scroll={{ x: 480 }}
      columns={[
        { title: "工作", render: (_, i) => <ItemTitle i={i} onOpen={onOpen} /> },
        { title: "專案", width: 100, render: (_, i) => i.project?.code ?? "—" },
        { title: "負責人", width: 80, render: (_, i) => i.owner?.display_name ?? "—" },
        { title: "日期", width: 150, render: (_, i) => <TaskDue t={i} /> },
      ]}
    />
  );
}

export default function WorkOverviewPage() {
  const [data, setData] = useState<WorkOverview | null>(null);
  const [error, setError] = useState("");
  const wide = Grid.useBreakpoint().md;
  const [openId, setOpenId] = useState<number | null>(null);

  const load = useCallback(() => {
    api<WorkOverview>("/api/reports/work-overview")
      .then(setData)
      .catch((e) => setError((e as Error).message));
  }, []);
  useEffect(load, [load]);

  if (error) return <Alert type="info" showIcon message={error} />;
  if (!data) return <Spin />;
  const c = data.counts;
  const thisWeek = data.weeks[0];

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }} data-testid="work-overview">
      <Typography.Title level={4} style={{ margin: 0 }}>
        主管總覽{" "}
        <Typography.Text type="secondary" style={{ fontSize: 14, fontWeight: 400 }}>
          {data.today}
          {!data.all_projects && "・只顯示你負責的專案"}
        </Typography.Text>
      </Typography.Title>
      <Row gutter={[12, 12]}>
        {[
          { k: "overdue", title: "逾期", v: c.overdue, bad: true },
          { k: "blocked", title: "回報卡住", v: c.blocked, bad: true },
          { k: "stuck", title: "送審超過 3 個工作天", v: c.stuck_review, bad: true },
          { k: "open", title: "未完成", v: c.open, bad: false },
        ].map((s) => (
          <Col key={s.k} xs={12} md={6}>
            <Card size="small" data-testid={`ov-${s.k}`}>
              <Statistic title={s.title} value={s.v} valueStyle={s.bad && s.v ? { color: RED } : undefined} />
            </Card>
          </Col>
        ))}
      </Row>

      <Card size="small" title={`需要處理（${data.attention.length}）`} data-testid="ov-attention">
        <Table<OverviewItem>
          rowKey={(i) => `${i.kind}-${i.id}`}
          size="small"
          dataSource={data.attention}
          pagination={{ pageSize: 10, hideOnSinglePage: true, size: "small" }}
          locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="沒有逾期或卡住的工作" /> }}
          scroll={wide ? { x: 860 } : undefined}
          columns={
            wide
              ? [
            { title: "工作", width: 240, render: (_, i) => <ItemTitle i={i} onOpen={setOpenId} /> },
            { title: "專案", width: 110, render: (_, i) => i.project?.code ?? "—" },
            { title: "負責人", width: 90, render: (_, i) => i.owner?.display_name ?? "未指定" },
            { title: "狀態", width: 160, render: (_, i) => <TaskTags t={i} /> },
            {
              title: "原因",
              render: (_, i) => <Reason i={i} />,
            },
                ]
              : [
                  {
                    title: "工作與原因",
                    render: (_, i) => (
                      <Space direction="vertical" size={2}>
                        <ItemTitle i={i} onOpen={setOpenId} />
                        <Typography.Text type="secondary">{[i.project?.code, i.owner?.display_name ?? "未指定"].filter(Boolean).join("・")}</Typography.Text>
                        <Reason i={i} />
                      </Space>
                    ),
                  },
                ]
          }
        />
      </Card>

      {data.sales && (data.sales.waiting > 0 || data.sales.orders_total > 0) && (
        <Card size="small" title="業務需求與訂單" data-testid="ov-sales" extra={<Link href="/orders?tab=risk">查看訂單</Link>}>
          {data.sales.waiting > 0 && (
            <Typography.Paragraph>
              <Link href="/sales-requests?tab=waiting">{data.sales.waiting} 張需求單待派工</Link>
              {data.sales.waiting_overdue > 0 && <span style={{ color: RED }}>，其中 {data.sales.waiting_overdue} 張已超過業務希望的日期</span>}
            </Typography.Paragraph>
          )}
          {data.sales.orders.map((o) => (
            <div key={o.id} style={{ padding: "4px 0" }}>
              <Space wrap size={6}>
                <Tag color={o.risk === "late" ? "red" : "orange"} style={{ marginRight: 0 }}>
                  {o.risk_label}
                </Tag>
                <Link href={`/orders?id=${o.id}`}>{o.number}</Link>
                <span>
                  {o.customer}　{o.models}
                </span>
                <Typography.Text type="secondary">
                  交期 {o.due_on}・{o.reasons.join("；")}
                </Typography.Text>
              </Space>
            </div>
          ))}
          {data.sales.orders_total > data.sales.orders.length && <Link href="/orders?tab=risk">共 {data.sales.orders_total} 張有狀況</Link>}
        </Card>
      )}

      <Card
        size="small"
        title="各專案進度"
        data-testid="ov-projects"
        extra={
          data.paused.length > 0 && (
            <Tooltip title={data.paused.map((p) => `${p.code} ${p.name}`).join("、")}>
              <Link href="/projects?status=paused">{data.paused.length} 個專案暫停中，未列入</Link>
            </Tooltip>
          )
        }
      >
        <Table
          rowKey="id"
          size="small"
          dataSource={data.projects}
          pagination={{ pageSize: 15, hideOnSinglePage: true, size: "small" }}
          locale={{ emptyText: "還沒有排工作或交付項目的專案" }}
          scroll={{ x: 900 }}
          columns={[
            { title: "專案", width: 240, render: (_, p) => <Link href={`/projects/${p.id}?tab=tasks`}>{`${p.code} ${p.name}`}</Link> },
            { title: "負責人", width: 90, render: (_, p) => p.owner?.display_name ?? "未指定" },
            {
              title: "進度",
              width: 200,
              render: (_, p) => (
                <Tooltip title={`完成 ${p.done}/${p.total} 項；依預估工時加權，沒填工時的以 ${data.default_hours} 小時計`}>
                  <Progress size="small" percent={Math.round((p.progress ?? 0) * 100)} />
                </Tooltip>
              ),
            },
            { title: "目前階段", width: 110, render: (_, p) => (p.done === p.total ? "全部完成" : p.stage || "未分階段") },
            {
              title: "預計完成日",
              width: 150,
              render: (_, p) => (
                <>
                  {p.expected_end ?? "—"}
                  {p.undated > 0 && (
                    <div>
                      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                        {p.undated} 項還沒排日期
                      </Typography.Text>
                    </div>
                  )}
                </>
              ),
            },
            {
              title: "狀況",
              render: (_, p) => (
                <Space wrap size={4}>
                  {p.overdue > 0 ? <Tag color="red">落後：{p.overdue} 項逾期，最久 {p.behind_days} 天</Tag> : p.done < p.total && <Tag color="green">沒有逾期</Tag>}
                  {p.blocked > 0 && <Tag color="volcano">卡住 {p.blocked}</Tag>}
                </Space>
              ),
            },
          ]}
        />
      </Card>

      <Card size="small" title="每人工作量（小時）" data-testid="ov-people">
        <Table
          rowKey={(p) => p.owner.id}
          size="small"
          dataSource={data.people}
          pagination={{ pageSize: 20, hideOnSinglePage: true, size: "small" }}
          locale={{ emptyText: "沒有未完成的工作" }}
          scroll={{ x: 880 }}
          columns={[
            { title: "負責人", width: 110, render: (_, p) => p.owner.display_name },
            {
              title: "手上",
              width: 150,
              render: (_, p) => (
                <>
                  {p.open} 件{p.overdue > 0 && <span style={{ color: RED }}>，逾期 {p.overdue}</span>}
                </>
              ),
            },
            ...data.weeks.map((w, k) => ({
              title: w === thisWeek ? "本週" : `${dayjs(w).format("M/D")} 週`,
              width: 104,
              render: (_: unknown, p: WorkOverview["people"][number]) => {
                const h = p.weeks[k];
                const cap = p.capacity[k];
                const over = h > cap.hours;
                return (
                  <div>
                    <Progress
                      percent={cap.hours ? Math.min(100, (h / cap.hours) * 100) : h ? 100 : 0}
                      showInfo={false}
                      size={[80, 6]}
                      strokeColor={over ? RED : undefined}
                      style={{ marginBottom: 0, lineHeight: 1 }}
                    />
                    <span style={{ fontSize: 12, color: over ? RED : undefined, fontWeight: over ? 600 : undefined }}>
                      {h}／{cap.hours}
                      {over ? " 過滿" : cap.hours > 0 && h < cap.hours * data.free_ratio ? " 有空" : ""}
                    </span>
                    {cap.on_leave && (
                      <div style={{ fontSize: 12, color: "#8c8c8c" }}>{cap.leave === null ? "有請假" : `請假 ${cap.leave}`}</div>
                    )}
                    {!!cap.overtime && <div style={{ fontSize: 12, color: "#8c8c8c" }}>加班 {cap.overtime}</div>}
                  </div>
                );
              },
            })),
            {
              title: "備註",
              render: (_, p) => (
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  {[p.unscheduled ? `${p.unscheduled} 件沒排日期` : "", p.no_hours ? `${p.no_hours} 件沒填工時` : ""].filter(Boolean).join("、")}
                </Typography.Text>
              ),
            },
          ]}
        />
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          每格是「排定／可用」時數。可用時數＝工作天 × 8 小時，扣掉請假、加上已核准的加班。預估工時平均分到開始日至完成日的工作天，沒填工時的以{" "}
          {data.default_hours} 小時計。只算負責人，不含協作者；逾期的時數算在原本那幾週，請看「逾期」件數。
          {data.calendar_missing.length > 0 && `${data.calendar_missing.join("、")} 年還沒匯入國定假日，只扣週末。`}
        </Typography.Text>
      </Card>

      <Row gutter={[16, 16]}>
        <Col xs={24} xl={12}>
          <Card size="small" title={`本週完成（${data.done_this_week.length}）`} data-testid="ov-done">
            <Items rows={data.done_this_week} onOpen={setOpenId} empty="本週還沒有完成的項目" />
          </Card>
        </Col>
        <Col xs={24} xl={12}>
          <Card size="small" title={`下週到期（${data.due_next_week.length}）`} data-testid="ov-next">
            <Items rows={data.due_next_week} onOpen={setOpenId} empty="下週沒有到期的項目" />
          </Card>
        </Col>
      </Row>
      <TaskDrawer taskId={openId} onClose={() => setOpenId(null)} onChanged={load} />
    </Space>
  );
}
