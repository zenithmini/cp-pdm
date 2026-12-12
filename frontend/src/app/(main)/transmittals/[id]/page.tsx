"use client";

import {
  ArrowLeftOutlined,
  DeleteOutlined,
  DownloadOutlined,
  FilePdfOutlined,
  ImportOutlined,
  MessageOutlined,
  PlusOutlined,
  SendOutlined,
  StopOutlined,
} from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  DatePicker,
  Descriptions,
  Form,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Select,
  Space,
  Spin,
  Table,
  Tag,
  Typography,
  Upload,
} from "antd";
import dayjs, { type Dayjs } from "dayjs";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import DocPicker from "@/components/DocPicker";
import PortalCard from "@/components/PortalCard";
import TransmittalFlags from "@/components/TransmittalFlags";
import TransmittalHeaderForm, { headerBody, type HeaderValues } from "@/components/TransmittalHeaderForm";
import {
  api,
  apiForm,
  DOC_TYPES,
  REPLY_CODES,
  type ReplyCode,
  TRANSMITTAL_FORMATS,
  TRANSMITTAL_PURPOSE,
  TRANSMITTAL_STATUS,
  type Transmittal,
  type TransmittalItem,
  type Version,
} from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

function VersionSelect({ item, onChange, allowUnreleased }: { item: TransmittalItem; onChange: (id: number) => void; allowUnreleased: boolean }) {
  const [versions, setVersions] = useState<Version[] | null>(null);
  const load = () => {
    if (!versions) api<Version[]>(`/api/documents/${item.document.id}/versions`).then(setVersions).catch(() => setVersions([]));
  };
  const opts = (versions ?? []).filter((v) => v.released_at || allowUnreleased);
  // 同一版次可能有多個工作版本；只列發行版與各版次最新的工作版本
  const seen = new Set<string>();
  const options = opts
    .filter((v) => {
      const k = v.released_at ? `r${v.id}` : `w${v.revision}`;
      if (seen.has(k)) return false;
      seen.add(k);
      return true;
    })
    .map((v) => ({ value: v.id, label: `${v.revision} 版${v.released_at ? "" : "（未發行）"}` }));
  return (
    <Select
      size="small"
      style={{ width: 130 }}
      value={item.version_id}
      onFocus={load}
      onDropdownVisibleChange={(o) => o && load()}
      loading={versions === null}
      onChange={onChange}
      options={options.some((o) => o.value === item.version_id) ? options : [{ value: item.version_id, label: `${item.revision} 版` }, ...options]}
    />
  );
}

export default function TransmittalDetailPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const user = useCurrentUser();
  const editable = canEdit(user);
  const { message, modal } = App.useApp();
  const [t, setT] = useState<Transmittal | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [form] = Form.useForm<HeaderValues>();
  const [picked, setPicked] = useState<number[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [replyOpen, setReplyOpen] = useState(false);
  const [cancelOpen, setCancelOpen] = useState(false);
  const [replyForm] = Form.useForm<{ code: ReplyCode; reply_on: Dayjs; note?: string }>();
  const [replyFile, setReplyFile] = useState<File | null>(null);
  const [cancelReason, setCancelReason] = useState("");

  const apply = useCallback(
    (x: Transmittal) => {
      setT(x);
      form.setFieldsValue({
        project_id: x.project?.id ?? null,
        recipient_id: x.recipient_id,
        purpose: x.purpose,
        subject: x.subject,
        note: x.note,
        file_format: x.file_format,
        stamp: x.stamp,
        reply_due: x.reply_due ? dayjs(x.reply_due) : null,
      });
    },
    [form],
  );
  const load = useCallback(() => {
    api<Transmittal>(`/api/transmittals/${id}`)
      .then(apply)
      .catch((e) => setError(e.message));
  }, [id, apply]);
  useEffect(load, [load]);

  async function run<T>(key: string, fn: () => Promise<T>, ok?: string) {
    setBusy(key);
    try {
      const r = await fn();
      if (ok) message.success(ok);
      return r;
    } catch (e) {
      message.error((e as Error).message);
      return undefined;
    } finally {
      setBusy(null);
    }
  }

  if (error) return <Alert type="error" message={error} />;
  if (!t) return <Spin />;
  const draft = t.status === "draft";
  const canChange = draft && editable;
  const active = t.status === "issued" || t.status === "replied";
  const allowUnreleased = t.purpose === "for_reference" || t.purpose === "for_quotation";

  async function saveHeader() {
    const v = await form.validateFields();
    const r = await run("save", () => api<Transmittal>(`/api/transmittals/${t!.id}`, { method: "PUT", json: headerBody(v) }), "已儲存");
    if (r) apply(r);
  }

  async function addDocs() {
    for (const docId of picked) {
      const r = await run("add", () => api<Transmittal>(`/api/transmittals/${t!.id}/items`, { method: "POST", json: { document_id: docId } }));
      if (r) apply(r);
    }
    setPicked([]);
  }

  async function fromDeliverables() {
    const r = await run("deliv", () =>
      api<{ added: number; skipped: string[]; transmittal: Transmittal }>(`/api/transmittals/${t!.id}/items/from-deliverables`, { method: "POST" }),
    );
    if (!r) return;
    apply(r.transmittal);
    if (r.skipped.length)
      modal.info({
        title: `已加入 ${r.added} 份，略過 ${r.skipped.length} 份`,
        content: (
          <ul style={{ paddingLeft: 18 }}>
            {r.skipped.map((s) => (
              <li key={s}>{s}</li>
            ))}
          </ul>
        ),
      });
    else message.success(`已從交付清單加入 ${r.added} 份`);
  }

  async function updateItem(item: TransmittalItem, body: Record<string, unknown>) {
    const r = await run("item", () => api<Transmittal>(`/api/transmittals/${t!.id}/items/${item.id}`, { method: "PUT", json: body }));
    if (r) apply(r);
  }

  async function removeItem(item: TransmittalItem) {
    const r = await run("item", () => api<Transmittal>(`/api/transmittals/${t!.id}/items/${item.id}`, { method: "DELETE" }));
    if (r) apply(r);
  }

  async function issue() {
    // 先存表頭，避免改了沒存就發出
    const v = await form.validateFields();
    modal.confirm({
      title: `發出 ${t!.number}？`,
      content: `發給 ${t!.recipient_name || "收件單位"}，共 ${t!.items.length} 份文件。發出後版次鎖定，不能再修改。`,
      okText: "發出",
      onOk: async () => {
        const saved = await run("save", () => api<Transmittal>(`/api/transmittals/${t!.id}`, { method: "PUT", json: headerBody(v) }));
        if (!saved) return;
        const r = await run("issue", () => api<Transmittal>(`/api/transmittals/${t!.id}/issue`, { method: "POST" }), "已發出");
        if (r) apply(r);
      },
    });
  }

  async function submitReply() {
    const v = await replyForm.validateFields();
    const fd = new FormData();
    fd.append("code", v.code);
    fd.append("reply_on", v.reply_on.format("YYYY-MM-DD"));
    fd.append("note", v.note ?? "");
    if (replyFile) fd.append("file", replyFile);
    const r = await run("reply", () => apiForm<Transmittal>(`/api/transmittals/${t!.id}/reply`, fd), "已登記回覆");
    if (r) {
      apply(r);
      setReplyOpen(false);
    }
  }

  async function doCancel() {
    const r = await run(
      "cancel",
      () => api<Transmittal>(`/api/transmittals/${t!.id}/cancel`, { method: "POST", json: { reason: cancelReason } }),
      "已作廢",
    );
    if (r) {
      apply(r);
      setCancelOpen(false);
    }
  }

  const itemColumns = [
    { title: "項次", width: 56, render: (_: unknown, __: TransmittalItem, i: number) => i + 1 },
    {
      title: "編號",
      width: 170,
      render: (_: unknown, i: TransmittalItem) => <Link href={`/documents/${i.document.id}`}>{i.number}</Link>,
    },
    {
      title: "版次",
      width: 150,
      render: (_: unknown, i: TransmittalItem) =>
        canChange ? (
          <VersionSelect item={i} allowUnreleased={allowUnreleased} onChange={(vid) => updateItem(i, { version_id: vid })} />
        ) : (
          i.revision
        ),
    },
    { title: "名稱", render: (_: unknown, i: TransmittalItem) => i.document.title },
    { title: "類型", width: 90, render: (_: unknown, i: TransmittalItem) => DOC_TYPES[i.document.doc_type] },
    {
      title: "份數",
      width: 90,
      render: (_: unknown, i: TransmittalItem) =>
        canChange ? (
          <InputNumber size="small" min={1} max={999} defaultValue={i.copies} style={{ width: 70 }} onBlur={(e) => {
            const n = Number(e.target.value);
            if (n && n !== i.copies) updateItem(i, { copies: n });
          }} />
        ) : (
          i.copies
        ),
    },
    {
      title: "標示",
      width: 170,
      render: (_: unknown, i: TransmittalItem) => (
        <Space size={4} wrap>
          {!i.released && <Tag color="orange">未發行</Tag>}
          {i.newer_revision && <Tag color="purple">已有新版 {i.newer_revision}</Tag>}
          {i.document.state === "obsolete" && <Tag>作廢</Tag>}
        </Space>
      ),
    },
    ...(canChange
      ? [
          {
            title: "",
            width: 48,
            render: (_: unknown, i: TransmittalItem) => (
              <Popconfirm title={`移除 ${i.number}？`} onConfirm={() => removeItem(i)}>
                <Button type="text" size="small" danger icon={<DeleteOutlined />} aria-label="移除" />
              </Popconfirm>
            ),
          },
        ]
      : []),
  ];

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card
        title={
          <Space wrap>
            <Link href="/transmittals">
              <ArrowLeftOutlined />
            </Link>
            {t.number}
            <Tag color={TRANSMITTAL_STATUS[t.status].color}>{TRANSMITTAL_STATUS[t.status].label}</Tag>
            {t.reply_code && <Tag color={REPLY_CODES[t.reply_code].color}>{REPLY_CODES[t.reply_code].label}</Tag>}
            <TransmittalFlags t={t} />
          </Space>
        }
        extra={
          <Space wrap>
            <Button icon={<FilePdfOutlined />} href={`/api/transmittals/${t.id}/cover.pdf`} target="_blank">
              {draft ? "預覽封面" : "封面 PDF"}
            </Button>
            {active && (
              <Button icon={<DownloadOutlined />} href={`/api/transmittals/${t.id}/package.zip`}>
                下載檔案包
              </Button>
            )}
            {canChange && (
              <>
                <Popconfirm title="刪除這張草稿？" onConfirm={async () => {
                  if (await run("del", () => api(`/api/transmittals/${t.id}`, { method: "DELETE" }), "已刪除")) router.push("/transmittals");
                }}>
                  <Button danger icon={<DeleteOutlined />}>
                    刪除草稿
                  </Button>
                </Popconfirm>
                <Button type="primary" icon={<SendOutlined />} loading={busy === "issue"} onClick={issue} disabled={!t.items.length}>
                  發出
                </Button>
              </>
            )}
            {active && editable && (
              <>
                <Button
                  type="primary"
                  icon={<MessageOutlined />}
                  onClick={() => {
                    replyForm.resetFields();
                    replyForm.setFieldsValue({
                      code: t.reply_code || undefined,
                      reply_on: t.reply_on ? dayjs(t.reply_on) : dayjs(),
                      note: t.reply_note,
                    });
                    setReplyFile(null);
                    setReplyOpen(true);
                  }}
                >
                  {t.status === "replied" ? "修改回覆" : "登記回覆"}
                </Button>
                <Button icon={<StopOutlined />} onClick={() => (setCancelReason(""), setCancelOpen(true))}>
                  作廢
                </Button>
              </>
            )}
          </Space>
        }
      >
        {t.status === "cancelled" && <Alert type="warning" showIcon message={`已作廢：${t.cancel_reason}`} style={{ marginBottom: 16 }} />}
        {draft && t.ecn && (
          <Alert
            type="info"
            showIcon
            style={{ marginBottom: 16 }}
            message={
              <span>
                依 <Link href={`/changes/ecn/${t.ecn.id}`}>{t.ecn.number}</Link> 變更後的新版次重發，已帶入最新發行版；確認收件單位與內容後再發出。
              </span>
            }
          />
        )}
        {draft ? (
          <>
            <TransmittalHeaderForm form={form} editable={canChange} />
            {canChange && (
              <Button loading={busy === "save"} onClick={saveHeader}>
                儲存表頭
              </Button>
            )}
          </>
        ) : (
          <Descriptions bordered size="small" column={{ xs: 1, md: 2 }}>
            <Descriptions.Item label="收件單位">
              {t.recipient_name}
              {t.recipient_contact && `（${t.recipient_contact}）`}
            </Descriptions.Item>
            <Descriptions.Item label="專案">{t.project ? `${t.project.code} ${t.project.name}` : "—"}</Descriptions.Item>
            <Descriptions.Item label="用途">{TRANSMITTAL_PURPOSE[t.purpose]}</Descriptions.Item>
            <Descriptions.Item label="發出">
              {t.issued_on ?? "—"}　{t.issued_by}
            </Descriptions.Item>
            <Descriptions.Item label="主旨">{t.subject || "—"}</Descriptions.Item>
            {t.ecn && (
              <Descriptions.Item label="重發來源">
                <Link href={`/changes/ecn/${t.ecn.id}`}>{t.ecn.number}</Link>
              </Descriptions.Item>
            )}
            <Descriptions.Item label="期望回覆日">{t.reply_due ?? "—"}</Descriptions.Item>
            <Descriptions.Item label="檔案包">
              {TRANSMITTAL_FORMATS[t.file_format]}
              {t.stamp ? "，PDF 加發圖浮水印" : "，不加浮水印"}
            </Descriptions.Item>
            <Descriptions.Item label="說明">{t.note || "—"}</Descriptions.Item>
            {t.reply_code && (
              <>
                <Descriptions.Item label="回覆">
                  <Tag color={REPLY_CODES[t.reply_code].color}>{REPLY_CODES[t.reply_code].label}</Tag>
                  {t.reply_on}（{t.reply_source === "portal" ? `廠商線上回覆：${t.replied_by}` : `${t.replied_by} 登記`}）
                </Descriptions.Item>
                <Descriptions.Item label="回覆附檔">
                  {t.reply_filename ? <a href={`/api/transmittals/${t.id}/reply-file`}>{t.reply_filename}</a> : "—"}
                </Descriptions.Item>
                <Descriptions.Item label="回覆意見" span={2}>
                  <Typography.Paragraph style={{ whiteSpace: "pre-wrap", margin: 0 }}>{t.reply_note || "—"}</Typography.Paragraph>
                </Descriptions.Item>
              </>
            )}
          </Descriptions>
        )}
      </Card>

      {t.status !== "draft" && <PortalCard t={t} editable={editable} onChange={apply} />}

      <Card
        title={`文件（${t.items.length} 項，共 ${t.items.reduce((s, i) => s + i.copies, 0)} 份）`}
        extra={
          !canChange && t.paper_copies?.count ? (
            <Link href={`/paper-copies?tab=all&transmittal_id=${t.id}`} data-testid="transmittal-paper">
              已自動登記 {t.paper_copies.copies} 份紙本
            </Link>
          ) : canChange && (
            <Space wrap>
              <div style={{ width: 340 }}>
                <DocPicker value={picked} onChange={setPicked} placeholder="輸入圖號或名稱加入文件" />
              </div>
              <Button icon={<PlusOutlined />} disabled={!picked.length} loading={busy === "add"} onClick={addDocs}>
                加入
              </Button>
              <Button icon={<ImportOutlined />} loading={busy === "deliv"} disabled={!t.project} onClick={fromDeliverables}>
                從交付清單加入
              </Button>
            </Space>
          )
        }
      >
        {t.items.some((i) => i.newer_revision) && (
          <Alert
            type="warning"
            showIcon
            style={{ marginBottom: 12 }}
            message="部分文件在發出後已發行新版，對方手上的是舊版，請考慮重發。"
          />
        )}
        <Table<TransmittalItem>
          rowKey="id"
          size="small"
          pagination={false}
          dataSource={t.items}
          scroll={{ x: 900 }}
          locale={{ emptyText: canChange ? "用右上角搜尋加入文件，或從交付清單加入" : "沒有文件" }}
          columns={itemColumns}
        />
      </Card>

      <Modal title="登記對方回覆" open={replyOpen} onOk={submitReply} confirmLoading={busy === "reply"} onCancel={() => setReplyOpen(false)}>
        <Form form={replyForm} layout="vertical">
          <Form.Item name="code" label="回覆代碼" rules={[{ required: true, message: "請選擇回覆代碼" }]}>
            <Select options={(Object.keys(REPLY_CODES) as ReplyCode[]).map((k) => ({ value: k, label: REPLY_CODES[k].label }))} />
          </Form.Item>
          <Form.Item name="reply_on" label="回覆日期" rules={[{ required: true }]}>
            <DatePicker style={{ width: "100%" }} />
          </Form.Item>
          <Form.Item name="note" label="意見">
            <Input.TextArea rows={4} />
          </Form.Item>
          <Form.Item label="附檔（對方標註意見的檔案）">
            <Upload
              maxCount={1}
              beforeUpload={(f) => {
                setReplyFile(f);
                return false;
              }}
              onRemove={() => setReplyFile(null)}
              fileList={replyFile ? [{ uid: "1", name: replyFile.name, status: "done" }] : []}
            >
              <Button>選擇檔案</Button>
            </Upload>
          </Form.Item>
        </Form>
      </Modal>
      <Modal
        title={`作廢 ${t.number}`}
        open={cancelOpen}
        onOk={doCancel}
        okButtonProps={{ danger: true, disabled: !cancelReason.trim() }}
        okText="作廢"
        confirmLoading={busy === "cancel"}
        onCancel={() => setCancelOpen(false)}
      >
        <Typography.Paragraph>作廢後仍保留紀錄，但不能再下載檔案包。</Typography.Paragraph>
        <Input.TextArea rows={3} placeholder="作廢原因（必填）" value={cancelReason} onChange={(e) => setCancelReason(e.target.value)} />
      </Modal>
    </Space>
  );
}
