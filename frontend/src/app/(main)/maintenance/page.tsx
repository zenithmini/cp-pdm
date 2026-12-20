"use client";

import {
  CloudDownloadOutlined,
  DownloadOutlined,
  EditOutlined,
  HistoryOutlined,
  PaperClipOutlined,
  PlusOutlined,
  RobotOutlined,
  SafetyOutlined,
  ThunderboltOutlined,
} from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  Col,
  DatePicker,
  Drawer,
  Empty,
  Form,
  Input,
  InputNumber,
  Modal,
  Radio,
  Row,
  Segmented,
  Select,
  Space,
  Statistic,
  Switch,
  Table,
  Tag,
  Timeline,
  Tooltip,
  Typography,
} from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { api, apiForm, authUrl, type MaintOverview, type MaintRun, type MaintState, type MaintTask, type User } from "@/lib/api";
import { fileFromClipboard, PasteZone, type PendingFile } from "@/lib/feedback";

const STATE_TAG: Record<MaintState, { color: string; label: string }> = {
  overdue: { color: "red", label: "逾期" },
  auto_failed: { color: "volcano", label: "自動檢查未通過" },
  due_soon: { color: "orange", label: "即將到期" },
  ok: { color: "default", label: "未到期" },
  unscheduled: { color: "default", label: "未排定" },
  inactive: { color: "default", label: "停用" },
};
const RUN_COLOR: Record<MaintRun["status"], string> = { done: "green", issue: "red", skipped: "default" };

function RunTag({ r }: { r: MaintRun }) {
  return (
    <Space size={2}>
      <Tag color={RUN_COLOR[r.status]}>{r.status_label}</Tag>
      {r.source === "auto" && (
        <Tag icon={<RobotOutlined />} color="blue">
          自動
        </Tag>
      )}
    </Space>
  );
}

function RecordModal({ task, onClose, onDone }: { task: MaintTask | null; onClose: () => void; onDone: () => void }) {
  const { message } = App.useApp();
  const [status, setStatus] = useState<MaintRun["status"]>("done");
  const [note, setNote] = useState("");
  const [files, setFiles] = useState<PendingFile[]>([]);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    setStatus("done");
    setNote("");
    setFiles([]);
  }, [task]);
  if (!task) return null;
  const save = async () => {
    if (status !== "done" && !note.trim()) {
      message.warning("有問題或略過時請填寫說明");
      return;
    }
    const fd = new FormData();
    fd.append("status", status);
    fd.append("note", note);
    if (files[0]) fd.append("file", files[0].file, files[0].file.name);
    setBusy(true);
    try {
      await apiForm(`/api/maintenance/${task.id}/runs`, fd);
      message.success("已記錄");
      onDone();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal open title={`記錄：${task.title}`} onCancel={onClose} onOk={save} okText="記錄" confirmLoading={busy} width={620} okButtonProps={{ "data-testid": "maint-save" } as never}>
      <Typography.Paragraph type="secondary" style={{ marginBottom: 8 }}>
        這次到期日 {task.next_due ?? "—"}
        {task.link && (
          <>
            　<Link href={task.link}>開啟相關頁面</Link>
          </>
        )}
      </Typography.Paragraph>
      <Card size="small" style={{ marginBottom: 12, background: "#fafafa" }}>
        <div>
          <b>步驟：</b>
          {task.steps || "—"}
        </div>
        <div style={{ marginTop: 4 }}>
          <b>預期：</b>
          {task.expected || "—"}
        </div>
      </Card>
      <PasteZone
        onFiles={(fs) => setFiles(fs.slice(0, 1))}
        onError={(m) => message.warning(m)}
      >
        <Form layout="vertical">
          <Form.Item label="結果">
            <Radio.Group value={status} onChange={(e) => setStatus(e.target.value)} data-testid="maint-status">
              <Radio.Button value="done">正常</Radio.Button>
              <Radio.Button value="issue">有問題</Radio.Button>
              <Radio.Button value="skipped">略過</Radio.Button>
            </Radio.Group>
          </Form.Item>
          <Form.Item label="說明" required={status !== "done"} extra="可以 Ctrl+V 貼上截圖">
            <Input.TextArea rows={4} value={note} onChange={(e) => setNote(e.target.value)} data-testid="maint-note" placeholder={status === "issue" ? "發生什麼問題、怎麼處理" : "例如花費時間、數字"} />
          </Form.Item>
          <Form.Item label="附件（圖片或 PDF，一個）">
            <Space wrap>
              <input
                type="file"
                accept="image/*,application/pdf"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) setFiles([fileFromClipboard(f)]);
                }}
              />
              {files[0] && (
                <Tag closable onClose={() => setFiles([])} data-testid="maint-file">
                  {files[0].file.type.startsWith("image/") && <img src={files[0].url} alt="" style={{ height: 32, marginRight: 6, verticalAlign: "middle" }} />}
                  {files[0].file.name}
                </Tag>
              )}
            </Space>
          </Form.Item>
        </Form>
      </PasteZone>
    </Modal>
  );
}

function HistoryDrawer({ id, onClose }: { id: number | null; onClose: () => void }) {
  const [t, setT] = useState<MaintTask | null>(null);
  useEffect(() => {
    setT(null);
    if (id) api<MaintTask>(`/api/maintenance/${id}`).then(setT).catch(() => {});
  }, [id]);
  return (
    <Drawer open={!!id} onClose={onClose} width={560} title={t ? `歷史：${t.title}` : "歷史"}>
      {!t ? null : t.history?.length ? (
        <Timeline
          data-testid="maint-history"
          items={t.history.map((r) => ({
            color: RUN_COLOR[r.status] === "default" ? "gray" : RUN_COLOR[r.status],
            children: (
              <>
                <Space size={6} wrap>
                  <RunTag r={r} />
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    {r.created_at && dayjs(r.created_at).format("YYYY-MM-DD HH:mm")}　{r.performed_by?.name ?? "系統"}　（到期 {r.due_on ?? "—"}）
                  </Typography.Text>
                </Space>
                {r.note && <div style={{ whiteSpace: "pre-wrap", marginTop: 4 }}>{r.note}</div>}
                {r.attachment && (
                  <div style={{ marginTop: 4 }}>
                    {r.attachment.type.startsWith("image/") ? (
                      <a href={authUrl(`/api/maintenance/runs/${r.id}/attachment`)} target="_blank" rel="noreferrer">
                        <img src={authUrl(`/api/maintenance/runs/${r.id}/attachment`)} alt={r.attachment.name} style={{ maxWidth: 240, maxHeight: 160, border: "1px solid #eee" }} />
                      </a>
                    ) : (
                      <a href={authUrl(`/api/maintenance/runs/${r.id}/attachment`)} target="_blank" rel="noreferrer">
                        <PaperClipOutlined /> {r.attachment.name}
                      </a>
                    )}
                  </div>
                )}
              </>
            ),
          }))}
        />
      ) : (
        <Empty description="還沒有紀錄" />
      )}
    </Drawer>
  );
}

function EditModal({
  task,
  ov,
  users,
  onClose,
  onDone,
}: {
  task: MaintTask | "new" | null;
  ov: MaintOverview | null;
  users: User[];
  onClose: () => void;
  onDone: () => void;
}) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  useEffect(() => {
    if (!task) return;
    if (task === "new") form.setFieldsValue({ title: "", frequency: "monthly", steps: "", expected: "", link: "", auto_check: "", assignee_id: null, backup_id: null, remind_days: 7, next_due: null, active: true });
    else
      form.setFieldsValue({
        ...task,
        assignee_id: task.assignee?.id ?? null,
        backup_id: task.backup?.id ?? null,
        next_due: task.next_due ? dayjs(task.next_due) : null,
      });
  }, [task, form]);
  if (!task || !ov) return null;
  const save = async () => {
    const v = await form.validateFields();
    const body = { ...v, next_due: v.next_due ? v.next_due.format("YYYY-MM-DD") : null, assignee_id: v.assignee_id ?? null, backup_id: v.backup_id ?? null };
    try {
      if (task === "new") await api("/api/maintenance", { method: "POST", json: body });
      else await api(`/api/maintenance/${task.id}`, { method: "PUT", json: body });
      message.success("已儲存");
      onDone();
    } catch (e) {
      message.error((e as Error).message);
    }
  };
  const userOpts = users.filter((u) => u.is_active && !u.pending_approval).map((u) => ({ value: u.id, label: `${u.display_name}（${u.username}）` }));
  return (
    <Modal open title={task === "new" ? "新增維護項目" : `編輯：${task.title}`} onCancel={onClose} onOk={save} okText="儲存" width={640} okButtonProps={{ "data-testid": "maint-edit-save" } as never}>
      <Form form={form} layout="vertical">
        <Form.Item name="title" label="項目" rules={[{ required: true, message: "請填項目名稱" }]}>
          <Input />
        </Form.Item>
        <Row gutter={12}>
          <Col span={8}>
            <Form.Item name="frequency" label="頻率">
              <Select options={Object.entries(ov.frequencies).map(([value, label]) => ({ value, label }))} />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="next_due" label="下次到期" extra="改頻率時會重新排定">
              <DatePicker style={{ width: "100%" }} />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="remind_days" label="提前提醒（天）">
              <InputNumber min={0} max={90} style={{ width: "100%" }} />
            </Form.Item>
          </Col>
        </Row>
        <Row gutter={12}>
          <Col span={12}>
            <Form.Item name="assignee_id" label="負責人">
              <Select allowClear showSearch optionFilterProp="label" options={userOpts} data-testid="maint-assignee" placeholder="未指派" />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="backup_id" label="代理人">
              <Select allowClear showSearch optionFilterProp="label" options={userOpts} placeholder="無" />
            </Form.Item>
          </Col>
        </Row>
        <Form.Item name="steps" label="操作步驟">
          <Input.TextArea rows={3} />
        </Form.Item>
        <Form.Item name="expected" label="預期結果">
          <Input.TextArea rows={2} />
        </Form.Item>
        <Row gutter={12}>
          <Col span={12}>
            <Form.Item name="link" label="相關頁面" extra="系統內路徑，例如 /system">
              <Input placeholder="/system" />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="auto_check" label="自動檢查">
              <Select options={[{ value: "", label: "人工" }, ...Object.entries(ov.auto_checks).map(([value, label]) => ({ value, label }))]} />
            </Form.Item>
          </Col>
          <Col span={4}>
            <Form.Item name="active" label="啟用" valuePropName="checked">
              <Switch />
            </Form.Item>
          </Col>
        </Row>
      </Form>
    </Modal>
  );
}

function MaintenancePage() {
  const { message, modal } = App.useApp();
  const search = useSearchParams();
  const [ov, setOv] = useState<MaintOverview | null>(null);
  const [users, setUsers] = useState<User[]>([]);
  const [freq, setFreq] = useState<string>("all");
  const [todo, setTodo] = useState(search.get("todo") === "1");
  const [rec, setRec] = useState<MaintTask | null>(null);
  const [hist, setHist] = useState<number | null>(null);
  const [edit, setEdit] = useState<MaintTask | "new" | null>(null);
  const [busy, setBusy] = useState("");

  const load = useCallback(() => {
    api<MaintOverview>("/api/maintenance").then(setOv).catch((e) => message.error(e.message));
  }, [message]);
  useEffect(load, [load]);
  useEffect(() => {
    if (ov?.is_admin) api<User[]>("/api/users").then(setUsers).catch(() => {});
  }, [ov?.is_admin]);

  const rows = useMemo(
    () =>
      (ov?.items ?? []).filter(
        (t) => (freq === "all" || t.frequency === freq) && (!todo || ["overdue", "auto_failed", "due_soon"].includes(t.state)),
      ),
    [ov, freq, todo],
  );

  const act = async (key: string, fn: () => Promise<void>) => {
    setBusy(key);
    try {
      await fn();
      load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy("");
    }
  };

  if (!ov) return <Card loading />;
  const s = ov.summary;
  return (
    <Card
      title="例行維護"
      extra={
        ov.is_admin && (
          <Space wrap>
            <Button
              icon={<CloudDownloadOutlined />}
              loading={busy === "defaults"}
              data-testid="maint-defaults"
              onClick={() =>
                act("defaults", async () => {
                  const r = await api<{ added: number; updated: number }>("/api/maintenance/defaults", { method: "POST" });
                  message.success(`新增 ${r.added} 項、更新 ${r.updated} 項`);
                })
              }
            >
              載入預設項目
            </Button>
            <Button
              icon={<ThunderboltOutlined />}
              loading={busy === "auto"}
              disabled={!ov.items.length}
              data-testid="maint-auto"
              onClick={() =>
                act("auto", async () => {
                  const r = await api<{ maintenance_auto_done: number; maintenance_auto_failed: number }>("/api/maintenance/auto-run", { method: "POST" });
                  message.info(`自動完成 ${r.maintenance_auto_done} 項，未通過 ${r.maintenance_auto_failed} 項`);
                })
              }
            >
              立即自動檢查
            </Button>
            <Button icon={<PlusOutlined />} onClick={() => setEdit("new")}>
              新增
            </Button>
            <Button icon={<DownloadOutlined />} href={authUrl("/api/maintenance/report.xlsx")} disabled={!ov.items.length}>
              匯出年度紀錄
            </Button>
            <Button
              type="primary"
              icon={<SafetyOutlined />}
              loading={busy === "golive"}
              disabled={!ov.items.length}
              data-testid="maint-golive"
              onClick={() =>
                act("golive", async () => {
                  const r = await api<{ status: string; note: string; recorded: boolean }>("/api/maintenance/record-go-live", { method: "POST" });
                  if (!r.recorded) modal.info({ title: "尚未載入上線驗收項目", content: "請先到「上線驗收」載入預設項目。" });
                  else
                    modal[r.status === "pass" ? "success" : "warning"]({
                      title: r.status === "pass" ? "已寫入：通過" : "已寫入：不通過",
                      content: (
                        <>
                          {r.note}
                          <br />
                          <Link href="/go-live">前往上線驗收</Link>
                        </>
                      ),
                    });
                })
              }
            >
              寫入上線驗收
            </Button>
          </Space>
        )
      }
    >
      <Row gutter={16} style={{ marginBottom: 16 }}>
        {[
          { title: "逾期", value: s.overdue, color: s.overdue ? "#cf1322" : undefined },
          { title: "7 天內到期", value: s.due_soon, color: s.due_soon ? "#d48806" : undefined },
          { title: "自動檢查未通過", value: s.auto_failed, color: s.auto_failed ? "#d4380d" : undefined },
          ...(ov.is_admin ? [{ title: "未指派負責人", value: s.unassigned, color: s.unassigned ? "#d48806" : undefined }] : []),
          { title: "本月已記錄", value: s.done_this_month, suffix: s.done_this_month ? `（自動 ${s.auto_this_month}）` : "" },
        ].map((x) => (
          <Col key={x.title}>
            <Card size="small" style={{ minWidth: 130 }}>
              <Statistic title={x.title} value={x.value} valueStyle={{ color: x.color }} suffix={<span style={{ fontSize: 13 }}>{"suffix" in x ? x.suffix : ""}</span>} />
            </Card>
          </Col>
        ))}
      </Row>
      {!ov.items.length ? (
        ov.is_admin ? (
          <Alert type="info" showIcon message="還沒有維護項目" description="按右上角「載入預設項目」，依上線檢查清單建立每週、每月、每季、每年的例行工作，再指派負責人。" />
        ) : (
          <Empty description="目前沒有指派給你的例行維護" />
        )
      ) : (
        <>
          <Space style={{ marginBottom: 12 }} wrap>
            <Segmented value={freq} onChange={(v) => setFreq(v as string)} options={[{ value: "all", label: "全部" }, ...Object.entries(ov.frequencies).map(([value, label]) => ({ value, label }))]} />
            <Switch checked={todo} onChange={setTodo} /> 只看需要處理
          </Space>
          <Table<MaintTask>
            rowKey="id"
            size="middle"
            dataSource={rows}
            pagination={false}
            data-testid="maint-table"
            tableLayout="fixed"
            rowClassName={(t) => (t.active ? "" : "ant-table-row-disabled")}
            columns={[
              {
                title: "項目",
                render: (_, t) => (
                  <div data-testid={`maint-row-${t.code}`}>
                    <Space size={4} wrap>
                      <Tag>{t.frequency_label}</Tag>
                      <b style={{ color: t.active ? undefined : "#999" }}>{t.title}</b>
                      {t.auto_check && (
                        <Tooltip title={`每天自動檢查「${t.auto_label}」，通過就自動完成`}>
                          <Tag icon={<RobotOutlined />} color="blue">
                            自動
                          </Tag>
                        </Tooltip>
                      )}
                      {t.edited && <Tag>已修改</Tag>}
                    </Space>
                    {t.auto_message && (
                      <div style={{ fontSize: 12, color: "#d4380d", marginTop: 2 }}>未通過：{t.auto_message}</div>
                    )}
                  </div>
                ),
              },
              {
                title: "負責人／代理人",
                width: 170,
                render: (_, t) =>
                  t.assignee ? (
                    <span>
                      {t.assignee.name}
                      {t.backup && <Typography.Text type="secondary">／{t.backup.name}</Typography.Text>}
                    </span>
                  ) : (
                    <Tag color="orange">未指派</Tag>
                  ),
              },
              {
                title: "下次到期",
                width: 150,
                render: (_, t) =>
                  t.next_due ? (
                    <Space direction="vertical" size={0}>
                      <span>{t.next_due}</span>
                      <Tag color={STATE_TAG[t.state].color} style={{ marginTop: 2 }}>
                        {STATE_TAG[t.state].label}
                        {t.state === "overdue" && t.days_left !== null ? ` ${-t.days_left} 天` : ""}
                        {t.state === "due_soon" && t.days_left !== null ? `（${t.days_left} 天）` : ""}
                      </Tag>
                    </Space>
                  ) : (
                    <Tag>{STATE_TAG[t.state].label}</Tag>
                  ),
              },
              {
                title: "上次結果",
                width: 190,
                render: (_, t) =>
                  t.last ? (
                    <Space direction="vertical" size={0}>
                      <RunTag r={t.last} />
                      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                        {t.last.created_at && dayjs(t.last.created_at).format("MM-DD HH:mm")} {t.last.performed_by?.name ?? "系統"}
                      </Typography.Text>
                    </Space>
                  ) : (
                    <Typography.Text type="secondary">—</Typography.Text>
                  ),
              },
              {
                title: "",
                width: ov.is_admin ? 210 : 150,
                render: (_, t) => (
                  <Space size={4}>
                    <Button size="small" type="primary" ghost disabled={!t.active} onClick={() => setRec(t)} data-testid={`maint-record-${t.code}`}>
                      記錄
                    </Button>
                    <Button size="small" icon={<HistoryOutlined />} onClick={() => setHist(t.id)} data-testid={`maint-hist-${t.code}`}>
                      歷史
                    </Button>
                    {ov.is_admin && <Button size="small" icon={<EditOutlined />} onClick={() => setEdit(t)} data-testid={`maint-edit-${t.code}`} />}
                  </Space>
                ),
              },
            ]}
          />
        </>
      )}
      <RecordModal
        task={rec}
        onClose={() => setRec(null)}
        onDone={() => {
          setRec(null);
          load();
        }}
      />
      <HistoryDrawer id={hist} onClose={() => setHist(null)} />
      <EditModal
        task={edit}
        ov={ov}
        users={users}
        onClose={() => setEdit(null)}
        onDone={() => {
          setEdit(null);
          load();
        }}
      />
    </Card>
  );
}

export default function Page() {
  return (
    <Suspense fallback={<Card loading />}>
      <MaintenancePage />
    </Suspense>
  );
}
