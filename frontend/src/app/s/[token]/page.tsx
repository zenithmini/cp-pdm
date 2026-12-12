"use client";

import { CloudUploadOutlined, DownloadOutlined, PaperClipOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Descriptions, Input, Result, Space, Spin, Tag, Timeline, Typography, Upload, type UploadFile } from "antd";
import dayjs from "dayjs";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { SUBMITTAL_CODES, type VendorSubmittalView } from "@/lib/api";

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

const HINT: Record<string, { type: "info" | "warning" | "success"; text: string }> = {
  waiting: { type: "info", text: "請上傳送審資料。" },
  reviewing: { type: "info", text: "已收到，審查中。審查結果出來後會在這裡顯示，並以 Email 通知。" },
  revise: { type: "warning", text: "請依審查意見修正後，上傳下一版。" },
  approved: { type: "success", text: "本項目已審查完成。" },
};

/** 廠商送審頁（P30）：免登入上傳送審資料、查看歷次審查結果。 */
export default function VendorSubmittalPage() {
  const { token } = useParams<{ token: string }>();
  const { message } = App.useApp();
  const base = `/api/vendor/s/${encodeURIComponent(token)}`;
  const [data, setData] = useState<VendorSubmittalView | null>(null);
  const [error, setError] = useState<{ status: number; text: string } | null>(null);
  const [files, setFiles] = useState<UploadFile[]>([]);
  const [name, setName] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    call<VendorSubmittalView>(base)
      .then(setData)
      .catch((e) => setError({ status: e.status ?? 0, text: e.message }));
  }, [base]);
  useEffect(load, [load]);

  async function submit() {
    if (!files.length) return message.warning("請選擇要上傳的檔案");
    if (!name.trim()) return message.warning("請填寫送審人姓名");
    const fd = new FormData();
    fd.append("name", name);
    fd.append("note", note);
    for (const f of files) fd.append("files", f.originFileObj as File, f.name);
    setBusy(true);
    try {
      setData(await call<VendorSubmittalView>(`${base}/submit`, { method: "POST", body: fd }));
      setFiles([]);
      setNote("");
      message.success("已送出，謝謝");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const wrap = (children: React.ReactNode, company = "") => (
    <div style={{ minHeight: "100vh", background: "#f5f5f5" }}>
      <div style={{ maxWidth: 860, margin: "0 auto", padding: 16 }}>
        <Typography.Text type="secondary">{company ? `${company}・` : ""}廠商送審</Typography.Text>
        <div style={{ marginTop: 8 }}>{children}</div>
      </div>
    </div>
  );

  if (error) {
    const expired = error.status === 410;
    return wrap(
      <div data-testid="vendor-error">
        <Result
          status={expired ? "warning" : error.status === 429 ? "info" : "404"}
          title={error.text}
          subTitle={expired ? "請與設計單位聯絡，重新寄送連結。" : "請確認連結完整；若連結已被收回，請與設計單位聯絡。"}
        />
      </div>,
    );
  }
  if (!data) return wrap(<Spin />);
  if (data.status === "cancelled") {
    return wrap(
      <div data-testid="vendor-cancelled">
        <Result status="warning" title={`送審項目 ${data.number} 已作廢`} subTitle={data.cancel_reason ? `原因：${data.cancel_reason}` : undefined} />
      </div>,
      data.company,
    );
  }

  const hint = HINT[data.status];
  const maxBytes = data.max_file_mb * 1024 * 1024;
  return wrap(
    <Space direction="vertical" size={12} style={{ width: "100%" }}>
      <Card data-testid="vendor-header">
        <Typography.Title level={4} style={{ margin: 0 }}>
          {data.title}
        </Typography.Title>
        <Descriptions column={{ xs: 1, sm: 2 }} size="small" style={{ marginTop: 12 }}>
          <Descriptions.Item label="送審單號">{data.number}</Descriptions.Item>
          <Descriptions.Item label="送審廠商">
            {data.vendor_name}
            {data.vendor_contact ? `（${data.vendor_contact}）` : ""}
          </Descriptions.Item>
          {data.project && <Descriptions.Item label="專案">{`${data.project.code} ${data.project.name}`}</Descriptions.Item>}
          {data.spec_ref && <Descriptions.Item label="依據">{data.spec_ref}</Descriptions.Item>}
          {data.due_date && data.can_submit && <Descriptions.Item label="請於此日前送審">{data.due_date}</Descriptions.Item>}
          <Descriptions.Item label="連結有效至">{data.expires_on ?? "—"}</Descriptions.Item>
        </Descriptions>
        {data.description && <Typography.Paragraph style={{ whiteSpace: "pre-wrap", marginTop: 8, marginBottom: 0 }}>{data.description}</Typography.Paragraph>}
      </Card>

      {hint && <Alert type={hint.type} showIcon message={hint.text} data-testid="vendor-hint" />}

      {data.can_submit && (
        <Card title={`上傳第 ${data.rounds.length + 1} 次送審`} data-testid="vendor-upload">
          <Space direction="vertical" size={12} style={{ width: "100%" }}>
            <Upload.Dragger
              multiple
              fileList={files}
              beforeUpload={(f) => {
                if (f.size > maxBytes) {
                  message.error(`${f.name} 超過 ${data.max_file_mb} MB`);
                  return Upload.LIST_IGNORE;
                }
                return false;
              }}
              onChange={({ fileList }) => setFiles(fileList.slice(0, data.max_files))}
            >
              <p className="ant-upload-drag-icon">
                <CloudUploadOutlined />
              </p>
              <p>點選或拖曳檔案到這裡</p>
              <p style={{ color: "#888" }}>
                每次最多 {data.max_files} 個檔案，每個 {data.max_file_mb} MB 以內
              </p>
            </Upload.Dragger>
            <Input.TextArea rows={3} placeholder="說明（選填，例如修正了哪些項目）" value={note} onChange={(e) => setNote(e.target.value)} aria-label="送審說明" />
            <Space wrap>
              <Input placeholder="送審人姓名" value={name} maxLength={100} onChange={(e) => setName(e.target.value)} style={{ width: 220 }} aria-label="送審人姓名" />
              <Button type="primary" loading={busy} onClick={submit} data-testid="vendor-submit">
                送出
              </Button>
            </Space>
          </Space>
        </Card>
      )}

      <Card title="歷次送審與審查結果">
        {data.rounds.length === 0 ? (
          <Typography.Text type="secondary">尚未送審</Typography.Text>
        ) : (
          <Timeline
            items={[...data.rounds].reverse().map((r) => ({
              color: r.code === "C" ? "red" : r.code === "B" ? "orange" : r.code ? "green" : "blue",
              children: (
                <div data-testid={`vendor-round-${r.seq}`}>
                  <Space wrap>
                    <Typography.Text strong>第 {r.seq} 次</Typography.Text>
                    <Typography.Text type="secondary">
                      {r.submitter_name}・{time(r.submitted_at)}
                    </Typography.Text>
                    {r.code ? <Tag color={SUBMITTAL_CODES[r.code].color}>{SUBMITTAL_CODES[r.code].label}</Tag> : <Tag color="blue">審查中</Tag>}
                  </Space>
                  <div style={{ marginTop: 4 }}>
                    {r.files.map((f) => (
                      <div key={f.id}>
                        <a href={`${base}/files/${f.id}`} download={f.filename} style={{ wordBreak: "break-all" }}>
                          <DownloadOutlined /> {f.filename}
                        </a>
                      </div>
                    ))}
                  </div>
                  {r.code && (r.comment || r.result_filename) && (
                    <Alert
                      style={{ marginTop: 8 }}
                      type={r.code === "C" ? "error" : r.code === "B" ? "warning" : "success"}
                      message={`審查意見（${dayjs(r.decided_at).format("YYYY-MM-DD")}）`}
                      description={
                        <div>
                          {r.comment && <div style={{ whiteSpace: "pre-wrap" }}>{r.comment}</div>}
                          {r.result_filename && (
                            <a href={`${base}/rounds/${r.id}/result-file`} download={r.result_filename}>
                              <PaperClipOutlined /> {r.result_filename}
                            </a>
                          )}
                        </div>
                      }
                    />
                  )}
                </div>
              ),
            }))}
          />
        )}
      </Card>

      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        此連結僅供 {data.vendor_name} 使用，請勿轉寄。所有開啟、上傳與下載都會留下紀錄。
      </Typography.Text>
    </Space>,
    data.company,
  );
}
