"use client";

import { CopyOutlined, LinkOutlined, MailOutlined, ReloadOutlined, StopOutlined } from "@ant-design/icons";
import { App, Alert, Button, Card, Descriptions, Input, Popconfirm, Space, Table, Tag, Typography } from "antd";
import dayjs from "dayjs";
import { useCallback, useEffect, useState } from "react";
import { ACTIONS, api, type PortalActivity, type Transmittal } from "@/lib/api";

function time(v: string | null | undefined) {
  return v ? dayjs(v).format("YYYY-MM-DD HH:mm") : "—";
}

const STATE: Record<string, { label: string; color: string }> = {
  active: { label: "有效", color: "green" },
  expired: { label: "已過期", color: "orange" },
  none: { label: "沒有連結", color: "default" },
};

function describe(a: PortalActivity): string {
  const d = a.detail as Record<string, string | boolean | undefined>;
  if (a.action === "portal_download") return String(d.file ?? "");
  if (a.action === "portal_ack") return `簽收人：${d.name ?? ""}`;
  if (a.action === "portal_reply") return `${d.name ?? ""} 回覆 ${d.code ?? ""}`;
  if (a.action === "portal_send") return `寄給 ${d.to ?? ""}`;
  if (a.action === "portal_link") return d.kind === "extend" ? `延長至 ${d.expires ?? ""}` : `有效至 ${d.expires ?? ""}`;
  if (a.action === "portal_revoke") return d.regenerated ? "產生新連結，舊連結失效" : "";
  return "";
}

/** 發圖單的廠商入口（P29）：專屬連結、寄送、開啟／簽收／回覆狀態與操作紀錄。 */
export default function PortalCard({ t, editable, onChange }: { t: Transmittal; editable: boolean; onChange: (t: Transmittal) => void }) {
  const { message } = App.useApp();
  const p = t.portal;
  const [busy, setBusy] = useState<string | null>(null);
  const [logs, setLogs] = useState<PortalActivity[] | null>(null);
  const active = t.status === "issued" || t.status === "replied";

  const loadLogs = useCallback(() => {
    api<PortalActivity[]>(`/api/transmittals/${t.id}/portal/activity`)
      .then(setLogs)
      .catch(() => setLogs([]));
  }, [t.id]);
  useEffect(loadLogs, [loadLogs, t]);

  async function act(action: string, ok: string) {
    setBusy(action);
    try {
      onChange(await api<Transmittal>(`/api/transmittals/${t.id}/portal`, { method: "POST", json: { action } }));
      message.success(ok);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(p.url);
      message.success("已複製連結");
    } catch {
      message.info("請手動選取連結複製");
    }
  }

  if (!p.enabled && p.state === "none") return null;
  const st = STATE[p.state];
  return (
    <Card
      data-testid="portal-card"
      title={
        <Space>
          <LinkOutlined />
          廠商入口
          <Tag color={st.color}>{st.label}</Tag>
        </Space>
      }
      extra={
        editable &&
        active && (
          <Space wrap>
            {p.state === "none" ? (
              <Button size="small" loading={busy === "create"} onClick={() => act("create", "已產生連結")}>
                產生連結
              </Button>
            ) : (
              <>
                <Button
                  size="small"
                  icon={<MailOutlined />}
                  loading={busy === "send"}
                  disabled={!p.can_email}
                  title={!p.smtp ? "系統沒有設定寄信（SMTP）" : !p.recipient_email ? "收件單位沒有 Email" : undefined}
                  onClick={() => act("send", `已寄給 ${p.recipient_email}`)}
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
      {p.state !== "none" && (
        <Space.Compact style={{ width: "100%", maxWidth: 640, marginBottom: 12 }}>
          <Input readOnly value={p.url} data-testid="portal-url" onFocus={(e) => e.target.select()} />
          <Button icon={<CopyOutlined />} onClick={copy}>
            複製
          </Button>
        </Space.Compact>
      )}
      {p.state === "expired" && (
        <Alert type="warning" showIcon style={{ marginBottom: 12 }} message="連結已過期，廠商打不開。按「延長」或「寄送連結」重新啟用。" />
      )}
      {p.url.includes("localhost") && p.state === "active" && (
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message="連結是 localhost，公司外的廠商打不開；請設定 PDM_PORTAL_BASE_URL（或 PDM_APP_BASE_URL）為對外網址。"
        />
      )}
      <Descriptions size="small" column={{ xs: 1, md: 3 }}>
        <Descriptions.Item label="有效至">{p.expires_at ? dayjs(p.expires_at).format("YYYY-MM-DD") : "—"}</Descriptions.Item>
        <Descriptions.Item label="寄出">{p.sent_at ? `${time(p.sent_at)}（${p.recipient_email}）` : "—"}</Descriptions.Item>
        <Descriptions.Item label="首次開啟">{p.opened_at ? time(p.opened_at) : <Typography.Text type="secondary">尚未開啟</Typography.Text>}</Descriptions.Item>
        <Descriptions.Item label="簽收">
          {p.acknowledged_at ? (
            <span data-testid="portal-ack">
              <Tag color="green">已簽收</Tag>
              {p.acknowledged_name}・{time(p.acknowledged_at)}
            </span>
          ) : (
            <Typography.Text type="secondary">尚未簽收</Typography.Text>
          )}
        </Descriptions.Item>
        <Descriptions.Item label="回覆來源">
          {t.reply_code ? (p.reply_source === "portal" ? `廠商線上回覆：${p.reply_name}` : "內部登記") : "—"}
        </Descriptions.Item>
      </Descriptions>
      <Typography.Text strong style={{ display: "block", margin: "12px 0 8px" }}>
        入口操作紀錄
      </Typography.Text>
      <Table<PortalActivity>
        size="small"
        rowKey={(r) => `${r.at}-${r.action}-${describe(r)}`}
        loading={logs === null}
        dataSource={logs ?? []}
        pagination={{ pageSize: 8, hideOnSinglePage: true }}
        locale={{ emptyText: "沒有紀錄" }}
        columns={[
          { title: "時間", dataIndex: "at", width: 150, render: (v: string) => time(v) },
          { title: "動作", dataIndex: "action", width: 160, render: (v: string) => ACTIONS[v] ?? v },
          { title: "內容", key: "d", render: (_: unknown, r) => describe(r) },
          {
            title: "操作者",
            key: "who",
            width: 160,
            render: (_: unknown, r) => r.user ?? `廠商（${String((r.detail as { ip?: string }).ip ?? "")}）`,
          },
        ]}
      />
    </Card>
  );
}
