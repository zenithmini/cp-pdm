"use client";

import { CheckCircleOutlined, DownloadOutlined, ExclamationCircleOutlined, ReloadOutlined, SafetyOutlined, WarningOutlined } from "@ant-design/icons";
import {
  Alert,
  App,
  Badge,
  Button,
  Card,
  Checkbox,
  Col,
  Empty,
  Form,
  Input,
  List,
  Modal,
  Row,
  Segmented,
  Select,
  Space,
  Statistic,
  Steps,
  Table,
  Tabs,
  Tag,
  Tooltip,
  Typography,
} from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import {
  api,
  authUrl,
  DOC_TYPES,
  ROLES,
  type AccessChecks,
  type AccessOverview,
  type AccessRow,
  type HandoverInfo,
  type HandoverResult,
  type Project,
  type SimResult,
  type User,
} from "@/lib/api";
import { projectFilterOptions } from "@/lib/projects";

const STATUS: Record<AccessRow["status"], { color: string; label: string }> = {
  active: { color: "green", label: "啟用" },
  disabled: { color: "default", label: "停用" },
  pending: { color: "orange", label: "待核准" },
};

function userLabel(u: User) {
  return `${u.display_name}（${u.username}）${u.department ? `・${u.department}` : ""}${u.is_active ? "" : "・停用"}`;
}

// ---------- 權限總覽 ----------

function OverviewTab() {
  const { message } = App.useApp();
  const [data, setData] = useState<AccessOverview | null>(null);
  const [dept, setDept] = useState<string | undefined>();
  const [role, setRole] = useState<string | undefined>();
  const [status, setStatus] = useState<string>("active");
  const [q, setQ] = useState("");

  const load = useCallback(() => {
    api<AccessOverview>("/api/access-review/overview").then(setData).catch((e) => message.error(e.message));
  }, [message]);
  useEffect(load, [load]);

  const rows = useMemo(() => {
    const s = q.trim().toLowerCase();
    return (data?.rows ?? []).filter(
      (r) =>
        (dept === undefined || r.department === dept) &&
        (!role || r.role === role) &&
        (status === "all" || r.status === status) &&
        (!s || [r.username, r.display_name, r.email, ...r.groups].some((x) => x.toLowerCase().includes(s))),
    );
  }, [data, dept, role, status, q]);

  return (
    <>
      <Space wrap style={{ marginBottom: 12 }}>
        <Select
          allowClear
          placeholder="全部部門"
          style={{ width: 160 }}
          value={dept}
          onChange={setDept}
          data-testid="ov-dept"
          options={(data?.departments ?? []).map((d) => ({ value: d, label: d || "未填部門" }))}
        />
        <Select allowClear placeholder="全部角色" style={{ width: 120 }} value={role} onChange={setRole} options={Object.entries(ROLES).map(([value, label]) => ({ value, label }))} />
        <Segmented
          value={status}
          onChange={(v) => setStatus(v as string)}
          options={[
            { value: "active", label: "啟用" },
            { value: "disabled", label: "停用" },
            { value: "pending", label: "待核准" },
            { value: "all", label: "全部" },
          ]}
        />
        <Input.Search allowClear placeholder="帳號、姓名、Email、群組" style={{ width: 220 }} value={q} onChange={(e) => setQ(e.target.value)} />
        <Button icon={<ReloadOutlined />} onClick={load} />
        <Button icon={<DownloadOutlined />} href={authUrl("/api/access-review/overview.xlsx")} data-testid="ov-export">
          匯出 Excel（依部門）
        </Button>
        <Typography.Text type="secondary">共 {rows.length} 人</Typography.Text>
      </Space>
      <Table<AccessRow>
        rowKey="id"
        size="small"
        loading={!data}
        dataSource={rows}
        pagination={{ pageSize: 50, hideOnSinglePage: true }}
        data-testid="ov-table"
        tableLayout="fixed"
        scroll={{ x: 1200 }}
        columns={[
          {
            title: "同仁",
            width: 210,
            render: (_, r) => (
              <Space size={4}>
                {r.flags.length > 0 && (
                  <Tooltip title={r.flags.map((f) => f.title).join("\n")}>
                    <Badge status={r.flags.some((f) => f.level === "error") ? "error" : "warning"} />
                  </Tooltip>
                )}
                <div>
                  {r.display_name}
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    {" "}
                    {r.username}
                  </Typography.Text>
                  <div style={{ fontSize: 12 }}>{r.email ? <Typography.Text type="secondary">{r.email}</Typography.Text> : <Typography.Text type="danger">未填 Email</Typography.Text>}</div>
                </div>
              </Space>
            ),
          },
          { title: "部門", dataIndex: "department", width: 90, render: (d) => d || <Typography.Text type="secondary">未填</Typography.Text> },
          {
            title: "角色",
            width: 110,
            render: (_, r) => (
              <Space size={2}>
                <Tag color={r.role === "admin" ? "red" : r.role === "engineer" ? "blue" : "default"}>{ROLES[r.role]}</Tag>
                {r.auth_source === "ldap" && <Tag>AD</Tag>}
              </Space>
            ),
          },
          { title: "狀態", width: 70, render: (_, r) => <Tag color={STATUS[r.status].color}>{STATUS[r.status].label}</Tag> },
          { title: "群組", width: 140, render: (_, r) => (r.groups.length ? r.groups.map((g) => <Tag key={g}>{g}</Tag>) : "—") },
          {
            title: "職務權限",
            width: 190,
            render: (_, r) => (
              <div style={{ fontSize: 12 }}>
                {r.permissions.map((p) => (
                  <div key={p}>{p}</div>
                ))}
              </div>
            ),
          },
          {
            title: "會被派到的審核關卡",
            width: 240,
            render: (_, r) =>
              r.steps.length ? (
                <div style={{ fontSize: 12 }}>
                  {r.steps.map((s) => (
                    <div key={s}>{s}</div>
                  ))}
                </div>
              ) : (
                "—"
              ),
          },
          { title: "代理", width: 160, render: (_, r) => (r.delegations.length ? <div style={{ fontSize: 12 }}>{r.delegations.map((d) => <div key={d}>{d}</div>)}</div> : "—") },
          {
            title: "最後登入",
            width: 100,
            render: (_, r) =>
              r.last_login ? (
                <Tooltip title={dayjs(r.last_login).format("YYYY-MM-DD HH:mm")}>{dayjs(r.last_login).format("YYYY-MM-DD")}</Tooltip>
              ) : (
                <Typography.Text type="secondary">從未登入</Typography.Text>
              ),
          },
        ]}
      />
    </>
  );
}

// ---------- 異常檢查 ----------

function ChecksTab() {
  const { message, modal } = App.useApp();
  const [data, setData] = useState<AccessChecks | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => {
    api<AccessChecks>("/api/access-review/checks").then(setData).catch((e) => message.error(e.message));
  }, [message]);
  useEffect(load, [load]);

  const record = async () => {
    setBusy(true);
    try {
      const r = await api<{ status: string; recorded: boolean; errors: number; warnings: number }>("/api/access-review/checks/record", { method: "POST" });
      if (!r.recorded) {
        modal.info({ title: "尚未載入上線驗收項目", content: "請先到「上線驗收」載入預設項目，再寫入檢查結果。" });
      } else {
        modal.success({
          title: r.status === "pass" ? "已寫入：通過" : "已寫入：不通過",
          content: (
            <>
              「全部門帳號與權限」記錄為{r.status === "pass" ? "通過" : "不通過"}（錯誤 {r.errors} 項、警告 {r.warnings} 項）。
              <br />
              <Link href="/go-live">前往上線驗收</Link>
            </>
          ),
        });
      }
      load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <Row gutter={16} style={{ marginBottom: 16 }} align="middle">
        <Col>
          <Card size="small" style={{ minWidth: 140 }}>
            <Statistic title="錯誤（會擋送審）" value={data?.errors ?? 0} valueStyle={{ color: data?.errors ? "#cf1322" : "#3f8600" }} prefix={<ExclamationCircleOutlined />} />
          </Card>
        </Col>
        <Col>
          <Card size="small" style={{ minWidth: 140 }}>
            <Statistic title="警告" value={data?.warnings ?? 0} valueStyle={{ color: data?.warnings ? "#d48806" : undefined }} prefix={<WarningOutlined />} />
          </Card>
        </Col>
        <Col flex="auto" />
        <Col>
          <Space>
            <Button icon={<ReloadOutlined />} onClick={load}>
              重新檢查
            </Button>
            <Button type="primary" icon={<SafetyOutlined />} loading={busy} onClick={record} data-testid="checks-record">
              寫入上線驗收
            </Button>
          </Space>
        </Col>
      </Row>
      {data && !data.items.length ? (
        <Alert type="success" showIcon icon={<CheckCircleOutlined />} message="沒有發現異常" />
      ) : (
        <List
          loading={!data}
          bordered
          dataSource={data?.items ?? []}
          data-testid="checks-list"
          renderItem={(c) => (
            <List.Item
              data-testid={`check-${c.code}`}
              actions={c.link ? [<Link key="go" href={c.link}>前往設定</Link>] : []}
            >
              <List.Item.Meta
                avatar={c.level === "error" ? <Tag color="red">錯誤</Tag> : <Tag color="gold">警告</Tag>}
                title={c.title}
                description={
                  <>
                    <div>{c.detail}</div>
                    {c.users.length > 0 && (
                      <div style={{ marginTop: 4 }}>
                        {c.users.slice(0, 20).map((u) => (
                          <Tag key={u.id}>{u.name}</Tag>
                        ))}
                        {c.users.length > 20 && <Typography.Text type="secondary">…等 {c.users.length} 人</Typography.Text>}
                      </div>
                    )}
                  </>
                }
              />
            </List.Item>
          )}
        />
      )}
    </>
  );
}

// ---------- 流程試算 ----------

function SimulateTab({ users, projects }: { users: User[]; projects: Project[] }) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [res, setRes] = useState<SimResult | null>(null);
  const [busy, setBusy] = useState(false);

  const run = async () => {
    const v = await form.validateFields();
    const attributes: Record<string, string> = {};
    for (const line of (v.attrs || "").split("\n")) {
      const [k, ...rest] = line.split("=");
      if (k?.trim()) attributes[k.trim()] = rest.join("=").trim();
    }
    setBusy(true);
    try {
      setRes(
        await api<SimResult>("/api/access-review/simulate", {
          method: "POST",
          json: { kind: v.kind, doc_type: v.doc_type || null, project_id: v.project_id || null, submitter_id: v.submitter_id, attributes },
        }),
      );
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Row gutter={24}>
      <Col flex="320px">
        <Form form={form} layout="vertical" initialValues={{ kind: "release", doc_type: "drawing_2d" }}>
          <Form.Item name="kind" label="審核種類">
            <Segmented
              options={[
                { value: "release", label: "文件發行" },
                { value: "ecr", label: "工程變更 ECR" },
              ]}
            />
          </Form.Item>
          <Form.Item name="doc_type" label="文件類型">
            <Select allowClear options={Object.entries(DOC_TYPES).map(([value, label]) => ({ value, label }))} />
          </Form.Item>
          <Form.Item name="project_id" label="專案" extra="專案有指定審核流程時用專案的，否則用預設流程">
            <Select allowClear showSearch optionFilterProp="label" placeholder="不指定" options={projectFilterOptions(projects)} />
          </Form.Item>
          <Form.Item name="submitter_id" label="送審人" rules={[{ required: true, message: "請選送審人" }]}>
            <Select
              showSearch
              optionFilterProp="label"
              data-testid="sim-submitter"
              options={users.filter((u) => u.is_active).map((u) => ({ value: u.id, label: userLabel(u) }))}
            />
          </Form.Item>
          <Form.Item name="attrs" label="文件屬性（選填）" extra="每行一個，例如：外包廠商=大成">
            <Input.TextArea rows={3} placeholder="外包廠商=大成" />
          </Form.Item>
          <Button type="primary" onClick={run} loading={busy} data-testid="sim-run">
            試算
          </Button>
        </Form>
      </Col>
      <Col flex="auto">
        {!res ? (
          <Empty description="選擇條件後按「試算」，看送審會走哪幾關、誰能簽" />
        ) : (
          <div data-testid="sim-result">
            {res.template && (
              <Typography.Paragraph>
                使用範本：<b>{res.template.name}</b>
                {res.template.from_project ? <Tag style={{ marginLeft: 8 }}>專案指定</Tag> : res.template.is_default ? <Tag style={{ marginLeft: 8 }}>預設</Tag> : null}
              </Typography.Paragraph>
            )}
            {res.error ? (
              <Alert type="error" showIcon message={res.error} style={{ marginBottom: 12 }} />
            ) : (
              <Alert type="success" showIcon message="可以送審；試算不會建立任何資料" style={{ marginBottom: 12 }} />
            )}
            <Steps
              direction="vertical"
              size="small"
              current={-1}
              items={res.steps.map((s) => ({
                status: !s.applies ? "wait" : s.groups.some((g) => g.blocked) ? "error" : "process",
                title: (
                  <Space>
                    <span style={{ color: s.applies ? undefined : "#999" }}>{s.applies ? `第 ${s.order} 關：${s.name}` : s.name}</span>
                    {!s.applies && <Tag>跳過</Tag>}
                  </Space>
                ),
                description: !s.applies ? (
                  <Typography.Text type="secondary">{s.reason}</Typography.Text>
                ) : (
                  <div data-testid={`sim-step-${s.order}`}>
                    {s.condition && (
                      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                        條件：{s.condition}
                      </Typography.Text>
                    )}
                    {s.groups.map((g) => (
                      <Card key={g.group} size="small" style={{ marginTop: 6, borderColor: g.blocked ? "#ff4d4f" : undefined }}>
                        <Space wrap>
                          <b>{g.group}</b>
                          <Tag>{g.mode === "all" ? "全部都要簽" : "任一人簽即可"}</Tag>
                          {g.blocked && <Tag color="red">沒有可簽人，會被擋下</Tag>}
                          {g.excluded_submitter && <Typography.Text type="secondary">（送審人本人已排除）</Typography.Text>}
                        </Space>
                        <div style={{ marginTop: 4 }}>
                          {g.approvers.map((a) => (
                            <Tag key={a.id} color="blue" style={{ marginBottom: 4 }}>
                              {a.name}
                              {a.delegates.length > 0 && `（今天由 ${a.delegates.join("、")} 代理）`}
                            </Tag>
                          ))}
                        </div>
                      </Card>
                    ))}
                  </div>
                ),
              }))}
            />
          </div>
        )}
      </Col>
    </Row>
  );
}

// ---------- 離職交接 ----------

function HandoverTab({ users, initialUser, reloadUsers }: { users: User[]; initialUser?: number; reloadUsers: () => void }) {
  const { message, modal } = App.useApp();
  const [uid, setUid] = useState<number | undefined>(initialUser);
  const [info, setInfo] = useState<HandoverInfo | null>(null);
  const [succ, setSucc] = useState<number | undefined>();
  const [cats, setCats] = useState<string[]>([]);
  const [groups, setGroups] = useState(true);
  const [delegate, setDelegate] = useState(true);
  const [disable, setDisable] = useState(true);
  const [busy, setBusy] = useState(false);

  const load = useCallback(
    (id: number) => {
      api<HandoverInfo>(`/api/access-review/handover/${id}`)
        .then((d) => {
          setInfo(d);
          setCats(d.transferable.filter((c) => c.items.length).map((c) => c.key));
        })
        .catch((e) => message.error(e.message));
    },
    [message],
  );
  useEffect(() => {
    if (uid) load(uid);
    else setInfo(null);
  }, [uid, load]);
  useEffect(() => setUid(initialUser), [initialUser]);

  const manualCount = info?.manual.reduce((n, c) => n + c.items.length, 0) ?? 0;
  const moveCount = info?.transferable.filter((c) => cats.includes(c.key)).reduce((n, c) => n + c.items.length, 0) ?? 0;
  const ldapGroups = info?.groups.filter((g) => g.ldap_group) ?? [];

  const submit = () => {
    if (!info || !succ) return;
    const s = users.find((u) => u.id === succ);
    modal.confirm({
      title: `把 ${info.user.name} 的工作交給 ${s?.display_name}？`,
      content: (
        <div>
          <div>移轉 {moveCount} 項{groups && info.groups.length ? `；群組 ${info.groups.map((g) => g.name).join("、")} 改由接手人擔任` : ""}{delegate ? "；設接手人為代理人" : ""}。</div>
          {disable && <div>完成後<b>停用 {info.user.name} 的帳號</b>。</div>}
          {disable && manualCount > 0 && <Alert style={{ marginTop: 8 }} type="warning" showIcon message={`還有 ${manualCount} 項需要本人處理（簽出、送審單或紙本圖），停用前建議先處理`} />}
        </div>
      ),
      okText: "確定交接",
      onOk: async () => {
        setBusy(true);
        try {
          const r = await api<HandoverResult>(`/api/access-review/handover/${info.user.id}`, {
            method: "POST",
            json: { successor_id: succ, categories: cats, replace_in_groups: groups, delegate_reviews: delegate, disable },
          });
          message.success(`已移轉 ${r.total} 項${r.groups.length ? `，更新 ${r.groups.length} 個群組` : ""}${r.disabled ? "，帳號已停用" : ""}`);
          load(info.user.id);
          reloadUsers();
        } catch (e) {
          message.error((e as Error).message);
        } finally {
          setBusy(false);
        }
      },
    });
  };

  return (
    <>
      <Space wrap style={{ marginBottom: 16 }}>
        <span>離職或調動的同仁：</span>
        <Select
          showSearch
          optionFilterProp="label"
          style={{ width: 300 }}
          value={uid}
          onChange={setUid}
          placeholder="選擇同仁"
          data-testid="ho-user"
          options={users.map((u) => ({ value: u.id, label: userLabel(u) }))}
        />
        {info && <Tag color={STATUS[info.user.status].color}>{STATUS[info.user.status].label}</Tag>}
      </Space>
      {!info ? (
        <Empty description="選擇同仁後，列出他手上還沒完成的工作" />
      ) : (
        <Row gutter={24}>
          <Col span={14}>
            <Card size="small" title="可以移轉給接手人" style={{ marginBottom: 16 }}>
              {info.transferable.every((c) => !c.items.length) ? (
                <Typography.Text type="secondary">沒有需要移轉的工作</Typography.Text>
              ) : (
                info.transferable
                  .filter((c) => c.items.length)
                  .map((c) => (
                    <div key={c.key} style={{ marginBottom: 10 }} data-testid={`ho-cat-${c.key}`}>
                      <Checkbox
                        checked={cats.includes(c.key)}
                        onChange={(e) => setCats(e.target.checked ? [...cats, c.key] : cats.filter((x) => x !== c.key))}
                      >
                        <b>{c.label}</b> <Tag>{c.items.length}</Tag>
                      </Checkbox>
                      <div style={{ paddingLeft: 24, fontSize: 12 }}>
                        {c.items.slice(0, 8).map((i) => (
                          <div key={i.id}>
                            <Link href={i.link}>{i.title}</Link>
                          </div>
                        ))}
                        {c.items.length > 8 && <Typography.Text type="secondary">…等 {c.items.length} 項</Typography.Text>}
                      </div>
                    </div>
                  ))
              )}
            </Card>
            <Card size="small" title="需要本人處理（只列出）">
              {info.manual.map((c) => (
                <div key={c.key} style={{ marginBottom: 10 }} data-testid={`ho-manual-${c.key}`}>
                  <Space>
                    <b>{c.label}</b>
                    <Tag color={c.items.length ? "orange" : "default"}>{c.items.length}</Tag>
                  </Space>
                  {c.items.length > 0 && (
                    <>
                      <div style={{ fontSize: 12, color: "#888" }}>{c.hint}</div>
                      <div style={{ paddingLeft: 12, fontSize: 12 }}>
                        {c.items.slice(0, 8).map((i) => (
                          <div key={`${c.key}-${i.id}`}>
                            <Link href={i.link}>{i.title}</Link>
                          </div>
                        ))}
                      </div>
                    </>
                  )}
                </div>
              ))}
            </Card>
          </Col>
          <Col span={10}>
            <Card size="small" title="交接設定">
              <Form layout="vertical">
                <Form.Item label="接手人" required>
                  <Select
                    showSearch
                    optionFilterProp="label"
                    value={succ}
                    onChange={setSucc}
                    placeholder="選擇接手人"
                    data-testid="ho-successor"
                    options={users.filter((u) => u.is_active && !u.pending_approval && u.id !== info.user.id).map((u) => ({ value: u.id, label: userLabel(u) }))}
                  />
                </Form.Item>
                <Space direction="vertical">
                  <Checkbox checked={groups} onChange={(e) => setGroups(e.target.checked)} disabled={!info.groups.length}>
                    接手人加入他的群組並把他移出{info.groups.length ? `（${info.groups.map((g) => g.name).join("、")}）` : "（他不在任何群組）"}
                  </Checkbox>
                  <Checkbox checked={delegate} onChange={(e) => setDelegate(e.target.checked)}>
                    設接手人為他的代理人（等他簽的審核單交給接手人）
                  </Checkbox>
                  <Checkbox checked={disable} onChange={(e) => setDisable(e.target.checked)} data-testid="ho-disable">
                    交接後停用帳號
                  </Checkbox>
                </Space>
                {groups && ldapGroups.length > 0 && (
                  <Alert
                    style={{ marginTop: 12 }}
                    type="info"
                    showIcon
                    message={`${ldapGroups.map((g) => g.name).join("、")} 由 AD 群組同步，請同時在 AD 調整，否則下次同步會改回來`}
                  />
                )}
                <Button type="primary" style={{ marginTop: 16 }} disabled={!succ} loading={busy} onClick={submit} data-testid="ho-submit">
                  執行交接
                </Button>
              </Form>
            </Card>
          </Col>
        </Row>
      )}
    </>
  );
}

function AccessReviewPage() {
  const search = useSearchParams();
  const router = useRouter();
  const tab = search.get("tab") || "overview";
  const initialUser = search.get("user") ? Number(search.get("user")) : undefined;
  const [users, setUsers] = useState<User[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const loadUsers = useCallback(() => {
    api<User[]>("/api/users").then(setUsers).catch(() => {});
  }, []);
  useEffect(() => {
    loadUsers();
    api<Project[]>("/api/projects").then(setProjects).catch(() => {});
  }, [loadUsers]);

  return (
    <Card title="帳號權限檢查">
      <Tabs
        activeKey={tab}
        onChange={(k) => router.replace(`/access-review?tab=${k}`)}
        items={[
          { key: "overview", label: "權限總覽", children: <OverviewTab /> },
          { key: "checks", label: "異常檢查", children: <ChecksTab /> },
          { key: "simulate", label: "流程試算", children: <SimulateTab users={users} projects={projects} /> },
          { key: "handover", label: "離職交接", children: <HandoverTab users={users} initialUser={initialUser} reloadUsers={loadUsers} /> },
        ]}
      />
    </Card>
  );
}

export default function Page() {
  return (
    <Suspense fallback={<Card loading />}>
      <AccessReviewPage />
    </Suspense>
  );
}
