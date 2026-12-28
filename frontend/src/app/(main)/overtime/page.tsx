"use client";

import { DownloadOutlined, LeftOutlined, PlusOutlined, PrinterOutlined, RightOutlined } from "@ant-design/icons";
import { App, Button, Card, Col, DatePicker, Form, Grid, Input, InputNumber, List, Modal, Popconfirm, Row, Segmented, Select, Space, Spin, Table, Tag, TimePicker, Typography } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import MonthGrid, { isOff } from "@/components/MonthGrid";
import ProjectSelect from "@/components/ProjectSelect";
import { api, authUrl, OVERTIME_STATUS, type Overtime, type OvertimeMonth, type Project, type TaskList, type WorkCalendar, type WorkTask } from "@/lib/api";
import { useCurrentUser } from "@/lib/session";

interface FormValues {
  user_id: number;
  date: Dayjs;
  start: Dayjs;
  end: Dayjs;
  break_minutes: number;
  project_id?: number | null;
  task_id?: number | null;
  content: string;
}
const clock = (t: string) => dayjs(`2000-01-01T${t}`);
const span = (o: Overtime) => `${o.start}～${o.end}${o.next_day ? "（次日）" : ""}`;
const shortDay = (d: string) => dayjs(d).format("M/D（dd）");

function EditModal({ editing, boss, people, onClose, onSaved }: {
  editing: Overtime | { date: string } | null;
  boss: boolean;
  people: { id: number; display_name: string }[];
  onClose: () => void;
  onSaved: (month: string) => void;
}) {
  const user = useCurrentUser();
  const { message } = App.useApp();
  const [form] = Form.useForm<FormValues>();
  const [projects, setProjects] = useState<Project[]>([]);
  const [tasks, setTasks] = useState<WorkTask[]>([]);
  const [saving, setSaving] = useState(false);
  const old = editing && "id" in editing ? editing : null;
  const v = Form.useWatch([], form) as Partial<FormValues> | undefined;
  const other = boss && v?.user_id !== undefined && v.user_id !== user.id;

  useEffect(() => {
    if (!editing) return;
    api<Project[]>("/api/projects").then(setProjects).catch(() => {});
    api<TaskList>("/api/tasks?scope=mine&closed_days=0").then((r) => setTasks(r.items)).catch(() => {});
    form.resetFields();
    form.setFieldsValue(
      old
        ? { user_id: old.user.id, date: dayjs(old.date), start: clock(old.start), end: clock(old.end), break_minutes: old.break_minutes,
            project_id: old.project?.id, task_id: old.task?.id, content: old.content }
        : { user_id: user.id, date: dayjs(editing.date), break_minutes: 0 },
    );
  }, [editing, old, form, user.id]);

  let hours: number | null = null;
  if (v?.start && v?.end) {
    let m = v.end.hour() * 60 + v.end.minute() - v.start.hour() * 60 - v.start.minute();
    if (m <= 0) m += 1440;
    hours = Math.round(((m - (v.break_minutes ?? 0)) / 60) * 100) / 100;
  }
  const nextDay = v?.start && v?.end && v.end.format("HH:mm") <= v.start.format("HH:mm");
  const options = [...tasks];
  if (old?.task && !options.some((t) => t.id === old.task!.id)) options.push({ ...old.task, project: old.project } as WorkTask);

  async function save() {
    const x = await form.validateFields().catch(() => null);
    if (!x) return;
    const json = { ...x, project_id: x.project_id ?? null, task_id: x.task_id ?? null, break_minutes: x.break_minutes ?? 0,
      date: x.date.format("YYYY-MM-DD"), start: x.start.format("HH:mm"), end: x.end.format("HH:mm") };
    setSaving(true);
    try {
      const o = await api<Overtime>(old ? `/api/overtime/${old.id}` : "/api/overtime", { method: old ? "PUT" : "POST", json });
      message.success(o.status === "approved" ? "已儲存並核准" : "已送出，等主管核准");
      onSaved(o.date.slice(0, 7));
      onClose();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }
  return (
    <Modal title={old ? "修改加班" : "新增加班"} open={!!editing} onOk={save} onCancel={onClose} confirmLoading={saving} destroyOnClose
      okText={other ? "儲存並核准" : "送出"} okButtonProps={{ "data-testid": "ot-save" } as never}>
      <Form form={form} layout="vertical">
        <Form.Item name="user_id" label="人員" hidden={!boss} rules={[{ required: true }]} extra={other ? "由主管安排的加班會直接核准" : undefined}>
          <Select disabled={!!old} showSearch optionFilterProp="label" data-testid="ot-user"
            onChange={() => form.setFieldValue("task_id", undefined)}
            options={(people.length ? people : [user]).map((p) => ({ value: p.id, label: p.display_name }))} />
        </Form.Item>
        <Row gutter={12}>
          <Col xs={24} sm={8}>
            <Form.Item name="date" label="日期" rules={[{ required: true, message: "請選日期" }]}>
              <DatePicker style={{ width: "100%" }} />
            </Form.Item>
          </Col>
          <Col xs={12} sm={8}>
            <Form.Item name="start" label="開始" rules={[{ required: true, message: "請選時間" }]}>
              <TimePicker format="HH:mm" minuteStep={10} needConfirm={false} style={{ width: "100%" }} data-testid="ot-start" />
            </Form.Item>
          </Col>
          <Col xs={12} sm={8}>
            <Form.Item name="end" label={nextDay ? "結束（次日）" : "結束"} rules={[{ required: true, message: "請選時間" }]}>
              <TimePicker format="HH:mm" minuteStep={10} needConfirm={false} style={{ width: "100%" }} data-testid="ot-end" />
            </Form.Item>
          </Col>
        </Row>
        <Form.Item name="break_minutes" label="休息" extra={hours === null ? undefined : `預計時數 ${hours} 小時`}>
          <InputNumber min={0} max={480} step={10} addonAfter="分鐘" style={{ width: 160 }} />
        </Form.Item>
        <Form.Item name="content" label="工作內容" rules={[{ required: true, whitespace: true, message: "請填工作內容" }]}>
          <Input.TextArea rows={2} maxLength={2000} data-testid="ot-content" />
        </Form.Item>
        {!other && (
          <Form.Item name="task_id" label="工作（選填）">
            <Select allowClear showSearch optionFilterProp="label" options={options.map((t) => ({ value: t.id, label: t.title }))} />
          </Form.Item>
        )}
        {!v?.task_id && (
          <Form.Item name="project_id" label="專案（選填）">
            <ProjectSelect projects={projects} allowClear />
          </Form.Item>
        )}
      </Form>
    </Modal>
  );
}

function OvertimePage() {
  const { message } = App.useApp();
  const router = useRouter();
  const search = useSearchParams();
  const wide = Grid.useBreakpoint().md;
  const month = /^\d{4}-\d{2}$/.test(search.get("month") ?? "") ? search.get("month")! : dayjs().format("YYYY-MM");
  const [userId, setUserId] = useState<number | undefined>();
  const [status, setStatus] = useState(search.get("status") ?? "active");
  const [data, setData] = useState<OvertimeMonth | null>(null);
  const [cal, setCal] = useState<WorkCalendar | null>(null);
  const [people, setPeople] = useState<{ id: number; display_name: string }[]>([]);
  const [editing, setEditing] = useState<Overtime | { date: string } | null>(null);
  const [rejecting, setRejecting] = useState<Overtime | null>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const setMonth = (m: string) => router.replace(`/overtime?month=${m}`);

  const load = useCallback(() => {
    api<OvertimeMonth>(`/api/overtime?month=${month}${userId ? `&user_id=${userId}` : ""}`)
      .then(setData)
      .catch((e) => message.error(e.message));
    api<WorkCalendar>(`/api/work-calendar?month=${month}`).then(setCal).catch(() => {});
  }, [month, userId, message]);
  useEffect(load, [load]);
  const manager = !!data?.is_manager;
  useEffect(() => {
    if (manager) api<{ id: number; display_name: string }[]>("/api/tasks/assignees").then(setPeople).catch(() => {});
  }, [manager]);

  const special = useMemo(() => new Map(cal?.days.map((d) => [d.day, d.kind])), [cal]);
  if (!data) return <Spin />;
  const live = data.items.filter((o) => o.status === "pending" || o.status === "approved");
  const rows = status === "active" ? live : status === "all" ? data.items : status === "pending" ? data.pending : data.items.filter((o) => o.status === status);
  const q = `month=${month}${userId ? `&user_id=${userId}` : ""}`;

  async function decide(o: Overtime, action: "approve" | "reject" | "cancel", text = "") {
    setBusy(true);
    try {
      await api(`/api/overtime/${o.id}/decide`, { method: "POST", json: { action, reason: text } });
      message.success({ approve: "已核准", reject: "已退回", cancel: "已取消" }[action]);
      setRejecting(null);
      load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const actions = (o: Overtime) => (
    <Space size={4} wrap>
      {o.can_decide && (
        <>
          <Button size="small" type="primary" loading={busy} onClick={() => decide(o, "approve")}>
            核准
          </Button>
          <Button size="small" onClick={() => (setReason(""), setRejecting(o))}>
            退回
          </Button>
        </>
      )}
      {o.can_edit && (
        <>
          <Button size="small" type="link" onClick={() => setEditing(o)}>
            修改
          </Button>
          <Popconfirm title="取消這筆加班？" okText="取消加班" cancelText="保留" onConfirm={() => decide(o, "cancel")}>
            <Button size="small" type="link" danger>
              取消
            </Button>
          </Popconfirm>
        </>
      )}
    </Space>
  );
  const statusTag = (o: Overtime) => (
    <Space direction="vertical" size={0}>
      <Tag color={OVERTIME_STATUS[o.status].color}>{OVERTIME_STATUS[o.status].label}</Tag>
      {o.reject_reason && <Typography.Text type="secondary" style={{ fontSize: 12 }}>{o.reject_reason}</Typography.Text>}
    </Space>
  );
  const work = (o: Overtime) => (
    <>
      {o.content}
      {(o.project || o.task) && (
        <Typography.Text type="secondary" style={{ fontSize: 12, display: "block" }}>
          {[o.project?.code, o.task?.title].filter(Boolean).join("　")}
        </Typography.Text>
      )}
    </>
  );

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card
        title={
          <Space wrap>
            <Button icon={<LeftOutlined />} aria-label="上個月" onClick={() => setMonth(dayjs(`${month}-01`).subtract(1, "month").format("YYYY-MM"))} />
            <DatePicker picker="month" allowClear={false} value={dayjs(`${month}-01`)} onChange={(d) => d && setMonth(d.format("YYYY-MM"))} />
            <Button icon={<RightOutlined />} aria-label="下個月" onClick={() => setMonth(dayjs(`${month}-01`).add(1, "month").format("YYYY-MM"))} />
            {manager && (
              <Select allowClear showSearch optionFilterProp="label" placeholder="全部人員" style={{ width: 140 }} value={userId} onChange={setUserId}
                options={people.map((p) => ({ value: p.id, label: p.display_name }))} />
            )}
          </Space>
        }
        styles={{ body: wide ? undefined : { display: "none" } }}
        extra={
          <Space wrap>
            <Button icon={<PrinterOutlined />} href={authUrl(`/api/overtime/export?${q}&format=pdf`)} target="_blank" data-testid="ot-pdf">
              列印月表
            </Button>
            <Button icon={<DownloadOutlined />} href={authUrl(`/api/overtime/export?${q}`)}>
              Excel
            </Button>
            <Button type="primary" icon={<PlusOutlined />} data-testid="ot-add"
              onClick={() => setEditing({ date: month === dayjs().format("YYYY-MM") ? dayjs().format("YYYY-MM-DD") : `${month}-01` })}>
              新增加班
            </Button>
          </Space>
        }
      >
        {wide && (
          <MonthGrid
            month={month}
            off={(d) => isOff(d, special.get(d))}
            onPick={(d) => setEditing({ date: d })}
            render={(d) => {
              const day = live.filter((o) => o.date === d);
              return (
                <div style={{ fontSize: 12, lineHeight: 1.6 }}>
                  {day.slice(0, 3).map((o) => (
                    <div key={o.id} title={`${o.user.display_name} ${span(o)} ${o.content}`} style={{ whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                      {manager && !userId ? `${o.user.display_name} ` : ""}
                      {o.start}～{o.end}
                      {o.status === "pending" && <span style={{ color: "#ad4e00" }}> 待核准</span>}
                    </div>
                  ))}
                  {day.length > 3 && <div>另 {day.length - 3} 筆</div>}
                </div>
              );
            }}
          />
        )}
      </Card>

      <Card size="small" title="加班明細" data-testid="ot-list"
        extra={
          <Segmented value={status} onChange={(v) => setStatus(v as string)}
            options={[{ value: "active", label: "有效" }, { value: "pending", label: data.pending.length ? `待核准 ${data.pending.length}` : "待核准" }, { value: "rejected", label: "已退回" }, { value: "all", label: "全部" }]} />
        }>
        {wide ? (
          <Table<Overtime> size="small" rowKey="id" dataSource={rows} locale={{ emptyText: "沒有加班規劃" }} scroll={{ x: 860 }}
            pagination={{ pageSize: 20, hideOnSinglePage: true, size: "small" }}
            columns={[
              { title: "日期", width: 100, render: (_, o) => shortDay(o.date) },
              ...(manager ? [{ title: "人員", width: 90, render: (_: unknown, o: Overtime) => o.user.display_name }] : []),
              { title: "時段", width: 160, render: (_, o) => span(o) },
              { title: "時數", width: 60, align: "right" as const, dataIndex: "hours" },
              { title: "內容", render: (_, o) => work(o) },
              { title: "狀態", width: 130, render: (_, o) => statusTag(o) },
              { title: "", width: 230, render: (_, o) => actions(o) },
            ]} />
        ) : (
          <List dataSource={rows} locale={{ emptyText: "沒有加班規劃" }} renderItem={(o) => (
            <List.Item>
              <Space direction="vertical" size={4} style={{ width: "100%" }}>
                <Space wrap>
                  <strong>{shortDay(o.date)}</strong>
                  {manager && o.user.display_name}
                  {span(o)}
                  <span>{o.hours} 小時</span>
                </Space>
                <div>{work(o)}</div>
                <Space align="start" wrap>
                  {statusTag(o)}
                  {actions(o)}
                </Space>
              </Space>
            </List.Item>
          )} />
        )}
      </Card>

      <Card size="small" title="每人合計（小時）">
        <Table size="small" rowKey={(t) => t.user.id} dataSource={data.totals} pagination={false} locale={{ emptyText: "這個月沒有加班" }}
          columns={[
            { title: "人員", render: (_, t) => `${t.user.display_name}（${t.count} 筆）` },
            { title: "已核准", width: 72, align: "right", dataIndex: "approved" },
            { title: "待核准", width: 72, align: "right", dataIndex: "pending" },
          ]} />
        <Typography.Text type="secondary" style={{ fontSize: 12, display: "block", marginTop: 8 }}>
          時數是預計值，已扣休息時間；跨日整筆算在開始日的月份，退回與取消的不計。不代表實際出勤或加班費。
        </Typography.Text>
      </Card>

      <EditModal editing={editing} boss={data.can_decide} people={people} onClose={() => setEditing(null)}
        onSaved={(m) => (m === month ? load() : setMonth(m))} />
      <Modal title="退回加班" open={!!rejecting} okText="退回" onCancel={() => setRejecting(null)} confirmLoading={busy}
        okButtonProps={{ disabled: !reason.trim() }} onOk={() => rejecting && decide(rejecting, "reject", reason)}>
        <Input.TextArea rows={3} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="退回原因，會通知本人" />
      </Modal>
    </Space>
  );
}

export default function Page() {
  return (
    <Suspense>
      <OvertimePage />
    </Suspense>
  );
}
