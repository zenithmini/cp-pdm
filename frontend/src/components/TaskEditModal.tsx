"use client";

import { Alert, App, Button, Col, DatePicker, Form, Input, InputNumber, Modal, Row, Select } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import { useEffect, useState } from "react";
import DocPicker from "@/components/DocPicker";
import { useReschedule } from "@/components/TaskShift";
import { api, LEAVE_PART, TASK_PRIORITY, type Deliverable, type LeavePart, type Milestone, type Project, type TaskList, type TaskPriority, type WorkTask } from "@/lib/api";
import { can, canEdit, useCurrentUser } from "@/lib/session";

interface FormValues {
  title: string;
  owner_id: number;
  due_date: Dayjs | null;
  project_id?: number | null;
  stage?: string;
  start_date?: Dayjs | null;
  hours?: number | null;
  priority: TaskPriority;
  note?: string;
  member_ids?: number[];
  depends_on_ids?: number[];
  deliverable_ids?: number[];
  document_ids?: number[];
}
const day = (d?: Dayjs | null) => (d ? d.format("YYYY-MM-DD") : null);

/** 新增、修改工作。必填只有名稱、負責人、完成日，其他收在「更多選項」。 */
export default function TaskEditModal({
  editing,
  projectId,
  onClose,
  onSaved,
}: {
  editing: WorkTask | "new" | null;
  projectId?: number;
  onClose: () => void;
  onSaved: (id: number) => void;
}) {
  const user = useCurrentUser();
  const { message } = App.useApp();
  const [form] = Form.useForm<FormValues>();
  const [more, setMore] = useState(false);
  const [saving, setSaving] = useState(false);
  const [people, setPeople] = useState<{ id: number; display_name: string }[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [stages, setStages] = useState<string[]>([]);
  const [siblings, setSiblings] = useState<WorkTask[]>([]);
  const [items, setItems] = useState<Deliverable[]>([]);
  const [canAssign, setCanAssign] = useState(false);
  const [reschedule, shiftModal] = useReschedule();
  const pid = Form.useWatch("project_id", form);
  const ownerId = Form.useWatch("owner_id", form);
  const dueDay = day(Form.useWatch("due_date", form));
  const startDay = day(Form.useWatch("start_date", form)) ?? dueDay;
  const [away, setAway] = useState("");
  const isNew = editing === "new";
  const editor = canEdit(user, "projects");

  useEffect(() => {
    if (!editing) return;
    api<{ id: number; display_name: string }[]>("/api/tasks/assignees").then(setPeople).catch(() => {});
    api<Project[]>("/api/projects").then(setProjects).catch(() => {});
    form.resetFields();
    if (editing === "new") {
      setMore(false);
      form.setFieldsValue({ owner_id: user.id, project_id: projectId ?? null, priority: "normal" });
    } else {
      setMore(true);
      form.setFieldsValue({
        title: editing.title,
        owner_id: editing.owner.id,
        due_date: editing.due_date ? dayjs(editing.due_date) : null,
        project_id: editing.project?.id ?? null,
        stage: editing.stage || undefined,
        start_date: editing.start_date ? dayjs(editing.start_date) : null,
        hours: editing.hours,
        priority: editing.priority,
        note: editing.note,
        member_ids: editing.members.map((m) => m.id),
        depends_on_ids: editing.depends_on.map((d) => d.id),
      });
    }
  }, [editing, projectId, form, user.id]);

  useEffect(() => {
    if (!editing) return;
    setStages([]);
    setSiblings([]);
    setItems([]);
    let stale = false;
    const set =
      <T,>(f: (v: T) => void) =>
      (v: T) => {
        if (!stale) f(v);
      };
    // scope=assigned 只是要拿 can_assign，不必載入整份清單
    api<TaskList>(`/api/tasks?${pid ? `project_id=${pid}` : "scope=assigned&closed_days=0"}`)
      .then(set((r) => {
        setCanAssign(r.can_assign);
        setSiblings(pid ? r.items.filter((t) => t.status !== "cancelled" && (editing === "new" || t.id !== editing.id)) : []);
      }))
      .catch(() => {});
    if (pid) {
      api<Milestone[]>(`/api/projects/${pid}/milestones`).then(set((ms) => setStages(ms.map((m) => m.name)))).catch(() => {});
      if (editing === "new")
        api<{ items: Deliverable[] }>(`/api/projects/${pid}/deliverables`)
          .then(set((r) => setItems(r.items.filter((d) => !d.task && !d.waived))))
          .catch(() => {});
    }
    return () => {
      stale = true;
    };
  }, [editing, pid]);

  // 這段期間負責人有沒有請假：只提醒，不擋
  useEffect(() => {
    setAway("");
    if (!editing || !ownerId || !dueDay || !startDay || !(canAssign || ownerId === user.id)) return;
    let stale = false;
    api<{ on_leave: boolean; days: { day: string; part: LeavePart }[]; due_off: boolean }>(
      `/api/leave/check?user_id=${ownerId}&start=${startDay}&end=${dueDay}`,
    )
      .then((r) => {
        if (stale) return;
        const days = r.days.map((d) => `${dayjs(d.day).format("M/D")} ${LEAVE_PART[d.part]}`).join("、");
        setAway(
          [r.on_leave ? `負責人這段期間有請假${days ? `：${days}` : ""}` : "", r.due_off ? "完成日是放假日" : ""].filter(Boolean).join("；"),
        );
      })
      .catch(() => {});
    return () => {
      stale = true;
    };
  }, [editing, ownerId, startDay, dueDay, canAssign, user.id]);

  // 沒有派工權限時只能指派給自己
  const owners = canAssign ? people : people.filter((p) => p.id === user.id || (editing && editing !== "new" && p.id === editing.owner.id));

  async function save() {
    let v: FormValues;
    try {
      v = await form.validateFields();
    } catch {
      return;
    }
    const body = {
      title: v.title.trim(),
      owner_id: v.owner_id,
      project_id: v.project_id ?? null,
      stage: v.stage ?? "",
      hours: v.hours ?? null,
      priority: v.priority,
      note: v.note ?? "",
      // 沒有派工權限時看不到協作者欄位，不送出才不會清掉原本的人
      ...(canAssign ? { member_ids: v.member_ids ?? [] } : {}),
      ...(v.project_id ? { depends_on_ids: v.depends_on_ids ?? [] } : {}),
    };
    const dates = { start_date: day(v.start_date), due_date: day(v.due_date) };
    setSaving(true);
    try {
      let id: number;
      if (editing === "new") {
        const t = await api<WorkTask>("/api/tasks", {
          method: "POST",
          json: { ...body, ...dates, deliverable_ids: v.deliverable_ids ?? [], document_ids: v.document_ids ?? [] },
        });
        id = t.id;
      } else if (editing) {
        id = editing.id;
        const moved = dates.start_date !== editing.start_date || dates.due_date !== editing.due_date;
        const open = editing.status !== "done" && editing.status !== "cancelled";
        if (moved && open && !(await reschedule(editing, dates.start_date, dates.due_date))) return;
        await api(`/api/tasks/${id}`, { method: "PUT", json: moved && !open ? { ...body, ...dates } : body });
      } else return;
      message.success("已儲存");
      onClose();
      onSaved(id);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <>
      <Modal
        title={isNew ? "新增工作" : "修改工作"}
        open={!!editing}
        onOk={save}
        onCancel={onClose}
        confirmLoading={saving}
        okText="儲存"
        okButtonProps={{ "data-testid": "task-save" } as never}
        width={640}
        destroyOnClose
      >
        <Form form={form} layout="vertical">
          <Form.Item name="title" label="工作名稱" rules={[{ required: true, whitespace: true, message: "請填工作名稱" }]}>
            <Input maxLength={255} data-testid="task-title" placeholder="例如 C 軸傳動選型" />
          </Form.Item>
          <Row gutter={12}>
            <Col xs={24} sm={12}>
              <Form.Item
                name="owner_id"
                label="負責人"
                rules={[{ required: true, message: "請選負責人" }]}
                extra={canAssign ? undefined : "派工給別人需要主管或專案負責人的權限"}
              >
                <Select data-testid="task-owner" showSearch optionFilterProp="label" options={owners.map((p) => ({ value: p.id, label: p.display_name }))} />
              </Form.Item>
            </Col>
            <Col xs={24} sm={12}>
              <Form.Item name="due_date" label="完成日" rules={[{ required: isNew || !!editing?.due_date, message: "請選完成日" }]}>
                <DatePicker style={{ width: "100%" }} data-testid="task-due" />
              </Form.Item>
            </Col>
          </Row>
          {away && <Alert type="warning" showIcon message={away} style={{ marginBottom: 16 }} data-testid="task-away" />}
          {!projectId && editor && (
            <Form.Item name="project_id" label="專案（選填）">
              <Select
                allowClear
                showSearch
                optionFilterProp="label"
                placeholder="不屬於專案的工作可以留空，只有相關的人看得到"
                options={projects.map((p) => ({ value: p.id, label: `${p.code} ${p.name}` }))}
                onChange={() => form.setFieldsValue({ stage: undefined, depends_on_ids: [], deliverable_ids: [] })}
              />
            </Form.Item>
          )}
          {projectId && <Form.Item name="project_id" hidden><InputNumber /></Form.Item>}
          <Form.Item name="priority" hidden={!more} label="優先度">
            <Select options={Object.entries(TASK_PRIORITY).map(([value, label]) => ({ value, label }))} />
          </Form.Item>
          {!more && (
            <Button type="link" style={{ padding: 0 }} onClick={() => setMore(true)} data-testid="task-more">
              更多選項（階段、工時、圖面、前置工作…）
            </Button>
          )}
          <div style={{ display: more ? undefined : "none" }}>
            <Row gutter={12}>
              <Col xs={24} sm={12}>
                <Form.Item
                  name="start_date"
                  label="開始日"
                  dependencies={["due_date"]}
                  rules={[
                    ({ getFieldValue }) => ({
                      validator(_, v: Dayjs | null) {
                        const due: Dayjs | null = getFieldValue("due_date");
                        return v && due && v.isAfter(due, "day") ? Promise.reject(new Error("開始日不能晚於完成日")) : Promise.resolve();
                      },
                    }),
                  ]}
                >
                  <DatePicker style={{ width: "100%" }} />
                </Form.Item>
              </Col>
              <Col xs={24} sm={12}>
                <Form.Item name="hours" label="預估工時" extra="沒填時進度與工作量以 8 小時計">
                  <InputNumber min={0.5} max={10000} step={1} addonAfter="小時" style={{ width: "100%" }} />
                </Form.Item>
              </Col>
            </Row>
            {pid && (
              <>
                <Form.Item name="stage" label="階段">
                  <Select
                    allowClear
                    showSearch
                    placeholder="例如 細部設計；可以直接輸入新階段"
                    options={stages.map((s) => ({ value: s, label: s }))}
                    onSearch={(t) => t && form.setFieldValue("stage", t)}
                  />
                </Form.Item>
                <Form.Item name="depends_on_ids" label="前置工作" extra="還沒完成時只會提醒，不會擋住">
                  <Select mode="multiple" allowClear optionFilterProp="label" options={siblings.map((t) => ({ value: t.id, label: t.title }))} />
                </Form.Item>
              </>
            )}
            {canAssign && (
              <Form.Item name="member_ids" label="協作者">
                <Select mode="multiple" allowClear optionFilterProp="label" options={people.map((p) => ({ value: p.id, label: p.display_name }))} />
              </Form.Item>
            )}
            {isNew && pid && items.length > 0 && (
              <Form.Item name="deliverable_ids" label="交付項目" extra="圖面發行後自動完成">
                <Select
                  mode="multiple"
                  allowClear
                  optionFilterProp="label"
                  options={items.map((d) => ({ value: d.id, label: `${d.doc_number} ${d.title}`.trim() }))}
                />
              </Form.Item>
            )}
            {isNew && editor && can(user, "documents") && (
              <Form.Item name="document_ids" label="圖面" extra="已發行的圖面視為要改版：開新版次並再次發行後才算完成">
                <DocPicker />
              </Form.Item>
            )}
            <Form.Item name="note" label="說明">
              <Input.TextArea rows={3} maxLength={5000} />
            </Form.Item>
          </div>
        </Form>
      </Modal>
      {shiftModal}
    </>
  );
}
