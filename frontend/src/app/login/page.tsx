"use client";

import { LockOutlined, UserOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Form, Input, Modal, Space, Typography } from "antd";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import BrandLogo from "@/components/BrandLogo";
import { api, auth } from "@/lib/api";

/** 登入後要回去的站內頁面（例如圖面 QR 碼查詢頁）；只接受 / 開頭、不是 // 開頭的路徑，避免被導到外站。 */
function safeNext(): string | null {
  if (typeof window === "undefined") return null;
  const next = new URLSearchParams(window.location.search).get("next");
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.startsWith("/\\")) return null;
  return next;
}

export default function LoginPage() {
  const router = useRouter();
  const { message } = App.useApp();
  const [loading, setLoading] = useState(false);
  const [cfg, setCfg] = useState<{
    ldap_enabled: boolean;
    domain_hint: string;
    allow_signup: boolean;
    trial: boolean;
  } | null>(null);
  const [dialog, setDialog] = useState<"signup" | "forgot" | null>(null);
  const [done, setDone] = useState("");
  const [busy, setBusy] = useState(false);
  const [dForm] = Form.useForm();
  useEffect(() => {
    api<{ ldap_enabled: boolean; domain_hint: string; allow_signup: boolean; trial: boolean }>("/api/auth/config")
      .then(setCfg)
      .catch(() => {});
  }, []);

  function open(kind: "signup" | "forgot") {
    dForm.resetFields();
    setDone("");
    setDialog(kind);
  }

  async function submitDialog() {
    if (done) return setDialog(null);
    const v = await dForm.validateFields().catch(() => null);
    if (!v) return;
    setBusy(true);
    try {
      const json =
        dialog === "signup"
          ? {
              username: v.username,
              display_name: v.display_name,
              department: v.department ?? "",
              email: v.email ?? "",
              password: v.password,
            }
          : { username: v.username, note: v.note ?? "" };
      const r = await api<{ message: string }>(`/api/auth/${dialog}`, {
        method: "POST",
        json,
      });
      setDone(r.message);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function onFinish(values: { username: string; password: string }) {
    setLoading(true);
    try {
      const res = await api<{ access_token: string }>("/api/auth/login", {
        method: "POST",
        body: new URLSearchParams(values),
      });
      auth.set(res.access_token);
      router.replace(safeNext() ?? "/home");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setLoading(false);
    }
  }

  return (
    <div
      style={{
        minHeight: "100vh",
        display: "grid",
        placeItems: "center",
        padding: 16,
        background: "radial-gradient(circle at 50% 30%, #2c3035 0%, var(--cp-ink) 60%)",
      }}
    >
      <div style={{ width: "100%", maxWidth: 380, display: "grid", justifyItems: "center", gap: 28 }}>
        <BrandLogo height={72} />
      <Card style={{ width: "100%", borderTop: "4px solid var(--cp-orange)" }}>
        <Typography.Title level={3} style={{ textAlign: "center", marginTop: 0 }}>
          PDM 工程資料管理系統
        </Typography.Title>
        {cfg?.trial && (
          <Alert
            type="info"
            showIcon
            style={{ marginBottom: 16 }}
            message="試用系統：資料會清除，請勿輸入正式資料"
            data-testid="trial-login"
          />
        )}
        {cfg?.ldap_enabled && (
          <Typography.Paragraph type="secondary" style={{ textAlign: "center" }} data-testid="ldap-hint">
            請使用公司 Windows 帳號
            {cfg.domain_hint ? `（${cfg.domain_hint}）` : ""}登入
          </Typography.Paragraph>
        )}
        <Form layout="vertical" onFinish={onFinish} requiredMark={false}>
          <Form.Item name="username" label="帳號" rules={[{ required: true, message: "請輸入帳號" }]}>
            <Input
              prefix={<UserOutlined />}
              autoFocus
              placeholder={cfg?.ldap_enabled ? `例：${cfg.domain_hint ? `${cfg.domain_hint}\\` : ""}wang.xm` : undefined}
            />
          </Form.Item>
          <Form.Item name="password" label="密碼" rules={[{ required: true, message: "請輸入密碼" }]}>
            <Input.Password prefix={<LockOutlined />} />
          </Form.Item>
          <Button type="primary" htmlType="submit" block loading={loading}>
            登入
          </Button>
        </Form>
        <Space
          style={{
            marginTop: 12,
            width: "100%",
            justifyContent: "space-between",
          }}
        >
          {cfg?.allow_signup ? (
            <Button type="link" size="small" style={{ padding: 0 }} onClick={() => open("signup")}>
              申請帳號
            </Button>
          ) : (
            <span />
          )}
          {cfg?.ldap_enabled ? (
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              忘記密碼請洽 IT 重設 Windows 密碼
            </Typography.Text>
          ) : (
            <Button type="link" size="small" style={{ padding: 0 }} onClick={() => open("forgot")}>
              忘記密碼
            </Button>
          )}
        </Space>
      </Card>
      </div>
      <Modal
        title={dialog === "signup" ? "申請帳號" : "忘記密碼"}
        open={!!dialog}
        onCancel={() => setDialog(null)}
        onOk={submitDialog}
        okText={done ? "關閉" : "送出"}
        cancelButtonProps={{ style: done ? { display: "none" } : undefined }}
        confirmLoading={busy}
        destroyOnHidden
      >
        {done ? (
          <Alert type="success" showIcon message={done} />
        ) : (
          <Form form={dForm} name={dialog ?? "dialog"} layout="vertical">
            {dialog === "signup" ? (
              <>
                <Typography.Paragraph type="secondary">送出後由管理員核准，核准後用這裡設定的密碼登入。</Typography.Paragraph>
                <Form.Item
                  name="username"
                  label="帳號"
                  extra="英數字，登入時使用，例：wang.xm"
                  rules={[
                    {
                      required: true,
                      pattern: /^[A-Za-z0-9_.-]{2,64}$/,
                      message: "英數字（可用 . _ -），至少 2 個字",
                    },
                  ]}
                >
                  <Input aria-label="申請帳號名稱" />
                </Form.Item>
                <Form.Item name="display_name" label="姓名" rules={[{ required: true, message: "請輸入姓名" }]}>
                  <Input />
                </Form.Item>
                <Form.Item name="department" label="單位" rules={[{ required: true, message: "請輸入單位，方便管理員確認" }]}>
                  <Input placeholder="例：機構課" />
                </Form.Item>
                <Form.Item
                  name="email"
                  label="Email（選填）"
                  extra="沒有個人信箱可留空或填單位信箱"
                  rules={[{ type: "email", message: "Email 格式不正確" }]}
                >
                  <Input />
                </Form.Item>
                <Form.Item name="password" label="密碼" rules={[{ required: true, min: 8, message: "至少 8 個字元" }]}>
                  <Input.Password autoComplete="new-password" aria-label="申請密碼" />
                </Form.Item>
                <Form.Item
                  name="confirm"
                  label="再輸入一次密碼"
                  dependencies={["password"]}
                  rules={[
                    { required: true, message: "請再輸入一次" },
                    ({ getFieldValue }) => ({
                      validator: async (_, v) => {
                        if (v && v !== getFieldValue("password")) throw new Error("兩次輸入的密碼不一樣");
                      },
                    }),
                  ]}
                >
                  <Input.Password autoComplete="new-password" aria-label="再輸入一次申請密碼" />
                </Form.Item>
              </>
            ) : (
              <>
                <Typography.Paragraph type="secondary">
                  送出後會通知管理員。管理員確認是你本人後，會當面或口頭告訴你一組臨時密碼；用臨時密碼登入後要馬上設定新密碼。
                </Typography.Paragraph>
                <Form.Item name="username" label="帳號" rules={[{ required: true, message: "請輸入帳號" }]}>
                  <Input aria-label="忘記密碼的帳號" />
                </Form.Item>
                <Form.Item name="note" label="說明（選填）">
                  <Input placeholder="例：分機 123，方便管理員聯絡你" />
                </Form.Item>
              </>
            )}
          </Form>
        )}
      </Modal>
    </div>
  );
}
