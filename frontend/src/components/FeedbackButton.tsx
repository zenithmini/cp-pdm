"use client";

import { DeleteOutlined, MessageOutlined, PaperClipOutlined } from "@ant-design/icons";
import { App, Button, Checkbox, Drawer, Form, Image, Input, Radio, Space, Typography } from "antd";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { apiForm, FEEDBACK_KINDS, type FeedbackDetail } from "@/lib/api";
import { fileFromClipboard, PasteZone, type PendingFile } from "@/lib/feedback";

const SEVERITY_HELP: Record<string, string> = {
  critical: "嚴重：資料錯誤、無法作業或卡住流程（2 個工作天內處理）",
  normal: "一般：可以繞過，但不方便或結果不對（7 天內處理）",
  minor: "建議：改善建議或小瑕疵（不設期限）",
};

/** 截下目前看到的畫面（隱藏回報按鈕與抽屜），縮成最多 1600 寬的 JPEG */
async function captureViewport(): Promise<Blob | null> {
  try {
    const { domToCanvas } = await import("modern-screenshot");
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const scale = Math.min(1, 1600 / vw);
    const canvas = await domToCanvas(document.body, {
      scale,
      backgroundColor: "#ffffff",
      font: false,
      timeout: 8000,
      filter: (el) => !(el instanceof HTMLElement && el.dataset?.feedbackIgnore !== undefined),
    });
    const out = document.createElement("canvas");
    out.width = Math.round(vw * scale);
    out.height = Math.round(vh * scale);
    const ctx = out.getContext("2d");
    if (!ctx) return null;
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, out.width, out.height);
    ctx.drawImage(canvas, window.scrollX * scale, window.scrollY * scale, out.width, out.height, 0, 0, out.width, out.height);
    return await new Promise((resolve) => out.toBlob((b) => resolve(b), "image/jpeg", 0.85));
  } catch {
    return null;
  }
}

function pageTitle() {
  // 頁面標題、第一張卡片標題，最後用側欄選中的選單項目
  const sel = [
    ".ant-layout-content h1, .ant-layout-content h2, .ant-layout-content h3, .ant-layout-content h4",
    ".ant-layout-content .ant-card-head-title",
    ".ant-layout-sider .ant-menu-item-selected",
  ];
  const t = sel.map((q) => document.querySelector(q)?.textContent?.trim()).find(Boolean);
  return (t || document.title || "").slice(0, 200);
}

export default function FeedbackButton() {
  const { message, modal } = App.useApp();
  const [open, setOpen] = useState(false);
  const [capturing, setCapturing] = useState(false);
  const [shot, setShot] = useState<{ blob: Blob; url: string } | null>(null);
  const [useShot, setUseShot] = useState(true);
  const [files, setFiles] = useState<PendingFile[]>([]);
  const [page, setPage] = useState({ url: "", title: "" });
  const [busy, setBusy] = useState(false);
  const [form] = Form.useForm();
  const severity = Form.useWatch("severity", form);
  const shotUrl = useRef<string | null>(null);

  useEffect(
    () => () => {
      if (shotUrl.current) URL.revokeObjectURL(shotUrl.current);
    },
    [],
  );

  const start = async () => {
    setCapturing(true);
    setPage({ url: window.location.pathname + window.location.search, title: pageTitle() });
    const blob = await captureViewport();
    if (shotUrl.current) URL.revokeObjectURL(shotUrl.current);
    if (blob) {
      const url = URL.createObjectURL(blob);
      shotUrl.current = url;
      setShot({ blob, url });
      setUseShot(true);
    } else {
      shotUrl.current = null;
      setShot(null);
    }
    setCapturing(false);
    setOpen(true);
  };

  const close = () => {
    setOpen(false);
    files.forEach((f) => URL.revokeObjectURL(f.url));
    setFiles([]);
    form.resetFields();
  };

  const submit = async () => {
    const v = await form.validateFields();
    const fd = new FormData();
    fd.append("title", v.title);
    fd.append("kind", v.kind);
    fd.append("severity", v.severity);
    fd.append("body", v.body ?? "");
    fd.append("steps", v.steps ?? "");
    fd.append("page_url", page.url);
    fd.append("page_title", page.title);
    fd.append("client_info", `${navigator.userAgent}；視窗 ${window.innerWidth}×${window.innerHeight}`.slice(0, 500));
    if (shot && useShot) fd.append("screenshot", shot.blob, "目前畫面.jpg");
    files.forEach((f) => fd.append("files", f.file, f.file.name));
    setBusy(true);
    try {
      const r = await apiForm<FeedbackDetail>("/api/feedback", fd);
      close();
      modal.success({
        title: `已送出回報 ${r.number}`,
        content: (
          <span>
            管理員會收到通知並安排處理，處理進度與回覆會通知你。可到 <Link href={`/feedback?id=${r.id}`}>我的回報</Link> 查看。
          </span>
        ),
      });
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <Button
        data-feedback-ignore=""
        type="primary"
        shape="round"
        icon={<MessageOutlined />}
        loading={capturing}
        onClick={start}
        style={{ position: "fixed", right: 24, bottom: 24, zIndex: 1000, boxShadow: "0 4px 12px rgba(0,0,0,0.15)" }}
      >
        意見回報
      </Button>
      <Drawer
        title="意見回報"
        width={520}
        open={open}
        onClose={close}
        destroyOnClose
        extra={
          <Button type="primary" loading={busy} onClick={submit}>
            送出
          </Button>
        }
      >
        <PasteZone
          onFiles={(fs) => setFiles((cur) => [...cur, ...fs])}
          onError={(m) => message.warning(m)}
        >
          <Form form={form} layout="vertical" initialValues={{ kind: "issue", severity: "normal" }}>
            <Form.Item name="kind" label="分類">
              <Radio.Group
                optionType="button"
                options={Object.entries(FEEDBACK_KINDS).map(([value, label]) => ({ value, label }))}
              />
            </Form.Item>
            <Form.Item name="severity" label="嚴重度" extra={SEVERITY_HELP[severity ?? "normal"]}>
              <Radio.Group
                optionType="button"
                options={[
                  { value: "critical", label: "嚴重" },
                  { value: "normal", label: "一般" },
                  { value: "minor", label: "建議" },
                ]}
              />
            </Form.Item>
            <Form.Item name="title" label="標題" rules={[{ required: true, whitespace: true, message: "請填寫標題" }]}>
              <Input maxLength={200} placeholder="一句話說明問題或建議" />
            </Form.Item>
            <Form.Item name="body" label="內容">
              <Input.TextArea rows={4} placeholder="看到什麼？預期應該是什麼？" />
            </Form.Item>
            <Form.Item name="steps" label="重現步驟">
              <Input.TextArea rows={3} placeholder={"1. 開啟…\n2. 按下…"} />
            </Form.Item>
          </Form>
          <Typography.Text type="secondary" style={{ display: "block", marginBottom: 8 }}>
            頁面：{page.title || "－"}（{page.url}）
          </Typography.Text>
          {shot ? (
            <Space align="start" style={{ marginBottom: 12 }}>
              <Checkbox checked={useShot} onChange={(e) => setUseShot(e.target.checked)}>
                附上目前畫面
              </Checkbox>
              <Image src={shot.url} width={200} alt="目前畫面" style={{ border: "1px solid #f0f0f0" }} />
            </Space>
          ) : (
            <Typography.Paragraph type="secondary">無法自動截圖，可用 Ctrl+V 貼上或選擇圖片。</Typography.Paragraph>
          )}
          <div
            style={{ border: "1px dashed #d9d9d9", borderRadius: 6, padding: 12, textAlign: "center", color: "#888" }}
          >
            在這個抽屜裡按 Ctrl+V 貼上截圖，或{" "}
            <label style={{ color: "var(--cp-accent)", cursor: "pointer" }}>
              選擇檔案
              <input
                type="file"
                multiple
                accept="image/png,image/jpeg,image/gif,image/webp,application/pdf"
                style={{ display: "none" }}
                data-testid="feedback-files"
                onChange={(e) => {
                  const fs = Array.from(e.target.files ?? []).map(fileFromClipboard);
                  setFiles((cur) => [...cur, ...fs]);
                  e.target.value = "";
                }}
              />
            </label>
            （圖片或 PDF，每個 10 MB 以內）
          </div>
          {files.length > 0 && (
            <Space wrap style={{ marginTop: 12 }}>
              {files.map((f, i) => (
                <Space key={f.url} direction="vertical" size={2} style={{ alignItems: "center" }}>
                  {f.file.type.startsWith("image/") ? (
                    <Image src={f.url} width={96} height={72} style={{ objectFit: "cover" }} alt={f.file.name} />
                  ) : (
                    <span>
                      <PaperClipOutlined /> {f.file.name}
                    </span>
                  )}
                  <Button
                    size="small"
                    type="text"
                    danger
                    icon={<DeleteOutlined />}
                    onClick={() => {
                      URL.revokeObjectURL(f.url);
                      setFiles((cur) => cur.filter((_, j) => j !== i));
                    }}
                  >
                    移除
                  </Button>
                </Space>
              ))}
            </Space>
          )}
        </PasteZone>
      </Drawer>
    </>
  );
}
