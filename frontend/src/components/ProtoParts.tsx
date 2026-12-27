"use client";

import { App, Checkbox, Col, DatePicker, Form, Input, Modal, Row, Table, Typography } from "antd";
import { useEffect, useState } from "react";
import DocPicker from "@/components/DocPicker";
import { ProtoStatusTag, SeverityTag } from "@/components/ProtoIssueDrawer";
import ProjectSelect from "@/components/ProjectSelect";
import { api, type Project, type ProtoBuild, type ProtoIssue } from "@/lib/api";

/** 新增試作（P51）。 */
export function BuildModal({ open, onClose, onSaved }: { open: boolean; onClose: () => void; onSaved: (b: ProtoBuild) => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [projects, setProjects] = useState<Project[]>([]);
  useEffect(() => {
    if (open) api<Project[]>("/api/projects").then(setProjects).catch(() => undefined);
  }, [open]);
  async function ok() {
    const v = await form.validateFields();
    try {
      const b = await api<ProtoBuild>("/api/prototypes", {
        method: "POST",
        json: {
          ...v,
          top_document_id: v.top_document_id?.[0] ?? null,
          start_date: v.start_date ? v.start_date.format("YYYY-MM-DD") : null,
        },
      });
      message.success(`已建立 ${b.code}`);
      onSaved(b);
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  return (
    <Modal title="新增試作" open={open} onOk={ok} onCancel={onClose} okButtonProps={{ "data-testid": "build-save" } as never} destroyOnHidden width={620}>
      <Form form={form} layout="vertical" preserve={false} initialValues={{ carry_over: true }}>
        <Row gutter={12}>
          <Col span={8}>
            <Form.Item name="code" label="代號" rules={[{ required: true, message: "請填寫代號" }]}>
              <Input placeholder="PT-01" maxLength={40} data-testid="build-code" />
            </Form.Item>
          </Col>
          <Col span={16}>
            <Form.Item name="name" label="名稱">
              <Input placeholder="第一台樣機" maxLength={200} data-testid="build-name" />
            </Form.Item>
          </Col>
          <Col span={24}>
            <Form.Item name="top_document_id" label="整機組立圖號（建立時凍結 BOM）">
              <DocPicker maxCount={1} />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="project_id" label="專案（空白時用組立的專案）">
              <ProjectSelect projects={projects} allowClear />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="start_date" label="開始日期">
              <DatePicker style={{ width: "100%" }} />
            </Form.Item>
          </Col>
          <Col span={24}>
            <Form.Item name="carry_over" valuePropName="checked">
              <Checkbox data-testid="build-carry">把同一整機前幾台「對策中」「待驗證」的問題排到這一台驗證</Checkbox>
            </Form.Item>
          </Col>
        </Row>
      </Form>
    </Modal>
  );
}

/** 試作問題表（P51）。 */
export function IssueTable({ rows, onOpen, showBuild = true, testid }: { rows: ProtoIssue[]; onOpen: (id: number) => void; showBuild?: boolean; testid?: string }) {
  return (
    <Table<ProtoIssue>
      rowKey="id"
      size="small"
      dataSource={rows}
      data-testid={testid}
      pagination={{ pageSize: 20, hideOnSinglePage: true }}
      onRow={(r) => ({ onClick: () => onOpen(r.id), style: { cursor: "pointer" } })}
      columns={[
        { title: "編號", dataIndex: "number", width: 120 },
        ...(showBuild ? [{ title: "試作", width: 70, render: (_: unknown, r: ProtoIssue) => r.build.code }] : []),
        { title: "嚴重度", width: 70, render: (_, r) => <SeverityTag s={r.severity} /> },
        { title: "分類", dataIndex: "category_label", width: 90 },
        { title: "標題", dataIndex: "title" },
        {
          title: "位置",
          width: 200,
          render: (_, r) => (
            <span>
              {r.bom_path && <Typography.Text type="secondary">{r.bom_path} </Typography.Text>}
              {r.document ? r.document.full_number : "—"}
            </span>
          ),
        },
        { title: "負責人", width: 90, render: (_, r) => r.assignee?.display_name ?? "—" },
        {
          title: "期限",
          width: 100,
          render: (_, r) => (r.due_date ? <Typography.Text type={r.overdue ? "danger" : undefined}>{r.due_date}</Typography.Text> : "—"),
        },
        { title: "狀態", width: 90, render: (_, r) => <ProtoStatusTag s={r.status} /> },
        { title: "ECR", width: 100, render: (_, r) => r.ecr?.number ?? "" },
      ]}
    />
  );
}

