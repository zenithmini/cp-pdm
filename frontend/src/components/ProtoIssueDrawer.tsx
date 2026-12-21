"use client";

import { CheckOutlined, CloseOutlined, DeleteOutlined, PlusOutlined, StopOutlined } from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  Col,
  DatePicker,
  Descriptions,
  Drawer,
  Form,
  Image,
  Input,
  Modal,
  Row,
  Select,
  Space,
  Tag,
  Timeline,
  Typography,
  Upload,
} from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import {
  api,
  PROTO_CATEGORIES,
  PROTO_CM_TYPES,
  PROTO_SEVERITY,
  PROTO_STATUS,
  type ProtoBomRow,
  type ProtoBuild,
  type ProtoIssue,
  type ProtoStatus,
  type User,
} from "@/lib/api";
import QualityFromSource from "@/components/QualityFromSource";
import { canEdit, useCurrentUser } from "@/lib/session";

export function SeverityTag({ s }: { s: string }) {
  const x = PROTO_SEVERITY[s];
  return <Tag color={x?.color}>{s}</Tag>;
}

export function ProtoStatusTag({ s }: { s: ProtoStatus }) {
  const x = PROTO_STATUS[s];
  return <Tag color={x.color}>{x.label}</Tag>;
}

export function bomOptions(bom: ProtoBomRow[] | undefined) {
  return (bom ?? []).map((r) => ({
    value: r.path,
    label: `${r.path}　${"　".repeat(Math.max(0, r.level - 1))}${r.number} ${r.name}`,
  }));
}

/** 試作問題詳細（P51）：資料、原因與對策、狀態、轉 ECR、驗證、照片、討論。 */
export default function ProtoIssueDrawer({
  issueId,
  build,
  onClose,
  onChanged,
}: {
  issueId: number | null;
  build?: ProtoBuild | null;
  onClose: () => void;
  onChanged?: () => void;
}) {
  const { message } = App.useApp();
  const user = useCurrentUser();
  const editor = canEdit(user);
  const [it, setIt] = useState<ProtoIssue | null>(null);
  const [users, setUsers] = useState<User[]>([]);
  const [builds, setBuilds] = useState<ProtoBuild[]>([]);
  const [form] = Form.useForm();
  const [saving, setSaving] = useState(false);
  const [reasonOpen, setReasonOpen] = useState(false);
  const [verifyOpen, setVerifyOpen] = useState<"ok" | "ng" | null>(null);
  const [text, setText] = useState("");
  const [verifyBuild, setVerifyBuild] = useState<number | null>(null);
  const [comment, setComment] = useState("");

  const load = useCallback(async () => {
    if (!issueId) return;
    const x = await api<ProtoIssue>(`/api/prototypes/issues/${issueId}`);
    setIt(x);
  }, [issueId]);

  useEffect(() => {
    setIt(null);
    if (issueId) load().catch((e) => message.error((e as Error).message));
  }, [issueId, load, message]);
  useEffect(() => {
    if (issueId && !users.length) api<User[]>("/api/users").then((u) => setUsers(u.filter((x) => x.is_active))).catch(() => undefined);
    if (issueId && !builds.length) api<ProtoBuild[]>("/api/prototypes").then(setBuilds).catch(() => undefined);
  }, [issueId, users.length, builds.length]);

  async function run(fn: () => Promise<ProtoIssue>, ok: string) {
    try {
      setIt(await fn());
      message.success(ok);
      onChanged?.();
      return true;
    } catch (e) {
      message.error((e as Error).message);
      return false;
    }
  }

  async function save() {
    const v = await form.validateFields();
    setSaving(true);
    await run(
      () =>
        api<ProtoIssue>(`/api/prototypes/issues/${issueId}`, {
          method: "PATCH",
          json: {
            ...v,
            bom_path: v.bom_path ?? "",
            assignee_id: v.assignee_id ?? null,
            due_date: v.due_date ? v.due_date.format("YYYY-MM-DD") : null,
            countermeasure_type: v.countermeasure_type ?? "",
          },
        }),
      "已儲存",
    );
    setSaving(false);
  }

  const setStatus = (status: ProtoStatus, reason = "") =>
    run(() => api<ProtoIssue>(`/api/prototypes/issues/${issueId}/status`, { method: "POST", json: { status, reason } }), "已更新狀態");

  async function toEcr() {
    try {
      const r = await api<{ ecr: { id: number; number: string }; issue: ProtoIssue }>(`/api/prototypes/issues/${issueId}/ecr`, { method: "POST" });
      setIt(r.issue);
      message.success(`已建立 ${r.ecr.number}`);
      onChanged?.();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function upload(file: File) {
    const fd = new FormData();
    fd.append("photos", file);
    await run(() => api<ProtoIssue>(`/api/prototypes/issues/${issueId}/photos`, { method: "POST", body: fd }), "已上傳照片");
    return false;
  }

  const s = it?.status;
  const active = s && ["open", "analyzing", "countermeasure", "verifying"].includes(s);
  return (
    <Drawer
      open={!!issueId}
      onClose={onClose}
      width={860}
      title={
        it ? (
          <Space wrap>
            <span>{it.number}</span>
            <ProtoStatusTag s={it.status} />
            <SeverityTag s={it.severity} />
            <Tag>{it.category_label}</Tag>
            {it.overdue && <Tag color="red">逾期</Tag>}
          </Space>
        ) : (
          "試作問題"
        )
      }
      destroyOnHidden
      data-testid="proto-drawer"
    >
      {it && (
        <>
          <Descriptions size="small" column={2} bordered style={{ marginBottom: 12 }}>
            <Descriptions.Item label="試作">
              <Link href={`/prototypes/${it.build.id}`}>{it.build.code}</Link>
            </Descriptions.Item>
            <Descriptions.Item label="位置">
              {it.bom_path ? `${it.bom_path}　` : ""}
              {it.document ? (
                <Link href={`/documents/${it.document.id}`}>
                  {it.document.full_number} {it.document.title}
                </Link>
              ) : (
                "—"
              )}
              {it.document_version_label && <Typography.Text type="secondary">（發現時 {it.document_version_label} 版）</Typography.Text>}
            </Descriptions.Item>
            <Descriptions.Item label="ECR">
              {it.ecr ? (
                <Link href={`/changes/ecr/${it.ecr.id}`} data-testid="proto-ecr-link">
                  {it.ecr.number}
                </Link>
              ) : (
                "—"
              )}
            </Descriptions.Item>
            <Descriptions.Item label="驗證">
              {it.verify_build ? `${it.verify_build.code}　` : ""}
              {it.verify_result ? (
                <Tag color={it.verify_result === "ok" ? "green" : "red"}>{it.verify_result.toUpperCase()}</Tag>
              ) : (
                "—"
              )}
              {it.verify_note}
            </Descriptions.Item>
            <Descriptions.Item label="建立">
              {it.created_by.display_name}・{dayjs(it.created_at).format("YYYY-MM-DD")}
            </Descriptions.Item>
            <Descriptions.Item label="結案">{it.closed_at ? dayjs(it.closed_at).format("YYYY-MM-DD") : "—"}</Descriptions.Item>
            {it.status === "rejected" && (
              <Descriptions.Item label="不處理原因" span={2}>
                {it.reject_reason}
              </Descriptions.Item>
            )}
          </Descriptions>

          {editor && (
            <Space wrap style={{ marginBottom: 12 }} data-testid="proto-actions">
              <QualityFromSource sourceType="prototype_issue" sourceId={it.id} />
              {s === "open" && <Button onClick={() => setStatus("analyzing")}>開始分析</Button>}
              {(s === "open" || s === "analyzing") && <Button onClick={() => setStatus("countermeasure")}>進入對策</Button>}
              {s === "countermeasure" && (
                <Button type="primary" onClick={() => setStatus("verifying")} data-testid="proto-to-verify">
                  送樣機驗證
                </Button>
              )}
              {(s === "verifying" || s === "countermeasure") && (
                <>
                  <Button
                    icon={<CheckOutlined />}
                    onClick={() => {
                      setText("");
                      setVerifyBuild(it.verify_build?.id ?? null);
                      setVerifyOpen("ok");
                    }}
                    data-testid="proto-verify-ok"
                  >
                    驗證 OK
                  </Button>
                  <Button
                    icon={<CloseOutlined />}
                    danger
                    onClick={() => {
                      setText("");
                      setVerifyBuild(it.verify_build?.id ?? null);
                      setVerifyOpen("ng");
                    }}
                  >
                    驗證 NG
                  </Button>
                </>
              )}
              {active && !it.ecr && (
                <Button onClick={toEcr} data-testid="proto-to-ecr">
                  轉 ECR
                </Button>
              )}
              {active && (
                <Button
                  icon={<StopOutlined />}
                  onClick={() => {
                    setText("");
                    setReasonOpen(true);
                  }}
                >
                  不處理
                </Button>
              )}
              {(s === "closed" || s === "rejected") && <Button onClick={() => setStatus("open")}>重新開啟</Button>}
            </Space>
          )}

          <Form
            key={it.id}
            form={form}
            layout="vertical"
            disabled={!editor}
            preserve={false}
            initialValues={{
              title: it.title,
              description: it.description,
              category: it.category,
              severity: it.severity,
              bom_path: it.bom_path || undefined,
              assignee_id: it.assignee?.id,
              due_date: it.due_date ? dayjs(it.due_date) : null,
              root_cause: it.root_cause,
              countermeasure: it.countermeasure,
              countermeasure_type: it.countermeasure_type || undefined,
            }}
          >
            <Row gutter={12}>
              <Col span={24}>
                <Form.Item name="title" label="標題" rules={[{ required: true, message: "請填寫標題" }]}>
                  <Input maxLength={255} />
                </Form.Item>
              </Col>
              <Col span={24}>
                <Form.Item name="description" label="現象">
                  <Input.TextArea rows={2} />
                </Form.Item>
              </Col>
              <Col span={8}>
                <Form.Item name="category" label="分類">
                  <Select options={Object.entries(PROTO_CATEGORIES).map(([value, label]) => ({ value, label }))} />
                </Form.Item>
              </Col>
              <Col span={8}>
                <Form.Item name="severity" label="嚴重度">
                  <Select options={Object.entries(PROTO_SEVERITY).map(([value, x]) => ({ value, label: x.label }))} />
                </Form.Item>
              </Col>
              <Col span={8}>
                <Form.Item name="bom_path" label="BOM 位置">
                  <Select allowClear showSearch optionFilterProp="label" options={bomOptions(build?.bom)} placeholder="不在 BOM" />
                </Form.Item>
              </Col>
              <Col span={12}>
                <Form.Item name="assignee_id" label="負責人">
                  <Select
                    allowClear
                    showSearch
                    optionFilterProp="label"
                    options={users.map((u) => ({ value: u.id, label: u.display_name }))}
                    data-testid="proto-assignee"
                  />
                </Form.Item>
              </Col>
              <Col span={12}>
                <Form.Item name="due_date" label="期限">
                  <DatePicker style={{ width: "100%" }} />
                </Form.Item>
              </Col>
              <Col span={24}>
                <Form.Item name="root_cause" label="原因">
                  <Input.TextArea rows={2} data-testid="proto-root-cause" />
                </Form.Item>
              </Col>
              <Col span={16}>
                <Form.Item name="countermeasure" label="對策">
                  <Input.TextArea rows={2} data-testid="proto-countermeasure" />
                </Form.Item>
              </Col>
              <Col span={8}>
                <Form.Item name="countermeasure_type" label="對策類型">
                  <Select allowClear options={Object.entries(PROTO_CM_TYPES).map(([value, label]) => ({ value, label }))} data-testid="proto-cm-type" />
                </Form.Item>
              </Col>
            </Row>
            {editor && (
              <Button type="primary" onClick={save} loading={saving} data-testid="proto-save">
                儲存
              </Button>
            )}
          </Form>

          <Card size="small" title={`照片（${it.photos?.length ?? 0}）`} style={{ marginTop: 16 }}>
            <Space wrap>
              <Image.PreviewGroup>
                {it.photos?.map((p) => (
                  <div key={p.id} style={{ position: "relative" }}>
                    <Image
                      width={120}
                      height={90}
                      style={{ objectFit: "cover", borderRadius: 4 }}
                      src={`/api/prototypes/issues/${it.id}/photos/${p.id}`}
                      alt="照片"
                    />
                    {editor && (
                      <Button
                        size="small"
                        type="text"
                        danger
                        icon={<DeleteOutlined />}
                        style={{ position: "absolute", top: 0, right: 0, background: "rgba(255,255,255,0.8)" }}
                        onClick={() =>
                          run(() => api<ProtoIssue>(`/api/prototypes/issues/${it.id}/photos/${p.id}`, { method: "DELETE" }).then(() => api<ProtoIssue>(`/api/prototypes/issues/${it.id}`)), "已刪除照片")
                        }
                      />
                    )}
                  </div>
                ))}
              </Image.PreviewGroup>
              {editor && (
                <Upload accept="image/*" showUploadList={false} multiple beforeUpload={(f) => upload(f as File)}>
                  <Button icon={<PlusOutlined />} style={{ width: 120, height: 90 }} data-testid="proto-photo-add">
                    照片
                  </Button>
                </Upload>
              )}
            </Space>
          </Card>

          <Card size="small" title="討論與歷程" style={{ marginTop: 16 }}>
            <Timeline
              items={(it.comments ?? []).map((c) => ({
                color: c.kind === "comment" ? "blue" : c.kind === "verify" ? "green" : "gray",
                children: (
                  <div>
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      {c.user?.display_name ?? "系統"}・{dayjs(c.created_at).format("MM-DD HH:mm")}
                    </Typography.Text>
                    <div style={{ whiteSpace: "pre-wrap" }}>{c.body}</div>
                  </div>
                ),
              }))}
            />
            {user.role !== "viewer" && (
              <Space.Compact style={{ width: "100%" }}>
                <Input value={comment} onChange={(e) => setComment(e.target.value)} placeholder="留言" />
                <Button
                  disabled={!comment.trim()}
                  onClick={async () => {
                    if (await run(() => api<ProtoIssue>(`/api/prototypes/issues/${it.id}/comments`, { method: "POST", json: { body: comment } }), "已留言"))
                      setComment("");
                  }}
                >
                  送出
                </Button>
              </Space.Compact>
            )}
          </Card>

          <Modal
            title="不處理"
            open={reasonOpen}
            onCancel={() => setReasonOpen(false)}
            okButtonProps={{ disabled: !text.trim() }}
            onOk={async () => {
              if (await setStatus("rejected", text)) setReasonOpen(false);
            }}
            destroyOnHidden
          >
            <Input.TextArea rows={3} value={text} onChange={(e) => setText(e.target.value)} placeholder="不處理的原因（例如：規格內、不影響功能）" />
          </Modal>
          <Modal
            title={verifyOpen === "ok" ? "樣機驗證 OK" : "樣機驗證 NG"}
            open={!!verifyOpen}
            onCancel={() => setVerifyOpen(null)}
            okButtonProps={{ "data-testid": "proto-verify-submit" } as never}
            onOk={async () => {
              const ok = await run(
                () =>
                  api<ProtoIssue>(`/api/prototypes/issues/${it.id}/verify`, {
                    method: "POST",
                    json: { result: verifyOpen, note: text, build_id: verifyBuild },
                  }),
                verifyOpen === "ok" ? "驗證 OK，已結案" : "驗證 NG，退回對策中",
              );
              if (ok) setVerifyOpen(null);
            }}
            destroyOnHidden
          >
            {verifyOpen === "ok" && !it.countermeasure && <Alert type="warning" showIcon message="還沒有對策內容，請先填寫並儲存" style={{ marginBottom: 8 }} />}
            <Space direction="vertical" style={{ width: "100%" }}>
              <Select
                value={verifyBuild ?? undefined}
                onChange={setVerifyBuild}
                placeholder="在哪一台樣機驗證"
                options={builds.map((b) => ({ value: b.id, label: `${b.code} ${b.name}` }))}
                style={{ width: "100%" }}
                data-testid="proto-verify-build"
              />
              <Input.TextArea rows={3} value={text} onChange={(e) => setText(e.target.value)} placeholder="驗證說明" data-testid="proto-verify-note" />
            </Space>
          </Modal>
        </>
      )}
    </Drawer>
  );
}
