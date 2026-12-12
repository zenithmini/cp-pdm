"use client";

import { Button, DatePicker, Form, Input, InputNumber, Select, Space } from "antd";
import type { Dayjs } from "dayjs";
import type { Project, Recipient, User } from "@/lib/api";

export interface SubmittalFormValues {
  title: string;
  recipient_id: number;
  project_id?: number | null;
  reviewer_id: number;
  co_reviewer_ids?: number[];
  spec_ref?: string;
  description?: string;
  due_date?: Dayjs | null;
  review_days?: number;
}

export function submittalBody(v: SubmittalFormValues) {
  return { ...v, project_id: v.project_id ?? null, due_date: v.due_date ? v.due_date.format("YYYY-MM-DD") : null };
}

/** 送審項目欄位（新增與修改共用）。 */
export default function SubmittalFields({ projects, recipients, users, withCo = true, onNewRecipient }: {
  projects: Project[];
  recipients: Recipient[];
  users: User[];
  withCo?: boolean;
  onNewRecipient?: () => void;
}) {
  const staff = users.filter((u) => u.is_active && u.role !== "viewer");
  return (
    <>
      <Form.Item name="title" label="送審標題" rules={[{ required: true, message: "請填寫送審標題" }]}>
        <Input maxLength={255} placeholder="例如：輸送機馬達座製造圖" />
      </Form.Item>
      <Form.Item label="送審廠商" required>
        <Space.Compact style={{ width: "100%" }}>
          <Form.Item name="recipient_id" noStyle rules={[{ required: true, message: "請選擇廠商" }]}>
            <Select
              showSearch
              optionFilterProp="label"
              placeholder="從通訊錄選擇"
              options={recipients.filter((r) => r.is_active).map((r) => ({ value: r.id, label: r.email ? `${r.name}（${r.email}）` : r.name }))}
            />
          </Form.Item>
          {onNewRecipient && <Button onClick={onNewRecipient}>新增</Button>}
        </Space.Compact>
      </Form.Item>
      <Form.Item name="project_id" label="專案">
        <Select allowClear showSearch optionFilterProp="label" options={projects.map((p) => ({ value: p.id, label: `${p.code} ${p.name}` }))} />
      </Form.Item>
      <Form.Item name="reviewer_id" label="主審" rules={[{ required: true, message: "請指定主審" }]}>
        <Select showSearch optionFilterProp="label" options={staff.map((u) => ({ value: u.id, label: u.display_name }))} />
      </Form.Item>
      {withCo && (
        <Form.Item name="co_reviewer_ids" label="會簽同仁（提供意見，不決定結果）">
          <Select mode="multiple" allowClear showSearch optionFilterProp="label" options={users.filter((u) => u.is_active).map((u) => ({ value: u.id, label: u.display_name }))} />
        </Form.Item>
      )}
      <Form.Item name="spec_ref" label="依據（規範、圖號，選填）">
        <Input maxLength={255} />
      </Form.Item>
      <Space wrap>
        <Form.Item name="due_date" label="廠商應送日">
          <DatePicker />
        </Form.Item>
        <Form.Item name="review_days" label="審查天數">
          <InputNumber min={1} max={90} addonAfter="天" />
        </Form.Item>
      </Space>
      <Form.Item name="description" label="說明（廠商看得到）">
        <Input.TextArea rows={3} />
      </Form.Item>
    </>
  );
}

