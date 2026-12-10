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
  Checkbox,
  Col,
  DatePicker,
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
import dayjs, { type Dayjs } from "dayjs";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import DeliverableImportModal from "@/components/DeliverableImportModal";
import DocPicker from "@/components/DocPicker";
import DocumentList from "@/components/DocumentList";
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
import { canEdit, useCurrentUser } from "@/lib/session";

type Filter = DeliverableStatus | "overdue" | "all";

interface FormValues {
  title: string;
  doc_number?: string;
  doc_type?: DocType | null;
  milestone?: string;
  owner_id?: number | null;
  due_date?: Dayjs | null;
  document_ids?: number[];
  waived?: boolean;
  note?: string;
}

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

function Deliverables({ projectId }: { projectId: number }) {
  const user = useCurrentUser();
  const editable = canEdit(user);
  const { message } = App.useApp();
  const [data, setData] = useState<DeliverableList | null>(null);
  const [users, setUsers] = useState<User[]>([]);
  const [filter, setFilter] = useState<Filter>("all");
  const [owner, setOwner] = useState<number | undefined>();
  const [milestone, setMilestone] = useState<string | undefined>();
  const [mineOnly, setMineOnly] = useState(false);
  const [editing, setEditing] = useState<Deliverable | "new" | null>(null);
  const [importing, setImporting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [form] = Form.useForm<FormValues>();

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

  function openEdit(d: Deliverable | "new") {
    form.resetFields();
    if (d !== "new")
      form.setFieldsValue({
        title: d.title,
        doc_number: d.doc_number,
        doc_type: d.doc_type,
        milestone: d.milestone,
        owner_id: d.owner?.id ?? null,
        due_date: d.due_date ? dayjs(d.due_date) : null,
        document_ids: d.document ? [d.document.id] : [],
        waived: d.waived,
        note: d.note,
      });
    setEditing(d);
  }

  async function save() {
    const v = await form.validateFields();
    const body = {
      title: v.title,
      doc_number: v.doc_number ?? "",
      doc_type: v.doc_type ?? null,
      milestone: v.milestone ?? "",
      owner_id: v.owner_id ?? null,
      due_date: v.due_date ? v.due_date.format("YYYY-MM-DD") : null,
      document_id: v.document_ids?.[v.document_ids.length - 1] ?? null,
      waived: !!v.waived,
      note: v.note ?? "",
    };
    setSaving(true);
    try {
      if (editing === "new") await api(`/api/projects/${projectId}/deliverables`, { method: "POST", json: body });
      else if (editing) await api(`/api/deliverables/${editing.id}`, { method: "PUT", json: body });
      message.success("已儲存");
      setEditing(null);
      load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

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
              style={{ borderColor: filter === c.key ? "#1677ff" : undefined }}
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
            <Button type="primary" icon={<PlusOutlined />} onClick={() => openEdit("new")}>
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
        scroll={{ x: 1320 }}
        columns={[
          { title: "階段", dataIndex: "milestone", width: 100, render: (m: string) => m || "—" },
          { title: "編號", dataIndex: "doc_number", width: 140, render: (n: string) => n || "—" },
          { title: "名稱", dataIndex: "title", width: 160 },
          { title: "類型", dataIndex: "doc_type", width: 90, render: (t: DocType | null) => (t ? DOC_TYPES[t] : "—") },
          { title: "負責人", width: 90, render: (_, d) => d.owner?.display_name ?? "—" },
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
                      <Button type="text" size="small" icon={<EditOutlined />} onClick={() => openEdit(d)} aria-label="編輯" />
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

      <Modal
        title={editing === "new" ? "新增交付項目" : "編輯交付項目"}
        open={!!editing}
        onOk={save}
        confirmLoading={saving}
        onCancel={() => setEditing(null)}
        width={620}
        destroyOnClose
      >
        <Form form={form} layout="vertical" preserve={false}>
          <Row gutter={12}>
            <Col span={12}>
              <Form.Item name="doc_number" label="預定編號" extra="文件建立後依編號自動連結">
                <Input placeholder="例如 RSH320AB0000" />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="doc_type" label="類型" extra="不填時依編號找任何類型">
                <Select allowClear options={Object.entries(DOC_TYPES).map(([value, label]) => ({ value, label }))} />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item name="title" label="名稱" rules={[{ required: true, message: "請輸入名稱" }]}>
            <Input />
          </Form.Item>
          <Row gutter={12}>
            <Col span={8}>
              <Form.Item name="milestone" label="階段">
                <Select
                  showSearch
                  allowClear
                  options={milestones.filter(Boolean).map((m) => ({ value: m, label: m }))}
                  onSearch={(t) => form.setFieldValue("milestone", t)}
                  placeholder="例如 細部設計"
                />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="owner_id" label="負責人">
                <Select
                  allowClear
                  showSearch
                  optionFilterProp="label"
                  options={users.map((u) => ({ value: u.id, label: u.display_name }))}
                />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="due_date" label="預定日期">
                <DatePicker style={{ width: "100%" }} />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item name="document_ids" label="連結文件" extra="通常自動連結；編號不同時可以手動選">
            <DocPicker
              initial={
                editing && editing !== "new" && editing.document
                  ? [{ id: editing.document.id, doc_number: editing.document.number, title: editing.document.title } as never]
                  : []
              }
            />
          </Form.Item>
          <Form.Item name="note" label="備註">
            <Input.TextArea rows={2} />
          </Form.Item>
          <Form.Item name="waived" valuePropName="checked">
            <Checkbox>不需交付（不計入完成率與逾期）</Checkbox>
          </Form.Item>
        </Form>
      </Modal>
      <DeliverableImportModal projectId={projectId} open={importing} onClose={() => setImporting(false)} onDone={load} />
    </Space>
  );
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
  }, [load]);

  async function saveProject() {
    const v = await form.validateFields();
    if ("workflow_template_id" in v) v.workflow_template_id = v.workflow_template_id ?? null;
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
        </Space>
      }
    >
      <Tabs
        activeKey={tab}
        onChange={(k) => router.replace(`/projects/${projectId}?tab=${k}`)}
        items={[
          { key: "deliverables", label: "交付清單", children: <Deliverables projectId={projectId} /> },
          { key: "documents", label: "專案文件", children: <DocumentList fixedProject={projectId} /> },
          {
            key: "info",
            label: "基本資料",
            children: (
              <Space direction="vertical" style={{ width: "100%" }}>
                <Descriptions bordered size="small" column={1}>
                  <Descriptions.Item label="專案代號">{project.code}</Descriptions.Item>
                  <Descriptions.Item label="名稱">{project.name}</Descriptions.Item>
                  <Descriptions.Item label="說明">{project.description || "—"}</Descriptions.Item>
                  <Descriptions.Item label="審核流程">{tplName}</Descriptions.Item>
                </Descriptions>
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
