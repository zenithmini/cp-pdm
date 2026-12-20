"use client";

import {
  CheckCircleFilled,
  CloseCircleFilled,
  DeleteOutlined,
  DownloadOutlined,
  EditOutlined,
  ImportOutlined,
  MinusCircleOutlined,
  NotificationOutlined,
  PlusOutlined,
  RadarChartOutlined,
  SafetyOutlined,
  SearchOutlined,
  SendOutlined,
} from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  Checkbox,
  Col,
  DatePicker,
  Descriptions,
  Empty,
  Form,
  Input,
  InputNumber,
  List,
  Modal,
  Popconfirm,
  Progress,
  Radio,
  Row,
  Select,
  Space,
  Statistic,
  Switch,
  Table,
  Tabs,
  Tag,
  Typography,
} from "antd";
import dayjs, { type Dayjs } from "dayjs";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import {
  api,
  authUrl,
  type GoLiveFailing,
  type GoLiveSignoff,
  type GoLiveStageSummary,
  type ImportPlan,
  type ImportPlansOverview,
  type NasOverview,
  type NasScan,
  type PlanState,
  type PlanSuggestion,
  type SignoffsOverview,
  type SignoffStatus,
  type User,
} from "@/lib/api";
import { useCurrentUser } from "@/lib/session";

type GoLiveRecord = { status: string; note: string; recorded: boolean };

const PLAN_COLOR: Record<PlanState, string> = { not_started: "default", importing: "processing", checking: "gold", problem: "red", done: "green" };
const SIGNOFF_COLOR: Record<SignoffStatus, string> = { open: "processing", approved: "green", rejected: "red", cancelled: "default" };
const SIG_TAG = { pending: { color: "default", label: "待簽" }, approved: { color: "green", label: "核准" }, rejected: { color: "red", label: "退回" } };

function useGoLiveModal() {
  const { modal } = App.useApp();
  return (r: GoLiveRecord) => {
    if (!r.recorded) {
      modal.info({ title: "尚未載入上線驗收項目", content: "請先到「上線驗收」載入預設項目。" });
      return;
    }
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
  };
}

function userOptions(users: User[]) {
  return users.filter((u) => u.is_active && !u.pending_approval).map((u) => ({ value: u.id, label: `${u.display_name}（${u.username}）` }));
}

// ---------------------------------------------------------------- 匯入計畫

function SuggestModal({ open, users, onClose, onDone }: { open: boolean; users: User[]; onClose: () => void; onDone: () => void }) {
  const { message } = App.useApp();
  const [rows, setRows] = useState<PlanSuggestion[] | null>(null);
  const [skipped, setSkipped] = useState<string[]>([]);
  const [picked, setPicked] = useState<string[]>([]);
  const [owner, setOwner] = useState<number | undefined>();
  const [due, setDue] = useState<Dayjs | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!open) return;
    setRows(null);
    api<{ items: PlanSuggestion[]; skipped: string[] }>("/api/rollout/plans/scan", { method: "POST" })
      .then((r) => {
        setRows(r.items);
        setSkipped(r.skipped);
        setPicked(r.items.map((x) => x.source_path));
      })
      .catch((e) => {
        message.error(e.message);
        onClose();
      });
  }, [open, message, onClose]);
  const save = async () => {
    setBusy(true);
    try {
      const items = (rows ?? [])
        .filter((r) => picked.includes(r.source_path))
        .map((r) => ({ name: r.name, source_path: r.source_path, est_files: r.files, owner_id: owner ?? null, due_on: due ? due.format("YYYY-MM-DD") : null }));
      await api("/api/rollout/plans", { method: "POST", json: { items } });
      message.success(`已建立 ${items.length} 個匯入計畫`);
      onDone();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal
      open={open}
      title="掃描 NAS 建議匯入計畫"
      width={720}
      onCancel={onClose}
      onOk={save}
      okText={`建立 ${picked.length} 個計畫`}
      okButtonProps={{ disabled: !picked.length, loading: busy, "data-testid": "plan-suggest-save" } as never}
    >
      {rows === null ? (
        <Card loading bordered={false} />
      ) : rows.length === 0 ? (
        <Empty description="NAS 第一層資料夾都已經排入計畫或已匯入" />
      ) : (
        <>
          <Typography.Paragraph type="secondary">
            列出 NAS 第一層資料夾（每個通常是一個機種）。勾選要排入計畫的資料夾，可一次指定負責人與預定完成日，之後也能逐列修改。
          </Typography.Paragraph>
          <Table
            size="small"
            rowKey="source_path"
            pagination={false}
            dataSource={rows}
            rowSelection={{ selectedRowKeys: picked, onChange: (k) => setPicked(k as string[]) }}
            columns={[
              { title: "資料夾", dataIndex: "name" },
              { title: "檔案數", dataIndex: "files", width: 110, render: (v: number, r) => `${v.toLocaleString()}${r.truncated ? "+" : ""}` },
              { title: "大小", dataIndex: "size", width: 110, render: (v: number) => `${(v / 1024 / 1024).toFixed(1)} MB` },
            ]}
          />
          <Space style={{ marginTop: 12 }} wrap>
            <span>負責人</span>
            <Select allowClear showSearch optionFilterProp="label" style={{ width: 220 }} options={userOptions(users)} value={owner} onChange={setOwner} data-testid="plan-suggest-owner" />
            <span>預定完成日</span>
            <DatePicker value={due} onChange={setDue} />
          </Space>
        </>
      )}
      {skipped.length > 0 && (
        <Typography.Paragraph type="secondary" style={{ marginTop: 12, marginBottom: 0 }}>
          已略過（已有計畫或批次）：{skipped.join("、")}
        </Typography.Paragraph>
      )}
    </Modal>
  );
}

function PlanModal({ plan, users, onClose, onDone }: { plan: ImportPlan | "new" | null; users: User[]; onClose: () => void; onDone: () => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!plan) return;
    form.resetFields();
    if (plan !== "new")
      form.setFieldsValue({ ...plan, owner_id: plan.owner?.id, due_on: plan.due_on ? dayjs(plan.due_on) : null });
    else form.setFieldsValue({ active: true, est_files: 0 });
  }, [plan, form]);
  const save = async () => {
    const v = await form.validateFields();
    setBusy(true);
    try {
      const body = { ...v, owner_id: v.owner_id ?? null, due_on: v.due_on ? (v.due_on as Dayjs).format("YYYY-MM-DD") : null };
      if (plan === "new") await api("/api/rollout/plans", { method: "POST", json: { items: [body] } });
      else if (plan) await api(`/api/rollout/plans/${plan.id}`, { method: "PUT", json: body });
      onDone();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal open={!!plan} title={plan === "new" ? "新增匯入計畫" : "編輯匯入計畫"} onCancel={onClose} onOk={save} confirmLoading={busy} width={560}>
      <Form form={form} layout="vertical">
        <Form.Item name="name" label="機種／資料夾名稱" rules={[{ required: true, message: "請填名稱" }]}>
          <Input maxLength={200} />
        </Form.Item>
        <Form.Item name="source_path" label="NAS 路徑" extra="相對於主機掛載的 NAS 根目錄，例如 RT250；用上傳匯入的機種可以留白">
          <Input />
        </Form.Item>
        <Row gutter={12}>
          <Col span={12}>
            <Form.Item name="owner_id" label="負責人">
              <Select allowClear showSearch optionFilterProp="label" options={userOptions(users)} />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="due_on" label="預定完成日">
              <DatePicker style={{ width: "100%" }} />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="est_files" label="預估檔案數">
              <InputNumber min={0} style={{ width: "100%" }} />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="active" label="啟用" valuePropName="checked">
              <Switch />
            </Form.Item>
          </Col>
        </Row>
        <Form.Item name="note" label="備註">
          <Input.TextArea rows={2} />
        </Form.Item>
      </Form>
    </Modal>
  );
}

function PlansTab({ users, onChanged }: { users: User[]; onChanged: () => void }) {
  const { message } = App.useApp();
  const router = useRouter();
  const showGoLive = useGoLiveModal();
  const [ov, setOv] = useState<ImportPlansOverview | null>(null);
  const [suggest, setSuggest] = useState(false);
  const [edit, setEdit] = useState<ImportPlan | "new" | null>(null);
  const [busy, setBusy] = useState("");
  const load = useCallback(() => {
    api<ImportPlansOverview>("/api/rollout/plans").then(setOv).catch((e) => message.error(e.message));
  }, [message]);
  useEffect(load, [load]);
  const reload = () => {
    load();
    onChanged();
  };
  const run = async (key: string, fn: () => Promise<void>) => {
    setBusy(key);
    try {
      await fn();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy("");
    }
  };
  if (!ov) return <Card loading bordered={false} />;
  const s = ov.summary;
  return (
    <>
      <Space wrap style={{ marginBottom: 12 }}>
        <Button icon={<SearchOutlined />} onClick={() => setSuggest(true)} data-testid="plan-suggest">
          掃描 NAS 建議
        </Button>
        <Button icon={<PlusOutlined />} onClick={() => setEdit("new")}>
          新增
        </Button>
        <Button icon={<DownloadOutlined />} href={authUrl("/api/rollout/plans.xlsx")} disabled={!ov.items.length}>
          匯出 Excel
        </Button>
        <Button
          type="primary"
          icon={<SafetyOutlined />}
          loading={busy === "golive"}
          data-testid="plan-golive"
          onClick={() =>
            run("golive", async () => {
              showGoLive(await api<GoLiveRecord>("/api/rollout/plans/record-go-live", { method: "POST" }));
              reload();
            })
          }
        >
          寫入上線驗收
        </Button>
        <Typography.Text type="secondary">
          完成 {s.done}/{s.total} 個機種　已匯入 {s.files.toLocaleString()} / 預估 {s.est_files.toLocaleString()} 個檔案
          {s.overdue > 0 && <Typography.Text type="danger">　逾期 {s.overdue}</Typography.Text>}
        </Typography.Text>
      </Space>
      <Table
        size="small"
        rowKey="id"
        dataSource={ov.items}
        pagination={false}
        locale={{ emptyText: <Empty description="還沒有匯入計畫，按「掃描 NAS 建議」開始" /> }}
        rowClassName={(r) => (r.active ? "" : "ant-table-row-disabled")}
        onRow={(r) => ({ "data-testid": `plan-row-${r.source_path || r.id}`, style: r.active ? undefined : { opacity: 0.5 } }) as never}
        columns={[
          {
            title: "機種",
            dataIndex: "name",
            render: (v: string, r) => (
              <>
                <div>{v}</div>
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  {r.source_path || "（上傳）"}
                </Typography.Text>
              </>
            ),
          },
          { title: "預估檔案", dataIndex: "est_files", width: 90, render: (v: number) => v.toLocaleString() },
          { title: "負責人", dataIndex: "owner", width: 110, render: (v: ImportPlan["owner"]) => v?.name ?? <Tag>未指派</Tag> },
          {
            title: "預定完成",
            dataIndex: "due_on",
            width: 110,
            render: (v: string | null, r) => (v ? <Typography.Text type={r.overdue ? "danger" : r.due_soon ? "warning" : undefined}>{v}</Typography.Text> : "—"),
          },
          {
            title: "匯入進度",
            width: 180,
            render: (_, r) => {
              const c = r.batch?.counts;
              if (!c || !c.todo) return "—";
              return (
                <>
                  <Progress size="small" percent={Math.round((c.done / c.todo) * 100)} status={c.error ? "exception" : undefined} />
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    {c.done}/{c.todo}
                    {c.error > 0 && `，錯誤 ${c.error}`}
                  </Typography.Text>
                </>
              );
            },
          },
          {
            title: "抽查",
            width: 100,
            render: (_, r) => {
              const c = r.batch?.counts;
              if (!c || !c.sampled) return "—";
              return (
                <span>
                  {c.checked}/{c.sampled}
                  {c.wrong > 0 && <Typography.Text type="danger">，錯 {c.wrong}</Typography.Text>}
                </span>
              );
            },
          },
          {
            title: "狀態",
            dataIndex: "state",
            width: 120,
            render: (v: PlanState, r) => (
              <Space size={2} wrap>
                <Tag color={PLAN_COLOR[v]}>{ov.states[v]}</Tag>
                {r.overdue && <Tag color="red">逾期</Tag>}
              </Space>
            ),
          },
          {
            title: "",
            width: 190,
            render: (_, r) => (
              <Space size={4}>
                {r.batch ? (
                  <Link href={`/imports/${r.batch.id}`}>開啟批次</Link>
                ) : (
                  <Button
                    size="small"
                    type="link"
                    icon={<ImportOutlined />}
                    loading={busy === `batch${r.id}`}
                    data-testid={`plan-batch-${r.source_path || r.id}`}
                    onClick={() =>
                      run(`batch${r.id}`, async () => {
                        const b = await api<{ id: number }>(`/api/rollout/plans/${r.id}/batch`, { method: "POST" });
                        router.push(`/imports/${b.id}`);
                      })
                    }
                  >
                    建立批次
                  </Button>
                )}
                <Button size="small" type="text" icon={<EditOutlined />} onClick={() => setEdit(r)} />
                <Popconfirm
                  title="刪除這個計畫？（不會刪除匯入批次）"
                  onConfirm={() =>
                    run(`del${r.id}`, async () => {
                      await api(`/api/rollout/plans/${r.id}`, { method: "DELETE" });
                      reload();
                    })
                  }
                >
                  <Button size="small" type="text" danger icon={<DeleteOutlined />} />
                </Popconfirm>
              </Space>
            ),
          },
        ]}
      />
      <SuggestModal
        open={suggest}
        users={users}
        onClose={() => setSuggest(false)}
        onDone={() => {
          setSuggest(false);
          reload();
        }}
      />
      <PlanModal
        plan={edit}
        users={users}
        onClose={() => setEdit(null)}
        onDone={() => {
          setEdit(null);
          reload();
        }}
      />
    </>
  );
}

// ---------------------------------------------------------------- NAS 唯讀

function CheckLine({ ok, label, detail }: { ok: boolean; label: string; detail: string }) {
  return (
    <List.Item>
      <Space>
        {ok ? <CheckCircleFilled style={{ color: "#52c41a" }} /> : <CloseCircleFilled style={{ color: "#bfbfbf" }} />}
        <span>{label}</span>
        <Typography.Text type="secondary">{detail}</Typography.Text>
      </Space>
    </List.Item>
  );
}

function NasTab({ onChanged }: { onChanged: () => void }) {
  const { message } = App.useApp();
  const router = useRouter();
  const showGoLive = useGoLiveModal();
  const [ov, setOv] = useState<NasOverview | null>(null);
  const [date, setDate] = useState<Dayjs | null>(null);
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState("");
  const load = useCallback(() => {
    api<NasOverview>("/api/rollout/nas")
      .then((r) => {
        setOv(r);
        setDate(r.cutover.date ? dayjs(r.cutover.date) : null);
        setMsg(r.cutover.message || r.default_message);
      })
      .catch((e) => message.error(e.message));
  }, [message]);
  useEffect(load, [load]);
  const run = async (key: string, fn: () => Promise<void>) => {
    setBusy(key);
    try {
      await fn();
      load();
      onChanged();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy("");
    }
  };
  if (!ov) return <Card loading bordered={false} />;
  const last: NasScan | undefined = ov.scans[0];
  const dirty = (date?.format("YYYY-MM-DD") ?? null) !== ov.cutover.date || msg !== (ov.cutover.message || ov.default_message);
  return (
    <Row gutter={16}>
      <Col xs={24} lg={10}>
        <Card size="small" title="切換日與公告">
          <Space direction="vertical" style={{ width: "100%" }}>
            <Space wrap>
              <span>切換日</span>
              <DatePicker value={date} onChange={setDate} data-testid="nas-date" />
            </Space>
            <Input.TextArea rows={5} value={msg} onChange={(e) => setMsg(e.target.value)} data-testid="nas-message" />
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {"{date}"} 會換成切換日。改切換日之後需要重新公告。
            </Typography.Text>
            <Space wrap>
              <Button
                disabled={!dirty}
                loading={busy === "save"}
                data-testid="nas-save"
                onClick={() =>
                  run("save", async () => {
                    await api("/api/rollout/nas/cutover", { method: "PUT", json: { date: date ? date.format("YYYY-MM-DD") : null, message: msg } });
                    message.success("已儲存");
                  })
                }
              >
                儲存
              </Button>
              <Popconfirm
                title={`通知所有啟用中的同仁（${ov.active_users} 人）？`}
                description="有設定 SMTP 時同時寄信"
                disabled={!ov.cutover.date || dirty}
                onConfirm={() =>
                  run("announce", async () => {
                    const r = await api<{ notified: number }>("/api/rollout/nas/announce", { method: "POST" });
                    message.success(`已通知 ${r.notified} 人`);
                  })
                }
              >
                <Button icon={<NotificationOutlined />} disabled={!ov.cutover.date || dirty} loading={busy === "announce"} data-testid="nas-announce">
                  發送公告
                </Button>
              </Popconfirm>
            </Space>
          </Space>
        </Card>
        <Card size="small" title="判定" style={{ marginTop: 16 }}>
          <List size="small" dataSource={ov.checks} renderItem={(c) => <CheckLine {...c} />} />
          <Space wrap style={{ marginTop: 8 }}>
            <Button
              icon={<RadarChartOutlined />}
              disabled={!ov.available || !ov.cutover.date}
              loading={busy === "scan"}
              data-testid="nas-scan"
              onClick={() =>
                run("scan", async () => {
                  const s = await api<NasScan>("/api/rollout/nas/scan", { method: "POST" });
                  if (s.new_files) message.warning(`切換日之後有 ${s.new_files} 個新檔`);
                  else message.success(`掃描 ${s.files.toLocaleString()} 個檔案，沒有新檔`);
                })
              }
            >
              立即掃描
            </Button>
            <Button
              type="primary"
              icon={<SafetyOutlined />}
              loading={busy === "golive"}
              data-testid="nas-golive"
              onClick={() => run("golive", async () => showGoLive(await api<GoLiveRecord>("/api/rollout/nas/record-go-live", { method: "POST" })))}
            >
              寫入上線驗收
            </Button>
          </Space>
          {!ov.available && (
            <Alert style={{ marginTop: 12 }} type="warning" showIcon message="主機沒有掛載 NAS 資料夾（PDM_IMPORT_ROOT），無法掃描。請 IT 設定後再檢查。" />
          )}
        </Card>
      </Col>
      <Col xs={24} lg={14}>
        <Card size="small" title={last ? `最近一次掃描：${dayjs(last.scanned_at).format("YYYY-MM-DD HH:mm")}（${last.trigger === "auto" ? "自動" : "手動"}）` : "最近一次掃描"}>
          {!last ? (
            <Empty description="還沒有掃描過。設定切換日後，切換日起系統每天自動掃描。" />
          ) : last.new_files === 0 ? (
            <Alert type="success" showIcon message={`掃描 ${last.files.toLocaleString()} 個檔案，切換日（${last.cutover}）之後沒有新檔寫入 NAS`} />
          ) : (
            <>
              <Alert
                type="warning"
                showIcon
                style={{ marginBottom: 12 }}
                message={`切換日（${last.cutover}）之後有 ${last.new_files} 個新檔寫入 NAS`}
                description="請提醒這些資料夾的同仁改存 PDM，並把新檔匯入。把檔案搬走或匯入後，下次掃描就會通過。"
              />
              <Table
                size="small"
                rowKey="folder"
                pagination={false}
                dataSource={Object.entries(last.folders).map(([folder, n]) => ({ folder, n }))}
                expandable={{
                  expandedRowRender: (r) => (
                    <List
                      size="small"
                      dataSource={last.samples.filter((x) => (r.folder === "（根目錄）" ? !x.path.includes("/") : x.path.startsWith(`${r.folder}/`)))}
                      renderItem={(x) => (
                        <List.Item>
                          <Typography.Text>{x.path}</Typography.Text>
                          <Typography.Text type="secondary">{x.mtime.replace("T", " ").slice(0, 16)}</Typography.Text>
                        </List.Item>
                      )}
                    />
                  ),
                }}
                columns={[
                  { title: "資料夾", dataIndex: "folder" },
                  { title: "新檔", dataIndex: "n", width: 80 },
                  {
                    title: "",
                    width: 130,
                    render: (_, r) =>
                      r.folder !== "（根目錄）" && (
                        <Button
                          size="small"
                          icon={<ImportOutlined />}
                          loading={busy === `imp${r.folder}`}
                          onClick={() =>
                            run(`imp${r.folder}`, async () => {
                              const b = await api<{ id: number }>("/api/rollout/nas/import", { method: "POST", json: { folder: r.folder } });
                              router.push(`/imports/${b.id}`);
                            })
                          }
                        >
                          匯入到 PDM
                        </Button>
                      ),
                  },
                ]}
              />
            </>
          )}
        </Card>
        <Card size="small" title="掃描歷史" style={{ marginTop: 16 }}>
          <Table
            size="small"
            rowKey="id"
            pagination={false}
            dataSource={ov.scans}
            columns={[
              { title: "時間", dataIndex: "scanned_at", render: (v: string) => dayjs(v).format("YYYY-MM-DD HH:mm") },
              { title: "方式", dataIndex: "trigger", width: 70, render: (v: string) => (v === "auto" ? "自動" : "手動") },
              { title: "切換日", dataIndex: "cutover", width: 110 },
              { title: "檔案數", dataIndex: "files", width: 90, render: (v: number, r) => `${v.toLocaleString()}${r.truncated ? "+" : ""}` },
              {
                title: "新檔",
                dataIndex: "new_files",
                width: 70,
                render: (v: number) => (v ? <Typography.Text type="danger">{v}</Typography.Text> : 0),
              },
            ]}
          />
        </Card>
      </Col>
    </Row>
  );
}

// ---------------------------------------------------------------- 主管簽核

function StagesTable({ stages, failing }: { stages: GoLiveStageSummary[]; failing: GoLiveFailing[] }) {
  return (
    <>
      <Table
        size="small"
        rowKey="key"
        pagination={false}
        dataSource={stages}
        columns={[
          { title: "階段", dataIndex: "label" },
          { title: "必要", dataIndex: "required", width: 60 },
          { title: "通過", dataIndex: "pass", width: 60 },
          { title: "不通過", dataIndex: "fail", width: 70, render: (v: number) => (v ? <Typography.Text type="danger">{v}</Typography.Text> : 0) },
          { title: "不適用", dataIndex: "na", width: 70 },
          { title: "未測", dataIndex: "pending", width: 60 },
          {
            title: "判定",
            width: 150,
            render: (_, s) =>
              s.ready ? (
                <Tag color="green">可進入下一階段</Tag>
              ) : (
                <Tag color="orange">
                  {s.blocking ? `${s.blocking} 項必要未通過` : ""}
                  {s.critical_feedback ? ` 嚴重回報 ${s.critical_feedback}` : ""}
                </Tag>
              ),
          },
        ]}
      />
      {failing.length > 0 && (
        <Typography.Paragraph type="secondary" style={{ marginTop: 8, marginBottom: 0, fontSize: 12 }}>
          不通過：{failing.map((f) => `${f.module}／${f.title}`).join("、")}
        </Typography.Paragraph>
      )}
    </>
  );
}

function SignoffCard({ so, admin, onSign, onCancel }: { so: GoLiveSignoff; admin: boolean; onSign: (so: GoLiveSignoff) => void; onCancel: (so: GoLiveSignoff) => void }) {
  const states: Record<SignoffStatus, string> = { open: "簽核中", approved: "已核准", rejected: "已退回", cancelled: "已取消" };
  return (
    <Card
      size="small"
      style={{ marginBottom: 16 }}
      data-testid={`signoff-${so.id}`}
      title={
        <Space wrap>
          <span>{so.title}</span>
          <Tag color={SIGNOFF_COLOR[so.status]}>{states[so.status]}</Tag>
          <Typography.Text type="secondary" style={{ fontWeight: "normal" }}>
            預定上線日 {so.go_live_on}
          </Typography.Text>
        </Space>
      }
      extra={
        <Space>
          {so.has_report && (
            <Button size="small" icon={<DownloadOutlined />} href={authUrl(`/api/rollout/signoffs/${so.id}/report.xlsx`)}>
              驗收報告
            </Button>
          )}
          {so.can_sign && (
            <Button size="small" type="primary" onClick={() => onSign(so)} data-testid={`signoff-sign-${so.id}`}>
              簽核
            </Button>
          )}
          {admin && so.status === "open" && (
            <Popconfirm title="取消這張簽核單？" onConfirm={() => onCancel(so)}>
              <Button size="small" danger>
                取消
              </Button>
            </Popconfirm>
          )}
        </Space>
      }
    >
      <Descriptions size="small" column={{ xs: 1, md: 3 }}>
        <Descriptions.Item label="發起人">{so.created_by?.name ?? "—"}</Descriptions.Item>
        <Descriptions.Item label="發起時間">{so.created_at ? dayjs(so.created_at).format("YYYY-MM-DD HH:mm") : "—"}</Descriptions.Item>
        <Descriptions.Item label="核准">
          {so.approved}/{so.signatures.length}
        </Descriptions.Item>
        {so.note && (
          <Descriptions.Item label="說明" span={3}>
            {so.note}
          </Descriptions.Item>
        )}
      </Descriptions>
      <Table
        size="small"
        rowKey="id"
        pagination={false}
        dataSource={so.signatures}
        style={{ marginBottom: 12 }}
        columns={[
          { title: "簽核人", render: (_, s) => `${s.role_label ? `${s.role_label}　` : ""}${s.user?.name ?? "（帳號已刪除）"}` },
          { title: "結果", dataIndex: "status", width: 80, render: (v: keyof typeof SIG_TAG) => <Tag color={SIG_TAG[v].color}>{SIG_TAG[v].label}</Tag> },
          { title: "意見", dataIndex: "comment" },
          { title: "時間", dataIndex: "signed_at", width: 140, render: (v: string | null) => (v ? dayjs(v).format("YYYY-MM-DD HH:mm") : "") },
        ]}
      />
      <Typography.Text strong>發起時的上線驗收結果</Typography.Text>
      {so.snapshot.taken_at && (
        <Typography.Text type="secondary" style={{ marginLeft: 8, fontSize: 12 }}>
          {so.snapshot.taken_at.replace("T", " ").slice(0, 16)}
        </Typography.Text>
      )}
      <div style={{ marginTop: 8 }}>
        <StagesTable stages={so.snapshot.stages ?? []} failing={so.snapshot.failing ?? []} />
      </div>
    </Card>
  );
}

function CreateSignoffModal({ open, users, readiness, onClose, onDone }: {
  open: boolean;
  users: User[];
  readiness: SignoffsOverview["readiness"];
  onClose: () => void;
  onDone: () => void;
}) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (open) {
      form.resetFields();
      form.setFieldsValue({ title: "PDM 系統全面上線簽核", signers: [{}] });
    }
  }, [open, form]);
  const blocking = (readiness?.stages ?? []).reduce((n, s) => n + s.blocking + s.critical_feedback, 0);
  const save = async () => {
    const v = await form.validateFields();
    setBusy(true);
    try {
      await api("/api/rollout/signoffs", {
        method: "POST",
        json: { ...v, go_live_on: (v.go_live_on as Dayjs).format("YYYY-MM-DD"), signers: (v.signers ?? []).filter((s: { user_id?: number }) => s?.user_id) },
      });
      message.success("已發起簽核並通知簽核人");
      onDone();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal open={open} title="發起上線簽核" width={680} onCancel={onClose} onOk={save} confirmLoading={busy} okText="發起並通知" okButtonProps={{ "data-testid": "signoff-create-save" } as never}>
      {blocking > 0 && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 12 }}
          message={`上線驗收還有 ${blocking} 項必要項目未通過`}
          description="仍可發起，簽核人會看到目前的驗收結果；建議先處理再發起。"
        />
      )}
      <Form form={form} layout="vertical">
        <Row gutter={12}>
          <Col span={16}>
            <Form.Item name="title" label="標題" rules={[{ required: true }]}>
              <Input maxLength={200} />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="go_live_on" label="預定上線日" rules={[{ required: true, message: "請選日期" }]}>
              <DatePicker style={{ width: "100%" }} data-testid="signoff-date" />
            </Form.Item>
          </Col>
        </Row>
        <Form.Item name="note" label="說明">
          <Input.TextArea rows={2} />
        </Form.Item>
        <Typography.Text>簽核人</Typography.Text>
        <Form.List name="signers">
          {(fields, { add, remove }) => (
            <>
              {fields.map((f, i) => (
                <Space key={f.key} align="baseline" style={{ display: "flex", marginTop: 8 }}>
                  <Form.Item name={[f.name, "user_id"]} rules={[{ required: true, message: "請選人" }]} style={{ marginBottom: 0 }}>
                    <Select showSearch optionFilterProp="label" style={{ width: 260 }} options={userOptions(users)} placeholder="選擇主管" data-testid={`signoff-user-${i}`} />
                  </Form.Item>
                  <Form.Item name={[f.name, "role_label"]} style={{ marginBottom: 0 }}>
                    <Input placeholder="職稱，例如 機構課主管" style={{ width: 220 }} />
                  </Form.Item>
                  {fields.length > 1 && <MinusCircleOutlined onClick={() => remove(f.name)} />}
                </Space>
              ))}
              <Button type="dashed" icon={<PlusOutlined />} onClick={() => add({})} style={{ marginTop: 8 }}>
                加入簽核人
              </Button>
            </>
          )}
        </Form.List>
      </Form>
    </Modal>
  );
}

function SignModal({ so, onClose, onDone }: { so: GoLiveSignoff | null; onClose: () => void; onDone: () => void }) {
  const { message } = App.useApp();
  const [decision, setDecision] = useState<"approve" | "reject">("approve");
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    setDecision("approve");
    setComment("");
  }, [so]);
  const save = async () => {
    if (!so) return;
    if (decision === "reject" && !comment.trim()) {
      message.warning("退回時請寫明原因");
      return;
    }
    setBusy(true);
    try {
      const r = await api<GoLiveSignoff>(`/api/rollout/signoffs/${so.id}/sign`, { method: "POST", json: { decision, comment } });
      message.success(r.status === "approved" ? "全部核准，已公告上線日" : decision === "approve" ? "已核准" : "已退回");
      onDone();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal open={!!so} title={`簽核：${so?.title ?? ""}`} onCancel={onClose} onOk={save} confirmLoading={busy} okText="送出" okButtonProps={{ "data-testid": "sign-save" } as never}>
      <Typography.Paragraph>預定上線日 {so?.go_live_on}。請先看過上線驗收結果與驗收報告。</Typography.Paragraph>
      <Radio.Group value={decision} onChange={(e) => setDecision(e.target.value)} data-testid="sign-decision">
        <Radio value="approve">核准</Radio>
        <Radio value="reject">退回</Radio>
      </Radio.Group>
      <Input.TextArea
        rows={3}
        style={{ marginTop: 12 }}
        value={comment}
        onChange={(e) => setComment(e.target.value)}
        placeholder={decision === "reject" ? "退回原因（必填）" : "意見（選填）"}
        data-testid="sign-comment"
      />
    </Modal>
  );
}

function SignoffTab({ admin, users, onChanged }: { admin: boolean; users: User[]; onChanged: () => void }) {
  const { message } = App.useApp();
  const [ov, setOv] = useState<SignoffsOverview | null>(null);
  const [create, setCreate] = useState(false);
  const [signing, setSigning] = useState<GoLiveSignoff | null>(null);
  const load = useCallback(() => {
    api<SignoffsOverview>("/api/rollout/signoffs").then(setOv).catch((e) => message.error(e.message));
  }, [message]);
  useEffect(load, [load]);
  const reload = () => {
    load();
    onChanged();
  };
  if (!ov) return <Card loading bordered={false} />;
  const open = ov.items.find((s) => s.status === "open");
  return (
    <>
      {admin && (
        <Card size="small" title="目前的上線驗收結果" style={{ marginBottom: 16 }} extra={<Link href="/go-live">前往上線驗收</Link>}>
          <StagesTable stages={ov.readiness?.stages ?? []} failing={ov.readiness?.failing ?? []} />
          <Button type="primary" icon={<SendOutlined />} style={{ marginTop: 12 }} disabled={!!open} onClick={() => setCreate(true)} data-testid="signoff-create">
            發起簽核
          </Button>
          {open && (
            <Typography.Text type="secondary" style={{ marginLeft: 12 }}>
              已有簽核中的簽核單
            </Typography.Text>
          )}
        </Card>
      )}
      {ov.items.length === 0 ? (
        <Empty description={admin ? "還沒有發起過簽核" : "沒有需要你簽核的上線簽核單"} />
      ) : (
        ov.items.map((so) => (
          <SignoffCard
            key={so.id}
            so={so}
            admin={admin}
            onSign={setSigning}
            onCancel={async (s) => {
              try {
                await api(`/api/rollout/signoffs/${s.id}/cancel`, { method: "POST" });
                reload();
              } catch (e) {
                message.error((e as Error).message);
              }
            }}
          />
        ))
      )}
      <CreateSignoffModal
        open={create}
        users={users}
        readiness={ov.readiness}
        onClose={() => setCreate(false)}
        onDone={() => {
          setCreate(false);
          reload();
        }}
      />
      <SignModal
        so={signing}
        onClose={() => setSigning(null)}
        onDone={() => {
          setSigning(null);
          reload();
        }}
      />
    </>
  );
}

// ---------------------------------------------------------------- 頁面

type Summary = { plans?: ImportPlansOverview["summary"]; nas?: { ok: number; total: number; newFiles: number | null }; signoff?: GoLiveSignoff | null };

function RolloutPage() {
  const search = useSearchParams();
  const router = useRouter();
  const user = useCurrentUser();
  const admin = user?.role === "admin";
  const [tab, setTab] = useState(search.get("tab") || "plans");
  const [users, setUsers] = useState<User[]>([]);
  const [sum, setSum] = useState<Summary>({});
  const loadSummary = useCallback(() => {
    if (!admin) return;
    Promise.all([
      api<ImportPlansOverview>("/api/rollout/plans"),
      api<NasOverview>("/api/rollout/nas"),
      api<SignoffsOverview>("/api/rollout/signoffs"),
    ])
      .then(([p, n, s]) =>
        setSum({
          plans: p.summary,
          nas: { ok: n.checks.filter((c) => c.ok).length, total: n.checks.length, newFiles: n.scans[0]?.new_files ?? null },
          signoff: s.items[0] ?? null,
        }),
      )
      .catch(() => {});
  }, [admin]);
  useEffect(loadSummary, [loadSummary]);
  useEffect(() => {
    if (admin) api<User[]>("/api/users").then(setUsers).catch(() => {});
  }, [admin]);
  const go = (k: string) => {
    setTab(k);
    router.replace(`/rollout?tab=${k}`);
  };
  if (!user) return <Card loading />;
  if (!admin)
    return (
      <Card title="上線簽核">
        <SignoffTab admin={false} users={[]} onChanged={() => {}} />
      </Card>
    );
  const so = sum.signoff;
  const states: Record<SignoffStatus, string> = { open: "簽核中", approved: "已核准", rejected: "已退回", cancelled: "已取消" };
  return (
    <Card title="全面上線">
      <Row gutter={16} style={{ marginBottom: 16 }}>
        <Col xs={24} md={8}>
          <Card size="small" hoverable onClick={() => go("plans")}>
            <Statistic title="舊圖匯入計畫完成" value={sum.plans?.done ?? 0} suffix={`/ ${sum.plans?.total ?? 0} 個機種`} />
            {!!sum.plans?.overdue && <Typography.Text type="danger">逾期 {sum.plans.overdue}</Typography.Text>}
          </Card>
        </Col>
        <Col xs={24} md={8}>
          <Card size="small" hoverable onClick={() => go("nas")}>
            <Statistic title="NAS 唯讀判定" value={sum.nas?.ok ?? 0} suffix={`/ ${sum.nas?.total ?? 3} 項通過`} />
            <Typography.Text type={sum.nas?.newFiles ? "danger" : "secondary"}>
              {sum.nas?.newFiles == null ? "還沒有掃描" : `最近掃描新檔 ${sum.nas.newFiles} 個`}
            </Typography.Text>
          </Card>
        </Col>
        <Col xs={24} md={8}>
          <Card size="small" hoverable onClick={() => go("signoff")}>
            <Statistic
              title="主管簽核"
              value={so ? states[so.status] : "未發起"}
              valueStyle={{ color: so?.status === "approved" ? "#3f8600" : so?.status === "rejected" ? "#cf1322" : undefined }}
            />
            <Typography.Text type="secondary">{so ? `核准 ${so.approved}/${so.signatures.length}　預定 ${so.go_live_on}` : "全部核准後自動公告上線日"}</Typography.Text>
          </Card>
        </Col>
      </Row>
      <Tabs
        activeKey={tab}
        onChange={go}
        items={[
          { key: "plans", label: "匯入計畫", children: <PlansTab users={users} onChanged={loadSummary} /> },
          { key: "nas", label: "NAS 唯讀", children: <NasTab onChanged={loadSummary} /> },
          { key: "signoff", label: "主管簽核", children: <SignoffTab admin users={users} onChanged={loadSummary} /> },
        ]}
      />
    </Card>
  );
}

export default function Page() {
  return (
    <Suspense fallback={<Card loading />}>
      <RolloutPage />
    </Suspense>
  );
}
