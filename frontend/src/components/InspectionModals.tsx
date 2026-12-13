"use client";

import { Alert, App, AutoComplete, Checkbox, Col, DatePicker, Form, Input, InputNumber, Modal, Radio, Row, Select, Typography } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import { useEffect, useState } from "react";
import DocPicker from "@/components/DocPicker";
import { api, QC_KINDS, QC_RESULT, type Inspection, type QcResult, type User, type Version } from "@/lib/api";

/** 新增檢驗單：文件、版次、種類、廠商、批號、抽樣數；可帶入上一次的檢驗項目。 */
export function NewInspectionModal({
  open,
  documentId,
  onClose,
  onCreated,
}: {
  open: boolean;
  documentId?: number | null;
  onClose: () => void;
  onCreated: (x: Inspection) => void;
}) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [saving, setSaving] = useState(false);
  const [users, setUsers] = useState<User[]>([]);
  const [suppliers, setSuppliers] = useState<string[]>([]);
  const [versions, setVersions] = useState<Version[]>([]);
  const [hasTemplate, setHasTemplate] = useState(false);
  const docIds: number[] | undefined = Form.useWatch("document_ids", form);
  const docId = docIds?.[0] ?? null;

  useEffect(() => {
    if (!open) return;
    form.resetFields();
    form.setFieldsValue({ document_ids: documentId ? [documentId] : [], kind: "first_article", sample_size: 3, inspected_on: dayjs() });
    if (!users.length) api<User[]>("/api/users").then((u) => setUsers(u.filter((x) => x.is_active))).catch(() => undefined);
    api<{ names: string[] }>("/api/inspections/suppliers")
      .then((r) => setSuppliers(r.names))
      .catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, documentId]);

  useEffect(() => {
    setVersions([]);
    setHasTemplate(false);
    if (!open || !docId) return;
    api<Version[]>(`/api/documents/${docId}/versions`)
      .then((vs) => {
        // 每個版次只列一筆：已發行的那一筆，或最新的工作版本
        const seen = new Set<string>();
        const rows = vs.filter((v) => {
          if (seen.has(v.revision)) return false;
          if (v.released_at || vs.find((x) => x.revision === v.revision) === v) {
            seen.add(v.revision);
            return true;
          }
          return false;
        });
        setVersions(rows);
        const rel = vs.find((v) => v.released_at) ?? vs[0];
        form.setFieldValue("version_id", rel?.id);
      })
      .catch(() => undefined);
    api<{ items: unknown[] }>(`/api/inspections/template?document_id=${docId}`)
      .then((r) => {
        setHasTemplate(r.items.length > 0);
        form.setFieldValue("copy_last", r.items.length > 0);
      })
      .catch(() => undefined);
  }, [open, docId, form]);

  async function save() {
    const v = await form.validateFields();
    setSaving(true);
    try {
      const { document_ids, inspected_on, ...rest } = v;
      const x = await api<Inspection>("/api/inspections", {
        method: "POST",
        json: { ...rest, document_id: document_ids[0], inspected_on: inspected_on ? (inspected_on as Dayjs).format("YYYY-MM-DD") : null, copy_last: !!v.copy_last },
      });
      message.success(`已建立 ${x.number}`);
      onCreated(x);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal title="新增檢驗單" open={open} width={680} onOk={save} okText="建立" confirmLoading={saving} onCancel={onClose} destroyOnHidden>
      <Form form={form} layout="vertical" data-testid="qc-new-form">
        <Form.Item name="document_ids" label="零件或組立" rules={[{ required: true, type: "array", min: 1, message: "請選擇文件" }]}>
          <DocPicker maxCount={1} />
        </Form.Item>
        <Row gutter={12}>
          <Col span={12}>
            <Form.Item name="version_id" label="版次" extra="預設最新發行版">
              <Select
                data-testid="qc-version"
                options={versions.map((v) => ({ value: v.id, label: `${v.revision} 版${v.released_at ? "（已發行）" : "（未發行）"}` }))}
              />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="kind" label="種類">
              <Radio.Group optionType="button" options={Object.entries(QC_KINDS).map(([value, label]) => ({ value, label }))} />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="supplier" label="加工廠／協力廠">
              <AutoComplete
                data-testid="qc-supplier"
                options={suppliers.map((s) => ({ value: s }))}
                filterOption={(input, o) => (o?.value ?? "").toString().includes(input)}
                placeholder="例：大成機械"
              />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="lot_no" label="批號">
              <Input maxLength={64} />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="quantity" label="批量">
              <InputNumber min={0} style={{ width: "100%" }} />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="sample_size" label="抽樣數" rules={[{ required: true }]}>
              <InputNumber min={1} max={10} style={{ width: "100%" }} data-testid="qc-sample-size" />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="inspected_on" label="檢驗日期">
              <DatePicker style={{ width: "100%" }} />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="inspector_id" label="檢驗人" extra="空白時是你">
              <Select allowClear showSearch optionFilterProp="label" options={users.map((u) => ({ value: u.id, label: u.display_name }))} />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="copy_last" valuePropName="checked" label=" ">
              <Checkbox disabled={!hasTemplate} data-testid="qc-copy-last">
                帶入上一次的檢驗項目
              </Checkbox>
            </Form.Item>
          </Col>
        </Row>
      </Form>
    </Modal>
  );
}

/** 完成檢驗：結果預設依判定，特採或不合格時判定說明必填。 */
export function InspectionCompleteModal({ x, open, onClose, onDone }: { x: Inspection; open: boolean; onClose: () => void; onDone: (x: Inspection) => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [saving, setSaving] = useState(false);
  const result: QcResult | undefined = Form.useWatch("result", form);
  const ng = x.summary.ng;

  useEffect(() => {
    if (open) form.setFieldsValue({ result: ng ? "fail" : "pass", disposition: "" });
  }, [open, ng, form]);

  async function save() {
    const v = await form.validateFields();
    setSaving(true);
    try {
      const r = await api<Inspection>(`/api/inspections/${x.id}/complete`, { method: "POST", json: v });
      message.success(`${x.number} 已完成：${QC_RESULT[v.result as QcResult].label}`);
      onDone(r);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal title={`完成檢驗 ${x.number}`} open={open} onOk={save} okText="完成" confirmLoading={saving} onCancel={onClose} destroyOnHidden>
      <Alert
        style={{ marginBottom: 12 }}
        type={ng ? "error" : "success"}
        showIcon
        message={ng ? `${x.summary.total} 項中有 ${ng} 項 NG` : `${x.summary.total} 項全部 OK`}
      />
      <Form form={form} layout="vertical" data-testid="qc-complete-form">
        <Form.Item name="result" label="判定結果">
          <Radio.Group
            options={(Object.keys(QC_RESULT) as QcResult[]).map((k) => ({ value: k, label: QC_RESULT[k].label, disabled: k === "pass" && ng > 0 }))}
          />
        </Form.Item>
        <Form.Item
          name="disposition"
          label="判定說明"
          rules={[{ required: result !== "pass", whitespace: true, message: "特採或不合格時請填寫判定說明" }]}
        >
          <Input.TextArea autoSize={{ minRows: 3, maxRows: 8 }} placeholder="例：軸徑偏小 0.01 mm，加工廠研磨量過多；本批退回重製" />
        </Form.Item>
        {result !== "pass" && (
          <Typography.Text type="secondary">完成後會通知文件建立人與發行人，並可轉成 ECR 或設計經驗。</Typography.Text>
        )}
      </Form>
    </Modal>
  );
}
