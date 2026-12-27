"use client";

import { EditOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Col, Form, Input, Modal, Progress, Row, Segmented, Select, Space, Table, Tag } from "antd";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import { ProjectStatusTag } from "@/components/ProjectStatus";
import { TemplateManagerModal } from "@/components/TaskTemplates";
import { api, type Category, type DeliverableStats, type Project, type WorkflowTemplate } from "@/lib/api";
import { can, canEdit, useCurrentUser } from "@/lib/session";

type StatusFilter = "open" | "paused" | "closed" | "all";
const SHOW: Record<StatusFilter, (p: Project) => boolean> = {
  open: (p) => p.status !== "closed",
  paused: (p) => p.status === "paused",
  closed: (p) => p.status === "closed",
  all: () => true,
};

function Projects() {
  const user = useCurrentUser();
  const { message } = App.useApp();
  const router = useRouter();
  const wanted = useSearchParams().get("status");
  const [show, setShow] = useState<StatusFilter>(wanted && wanted in SHOW ? (wanted as StatusFilter) : "open");
  const [stats, setStats] = useState<Record<string, DeliverableStats>>({});
  const [projects, setProjects] = useState<Project[]>([]);
  const [categories, setCategories] = useState<Category[]>([]);
  const [templates, setTemplates] = useState<WorkflowTemplate[]>([]);
  const [editing, setEditing] = useState<Project | "new" | null>(null);
  const [people, setPeople] = useState<{ id: number; display_name: string }[]>([]);
  const [tplOpen, setTplOpen] = useState(false);
  const [catOpen, setCatOpen] = useState(false);
  const [projectForm] = Form.useForm();
  const [catForm] = Form.useForm();

  const load = useCallback(async () => {
    setProjects(await api("/api/projects"));
    setCategories(await api("/api/categories"));
    setTemplates(await api("/api/workflows"));
    setPeople(await api("/api/tasks/assignees"));
    setStats(await api("/api/deliverables/stats"));
  }, []);
  useEffect(() => {
    load();
  }, [load]);

  async function saveProject() {
    const v = await projectForm.validateFields();
    if ("workflow_template_id" in v) v.workflow_template_id = v.workflow_template_id ?? null;
    v.owner_id = v.owner_id ?? null;
    try {
      if (editing === "new") await api("/api/projects", { method: "POST", json: v });
      else if (editing) await api(`/api/projects/${editing.id}`, { method: "PUT", json: v });
      message.success("已儲存");
      setEditing(null);
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function saveCategory() {
    const v = await catForm.validateFields();
    try {
      await api("/api/categories", { method: "POST", json: { name: v.name, parent_id: v.parent_id ?? null } });
      message.success("已新增分類");
      setCatOpen(false);
      catForm.resetFields();
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  const catName = (id: number | null) => categories.find((c) => c.id === id)?.name ?? "—";
  const editable = canEdit(user);

  return (
    <Row gutter={16}>
      <Col xs={24}>
        <Card
          title="專案"
          extra={
            editable && (
              <Space wrap>
                {can(user, "projects", "manage") && <Button onClick={() => setTplOpen(true)}>工作範本</Button>}
                <Button
                  icon={<PlusOutlined />}
                  onClick={() => {
                    projectForm.resetFields();
                    projectForm.setFieldsValue({ owner_id: user.id });
                    setEditing("new");
                  }}
                >
                  新增專案
                </Button>
              </Space>
            )
          }
        >
          <Segmented
            style={{ marginBottom: 12 }}
            value={show}
            onChange={(v) => setShow(v as StatusFilter)}
            options={(
              [
                ["open", "未結案"],
                ["paused", "暫停"],
                ["closed", "已結案"],
                ["all", "全部"],
              ] as [StatusFilter, string][]
            ).map(([value, label]) => ({ value, label: `${label} ${projects.filter(SHOW[value]).length}` }))}
            data-testid="project-filter"
          />
          <Table<Project>
            rowKey="id"
            dataSource={projects.filter(SHOW[show])}
            pagination={false}
            scroll={{ x: 960 }}
            onRow={(p) => ({ onClick: () => router.push(`/projects/${p.id}`), style: { cursor: "pointer" } })}
            columns={[
              { title: "代號", dataIndex: "code", width: 120 },
              { title: "名稱", dataIndex: "name", width: 180 },
              { title: "狀態", dataIndex: "status", width: 90, render: (v: Project["status"]) => <ProjectStatusTag status={v} /> },
              { title: "負責人", dataIndex: "owner_name", width: 100, render: (v: string | null) => v ?? "—" },
              { title: "說明", dataIndex: "description", ellipsis: true },
              {
                title: "審核流程",
                dataIndex: "workflow_template_id",
                width: 170,
                render: (id: number | null) =>
                  templates.find((t) => t.id === id)?.name ?? `預設（${templates.find((t) => t.is_default)?.name ?? "—"}）`,
              },
              {
                title: "交付完成",
                width: 130,
                render: (_, p) => {
                  const st = stats[String(p.id)];
                  return st && st.total ? (
                    <Progress size="small" percent={Math.round((st.ratio ?? 0) * 100)} format={() => `${st.done}/${st.total}`} />
                  ) : (
                    "—"
                  );
                },
              },
              {
                title: "逾期",
                width: 70,
                render: (_, p) => {
                  const n = stats[String(p.id)]?.overdue ?? 0;
                  return n ? <Tag color="red">逾期 {n}</Tag> : "—";
                },
              },
              ...(editable
                ? [
                    {
                      title: "",
                      width: 48,
                      render: (_: unknown, p: Project) => (
                        <Button
                          type="text"
                          size="small"
                          icon={<EditOutlined />}
                          aria-label="編輯"
                          onClick={(e) => {
                            e.stopPropagation();
                            projectForm.setFieldsValue(p);
                            setEditing(p);
                          }}
                        />
                      ),
                    },
                  ]
                : []),
            ]}
          />
        </Card>
      </Col>
      <Col xs={24} xl={12} style={{ marginTop: 16 }}>
        <Card title="分類" extra={editable && <Button icon={<PlusOutlined />} onClick={() => setCatOpen(true)}>新增分類</Button>}>
          <Table<Category>
            rowKey="id"
            dataSource={categories}
            pagination={false}
            columns={[
              { title: "名稱", dataIndex: "name" },
              { title: "上層分類", dataIndex: "parent_id", render: catName },
            ]}
          />
        </Card>
      </Col>

      <Modal title={editing === "new" ? "新增專案" : "編輯專案"} open={!!editing} onOk={saveProject} onCancel={() => setEditing(null)}>
        <Form form={projectForm} layout="vertical">
          <Form.Item name="code" label="專案代號" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item name="name" label="名稱" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item name="description" label="說明" initialValue="">
            <Input.TextArea rows={3} />
          </Form.Item>
          <Form.Item name="owner_id" label="專案負責人" extra="可以派這個專案的工作，並看得到它的主管總覽">
            <Select
              allowClear
              showSearch
              optionFilterProp="label"
              placeholder="選擇負責人"
              disabled={editing !== "new" && !(can(user, "projects", "manage") || editing?.owner_id === user.id)}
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

      <TemplateManagerModal open={tplOpen} onClose={() => setTplOpen(false)} />

      <Modal title="新增分類" open={catOpen} onOk={saveCategory} onCancel={() => setCatOpen(false)}>
        <Form form={catForm} layout="vertical">
          <Form.Item name="name" label="名稱" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item name="parent_id" label="上層分類">
            <Select allowClear options={categories.map((c) => ({ value: c.id, label: c.name }))} />
          </Form.Item>
        </Form>
      </Modal>
    </Row>
  );
}

export default function ProjectsPage() {
  return (
    <Suspense>
      <Projects />
    </Suspense>
  );
}
