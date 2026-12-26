"use client";

import { CopyOutlined, KeyOutlined, PlusOutlined, SyncOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Form, Input, InputNumber, Modal, Popconfirm, Select, Space, Switch, Table, Tag, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { api, type Group, ROLES, type Role, type TsRate, type User } from "@/lib/api";
import { useCurrentUser } from "@/lib/session";

export default function UsersPage() {
  const me = useCurrentUser();
  const { message } = App.useApp();
  const [users, setUsers] = useState<User[]>([]);
  const [editing, setEditing] = useState<User | "new" | null>(null);
  const [form] = Form.useForm();
  const [ldap, setLdap] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [jobs, setJobs] = useState<Group[]>([]);
  const [picked, setPicked] = useState<number[]>([]);
  const [job, setJob] = useState<number>();
  const [onlyNoJob, setOnlyNoJob] = useState(false);
  const [approveRole, setApproveRole] = useState<Record<number, Role>>({});
  const [temp, setTemp] = useState<{
    username: string;
    display_name: string;
    temporary_password: string;
  } | null>(null);

  const [rates, setRates] = useState<Record<number, TsRate>>({});
  const loadRates = useCallback(async () => {
    const r = await api<{ items: TsRate[] }>("/api/timesheets/rates").catch(() => ({ items: [] as TsRate[] }));
    setRates(Object.fromEntries(r.items.map((x) => [x.user_id, x])));
  }, []);
  async function saveRate(u: User, v: number | null) {
    if ((rates[u.id]?.hourly_rate ?? null) === v) return;
    try {
      await api(`/api/users/${u.id}/hourly-rate`, { method: "PUT", json: { hourly_rate: v } });
      message.success(`已更新 ${u.display_name} 的時薪`);
      loadRates();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  const load = useCallback(async () => {
    setUsers(await api("/api/users"));
    api<Group[]>("/api/groups")
      .then((gs) => setJobs(gs.filter((g) => Object.keys(g.permissions).length)))
      .catch(() => {});
    loadRates();
    window.dispatchEvent(new Event("pdm:user-changed"));
  }, [loadRates]);
  useEffect(() => {
    load();
    api<{ ldap_enabled: boolean }>("/api/auth/config").then((c) => setLdap(c.ldap_enabled));
  }, [load]);
  const current = editing && editing !== "new" ? editing : null;
  const isLdap = current?.auth_source === "ldap";
  const syncedAt = current?.synced_at;

  async function syncNow() {
    setSyncing(true);
    try {
      const r = await api<{
        created: number;
        updated: number;
        disabled: number;
        errors: string[];
      }>("/api/system/ldap-sync", { method: "POST" });
      message.success(`同步完成：新增 ${r.created}、更新 ${r.updated}、停用 ${r.disabled} 人${r.errors.length ? `，${r.errors.length} 筆錯誤` : ""}`);
      load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSyncing(false);
    }
  }

  async function useLdap(u: User) {
    try {
      await api(`/api/users/${u.id}/use-ldap`, { method: "POST" });
      message.success(`${u.username} 已改用 AD 登入，原本的 PDM 密碼失效`);
      setEditing(null);
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function assignJob() {
    try {
      await api("/api/users/assign-job", { method: "POST", json: { user_ids: picked, group_id: job } });
      message.success(`已指定 ${picked.length} 人的職務`);
      setPicked([]);
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function approve(u: User) {
    const role = approveRole[u.id] ?? "viewer";
    try {
      await api(`/api/users/${u.id}/approve`, {
        method: "POST",
        json: { role },
      });
      message.success(`已核准 ${u.display_name}（${ROLES[role]}），請通知本人可以登入`);
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function reject(u: User) {
    try {
      await api(`/api/users/${u.id}/reject`, { method: "POST" });
      message.success(`已拒絕 ${u.username} 的申請`);
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function resetPassword(u: User) {
    try {
      const r = await api<{ username: string; temporary_password: string }>(`/api/users/${u.id}/reset-password`, { method: "POST" });
      setEditing(null);
      setTemp({ ...r, display_name: u.display_name });
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  if (me.role !== "admin") return <Card>只有管理員可以管理使用者。</Card>;

  async function save() {
    const v = await form.validateFields();
    try {
      if (editing === "new") {
        await api("/api/users", { method: "POST", json: v });
      } else if (editing && editing.auth_source === "ldap") {
        await api(`/api/users/${editing.id}`, {
          method: "PATCH",
          json: { is_active: v.is_active, department: v.department ?? "" },
        });
      } else if (editing) {
        const body: Record<string, unknown> = {
          display_name: v.display_name,
          email: v.email ?? "",
          department: v.department ?? "",
          role: v.role,
          is_active: v.is_active,
        };
        if (v.password) body.password = v.password;
        await api(`/api/users/${editing.id}`, { method: "PATCH", json: body });
      }
      message.success("已儲存");
      setEditing(null);
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  const roleOptions = Object.entries(ROLES).map(([value, label]) => ({
    value,
    label,
  }));
  const pending = users.filter((u) => u.pending_approval);
  const active = users.filter((u) => !u.pending_approval);
  const noJob = active.filter((u) => u.is_active && u.needs_job);
  const canReset = current && current.auth_source !== "ldap" && current.id !== me.id;

  return (
    <Space direction="vertical" size="middle" style={{ width: "100%" }}>
      {pending.length > 0 && (
        <Card title={`待核准的申請（${pending.length}）`}>
          <Table<User>
            rowKey="id"
            dataSource={pending}
            pagination={false}
            size="small"
            columns={[
              { title: "帳號", dataIndex: "username" },
              { title: "姓名", dataIndex: "display_name" },
              {
                title: "單位",
                dataIndex: "department",
                render: (d) => d || "—",
              },
              { title: "Email", dataIndex: "email", render: (e) => e || "—" },
              {
                title: "申請時間",
                dataIndex: "created_at",
                render: (t) => dayjs(t).format("YYYY-MM-DD HH:mm"),
              },
              {
                title: "開通角色",
                render: (_, u) => (
                  <Select
                    aria-label={`${u.username} 的角色`}
                    size="small"
                    style={{ width: 110 }}
                    value={approveRole[u.id] ?? "viewer"}
                    options={roleOptions}
                    onChange={(r: Role) => setApproveRole((m) => ({ ...m, [u.id]: r }))}
                  />
                ),
              },
              {
                title: "",
                render: (_, u) => (
                  <Space>
                    <Button type="primary" size="small" onClick={() => approve(u)}>
                      核准
                    </Button>
                    <Popconfirm title={`拒絕 ${u.username} 的申請？`} description="帳號會直接刪除，本人可以重新申請" onConfirm={() => reject(u)}>
                      <Button danger size="small">
                        拒絕
                      </Button>
                    </Popconfirm>
                  </Space>
                ),
              },
            ]}
          />
        </Card>
      )}
      <Card
        title="使用者管理"
        extra={
          <Space>
            {ldap && (
              <Button icon={<SyncOutlined />} loading={syncing} onClick={syncNow}>
                立即同步 AD
              </Button>
            )}
            <Button
              icon={<PlusOutlined />}
              onClick={() => {
                form.resetFields();
                setEditing("new");
              }}
            >
              {ldap ? "新增本機帳號" : "新增使用者"}
            </Button>
          </Space>
        }
      >
        {noJob.length > 0 && (
          <Alert
            type="warning"
            showIcon
            style={{ marginBottom: 12 }}
            data-testid="need-job-alert"
            message={`${noJob.length} 位待設定職務：${noJob
              .slice(0, 8)
              .map((u) => u.display_name)
              .join("、")}${noJob.length > 8 ? "…" : ""}`}
            description={
              jobs.length ? (
                "沒有職務的人登入後只能使用我的帳號與說明中心。勾選人員後選擇職務，可以一次指定多人。"
              ) : (
                <>
                  還沒有任何職務，請先到 <Link href="/groups">群組／職務</Link> 套用範本建立職務，再回來指定人員。
                </>
              )
            }
            action={
              <Button
                size="small"
                data-testid="pick-no-job"
                onClick={() => {
                  setOnlyNoJob(true);
                  setPicked(noJob.map((u) => u.id));
                }}
              >
                全部勾選
              </Button>
            }
          />
        )}
        <Space wrap style={{ marginBottom: 12 }}>
          <Select
            style={{ width: 220 }}
            placeholder="選擇職務"
            value={job}
            onChange={setJob}
            options={jobs.map((g) => ({ value: g.id, label: g.ldap_group ? `${g.name}（AD 同步）` : g.name, disabled: !!g.ldap_group }))}
            data-testid="job-select"
          />
          <Button type="primary" disabled={!picked.length || !job} onClick={assignJob} data-testid="assign-job">
            指定職務（已勾選 {picked.length} 人）
          </Button>
          <Switch checked={onlyNoJob} onChange={setOnlyNoJob} aria-label="只看待設定職務" />
          只看待設定職務
        </Space>
        <Table<User>
          rowKey="id"
          dataSource={onlyNoJob ? noJob : active}
          pagination={false}
          scroll={{ x: 1000 }}
          rowSelection={{
            selectedRowKeys: picked,
            onChange: (ks) => setPicked(ks as number[]),
            getCheckboxProps: (u) => ({ disabled: u.role === "admin" || !u.is_active }),
          }}
          onRow={(u) => ({
            onClick: () => {
              form.setFieldsValue({ ...u, password: "" });
              setEditing(u);
            },
            style: { cursor: "pointer" },
          })}
          columns={[
            { title: "帳號", dataIndex: "username" },
            { title: "姓名", dataIndex: "display_name" },
            { title: "單位", dataIndex: "department", render: (d) => d || "—" },
            { title: "Email", dataIndex: "email", render: (e) => e || "—" },
            { title: "角色", dataIndex: "role", render: (r: Role) => ROLES[r] },
            {
              title: "職務",
              key: "jobs",
              render: (_, u) =>
                u.role === "admin" ? (
                  <Typography.Text type="secondary">全部模組</Typography.Text>
                ) : u.jobs.length ? (
                  u.jobs.map((j) => (
                    <Tag key={j} color="orange">
                      {j}
                    </Tag>
                  ))
                ) : (
                  <Tag color="red">待設定職務</Tag>
                ),
            },
            {
              title: "時薪",
              key: "rate",
              width: 120,
              render: (_, u) => (
                <span onClick={(e) => e.stopPropagation()}>
                  <InputNumber
                    size="small"
                    min={0}
                    step={50}
                    style={{ width: 100 }}
                    data-testid={`rate-${u.username}`}
                    value={rates[u.id]?.hourly_rate ?? undefined}
                    placeholder={rates[u.id]?.effective_rate != null ? `預設 ${rates[u.id]?.effective_rate}` : "未設"}
                    onBlur={(e) => {
                      const raw = e.target.value.replace(/,/g, "");
                      const v = raw === "" ? null : Number(raw);
                      if (v === null || !Number.isNaN(v)) saveRate(u, v);
                    }}
                  />
                </span>
              ),
            },
            {
              title: "來源",
              dataIndex: "auth_source",
              render: (a: string, u) =>
                a === "ldap" ? (
                  <Tag color="blue" title={u.synced_at ? `最後同步 ${dayjs(u.synced_at).format("YYYY-MM-DD HH:mm")}` : undefined}>
                    AD
                  </Tag>
                ) : (
                  <Tag>本機</Tag>
                ),
            },
            {
              title: "狀態",
              dataIndex: "is_active",
              render: (a, u) => (
                <Space size={4} wrap>
                  {a ? <Tag color="green">啟用</Tag> : <Tag>停用</Tag>}
                  {u.reset_requested_at && (
                    <Tag color="orange" title={`申請時間 ${dayjs(u.reset_requested_at).format("YYYY-MM-DD HH:mm")}`}>
                      申請重設密碼
                    </Tag>
                  )}
                  {u.must_change_password && <Tag>待本人改密碼</Tag>}
                </Space>
              ),
            },
            {
              title: "",
              key: "handover",
              width: 64,
              render: (_, u) => (
                <span onClick={(e) => e.stopPropagation()}>
                  <Link href={`/access-review?tab=handover&user=${u.id}`} data-testid={`handover-${u.username}`}>
                    交接
                  </Link>
                </span>
              ),
            },
          ]}
        />
        <Modal title={editing === "new" ? "新增使用者" : "編輯使用者"} open={!!editing} onOk={save} onCancel={() => setEditing(null)} forceRender>
          {isLdap && (
            <Alert
              type="info"
              showIcon
              style={{ marginBottom: 16 }}
              message="AD 帳號：姓名、Email、密碼由 AD 管理，角色依 AD 的 PDM 群組決定"
              description={`這裡只能停用；停用後即使 AD 帳號仍有效也不能登入。${
                syncedAt ? `最後同步：${dayjs(syncedAt).format("YYYY-MM-DD HH:mm")}` : ""
              }`}
            />
          )}
          {ldap && editing && editing !== "new" && editing.auth_source !== "ldap" && editing.id !== me.id && (
            <Alert
              type="warning"
              style={{ marginBottom: 16 }}
              message="這是 PDM 本機帳號"
              action={
                <Popconfirm
                  title={`把 ${editing.username} 改成用 AD 登入？`}
                  description="帳號名稱必須與 AD 登入名稱相同；改完後原本的 PDM 密碼失效"
                  onConfirm={() => useLdap(editing)}
                >
                  <Button size="small">改用 AD 登入</Button>
                </Popconfirm>
              }
            />
          )}
          {canReset && (
            <Alert
              type={current.reset_requested_at ? "warning" : "info"}
              style={{ marginBottom: 16 }}
              message={current.reset_requested_at ? `${current.display_name} 申請重設密碼` : "忘記密碼？"}
              description="產生一組臨時密碼，當面或口頭告訴本人；本人登入後必須馬上改成自己的密碼"
              action={
                <Popconfirm title={`重設 ${current.username} 的密碼？`} description="原本的密碼會立刻失效" onConfirm={() => resetPassword(current)}>
                  <Button size="small" icon={<KeyOutlined />}>
                    產生臨時密碼
                  </Button>
                </Popconfirm>
              }
            />
          )}
          <Form
            form={form}
            layout="vertical"
            initialValues={{
              role: "engineer",
              is_active: true,
              email: "",
              department: "",
            }}
          >
            <Form.Item
              name="username"
              label="帳號"
              rules={[
                {
                  required: true,
                  pattern: /^[A-Za-z0-9_.-]{2,}$/,
                  message: "英數字，至少 2 個字",
                },
              ]}
            >
              <Input disabled={editing !== "new"} />
            </Form.Item>
            <Form.Item name="display_name" label="姓名" rules={[{ required: true }]}>
              <Input disabled={isLdap} />
            </Form.Item>
            <Form.Item name="department" label="單位">
              <Input placeholder="例：機構課" />
            </Form.Item>
            <Form.Item
              name="email"
              label="Email"
              extra="審核通知會寄到這裡（需要系統設定 SMTP）；沒有個人信箱可留空"
              rules={[{ type: "email", message: "Email 格式不正確" }]}
            >
              <Input disabled={isLdap} />
            </Form.Item>
            {!isLdap && (
              <Form.Item
                name="password"
                label={editing === "new" ? "初始密碼" : "新密碼（不改請留空）"}
                extra="本人第一次登入時必須改成自己的密碼"
                rules={[
                  {
                    required: editing === "new",
                    min: 8,
                    message: "至少 8 個字元",
                  },
                ]}
              >
                <Input.Password autoComplete="new-password" />
              </Form.Item>
            )}
            <Form.Item name="role" label="角色" extra={isLdap ? "由 AD 群組決定" : undefined}>
              <Select options={roleOptions} disabled={isLdap} />
            </Form.Item>
            {editing !== "new" && (
              <Form.Item name="is_active" label="啟用" valuePropName="checked">
                <Switch />
              </Form.Item>
            )}
          </Form>
        </Modal>
        <Modal
          title="臨時密碼"
          open={!!temp}
          onOk={() => setTemp(null)}
          onCancel={() => setTemp(null)}
          okText="我已告知本人"
          cancelButtonProps={{ style: { display: "none" } }}
          maskClosable={false}
        >
          {temp && (
            <>
              <p>
                {temp.display_name}（{temp.username}）的臨時密碼：
              </p>
              <Space style={{ marginBottom: 16 }}>
                <Typography.Text code style={{ fontSize: 22, letterSpacing: 2 }} data-testid="temp-password">
                  {temp.temporary_password}
                </Typography.Text>
                <Button
                  icon={<CopyOutlined />}
                  onClick={() => navigator.clipboard?.writeText(temp.temporary_password).then(() => message.success("已複製"))}
                >
                  複製
                </Button>
              </Space>
              <Alert
                type="warning"
                showIcon
                message="請當面或口頭告知本人，不要寄到單位共用信箱"
                description="這組密碼只顯示這一次；本人用它登入後，系統會要求馬上改成自己的密碼。"
              />
            </>
          )}
        </Modal>
      </Card>
    </Space>
  );
}
