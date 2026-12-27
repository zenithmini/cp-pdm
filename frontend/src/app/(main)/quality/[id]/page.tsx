"use client";

import {
  ArrowLeftOutlined,
  CheckOutlined,
  CopyOutlined,
  DeleteOutlined,
  EditOutlined,
  FilePdfOutlined,
  LinkOutlined,
  PaperClipOutlined,
  SendOutlined,
  StopOutlined,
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
  Image,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Result,
  Select,
  Space,
  Spin,
  Steps,
  Table,
  Tag,
  Timeline,
  Typography,
  Upload,
} from "antd";
import AskAiButton from "@/components/ai/AskAiButton";
import dayjs from "dayjs";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import LessonFromSource from "@/components/LessonFromSource";
import { QiSeverityTag, QiStatusTag } from "@/components/QualityTags";
import {
  api,
  apiForm,
  authUrl,
  QI_CATEGORIES,
  QI_COSTS,
  QI_FLOW,
  QI_RESP,
  QI_SEVERITY,
  type QiAction,
  type QiCost,
  type QiDetail,
  type QiStage,
  type User,
} from "@/lib/api";

const dt = (v: string | null) => (v ? dayjs(v).format("YYYY-MM-DD HH:mm") : "—");
const money = (v: number) => v.toLocaleString("zh-TW", { maximumFractionDigits: 0 });
const opts = (m: Record<string, string>) => Object.entries(m).map(([value, label]) => ({ value, label }));
const STAGE_LABEL: Record<QiStage, string> = { containment: "D3 圍堵行動", corrective: "D5 對策行動", preventive: "D7 預防行動" };
const TEXT_FIELDS = ["description", "containment", "root_cause", "escape_point", "corrective", "implemented_note", "preventive"] as const;

function ReasonModal({
  title,
  open,
  onCancel,
  onOk,
  placeholder,
  required = true,
}: {
  title: string;
  open: boolean;
  onCancel: () => void;
  onOk: (text: string) => Promise<void>;
  placeholder: string;
  required?: boolean;
}) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <Modal
      title={title}
      open={open}
      onCancel={onCancel}
      destroyOnClose
      okButtonProps={{ disabled: required && !text.trim(), loading: busy }}
      onOk={async () => {
        setBusy(true);
        try {
          await onOk(text);
          setText("");
        } finally {
          setBusy(false);
        }
      }}
    >
      <Input.TextArea rows={3} value={text} onChange={(e) => setText(e.target.value)} placeholder={placeholder} data-testid="qi-reason" />
    </Modal>
  );
}

function Actions({ x, stage, users, call }: { x: QiDetail; stage: QiStage; users: User[]; call: (p: string, init: RequestInit & { json?: unknown }) => Promise<void> }) {
  const [text, setText] = useState("");
  const [owner, setOwner] = useState<number | undefined>();
  const [due, setDue] = useState<string | undefined>();
  const rows = x.actions.filter((a) => a.stage === stage);
  const base = `/api/quality/issues/${x.id}/actions`;
  return (
    <div style={{ marginBottom: 12 }} data-testid={`qi-actions-${stage}`}>
      <Typography.Text strong>{STAGE_LABEL[stage]}</Typography.Text>
      <Table<QiAction>
        rowKey="id"
        size="small"
        pagination={false}
        dataSource={rows}
        locale={{ emptyText: "沒有行動項目" }}
        columns={[
          {
            title: "完成",
            width: 56,
            render: (_, a) => (
              <Checkbox
                checked={!!a.done_at}
                disabled={!a.can_edit}
                onChange={(e) => call(`${base}/${a.id}`, { method: "PATCH", json: { done: e.target.checked } })}
              />
            ),
          },
          { title: "行動", dataIndex: "text" },
          { title: "負責人", width: 90, render: (_, a) => a.owner?.name ?? "—" },
          { title: "期限", width: 110, render: (_, a) => <span style={a.overdue ? { color: "#cf1322" } : undefined}>{a.due_on ?? "—"}</span> },
          {
            title: "證據／結果",
            width: 220,
            render: (_, a) =>
              a.can_edit ? (
                <Typography.Paragraph
                  style={{ margin: 0 }}
                  editable={{ onChange: (v) => v !== a.evidence && call(`${base}/${a.id}`, { method: "PATCH", json: { evidence: v } }) }}
                >
                  {a.evidence}
                </Typography.Paragraph>
              ) : (
                a.evidence
              ),
          },
          { title: "完成時間", width: 130, render: (_, a) => (a.done_at ? `${dt(a.done_at)} ${a.done_by}` : "") },
          {
            title: "",
            width: 40,
            render: (_, a) =>
              x.can_work && (
                <Popconfirm title="刪除這個行動項目？" onConfirm={() => call(`${base}/${a.id}`, { method: "DELETE" })}>
                  <Button size="small" type="text" icon={<DeleteOutlined />} />
                </Popconfirm>
              ),
          },
        ]}
      />
      {x.can_work && (
        <Space.Compact style={{ marginTop: 6, width: "100%" }}>
          <Input placeholder="新增行動" value={text} onChange={(e) => setText(e.target.value)} data-testid={`qi-action-text-${stage}`} />
          <Select
            style={{ width: 130 }}
            placeholder="負責人"
            allowClear
            showSearch
            optionFilterProp="label"
            value={owner}
            onChange={setOwner}
            options={users.map((u) => ({ value: u.id, label: u.display_name || u.username }))}
          />
          <DatePicker placeholder="期限" onChange={(d) => setDue(d ? d.format("YYYY-MM-DD") : undefined)} />
          <Button
            disabled={!text.trim()}
            onClick={async () => {
              await call(base, { method: "POST", json: { stage, text, owner_id: owner ?? null, due_on: due ?? null } });
              setText("");
            }}
            data-testid={`qi-action-add-${stage}`}
          >
            新增
          </Button>
        </Space.Compact>
      )}
    </div>
  );
}

function Costs({ x, call }: { x: QiDetail; call: (p: string, init: RequestInit & { json?: unknown }) => Promise<void> }) {
  const [form] = Form.useForm();
  const base = `/api/quality/issues/${x.id}/costs`;
  const t = x.cost_totals;
  return (
    <Card size="small" title="損失成本" data-testid="qi-costs" extra={`合計 ${money(t.total)}・可求償 ${money(t.recoverable)}・已求償 ${money(t.recovered)}`}>
      <Table<QiCost>
        rowKey="id"
        size="small"
        pagination={false}
        dataSource={x.costs}
        locale={{ emptyText: "尚未記錄" }}
        columns={[
          { title: "類別", dataIndex: "kind_label", width: 90 },
          { title: "數量", dataIndex: "qty", width: 70, render: (v: number | null) => v ?? "" },
          { title: "金額", dataIndex: "amount", width: 100, align: "right", render: money },
          { title: "說明", dataIndex: "note" },
          {
            title: "可求償",
            width: 70,
            render: (_, c) => (
              <Checkbox
                checked={c.recoverable}
                disabled={!x.can_cost}
                onChange={(e) => call(`${base}/${c.id}`, { method: "PATCH", json: { recoverable: e.target.checked, ...(e.target.checked ? {} : { recovered_amount: 0 }) } })}
              />
            ),
          },
          {
            title: "已求償",
            width: 120,
            render: (_, c) =>
              x.can_cost && c.recoverable ? (
                <InputNumber
                  size="small"
                  min={0}
                  defaultValue={c.recovered_amount || undefined}
                  onBlur={(e) => {
                    const v = Number(e.target.value.replace(/,/g, "")) || 0;
                    if (v !== c.recovered_amount) call(`${base}/${c.id}`, { method: "PATCH", json: { recovered_amount: v } });
                  }}
                />
              ) : c.recovered_amount ? (
                money(c.recovered_amount)
              ) : (
                ""
              ),
          },
          {
            title: "",
            width: 40,
            render: (_, c) =>
              x.can_cost && (
                <Popconfirm title="刪除這筆成本？" onConfirm={() => call(`${base}/${c.id}`, { method: "DELETE" })}>
                  <Button size="small" type="text" icon={<DeleteOutlined />} />
                </Popconfirm>
              ),
          },
        ]}
      />
      {x.can_cost && (
        <Form
          form={form}
          layout="inline"
          style={{ marginTop: 8 }}
          initialValues={{ kind: "rework" }}
          onFinish={async (v) => {
            await call(base, { method: "POST", json: v });
            form.resetFields();
          }}
        >
          <Form.Item name="kind">
            <Select style={{ width: 110 }} options={opts(QI_COSTS)} />
          </Form.Item>
          <Form.Item name="qty">
            <InputNumber placeholder="數量" min={0} style={{ width: 80 }} />
          </Form.Item>
          <Form.Item name="amount" rules={[{ required: true, message: "請填金額" }]}>
            <InputNumber placeholder="金額" min={0} style={{ width: 120 }} data-testid="qi-cost-amount" />
          </Form.Item>
          <Form.Item name="note">
            <Input placeholder="說明" style={{ width: 200 }} />
          </Form.Item>
          <Form.Item name="recoverable" valuePropName="checked">
            <Checkbox>可向廠商求償</Checkbox>
          </Form.Item>
          <Button htmlType="submit" data-testid="qi-cost-add">
            新增
          </Button>
        </Form>
      )}
    </Card>
  );
}

function VendorCard({ x, call }: { x: QiDetail; call: (p: string, init: RequestInit & { json?: unknown }) => Promise<void> }) {
  const { message } = App.useApp();
  const [rejecting, setRejecting] = useState(false);
  const base = `/api/quality/issues/${x.id}/vendor`;
  const r = x.vendor_reply;
  const link = x.vendor_link;
  return (
    <Card size="small" title={`廠商 8D 回覆（選填）：${x.vendor?.name ?? ""}`} data-testid="qi-vendor" extra={<Tag>{x.vendor_status_label}</Tag>}>
      <Typography.Paragraph type="secondary" style={{ marginTop: 0 }}>
        可以請廠商用免登入連結回覆原因與對策；廠商不回時，直接在下方 D4～D7 代填即可，不影響結案。
      </Typography.Paragraph>
      {link.state === "active" && link.url && (
        <Space wrap style={{ marginBottom: 8 }}>
          <Typography.Text copyable={{ text: link.url, icon: <CopyOutlined /> }} code data-testid="qi-vendor-url">
            {link.url}
          </Typography.Text>
          <Typography.Text type="secondary">有效至 {link.expires_on}</Typography.Text>
        </Space>
      )}
      {link.state === "expired" && <Alert type="warning" showIcon message={`連結已於 ${link.expires_on} 過期`} style={{ marginBottom: 8 }} />}
      {x.can_work && (
        <Space wrap>
          {x.vendor_status !== "replied" && (
            <Button
              icon={<LinkOutlined />}
              onClick={async () => {
                await call(`${base}/request`, { method: "POST", json: {} });
                message.info(link.email ? `已產生連結並寄給 ${link.email}` : "已產生連結；廠商沒有 Email，請複製連結轉給廠商");
              }}
              data-testid="qi-vendor-request"
            >
              {link.state === "none" ? "請廠商回覆" : "重新產生連結"}
            </Button>
          )}
          {link.state !== "none" && (
            <Popconfirm title="停用廠商連結？" onConfirm={() => call(`${base}/revoke`, { method: "POST" })}>
              <Button icon={<StopOutlined />}>停用連結</Button>
            </Popconfirm>
          )}
        </Space>
      )}
      {r.root_cause && (
        <Descriptions size="small" column={1} bordered style={{ marginTop: 12 }} title={`回覆內容（${r.contact ?? ""}，${dt(x.vendor_reply_at)}）`}>
          <Descriptions.Item label="原因分析">{r.root_cause}</Descriptions.Item>
          {r.escape_point && <Descriptions.Item label="流出原因">{r.escape_point}</Descriptions.Item>}
          <Descriptions.Item label="改善對策">{r.corrective}</Descriptions.Item>
          {r.implemented_note && <Descriptions.Item label="實施與效果">{r.implemented_note}</Descriptions.Item>}
          {r.preventive && <Descriptions.Item label="預防再發">{r.preventive}</Descriptions.Item>}
          {r.reject_reason && x.vendor_status === "rejected" && <Descriptions.Item label="退回原因">{r.reject_reason}</Descriptions.Item>}
        </Descriptions>
      )}
      {x.vendor_status === "replied" && x.can_work && (
        <Space style={{ marginTop: 8 }}>
          <Button type="primary" icon={<CheckOutlined />} onClick={() => call(`${base}/accept`, { method: "POST" })} data-testid="qi-vendor-accept">
            接受，寫入 D4～D7
          </Button>
          <Button onClick={() => setRejecting(true)}>退回重填</Button>
        </Space>
      )}
      <ReasonModal
        title="退回廠商重填"
        open={rejecting}
        placeholder="需要補充的內容"
        onCancel={() => setRejecting(false)}
        onOk={async (reason) => {
          await call(`${base}/reject`, { method: "POST", json: { reason } });
          setRejecting(false);
        }}
      />
    </Card>
  );
}

function BasicsModal({ x, open, users, onClose, call }: { x: QiDetail; open: boolean; users: User[]; onClose: () => void; call: (p: string, init: RequestInit & { json?: unknown }) => Promise<void> }) {
  const [form] = Form.useForm();
  const [vendors, setVendors] = useState<{ id: number; name: string }[]>([]);
  useEffect(() => {
    if (open) api<{ id: number; name: string }[]>("/api/vendors").then(setVendors).catch(() => {});
  }, [open]);
  return (
    <Modal
      title="基本資料（D1）"
      open={open}
      onCancel={onClose}
      destroyOnClose
      width={620}
      onOk={() => form.submit()}
      okText="儲存"
    >
      <Form
        form={form}
        layout="vertical"
        preserve={false}
        initialValues={{
          title: x.title,
          severity: x.severity,
          category: x.category,
          responsibility: x.responsibility,
          vendor_id: x.vendor?.id,
          owner_id: x.owner?.id,
          team_ids: x.team.map((t) => t.id),
          due_on: x.due_on ? dayjs(x.due_on) : null,
          lot_no: x.lot_no,
          qty_affected: x.qty_affected,
        }}
        onFinish={async (v) => {
          const body: Record<string, unknown> = { ...v, due_on: v.due_on ? v.due_on.format("YYYY-MM-DD") : null, vendor_id: v.vendor_id ?? null };
          if (!x.can_edit) ["severity", "owner_id", "responsibility", "vendor_id"].forEach((k) => delete body[k]);
          await call(`/api/quality/issues/${x.id}`, { method: "PATCH", json: body });
          onClose();
        }}
      >
        <Form.Item name="title" label="標題" rules={[{ required: true }]}>
          <Input />
        </Form.Item>
        <Space wrap>
          <Form.Item name="severity" label="嚴重度" extra="主要、嚴重走完整 8D">
            <Select style={{ width: 110 }} disabled={!x.can_edit} options={Object.entries(QI_SEVERITY).map(([value, s]) => ({ value, label: s.label }))} data-testid="qi-severity" />
          </Form.Item>
          <Form.Item name="category" label="類別">
            <Select style={{ width: 110 }} options={opts(QI_CATEGORIES)} />
          </Form.Item>
          <Form.Item name="responsibility" label="責任歸屬">
            <Select style={{ width: 110 }} disabled={!x.can_edit} options={opts(QI_RESP)} data-testid="qi-resp" />
          </Form.Item>
          <Form.Item name="vendor_id" label="責任廠商">
            <Select
              style={{ width: 200 }}
              allowClear
              showSearch
              optionFilterProp="label"
              disabled={!x.can_edit}
              options={vendors.map((v) => ({ value: v.id, label: v.name }))}
            />
          </Form.Item>
        </Space>
        <Space wrap>
          <Form.Item name="owner_id" label="負責人">
            <Select
              style={{ width: 150 }}
              showSearch
              optionFilterProp="label"
              disabled={!x.can_edit}
              options={users.map((u) => ({ value: u.id, label: u.display_name || u.username }))}
            />
          </Form.Item>
          <Form.Item name="due_on" label="期限">
            <DatePicker />
          </Form.Item>
          <Form.Item name="lot_no" label="批號">
            <Input style={{ width: 130 }} />
          </Form.Item>
          <Form.Item name="qty_affected" label="影響數量">
            <InputNumber min={0} style={{ width: 100 }} />
          </Form.Item>
        </Space>
        <Form.Item name="team_ids" label="改善小組">
          <Select mode="multiple" showSearch optionFilterProp="label" options={users.map((u) => ({ value: u.id, label: u.display_name || u.username }))} />
        </Form.Item>
      </Form>
    </Modal>
  );
}

export default function QualityIssuePage() {
  const { id } = useParams<{ id: string }>();
  const { message } = App.useApp();
  const [x, setX] = useState<QiDetail | null>(null);
  const [err, setErr] = useState("");
  const [users, setUsers] = useState<User[]>([]);
  const [texts, setTexts] = useState<Record<string, string>>({});
  const [whys, setWhys] = useState<string[]>([]);
  const [implOn, setImplOn] = useState<string | null>(null);
  const [dirty, setDirty] = useState(false);
  const [modal, setModal] = useState<"" | "basics" | "cancel" | "send-back" | "reopen" | "approve">("");
  const [comment, setComment] = useState("");
  const [fmeaRows, setFmeaRows] = useState<{ id: number; fmea: string; failure_mode: string; cause: string; ap: string }[] | null>(null);

  const dirtyRef = useRef(false);
  dirtyRef.current = dirty;
  /** 套用伺服器回傳的資料；force＝false 且有未儲存的文字時，保留畫面上正在編輯的內容（例如先加行動項目再存）。 */
  const apply = useCallback((d: QiDetail, force = true) => {
    setX(d);
    if (!force && dirtyRef.current) return;
    setTexts(Object.fromEntries(TEXT_FIELDS.map((k) => [k, d[k] ?? ""])));
    setWhys(d.why_analysis.length ? d.why_analysis : [""]);
    setImplOn(d.implemented_on);
    setDirty(false);
  }, []);

  const load = useCallback(() => {
    api<QiDetail>(`/api/quality/issues/${id}`)
      .then(apply)
      .catch((e) => setErr(e.message));
  }, [id, apply]);

  useEffect(load, [load]);
  useEffect(() => {
    if (x?.can_work && !users.length) api<User[]>("/api/users").then((u) => setUsers(u.filter((v) => v.is_active))).catch(() => undefined);
  }, [x?.can_work, users.length]);

  const call = useCallback(
    async (path: string, init: RequestInit & { json?: unknown }, force = false) => {
      try {
        apply(await api<QiDetail>(path, init), force);
      } catch (e) {
        message.error((e as Error).message);
        throw e;
      }
    },
    [apply, message],
  );
  const act = (path: string, json?: unknown) => call(`/api/quality/issues/${id}/${path}`, { method: "POST", json: json ?? {} }, true).catch(() => undefined);

  async function saveTexts() {
    await call(`/api/quality/issues/${id}`, {
      method: "PATCH",
      json: { ...texts, why_analysis: whys.filter((w) => w.trim()), implemented_on: implOn },
    }, true).catch(() => undefined);
    message.success("已儲存");
  }

  async function step(path: string) {
    if (dirty) await saveTexts();
    await act(path);
  }

  if (err) return <Result status="404" title={err} extra={<Link href="/quality">回品質異常清單</Link>} />;
  if (!x) return <Spin />;

  const full = x.full;
  const flowIdx = QI_FLOW.findIndex((f) => f.key === x.status);
  const editable = x.can_work && x.status !== "pending_approval";
  const field = (key: (typeof TEXT_FIELDS)[number], label: string, placeholder: string, rows = 3) => (
    <Form.Item label={label} key={key}>
      <Input.TextArea
        rows={rows}
        value={texts[key]}
        readOnly={!editable}
        placeholder={editable ? placeholder : ""}
        onChange={(e) => {
          setTexts((t) => ({ ...t, [key]: e.target.value }));
          setDirty(true);
        }}
        data-testid={`qi-${key}`}
      />
    </Form.Item>
  );

  return (
    <Space direction="vertical" size="middle" style={{ width: "100%" }} data-testid="qi-page">
      <Space wrap>
        <Link href="/quality">
          <Button icon={<ArrowLeftOutlined />}>品質異常</Button>
        </Link>
        <Button icon={<FilePdfOutlined />} href={authUrl(`/api/quality/issues/${x.id}/report.pdf?inline=true`)} target="_blank" data-testid="qi-pdf">
          8D 報告 PDF
        </Button>
        <AskAiButton target={{ type: "quality", id: x.id, title: `${x.number} ${x.title}` }} />
      </Space>

      <Card
        title={
          <Space wrap>
            <span>{x.number}</span>
            <QiSeverityTag s={x.severity} />
            <QiStatusTag x={x} />
            <span style={{ fontWeight: 400 }}>{x.title}</span>
          </Space>
        }
        extra={
          x.can_work && (
            <Button icon={<EditOutlined />} onClick={() => setModal("basics")} disabled={x.status === "pending_approval"} data-testid="qi-basics">
              基本資料
            </Button>
          )
        }
      >
        <Descriptions size="small" column={{ xs: 1, sm: 2, lg: 3 }}>
          <Descriptions.Item label="來源">
            {x.source.type === "manual" ? "手動建立" : x.source_link ? <Link href={x.source_link}>{`${x.source.label} ${x.source.number}`}</Link> : `${x.source.label} ${x.source.number}`}
          </Descriptions.Item>
          <Descriptions.Item label="類別">{x.category_label}</Descriptions.Item>
          <Descriptions.Item label="責任">{x.vendor ? `${x.responsibility_label}：${x.vendor.name}` : x.responsibility_label}</Descriptions.Item>
          <Descriptions.Item label="機台">{x.machine ? <Link href={`/machines/${x.machine.id}`}>{x.machine.serial}</Link> : "—"}</Descriptions.Item>
          <Descriptions.Item label="文件">
            {x.document ? <Link href={`/documents/${x.document.id}`}>{`${x.document.full_number} ${x.document.title}`}</Link> : "—"}
          </Descriptions.Item>
          <Descriptions.Item label="批號／數量">{`${x.lot_no || "—"}／${x.qty_affected ?? "—"}`}</Descriptions.Item>
          <Descriptions.Item label="負責人">{x.owner?.name ?? "—"}</Descriptions.Item>
          <Descriptions.Item label="小組">{x.team.map((t) => t.name).join("、") || "—"}</Descriptions.Item>
          <Descriptions.Item label="期限">
            <span style={x.overdue ? { color: "#cf1322" } : undefined}>{x.due_on ?? "—"}</span>
          </Descriptions.Item>
          <Descriptions.Item label="建立">{`${dt(x.created_at)} ${x.created_by}`}</Descriptions.Item>
          {x.closed_at && <Descriptions.Item label="結案">{`${dt(x.closed_at)} ${x.closed_by}`}</Descriptions.Item>}
          {x.cancel_reason && <Descriptions.Item label="作廢原因">{x.cancel_reason}</Descriptions.Item>}
        </Descriptions>

        {full && x.status !== "cancelled" && (
          <Steps
            size="small"
            style={{ marginTop: 16 }}
            current={x.status === "closed" ? QI_FLOW.length : flowIdx}
            items={[...QI_FLOW.map((f) => ({ title: f.title })), { title: "結案" }]}
          />
        )}
        {!full && x.status !== "cancelled" && x.status !== "closed" && (
          <Alert style={{ marginTop: 12 }} type="info" showIcon message="輕微異常：填寫原因與處置後即可結案；要走完整 8D 請把嚴重度改成主要或嚴重。" />
        )}
        {x.next_problems.length > 0 && x.can_work && (
          <Alert style={{ marginTop: 12 }} type="warning" showIcon message="推進到下一階段前還需要：" description={x.next_problems.join("；")} data-testid="qi-problems" />
        )}

        <Space wrap style={{ marginTop: 16 }}>
          {x.can_work && full && !["verify", "pending_approval"].includes(x.status) && (
            <Button type="primary" icon={<SendOutlined />} onClick={() => step("advance")} data-testid="qi-advance">
              完成 {QI_FLOW[flowIdx]?.title}，下一步
            </Button>
          )}
          {x.can_work && full && x.status === "verify" && (
            <Button type="primary" icon={<SendOutlined />} onClick={() => step("submit")} data-testid="qi-submit">
              送核准結案
            </Button>
          )}
          {x.can_work && !full && (
            <Button type="primary" icon={<CheckOutlined />} onClick={() => step("close")} data-testid="qi-close">
              結案
            </Button>
          )}
          {x.can_approve && (
            <>
              <Button type="primary" icon={<CheckOutlined />} onClick={() => setModal("approve")} data-testid="qi-approve">
                核准結案
              </Button>
              <Button onClick={() => setModal("send-back")} data-testid="qi-send-back">
                退回
              </Button>
            </>
          )}
          {x.can_edit && !x.ecr && x.status !== "cancelled" && (
            <Popconfirm
              title="把這張品質異常轉成 ECR？"
              onConfirm={async () => {
                try {
                  const r = await api<{ id: number; number: string }>(`/api/quality/issues/${x.id}/ecr`, { method: "POST" });
                  message.success(`已建立 ${r.number}`);
                  load();
                } catch (e) {
                  message.error((e as Error).message);
                }
              }}
            >
              <Button data-testid="qi-ecr">轉 ECR</Button>
            </Popconfirm>
          )}
          {x.ecr && (
            <Link href={`/changes/ecr/${x.ecr.id}`}>
              <Tag color="blue">ECR {x.ecr.number}</Tag>
            </Link>
          )}
          {x.can_edit && !x.lesson && x.status !== "cancelled" && (
            <LessonFromSource sourceType="quality_issue" sourceId={x.id} label="建立經驗教訓" onSaved={load} />
          )}
          {x.lesson && (
            <Link href={`/lessons?q=${encodeURIComponent(x.lesson.number)}`}>
              <Tag color="gold">經驗 {x.lesson.number}</Tag>
            </Link>
          )}
          {x.can_edit && ["open", "containment", "analysis", "action", "verify", "pending_approval"].includes(x.status) && (
            <Button danger onClick={() => setModal("cancel")}>
              作廢
            </Button>
          )}
          {x.can_reopen && <Button onClick={() => setModal("reopen")}>重新開啟</Button>}
        </Space>
      </Card>

      <Card
        title={full ? "8D 內容" : "原因與處置"}
        extra={
          editable && (
            <Button type="primary" disabled={!dirty} onClick={saveTexts} data-testid="qi-save">
              儲存
            </Button>
          )
        }
      >
        <Form layout="vertical">
          {field("description", "D2 問題描述", "何時、何地、什麼零件、什麼不良、數量", 4)}
          {full && (
            <>
              {field("containment", "D3 圍堵措施", "在製品、庫存、已出貨品的隔離與篩選")}
              <Actions x={x} stage="containment" users={users} call={call} />
            </>
          )}
          {field("root_cause", full ? "D4 根本原因" : "原因", "為什麼會發生")}
          {full && (
            <>
              <Form.Item label="5 Why">
                {whys.map((w, i) => (
                  <Input
                    key={i}
                    addonBefore={`Why ${i + 1}`}
                    style={{ marginBottom: 4 }}
                    value={w}
                    readOnly={!editable}
                    onChange={(e) => {
                      setWhys((ws) => ws.map((v, j) => (j === i ? e.target.value : v)));
                      setDirty(true);
                    }}
                  />
                ))}
                {editable && whys.length < 7 && (
                  <Button size="small" type="dashed" onClick={() => setWhys((ws) => [...ws, ""])}>
                    再問一次為什麼
                  </Button>
                )}
              </Form.Item>
              {field("escape_point", "流出原因", "為什麼沒有在前一關被攔下來", 2)}
            </>
          )}
          {field("corrective", full ? "D5 改善對策" : "處置／對策", "要做什麼改善")}
          {full && (
            <>
              <Actions x={x} stage="corrective" users={users} call={call} />
              {field("implemented_note", "D6 實施與效果確認", "實施日期、驗證數量與結果")}
              <Form.Item label="實施日期">
                <DatePicker
                  value={implOn ? dayjs(implOn) : null}
                  disabled={!editable}
                  onChange={(d) => {
                    setImplOn(d ? d.format("YYYY-MM-DD") : null);
                    setDirty(true);
                  }}
                />
              </Form.Item>
              {field("preventive", "D7 預防再發", "標準化、檢查表、圖面註記、水平展開到其他機種")}
              <Actions x={x} stage="preventive" users={users} call={call} />
            </>
          )}
          {x.closing_note && (
            <Form.Item label="D8 結案說明">
              <Typography.Paragraph style={{ margin: 0 }}>{x.closing_note}</Typography.Paragraph>
            </Form.Item>
          )}
        </Form>
      </Card>

      {(x.responsibility === "vendor" || x.vendor_status !== "none") && x.vendor && <VendorCard x={x} call={call} />}

      <Costs x={x} call={call} />

      <Card
        size="small"
        title="照片與附件"
        extra={
          x.can_work && (
            <Upload
              showUploadList={false}
              customRequest={async ({ file, onSuccess, onError }) => {
                const fd = new FormData();
                fd.append("file", file as Blob);
                try {
                  apply(await apiForm<QiDetail>(`/api/quality/issues/${x.id}/files`, fd), false);
                  onSuccess?.({});
                } catch (e) {
                  message.error((e as Error).message);
                  onError?.(e as Error);
                }
              }}
            >
              <Button icon={<PaperClipOutlined />} data-testid="qi-upload">
                上傳
              </Button>
            </Upload>
          )
        }
      >
        {x.files.length === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="沒有附件" />
        ) : (
          <Space wrap align="start">
            <Image.PreviewGroup>
              {x.files
                .filter((f) => f.image)
                .map((f) => (
                  <div key={f.id} style={{ textAlign: "center", width: 150 }}>
                    <Image src={f.url} width={140} height={105} style={{ objectFit: "cover" }} alt={f.name} />
                    <div style={{ fontSize: 12, color: "#666" }}>
                      {f.from_vendor ? <Tag color="purple">廠商</Tag> : null}
                      {f.by}
                    </div>
                  </div>
                ))}
            </Image.PreviewGroup>
            {x.files
              .filter((f) => !f.image)
              .map((f) => (
                <Space key={f.id}>
                  <a href={f.url} target="_blank" rel="noreferrer">
                    <PaperClipOutlined /> {f.name}
                  </a>
                  {f.from_vendor && <Tag color="purple">廠商</Tag>}
                  {x.can_work && (
                    <Popconfirm title="刪除附件？" onConfirm={() => call(`/api/quality/issues/${x.id}/files/${f.id}`, { method: "DELETE" })}>
                      <Button size="small" type="text" icon={<DeleteOutlined />} />
                    </Popconfirm>
                  )}
                </Space>
              ))}
          </Space>
        )}
      </Card>

      <Card size="small" title="DFMEA 關聯">
        {x.fmea_row ? (
          <Space>
            <Link href={`/fmeas/${x.fmea_row.fmea_id}`}>{x.fmea_row.fmea}</Link>
            <span>{x.fmea_row.failure_mode}</span>
            {x.can_edit && (
              <Button size="small" onClick={() => call(`/api/quality/issues/${x.id}/fmea`, { method: "PUT", json: { row_id: null } })}>
                取消關聯
              </Button>
            )}
          </Space>
        ) : !x.document ? (
          <Typography.Text type="secondary">指定相關文件後，可以關聯該文件 DFMEA 的失效模式。</Typography.Text>
        ) : x.can_edit ? (
          <Select
            style={{ width: 480 }}
            placeholder="選擇這份文件 DFMEA 的失效模式"
            onDropdownVisibleChange={(o) => o && !fmeaRows && api<typeof fmeaRows>(`/api/quality/issues/${x.id}/fmea-rows`).then(setFmeaRows).catch(() => setFmeaRows([]))}
            notFoundContent={fmeaRows ? "這份文件沒有 DFMEA" : <Spin size="small" />}
            options={(fmeaRows ?? []).map((r) => ({ value: r.id, label: `${r.fmea}・${r.failure_mode}（${r.cause}）${r.ap ? ` AP ${r.ap}` : ""}` }))}
            onChange={(v) => call(`/api/quality/issues/${x.id}/fmea`, { method: "PUT", json: { row_id: v } })}
          />
        ) : (
          "—"
        )}
      </Card>

      <Card size="small" title="時間軸">
        <Timeline
          items={x.logs.map((l) => ({
            color: l.kind === "reject" || l.kind === "cancel" ? "red" : l.kind === "approve" || l.kind === "close" ? "green" : "blue",
            children: (
              <>
                <Typography.Text type="secondary">
                  {dt(l.at)} {l.by}
                </Typography.Text>
                <div style={{ whiteSpace: "pre-wrap" }}>{l.body}</div>
              </>
            ),
          }))}
        />
        <Space.Compact style={{ width: "100%" }}>
          <Input placeholder="留言" value={comment} onChange={(e) => setComment(e.target.value)} />
          <Button
            disabled={!comment.trim()}
            onClick={async () => {
              await call(`/api/quality/issues/${x.id}/comments`, { method: "POST", json: { body: comment } }).catch(() => undefined);
              setComment("");
            }}
          >
            送出
          </Button>
        </Space.Compact>
      </Card>

      <BasicsModal x={x} open={modal === "basics"} users={users} onClose={() => setModal("")} call={call} />
      <ReasonModal
        title="作廢品質異常單"
        open={modal === "cancel"}
        placeholder="作廢原因"
        onCancel={() => setModal("")}
        onOk={async (reason) => {
          await act("cancel", { reason });
          setModal("");
        }}
      />
      <ReasonModal
        title="退回"
        open={modal === "send-back"}
        placeholder="退回原因（負責人會收到通知）"
        onCancel={() => setModal("")}
        onOk={async (reason) => {
          await act("send-back", { reason });
          setModal("");
        }}
      />
      <ReasonModal
        title="重新開啟"
        open={modal === "reopen"}
        placeholder="重新開啟原因"
        onCancel={() => setModal("")}
        onOk={async (reason) => {
          await act("reopen", { reason });
          setModal("");
        }}
      />
      <ReasonModal
        title="核准結案（D8）"
        open={modal === "approve"}
        required={false}
        placeholder="結案說明（選填）"
        onCancel={() => setModal("")}
        onOk={async (note) => {
          await act("approve", { note });
          setModal("");
        }}
      />
    </Space>
  );
}
