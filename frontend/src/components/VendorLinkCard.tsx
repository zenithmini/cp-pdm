"use client";

import { CopyOutlined, LinkOutlined, MailOutlined, ReloadOutlined, StopOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Descriptions, Input, Popconfirm, Space, Table, Tag, Typography } from "antd";
import dayjs from "dayjs";
import { useState } from "react";
import { ACTIONS, api, type PortalActivity, type VendorLinkInfo } from "@/lib/api";

function time(v: string | null | undefined) {
  return v ? dayjs(v).format("YYYY-MM-DD HH:mm") : "—";
}

const STATE: Record<string, { label: string; color: string }> = {
  active: { label: "有效", color: "green" },
  expired: { label: "已過期", color: "orange" },
  none: { label: "沒有連結", color: "default" },
};

function describe(a: PortalActivity): string {
  const d = a.detail as Record<string, unknown>;
  if (Array.isArray(d.files)) return `第 ${d.seq} 次：${(d.files as string[]).join("、")}（${d.name ?? ""}）`;
  if (d.file) return String(d.file);
  if (d.to) return `寄給 ${d.to}`;
  if (d.expires) return `${d.kind === "extend" ? "延長至" : "有效至"} ${d.expires}`;
  if (d.regenerated) return "產生新連結，舊連結失效";
  return "";
}

/** 廠商專屬連結卡片（P30 送審用；做法同 P29 發圖單的 PortalCard）。 */
export default function VendorLinkCard<T>({
  link,
  endpoint,
  activity,
  editable,
  active,
  onChange,
}: {
  link: VendorLinkInfo;
  endpoint: string;
  activity: PortalActivity[];
  editable: boolean;
  active: boolean;
  onChange: (x: T) => void;
}) {
  const { message } = App.useApp();
  const [busy, setBusy] = useState<string | null>(null);

  async function act(action: string, ok: string) {
    setBusy(action);
    try {
      onChange(await api<T>(endpoint, { method: "POST", json: { action } }));
      message.success(ok);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(link.url);
      message.success("已複製連結");
    } catch {
      message.info("請手動選取連結複製");
    }
  }

  const st = STATE[link.state];
  return (
    <Card
      data-testid="vendor-link-card"
      title={
        <Space>
          <LinkOutlined />
          廠商連結
          <Tag color={st.color}>{st.label}</Tag>
        </Space>
      }
      extra={
        editable &&
        active && (
          <Space wrap>
            {link.state === "none" ? (
              <Button size="small" loading={busy === "create"} onClick={() => act("create", "已產生連結")}>
                產生連結
              </Button>
            ) : (
              <>
                <Button
                  size="small"
                  icon={<MailOutlined />}
                  loading={busy === "send"}
                  disabled={!link.can_email}
                  title={!link.smtp ? "系統沒有設定寄信（SMTP）" : !link.recipient_email ? "收件單位沒有 Email" : undefined}
                  onClick={() => act("send", `已寄給 ${link.recipient_email}`)}
                >
                  寄送連結
                </Button>
                <Button size="small" loading={busy === "extend"} onClick={() => act("extend", "已延長有效期")}>
                  延長
                </Button>
                <Popconfirm title="產生新連結後，舊連結立即失效。確定？" onConfirm={() => act("regenerate", "已產生新連結")}>
                  <Button size="small" icon={<ReloadOutlined />} loading={busy === "regenerate"}>
                    產生新連結
                  </Button>
                </Popconfirm>
                <Popconfirm title="收回後廠商就打不開這個連結。確定？" onConfirm={() => act("revoke", "已收回連結")}>
                  <Button size="small" danger icon={<StopOutlined />} loading={busy === "revoke"}>
                    收回
                  </Button>
                </Popconfirm>
              </>
            )}
          </Space>
        )
      }
    >
      {link.state !== "none" && (
        <Space.Compact style={{ width: "100%", maxWidth: 640, marginBottom: 12 }}>
          <Input readOnly value={link.url} data-testid="vendor-link-url" onFocus={(e) => e.target.select()} />
          <Button icon={<CopyOutlined />} onClick={copy}>
            複製
          </Button>
        </Space.Compact>
      )}
      {link.state === "expired" && <Alert type="warning" showIcon style={{ marginBottom: 12 }} message="連結已過期，廠商打不開。按「延長」重新啟用。" />}
      {link.url.includes("localhost") && link.state === "active" && (
        <Alert type="info" showIcon style={{ marginBottom: 12 }} message="連結是 localhost，公司外的廠商打不開；請設定 PDM_PORTAL_BASE_URL（或 PDM_APP_BASE_URL）為對外網址。" />
      )}
      <Descriptions size="small" column={{ xs: 1, md: 3 }}>
        <Descriptions.Item label="有效至">{link.expires_at ? dayjs(link.expires_at).format("YYYY-MM-DD") : "—"}</Descriptions.Item>
        <Descriptions.Item label="寄出">{link.sent_at ? `${time(link.sent_at)}（${link.recipient_email}）` : "—"}</Descriptions.Item>
        <Descriptions.Item label="首次開啟">{link.opened_at ? time(link.opened_at) : <Typography.Text type="secondary">尚未開啟</Typography.Text>}</Descriptions.Item>
      </Descriptions>
      <Typography.Text strong style={{ display: "block", margin: "12px 0 8px" }}>
        連結操作紀錄
      </Typography.Text>
      <Table<PortalActivity>
        size="small"
        rowKey={(r) => `${r.at}-${r.action}-${describe(r)}`}
        dataSource={activity}
        pagination={{ pageSize: 8, hideOnSinglePage: true }}
        locale={{ emptyText: "沒有紀錄" }}
        columns={[
          { title: "時間", dataIndex: "at", width: 150, render: (v: string) => time(v) },
          { title: "動作", dataIndex: "action", width: 160, render: (v: string) => ACTIONS[v] ?? v },
          { title: "內容", key: "d", render: (_: unknown, r) => describe(r) },
          { title: "操作者", key: "who", width: 160, render: (_: unknown, r) => r.user ?? `廠商（${String((r.detail as { ip?: string }).ip ?? "")}）` },
        ]}
      />
    </Card>
  );
}
