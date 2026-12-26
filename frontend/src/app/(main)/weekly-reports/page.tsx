"use client";

import { FilePdfOutlined, FileWordOutlined, ReloadOutlined, SettingOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Checkbox, Col, Empty, Form, Grid, Input, List, Modal, Popconfirm, Row, Select, Space, Spin, Switch, Table, Tag, TimePicker, Typography } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import { api, authUrl, TASK_STATUS, type WeeklyConfig, type WeeklyItem, type WeeklyList, type WeeklyReport } from "@/lib/api";
import { can, useCurrentUser } from "@/lib/session";

const DAYS = ["一", "二", "三", "四", "五", "六", "日"];
const pct = (v: number | null) => (v === null ? "—" : `${Math.round(v * 100)}%`);
const md = (d: string | null) => (d ? dayjs(d).format("M/D") : "—");

function Note({ label, value, editable, onSave, testid }: { label: string; value: string; editable: boolean; onSave: (v: string) => Promise<void>; testid: string }) {
  const [text, setText] = useState(value);
  const [saving, setSaving] = useState(false);
  useEffect(() => setText(value), [value]);
  if (!editable && !value) return null;
  return (
    <div>
      <Typography.Text strong>{label}</Typography.Text>
      {editable ? (
        <Space direction="vertical" style={{ width: "100%", marginTop: 4 }}>
          <Input.TextArea value={text} onChange={(e) => setText(e.target.value)} autoSize={{ minRows: 2 }} maxLength={10000} data-testid={testid} />
          {text !== value && (
            <Button size="small" type="primary" loading={saving} data-testid={`${testid}-save`}
              onClick={async () => {
                setSaving(true);
                await onSave(text);
                setSaving(false);
              }}>
              儲存{label}
            </Button>
          )}
        </Space>
      ) : (
        <div style={{ whiteSpace: "pre-line" }}>{value}</div>
      )}
    </div>
  );
}

function Items({ title, rows, dept, last, render, empty }: {
  title: string; rows: WeeklyItem[]; dept: boolean; last: string; render: (i: WeeklyItem) => React.ReactNode; empty: string;
}) {
  return (
    <div>
      <Typography.Title level={5}>{`${title}（${rows.length}）`}</Typography.Title>
      {rows.length === 0 ? (
        <Typography.Text type="secondary">{empty}</Typography.Text>
      ) : (
        <Table<WeeklyItem> size="small" rowKey={(i) => `${i.kind}-${i.id}`} dataSource={rows} scroll={{ x: 520 }}
          pagination={{ pageSize: 15, hideOnSinglePage: true, size: "small" }}
          columns={[
            { title: "專案", width: 100, render: (_, i) => i.project || "—" },
            { title: "工作", render: (_, i) => <Link href={i.kind === "task" ? `/tasks?task=${i.id}` : `/projects/${i.project_id}?tab=deliverables`}>{i.title}</Link> },
            ...(dept ? [{ title: "負責人", width: 90, render: (_: unknown, i: WeeklyItem) => i.owner || "—" }] : []),
            { title: "完成日", width: 70, render: (_, i) => md(i.due_date) },
            { title: last, width: 160, render: (_, i) => render(i) },
          ]} />
      )}
    </div>
  );
}

function ConfigModal({ open, config, onClose, onSaved }: { open: boolean; config: WeeklyConfig; onClose: () => void; onSaved: () => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm<{ enabled: boolean; weekday: number; time: Dayjs }>();
  async function save() {
    const v = await form.validateFields().catch(() => null);
    if (!v) return;
    try {
      await api("/api/weekly-reports/config", { method: "PUT", json: { ...v, time: v.time.format("HH:mm") } });
      message.success("已儲存，從下一次開始適用");
      onSaved();
      onClose();
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  return (
    <Modal title="自動產生設定" open={open} onOk={save} onCancel={onClose} okText="儲存" destroyOnClose>
      <Form form={form} layout="vertical" preserve={false} initialValues={{ ...config, time: dayjs(`2000-01-01T${config.time}`) }}>
        <Form.Item name="enabled" label="每週自動產生" valuePropName="checked">
          <Switch />
        </Form.Item>
        <Space>
          <Form.Item name="weekday" label="星期">
            <Select style={{ width: 100 }} options={DAYS.map((d, value) => ({ value, label: `星期${d}` }))} />
          </Form.Item>
          <Form.Item name="time" label="截止時間" rules={[{ required: true, message: "請選時間" }]}>
            <TimePicker format="HH:mm" minuteStep={10} needConfirm={false} />
          </Form.Item>
        </Space>
      </Form>
    </Modal>
  );
}

function Report({ r, manager, onChange, onDeleted }: { r: WeeklyReport; manager: boolean; onChange: (r: WeeklyReport) => void; onDeleted: () => void }) {
  const { message, modal } = App.useApp();
  const user = useCurrentUser();
  const wide = Grid.useBreakpoint().md;
  const d = r.data;
  const dept = r.user_id === null;
  const at = (t: string) => dayjs(t).format("YYYY-MM-DD HH:mm");

  async function act(path: string, init: { method: string; json?: unknown }, text: string) {
    try {
      onChange(await api<WeeklyReport>(`/api/weekly-reports/${r.id}/${path}`, init));
      message.success(text);
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  function finalize() {
    let all = true;
    modal.confirm({
      title: `將「${r.title}」定稿？`,
      content: (
        <Space direction="vertical">
          定稿後內容與說明都不能再改。
          {dept && (
            <Checkbox defaultChecked onChange={(e) => (all = e.target.checked)}>
              同一期的個人週報一起定稿
            </Checkbox>
          )}
        </Space>
      ),
      okText: "定稿",
      onOk: () => act("finalize", { method: "POST", json: { with_personal: dept && all } }, "已定稿"),
    });
  }
  const state = (i: WeeklyItem) => TASK_STATUS[i.status]?.label ?? i.status;
  const ongoing = (i: WeeklyItem) => (i.status === "done" ? "截止後才完成" : `${state(i)}${i.progress > 0 && i.progress < 1 ? ` ${pct(i.progress)}` : ""}`);

  return (
    <Card
      title={<Space>{r.title}<Tag color={r.status === "final" ? "green" : "orange"}>{r.status === "final" ? "已定稿" : "草稿"}</Tag></Space>}
      styles={{ body: wide ? undefined : { padding: 12 } }}
      extra={
        <Space wrap>
          <Button icon={<FileWordOutlined />} href={authUrl(`/api/weekly-reports/${r.id}/export?format=docx`)} data-testid="wr-docx">Word</Button>
          <Button icon={<FilePdfOutlined />} href={authUrl(`/api/weekly-reports/${r.id}/export?format=pdf`)} target="_blank">PDF</Button>
          {r.can_regenerate && (
            <Popconfirm title="用現在的資料重新產生？說明會保留。" onConfirm={() => act("regenerate", { method: "POST" }, "已重新產生")}>
              <Button icon={<ReloadOutlined />}>重新產生</Button>
            </Popconfirm>
          )}
          {r.can_finalize && (
            <Popconfirm title="刪除這份草稿？" okText="刪除" onConfirm={async () => {
              try {
                await api(`/api/weekly-reports/${r.id}`, { method: "DELETE" });
                onDeleted();
              } catch (e) {
                message.error((e as Error).message);
              }
            }}>
              <Button danger>刪除</Button>
            </Popconfirm>
          )}
          {r.can_finalize && <Button type="primary" onClick={finalize} data-testid="wr-finalize">定稿</Button>}
        </Space>
      }
    >
      <Space direction="vertical" size={16} style={{ width: "100%" }}>
        <Typography.Text type="secondary">
          {at(r.period_start)} ～ {at(r.cutoff)}
          {r.finalized_by && `　${r.finalized_by} 於 ${dayjs(r.finalized_at).format("YYYY-MM-DD")} 定稿`}
        </Typography.Text>
        {r.late && <Alert type="info" showIcon message={`實際產生時間 ${at(r.generated_at)}，進行中、逾期與卡住是這個時間的狀況。`} />}
        <Note label="主管補充" value={r.manager_note} editable={r.can_finalize} testid="wr-manager-note"
          onSave={(text) => act("note", { method: "PUT", json: { text, manager: true } }, "已儲存")} />
        <Note label="本人說明" value={r.note} editable={r.can_note} testid="wr-note"
          onSave={(text) => act("note", { method: "PUT", json: { text } }, "已儲存")} />

        <div>
          <Typography.Title level={5}>各專案進度</Typography.Title>
          {d.projects.length === 0 ? <Typography.Text type="secondary">沒有進行中的專案</Typography.Text> : (
            <Table size="small" rowKey="id" dataSource={d.projects} scroll={{ x: 640 }} pagination={{ pageSize: 15, hideOnSinglePage: true, size: "small" }}
              columns={[
                { title: "專案", render: (_, p) => <Link href={`/projects/${p.id}`}>{p.code} {p.name}</Link> },
                { title: "負責人", width: 90, render: (_, p) => p.owner || "—" },
                { title: "進度", width: 130, render: (_, p) => (p.before === null ? pct(p.progress) : `${pct(p.before)} → ${pct(p.progress)}`) },
                { title: "完成項數", width: 80, render: (_, p) => `${p.done}/${p.total}` },
                { title: "目前階段", width: 110, render: (_, p) => p.stage || "—" },
                { title: "預計完成", width: 80, render: (_, p) => md(p.expected_end) },
                { title: "逾期／卡住", width: 90, render: (_, p) => `${p.overdue}／${p.blocked}` },
              ]} />
          )}
        </div>
        <Items title="本週完成" rows={d.completed} dept={dept} last="完成情形" render={(i) => `${md(i.done_on)}${i.late ? "（逾期）" : ""}`} empty="本週沒有完成的工作" />
        {can(user, "documents") && (
          <div>
            <Typography.Title level={5}>{`本週發行的圖面（${d.released_total}）`}</Typography.Title>
            {d.released.length === 0 ? <Typography.Text type="secondary">本週沒有發行的圖面</Typography.Text> : (
              <Table size="small" rowKey={(x) => `${x.id}-${x.revision}`} dataSource={d.released} scroll={{ x: 520 }}
                pagination={{ pageSize: 15, hideOnSinglePage: true, size: "small" }}
                columns={[
                  { title: "圖號", width: 160, render: (_, x) => <Link href={`/documents/${x.id}`}>{x.number || "—"}</Link> },
                  { title: "名稱", dataIndex: "title" },
                  { title: "版次", width: 60, dataIndex: "revision" },
                  { title: "設計", width: 90, dataIndex: "by" },
                  { title: "發行日", width: 80, render: (_, x) => md(x.on) },
                ]} />
            )}
          </div>
        )}
        <Items title="卡住" rows={d.blocked} dept={dept} last="原因" render={(i) => i.blocked} empty="沒有卡住的工作" />
        <Items title="逾期" rows={d.overdue} dept={dept} last="狀況" render={(i) => `${state(i)}，逾期 ${i.overdue_days} 天`} empty="沒有逾期的工作" />
        <Items title="進行中" rows={d.ongoing} dept={dept} last="狀況" render={ongoing} empty="沒有進行中的工作" />
        <Items title="下週預定" rows={d.next} dept={dept} last="預定開始" render={(i) => md(i.start_date)} empty="下週沒有預定開始的工作" />
        {dept && manager && (
          <div>
            <Typography.Title level={5}>已核准加班</Typography.Title>
            {d.overtime.length === 0 ? <Typography.Text type="secondary">本週沒有已核准的加班</Typography.Text>
              : d.overtime.map((x) => `${x.name} ${x.hours} 小時`).join("、")}
          </div>
        )}
      </Space>
    </Card>
  );
}

function WeeklyReportsPage() {
  const { message } = App.useApp();
  const router = useRouter();
  const wanted = Number(useSearchParams().get("id")) || null;
  const [list, setList] = useState<WeeklyList | null>(null);
  const [report, setReport] = useState<WeeklyReport | null>(null);
  const [config, setConfig] = useState(false);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => {
    api<WeeklyList>("/api/weekly-reports").then(setList).catch((e) => message.error(e.message));
  }, [message]);
  useEffect(load, [load]);

  const id = wanted ?? list?.items[0]?.id ?? null;
  useEffect(() => {
    setReport(null);
    if (!id) return;
    let stale = false;
    api<WeeklyReport>(`/api/weekly-reports/${id}`)
      .then((r) => !stale && setReport(r))
      .catch((e) => message.error(e.message));
    return () => {
      stale = true;
    };
  }, [id, message]);

  if (!list) return <Spin />;
  const c = list.config;
  const cutoffs = Array.from(new Set(list.items.map((r) => r.cutoff)));

  async function generate() {
    setBusy(true);
    try {
      const r = await api<{ created: number; id: number }>("/api/weekly-reports/generate", { method: "POST" });
      message.success(`已產生 ${r.created} 份草稿`);
      load();
      router.replace(`/weekly-reports?id=${r.id}`);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Row gutter={[16, 16]}>
      <Col xs={24} lg={7} xl={6}>
        <Card size="small" title="週報" data-testid="wr-list" styles={{ body: { maxHeight: "70vh", overflow: "auto" } }}
          extra={list.can_manage && (
            <Space size={4}>
              <Button size="small" loading={busy} onClick={generate} data-testid="wr-generate">現在產生</Button>
              <Button size="small" icon={<SettingOutlined />} aria-label="自動產生設定" onClick={() => setConfig(true)} />
            </Space>
          )}>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {c.enabled ? `每週${DAYS[c.weekday]} ${c.time} 自動產生` : "自動產生已關閉"}
          </Typography.Text>
          {cutoffs.length === 0 && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="還沒有週報" />}
          {cutoffs.map((k) => (
            <List key={k} size="small" split={false} header={<strong>{dayjs(k).format("YYYY-MM-DD HH:mm")}</strong>}
              dataSource={list.items.filter((r) => r.cutoff === k)}
              renderItem={(r) => (
                <List.Item onClick={() => router.replace(`/weekly-reports?id=${r.id}`)}
                  style={{ cursor: "pointer", gap: 8, padding: "6px 8px", borderRadius: 6, background: r.id === id ? "#fff1e6" : undefined }}>
                  {r.title}
                  {r.status === "draft" && <Tag color="orange" style={{ marginInlineEnd: 0 }}>草稿</Tag>}
                </List.Item>
              )} />
          ))}
        </Card>
      </Col>
      <Col xs={24} lg={17} xl={18}>
        {report ? (
          <Report key={report.id} r={report} manager={list.is_manager} onChange={(r) => (setReport(r), load())}
            onDeleted={() => (router.replace("/weekly-reports"), load())} />
        ) : id ? <Spin /> : <Card><Empty description="週報產生後會顯示在這裡，並通知本人與主管" /></Card>}
      </Col>
      <ConfigModal open={config} config={c} onClose={() => setConfig(false)} onSaved={load} />
    </Row>
  );
}

export default function Page() {
  return (
    <Suspense>
      <WeeklyReportsPage />
    </Suspense>
  );
}
