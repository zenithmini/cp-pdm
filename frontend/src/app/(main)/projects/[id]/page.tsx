"use client";

import {
  ArrowLeftOutlined,
  DeleteOutlined,
  DownloadOutlined,
  EditOutlined,
  ExclamationCircleOutlined,
  PlusOutlined,
  SendOutlined,
  UploadOutlined,
} from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  Col,
  Descriptions,
  Empty,
  Form,
  Input,
  Modal,
  Popconfirm,
  Progress,
  Row,
  Select,
  Space,
  Spin,
  Statistic,
  Switch,
  Table,
  Tabs,
  Tag,
  Tooltip,
  Typography,
} from "antd";
import AskAiButton from "@/components/ai/AskAiButton";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import DeliverableEditModal from "@/components/DeliverableEditModal";
import DeliverableImportModal from "@/components/DeliverableImportModal";
import DocumentList from "@/components/DocumentList";
import GanttChart from "@/components/GanttChart";
import ProjectTasks from "@/components/ProjectTasks";
import ProjectHours from "@/components/ProjectHours";
import { ProjectStatusButton, ProjectStatusTag } from "@/components/ProjectStatus";
import {
  api,
  DELIVERABLE_STATUS,
  DOC_STATES,
  DOC_TYPES,
  type Deliverable,
  type DeliverableList,
  type DeliverableStatus,
  type DocType,
  type Project,
  type User,
  type WorkflowTemplate,
} from "@/lib/api";
import { Can, can, canEdit, useCurrentUser } from "@/lib/session";
import ProjectGates from "@/components/ProjectGates";

type Filter = DeliverableStatus | "overdue" | "all";

function StatusTag({ d }: { d: Deliverable }) {
  return (
    <Space size={4} wrap>
      <Tag color={DELIVERABLE_STATUS[d.status].color}>{DELIVERABLE_STATUS[d.status].label}</Tag>
      {d.overdue && (
        <Tag color="red" icon={<ExclamationCircleOutlined />}>
          逾期 {d.overdue_days} 天
        </Tag>
      )}
      {d.late && <Tag color="volcano">逾期完成</Tag>}
    </Space>
  );
}

function Deliverables({ projectId, closed }: { projectId: number; closed: boolean }) {
  const user = useCurrentUser();
  const editable = canEdit(user) && !closed;
  const { message } = App.useApp();
  const [data, setData] = useState<DeliverableList | null>(null);
  const [users, setUsers] = useState<User[]>([]);
  const [filter, setFilter] = useState<Filter>("all");
  const [owner, setOwner] = useState<number | undefined>();
  const [milestone, setMilestone] = useState<string | undefined>();
  const [mineOnly, setMineOnly] = useState(false);
  const [editing, setEditing] = useState<Deliverable | "new" | null>(null);
  const [importing, setImporting] = useState(false);

  const load = useCallback(() => {
    api<DeliverableList>(`/api/projects/${projectId}/deliverables`)
      .then(setData)
      .catch((e) => message.error(e.message));
  }, [projectId, message]);
  useEffect(() => {
    load();
    api<User[]>("/api/users")
      .then((us) => setUsers(us.filter((u) => u.is_active)))
      .catch(() => {});
  }, [load]);

  const rows = useMemo(() => {
    let r = data?.items ?? [];
    if (filter === "overdue") r = r.filter((d) => d.overdue);
    else if (filter !== "all") r = r.filter((d) => d.status === filter);
    const o = mineOnly ? user.id : owner;
    if (o) r = r.filter((d) => d.owner?.id === o);
    if (milestone !== undefined) r = r.filter((d) => d.milestone === milestone);
    return r;
  }, [data, filter, owner, milestone, mineOnly, user.id]);

  async function remove(d: Deliverable) {
    try {
      await api(`/api/deliverables/${d.id}`, { method: "DELETE" });
      message.success("已刪除");
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  if (!data) return <Spin />;
  const s = data.summary;
  const milestones = [...new Set(data.items.map((d) => d.milestone))];
  const statCards: { key: Filter; title: string; value: number }[] = [
    { key: "all", title: "交付項目", value: s.total },
    { key: "done", title: "已完成", value: s.status.done },
    { key: "in_review", title: "審核中", value: s.status.in_review },
    { key: "in_work", title: "進行中", value: s.status.in_work },
    { key: "not_started", title: "未開始", value: s.status.not_started },
    { key: "overdue", title: "逾期", value: s.overdue },
  ];

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Row gutter={[12, 12]} align="middle">
        <Col xs={24} md={6}>
          <Typography.Text type="secondary">完成率（已完成 ÷ 需交付項目）</Typography.Text>
          <Progress percent={s.ratio == null ? 0 : Math.round(s.ratio * 100)} format={(p) => (s.ratio == null ? "—" : `${p}%`)} />
          {s.late > 0 && <Typography.Text type="secondary">其中逾期完成 {s.late} 項</Typography.Text>}
        </Col>
        {statCards.map((c) => (
          <Col key={c.key} xs={8} md={3}>
            <Card
              size="small"
              hoverable
              data-testid={`deliv-stat-${c.key}`}
              onClick={() => setFilter(c.key)}
              style={{ borderColor: filter === c.key ? "var(--cp-accent)" : undefined }}
            >
              <Statistic
                title={c.title}
                value={c.value}
                valueStyle={c.key === "overdue" && c.value > 0 ? { color: "#cf1322" } : undefined}
                prefix={c.key === "overdue" && c.value > 0 ? <ExclamationCircleOutlined /> : undefined}
              />
            </Card>
          </Col>
        ))}
      </Row>
      {s.overdue > 0 && filter !== "overdue" && (
        <Alert
          type="error"
          showIcon
          message={`有 ${s.overdue} 項交付已逾期`}
          action={
            <Button size="small" onClick={() => setFilter("overdue")}>
              只看逾期
            </Button>
          }
        />
      )}

      <Space wrap>
        <Select<Filter>
          style={{ width: 130 }}
          value={filter}
          onChange={setFilter}
          options={[
            { value: "all", label: "全部狀態" },
            { value: "overdue", label: "逾期" },
            ...(Object.keys(DELIVERABLE_STATUS) as DeliverableStatus[]).map((k) => ({ value: k, label: DELIVERABLE_STATUS[k].label })),
          ]}
        />
        <Select
          style={{ width: 150 }}
          placeholder="負責人"
          allowClear
          disabled={mineOnly}
          value={owner}
          onChange={setOwner}
          showSearch
          optionFilterProp="label"
          options={users.map((u) => ({ value: u.id, label: u.display_name }))}
        />
        {milestones.some((m) => m) && (
          <Select
            style={{ width: 150 }}
            placeholder="階段"
            allowClear
            value={milestone}
            onChange={setMilestone}
            options={milestones.map((m) => ({ value: m, label: m || "（未分階段）" }))}
          />
        )}
        <Space size={6}>
          <Switch size="small" checked={mineOnly} onChange={setMineOnly} />
          只看我的
        </Space>
        <span style={{ flex: 1 }} />
        {editable && (
          <>
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setEditing("new")}>
              新增項目
            </Button>
            <Button icon={<UploadOutlined />} onClick={() => setImporting(true)}>
              Excel 匯入
            </Button>
          </>
        )}
        <Button icon={<DownloadOutlined />} href={`/api/projects/${projectId}/deliverables/export.xlsx`}>
          匯出 Excel
        </Button>
        {editable && (
          <Button icon={<SendOutlined />} href={`/transmittals?new=1&project=${projectId}`}>
            建立發圖單
          </Button>
        )}
      </Space>

      <Table<Deliverable>
        rowKey="id"
        size="small"
        dataSource={rows}
        pagination={{ pageSize: 50, hideOnSinglePage: true }}
        locale={{
          emptyText: data.items.length ? "沒有符合條件的項目" : <Empty description="還沒有交付項目，可以逐項新增或從 Excel 匯入" />,
        }}
        rowClassName={(d) => (d.overdue ? "deliverable-overdue" : "")}
        scroll={{ x: 1550 }}
        columns={[
          { title: "階段", dataIndex: "milestone", width: 100, render: (m: string) => m || "—" },
          { title: "編號", dataIndex: "doc_number", width: 140, render: (n: string) => n || "—" },
          { title: "名稱", dataIndex: "title", width: 160 },
          { title: "類型", dataIndex: "doc_type", width: 90, render: (t: DocType | null) => (t ? DOC_TYPES[t] : "—") },
          { title: "所屬工作", width: 130, render: (_, d) => (d.task ? <Link href={`/tasks?task=${d.task.id}`}>{d.task.title}</Link> : "—") },
          { title: "負責人", width: 90, render: (_, d) => d.owner?.display_name ?? "—" },
          { title: "開始日", dataIndex: "start_date", width: 100, render: (v: string | null) => v ?? "—" },
          {
            title: "預定日",
            dataIndex: "due_date",
            width: 110,
            sorter: (a, b) => (a.due_date ?? "9999").localeCompare(b.due_date ?? "9999"),
            render: (v: string | null, d) =>
              v ? (
                <Tooltip title={d.days_left != null && d.days_left >= 0 ? `還有 ${d.days_left} 天` : undefined}>
                  {v}
                </Tooltip>
              ) : (
                "—"
              ),
          },
          { title: "狀態", width: 170, render: (_, d) => <StatusTag d={d} /> },
          {
            title: "連結文件",
            width: 200,
            render: (_, d) =>
              d.document ? (
                <Space size={4} direction="vertical">
                  <Space size={4}>
                    <Link href={`/documents/${d.document.id}`}>{d.document.number}</Link>
                    <Tag color={DOC_STATES[d.document.state].color}>{DOC_STATES[d.document.state].label}</Tag>
                  </Space>
                  {d.transmittal && (
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      已發 <Link href={`/transmittals/${d.transmittal.id}`}>{d.transmittal.number}</Link>（{d.transmittal.revision} 版
                      {d.transmittal.reply_code ? `，回覆 ${d.transmittal.reply_code}` : ""}）
                    </Typography.Text>
                  )}
                </Space>
              ) : (
                <Typography.Text type="secondary">尚未建立</Typography.Text>
              ),
          },
          { title: "完成日", dataIndex: "done_on", width: 100, render: (v: string | null) => v ?? "—" },
          { title: "備註", dataIndex: "note", width: 140, ellipsis: true },
          ...(editable
            ? [
                {
                  title: "",
                  width: 80,
                  fixed: "right" as const,
                  render: (_: unknown, d: Deliverable) => (
                    <Space size={0}>
                      <Button type="text" size="small" icon={<EditOutlined />} onClick={() => setEditing(d)} aria-label="編輯" />
                      <Popconfirm title={`刪除「${d.title}」？`} onConfirm={() => remove(d)}>
                        <Button type="text" size="small" danger icon={<DeleteOutlined />} aria-label="刪除" />
                      </Popconfirm>
                    </Space>
                  ),
                },
              ]
            : []),
        ]}
      />
      <style>{`.deliverable-overdue > td { background: #fff1f0 !important; }`}</style>

      <DeliverableEditModal
        projectId={projectId}
        editing={editing}
        users={users}
        milestones={milestones}
        onClose={() => setEditing(null)}
        onSaved={load}
      />
      <DeliverableImportModal projectId={projectId} open={importing} onClose={() => setImporting(false)} onDone={load} />
    </Space>
  );
}

function ScheduleTab({ projectId }: { projectId: number }) {
  const user = useCurrentUser();
  const [users, setUsers] = useState<User[]>([]);
  useEffect(() => {
    api<User[]>("/api/users")
      .then((us) => setUsers(us.filter((u) => u.is_active)))
      .catch(() => {});
  }, []);
  return <GanttChart projectId={projectId} editable={canEdit(user)} users={users} />;
}

function ProjectDetail() {
  const { id } = useParams<{ id: string }>();
  const projectId = Number(id);
  const search = useSearchParams();
  const router = useRouter();
  const user = useCurrentUser();
  const { message } = App.useApp();
  const [project, setProject] = useState<Project | null>(null);
  const [templates, setTemplates] = useState<WorkflowTemplate[]>([]);
  const [people, setPeople] = useState<{ id: number; display_name: string }[]>([]);
  const [editOpen, setEditOpen] = useState(false);
  const [form] = Form.useForm();
  const tab = search.get("tab") ?? "deliverables";

  const load = useCallback(() => {
    api<Project>(`/api/projects/${projectId}`)
      .then(setProject)
      .catch((e) => message.error(e.message));
  }, [projectId, message]);
  useEffect(() => {
    load();
    api<WorkflowTemplate[]>("/api/workflows").then(setTemplates).catch(() => {});
    api<{ id: number; display_name: string }[]>("/api/tasks/assignees").then(setPeople).catch(() => {});
  }, [load]);

  async function saveProject() {
    const v = await form.validateFields();
    if ("workflow_template_id" in v) v.workflow_template_id = v.workflow_template_id ?? null;
    v.owner_id = v.owner_id ?? null;
    try {
      await api(`/api/projects/${projectId}`, { method: "PUT", json: v });
      message.success("已儲存");
      setEditOpen(false);
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  if (!project) return <Spin />;
  const tplName =
    templates.find((t) => t.id === project.workflow_template_id)?.name ?? `預設（${templates.find((t) => t.is_default)?.name ?? "—"}）`;

  return (
    <Card
      title={
        <Space>
          <Link href="/projects">
            <ArrowLeftOutlined />
          </Link>
          {project.code} {project.name}
          {project.status !== "active" && <ProjectStatusTag status={project.status} />}
        </Space>
      }
      extra={<AskAiButton target={{ type: "project", id: project.id, title: `${project.code} ${project.name}` }} />}
    >
      {project.status !== "active" && (
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message={project.status === "paused" ? "專案暫停中：不提醒、不算逾期，也不列入主管總覽與工作量" : "專案已結案：不能再新增工作與交付項目"}
          data-testid="project-status-note"
        />
      )}
      <Tabs
        activeKey={tab}
        onChange={(k) => router.replace(`/projects/${projectId}?tab=${k}`)}
        items={[
          { key: "deliverables", label: "交付清單", children: <Deliverables projectId={projectId} closed={project.status === "closed"} /> },
          { key: "tasks", label: "工作", children: <ProjectTasks project={project} /> },
          { key: "schedule", label: "時程", children: <ScheduleTab projectId={projectId} /> },
          ...(can(user, "documents")
            ? [{ key: "documents", label: "專案文件", children: <Can module="documents"><DocumentList fixedProject={projectId} /></Can> }]
            : []),
          ...(can(user, "timesheet") ? [{ key: "hours", label: "工時", children: <ProjectHours projectId={projectId} /> }] : []),
          { key: "gates", label: "階段閘門", children: <ProjectGates projectId={projectId} initialStage={search.get("stage")} /> },
          {
            key: "info",
            label: "基本資料",
            children: (
              <Space direction="vertical" style={{ width: "100%" }}>
                <Descriptions bordered size="small" column={1}>
                  <Descriptions.Item label="專案代號">{project.code}</Descriptions.Item>
                  <Descriptions.Item label="名稱">{project.name}</Descriptions.Item>
                  <Descriptions.Item label="狀態">
                    <ProjectStatusTag status={project.status} />
                  </Descriptions.Item>
                  <Descriptions.Item label="專案負責人">{project.owner_name ?? "未指定"}</Descriptions.Item>
                  <Descriptions.Item label="說明">{project.description || "—"}</Descriptions.Item>
                  <Descriptions.Item label="審核流程">{tplName}</Descriptions.Item>
                </Descriptions>
                <Space>
                  {canEdit(user) && (
                    <Button
                      icon={<EditOutlined />}
                      onClick={() => {
                        form.setFieldsValue(project);
                        setEditOpen(true);
                      }}
                    >
                      編輯
                    </Button>
                  )}
                  {canEdit(user) && (can(user, "projects", "manage") || project.owner_id === user.id) && (
                    <ProjectStatusButton project={project} onChanged={setProject} />
                  )}
                </Space>
              </Space>
            ),
          },
        ]}
      />
      <Modal title="編輯專案" open={editOpen} onOk={saveProject} onCancel={() => setEditOpen(false)}>
        <Form form={form} layout="vertical">
          <Form.Item name="code" label="專案代號" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item name="name" label="名稱" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item name="description" label="說明">
            <Input.TextArea rows={3} />
          </Form.Item>
          <Form.Item name="owner_id" label="專案負責人" extra="可以派這個專案的工作，並看得到它的主管總覽">
            <Select
              allowClear
              showSearch
              optionFilterProp="label"
              placeholder="選擇負責人"
              disabled={!(can(user, "projects", "manage") || project.owner_id === user.id)}
              options={people.map((p) => ({ value: p.id, label: p.display_name }))}
            />
          </Form.Item>
          {user.role === "admin" && (
            <Form.Item name="workflow_template_id" label="審核流程" extra="留空使用預設範本">
              <Select allowClear placeholder="預設範本" options={templates.map((t) => ({ value: t.id, label: t.name }))} />
            </Form.Item>
          )}
        </Form>
      </Modal>
    </Card>
  );
}

export default function ProjectDetailPage() {
  return (
    <Suspense>
      <ProjectDetail />
    </Suspense>
  );
}
