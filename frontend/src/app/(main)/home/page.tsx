"use client";

import { CheckCircleOutlined, ExclamationCircleOutlined } from "@ant-design/icons";
import { Alert, Button, Card, Col, Empty, List, Row, Space, Spin, Statistic, Tag, Typography } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type Dashboard, DELIVERABLE_STATUS, DOC_STATES, DOC_TYPES, REPLY_CODES, TRANSMITTAL_PURPOSE, ECR_STATUS, FIELD_REPORT_STATUS, PRIORITIES, REVIEW_KINDS, SUBMITTAL_STATUS } from "@/lib/api";
import { can, useCurrentUser } from "@/lib/session";
import { TaskDue, TaskTags } from "@/components/TaskTags";
import { useAiStatus } from "@/lib/ai";
import PeriodicReviewTag from "@/components/PeriodicReviewTag";

const OLD_CHECKOUT_DAYS = 14;

// P102：首頁數字分三區。沒列在這兩組的都是「待我處理」；有逾期的項目會移到「逾期與異常」
const URGENT = new Set(["inquiry_overdue", "orders_wrong", "orders_at_risk", "spc_alarms", "machine_params_deviation"]);
const DOING = new Set(["checkouts", "ecrs", "ecns", "tasks", "deliverables", "transmittals", "paper_loans", "assembly_open", "gauges_borrowed", "training_left", "quality_mine"]);
const ZONES = [
  { key: "urgent", title: "逾期與異常", color: "#cf1322" },
  { key: "todo", title: "待我處理", color: "var(--cp-orange)" },
  { key: "doing", title: "進行中", color: "#adb5bd" },
];

function fmtDate(s: string) {
  return new Date(s).toLocaleDateString("zh-TW");
}

function ListCard({
  title,
  more,
  count,
  children,
}: {
  title: string;
  more?: string;
  count?: number;
  children: React.ReactNode;
}) {
  return (
    <Card
      size="small"
      title={
        <Space>
          {title}
          {count ? <Tag>{count}</Tag> : null}
        </Space>
      }
      extra={more && <Link href={more}>查看全部</Link>}
      style={{ height: "100%" }}
    >
      {children}
    </Card>
  );
}

export default function HomePage() {
  const user = useCurrentUser();
  const ai = useAiStatus();
  const [data, setData] = useState<Dashboard | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<Dashboard>("/api/dashboard/me")
      .then(setData)
      .catch((e) => setError(String(e?.message ?? e)));
  }, []);

  if (error) return <Alert type="error" message={`首頁載入失敗：${error}`} />;
  if (!data) return <Spin />;
  const c = data.counts;

  const stats = [
    ...(c.overtime_to_approve ? [{ key: "overtime", title: "待我核准的加班", value: c.overtime_to_approve, href: "/overtime?status=pending" }] : []),
    ...(c.weekly_to_finalize ? [{ key: "weekly", title: "待定稿的部門週報", value: c.weekly_to_finalize, href: "/weekly-reports" }] : []),
    { key: "pending", title: "待我簽核", value: c.pending, href: "/reviews?tab=inbox" },
    { key: "returned", title: "退回給我修改", value: c.returned, href: "/reviews?tab=inbox" },
    { key: "checkouts", title: "我簽出的文件", value: c.checkouts, href: "/documents?mine=1" },
    { key: "ecrs", title: "我的未結 ECR", value: c.ecrs, href: "/changes?tab=ecr" },
    { key: "ecns", title: "我的未結 ECN", value: c.ecns, href: "/changes?tab=ecn" },
    { key: "tasks", title: "我的工作", value: c.tasks, href: "/tasks" },
    { key: "deliverables", title: "我負責的交付", value: c.deliverables, href: "/projects" },
    { key: "transmittals", title: "待回覆的發圖", value: c.transmittals, href: "/transmittals?flag=pending" },
    ...(c.submittals
      ? [{ key: "submittals", title: "待我審查的廠商送審", value: c.submittals, href: "/submittals?mine=1" }]
      : []),
    ...(c.paper_recall
      ? [{ key: "paper_recall", title: "待回收的舊版紙本", value: c.paper_recall, href: "/paper-copies?tab=recall" }]
      : []),
    ...(c.paper_loans ? [{ key: "paper_loans", title: "借閱中的紙本正本", value: c.paper_loans, href: "/paper-copies?tab=master" }] : []),
    ...(c.periodic_review
      ? [{ key: "periodic_review", title: "待複審的規範型錄", value: c.periodic_review, href: "/periodic-review?mine=1" }]
      : []),
    ...(c.field_reports
      ? [{ key: "field_reports", title: "待處理的現場回報", value: c.field_reports, href: "/field-reports?mine=1" }]
      : []),
    ...(c.dr_actions
      ? [{ key: "dr_actions", title: "我的設計審查待辦", value: c.dr_actions, href: "/design-reviews?tab=actions" }]
      : []),
    ...(c.training_left ? [{ key: "training_left", title: "我的訓練未完成項目", value: c.training_left, href: "/training" }] : []),
    ...(c.training_confirm || c.training_sign
      ? [{ key: "training_mentor", title: "待我確認的新人任務與階段", value: (c.training_confirm ?? 0) + (c.training_sign ?? 0), href: "/training?tab=mentees" }]
      : []),
    ...(c.requests_to_dispatch ? [{ key: "requests_to_dispatch", title: "待派工的需求單", value: c.requests_to_dispatch, href: "/sales-requests?tab=waiting" }] : []),
    ...(c.requests_need_info ? [{ key: "requests_need_info", title: "請我補充的需求單", value: c.requests_need_info, href: "/sales-requests?tab=todo" }] : []),
    ...(c.requests_to_confirm ? [{ key: "requests_to_confirm", title: "待我確認的需求單", value: c.requests_to_confirm, href: "/sales-requests?tab=todo" }] : []),
    ...(c.orders_wrong ? [{ key: "orders_wrong", title: "業務回報要修改的訂單", value: c.orders_wrong, href: "/orders?tab=check" }] : []),
    ...(c.orders_to_check ? [{ key: "orders_to_check", title: "待我核對的藍單", value: c.orders_to_check, href: "/orders?tab=check" }] : []),
    ...(c.orders_at_risk ? [{ key: "orders_at_risk", title: "交期有狀況的訂單", value: c.orders_at_risk, href: "/orders?tab=risk" }] : []),
    ...(c.inquiry_eval ? [{ key: "inquiry_eval", title: "待我評估的客戶詢價", value: c.inquiry_eval, href: "/inquiries?tab=todo" }] : []),
    ...(c.inquiry_overdue ? [{ key: "inquiry_overdue", title: "詢價回覆逾期", value: c.inquiry_overdue, href: "/inquiries?tab=todo" }] : []),
    ...(c.go_live ? [{ key: "go_live", title: "上線驗收待測", value: c.go_live, href: "/go-live?mine=1" }] : []),
    ...(c.feedback ? [{ key: "feedback", title: "意見回報待處理", value: c.feedback, href: "/feedback?todo=1" }] : []),
    ...(c.feedback_replies
      ? [{ key: "feedback_replies", title: "我的回報有新回覆", value: c.feedback_replies, href: "/feedback?scope=mine" }]
      : []),
    ...(c.assembly_open
      ? [{ key: "assembly_open", title: "我進行中的組裝紀錄", value: c.assembly_open, href: "/assembly?tab=records" }]
      : []),
    ...(c.ship_packages_pending
      ? [{ key: "ship_packages_pending", title: "待核准的出貨文件包", value: c.ship_packages_pending, href: "/ship-packages?f=draft" }]
      : []),
    ...(c.service_assigned
      ? [{ key: "service_assigned", title: "指派給我的服務工單", value: c.service_assigned, href: "/service" }]
      : []),
    ...(c.warranty_expiring
      ? [{ key: "warranty_expiring", title: "即將到期的保固", value: c.warranty_expiring, href: "/service?tab=warranty" }]
      : []),
    ...(c.quality_mine ? [{ key: "quality_mine", title: "我負責的品質異常", value: c.quality_mine, href: "/quality?mine=1" }] : []),
    ...(c.quality_actions ? [{ key: "quality_actions", title: "品質異常行動項目", value: c.quality_actions, href: "/quality?status=open" }] : []),
    ...(c.quality_to_approve
      ? [{ key: "quality_to_approve", title: "品質異常待核准結案", value: c.quality_to_approve, href: "/quality?status=pending_approval" }]
      : []),
    ...(c.quality_vendor_replied
      ? [{ key: "quality_vendor_replied", title: "廠商已回覆 8D 待審", value: c.quality_vendor_replied, href: "/quality?mine=1" }]
      : []),
    ...(c.gauges_due ? [{ key: "gauges_due", title: "即將到期的量具與治具", value: c.gauges_due, href: "/gauges?due=attention" }] : []),
    ...(c.gauges_borrowed ? [{ key: "gauges_borrowed", title: "我借用中的量具", value: c.gauges_borrowed, href: "/gauges?tab=borrowed" }] : []),
    ...(c.spc_alarms ? [{ key: "spc_alarms", title: "未處理的 SPC 異常", value: c.spc_alarms, href: "/spc?tab=alarms" }] : []),
    ...(c.control_plans_review
      ? [{ key: "control_plans_review", title: "需重新確認的管制計畫", value: c.control_plans_review, href: "/control-plans?needs_review=1" }]
      : []),
    ...(c.machine_params_deviation
      ? [
          {
            key: "machine_params_deviation",
            title: "參數偏離範本的機台",
            value: c.machine_params_deviation,
            href:
              data.machine_params_deviation?.length === 1
                ? `/machines/${data.machine_params_deviation[0].machine_id}?params=${data.machine_params_deviation[0].version}`
                : "/machines",
          },
        ]
      : []),
    ...(c.fixtures_review ? [{ key: "fixtures_review", title: "圖面改版待確認的治具", value: c.fixtures_review, href: "/gauges?kind=tooling&due=invalid" }] : []),
    ...(c.maintenance_due
      ? [{ key: "maintenance_due", title: "例行維護到期", value: c.maintenance_due, href: "/maintenance?todo=1" }]
      : []),
    ...(c.signoff_pending ? [{ key: "signoff_pending", title: "上線簽核待簽", value: c.signoff_pending, href: "/rollout?tab=signoff" }] : []),
    ...(c.import_plans_due
      ? [{ key: "import_plans_due", title: "舊圖匯入計畫到期", value: c.import_plans_due, href: "/rollout?tab=plans" }]
      : []),
    ...(c.gates_to_sign ? [{ key: "gates_to_sign", title: "待我簽核的設計閘門", value: c.gates_to_sign, href: "/gates" }] : []),
    ...(c.gate_conditions ? [{ key: "gate_conditions", title: "我的閘門附帶條件", value: c.gate_conditions, href: "/gates" }] : []),
    ...(c.numbers_expiring
      ? [{ key: "numbers", title: "預約圖號即將到期", value: c.numbers_expiring, href: "/numbers?tab=list&mine=1" }]
      : []),
  ];

  // 分區：有逾期的放最上面；數值為 0 的不顯示
  const overdue: Record<string, number | undefined> = {
    tasks: c.tasks_overdue,
    deliverables: c.deliverables_overdue,
    dr_actions: c.dr_actions_overdue,
    gate_conditions: c.gate_conditions_overdue,
    transmittals: c.transmittals_overdue,
  };
  const zoneOf = (key: string) => (overdue[key] || URGENT.has(key) ? "urgent" : DOING.has(key) ? "doing" : "todo");
  const shown = stats.filter((s) => s.value > 0);
  const zones = ZONES.map((z) => ({ ...z, items: shown.filter((s) => zoneOf(s.key) === z.key) })).filter((z) => z.items.length);

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Typography.Title level={4} style={{ margin: 0 }}>
        {user.display_name}，你好
      </Typography.Title>

      {user.role === "admin" && ai?.needs_review && (
        <Alert
          type="warning"
          showIcon
          message="請確認哪些資料可以送到公司外面的 AI；確認之前只開放規範與型錄，圖面擷取、變更分析等功能會停用"
          action={<Link href="/ai-settings">前往 AI 設定</Link>}
        />
      )}
      {data.delegations.map((d, i) => (
        <Alert
          key={i}
          type="info"
          showIcon
          message={
            d.role === "delegate"
              ? `你是 ${d.user} 的代理人（${d.starts_on} ～ ${d.ends_on}），代簽的單會標示「代 ${d.user}」。`
              : `你設定了 ${d.delegate} 代理簽核（${d.starts_on} ～ ${d.ends_on}）。`
          }
        />
      ))}

      {data.users_need_job > 0 && (
        <Alert
          type="warning"
          showIcon
          data-testid="home-need-job"
          message={`還有 ${data.users_need_job} 位使用者待設定職務，設定前只能使用我的帳號`}
          action={
            <Link href="/users">
              <Button size="small">前往設定</Button>
            </Link>
          }
        />
      )}

      {zones.map((z) => (
        <section key={z.key} aria-label={z.title} data-testid={`zone-${z.key}`}>
          <Typography.Title level={5} style={{ margin: "0 0 8px" }}>
            {z.title}
          </Typography.Title>
          <div style={{ display: "grid", gap: 12, gridTemplateColumns: "repeat(auto-fill, minmax(168px, 1fr))" }}>
            {z.items.map((s) => (
              <Link key={s.key} href={s.href} data-testid={`stat-${s.key}`}>
                <Card size="small" hoverable style={{ height: "100%", borderInlineStart: `4px solid ${z.color}` }}>
                  <Statistic
                    title={s.title}
                    value={s.value}
                    suffix={
                      overdue[s.key] ? (
                        <Typography.Text type="danger" style={{ fontSize: 14 }}>
                          <ExclamationCircleOutlined /> 逾期 {overdue[s.key]}
                        </Typography.Text>
                      ) : undefined
                    }
                  />
                </Card>
              </Link>
            ))}
          </div>
        </section>
      ))}
      {!zones.length && (
        <Card size="small" data-testid="home-clear">
          <Space>
            <CheckCircleOutlined style={{ color: "#389e0d", fontSize: 20 }} />
            目前沒有待辦
          </Space>
        </Card>
      )}
      {c.unread > 0 && <Typography.Text type="secondary">有 {c.unread} 則未讀通知，請點右上角的鈴鐺查看。</Typography.Text>}

      <Row gutter={[16, 16]}>
        {can(user, "release") && (
          <Col xs={24} lg={12}>
            <ListCard title="待我簽核" count={c.pending} more="/reviews?tab=inbox">
              <List
                size="small"
                dataSource={data.pending}
                locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="目前沒有待簽核的單" /> }}
                renderItem={(r) => (
                  <List.Item>
                    <List.Item.Meta
                      title={
                        <Space wrap>
                          <Link href={`/reviews/${r.id}`}>{r.number}</Link>
                          <span>{r.title}</span>
                          {r.acting_for.map((n) => (
                            <Tag key={n} color="purple">
                              代 {n}
                            </Tag>
                          ))}
                        </Space>
                      }
                      description={`${REVIEW_KINDS[r.kind]}・${r.step ?? ""}・${r.submitted_by} 送審於 ${fmtDate(r.created_at)}`}
                    />
                  </List.Item>
                )}
              />
            </ListCard>
          </Col>
        )}
        {can(user, "release") && (
          <Col xs={24} lg={12}>
            <ListCard title="退回給我修改" count={c.returned} more="/reviews?tab=inbox">
              <List
                size="small"
                dataSource={data.returned}
                locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="沒有被退回的單" /> }}
                renderItem={(r) => (
                  <List.Item>
                    <List.Item.Meta
                      title={
                        <Space wrap>
                          <Link href={`/reviews/${r.id}`}>{r.number}</Link>
                          <span>{r.title}</span>
                        </Space>
                      }
                      description={`退回關卡：${r.step ?? "—"}`}
                    />
                  </List.Item>
                )}
              />
            </ListCard>
          </Col>
        )}
        {can(user, "documents") && (
          <Col xs={24} lg={12}>
            <ListCard title="我簽出的文件" count={c.checkouts} more="/documents?mine=1">
              <List
                size="small"
                dataSource={data.checkouts}
                locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="沒有簽出中的文件" /> }}
                renderItem={(d) => (
                  <List.Item
                    extra={
                      d.days >= OLD_CHECKOUT_DAYS ? (
                        <Tag color="orange">已簽出 {d.days} 天</Tag>
                      ) : (
                        <Typography.Text type="secondary">{d.days} 天</Typography.Text>
                      )
                    }
                  >
                    <Space wrap>
                      <Link href={`/documents/${d.id}`}>{d.number}</Link>
                      <span>{d.title}</span>
                    </Space>
                  </List.Item>
                )}
              />
            </ListCard>
          </Col>
        )}
        {can(user, "change") && (
          <Col xs={24} lg={12}>
            <ListCard title="我的未結變更" count={c.ecrs + c.ecns} more="/changes">
              <List
                size="small"
                dataSource={[
                  ...data.ecrs.map((e) => ({ ...e, kind: "ecr" as const })),
                  ...data.ecns.map((e) => ({ ...e, kind: "ecn" as const })),
                ]}
                locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="沒有未結的 ECR/ECN" /> }}
                renderItem={(e) => (
                  <List.Item
                    extra={
                      e.kind === "ecr" ? (
                        <Space>
                          <Tag color={PRIORITIES[e.priority]?.color}>{PRIORITIES[e.priority]?.label ?? e.priority}</Tag>
                          <Tag color={ECR_STATUS[e.status].color}>{ECR_STATUS[e.status].label}</Tag>
                        </Space>
                      ) : (
                        <Tag color="blue">ECN 進行中</Tag>
                      )
                    }
                  >
                    <Space wrap>
                      <Link href={`/changes/${e.kind}/${e.id}`}>{e.number}</Link>
                      <span>{e.title}</span>
                    </Space>
                  </List.Item>
                )}
              />
            </ListCard>
          </Col>
        )}
        {can(user, "projects") && (
          <Col xs={24}>
            <ListCard title="我的工作" count={c.tasks} more="/tasks">
              <List
                size="small"
                data-testid="my-tasks"
                dataSource={data.tasks}
                locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="沒有未完成的工作" /> }}
                renderItem={(t) => (
                  <List.Item extra={<TaskDue t={t} />}>
                    <Space wrap>
                      <Link href={`/tasks?task=${t.id}`}>{t.title}</Link>
                      {t.project && <Typography.Text type="secondary">{t.project.code}</Typography.Text>}
                      <TaskTags t={t} />
                    </Space>
                  </List.Item>
                )}
              />
            </ListCard>
          </Col>
        )}
        {can(user, "projects") && (
          <Col xs={24}>
            <ListCard title="我負責的交付項目" count={c.deliverables}>
              <List
                size="small"
                data-testid="my-deliverables"
                dataSource={data.deliverables}
                locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="沒有逾期或 14 天內到期的交付項目" /> }}
                renderItem={(d) => (
                  <List.Item
                    extra={
                      d.overdue ? (
                        <Tag color="red" icon={<ExclamationCircleOutlined />}>
                          逾期 {d.overdue_days} 天
                        </Tag>
                      ) : (
                        <Typography.Text type="secondary">
                          {d.due_date}
                          {d.days_left != null && `（${d.days_left === 0 ? "今天" : `${d.days_left} 天後`}）`}
                        </Typography.Text>
                      )
                    }
                  >
                    <Space wrap>
                      <Link href={`/projects/${d.project.id}?tab=deliverables`}>{d.project.code}</Link>
                      {d.doc_number && <span>{d.doc_number}</span>}
                      <span>{d.title}</span>
                      <Tag color={DELIVERABLE_STATUS[d.status].color}>{DELIVERABLE_STATUS[d.status].label}</Tag>
                    </Space>
                  </List.Item>
                )}
              />
            </ListCard>
          </Col>
        )}
        {!!c.submittals && (
          <Col xs={24}>
            <ListCard title="待我審查的廠商送審" count={c.submittals} more="/submittals?mine=1">
              <List
                size="small"
                data-testid="my-submittals"
                dataSource={data.submittals ?? []}
                renderItem={(s) => (
                  <List.Item
                    extra={
                      s.overdue === "review" ? (
                        <Tag color="red">審查逾期</Tag>
                      ) : s.overdue === "vendor" ? (
                        <Tag color="orange">廠商逾期未送</Tag>
                      ) : (
                        <Tag color={SUBMITTAL_STATUS[s.status].color}>{SUBMITTAL_STATUS[s.status].label}</Tag>
                      )
                    }
                  >
                    <Space wrap>
                      <Link href={`/submittals/${s.id}`}>{s.number}</Link>
                      <span>{s.title}</span>
                      <Typography.Text type="secondary">
                        {s.vendor_name}・第 {s.round_count} 次{s.review_due ? `・審查期限 ${s.review_due}` : ""}
                        {s.role === "co_reviewer" ? "・會簽" : ""}
                      </Typography.Text>
                    </Space>
                  </List.Item>
                )}
              />
            </ListCard>
          </Col>
        )}
        {!!(c.paper_recall || c.paper_loans) && (
          <Col xs={24}>
            <ListCard title="紙本圖：待回收與借閱" count={(c.paper_recall ?? 0) + (c.paper_loans ?? 0)} more="/paper-copies">
              <List
                size="small"
                data-testid="my-paper"
                dataSource={[...(data.paper_loans ?? []).map((p) => ({ ...p, row: "loan" as const })), ...(data.paper_recall ?? []).map((p) => ({ ...p, row: "recall" as const }))]}
                renderItem={(p) => (
                  <List.Item
                    extra={
                      p.row === "loan" ? (
                        <Tag color={p.loan?.overdue ? "red" : "cyan"}>{p.loan?.overdue ? "借閱逾期" : p.role === "borrower" ? "我借的" : "借出中"}</Tag>
                      ) : (
                        <Tag color={p.overdue === "recall" ? "red" : "orange"}>{p.overdue === "recall" ? "回收逾期" : "待回收"}</Tag>
                      )
                    }
                  >
                    <Space wrap>
                      <Link href={`/documents/${p.document.id}?tab=paper`}>{p.document.number}</Link>
                      <span>{p.document.title}</span>
                      <Typography.Text type="secondary">
                        {p.row === "loan"
                          ? `${p.loan?.borrower} 借・${p.loan?.due_on} 還`
                          : `${p.holder_name} ${p.copies} 份・期限 ${p.recall_due}${p.latest_revision ? `・最新 ${p.latest_revision} 版` : ""}`}
                      </Typography.Text>
                    </Space>
                  </List.Item>
                )}
              />
            </ListCard>
          </Col>
        )}
        {!!c.periodic_review && (
          <Col xs={24}>
            <ListCard title="待複審的規範與型錄" count={c.periodic_review} more="/periodic-review?mine=1">
              <List
                size="small"
                data-testid="my-periodic-review"
                dataSource={data.periodic_review ?? []}
                renderItem={(d) => (
                  <List.Item extra={<PeriodicReviewTag info={d.periodic_review} />}>
                    <Space wrap>
                      <Link href={`/documents/${d.id}`}>{d.doc_number || d.title}</Link>
                      <span>{d.title}</span>
                      <Tag>{DOC_TYPES[d.doc_type]}</Tag>
                      <Typography.Text type="secondary">到期日 {d.periodic_review.due}</Typography.Text>
                    </Space>
                  </List.Item>
                )}
              />
            </ListCard>
          </Col>
        )}
        {!!c.field_reports && (
          <Col xs={24}>
            <ListCard title="待處理的現場回報" count={c.field_reports} more="/field-reports?mine=1">
              <List
                size="small"
                data-testid="my-field-reports"
                dataSource={data.field_reports ?? []}
                renderItem={(r) => (
                  <List.Item extra={<Tag color={FIELD_REPORT_STATUS[r.status].color}>{FIELD_REPORT_STATUS[r.status].label}</Tag>}>
                    <Space wrap>
                      <Link href={`/field-reports/${r.id}`}>{r.number}</Link>
                      <span>
                        {r.version.full_number || r.document.doc_number} {r.document.title}（{r.version.revision} 版）
                      </span>
                      <Tag>{r.category_label}</Tag>
                      {r.old_version && <Tag color="orange">舊版</Tag>}
                      <Typography.Text type="secondary" ellipsis style={{ maxWidth: 320 }}>
                        {r.description}
                      </Typography.Text>
                    </Space>
                  </List.Item>
                )}
              />
            </ListCard>
          </Col>
        )}
        {c.transmittals > 0 && (
          <Col xs={24}>
            <ListCard title="我發出待回覆的發圖單" count={c.transmittals} more="/transmittals?flag=pending">
              <List
                size="small"
                data-testid="my-transmittals"
                dataSource={data.transmittals}
                renderItem={(t) => (
                  <List.Item
                    extra={
                      t.overdue ? (
                        <Tag color="red" icon={<ExclamationCircleOutlined />}>
                          回覆逾期（期望 {t.reply_due}）
                        </Tag>
                      ) : (
                        <Typography.Text type="secondary">{t.reply_due ? `期望回覆 ${t.reply_due}` : "未定回覆日"}</Typography.Text>
                      )
                    }
                  >
                    <Space wrap>
                      <Link href={`/transmittals/${t.id}`}>{t.number}</Link>
                      <span>{t.recipient_name}</span>
                      {t.subject && <Typography.Text type="secondary">{t.subject}</Typography.Text>}
                      <Tag>{TRANSMITTAL_PURPOSE[t.purpose]}</Tag>
                      {t.superseded && <Tag color="purple">已有新版</Tag>}
                    </Space>
                  </List.Item>
                )}
              />
            </ListCard>
          </Col>
        )}
        <Col xs={24}>
          <ListCard title="最近 7 天發行的版本" more="/documents">
            <List
              size="small"
              dataSource={data.released}
              locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="最近 7 天沒有新發行的版本" /> }}
              renderItem={(v) => (
                <List.Item extra={<Typography.Text type="secondary">{fmtDate(v.released_at)}</Typography.Text>}>
                  <Space wrap>
                    <Link href={`/documents/${v.id}`}>{v.number}</Link>
                    <Tag>{v.revision}</Tag>
                    <span>{v.title}</span>
                    {v.state !== "released" && <Tag color={DOC_STATES[v.state].color}>{DOC_STATES[v.state].label}</Tag>}
                  </Space>
                </List.Item>
              )}
            />
          </ListCard>
        </Col>
      </Row>
    </Space>
  );
}
