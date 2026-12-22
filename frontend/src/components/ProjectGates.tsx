"use client";

import {
  CheckCircleFilled,
  CloseCircleFilled,
  DownloadOutlined,
  ExclamationCircleFilled,
  MinusCircleFilled,
  SettingOutlined,
} from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  Checkbox,
  DatePicker,
  Descriptions,
  Empty,
  Form,
  Input,
  InputNumber,
  Modal,
  Radio,
  Select,
  Space,
  Spin,
  Steps,
  Table,
  Tag,
  Timeline,
  Tooltip,
  Typography,
} from "antd";
import type { Dayjs } from "dayjs";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import {
  api,
  authUrl,
  GATE_STATUS_COLOR,
  type GateCheckResult,
  type GateLight,
  type GateTemplate,
  type ProjectGate,
  type ProjectGates as ProjectGatesData,
  type User,
} from "@/lib/api";
import { DrAiPanel, GateAiCard } from "@/components/DrAi";
import { useCurrentUser } from "@/lib/session";

export const LIGHT_COLOR: Record<GateLight, string> = { green: "#2f9e44", yellow: "#e8a100", red: "#d6336c" };
const MUTED = "rgba(0,0,0,0.35)";

/** 燈號：圖示＋文字，不只靠顏色。 */
export function GateLightTag({ light, label }: { light: GateLight | null; label?: string }) {
  if (!light) return null;
  const Icon = light === "green" ? CheckCircleFilled : light === "yellow" ? ExclamationCircleFilled : CloseCircleFilled;
  const text = label ?? { green: "可簽核", yellow: "可簽核（有提醒）", red: "尚未符合" }[light];
  return (
    <span style={{ whiteSpace: "nowrap" }} data-testid={`gate-light-${light}`}>
      <Icon style={{ color: LIGHT_COLOR[light], marginRight: 4 }} />
      {text}
    </span>
  );
}

function CheckStatus({ c }: { c: GateCheckResult }) {
  const color = c.status === "ok" ? LIGHT_COLOR.green : c.status === "na" ? MUTED : c.required ? LIGHT_COLOR.red : LIGHT_COLOR.yellow;
  const Icon = c.status === "ok" ? CheckCircleFilled : c.status === "na" ? MinusCircleFilled : c.required ? CloseCircleFilled : ExclamationCircleFilled;
  return (
    <span style={{ whiteSpace: "nowrap" }}>
      <Icon style={{ color, marginRight: 4 }} />
      {c.status_label}
    </span>
  );
}

const stepStatus = (g: ProjectGate): "finish" | "error" | "process" | "wait" =>
  g.status === "failed" ? "error" : g.status === "open" ? (g.requested_at ? "process" : "wait") : "finish";

// 後端時間是 UTC；SQLite 讀回來不帶時區，補上 Z 再轉當地時間
const fmtTime = (s: string | null) =>
  s ? new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(s) ? s : s + "Z").toLocaleString("zh-TW", { hour12: false }).replace(/:\d\d$/, "") : "";

const HISTORY_LABEL = { decide: "簽核", reopen: "重開", waive: "豁免" } as const;

interface DecideForm {
  decision: "passed" | "conditional" | "failed";
  comment?: string;
  conditions?: { text?: string; owner_id?: number; due_date?: Dayjs }[];
}

export default function ProjectGates({ projectId, initialStage }: { projectId: number; initialStage?: string | null }) {
  const { message } = App.useApp();
  const me = useCurrentUser();
  const [data, setData] = useState<ProjectGatesData | null>(null);
  const [sel, setSel] = useState<string | null>(initialStage ?? null);
  const [users, setUsers] = useState<User[]>([]);
  const [templates, setTemplates] = useState<GateTemplate[]>([]);
  const [settingOpen, setSettingOpen] = useState(false);
  const [decideOpen, setDecideOpen] = useState(false);
  const [reason, setReason] = useState<null | "reopen" | "waive">(null);
  const [busy, setBusy] = useState(false);
  const [settingForm] = Form.useForm();
  const [decideForm] = Form.useForm<DecideForm>();
  const [reasonForm] = Form.useForm<{ reason: string }>();

  const load = useCallback(() => {
    api<ProjectGatesData>(`/api/projects/${projectId}/gates`)
      .then((d) => {
        setData(d);
        setSel((s) => (s && d.stages.some((x) => x.key === s) ? s : (d.stages.find((x) => x.status === "open" || x.status === "failed") ?? d.stages[0])?.key ?? null));
      })
      .catch((e) => message.error((e as Error).message));
  }, [projectId, message]);

  useEffect(load, [load]);
  useEffect(() => {
    api<User[]>("/api/users")
      .then((u) => setUsers(u.filter((x) => x.is_active)))
      .catch(() => undefined);
  }, []);

  if (!data) return <Spin />;
  const gate = data.stages.find((s) => s.key === sel) ?? null;

  function replace(g: ProjectGate) {
    setData((d) => (d ? { ...d, stages: d.stages.map((s) => (s.key === g.key ? g : s)) } : d));
  }

  async function act(path: string, init: { method?: string; json?: unknown }, ok?: string) {
    if (!gate) return;
    setBusy(true);
    try {
      const g = await api<ProjectGate>(`/api/projects/${projectId}/gates/${gate.key}${path}`, { method: "POST", ...init });
      replace(g);
      if (ok) message.success(ok);
      return g;
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function openSetting() {
    if (!templates.length) setTemplates(await api<GateTemplate[]>("/api/gates/templates?active=true"));
    settingForm.setFieldsValue({
      template_id: data!.setting.template_id,
      approver_ids: data!.setting.approvers.map((u) => u.id),
      cost_target: data!.setting.cost_target,
    });
    setSettingOpen(true);
  }

  async function saveSetting() {
    const v = await settingForm.validateFields();
    try {
      await api(`/api/projects/${projectId}/gates/settings`, {
        method: "PUT",
        json: { template_id: v.template_id ?? null, approver_ids: v.approver_ids ?? [], cost_target: v.cost_target ?? null },
      });
      message.success("已儲存閘門設定");
      setSettingOpen(false);
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function submitDecide() {
    const v = await decideForm.validateFields();
    const conditions = (v.conditions ?? [])
      .filter((c) => c.text?.trim())
      .map((c) => ({ text: c.text, owner_id: c.owner_id ?? null, due_date: c.due_date ? c.due_date.format("YYYY-MM-DD") : null }));
    const g = await act("/decide", { json: { decision: v.decision, comment: v.comment ?? "", conditions } }, "已簽核");
    if (g) {
      setDecideOpen(false);
      load();
    }
  }

  async function submitReason() {
    const v = await reasonForm.validateFields();
    const g = await act(`/${reason}`, { json: { reason: v.reason } }, reason === "reopen" ? "已重開閘門" : "已豁免閘門");
    if (g) {
      setReason(null);
      load();
    }
  }

  const setting = data.setting;
  const decided = gate && gate.status !== "open";
  const locked = gate ? ["passed", "conditional", "waived"].includes(gate.status) : true;

  return (
    <Space direction="vertical" style={{ width: "100%" }} size={16} data-testid="project-gates">
      <Descriptions
        size="small"
        bordered
        column={3}
        items={[
          { key: "t", label: "閘門範本", children: setting.template?.name ?? "（沒有範本）" },
          {
            key: "a",
            label: "核准人",
            children: setting.approvers.length ? setting.approvers.map((u) => u.display_name).join("、") : <Typography.Text type="secondary">未設定（由管理員簽核）</Typography.Text>,
          },
          {
            key: "c",
            label: "目標成本",
            children: (
              <Space>
                {setting.cost_target ? `${setting.cost_target.toLocaleString("zh-TW")} 元` : "—"}
                {data.can_setting && (
                  <Button size="small" icon={<SettingOutlined />} onClick={openSetting} data-testid="gate-setting">
                    設定
                  </Button>
                )}
              </Space>
            ),
          },
        ]}
      />

      {!data.stages.length ? (
        <Empty description="沒有可用的閘門範本，請管理員在「設計階段閘門」建立範本" />
      ) : (
        <Steps
          type="navigation"
          size="small"
          current={Math.max(0, data.stages.findIndex((s) => s.key === sel))}
          onChange={(i) => setSel(data.stages[i].key)}
          data-testid="gate-steps"
          items={data.stages.map((s) => ({
            title: s.name,
            status: stepStatus(s),
            description: (
              <span data-testid={`gate-step-${s.key}`}>
                <Tag color={GATE_STATUS_COLOR[s.status]} style={{ marginInlineEnd: 4 }}>
                  {s.status_label}
                </Tag>
                {(s.status === "open" || s.status === "failed") && <GateLightTag light={s.light} />}
                {s.conditions_open > 0 && <Tag color={s.conditions_overdue ? "error" : "warning"}>條件 {s.conditions_open}</Tag>}
              </span>
            ),
          }))}
        />
      )}

      {gate && (
        <Card
          size="small"
          data-testid="gate-panel"
          title={
            <Space wrap>
              <span>{gate.name} 閘門</span>
              <Tag color={GATE_STATUS_COLOR[gate.status]} data-testid="gate-status">
                {gate.status_label}
              </Tag>
              <GateLightTag light={gate.light} label={`目前${gate.light_label}`} />
              {gate.milestone && <Typography.Text type="secondary" style={{ fontWeight: 400 }}>交付階段：{gate.milestone}</Typography.Text>}
            </Space>
          }
          extra={
            <Space wrap>
              <Button icon={<DownloadOutlined />} href={authUrl(`/api/projects/${projectId}/gates/${gate.key}/export.xlsx`)} data-testid="gate-export">
                匯出 Excel
              </Button>
              {gate.can_edit && !locked && (
                <Button loading={busy} onClick={() => act("/request", { json: {} }, "已通知核准人")} data-testid="gate-request">
                  {gate.requested_at ? "再次請求簽核" : "請求簽核"}
                </Button>
              )}
              {gate.can_decide && !locked && (
                <Button
                  type="primary"
                  onClick={() => {
                    decideForm.resetFields();
                    decideForm.setFieldsValue({ decision: gate.light === "red" ? "failed" : "passed", conditions: [{}] });
                    setDecideOpen(true);
                  }}
                  data-testid="gate-decide"
                >
                  簽核
                </Button>
              )}
              {gate.can_decide && decided && (
                <Button
                  onClick={() => {
                    reasonForm.resetFields();
                    setReason("reopen");
                  }}
                  data-testid="gate-reopen"
                >
                  重開
                </Button>
              )}
              {gate.can_waive && !locked && (
                <Button
                  onClick={() => {
                    reasonForm.resetFields();
                    setReason("waive");
                  }}
                  data-testid="gate-waive"
                >
                  豁免
                </Button>
              )}
            </Space>
          }
        >
          <Space direction="vertical" style={{ width: "100%" }} size={12}>
            {decided && gate.decided_by && (
              <Alert
                type={gate.status === "failed" ? "error" : gate.status === "conditional" ? "warning" : "success"}
                showIcon
                data-testid="gate-decision"
                message={`${gate.decided_by.display_name} 於 ${fmtTime(gate.decided_at)} ${gate.status === "waived" ? "豁免" : `簽核為「${gate.status_label}」`}`}
                description={gate.comment || undefined}
              />
            )}
            {gate.changed_since.length > 0 && (
              <Alert
                type="warning"
                showIcon
                data-testid="gate-changed"
                message="簽核後條件有變"
                description={`簽核時符合、現在不符合：${gate.changed_since.join("、")}。需要時請重開閘門重新簽核。`}
              />
            )}
            {!decided && gate.requested_by && (
              <Typography.Text type="secondary">
                {gate.requested_by.display_name} 於 {fmtTime(gate.requested_at)} 請求簽核
              </Typography.Text>
            )}
            {!locked && gate.missing.length > 0 && (
              <Alert
                type="error"
                showIcon
                data-testid="gate-missing"
                message={`還有 ${gate.missing.length} 項未符合`}
                description={gate.missing.join("、")}
              />
            )}

            {!locked && (
              <DrAiPanel kind="gate" base={`/api/projects/${projectId}/gates/${gate.key}/ai`} canRun={gate.can_edit || gate.can_decide} onApplied={load} />
            )}
            <GateAiCard c={gate.ai_check} />

            <Table<GateCheckResult>
              rowKey="type"
              size="small"
              pagination={false}
              dataSource={gate.checks}
              data-testid="gate-checks"
              columns={[
                {
                  title: "自動檢查",
                  width: 220,
                  render: (_, c) => (
                    <Tooltip title={c.help}>
                      <span>
                        {c.label}
                        {!c.required && (
                          <Tag style={{ marginInlineStart: 6 }} bordered={false}>
                            提醒
                          </Tag>
                        )}
                      </span>
                    </Tooltip>
                  ),
                },
                { title: "結果", width: 100, render: (_, c) => <CheckStatus c={c} /> },
                { title: "說明", dataIndex: "detail", width: 300 },
                {
                  title: "未符合項目",
                  render: (_, c) =>
                    c.items.length ? (
                      <ul style={{ margin: 0, paddingLeft: 16 }} data-testid={`gate-items-${c.type}`}>
                        {c.items.slice(0, 5).map((it, i) => (
                          <li key={i}>
                            <Link href={it.link}>{it.label}</Link>
                            {it.note && <Typography.Text type="secondary">（{it.note}）</Typography.Text>}
                          </li>
                        ))}
                        {c.item_count > 5 && <li style={{ color: MUTED }}>等 {c.item_count} 項（匯出 Excel 看全部）</li>}
                      </ul>
                    ) : null,
                },
              ]}
            />

            {gate.manual.length > 0 && (
              <div data-testid="gate-manual">
                <Typography.Text strong>人工確認</Typography.Text>
                <div style={{ display: "flex", flexDirection: "column", gap: 6, marginTop: 6 }}>
                  {gate.manual.map((m, i) => (
                    <div key={m.text}>
                      <Checkbox
                        checked={m.done}
                        disabled={!gate.can_edit || locked || busy}
                        data-testid={`gate-manual-${i}`}
                        onChange={async (e) => {
                          setBusy(true);
                          try {
                            replace(await api<ProjectGate>(`/api/projects/${projectId}/gates/${gate.key}/manual`, { method: "PUT", json: { text: m.text, done: e.target.checked } }));
                          } catch (err) {
                            message.error((err as Error).message);
                          } finally {
                            setBusy(false);
                          }
                        }}
                      >
                        {m.text}
                      </Checkbox>
                      {m.hint && <Typography.Text type="secondary">（{m.hint}）</Typography.Text>}
                      {m.done && m.by && <Typography.Text type="secondary" style={{ marginInlineStart: 8, fontSize: 12 }}>{m.by} {fmtTime(m.at)}</Typography.Text>}
                    </div>
                  ))}
                </div>
              </div>
            )}

            {gate.conditions.length > 0 && (
              <Table
                rowKey="index"
                size="small"
                pagination={false}
                dataSource={gate.conditions}
                data-testid="gate-conditions"
                title={() => <Typography.Text strong>附帶條件</Typography.Text>}
                columns={[
                  { title: "條件", dataIndex: "text" },
                  { title: "負責人", width: 100, render: (_, c) => c.owner?.display_name ?? "—" },
                  {
                    title: "期限",
                    width: 120,
                    render: (_, c) => (c.due_date ? <span style={{ color: c.overdue ? LIGHT_COLOR.red : undefined }}>{c.due_date}{c.overdue ? "（逾期）" : ""}</span> : "—"),
                  },
                  {
                    title: "完成",
                    width: 70,
                    render: (_, c) => (
                      <Checkbox
                        checked={c.done}
                        disabled={busy || !(gate.can_decide || c.owner?.id === me.id)}
                        data-testid={`gate-cond-${c.index}`}
                        onChange={(e) => act(`/conditions/${c.index}`, { method: "PUT", json: { done: e.target.checked } })}
                      />
                    ),
                  },
                ]}
              />
            )}

            {gate.history.length > 0 && (
              <div>
                <Typography.Text strong>簽核紀錄</Typography.Text>
                <Timeline
                  style={{ marginTop: 12, marginBottom: 0 }}
                  items={[...gate.history].reverse().map((h, i) => ({
                    key: i,
                    color: h.action === "reopen" ? "gray" : h.status === "failed" ? "red" : h.status === "conditional" ? "orange" : "green",
                    children: (
                      <span>
                        {fmtTime(h.at)} {h.by} {HISTORY_LABEL[h.action]}
                        {h.action === "decide" && `：${{ passed: "通過", conditional: "有條件通過", failed: "不通過", open: "", waived: "" }[h.status]}`}
                        {h.comment ? `，${h.comment}` : ""}
                        {h.reason ? `，原因：${h.reason}` : ""}
                      </span>
                    ),
                  }))}
                />
              </div>
            )}
          </Space>
        </Card>
      )}

      <Modal title="專案閘門設定" open={settingOpen} onOk={saveSetting} onCancel={() => setSettingOpen(false)} okText="儲存" destroyOnClose>
        <Form form={settingForm} layout="vertical">
          <Form.Item name="template_id" label="閘門範本" extra="留空使用預設範本">
            <Select allowClear placeholder="預設範本" options={templates.map((t) => ({ value: t.id, label: t.name + (t.is_default ? "（預設）" : "") }))} data-testid="gate-setting-template" />
          </Form.Item>
          <Form.Item name="approver_ids" label="核准人" extra="核准人可以簽核、重開；沒設定時由管理員簽核">
            <Select
              mode="multiple"
              optionFilterProp="label"
              options={users.filter((u) => u.role !== "viewer").map((u) => ({ value: u.id, label: u.display_name }))}
              data-testid="gate-setting-approvers"
            />
          </Form.Item>
          <Form.Item name="cost_target" label="目標成本（元／台）" extra="「成本在目標內」檢查用；空白時這項不適用">
            <InputNumber min={1} style={{ width: "100%" }} data-testid="gate-setting-cost" />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title={`簽核：${gate?.name ?? ""} 閘門`}
        open={decideOpen}
        onOk={submitDecide}
        onCancel={() => setDecideOpen(false)}
        okText="送出簽核"
        confirmLoading={busy}
        width={720}
        destroyOnClose
      >
        {gate?.ai_check && (
          <div style={{ marginBottom: 12 }}>
            <GateAiCard c={gate.ai_check} />
            {gate.ai_check.conditions.length > 0 && (
              <Button
                size="small"
                style={{ marginTop: 8 }}
                data-testid="gate-ai-bring"
                onClick={() => {
                  const cur = (decideForm.getFieldValue("conditions") ?? []).filter((c: { text?: string }) => c?.text?.trim());
                  decideForm.setFieldsValue({
                    decision: "conditional",
                    conditions: [...cur, ...(gate.ai_check?.conditions ?? []).map((text) => ({ text }))],
                  });
                }}
              >
                帶入建議條件
              </Button>
            )}
          </div>
        )}
        {gate && gate.light !== "green" && (
          <Alert
            style={{ marginBottom: 12 }}
            type={gate.light === "red" ? "error" : "warning"}
            showIcon
            message={gate.light === "red" ? `目前還有 ${gate.missing.length} 項未符合，仍可簽核，請在意見說明` : "有提醒項目未符合"}
          />
        )}
        <Form form={decideForm} layout="vertical">
          <Form.Item name="decision" label="結果" rules={[{ required: true }]}>
            <Radio.Group
              data-testid="gate-decision-radio"
              options={[
                { value: "passed", label: "通過" },
                { value: "conditional", label: "有條件通過" },
                { value: "failed", label: "不通過" },
              ]}
            />
          </Form.Item>
          <Form.Item noStyle shouldUpdate={(a, b) => a.decision !== b.decision}>
            {({ getFieldValue }) => (
              <>
                <Form.Item
                  name="comment"
                  label="意見"
                  rules={getFieldValue("decision") === "failed" ? [{ required: true, whitespace: true, message: "不通過請填意見" }] : []}
                >
                  <Input.TextArea rows={2} data-testid="gate-comment" />
                </Form.Item>
                {getFieldValue("decision") === "conditional" && (
                  <Form.List name="conditions">
                    {(fields, { add, remove }) => (
                      <div data-testid="gate-conditions-form">
                        <Typography.Text strong>附帶條件（至少一項）</Typography.Text>
                        {fields.map((f, i) => (
                          <Space key={f.key} align="start" style={{ display: "flex", marginTop: 8 }}>
                            <Form.Item name={[f.name, "text"]} style={{ marginBottom: 0, width: 330 }} rules={i === 0 ? [{ required: true, whitespace: true, message: "請填條件" }] : []}>
                              <Input placeholder="條件內容" data-testid={`gate-cond-text-${i}`} />
                            </Form.Item>
                            <Form.Item name={[f.name, "owner_id"]} style={{ marginBottom: 0, width: 130 }}>
                              <Select
                                allowClear
                                showSearch
                                optionFilterProp="label"
                                placeholder="負責人"
                                options={users.map((u) => ({ value: u.id, label: u.display_name }))}
                                data-testid={`gate-cond-owner-${i}`}
                              />
                            </Form.Item>
                            <Form.Item name={[f.name, "due_date"]} style={{ marginBottom: 0 }}>
                              <DatePicker placeholder="期限" style={{ width: 130 }} data-testid={`gate-cond-due-${i}`} />
                            </Form.Item>
                            {fields.length > 1 && <Button type="text" onClick={() => remove(f.name)}>刪除</Button>}
                          </Space>
                        ))}
                        <Button type="dashed" style={{ marginTop: 8 }} onClick={() => add({})}>
                          加一項條件
                        </Button>
                      </div>
                    )}
                  </Form.List>
                )}
              </>
            )}
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title={reason === "waive" ? "豁免閘門" : "重開閘門"}
        open={!!reason}
        onOk={submitReason}
        onCancel={() => setReason(null)}
        confirmLoading={busy}
        destroyOnClose
      >
        <Typography.Paragraph type="secondary">
          {reason === "waive" ? "豁免視同通過（例如小改款不跑這個階段），會留在簽核紀錄。" : "重開後要重新簽核，原本的簽核留在紀錄。"}
        </Typography.Paragraph>
        <Form form={reasonForm} layout="vertical">
          <Form.Item name="reason" label="原因" rules={[{ required: true, whitespace: true, message: "請填原因" }]}>
            <Input.TextArea rows={2} data-testid="gate-reason" />
          </Form.Item>
        </Form>
      </Modal>
    </Space>
  );
}
