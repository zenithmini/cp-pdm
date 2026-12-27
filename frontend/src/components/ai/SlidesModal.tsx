"use client";

import { ArrowDownOutlined, ArrowUpOutlined, DeleteOutlined, DownloadOutlined, PlusOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Checkbox, Input, Modal, Space, Spin, Typography } from "antd";
import { useEffect, useState } from "react";
import { api, auth } from "@/lib/api";

interface Slide {
  title: string;
  points: string[];
}
interface Draft {
  title: string;
  subtitle: string;
  slides: Slide[];
  dropped: number;
  checks: string[];
  sources: { n: number; label: string; has_page: boolean }[];
  pictures: { key: string; label: string; url: string }[];
  limits: { slides: number; points: number; chars: number; pictures: number };
}

async function download(path: string, json: unknown, name: string) {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (auth.token) headers.Authorization = `Bearer ${auth.token}`;
  const res = await fetch(path, { method: "POST", headers, body: JSON.stringify(json) });
  if (!res.ok) throw new Error((await res.json().catch(() => null))?.detail ?? `匯出失敗（${res.status}）`);
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

/** 勾選的回答 → 大綱 → 公司樣式 PowerPoint。 */
export default function SlidesModal({ conversationId, turnIds, open, onClose }: { conversationId: number; turnIds: number[]; open: boolean; onClose: () => void }) {
  const { message } = App.useApp();
  const [d, setD] = useState<Draft | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sources, setSources] = useState<number[]>([]);
  const [pictures, setPictures] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const key = turnIds.join(",");

  useEffect(() => {
    if (!open) return;
    setD(null);
    setError(null);
    api<Draft>(`/api/ai/chat/${conversationId}/slides/outline`, { method: "POST", json: { turn_ids: key.split(",").map(Number) } })
      .then((x) => {
        setD(x);
        setPictures(x.pictures.map((p) => p.key).slice(0, x.limits.pictures));
        setSources(x.sources.filter((s) => s.has_page).slice(0, Math.max(0, Math.min(3, x.limits.pictures - x.pictures.length))).map((s) => s.n));
      })
      .catch((e) => setError((e as Error).message));
  }, [open, conversationId, key]);

  const setSlide = (i: number, s: Slide) => d && setD({ ...d, slides: d.slides.map((x, j) => (j === i ? s : x)) });
  const move = (i: number, by: number) => {
    if (!d) return;
    const xs = [...d.slides];
    [xs[i], xs[i + by]] = [xs[i + by], xs[i]];
    setD({ ...d, slides: xs });
  };
  const shots = sources.length + pictures.length;
  const over = !!d && (d.slides.some((s) => !s.title.trim() || !s.points.some((p) => p.trim()) || s.points.some((p) => p.length > d.limits.chars)) || !d.title.trim() || !d.slides.length || shots > d.limits.pictures);

  async function save() {
    if (!d) return;
    setBusy(true);
    try {
      await download(`/api/ai/chat/${conversationId}/slides`, { turn_ids: turnIds, title: d.title, subtitle: d.subtitle, slides: d.slides, sources, pictures }, `${d.title}_草稿.pptx`);
      message.success("已產生簡報，可以在 PowerPoint 繼續編輯");
      onClose();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open={open}
      onCancel={onClose}
      title="做成簡報"
      width="min(820px, 96vw)"
      style={{ top: 24 }}
      okText="下載 PowerPoint"
      cancelText="取消"
      okButtonProps={{ icon: <DownloadOutlined />, disabled: over, "data-testid": "slides-save" } as never}
      confirmLoading={busy}
      onOk={save}
    >
      {error && <Alert type="error" showIcon message={error} />}
      {!d && !error && <Spin />}
      {d && (
        <Space direction="vertical" size={12} style={{ width: "100%" }}>
          <Typography.Text type="secondary">先改好大綱再下載。每頁頁尾會標「草稿待確認」，備註附上出處與原回答。</Typography.Text>
          {d.dropped > 0 && <Alert type="warning" showIcon message={`內容超過 ${d.limits.slides} 頁，後面 ${d.dropped} 頁沒有放進來；可以減少勾選的回答`} />}
          {d.checks.length > 0 && <Alert type="warning" showIcon message={`請先核對：${d.checks.join("、")} 在參考資料裡找不到，簡報會用紅字標示`} />}
          <Input value={d.title} maxLength={40} onChange={(e) => setD({ ...d, title: e.target.value })} addonBefore="名稱" data-testid="slides-title" />
          <Input value={d.subtitle} maxLength={72} onChange={(e) => setD({ ...d, subtitle: e.target.value })} addonBefore="副標題" />
          <div style={{ maxHeight: "46vh", overflowY: "auto" }}>
            <Space direction="vertical" style={{ width: "100%" }}>
              {d.slides.map((s, i) => (
                <Card key={i} size="small" data-testid="slides-page">
                  <Space.Compact style={{ width: "100%", marginBottom: 8 }}>
                    <Input value={s.title} maxLength={40} addonBefore={`第 ${i + 1} 頁`} status={s.title.trim() ? undefined : "error"} onChange={(e) => setSlide(i, { ...s, title: e.target.value })} />
                    <Button icon={<ArrowUpOutlined />} disabled={i === 0} onClick={() => move(i, -1)} aria-label="往前移" />
                    <Button icon={<ArrowDownOutlined />} disabled={i === d.slides.length - 1} onClick={() => move(i, 1)} aria-label="往後移" />
                    <Button icon={<DeleteOutlined />} onClick={() => setD({ ...d, slides: d.slides.filter((_, j) => j !== i) })} aria-label="刪除這一頁" />
                  </Space.Compact>
                  {s.points.map((p, j) => (
                    <Input.TextArea
                      key={j}
                      autoSize
                      value={p}
                      status={p.length > d.limits.chars ? "error" : undefined}
                      style={{ marginBottom: 4 }}
                      aria-label={`重點 ${j + 1}`}
                      onChange={(e) => setSlide(i, { ...s, points: s.points.map((x, k) => (k === j ? e.target.value.replace(/\n/g, "") : x)) })}
                    />
                  ))}
                  {s.points.some((p) => p.length > d.limits.chars) && <Typography.Text type="danger" style={{ display: "block" }}>每個重點最多 {d.limits.chars} 個字</Typography.Text>}
                  {s.points.length < d.limits.points && (
                    <Button type="link" size="small" icon={<PlusOutlined />} onClick={() => setSlide(i, { ...s, points: [...s.points, ""] })}>加一個重點</Button>
                  )}
                </Card>
              ))}
              {d.slides.length < d.limits.slides && (
                <Button block type="dashed" icon={<PlusOutlined />} onClick={() => setD({ ...d, slides: [...d.slides, { title: "新的一頁", points: [""] }] })}>加一頁</Button>
              )}
            </Space>
          </div>
          {(d.sources.some((s) => s.has_page) || d.pictures.length > 0) && (
            <div>
              <Typography.Text strong>附上截圖（{shots}／{d.limits.pictures}）</Typography.Text>
              <Checkbox.Group style={{ display: "flex", flexDirection: "column", gap: 4 }} value={pictures} onChange={(v) => setPictures(v as string[])} options={d.pictures.map((p) => ({ value: p.key, label: p.label }))} />
              <Checkbox.Group style={{ display: "flex", flexDirection: "column", gap: 4, marginTop: 4 }} value={sources} onChange={(v) => setSources(v as number[])} options={d.sources.filter((s) => s.has_page).map((s) => ({ value: s.n, label: `[${s.n}] ${s.label}` }))} />
              {shots > d.limits.pictures && <Typography.Text type="danger">最多 {d.limits.pictures} 張</Typography.Text>}
            </div>
          )}
        </Space>
      )}
    </Modal>
  );
}
