"use client";

import { LockOutlined, UserOutlined } from "@ant-design/icons";
import { App, Button, Card, Form, Input, Typography } from "antd";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, auth } from "@/lib/api";

export default function LoginPage() {
  const router = useRouter();
  const { message } = App.useApp();
  const [loading, setLoading] = useState(false);
  const [cfg, setCfg] = useState<{ ldap_enabled: boolean; domain_hint: string } | null>(null);
  useEffect(() => {
    api<{ ldap_enabled: boolean; domain_hint: string }>("/api/auth/config").then(setCfg).catch(() => {});
  }, []);

  async function onFinish(values: { username: string; password: string }) {
    setLoading(true);
    try {
      const res = await api<{ access_token: string }>("/api/auth/login", {
        method: "POST",
        body: new URLSearchParams(values),
      });
      auth.set(res.access_token);
      router.replace("/documents");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setLoading(false);
    }
  }

  return (
    <div style={{ minHeight: "100vh", display: "grid", placeItems: "center", background: "#f0f2f5" }}>
      <Card style={{ width: 360 }}>
        <Typography.Title level={3} style={{ textAlign: "center", marginTop: 0 }}>
          PDM 工程資料管理系統
        </Typography.Title>
        {cfg?.ldap_enabled && (
          <Typography.Paragraph type="secondary" style={{ textAlign: "center" }} data-testid="ldap-hint">
            請使用公司 Windows 帳號{cfg.domain_hint ? `（${cfg.domain_hint}）` : ""}登入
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
      </Card>
    </div>
  );
}
