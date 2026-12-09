"use client";

import { CheckCircleFilled, CloseCircleFilled, MailOutlined, ReloadOutlined, WarningFilled } from "@ant-design/icons";
import { Alert, App, Button, Card, List, Space, Spin, Tag, Typography } from "antd";
import dayjs from "dayjs";
import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { useCurrentUser } from "@/lib/session";

type Level = "ok" | "warn" | "error";
interface StatusItem {
  key: string;
  label: string;
  status: Level;
  message: string;
  hint: string;
}
interface SystemStatus {
  status: Level;
  checked_at: string;
  items: StatusItem[];
}

const LEVEL: Record<Level, { icon: React.ReactNode; color: string; text: string }> = {
  ok: { icon: <CheckCircleFilled style={{ color: "#52c41a" }} />, color: "success", text: "正常" },
  warn: { icon: <WarningFilled style={{ color: "#faad14" }} />, color: "warning", text: "注意" },
  error: { icon: <CloseCircleFilled style={{ color: "#ff4d4f" }} />, color: "error", text: "異常" },
};

/** 系統狀態：資料庫、檔案儲存、背景工作、Email、備份、CAD Worker、AI */
export default function SystemPage() {
  const user = useCurrentUser();
  const { message } = App.useApp();
  const [data, setData] = useState<SystemStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [mailing, setMailing] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setData(await api<SystemStatus>("/api/system/status"));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [message]);

  useEffect(() => {
    if (user.role === "admin") load();
  }, [user.role, load]);

  if (user.role !== "admin") return <Alert type="error" message="只有管理員可以查看系統狀態" />;
  if (!data) return <Spin />;

  async function testEmail() {
    setMailing(true);
    try {
      const r = await api<{ sent_to: string }>("/api/system/test-email", { method: "POST" });
      message.success(`已寄出測試信到 ${r.sent_to}`);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setMailing(false);
    }
  }

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Alert
        type={LEVEL[data.status].color as "success" | "warning" | "error"}
        showIcon
        message={data.status === "ok" ? "所有項目正常" : data.status === "warn" ? "有項目需要注意" : "有項目異常，請盡快處理"}
        description={`檢查時間：${dayjs(data.checked_at).format("YYYY-MM-DD HH:mm:ss")}`}
      />
      <Card
        title="系統狀態"
        extra={
          <Space>
            <Button icon={<MailOutlined />} loading={mailing} onClick={testEmail}>
              寄測試信給我
            </Button>
            <Button icon={<ReloadOutlined />} loading={loading} onClick={load}>
              重新檢查
            </Button>
          </Space>
        }
      >
        <List<StatusItem>
          dataSource={data.items}
          renderItem={(it) => (
            <List.Item data-testid={`status-${it.key}`} extra={<Tag color={LEVEL[it.status].color}>{LEVEL[it.status].text}</Tag>}>
              <List.Item.Meta
                avatar={LEVEL[it.status].icon}
                title={it.label}
                description={
                  <>
                    <div>{it.message}</div>
                    {it.hint && it.status !== "ok" && <Typography.Text type="secondary">處理建議：{it.hint}</Typography.Text>}
                  </>
                }
              />
            </List.Item>
          )}
        />
      </Card>
    </Space>
  );
}
