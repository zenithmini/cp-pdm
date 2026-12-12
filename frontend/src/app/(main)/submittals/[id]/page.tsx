"use client";

import { ArrowLeftOutlined, DownloadOutlined, EditOutlined, FileZipOutlined, PaperClipOutlined, StopOutlined, TeamOutlined } from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  Descriptions,
  Empty,
  Form,
  Input,
  List,
  Modal,
  Select,
  Space,
  Spin,
  Tag,
  Timeline,
  Typography,
  Upload,
} from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import LessonFromSource from "@/components/LessonFromSource";
import SubmittalFields, { submittalBody, type SubmittalFormValues } from "@/components/SubmittalFields";
import VendorLinkCard from "@/components/VendorLinkCard";
import {
  api,
  apiForm,
  type Project,
  type Recipient,
  type Submittal,
  SUBMITTAL_CODES,
  SUBMITTAL_STATUS,
  type SubmittalRoundInfo,
  type User,
} from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

function time(v: string | null | undefined) {
  return v ? dayjs(v).format("YYYY-MM-DD HH:mm") : "—";
}

function size(n: number) {
  return n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`;
}

function RoundCard({ s, r, isLatest, onChange }: { s: Submittal; r: SubmittalRoundInfo; isLatest: boolean; onChange: (s: Submittal) => void }) {
  const { message } = App.useApp();
  const [comment, setComment] = useState("");
  const [code, setCode] = useState("");
  const [result, setResult] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const deciding = isLatest && s.status === "reviewing" && s.can_decide;

  async function addComment() {
    if (!comment.trim()) return;
    setBusy("comment");
    try {
      onChange(await api<Submittal>(`/api/submittals/rounds/${r.id}/comments`, { method: "POST", json: { body: comment } }));
      setComment("");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function decide() {
    if (!code) return message.warning("請選擇審查代碼");
    const fd = new FormData();
    fd.append("code", code);
    fd.append("comment", result);
    if (file) fd.append("file", file);
    setBusy("decide");
    try {
      onChange(await apiForm<Submittal>(`/api/submittals/rounds/${r.id}/decision`, fd));
      message.success("已送出審查結果");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  return (
    <Card
      size="small"
      data-testid={`round-${r.seq}`}
      title={
        <Space wrap>
          第 {r.seq} 次送審
          {r.code ? <Tag color={SUBMITTAL_CODES[r.code].color}>{SUBMITTAL_CODES[r.code].label}</Tag> : <Tag color="blue">審查中</Tag>}
        </Space>
      }
      extra={
        <Button size="small" icon={<FileZipOutlined />} href={`/api/submittals/rounds/${r.id}/package.zip`}>
          整版下載
        </Button>
      }
    >
      <Descriptions size="small" column={{ xs: 1, md: 3 }}>
        <Descriptions.Item label="送審">
          {r.submitter_name}・{time(r.submitted_at)}
        </Descriptions.Item>
        <Descriptions.Item label="審查期限">{r.review_due ?? "—"}</Descriptions.Item>
        {r.code && (
          <Descriptions.Item label="審查">
            {r.decided_by}・{time(r.decided_at)}
          </Descriptions.Item>
        )}
      </Descriptions>
      {r.submitter_note && (
        <Typography.Paragraph style={{ whiteSpace: "pre-wrap" }}>
          <Typography.Text type="secondary">廠商說明：</Typography.Text>
          {r.submitter_note}
        </Typography.Paragraph>
      )}
      <List
        size="small"
        bordered
        dataSource={r.files}
        renderItem={(f) => (
          <List.Item extra={<Typography.Text type="secondary">{size(f.size)}</Typography.Text>}>
            <a href={`/api/submittals/files/${f.id}`}>
              <DownloadOutlined /> {f.filename}
            </a>
          </List.Item>
        )}
      />

      <Typography.Text strong style={{ display: "block", margin: "12px 0 4px" }}>
        內部意見（廠商看不到）
      </Typography.Text>
      {(r.comments ?? []).length === 0 && <Typography.Text type="secondary">尚無意見</Typography.Text>}
      {(r.comments ?? []).map((c) => (
        <div key={c.id} style={{ marginBottom: 6 }}>
          <Typography.Text strong>{c.user}</Typography.Text>{" "}
          <Typography.Text type="secondary">{time(c.created_at)}</Typography.Text>
          <div style={{ whiteSpace: "pre-wrap" }}>{c.body}</div>
        </div>
      ))}
      {isLatest && s.status === "reviewing" && s.can_comment && (
        <Space.Compact style={{ width: "100%", marginTop: 6 }}>
          <Input.TextArea
            autoSize={{ minRows: 1, maxRows: 4 }}
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            placeholder="留下審查意見"
            aria-label="內部意見"
          />
          <Button loading={busy === "comment"} onClick={addComment}>
            送出意見
          </Button>
        </Space.Compact>
      )}

      {r.code && (
        <Alert
          style={{ marginTop: 12 }}
          type={r.code === "C" ? "error" : r.code === "B" ? "warning" : "success"}
          message={`審查結果：${SUBMITTAL_CODES[r.code].label}`}
          description={
            <div>
              {r.comment && <div style={{ whiteSpace: "pre-wrap" }}>{r.comment}</div>}
              {r.result_filename && (
                <a href={`/api/submittals/rounds/${r.id}/result-file`}>
                  <PaperClipOutlined /> {r.result_filename}
                </a>
              )}
            </div>
          }
        />
      )}

      {deciding && (
        <Card size="small" type="inner" title="給審查結果（廠商會收到）" style={{ marginTop: 12 }} data-testid="decide-card">
          <Space direction="vertical" style={{ width: "100%" }}>
            <Space wrap>
              {Object.entries(SUBMITTAL_CODES).map(([k, v]) => (
                <Button key={k} type={code === k ? "primary" : "default"} danger={code === k && k === "C"} onClick={() => setCode(k)} data-testid={`decide-${k}`}>
                  {v.label}
                </Button>
              ))}
            </Space>
            <Input.TextArea rows={3} value={result} onChange={(e) => setResult(e.target.value)} placeholder="審查意見（B、C 必填，或附標註檔）" aria-label="審查意見" />
            <Upload
              maxCount={1}
              beforeUpload={(f) => {
                setFile(f);
                return false;
              }}
              onRemove={() => setFile(null)}
              fileList={file ? [{ uid: "1", name: file.name, status: "done" }] : []}
            >
              <Button icon={<PaperClipOutlined />}>附標註檔（選填，最多 50 MB）</Button>
            </Upload>
            <Button type="primary" loading={busy === "decide"} onClick={decide} data-testid="decide-submit">
              送出審查結果
            </Button>
          </Space>
        </Card>
      )}
    </Card>
  );
}

export default function SubmittalPage() {
  const { id } = useParams<{ id: string }>();
  const user = useCurrentUser();
  const editable = canEdit(user);
  const { message } = App.useApp();
  const [s, setS] = useState<Submittal | null>(null);
  const [error, setError] = useState("");
  const [projects, setProjects] = useState<Project[]>([]);
  const [recipients, setRecipients] = useState<Recipient[]>([]);
  const [users, setUsers] = useState<User[]>([]);
  const [editing, setEditing] = useState(false);
  const [coOpen, setCoOpen] = useState(false);
  const [coIds, setCoIds] = useState<number[]>([]);
  const [cancelOpen, setCancelOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [form] = Form.useForm<SubmittalFormValues>();

  const load = useCallback(() => {
    api<Submittal>(`/api/submittals/${id}`)
      .then(setS)
      .catch((e) => setError(e.message));
  }, [id]);
  useEffect(load, [load]);
  useEffect(() => {
    api<User[]>("/api/users").then(setUsers).catch(() => {});
  }, []);

  async function save<T>(fn: () => Promise<Submittal>, ok: string, close: () => void) {
    setBusy(true);
    try {
      setS(await fn());
      message.success(ok);
      close();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (error) return <Alert type="error" message={error} />;
  if (!s) return <Spin />;
  const open = ["waiting", "reviewing", "revise"].includes(s.status);
  const st = SUBMITTAL_STATUS[s.status];

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card
        title={
          <Space wrap>
            <Link href="/submittals">
              <ArrowLeftOutlined />
            </Link>
            {s.number}
            <Tag color={st.color}>{st.label}</Tag>
            {s.last_code && <Tag color={SUBMITTAL_CODES[s.last_code].color}>{SUBMITTAL_CODES[s.last_code].label}</Tag>}
            {s.overdue === "review" && <Tag color="red">審查逾期</Tag>}
            {s.overdue === "vendor" && <Tag color="orange">廠商逾期未送</Tag>}
          </Space>
        }
        extra={
          editable &&
          open && (
            <Space wrap>
              <Button
                icon={<EditOutlined />}
                onClick={() => {
                  api<Project[]>("/api/projects").then(setProjects).catch(() => {});
                  api<Recipient[]>("/api/recipients").then(setRecipients).catch(() => {});
                  form.setFieldsValue({
                    title: s.title,
                    recipient_id: s.recipient_id ?? undefined,
                    project_id: s.project?.id ?? null,
                    reviewer_id: s.reviewer?.id,
                    spec_ref: s.spec_ref,
                    description: s.description,
                    due_date: s.due_date ? dayjs(s.due_date) : null,
                    review_days: s.review_days,
                  });
                  setEditing(true);
                }}
              >
                修改
              </Button>
              <Button
                icon={<TeamOutlined />}
                onClick={() => {
                  setCoIds(s.co_reviewers.map((c) => c.id));
                  setCoOpen(true);
                }}
              >
                會簽同仁
              </Button>
              <Button danger icon={<StopOutlined />} onClick={() => (setReason(""), setCancelOpen(true))}>
                作廢
              </Button>
            </Space>
          )
        }
      >
        <Typography.Title level={5} style={{ marginTop: 0 }}>
          {s.title}
        </Typography.Title>
        <Descriptions size="small" bordered column={{ xs: 1, md: 3 }}>
          <Descriptions.Item label="廠商">
            {s.vendor_name}
            {s.vendor_contact ? `（${s.vendor_contact}）` : ""}
          </Descriptions.Item>
          <Descriptions.Item label="專案">{s.project ? `${s.project.code} ${s.project.name}` : "—"}</Descriptions.Item>
          <Descriptions.Item label="依據">{s.spec_ref || "—"}</Descriptions.Item>
          <Descriptions.Item label="主審">{s.reviewer?.name ?? "—"}</Descriptions.Item>
          <Descriptions.Item label="會簽">{s.co_reviewers.map((c) => c.name).join("、") || "—"}</Descriptions.Item>
          <Descriptions.Item label="期限">
            廠商應送 {s.due_date ?? "—"}；審查 {s.review_days} 天
          </Descriptions.Item>
          <Descriptions.Item label="建立">
            {s.created_by}・{time(s.created_at)}
          </Descriptions.Item>
          {s.closed_at && <Descriptions.Item label="結束">{time(s.closed_at)}</Descriptions.Item>}
          {s.cancel_reason && <Descriptions.Item label="作廢原因">{s.cancel_reason}</Descriptions.Item>}
          <Descriptions.Item label="說明" span={3}>
            <span style={{ whiteSpace: "pre-wrap" }}>{s.description || "—"}</span>
          </Descriptions.Item>
        </Descriptions>
      </Card>

      <Card
        title={`送審紀錄（${s.rounds.length} 次）`}
        extra={canEdit(user) && s.rounds.some((r) => r.code === "B" || r.code === "C") && <LessonFromSource sourceType="submittal" sourceId={s.id} />}
      >
        {s.rounds.length === 0 ? (
          <Empty description="廠商還沒送審。把下方的廠商連結傳給對方，對方上傳後會通知主審與會簽同仁。" />
        ) : (
          <Timeline
            items={[...s.rounds].reverse().map((r) => ({
              color: r.code === "C" ? "red" : r.code === "B" ? "orange" : r.code ? "green" : "blue",
              children: <RoundCard s={s} r={r} isLatest={r.seq === s.rounds.length} onChange={setS} />,
            }))}
          />
        )}
      </Card>

      <VendorLinkCard<Submittal> link={s.portal} endpoint={`/api/submittals/${s.id}/portal`} activity={s.activity} editable={editable} active={open} onChange={setS} />

      <Modal title="修改送審項目" open={editing} confirmLoading={busy} width={600} onCancel={() => setEditing(false)}
        onOk={async () => {
          const v = await form.validateFields();
          save(() => api<Submittal>(`/api/submittals/${s.id}`, { method: "PUT", json: submittalBody(v) }), "已儲存", () => setEditing(false));
        }}
      >
        <Form form={form} layout="vertical">
          <SubmittalFields projects={projects} recipients={recipients} users={users} withCo={false} />
        </Form>
      </Modal>
      <Modal title="會簽同仁" open={coOpen} confirmLoading={busy} onCancel={() => setCoOpen(false)}
        onOk={() => save(() => api<Submittal>(`/api/submittals/${s.id}/reviewers`, { method: "PUT", json: { user_ids: coIds } }), "已更新會簽同仁", () => setCoOpen(false))}
      >
        <Typography.Paragraph type="secondary">會簽同仁會收到送審通知並可留內部意見；結果由主審決定。</Typography.Paragraph>
        <Select mode="multiple" style={{ width: "100%" }} value={coIds} onChange={setCoIds} optionFilterProp="label"
          options={users.filter((u) => u.is_active && u.id !== s.reviewer?.id).map((u) => ({ value: u.id, label: u.display_name }))}
        />
      </Modal>
      <Modal title="作廢送審項目" open={cancelOpen} confirmLoading={busy} okButtonProps={{ danger: true }} onCancel={() => setCancelOpen(false)}
        onOk={() => save(() => api<Submittal>(`/api/submittals/${s.id}/cancel`, { method: "POST", json: { reason } }), "已作廢", () => setCancelOpen(false))}
      >
        <Input.TextArea rows={3} placeholder="作廢原因（必填）" value={reason} onChange={(e) => setReason(e.target.value)} />
      </Modal>
    </Space>
  );
}
