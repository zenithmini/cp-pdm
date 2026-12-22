"use client";

import { ArrowLeftOutlined, CopyOutlined, DeleteOutlined, PlusOutlined, ReadOutlined } from "@ant-design/icons";
import { App, Button, Card, DatePicker, Empty, Form, InputNumber, Modal, Popconfirm, Progress, Segmented, Select, Space, Table, Tabs, Tag, Typography } from "antd";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import EnrollmentView from "@/components/training/EnrollmentView";
import PathEditor from "@/components/training/PathEditor";
import { api, type TrainingEnrollment, type TrainingPath, type TrainingSettings, type TrainingSummary, type User } from "@/lib/api";
import { useCurrentUser } from "@/lib/session";

interface Mine {
  trainee: TrainingEnrollment[];
  mentees: TrainingSummary[];
  is_manager: boolean;
}
interface Board {
  rows: TrainingSummary[];
  stats: { active: number; overdue: number; pending_confirm: number; ready_final: number };
}

function SummaryTable({ rows, onOpen, testid }: { rows: TrainingSummary[]; onOpen: (id: number) => void; testid: string }) {
  return (
    <Table<TrainingSummary>
      rowKey="id"
      size="small"
      dataSource={rows}
      data-testid={testid}
      pagination={rows.length > 20 ? { pageSize: 20 } : false}
      onRow={(r) => ({ onClick: () => onOpen(r.id), style: { cursor: "pointer" } })}
      columns={[
        { title: "學員", render: (_, r) => <a data-testid={`tr-row-${r.id}`}>{r.user.display_name}</a> },
        { title: "學習路徑", dataIndex: "path_name" },
        { title: "導師", render: (_, r) => r.mentor?.display_name ?? "—" },
        { title: "目前階段", render: (_, r) => (r.status === "completed" ? "已結訓" : r.current_stage || "全部簽核，待結訓") },
        { title: "完成率", width: 160, render: (_, r) => <Progress percent={r.percent} size="small" /> },
        { title: "已簽核", width: 80, render: (_, r) => `${r.stages_signed}／${r.stage_count}` },
        { title: "測驗平均", width: 90, render: (_, r) => r.quiz_avg ?? "—" },
        {
          title: "待處理",
          width: 140,
          render: (_, r) => (
            <Space size={4}>
              {r.pending_confirm > 0 && <Tag color="processing">待確認 {r.pending_confirm}</Tag>}
              {r.ready_to_sign > 0 && <Tag color="blue">可簽核 {r.ready_to_sign}</Tag>}
            </Space>
          ),
        },
        {
          title: "到期",
          width: 140,
          render: (_, r) =>
            r.due_on ? <span style={r.overdue ? { color: "#cf1322" } : undefined}>{r.due_on}{r.overdue ? `（逾期 ${-(r.days_left ?? 0)} 天）` : ""}</span> : "—",
        },
        { title: "狀態", width: 90, render: (_, r) => <Tag color={r.status === "completed" ? "green" : r.status === "cancelled" ? "default" : "blue"}>{r.status_label}</Tag> },
      ]}
    />
  );
}

export default function TrainingPage() {
  const { message } = App.useApp();
  const me = useCurrentUser();
  const router = useRouter();
  const search = useSearchParams();
  const eid = Number(search.get("e")) || null;
  const [tab, setTab] = useState(search.get("tab") ?? "mine");
  const [mine, setMine] = useState<Mine | null>(null);
  const [board, setBoard] = useState<Board | null>(null);
  const [status, setStatus] = useState("active");
  const [paths, setPaths] = useState<TrainingPath[]>([]);
  const [users, setUsers] = useState<User[]>([]);
  const [editing, setEditing] = useState<TrainingPath | "new" | null>(null);
  const [enrollOpen, setEnrollOpen] = useState(false);
  const [settings, setSettings] = useState<TrainingSettings | null>(null);
  const [enrollForm] = Form.useForm();
  const [setForm] = Form.useForm();
  const manager = !!mine?.is_manager;

  const loadMine = useCallback(() => api<Mine>("/api/training/mine").then(setMine).catch((e) => message.error((e as Error).message)), [message]);
  const loadBoard = useCallback(() => {
    api<Board>(`/api/training/board?status=${status}`).then(setBoard).catch(() => undefined);
    api<TrainingPath[]>("/api/training/paths").then(setPaths).catch(() => undefined);
  }, [status]);
  useEffect(() => {
    loadMine();
  }, [loadMine]);
  useEffect(() => {
    if (manager) {
      loadBoard();
      api<User[]>("/api/users").then((u) => setUsers(u.filter((x) => x.is_active))).catch(() => undefined);
    }
  }, [manager, loadBoard]);

  const open = (id: number | null) => router.push(id ? `/training?e=${id}` : `/training?tab=${tab}`);
  const refresh = () => {
    loadMine();
    if (manager) loadBoard();
  };

  if (eid)
    return (
      <Space direction="vertical" style={{ width: "100%" }} size={12}>
        <Button icon={<ArrowLeftOutlined />} onClick={() => open(null)} data-testid="tr-back">返回新人訓練</Button>
        <EnrollmentView key={eid} eid={eid} onChanged={refresh} />
      </Space>
    );
  if (!mine) return <Card loading />;

  async function enroll() {
    const v = await enrollForm.validateFields();
    try {
      const r = await api<TrainingEnrollment>("/api/training/enrollments", {
        method: "POST",
        json: { user_id: v.user_id, path_id: v.path_id, mentor_id: v.mentor_id ?? null, due_on: v.due_on ? v.due_on.format("YYYY-MM-DD") : null },
      });
      message.success(`已指派給 ${r.user.display_name}`);
      setEnrollOpen(false);
      refresh();
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  async function openSettings() {
    const s = await api<TrainingSettings>("/api/training/settings");
    setSettings(s);
    setForm.setFieldsValue(s);
  }
  async function saveSettings() {
    const v = await setForm.validateFields();
    try {
      await api("/api/training/settings", { method: "PUT", json: v });
      message.success("已儲存設定");
      setSettings(null);
      loadMine();
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  async function pathAction(path: string, method: string, ok: string) {
    try {
      await api(path, { method });
      message.success(ok);
      loadBoard();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  const userOpts = users.map((u) => ({ value: u.id, label: u.display_name }));
  const items = [
    {
      key: "mine",
      label: "我的訓練",
      children: mine.trainee.length ? (
        <Space direction="vertical" style={{ width: "100%" }}>
          {mine.trainee.map((e) => (
            <Card key={e.id} size="small" hoverable onClick={() => open(e.id)} data-testid={`tr-mine-${e.id}`}>
              <Space style={{ width: "100%", justifyContent: "space-between" }}>
                <Space>
                  <ReadOutlined />
                  <Typography.Text strong>{e.path_name}</Typography.Text>
                  <Tag color={e.status === "completed" ? "green" : e.overdue ? "red" : "blue"}>{e.overdue ? "逾期" : e.status_label}</Tag>
                  <Typography.Text type="secondary">導師 {e.mentor?.display_name ?? "—"}・{e.current_stage || "全部簽核"}</Typography.Text>
                </Space>
                <Progress percent={e.percent} style={{ width: 220 }} size="small" />
              </Space>
            </Card>
          ))}
        </Space>
      ) : (
        <Empty description="目前沒有指派給你的訓練" />
      ),
    },
    ...(mine.mentees.length
      ? [{ key: "mentees", label: `我帶的學員（${mine.mentees.length}）`, children: <SummaryTable rows={mine.mentees} onOpen={open} testid="tr-mentees" /> }]
      : []),
    ...(manager
      ? [
          {
            key: "board",
            label: "進度看板",
            children: (
              <Space direction="vertical" style={{ width: "100%" }}>
                <Space wrap style={{ justifyContent: "space-between", width: "100%" }}>
                  <Space wrap>
                    <Segmented value={status} onChange={(v) => setStatus(String(v))}
                      options={[{ value: "active", label: "進行中" }, { value: "completed", label: "已結訓" }, { value: "cancelled", label: "已取消" }, { value: "all", label: "全部" }]} />
                    {board && (
                      <Typography.Text type="secondary" data-testid="tr-board-stats">
                        進行中 {board.stats.active}・逾期 {board.stats.overdue}・待導師確認 {board.stats.pending_confirm}・可結訓 {board.stats.ready_final}
                      </Typography.Text>
                    )}
                  </Space>
                  <Button type="primary" icon={<PlusOutlined />} data-testid="tr-enroll"
                    onClick={() => {
                      enrollForm.resetFields();
                      setEnrollOpen(true);
                    }}>
                    指派
                  </Button>
                </Space>
                <SummaryTable rows={board?.rows ?? []} onOpen={open} testid="tr-board" />
              </Space>
            ),
          },
          {
            key: "paths",
            label: "學習路徑",
            children: (
              <Space direction="vertical" style={{ width: "100%" }}>
                <Space>
                  <Button type="primary" icon={<PlusOutlined />} onClick={() => setEditing("new")} data-testid="tr-path-new">新增路徑</Button>
                  <Button onClick={() => pathAction("/api/training/paths/template", "POST", "已建立預設路徑")} data-testid="tr-path-template">
                    建立預設路徑（機構設計新人）
                  </Button>
                </Space>
                <Table<TrainingPath>
                  rowKey="id"
                  size="small"
                  pagination={false}
                  dataSource={paths}
                  data-testid="tr-paths"
                  columns={[
                    { title: "名稱", render: (_, p) => <a onClick={() => setEditing(p)} data-testid={`tr-path-${p.id}`}>{p.name}</a> },
                    { title: "對象", dataIndex: "audience" },
                    { title: "階段", dataIndex: "stage_count", width: 60 },
                    { title: "項目", dataIndex: "item_count", width: 60 },
                    { title: "題目", dataIndex: "question_count", width: 60 },
                    { title: "進行中", dataIndex: "active_enrollments", width: 70 },
                    { title: "狀態", width: 70, render: (_, p) => (p.is_active ? <Tag color="green">啟用</Tag> : <Tag>停用</Tag>) },
                    {
                      title: "",
                      width: 100,
                      render: (_, p) => (
                        <Space size={0}>
                          <Button size="small" type="text" icon={<CopyOutlined />} title="複製"
                            onClick={() => pathAction(`/api/training/paths/${p.id}/copy`, "POST", "已複製")} />
                          <Popconfirm title="刪除這條學習路徑？" onConfirm={() => pathAction(`/api/training/paths/${p.id}`, "DELETE", "已刪除")}>
                            <Button size="small" type="text" danger icon={<DeleteOutlined />} />
                          </Popconfirm>
                        </Space>
                      ),
                    },
                  ]}
                />
              </Space>
            ),
          },
        ]
      : []),
  ];

  return (
    <Card
      title="新人訓練"
      extra={me.role === "admin" && <Button onClick={openSettings} data-testid="tr-settings">設定</Button>}
    >
      <Tabs activeKey={items.some((i) => i.key === tab) ? tab : "mine"} onChange={setTab} items={items} />

      <PathEditor path={editing} onClose={() => setEditing(null)} onSaved={loadBoard} />

      <Modal title="指派學習路徑" open={enrollOpen} onOk={enroll} onCancel={() => setEnrollOpen(false)} okText="指派" destroyOnClose>
        <Form form={enrollForm} layout="vertical">
          <Form.Item name="user_id" label="學員" rules={[{ required: true }]}>
            <Select showSearch optionFilterProp="label" options={userOpts} data-testid="tr-enroll-user" />
          </Form.Item>
          <Form.Item name="path_id" label="學習路徑" rules={[{ required: true }]}>
            <Select options={paths.filter((p) => p.is_active).map((p) => ({ value: p.id, label: p.name }))} data-testid="tr-enroll-path" />
          </Form.Item>
          <Form.Item name="mentor_id" label="導師">
            <Select allowClear showSearch optionFilterProp="label" options={userOpts} data-testid="tr-enroll-mentor" />
          </Form.Item>
          <Form.Item name="due_on" label="到期日">
            <DatePicker style={{ width: "100%" }} data-testid="tr-enroll-due" />
          </Form.Item>
        </Form>
      </Modal>

      <Modal title="新人訓練設定" open={!!settings} onOk={saveSettings} onCancel={() => setSettings(null)} okText="儲存" destroyOnClose>
        <Form form={setForm} layout="vertical">
          <Form.Item name="manager_ids" label="訓練主管（管理員以外，可以建立路徑、指派與結訓）">
            <Select mode="multiple" showSearch optionFilterProp="label" options={userOpts} />
          </Form.Item>
          <Form.Item name="remind_days" label="到期前幾天提醒" rules={[{ required: true }]}>
            <InputNumber min={0} max={30} />
          </Form.Item>
          <Form.Item name="default_pass_score" label="預設及格分數" rules={[{ required: true }]}>
            <InputNumber min={50} max={100} />
          </Form.Item>
        </Form>
      </Modal>
    </Card>
  );
}
