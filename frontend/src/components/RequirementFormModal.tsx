"use client";

import { Alert, App, Col, Form, Input, InputNumber, Modal, Row, Select } from "antd";
import { useEffect, useMemo, useState } from "react";
import DocPicker from "@/components/DocPicker";
import {
  api,
  REQ_CRITERION,
  REQ_PRIORITY,
  type DocRef,
  type ReqCriterion,
  type ReqPriority,
  type ReqSettings,
  type Requirement,
  type User,
} from "@/lib/api";

interface Values {
  code?: string;
  title: string;
  category?: string;
  priority: ReqPriority;
  criterion: ReqCriterion;
  target?: number | null;
  lower?: number | null;
  upper?: number | null;
  unit?: string;
  source?: string;
  source_doc?: number[];
  owner_id?: number | null;
  description?: string;
  change_note?: string;
}

const KEY_FIELDS = ["title", "description", "criterion", "target", "lower", "upper", "unit", "priority"] as const;

/** 新增或修改需求；已核定的需求改了關鍵欄位要寫修改說明，儲存後版次加 1。 */
export default function RequirementFormModal({
  open,
  projectId,
  initial,
  onClose,
  onSaved,
}: {
  open: boolean;
  projectId?: number | null;
  initial?: Requirement | null;
  onClose: () => void;
  onSaved: (r: Requirement) => void;
}) {
  const { message } = App.useApp();
  const [form] = Form.useForm<Values>();
  const [cfg, setCfg] = useState<ReqSettings | null>(null);
  const [users, setUsers] = useState<{ value: number; label: string }[]>([]);
  const [saving, setSaving] = useState(false);
  const criterion = Form.useWatch("criterion", form);
  const watched = Form.useWatch([], form) as Values | undefined;

  useEffect(() => {
    if (!open) return;
    if (!cfg)
      api<ReqSettings>("/api/requirements/settings")
        .then(setCfg)
        .catch(() => undefined);
    if (!users.length)
      api<User[]>("/api/users")
        .then((u) => setUsers(u.filter((x) => x.is_active).map((x) => ({ value: x.id, label: x.display_name }))))
        .catch(() => undefined);
    form.resetFields();
    if (initial)
      form.setFieldsValue({
        code: initial.code,
        title: initial.title,
        category: initial.category,
        priority: initial.priority,
        criterion: initial.criterion,
        target: initial.target,
        lower: initial.lower,
        upper: initial.upper,
        unit: initial.unit,
        source: initial.source,
        source_doc: initial.source_document ? [initial.source_document.id] : [],
        owner_id: initial.owner?.id ?? null,
        description: initial.description,
      });
    else form.setFieldsValue({ priority: "must", criterion: ">=" });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, initial]);

  const keyChanged = useMemo(() => {
    if (!initial || initial.status !== "active" || !watched) return [] as string[];
    const norm = (v: unknown) => (v === undefined || v === "" ? null : v);
    return KEY_FIELDS.filter((k) => {
      if (["target", "lower", "upper"].includes(k) && watched.criterion === "text") return false;
      if (k === "target" && watched.criterion === "range") return false;
      if ((k === "lower" || k === "upper") && watched.criterion !== "range") return false;
      return norm(watched[k]) !== norm(initial[k]);
    });
  }, [watched, initial]);

  async function submit() {
    let v: Values;
    try {
      v = await form.validateFields();
    } catch {
      return; // 欄位錯誤已顯示在表單上
    }
    const body: Record<string, unknown> = {
      code: v.code ?? "",
      title: v.title,
      category: v.category ?? "",
      priority: v.priority,
      criterion: v.criterion,
      target: v.criterion === "range" || v.criterion === "text" ? null : v.target ?? null,
      lower: v.criterion === "range" ? v.lower ?? null : null,
      upper: v.criterion === "range" ? v.upper ?? null : null,
      unit: v.unit ?? "",
      source: v.source ?? "",
      source_document_id: v.source_doc?.[0] ?? null,
      owner_id: v.owner_id ?? null,
      description: v.description ?? "",
    };
    setSaving(true);
    try {
      let r: Requirement & { result?: { revised: boolean } };
      if (initial) {
        r = await api(`/api/requirements/${initial.id}`, { method: "PUT", json: { ...body, change_note: v.change_note ?? "" } });
        message.success(r.result?.revised ? `已修訂為 v${r.revision}，相關關聯需重新確認` : "已儲存");
      } else {
        r = await api(`/api/requirements`, { method: "POST", json: { ...body, project_id: projectId } });
        message.success(`已新增 ${r.number}`);
      }
      onSaved(r);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  const numeric = criterion === ">=" || criterion === "<=" || criterion === "=";
  return (
    <Modal
      title={initial ? `修改需求 ${initial.number}` : "新增需求"}
      open={open}
      onCancel={onClose}
      onOk={submit}
      okText="儲存"
      confirmLoading={saving}
      width={720}
      destroyOnClose
      okButtonProps={{ "data-testid": "req-form-ok" } as never}
    >
      <Form form={form} layout="vertical" requiredMark="optional">
        <Row gutter={12}>
          <Col span={6}>
            <Form.Item name="code" label="條號">
              <Input placeholder="例如 3.2.1" maxLength={64} data-testid="req-form-code" />
            </Form.Item>
          </Col>
          <Col span={18}>
            <Form.Item name="title" label="標題" rules={[{ required: true, whitespace: true, message: "請填寫需求標題" }]}>
              <Input placeholder="例如：軸承壽命" maxLength={255} data-testid="req-form-title" />
            </Form.Item>
          </Col>
        </Row>
        <Row gutter={12}>
          <Col span={8}>
            <Form.Item name="category" label="類別">
              <Select placeholder="其他" options={(cfg?.categories ?? []).map((c) => ({ value: c, label: c }))} />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="priority" label="優先度" rules={[{ required: true }]}>
              <Select options={(Object.keys(REQ_PRIORITY) as ReqPriority[]).map((k) => ({ value: k, label: REQ_PRIORITY[k].label }))} />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="owner_id" label="負責人">
              <Select allowClear showSearch optionFilterProp="label" options={users} placeholder="核定前要指定" data-testid="req-form-owner" />
            </Form.Item>
          </Col>
        </Row>
        <Row gutter={12}>
          <Col span={6}>
            <Form.Item name="criterion" label="判定" rules={[{ required: true }]}>
              <Select
                options={(Object.keys(REQ_CRITERION) as ReqCriterion[]).map((k) => ({ value: k, label: REQ_CRITERION[k] }))}
                data-testid="req-form-criterion"
              />
            </Form.Item>
          </Col>
          {numeric && (
            <Col span={8}>
              <Form.Item name="target" label="目標值" rules={[{ required: true, message: "請填目標值" }]}>
                <InputNumber style={{ width: "100%" }} data-testid="req-form-target" />
              </Form.Item>
            </Col>
          )}
          {criterion === "range" && (
            <>
              <Col span={5}>
                <Form.Item name="lower" label="下限" rules={[{ required: true, message: "請填下限" }]}>
                  <InputNumber style={{ width: "100%" }} />
                </Form.Item>
              </Col>
              <Col span={5}>
                <Form.Item
                  name="upper"
                  label="上限"
                  dependencies={["lower"]}
                  rules={[
                    { required: true, message: "請填上限" },
                    ({ getFieldValue }) => ({
                      validator: (_, v) =>
                        v == null || getFieldValue("lower") == null || v >= getFieldValue("lower")
                          ? Promise.resolve()
                          : Promise.reject(new Error("上限不能小於下限")),
                    }),
                  ]}
                >
                  <InputNumber style={{ width: "100%" }} />
                </Form.Item>
              </Col>
            </>
          )}
          {criterion !== "text" && (
            <Col span={criterion === "range" ? 8 : 10}>
              <Form.Item name="unit" label="單位">
                <Input placeholder="h、kg、mm、t/h…" maxLength={20} />
              </Form.Item>
            </Col>
          )}
        </Row>
        <Form.Item name="description" label="說明">
          <Input.TextArea autoSize={{ minRows: 2, maxRows: 6 }} placeholder="條件、測試方法或文字敘述的需求內容" />
        </Form.Item>
        <Row gutter={12}>
          <Col span={10}>
            <Form.Item name="source" label="來源">
              <Input placeholder="例如：客戶規格書 第 3 章" maxLength={255} />
            </Form.Item>
          </Col>
          <Col span={14}>
            <Form.Item name="source_doc" label="來源規格書文件">
              <DocPicker
                maxCount={1}
                initial={
                  initial?.source_document
                    ? [{ id: initial.source_document.id, doc_number: initial.source_document.full_number, title: initial.source_document.title } as DocRef]
                    : []
                }
              />
            </Form.Item>
          </Col>
        </Row>
        {initial?.status === "active" && keyChanged.length > 0 && (
          <>
            <Alert
              type="warning"
              showIcon
              style={{ marginBottom: 12 }}
              message={`已核定的需求修改關鍵欄位，儲存後版次改為 v${initial.revision + 1}`}
              description="所有關聯的文件、計算書與驗證紀錄都會標示「需重新確認」，並通知負責人與相關建立人。"
            />
            <Form.Item name="change_note" label="修改說明" rules={[{ required: true, whitespace: true, message: "請填寫修改說明" }]}>
              <Input.TextArea autoSize={{ minRows: 2 }} placeholder="例如：客戶提高壽命要求" data-testid="req-form-note" />
            </Form.Item>
          </>
        )}
      </Form>
    </Modal>
  );
}
