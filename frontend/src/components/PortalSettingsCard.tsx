"use client";

import { App, Card, InputNumber, Space, Switch, Typography } from "antd";
import { useEffect, useState } from "react";
import { api, type PortalSettings } from "@/lib/api";

/** 系統頁：廠商入口設定（P29）。 */
export default function PortalSettingsCard() {
  const { message } = App.useApp();
  const [cfg, setCfg] = useState<PortalSettings | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api<PortalSettings>("/api/portal/settings")
      .then(setCfg)
      .catch((e) => message.error(e.message));
  }, [message]);

  async function save(patch: Partial<PortalSettings>) {
    if (!cfg) return;
    setSaving(true);
    try {
      setCfg(await api<PortalSettings>("/api/portal/settings", { method: "PUT", json: { ...cfg, ...patch } }));
      message.success("已儲存廠商入口設定");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card title="廠商入口" data-testid="portal-settings">
      <Space direction="vertical" size={12}>
        <Space align="start">
          <Switch aria-label="啟用廠商入口" checked={!!cfg?.enabled} loading={!cfg || saving} onChange={(v) => save({ enabled: v })} />
          <div>
            <Typography.Text strong>啟用廠商入口</Typography.Text>
            <div>
              <Typography.Text type="secondary">
                發圖單發出時產生專屬連結，廠商不用帳號就能下載檔案、線上簽收與回覆。關閉後所有連結都打不開。
              </Typography.Text>
            </div>
          </div>
        </Space>
        <Space align="start">
          <Switch
            aria-label="發出時自動寄信"
            checked={!!cfg?.auto_email}
            disabled={!cfg?.enabled}
            loading={!cfg || saving}
            onChange={(v) => save({ auto_email: v })}
          />
          <div>
            <Typography.Text strong>發出時自動寄連結</Typography.Text>
            <div>
              <Typography.Text type="secondary">收件單位在通訊錄有 Email、且系統有設定 SMTP 時，發出後自動寄出連結。</Typography.Text>
            </div>
          </div>
        </Space>
        <div>
          <Typography.Text strong>連結有效天數</Typography.Text>
          <div style={{ marginTop: 4 }}>
            <InputNumber
              min={1}
              max={365}
              addonAfter="天"
              value={cfg?.expire_days}
              disabled={!cfg?.enabled}
              onBlur={(e) => {
                const n = Number(e.target.value);
                if (cfg && n && n !== cfg.expire_days) save({ expire_days: n });
              }}
            />
          </div>
          <Typography.Text type="secondary">新產生或延長的連結從當天起算；已發出的連結可在發圖單上延長或收回。</Typography.Text>
        </div>
      </Space>
    </Card>
  );
}
