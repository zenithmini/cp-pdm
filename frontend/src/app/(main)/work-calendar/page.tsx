"use client";

import { DeleteOutlined, LeftOutlined, PlusOutlined, RightOutlined, UploadOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, DatePicker, Form, Grid, Input, Modal, Popconfirm, Radio, Select, Space, Spin, Table, Tag, Typography, Upload } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import { useCallback, useEffect, useMemo, useState } from "react";
import MonthGrid, { isOff } from "@/components/MonthGrid";
import { api, apiForm, LEAVE_PART, type CalendarException, type CalendarImport, type LeavePart, type WorkCalendar } from "@/lib/api";
import { useCurrentUser } from "@/lib/session";

const KIND = { holiday: { label: "放假", color: "red" }, workday: { label: "補班", color: "blue" } } as const;

/** 匯入辦公日曆：先預覽再寫入。 */
function ImportModal({ open, onClose, onDone }: { open: boolean; onClose: () => void; onDone: () => void }) {
  const { message } = App.useApp();
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<CalendarImport | null>(null);
  const [busy, setBusy] = useState(false);

  async function send(f: File, save: boolean) {
    const body = new FormData();
    body.append("file", f);
    setBusy(true);
    try {
      const r = await apiForm<CalendarImport>(`/api/work-calendar/import?save=${save}`, body);
      if (save) {
        message.success(`已匯入 ${r.years.join("、")} 年`);
        onDone();
        onClose();
      } else {
        setFile(f);
        setPreview(r);
      }
    } catch (e) {
      setPreview(null);
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal
      title="匯入國定假日"
      open={open}
      onCancel={onClose}
      onOk={() => file && send(file, true)}
      okText="寫入行事曆"
      okButtonProps={{ disabled: !preview, "data-testid": "cal-import-save" } as never}
      confirmLoading={busy}
      afterClose={() => {
        setFile(null);
        setPreview(null);
      }}
      destroyOnClose
    >
      <Space direction="vertical" size={12} style={{ width: "100%" }}>
        <Typography.Text>
          到「政府資料開放平臺」搜尋「政府行政機關辦公日曆表」，下載該年度的 CSV 原始檔後上傳。只會取代檔案裡有的年度。
        </Typography.Text>
        <Upload accept=".csv" maxCount={1} showUploadList={false} beforeUpload={(f) => (send(f, false), false)}>
          <Button icon={<UploadOutlined />} loading={busy}>
            {file ? file.name : "選擇 CSV"}
          </Button>
        </Upload>
        {preview?.warnings.map((w) => <Alert key={w} type="warning" showIcon message={w} />)}
        {preview && (
          <Table<CalendarException>
            size="small"
            rowKey="day"
            dataSource={preview.days}
            pagination={{ pageSize: 8, size: "small", hideOnSinglePage: true }}
            title={() => `${preview.years.join("、")} 年：平日放假 ${preview.days.filter((d) => d.kind === "holiday").length} 天，補班 ${preview.days.filter((d) => d.kind === "workday").length} 天`}
            columns={[
              { title: "日期", dataIndex: "day", width: 110 },
              { title: "", width: 70, render: (_, d) => <Tag color={KIND[d.kind].color}>{KIND[d.kind].label}</Tag> },
              { title: "名稱", dataIndex: "name" },
            ]}
          />
        )}
      </Space>
    </Modal>
  );
}

export default function WorkCalendarPage() {
  const user = useCurrentUser();
  const { message } = App.useApp();
  const wide = Grid.useBreakpoint().md;
  const [month, setMonth] = useState(dayjs().format("YYYY-MM"));
  const [data, setData] = useState<WorkCalendar | null>(null);
  const [people, setPeople] = useState<{ id: number; display_name: string }[]>([]);
  const [leaving, setLeaving] = useState(false);
  const [importing, setImporting] = useState(false);
  const [editDay, setEditDay] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [form] = Form.useForm<{ user_id: number; range: [Dayjs, Dayjs]; part: LeavePart }>();
  const [dayForm] = Form.useForm<{ off: boolean; name: string }>();

  const load = useCallback(() => {
    api<WorkCalendar>(`/api/work-calendar?month=${month}`)
      .then(setData)
      .catch((e) => message.error(e.message));
  }, [month, message]);
  useEffect(load, [load]);
  const boss = data?.is_manager && (user.base_role ?? user.role) !== "viewer";
  useEffect(() => {
    if (boss) api<{ id: number; display_name: string }[]>("/api/tasks/assignees").then(setPeople).catch(() => {});
  }, [boss]);

  const special = useMemo(() => new Map(data?.days.map((d) => [d.day, d])), [data]);
  if (!data) return <Spin />;
  const year = Number(month.slice(0, 4));

  async function run(fn: () => Promise<unknown>, text: string) {
    setSaving(true);
    try {
      await fn();
      message.success(text);
      load();
      return true;
    } catch (e) {
      message.error((e as Error).message);
      return false;
    } finally {
      setSaving(false);
    }
  }
  async function saveLeave() {
    const v = await form.validateFields().catch(() => null);
    if (!v) return;
    const json = { user_id: v.user_id, start: v.range[0].format("YYYY-MM-DD"), end: v.range[1].format("YYYY-MM-DD"), part: v.part };
    if (await run(() => api("/api/leave", { method: "POST", json }), "已登記")) setLeaving(false);
  }
  async function saveDay() {
    const v = dayForm.getFieldsValue();
    if (await run(() => api("/api/work-calendar/days", { method: "PUT", json: { day: editDay, off: v.off, name: v.name ?? "" } }), "已儲存")) setEditDay(null);
  }

  const addLeave = (
    <Button
      type="primary"
      icon={<PlusOutlined />}
      data-testid="leave-add"
      onClick={() => {
        form.setFieldsValue({ user_id: user.id, part: "full", range: undefined });
        setLeaving(true);
      }}
    >
      登記請假日期
    </Button>
  );

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      {!data.years.includes(year) && (
        <Alert
          type="warning"
          showIcon
          message={`${year} 年還沒匯入國定假日，排程與可用時數只會扣掉週末。`}
          action={data.can_edit_calendar ? <Button size="small" onClick={() => setImporting(true)}>匯入</Button> : undefined}
          description={data.can_edit_calendar ? undefined : "請管理員匯入當年度的辦公日曆。"}
        />
      )}
      <Card
        title={
          <Space>
            <Button icon={<LeftOutlined />} aria-label="上個月" onClick={() => setMonth(dayjs(`${month}-01`).subtract(1, "month").format("YYYY-MM"))} />
            <DatePicker picker="month" allowClear={false} style={{ width: 130 }} value={dayjs(`${month}-01`)} onChange={(d) => d && setMonth(d.format("YYYY-MM"))} />
            <Button icon={<RightOutlined />} aria-label="下個月" onClick={() => setMonth(dayjs(`${month}-01`).add(1, "month").format("YYYY-MM"))} />
          </Space>
        }
        styles={{ body: wide ? undefined : { padding: 8 } }}
        extra={
          <Space wrap>
            {data.can_edit_calendar && (
              <Button icon={<UploadOutlined />} onClick={() => setImporting(true)} data-testid="cal-import">
                匯入國定假日
              </Button>
            )}
            {wide && addLeave}
          </Space>
        }
      >
        {!wide && <div style={{ marginBottom: 8 }}>{addLeave}</div>}
        <MonthGrid
          month={month}
          minHeight={wide ? 92 : 64}
          off={(d) => isOff(d, special.get(d)?.kind)}
          onPick={
            data.can_edit_calendar
              ? (d) => {
                  dayForm.setFieldsValue({ off: isOff(d, special.get(d)?.kind), name: special.get(d)?.name ?? "" });
                  setEditDay(d);
                }
              : undefined
          }
          render={(d) => {
            const x = special.get(d);
            const rows = data.leave.filter((l) => l.day === d);
            const shown = rows.slice(0, 3);
            return (
              <div style={{ fontSize: 12, lineHeight: 1.5, overflowWrap: "anywhere" }}>
                {x && <div style={{ color: x.kind === "holiday" ? "#cf1322" : "#0958d9" }}>{(wide && x.name) || KIND[x.kind].label}</div>}
                {wide ? (
                  <>
                    {shown.map((l) => (
                      <div key={l.id}>
                        {l.user.display_name} 請假{l.part === "full" ? "" : `（${LEAVE_PART[l.part]}）`}
                      </div>
                    ))}
                    {rows.length > 3 && <div>另 {rows.length - 3} 人</div>}
                  </>
                ) : (
                  rows.length > 0 && <div>{data.is_manager ? `假 ${rows.length}` : "請假"}</div>
                )}
              </div>
            );
          }}
        />
        <Typography.Text type="secondary" style={{ fontSize: 12, display: "block", marginTop: 8 }}>
          灰底是放假日。請假只記日期，用來計算可用時數與派工提醒，正式請假請走公司流程。{data.is_manager ? "" : "這裡只顯示自己的請假。"}
          {data.can_edit_calendar && "點日期可以設定放假或補班。"}
        </Typography.Text>
      </Card>
      <Card size="small" title={`${month} 請假日期`}>
        <Table
          size="small"
          rowKey="id"
          dataSource={data.leave}
          locale={{ emptyText: "這個月沒有登記請假" }}
          pagination={{ pageSize: 15, hideOnSinglePage: true, size: "small" }}
          columns={[
            { title: "日期", width: 104, render: (_, l) => dayjs(l.day).format("M/D（dd）") },
            { title: "人員", render: (_, l) => l.user.display_name },
            { title: "時段", width: 60, render: (_, l) => LEAVE_PART[l.part] },
            {
              title: "",
              width: 50,
              render: (_, l) =>
                (l.user.id === user.id || boss) && (
                  <Popconfirm title="刪除這天的請假？" onConfirm={() => run(() => api(`/api/leave/${l.id}`, { method: "DELETE" }), "已刪除")}>
                    <Button type="text" size="small" icon={<DeleteOutlined />} aria-label="刪除" />
                  </Popconfirm>
                ),
            },
          ]}
        />
      </Card>

      <Modal title="登記請假日期" open={leaving} onOk={saveLeave} onCancel={() => setLeaving(false)} okText="儲存" confirmLoading={saving} forceRender
        okButtonProps={{ "data-testid": "leave-save" } as never}>
        <Form form={form} layout="vertical">
          <Form.Item name="user_id" label="人員" hidden={!boss} rules={[{ required: true, message: "請選人員" }]}>
            <Select showSearch optionFilterProp="label" options={(people.length ? people : [user]).map((p) => ({ value: p.id, label: p.display_name }))} />
          </Form.Item>
          <Form.Item name="range" label="日期" rules={[{ required: true, message: "請選日期" }]} extra="只請一天就選同一天兩次；放假日會自動略過">
            <DatePicker.RangePicker style={{ width: "100%" }} data-testid="leave-range" />
          </Form.Item>
          <Form.Item name="part" label="時段">
            <Radio.Group options={Object.entries(LEAVE_PART).map(([value, label]) => ({ value, label }))} />
          </Form.Item>
        </Form>
      </Modal>
      <Modal title={`${editDay ?? ""} 設定`} open={!!editDay} onOk={saveDay} onCancel={() => setEditDay(null)} okText="儲存" confirmLoading={saving} forceRender>
        <Form form={dayForm} layout="vertical">
          <Form.Item name="off" label="這一天">
            <Radio.Group options={[{ value: true, label: "放假" }, { value: false, label: "上班" }]} />
          </Form.Item>
          <Form.Item name="name" label="名稱（選填）">
            <Input maxLength={100} placeholder="例如 廠慶、颱風假" />
          </Form.Item>
        </Form>
      </Modal>
      <ImportModal open={importing} onClose={() => setImporting(false)} onDone={load} />
    </Space>
  );
}
