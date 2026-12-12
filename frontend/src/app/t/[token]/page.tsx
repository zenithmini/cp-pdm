"use client";

import { CheckCircleOutlined, DownloadOutlined, FilePdfOutlined, FileZipOutlined, PaperClipOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Descriptions, Input, Result, Space, Spin, Table, Tag, Typography, Upload } from "antd";
import dayjs from "dayjs";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import type { PortalView } from "@/lib/api";

const CODE_COLOR: Record<string, string> = { A: "green", B: "gold", C: "red", D: "default" };

function time(v: string | null | undefined) {
  return v ? dayjs(v).format("YYYY-MM-DD HH:mm") : "—";
}

async function call<T>(url: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(url, { credentials: "omit", ...init });
  } catch {
    throw new Error("連不到伺服器，請確認網路連線");
  }
  const body = await res.json().catch(() => null);
  if (!res.ok) throw Object.assign(new Error(typeof body?.detail === "string" ? body.detail : "操作失敗"), { status: res.status });
  return body as T;
}

/** 廠商入口（P29）：發圖單專屬連結，不需登入就能下載、簽收與回覆。 */
export default function VendorPortalPage() {
  const { token } = useParams<{ token: string }>();
  const { message } = App.useApp();
  const base = `/api/portal/${encodeURIComponent(token)}`;
  const [data, setData] = useState<PortalView | null>(null);
  const [error, setError] = useState<{ status: number; text: string } | null>(null);
  const [ackName, setAckName] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [code, setCode] = useState<string>("");
  const [replyName, setReplyName] = useState("");
  const [note, setNote] = useState("");
  const [file, setFile] = useState<File | null>(null);

  const load = useCallback(() => {
    call<PortalView>(base)
      .then(setData)
      .catch((e) => setError({ status: e.status ?? 0, text: e.message }));
  }, [base]);
  useEffect(load, [load]);

  async function acknowledge() {
    if (!ackName.trim()) return message.warning("請填寫簽收人姓名");
    setBusy("ack");
    try {
      setData(await call<PortalView>(`${base}/acknowledge`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: ackName }) }));
      message.success("已簽收，謝謝");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function reply() {
    if (!code) return message.warning("請選擇回覆代碼");
    if (!replyName.trim()) return message.warning("請填寫回覆人姓名");
    const fd = new FormData();
    fd.append("code", code);
    fd.append("name", replyName);
    fd.append("note", note);
    if (file) fd.append("file", file);
    setBusy("reply");
    try {
      setData(await call<PortalView>(`${base}/reply`, { method: "POST", body: fd }));
      message.success("已送出回覆，謝謝");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  const wrap = (children: React.ReactNode, company = "") => (
    <div style={{ minHeight: "100vh", background: "#f5f5f5" }}>
      <div style={{ maxWidth: 960, margin: "0 auto", padding: 16 }}>
        <Typography.Text type="secondary">{company ? `${company}・` : ""}發圖單廠商入口</Typography.Text>
        <div style={{ marginTop: 8 }}>{children}</div>
      </div>
    </div>
  );

  if (error) {
    const expired = error.status === 410;
    return wrap(
      <div data-testid="portal-error">
        <Result
          status={expired ? "warning" : error.status === 429 ? "info" : "404"}
          title={error.text}
          subTitle={expired ? "請與發圖單位聯絡，重新寄送連結。" : "請確認連結完整；若連結已被收回，請與發圖單位聯絡。"}
        />
      </div>,
    );
  }
  if (!data) return wrap(<Spin />);

  if (data.cancelled) {
    return wrap(
      <div data-testid="portal-cancelled">
        <Result
          status="warning"
          title={`發圖單 ${data.number} 已作廢`}
          subTitle={data.cancel_reason ? `作廢原因：${data.cancel_reason}。請勿使用這張發圖單的文件。` : "請勿使用這張發圖單的文件。"}
        />
      </div>,
      data.company,
    );
  }

  const superseded = data.items.some((i) => i.newer_revision);
  return wrap(
    <Space direction="vertical" size={12} style={{ width: "100%" }}>
      <Card data-testid="portal-header">
        <Space align="center" wrap style={{ justifyContent: "space-between", width: "100%" }}>
          <Typography.Title level={4} style={{ margin: 0 }}>
            發圖單 {data.number}
          </Typography.Title>
          <Space wrap>
            <Tag color="blue">{data.purpose_label}</Tag>
            {data.acknowledged_at && <Tag color="green">已簽收</Tag>}
            {data.reply && <Tag color={CODE_COLOR[data.reply.code]}>已回覆 {data.reply.code}</Tag>}
          </Space>
        </Space>
        <Descriptions column={{ xs: 1, sm: 2 }} size="small" style={{ marginTop: 12 }}>
          <Descriptions.Item label="收件單位">
            {data.recipient_name}
            {data.recipient_contact ? `（${data.recipient_contact}）` : ""}
          </Descriptions.Item>
          <Descriptions.Item label="發圖單位">
            {data.company || "—"}
            {data.issued_by ? `・${data.issued_by}` : ""}
          </Descriptions.Item>
          {data.subject && <Descriptions.Item label="主旨">{data.subject}</Descriptions.Item>}
          {data.project && <Descriptions.Item label="專案">{`${data.project.code} ${data.project.name}`}</Descriptions.Item>}
          <Descriptions.Item label="發出日">{data.issued_on ?? "—"}</Descriptions.Item>
          {data.can_reply && data.reply_due && <Descriptions.Item label="請於此日前回覆">{data.reply_due}</Descriptions.Item>}
          <Descriptions.Item label="連結有效至">{data.expires_on ?? "—"}</Descriptions.Item>
        </Descriptions>
        {data.note && (
          <Typography.Paragraph style={{ whiteSpace: "pre-wrap", marginTop: 8, marginBottom: 0 }}>{data.note}</Typography.Paragraph>
        )}
      </Card>

      {superseded && (
        <Alert type="warning" showIcon message="部分文件已有更新的版本" description="標示「已有新版」的文件，請與發圖單位確認後再使用。" />
      )}

      <Card title={`文件（${data.items.length} 項，共 ${data.items.reduce((n, i) => n + i.copies, 0)} 份）`}>
        <Space wrap style={{ marginBottom: 12 }}>
          <Button type="primary" icon={<FileZipOutlined />} href={`${base}/package.zip`} download data-testid="portal-zip">
            整包下載（zip）
          </Button>
          <Button icon={<FilePdfOutlined />} href={`${base}/cover.pdf`} target="_blank">
            發圖單封面
          </Button>
        </Space>
        <Table
          rowKey="id"
          size="small"
          pagination={false}
          dataSource={data.items}
          columns={[
            { title: "#", dataIndex: "seq", width: 40 },
            {
              title: "文件與檔案",
              key: "n",
              render: (_: unknown, i: PortalView["items"][number]) => (
                <div>
                  <Typography.Text strong>{i.number}</Typography.Text>
                  <Tag style={{ marginLeft: 6 }}>{i.revision} 版</Tag>
                  {i.newer_revision && <Tag color="orange">已有新版 {i.newer_revision}，請洽發圖單位</Tag>}
                  <div>{i.title}</div>
                  {i.note && <Typography.Text type="secondary">{i.note}</Typography.Text>}
                  <Space direction="vertical" size={2} style={{ marginTop: 4, display: "flex" }}>
                    {i.files.map((f) => (
                      <a key={f.n} href={`${base}/items/${i.id}/files/${f.n}`} download={f.name} data-testid="portal-file" style={{ wordBreak: "break-all" }}>
                        <DownloadOutlined /> {f.kind === "pdf" ? "PDF" : "原檔"}：{f.name}
                      </a>
                    ))}
                    {i.file_notes.map((n) => (
                      <Typography.Text key={n} type="secondary">
                        {n}
                      </Typography.Text>
                    ))}
                  </Space>
                </div>
              ),
            },
            { title: "份數", dataIndex: "copies", width: 56, align: "right" as const },
          ]}
        />
      </Card>

      <Card title="簽收" data-testid="portal-ack-card">
        {data.acknowledged_at ? (
          <Space>
            <CheckCircleOutlined style={{ color: "#389e0d" }} />
            <span>
              已由 <b>{data.acknowledged_name}</b> 於 {time(data.acknowledged_at)} 簽收
            </span>
          </Space>
        ) : (
          <Space wrap>
            <Input
              placeholder="簽收人姓名"
              value={ackName}
              maxLength={100}
              onChange={(e) => setAckName(e.target.value)}
              style={{ width: 220 }}
              aria-label="簽收人姓名"
            />
            <Button type="primary" loading={busy === "ack"} onClick={acknowledge}>
              確認收到
            </Button>
          </Space>
        )}
      </Card>

      {(data.can_reply || data.reply) && (
        <Card title="審查回覆" data-testid="portal-reply-card">
          {data.reply ? (
            <Descriptions column={1} size="small">
              <Descriptions.Item label="回覆代碼">
                <Tag color={CODE_COLOR[data.reply.code]}>
                  {data.reply.code} {data.reply.label}
                </Tag>
              </Descriptions.Item>
              <Descriptions.Item label="回覆日">
                {data.reply.on}
                {data.reply.source === "portal" && data.reply.name ? `（${data.reply.name}）` : ""}
              </Descriptions.Item>
              {data.reply.note && (
                <Descriptions.Item label="意見">
                  <span style={{ whiteSpace: "pre-wrap" }}>{data.reply.note}</span>
                </Descriptions.Item>
              )}
              {data.reply.filename && (
                <Descriptions.Item label="附檔">
                  <a href={`${base}/reply-file`}>
                    <PaperClipOutlined /> {data.reply.filename}
                  </a>
                </Descriptions.Item>
              )}
            </Descriptions>
          ) : (
            <Space direction="vertical" size={12} style={{ width: "100%" }}>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))", gap: 8 }}>
                {Object.entries(data.reply_codes).map(([k, label]) => (
                  <Button
                    key={k}
                    type={code === k ? "primary" : "default"}
                    danger={code === k && k === "C"}
                    style={{ height: "auto", padding: "10px 12px", justifyContent: "flex-start", textAlign: "left", whiteSpace: "normal" }}
                    onClick={() => setCode(k)}
                    data-testid={`portal-code-${k}`}
                  >
                    <b>{k}</b>　{label}
                  </Button>
                ))}
              </div>
              <Input.TextArea rows={4} placeholder="審查意見（選填）" value={note} onChange={(e) => setNote(e.target.value)} aria-label="審查意見" />
              <Upload
                maxCount={1}
                beforeUpload={(f) => {
                  if (f.size > 50 * 1024 * 1024) {
                    message.error("附檔最多 50 MB");
                    return Upload.LIST_IGNORE;
                  }
                  setFile(f);
                  return false;
                }}
                onRemove={() => setFile(null)}
                fileList={file ? [{ uid: "1", name: file.name, status: "done" }] : []}
              >
                <Button icon={<PaperClipOutlined />}>附加意見檔（選填，最多 50 MB）</Button>
              </Upload>
              <Space wrap>
                <Input
                  placeholder="回覆人姓名"
                  value={replyName}
                  maxLength={100}
                  onChange={(e) => setReplyName(e.target.value)}
                  style={{ width: 220 }}
                  aria-label="回覆人姓名"
                />
                <Button type="primary" loading={busy === "reply"} onClick={reply} data-testid="portal-reply-submit">
                  送出回覆
                </Button>
              </Space>
              <Typography.Text type="secondary">回覆送出後無法修改；如需更正請與發圖單位聯絡。</Typography.Text>
            </Space>
          )}
        </Card>
      )}

      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        此連結僅供 {data.recipient_name} 使用，請勿轉寄。所有開啟、下載與簽收都會留下紀錄。
      </Typography.Text>
    </Space>,
    data.company,
  );
}
