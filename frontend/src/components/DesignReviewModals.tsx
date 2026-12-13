"use client";

import { App, Alert, Col, DatePicker, Form, Input, Modal, Radio, Row, Select } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import { useEffect, useState } from "react";
import DocPicker from "@/components/DocPicker";
import {
  api,
  DR_CONCLUSION,
  DR_SEVERITY,
  DR_STAGES,
  type DesignReviewDetail,
  type DrAction,
  type DrSeverity,
  type Project,
  type User,
} from "@/lib/api";

const day = (v?: Dayjs | null) => (v ? v.format("YYYY-MM-DD") : null);

function useUsers(open: boolean) {
  const [users, setUsers] = useState<User[]>([]);
  useEffect(() => {
    if (open && !users.length) api<User[]>("/api/users").then((u) => setUsers(u.filter((x) => x.is_active))).catch(() => undefined);
  }, [open, users.length]);
  return users.map((u) => ({ value: u.id, label: u.display_name }));
}

/** 新增或修改設計審查會議。 */
export function DesignReviewModal({
  open,
  review,
  onClose,
  onSaved,
}: {
  open: boolean;
  review?: DesignReviewDetail | null;
  onClose: () => void;
  onSaved: (r: DesignReviewDetail) => void;
}) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [saving, setSaving] = useState(false);
  const [projects, setProjects] = useState<Project[]>([]);
  const users = useUsers(open);

  useEffect(() => {
    if (!open) return;
    if (!projects.length) api<Project[]>("/api/projects").then(setProjects).catch(() => undefined);
    form.resetFields();
    if (review)
      form.setFieldsValue({
        title: review.title,
        stage: review.stage,
        project_id: review.project?.id ?? null,
        held_on: review.held_on ? dayjs(review.held_on) : null,
        location: review.location,
        chair_id: review.chair?.id ?? null,
        attendee_ids: review.attendees.map((u) => u.id),
        external_attendees: review.external_attendees,
        document_ids: review.documents.map((d) => d.id),
        minutes: review.minutes,
        conclusion: review.conclusion,
      });
    else form.setFieldsValue({ stage: "dr2", conclusion: "" });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, review]);

  async function save() {
    const v = await form.validateFields();
    setSaving(true);
    try {
      const body = { ...v, held_on: day(v.held_on), project_id: v.project_id ?? null, attendee_ids: v.attendee_ids ?? [], document_ids: v.document_ids ?? [] };
      if (!review && !body.chair_id) delete body.chair_id;
      const r = review
        ? await api<DesignReviewDetail>(`/api/design-reviews/${review.id}`, { method: "PUT", json: body })
        : await api<DesignReviewDetail>("/api/design-reviews", { method: "POST", json: body });
      message.success(review ? "已儲存會議" : `已建立 ${r.number}`);
      onSaved(r);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal
      title={review ? `修改 ${review.number}` : "新增設計審查會議"}
      open={open}
      width={760}
      onOk={save}
      okText="儲存"
      confirmLoading={saving}
      onCancel={onClose}
      destroyOnHidden
    >
      <Form form={form} layout="vertical" data-testid="dr-form">
        <Row gutter={12}>
          <Col span={16}>
            <Form.Item name="title" label="會議名稱" rules={[{ required: true, whitespace: true, message: "請填寫會議名稱" }]}>
              <Input placeholder="例：輸送機 DR2 細部設計審查" maxLength={255} />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="stage" label="審查階段">
              <Select options={Object.entries(DR_STAGES).map(([value, label]) => ({ value, label }))} />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="project_id" label="專案">
              <Select allowClear showSearch optionFilterProp="label" options={projects.map((p) => ({ value: p.id, label: `${p.code} ${p.name}` }))} />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="held_on" label="開會日期">
              <DatePicker style={{ width: "100%" }} />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="location" label="地點">
              <Input maxLength={100} />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="chair_id" label="主持人" extra={review ? undefined : "空白時由你主持"}>
              <Select allowClear showSearch optionFilterProp="label" options={users} />
            </Form.Item>
          </Col>
          <Col span={16}>
            <Form.Item name="attendee_ids" label="與會人" extra="會收到開會通知">
              <Select mode="multiple" showSearch optionFilterProp="label" options={users} data-testid="dr-attendees" />
            </Form.Item>
          </Col>
          <Col span={24}>
            <Form.Item name="external_attendees" label="外部與會者" extra="例如加工廠、客戶代表；只記錄，不會收到通知">
              <Input maxLength={500} />
            </Form.Item>
          </Col>
          <Col span={24}>
            <Form.Item name="document_ids" label="審查文件" extra="加入時記下當時的版次">
              <DocPicker initial={review?.documents ?? []} />
            </Form.Item>
          </Col>
          {review && (
            <>
              <Col span={24}>
                <Form.Item name="minutes" label="會議紀要">
                  <Input.TextArea autoSize={{ minRows: 3, maxRows: 10 }} />
                </Form.Item>
              </Col>
              <Col span={24}>
                <Form.Item name="conclusion" label="結論">
                  <Radio.Group
                    data-testid="dr-conclusion"
                    options={[
                      { value: "", label: "未定" },
                      ...Object.entries(DR_CONCLUSION).map(([value, c]) => ({ value, label: c.label })),
                    ]}
                  />
                </Form.Item>
              </Col>
            </>
          )}
        </Row>
      </Form>
    </Modal>
  );
}

/** 新增或修改審查待辦。 */
export function DrActionModal({
  open,
  review,
  action,
  onClose,
  onSaved,
}: {
  open: boolean;
  review: DesignReviewDetail;
  action?: DrAction | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [saving, setSaving] = useState(false);
  const users = useUsers(open);

  useEffect(() => {
    if (!open) return;
    form.resetFields();
    form.setFieldsValue(
      action
        ? {
            title: action.title,
            detail: action.detail,
            owner_id: action.owner?.id ?? null,
            due_date: action.due_date ? dayjs(action.due_date) : null,
            severity: action.severity,
            document_id: action.document?.id ?? null,
          }
        : { severity: "normal" },
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, action]);

  async function save() {
    const v = await form.validateFields();
    setSaving(true);
    try {
      const body = { ...v, due_date: day(v.due_date), owner_id: v.owner_id ?? null, document_id: v.document_id ?? null };
      if (action) await api(`/api/dr-actions/${action.id}`, { method: "PUT", json: body });
      else await api(`/api/design-reviews/${review.id}/actions`, { method: "POST", json: body });
      message.success(action ? "已儲存待辦" : "已新增待辦，已通知負責人");
      onSaved();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal
      title={action ? `修改待辦 ${action.label}` : "新增待辦"}
      open={open}
      width={600}
      onOk={save}
      okText="儲存"
      confirmLoading={saving}
      onCancel={onClose}
      destroyOnHidden
    >
      <Form form={form} layout="vertical" data-testid="dr-action-form">
        <Form.Item name="title" label="待辦事項" rules={[{ required: true, whitespace: true, message: "請填寫待辦事項" }]}>
          <Input placeholder="例：軸承座加厚至 12 mm" maxLength={255} />
        </Form.Item>
        <Form.Item name="detail" label="說明">
          <Input.TextArea autoSize={{ minRows: 2, maxRows: 6 }} />
        </Form.Item>
        <Row gutter={12}>
          <Col span={12}>
            <Form.Item name="owner_id" label="負責人">
              <Select allowClear showSearch optionFilterProp="label" options={users} data-testid="dr-action-owner" />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="due_date" label="期限">
              <DatePicker style={{ width: "100%" }} />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="severity" label="嚴重度">
              <Radio.Group options={Object.entries(DR_SEVERITY).map(([value, label]) => ({ value: value as DrSeverity, label }))} />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="document_id" label="針對文件" extra="空白表示整個會議的審查文件">
              <Select
                allowClear
                data-testid="dr-action-doc"
                options={review.documents.map((d) => ({ value: d.id, label: `${d.full_number} ${d.title}` }))}
              />
            </Form.Item>
          </Col>
        </Row>
      </Form>
    </Modal>
  );
}

/** 待辦結案：完成或取消，處理說明必填。 */
export function DrCloseModal({ action, onClose, onSaved }: { action: DrAction | null; onClose: () => void; onSaved: () => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (action) form.setFieldsValue({ status: "done", resolution: "" });
  }, [action, form]);

  async function save() {
    if (!action) return;
    const v = await form.validateFields();
    setSaving(true);
    try {
      await api(`/api/dr-actions/${action.id}/close`, { method: "POST", json: v });
      message.success(`${action.label} 已結案`);
      onSaved();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal title={action ? `結案 ${action.label}` : ""} open={!!action} onOk={save} okText="結案" confirmLoading={saving} onCancel={onClose} destroyOnHidden>
      {action && <Alert style={{ marginBottom: 12 }} type="info" message={action.title} description={action.detail || undefined} />}
      <Form form={form} layout="vertical" data-testid="dr-close-form">
        <Form.Item name="status" label="結果">
          <Radio.Group
            options={[
              { value: "done", label: "已完成" },
              { value: "cancelled", label: "取消（不處理）" },
            ]}
          />
        </Form.Item>
        <Form.Item name="resolution" label="處理說明" rules={[{ required: true, whitespace: true, message: "請填寫處理說明" }]}>
          <Input.TextArea autoSize={{ minRows: 3, maxRows: 8 }} placeholder="例：軸承座已改 12 mm，見 RSH320AB 01 版" />
        </Form.Item>
      </Form>
    </Modal>
  );
}
