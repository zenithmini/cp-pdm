"use client";

import { PaperClipOutlined, UploadOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Descriptions, Form, Image, Input, Result, Space, Spin, Tag, Typography, Upload } from "antd";
import dayjs from "dayjs";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import type { QiPublic } from "@/lib/api";

/** 廠商 8D 回覆（P78）：免登入，查看問題描述並填寫原因、對策、上傳附件。 */
export default function QualityVendorPage() {
  const { token } = useParams<{ token: string }>();
  const { message } = App.useApp();
  const base = `/api/public/qi/${encodeURIComponent(token)}`;
  const [data, setData] = useState<QiPublic | null>(null);
  const [error, setError] = useState<{ status: number; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [form] = Form.useForm();

  async function request(path: string, init?: RequestInit) {
    const res = await fetch(path, { credentials: "omit", ...init });
    const body = await res.json().catch(() => null);
    if (!res.ok) throw Object.assign(new Error(typeof body?.detail === "string" ? body.detail : "連結無效"), { status: res.status });
    return body as QiPublic;
  }

  useEffect(() => {
    request(base)
      .then((d) => {
        setData(d);
        form.setFieldsValue(d.reply);
      })
      .catch((e) => setError({ status: e.status ?? 0, text: e.message === "Failed to fetch" ? "連不到伺服器，請確認網路連線" : e.message }));
  }, [base, form]); // eslint-disable-line react-hooks/exhaustive-deps

  async function submit(v: Record<string, string>) {
    setBusy(true);
    try {
      setData(await request(base, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(v) }));
      message.success("已送出，謝謝您的回覆");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const wrap = (node: React.ReactNode, company?: string) => (
    <div style={{ minHeight: "100vh", background: "#f5f5f5", padding: "24px 12px" }}>
      <div style={{ maxWidth: 860, margin: "0 auto" }}>
        <Typography.Title level={5} type="secondary" style={{ marginTop: 0 }}>
          {company || "品質異常改善回覆"}
        </Typography.Title>
        {node}
      </div>
    </div>
  );

  if (error) {
    const expired = error.status === 410;
    return wrap(
      <div data-testid="qi-public-error">
        <Result
          status={expired ? "warning" : error.status === 429 ? "info" : "404"}
          title={error.text}
          subTitle={expired ? "請與本公司品保聯絡，重新提供連結。" : "請確認連結完整；若連結已停用，請與本公司品保聯絡。"}
        />
      </div>,
    );
  }
  if (!data) return wrap(<Spin />);

  const images = data.files.filter((f) => f.image);
  const others = data.files.filter((f) => !f.image);
  return wrap(
    <Space direction="vertical" size={12} style={{ width: "100%" }} data-testid="qi-public">
      <Card>
        <Typography.Title level={4} style={{ marginTop: 0 }}>
          {data.number}　{data.title}
        </Typography.Title>
        <Descriptions column={{ xs: 1, sm: 2 }} size="small">
          <Descriptions.Item label="廠商">{data.vendor}</Descriptions.Item>
          <Descriptions.Item label="嚴重度／類別">{`${data.severity_label}／${data.category_label}`}</Descriptions.Item>
          {data.document && <Descriptions.Item label="圖面">{data.document}</Descriptions.Item>}
          {data.part && <Descriptions.Item label="料號">{data.part}</Descriptions.Item>}
          <Descriptions.Item label="批號">{data.lot_no || "—"}</Descriptions.Item>
          <Descriptions.Item label="影響數量">{data.qty_affected ?? "—"}</Descriptions.Item>
          <Descriptions.Item label="請於此日前回覆">{data.expires_on ?? "—"}</Descriptions.Item>
        </Descriptions>
        <Typography.Title level={5}>問題描述</Typography.Title>
        <Typography.Paragraph style={{ whiteSpace: "pre-wrap" }}>{data.description}</Typography.Paragraph>
        {data.containment && (
          <>
            <Typography.Title level={5}>本公司圍堵措施</Typography.Title>
            <Typography.Paragraph style={{ whiteSpace: "pre-wrap" }}>{data.containment}</Typography.Paragraph>
          </>
        )}
        {images.length > 0 && (
          <Image.PreviewGroup>
            <Space wrap>
              {images.map((f) => (
                <div key={f.id} style={{ textAlign: "center" }}>
                  <Image src={`${base}/files/${f.id}`} width={160} height={120} style={{ objectFit: "cover" }} alt={f.name} />
                  {f.from_vendor && (
                    <div>
                      <Tag color="purple">貴公司上傳</Tag>
                    </div>
                  )}
                </div>
              ))}
            </Space>
          </Image.PreviewGroup>
        )}
        {others.map((f) => (
          <div key={f.id}>
            <a href={`${base}/files/${f.id}`} target="_blank" rel="noreferrer">
              <PaperClipOutlined /> {f.name}
            </a>
            {f.from_vendor && <Tag color="purple" style={{ marginLeft: 6 }}>貴公司上傳</Tag>}
          </div>
        ))}
      </Card>

      <Card title="8D 改善回覆">
        {data.reject_reason && <Alert type="warning" showIcon style={{ marginBottom: 12 }} message="請補充後重新送出" description={data.reject_reason} />}
        {!data.can_reply && (
          <Alert
            type="success"
            showIcon
            style={{ marginBottom: 12 }}
            data-testid="qi-public-done"
            message={data.status === "accepted" ? "本公司已接受您的回覆，謝謝。" : `已於 ${data.replied_at ? dayjs(data.replied_at).format("YYYY-MM-DD HH:mm") : ""} 送出，本公司審查中。`}
          />
        )}
        <Form form={form} layout="vertical" disabled={!data.can_reply} onFinish={submit}>
          <Form.Item name="root_cause" label="D4 原因分析（為什麼會發生）" rules={[{ required: true, message: "請填寫原因分析" }]}>
            <Input.TextArea rows={4} data-testid="qi-public-cause" />
          </Form.Item>
          <Form.Item name="escape_point" label="流出原因（為什麼沒有在出貨前攔下來）">
            <Input.TextArea rows={2} />
          </Form.Item>
          <Form.Item name="corrective" label="D5 改善對策" rules={[{ required: true, message: "請填寫改善對策" }]}>
            <Input.TextArea rows={4} data-testid="qi-public-corrective" />
          </Form.Item>
          <Form.Item name="implemented_note" label="D6 實施日期與效果確認">
            <Input.TextArea rows={2} />
          </Form.Item>
          <Form.Item name="preventive" label="D7 預防再發（標準化、檢查表、其他產品水平展開）">
            <Input.TextArea rows={2} />
          </Form.Item>
          <Form.Item name="contact" label="填寫人姓名／職稱" rules={[{ required: true, message: "請填寫姓名" }]}>
            <Input style={{ maxWidth: 300 }} data-testid="qi-public-contact" />
          </Form.Item>
          {data.can_reply && (
            <Space wrap>
              <Upload
                showUploadList={false}
                customRequest={async ({ file, onSuccess, onError }) => {
                  const fd = new FormData();
                  fd.append("file", file as Blob);
                  try {
                    setData(await request(`${base}/files`, { method: "POST", body: fd }));
                    onSuccess?.({});
                    message.success("已上傳");
                  } catch (e) {
                    message.error((e as Error).message);
                    onError?.(e as Error);
                  }
                }}
              >
                <Button icon={<UploadOutlined />} data-testid="qi-public-upload">
                  上傳附件（照片、報告）
                </Button>
              </Upload>
              <Button type="primary" htmlType="submit" loading={busy} data-testid="qi-public-submit">
                送出回覆
              </Button>
            </Space>
          )}
        </Form>
      </Card>
      <Typography.Text type="secondary">此連結僅供本次品質異常回覆使用，請勿轉傳。</Typography.Text>
    </Space>,
    data.company,
  );
}
