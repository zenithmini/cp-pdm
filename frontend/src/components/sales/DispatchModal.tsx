"use client";

import { App, Button, Col, DatePicker, Form, Input, InputNumber, Modal, Row, Select, Space, Table, Tag, Typography } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import { useEffect, useState } from "react";
import ProjectSelect from "@/components/ProjectSelect";
import { api, LEAVE_PART, TASK_PRIORITY, type LeavePart, type Project, type TaskPriority } from "@/lib/api";
import type { SalesRequest } from "@/lib/sales";

interface Load {
  id: number;
  display_name: string;
  open: number;
  overdue: number;
  hours: number;
  last_due: string | null;
}
interface Values {
  owner_id: number;
  promised_on: Dayjs;
  reason?: string;
  hours?: number | null;
  priority: TaskPriority;
  project_id?: number | null;
  note?: string;
}

/** 設計主管派工：看組員手上的工作量選人，並回覆預計完成日。 */
export default function DispatchModal({ request, onClose, onDone }: { request: SalesRequest | null; onClose: () => void; onDone: (r: SalesRequest) => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm<Values>();
  const [people, setPeople] = useState<Load[] | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [more, setMore] = useState(false);
  const [busy, setBusy] = useState(false);
  const [away, setAway] = useState("");
  const owner = Form.useWatch("owner_id", form);
  const promised = Form.useWatch("promised_on", form)?.format("YYYY-MM-DD");
  const late = !!request && !!promised && promised > request.wanted_on;

  useEffect(() => {
    if (!request) return;
    form.resetFields();
    setMore(false);
    setAway("");
    const wanted = dayjs(request.wanted_on);
    form.setFieldsValue({ priority: "normal", promised_on: wanted.isBefore(dayjs(), "day") ? undefined : wanted });
    api<Load[]>("/api/sales-requests/workload").then(setPeople).catch((e) => message.error((e as Error).message));
    api<Project[]>("/api/projects").then(setProjects).catch(() => {});
  }, [request, form, message]);

  // 請假只提醒，不擋
  useEffect(() => {
    setAway("");
    if (!request || !owner || !promised) return;
    let stale = false;
    api<{ on_leave: boolean; days: { day: string; part: LeavePart }[]; due_off: boolean }>(
      `/api/leave/check?user_id=${owner}&start=${dayjs().format("YYYY-MM-DD")}&end=${promised}`,
    )
      .then((r) => {
        if (stale) return;
        const days = r.days.map((d) => `${dayjs(d.day).format("M/D")} ${LEAVE_PART[d.part]}`).join("、");
        setAway([r.on_leave ? `這段期間有請假${days ? `：${days}` : ""}` : "", r.due_off ? "預計完成日是放假日" : ""].filter(Boolean).join("；"));
      })
      .catch(() => {});
    return () => {
      stale = true;
    };
  }, [request, owner, promised]);

  async function save() {
    let v: Values;
    try {
      v = await form.validateFields();
    } catch {
      return;
    }
    setBusy(true);
    try {
      const r = await api<SalesRequest>(`/api/sales-requests/${request!.id}/dispatch`, {
        method: "POST",
        json: { ...v, promised_on: v.promised_on.format("YYYY-MM-DD"), reason: v.reason ?? "", note: v.note ?? "", project_id: v.project_id ?? null },
      });
      message.success(`已派給 ${r.assignee?.display_name}`);
      onDone(r);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      title={request ? `派工：${request.number} ${request.kind}` : "派工"}
      open={!!request}
      onCancel={onClose}
      onOk={save}
      okText="派工"
      confirmLoading={busy}
      okButtonProps={{ "data-testid": "sr-dispatch-ok" } as never}
      width={640}
      destroyOnClose
    >
      <Form form={form} layout="vertical">
        <Form.Item name="owner_id" label="負責組員" rules={[{ required: true, message: "請選負責組員" }]} valuePropName="selected">
          <PeopleTable rows={people} />
        </Form.Item>
        <Row gutter={12}>
          <Col xs={24} sm={12}>
            <Form.Item
              name="promised_on"
              label="預計完成日"
              rules={[{ required: true, message: "請填預計完成日" }]}
              extra={request ? `業務希望 ${request.wanted_on}` : undefined}
            >
              <DatePicker id="sr-promised" style={{ width: "100%" }} disabledDate={(d) => d.isBefore(dayjs(), "day")} />
            </Form.Item>
          </Col>
          <Col xs={24} sm={12}>
            <Form.Item name="hours" label="預估工時（選填）">
              <InputNumber min={0} max={10000} step={1} style={{ width: "100%" }} addonAfter="小時" />
            </Form.Item>
          </Col>
        </Row>
        {away && (
          <Typography.Paragraph type="warning" data-testid="sr-away">
            {away}
          </Typography.Paragraph>
        )}
        {late && (
          <Form.Item name="reason" label="比業務希望的日期晚，請寫原因" rules={[{ required: true, whitespace: true, message: "請寫原因，業務會看到" }]}>
            <Input id="sr-reason" maxLength={500} placeholder="例如：先完成永進的組立圖" />
          </Form.Item>
        )}
        {more ? (
          <>
            <Row gutter={12}>
              <Col xs={24} sm={16}>
                <Form.Item name="project_id" label="專案">
                  <ProjectSelect projects={projects} allowClear placeholder="不屬於專案就留空" />
                </Form.Item>
              </Col>
              <Col xs={24} sm={8}>
                <Form.Item name="priority" label="優先度">
                  <Select options={Object.entries(TASK_PRIORITY).map(([value, label]) => ({ value, label }))} />
                </Form.Item>
              </Col>
            </Row>
            <Form.Item name="note" label="給組員的交代事項" extra="業務看不到">
              <Input.TextArea rows={2} maxLength={2000} />
            </Form.Item>
          </>
        ) : (
          <Button type="link" style={{ padding: 0 }} onClick={() => setMore(true)}>
            更多選項（專案、優先度、交代事項）
          </Button>
        )}
      </Form>
    </Modal>
  );
}

function PeopleTable({ rows, selected, onChange }: { rows: Load[] | null; selected?: number; onChange?: (id: number) => void }) {
  return (
    <Table<Load>
      rowKey="id"
      size="small"
      loading={!rows}
      dataSource={rows ?? []}
      pagination={false}
      scroll={{ y: 220 }}
      locale={{ emptyText: "沒有可以派工的組員" }}
      rowSelection={{ type: "radio", selectedRowKeys: selected ? [selected] : [], onChange: (k) => onChange?.(k[0] as number) }}
      onRow={(r) => ({ onClick: () => onChange?.(r.id), style: { cursor: "pointer" }, "data-testid": `sr-owner-${r.display_name}` }) as never}
      columns={[
        { title: "組員", dataIndex: "display_name" },
        {
          title: "手上的工作",
          render: (_, r) => (
            <Space size={4} wrap>
              {r.open ? `${r.open} 項，約 ${Math.round(r.hours)} 小時` : "沒有"}
              {r.overdue > 0 && <Tag color="red">逾期 {r.overdue}</Tag>}
            </Space>
          ),
        },
        { title: "排到", width: 110, render: (_, r) => r.last_due ?? "—" },
      ]}
    />
  );
}
