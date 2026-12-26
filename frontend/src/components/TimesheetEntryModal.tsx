"use client";

import { App, DatePicker, Form, Input, InputNumber, Modal, Select } from "antd";
import dayjs from "dayjs";
import { useEffect, useState } from "react";
import DocPicker from "@/components/DocPicker";
import { api, type DocRef, type Project, type TaskList, type TsEntry, type TsSuggestion, type WorkTask } from "@/lib/api";

export type TsDraft = Partial<Pick<TsEntry, "project" | "activity" | "document" | "deliverable" | "task" | "change_notice" | "note">> & {
  id?: number;
  work_date?: string;
  hours?: number | null;
};

interface FormValues {
  work_date: dayjs.Dayjs;
  project_id?: number;
  activity: string;
  document_ids?: number[];
  deliverable_id?: number | null;
  task_id?: number | null;
  change_notice_id?: number | null;
  hours?: number;
  note?: string;
}

/** 新增／修改一筆工時（P43）。 */
export default function TimesheetEntryModal({
  open,
  draft,
  activities,
  userId,
  onClose,
  onSaved,
}: {
  open: boolean;
  draft: TsDraft | null;
  activities: string[];
  /** 管理員幫別人補填時帶入 */
  userId?: number;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { message } = App.useApp();
  const [form] = Form.useForm<FormValues>();
  const [projects, setProjects] = useState<Project[]>([]);
  const [deliverables, setDeliverables] = useState<{ id: number; title: string; milestone: string }[]>([]);
  const [tasks, setTasks] = useState<WorkTask[]>([]);
  const [ecns, setEcns] = useState<{ id: number; number: string; title: string }[]>([]);
  const [saving, setSaving] = useState(false);
  const projectId = Form.useWatch("project_id", form);

  useEffect(() => {
    if (!open) return;
    api<Project[]>("/api/projects").then(setProjects).catch(() => setProjects([]));
    api<{ id: number; number: string; title: string }[]>("/api/changes/ecn?limit=300").then(setEcns).catch(() => setEcns([]));
  }, [open]);

  useEffect(() => {
    if (!open) return;
    form.resetFields();
    form.setFieldsValue({
      work_date: dayjs(draft?.work_date ?? undefined),
      project_id: draft?.project?.id,
      activity: draft?.activity ?? activities[0],
      document_ids: draft?.document ? [draft.document.id] : [],
      deliverable_id: draft?.deliverable?.id ?? null,
      task_id: draft?.task?.id ?? null,
      change_notice_id: draft?.change_notice?.id ?? null,
      hours: draft?.hours ?? undefined,
      note: draft?.note ?? "",
    });
  }, [open, draft, activities, form]);

  useEffect(() => {
    if (!open || !projectId) {
      setDeliverables([]);
      setTasks([]);
      return;
    }
    api<{ items: { id: number; title: string; milestone: string }[] }>(`/api/projects/${projectId}/deliverables`)
      .then((r) => setDeliverables(r.items))
      .catch(() => setDeliverables([]));
    api<TaskList>(`/api/tasks?project_id=${projectId}`)
      .then((r) => setTasks(r.items.filter((t) => t.status !== "cancelled" || t.id === draft?.task?.id)))
      .catch(() => setTasks([]));
  }, [open, projectId, draft]);

  async function save() {
    let v: FormValues;
    try {
      v = await form.validateFields();
    } catch {
      return;
    }
    const body = {
      work_date: v.work_date.format("YYYY-MM-DD"),
      project_id: v.project_id ?? null,
      activity: v.activity,
      hours: v.hours,
      document_id: v.document_ids?.[0] ?? null,
      deliverable_id: v.deliverable_id ?? null,
      task_id: v.task_id ?? null,
      change_notice_id: v.change_notice_id ?? null,
      note: v.note ?? "",
      ...(draft?.id ? {} : { user_id: userId }),
    };
    setSaving(true);
    try {
      if (draft?.id) await api(`/api/timesheets/${draft.id}`, { method: "PUT", json: body });
      else await api("/api/timesheets", { method: "POST", json: body });
      message.success("已儲存工時");
      onSaved();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  const docInitial: DocRef[] = draft?.document
    ? [{ id: draft.document.id, doc_number: draft.document.full_number, title: draft.document.title } as DocRef]
    : [];
  const acts = draft?.activity && !activities.includes(draft.activity) ? [...activities, draft.activity] : activities;

  return (
    <Modal
      title={draft?.id ? "修改工時" : "填寫工時"}
      open={open}
      onCancel={onClose}
      onOk={save}
      confirmLoading={saving}
      okText="儲存"
      destroyOnClose
      okButtonProps={{ "data-testid": "ts-save" } as never}
      width={620}
    >
      <Form form={form} layout="vertical" requiredMark={false}>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 12 }}>
          <Form.Item name="work_date" label="日期" rules={[{ required: true, message: "請選日期" }]}>
            <DatePicker style={{ width: "100%" }} disabledDate={(d) => d.isAfter(dayjs(), "day")} allowClear={false} />
          </Form.Item>
          <Form.Item name="activity" label="作業類別" rules={[{ required: true }]}>
            <Select data-testid="ts-activity" options={acts.map((a) => ({ value: a, label: a }))} />
          </Form.Item>
          <Form.Item
            name="hours"
            label="時數"
            rules={[{ required: true, message: "請填時數" }]}
            extra="以 0.25 小時為單位"
          >
            <InputNumber data-testid="ts-hours" min={0.25} max={24} step={0.25} style={{ width: "100%" }} addonAfter="小時" />
          </Form.Item>
        </div>
        <Form.Item name="document_ids" label="文件（選填，選了會自動帶入專案）">
          <DocPicker maxCount={1} initial={docInitial} />
        </Form.Item>
        <Form.Item name="project_id" label="專案" extra="只選文件時，會帶入文件所屬的專案">
          <Select
            data-testid="ts-project"
            allowClear
            showSearch
            optionFilterProp="label"
            placeholder="選擇專案"
            options={projects.map((p) => ({ value: p.id, label: `${p.code} ${p.name}` }))}
            onChange={() => form.setFieldsValue({ deliverable_id: null, task_id: null })}
          />
        </Form.Item>
        {(tasks.length > 0 || draft?.task) && (
          <Form.Item name="task_id" label="工作（選填）">
            <Select
              data-testid="ts-task"
              allowClear
              showSearch
              optionFilterProp="label"
              placeholder="選擇這個專案的工作"
              options={tasks.map((t) => ({ value: t.id, label: t.stage ? `${t.title}（${t.stage}）` : t.title }))}
            />
          </Form.Item>
        )}
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
          <Form.Item name="deliverable_id" label="交付項目（選填，用來對應階段）">
            <Select
              allowClear
              showSearch
              optionFilterProp="label"
              disabled={!projectId}
              placeholder={projectId ? "選擇交付項目" : "先選專案"}
              options={deliverables.map((d) => ({ value: d.id, label: d.milestone ? `${d.title}（${d.milestone}）` : d.title }))}
            />
          </Form.Item>
          <Form.Item name="change_notice_id" label="ECN（選填）">
            <Select
              data-testid="ts-ecn"
              allowClear
              showSearch
              optionFilterProp="label"
              placeholder="設計變更工時可指定 ECN"
              options={ecns.map((c) => ({ value: c.id, label: `${c.number} ${c.title}` }))}
            />
          </Form.Item>
        </div>
        <Form.Item name="note" label="備註">
          <Input.TextArea rows={2} maxLength={1000} />
        </Form.Item>
      </Form>
    </Modal>
  );
}

export function draftFromSuggestion(s: TsSuggestion, date: string): TsDraft {
  return { ...s, work_date: date, hours: null };
}
