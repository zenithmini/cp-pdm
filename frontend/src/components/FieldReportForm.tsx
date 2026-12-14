"use client";

import { CameraOutlined, CheckCircleFilled, CloseOutlined, SendOutlined } from "@ant-design/icons";
import { Alert, Button, Card, Input, Result, Space, Typography } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { auth, FIELD_REPORT_CATEGORIES, type QrLookup } from "@/lib/api";

const MAX_PHOTOS = 5;

/** QR 查詢頁上的現場回報表單（P26）：手機填寫，可拍照附圖，未登入時填姓名與聯絡方式。 */
export default function FieldReportForm({ token, data, onCancel }: { token: string; data: QrLookup; onCancel: () => void }) {
  const [category, setCategory] = useState("dimension");
  const [description, setDescription] = useState("");
  const [name, setName] = useState("");
  const [company, setCompany] = useState("");
  const [contact, setContact] = useState("");
  const [serial, setSerial] = useState("");
  const [photos, setPhotos] = useState<File[]>([]);
  const [previews, setPreviews] = useState<string[]>([]);
  const [me, setMe] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState<{ number: string; track_url: string } | null>(null);

  useEffect(() => {
    if (!data.logged_in || !auth.token) return;
    fetch("/api/auth/me", { headers: { Authorization: `Bearer ${auth.token}` } })
      .then((r) => (r.ok ? r.json() : null))
      .then((u) => u && setMe(u.display_name || u.username))
      .catch(() => undefined);
  }, [data.logged_in]);

  useEffect(() => {
    const urls = photos.map((p) => URL.createObjectURL(p));
    setPreviews(urls);
    return () => urls.forEach((u) => URL.revokeObjectURL(u));
  }, [photos]);

  const addPhotos = (files: FileList | null) => {
    if (!files) return;
    const next = [...photos, ...Array.from(files)];
    if (next.length > MAX_PHOTOS) setError(`照片最多 ${MAX_PHOTOS} 張`);
    setPhotos(next.slice(0, MAX_PHOTOS));
  };

  const submit = async () => {
    setError("");
    if (!description.trim()) return setError("請說明問題");
    if (!data.logged_in && (!name.trim() || !contact.trim())) return setError("請填寫姓名與聯絡方式，設計人員才能和你聯絡");
    const form = new FormData();
    form.append("category", category);
    form.append("description", description);
    form.append("name", name);
    form.append("company", company);
    form.append("contact", contact);
    form.append("machine_serial", serial);
    photos.forEach((p) => form.append("photos", p, p.name || "photo.jpg"));
    const headers: Record<string, string> = {};
    if (auth.token) headers.Authorization = `Bearer ${auth.token}`;
    setSending(true);
    try {
      const res = await fetch(`/api/qr/${encodeURIComponent(token)}/reports`, { method: "POST", body: form, headers });
      const body = await res.json().catch(() => null);
      if (!res.ok) setError(typeof body?.detail === "string" ? body.detail : `送出失敗（${res.status}）`);
      else setDone(body);
    } catch {
      setError("連不到 PDM，請確認網路後再試");
    } finally {
      setSending(false);
    }
  };

  if (done) {
    return (
      <Card data-testid="fr-done">
        <Result
          icon={<CheckCircleFilled style={{ color: "#52c41a" }} />}
          title={`已送出 ${done.number}`}
          subTitle="設計單位已收到通知，處理後會在追蹤頁回覆。請把追蹤頁加入書籤，或截圖記下單號。"
          extra={
            <Link href={done.track_url}>
              <Button type="primary" size="large" block>
                追蹤處理進度
              </Button>
            </Link>
          }
        />
      </Card>
    );
  }

  const old = data.verdict === "superseded";
  return (
    <Card
      size="small"
      title="回報圖面問題"
      extra={<Button type="text" icon={<CloseOutlined />} onClick={onCancel} aria-label="取消" />}
      data-testid="fr-form"
    >
      <Space direction="vertical" size={12} style={{ width: "100%" }}>
        {old && (
          <Alert type="warning" showIcon message={`你回報的是舊版 ${data.scanned.revision}（最新版是 ${data.latest?.revision ?? "—"}），請先確認新版是否已修正。`} />
        )}
        <div>
          <Typography.Text strong>問題類別</Typography.Text>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8, marginTop: 6 }}>
            {FIELD_REPORT_CATEGORIES.map((c) => (
              <Button key={c.value} size="large" type={category === c.value ? "primary" : "default"} onClick={() => setCategory(c.value)}>
                {c.label}
              </Button>
            ))}
          </div>
        </div>
        <div>
          <Typography.Text strong>說明</Typography.Text>
          <Input.TextArea
            rows={4}
            maxLength={2000}
            showCount
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="例如：A-A 剖面孔位與現場螺栓差 5 mm"
            style={{ marginTop: 6 }}
          />
        </div>
        <div>
          <Typography.Text strong>機台序號（選填）</Typography.Text>
          <Input
            size="large"
            value={serial}
            onChange={(e) => setSerial(e.target.value)}
            maxLength={64}
            placeholder="機台銘牌上的序號，例如 M-2027-015"
            style={{ marginTop: 6 }}
            data-testid="fr-serial"
          />
        </div>
        <div>
          <Typography.Text strong>照片（最多 {MAX_PHOTOS} 張）</Typography.Text>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginTop: 6 }}>
            {previews.map((u, i) => (
              <div key={u} style={{ position: "relative" }}>
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img src={u} alt={`照片 ${i + 1}`} style={{ width: 72, height: 72, objectFit: "cover", borderRadius: 4 }} />
                <Button
                  size="small"
                  shape="circle"
                  icon={<CloseOutlined />}
                  style={{ position: "absolute", top: -6, right: -6 }}
                  onClick={() => setPhotos(photos.filter((_, j) => j !== i))}
                  aria-label="移除照片"
                />
              </div>
            ))}
            {photos.length < MAX_PHOTOS && (
              <label
                style={{
                  width: 72,
                  height: 72,
                  border: "1px dashed #bbb",
                  borderRadius: 4,
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  fontSize: 24,
                  color: "#888",
                  cursor: "pointer",
                  background: "#fff",
                }}
              >
                <CameraOutlined />
                <input
                  type="file"
                  accept="image/*"
                  capture="environment"
                  multiple
                  hidden
                  data-testid="fr-photo"
                  onChange={(e) => {
                    addPhotos(e.target.files);
                    e.target.value = "";
                  }}
                />
              </label>
            )}
          </div>
        </div>
        {data.logged_in ? (
          <Typography.Text type="secondary">以 {me ?? "目前登入的帳號"} 身分回報</Typography.Text>
        ) : (
          <Space direction="vertical" style={{ width: "100%" }}>
            <Input size="large" placeholder="姓名（必填）" value={name} onChange={(e) => setName(e.target.value)} maxLength={100} />
            <Input size="large" placeholder="公司（選填）" value={company} onChange={(e) => setCompany(e.target.value)} maxLength={100} />
            <Input
              size="large"
              placeholder="電話或 Email（必填）"
              value={contact}
              onChange={(e) => setContact(e.target.value)}
              maxLength={200}
            />
          </Space>
        )}
        {error && <Alert type="error" showIcon message={error} />}
        <Button type="primary" size="large" block icon={<SendOutlined />} loading={sending} onClick={submit}>
          送出回報
        </Button>
      </Space>
    </Card>
  );
}
