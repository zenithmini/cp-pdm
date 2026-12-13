"use client";

import { App, Button, DatePicker, Descriptions, Drawer, Form, Input, InputNumber, Select, Space, Typography } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import Link from "next/link";
import { useEffect, useState } from "react";
import DocPicker from "@/components/DocPicker";
import { ApTag } from "@/components/FmeaTags";
import LessonFromSource from "@/components/LessonFromSource";
import { api, FMEA_ACTION_STATUS, fmeaAP, type DocRef, type Fmea, type FmeaRow, type User } from "@/lib/api";

interface Values {
  action: string;
  owner_id: number | null;
  due_date: Dayjs | null;
  action_status: string;
  action_taken: string;
  new_severity: number | null;
  new_occurrence: number | null;
  new_detection: number | null;
  document_ids: number[];
}

/** 一列失效模式的對策：建議對策、負責人、期限、狀態、採取措施與對策後重新評分。 */
export default function FmeaActionDrawer({
  fmea,
  row,
  editor,
  onClose,
  onSaved,
}: {
  fmea: Fmea;
  row: FmeaRow | null;
  editor: boolean;
  onClose: () => void;
  onSaved: (f: Fmea) => void;
}) {
  const { message } = App.useApp();
  const [form] = Form.useForm<Values>();
  const [users, setUsers] = useState<{ value: number; label: string }[]>([]);
  const [saving, setSaving] = useState(false);
  const status = Form.useWatch("action_status", form);
  const ns = Form.useWatch("new_severity", form);
  const no = Form.useWatch("new_occurrence", form);
  const nd = Form.useWatch("new_detection", form);

  useEffect(() => {
    if (!row) return;
    if (!users.length)
      api<User[]>("/api/users")
        .then((u) => setUsers(u.filter((x) => x.is_active).map((x) => ({ value: x.id, label: x.display_name }))))
        .catch(() => undefined);
    form.resetFields();
    form.setFieldsValue({
      action: row.action,
      owner_id: row.owner?.id ?? null,
      due_date: row.due_date ? dayjs(row.due_date) : null,
      action_status: row.action_status,
      action_taken: row.action_taken ?? "",
      new_severity: row.new_severity ?? null,
      new_occurrence: row.new_occurrence ?? null,
      new_detection: row.new_detection ?? null,
      document_ids: row.document ? [row.document.id] : [],
    });
  }, [row, form, users.length]);

  if (!row) return null;
  const anyNew = ns || no || nd;
  const newAp = anyNew ? fmeaAP(ns || row.severity, no || row.occurrence, nd || row.detection) : "";

  const save = async () => {
    const v = await form.validateFields();
    setSaving(true);
    try {
      const body: Record<string, unknown> = {
        action_status: v.action_status || "",
        action_taken: v.action_taken ?? "",
        new_severity: v.new_severity ?? null,
        new_occurrence: v.new_occurrence ?? null,
        new_detection: v.new_detection ?? null,
        document_id: v.document_ids?.[0] ?? null,
      };
      if (editor) Object.assign(body, { action: v.action ?? "", owner_id: v.owner_id ?? null, due_date: v.due_date ? v.due_date.format("YYYY-MM-DD") : null });
      const f = await api<Fmea>(`/api/fmeas/${fmea.id}/rows/${row.id}/action`, { method: "PUT", json: body });
      message.success("已更新對策");
      onSaved(f);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Drawer
      title="失效模式對策"
      open={!!row}
      width={560}
      onClose={onClose}
      destroyOnHidden
      extra={
        <Button type="primary" loading={saving} onClick={save} data-testid="fmea-action-save">
          儲存
        </Button>
      }
    >
      <Descriptions size="small" column={1} bordered style={{ marginBottom: 16 }}>
        <Descriptions.Item label="項目／功能">{row.item || "—"}</Descriptions.Item>
        <Descriptions.Item label="失效模式">{row.failure_mode}</Descriptions.Item>
        <Descriptions.Item label="原因">{row.cause || "—"}</Descriptions.Item>
        <Descriptions.Item label="評分">
          <Space>
            S {row.severity ?? "—"} ・ O {row.occurrence ?? "—"} ・ D {row.detection ?? "—"}
            <ApTag ap={fmeaAP(row.severity, row.occurrence, row.detection)} />
          </Space>
        </Descriptions.Item>
      </Descriptions>
      <Form form={form} layout="vertical" data-testid="fmea-action-form">
        <Form.Item name="action" label="建議對策" extra={editor ? undefined : "建議對策與負責人由分析建立人修改"}>
          <Input.TextArea rows={2} disabled={!editor} placeholder="例：鍵槽加 R0.4 圓角並做疲勞計算" data-testid="fmea-action-text" />
        </Form.Item>
        <Space style={{ display: "flex" }} align="start">
          <Form.Item name="owner_id" label="負責人" style={{ width: 200 }}>
            <Select allowClear showSearch optionFilterProp="label" options={users} disabled={!editor} data-testid="fmea-action-owner" />
          </Form.Item>
          <Form.Item name="due_date" label="期限">
            <DatePicker disabled={!editor} data-testid="fmea-action-due" />
          </Form.Item>
          <Form.Item name="action_status" label="狀態" style={{ width: 130 }}>
            <Select
              allowClear
              placeholder="未指定"
              options={Object.entries(FMEA_ACTION_STATUS).map(([value, s]) => ({ value, label: s.label }))}
              data-testid="fmea-action-status"
            />
          </Form.Item>
        </Space>
        <Form.Item
          name="action_taken"
          label={status === "cancelled" ? "不採取的原因" : "實際採取的措施"}
          rules={[{ required: status === "done" || status === "cancelled", whitespace: true, message: status === "cancelled" ? "請寫明不採取的原因" : "完成時請填寫採取的措施" }]}
        >
          <Input.TextArea rows={2} placeholder={status === "cancelled" ? "例：沿用已量產三年的同規格軸，無失效紀錄" : "例：已改 R0.4，疲勞安全係數 2.1"} data-testid="fmea-action-taken" />
        </Form.Item>
        <Typography.Text strong>對策後重新評分</Typography.Text>
        <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginBottom: 8 }}>
          留空的項目沿用原本的分數；通常對策會降低發生度 O 或偵測度 D。
        </Typography.Paragraph>
        <Space align="center" style={{ marginBottom: 16 }}>
          {(["new_severity", "new_occurrence", "new_detection"] as const).map((k, i) => (
            <Form.Item key={k} name={k} label={["新 S", "新 O", "新 D"][i]} style={{ marginBottom: 0 }}>
              <InputNumber min={1} max={10} precision={0} style={{ width: 70 }} data-testid={`fmea-${k}`} />
            </Form.Item>
          ))}
          <div style={{ paddingTop: 28 }}>
            對策後 AP <ApTag ap={newAp} testid="fmea-new-ap" />
          </div>
        </Space>
        <Form.Item name="document_ids" label="關聯文件（對策修改的零件圖、驗證的計算書等）">
          <DocPicker maxCount={1} initial={row.document ? [{ id: row.document.id, doc_number: row.document.full_number, title: row.document.title }] as unknown as DocRef[] : []} />
        </Form.Item>
      </Form>
      <Space direction="vertical">
        {row.inspection && (
          <span>
            檢驗單：<Link href={`/inspections/${row.inspection.id}`}>{row.inspection.number}</Link>
          </span>
        )}
        {row.lesson ? (
          <span>
            設計經驗：<Link href={`/lessons?q=${encodeURIComponent(row.lesson.number)}`}>{row.lesson.number}</Link> {row.lesson.title}
          </span>
        ) : (
          row.id && <LessonFromSource sourceType="fmea_row" sourceId={row.id} size="small" label="轉成設計經驗" />
        )}
      </Space>
    </Drawer>
  );
}
