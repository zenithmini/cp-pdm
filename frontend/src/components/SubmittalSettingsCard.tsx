"use client";

import { App, Card, InputNumber, Space, Switch, Typography } from "antd";
import { useEffect, useState } from "react";
import { api, type SubmittalSettings } from "@/lib/api";

/** 系統頁：廠商送審設定（P30）。 */
export default function SubmittalSettingsCard() {
  const { message } = App.useApp();
  const [cfg, setCfg] = useState<SubmittalSettings | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api<SubmittalSettings>("/api/submittals/settings")
      .then(setCfg)
      .catch((e) => message.error(e.message));
  }, [message]);

  async function save(patch: Partial<SubmittalSettings>) {
    if (!cfg) return;
    setSaving(true);
    try {
      setCfg(await api<SubmittalSettings>("/api/submittals/settings", { method: "PUT", json: { ...cfg, ...patch } }));
      message.success("已儲存廠商送審設定");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card title="廠商送審" data-testid="submittal-settings">
      <Space direction="vertical" size={12}>
        <Space align="start">
          <Switch aria-label="啟用廠商送審" checked={!!cfg?.enabled} loading={!cfg || saving} onChange={(v) => save({ enabled: v })} />
          <div>
            <Typography.Text strong>啟用廠商送審</Typography.Text>
            <div>
              <Typography.Text type="secondary">
                工程師可開送審項目，廠商用專屬連結上傳送審資料、看審查結果。關閉後所有送審連結都打不開。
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
            <Typography.Text strong>建立時自動寄連結</Typography.Text>
            <div>
              <Typography.Text type="secondary">廠商在通訊錄有 Email、且系統有設定 SMTP 時，建立送審項目後自動寄出連結；審查結果也會寄給廠商。</Typography.Text>
            </div>
          </div>
        </Space>
        <div>
          <Typography.Text strong>預設審查天數</Typography.Text>
          <div style={{ marginTop: 4 }}>
            <InputNumber
              min={1}
              max={90}
              addonAfter="天"
              value={cfg?.review_days}
              disabled={!cfg?.enabled}
              onBlur={(e) => {
                const n = Number(e.target.value);
                if (cfg && n && n !== cfg.review_days) save({ review_days: n });
              }}
            />
          </div>
          <Typography.Text type="secondary">廠商送達後幾天內要審完；逾期每 3 天提醒主審一次。每個項目可以另外設定。</Typography.Text>
        </div>
        <div>
          <Typography.Text strong>連結有效天數</Typography.Text>
          <div style={{ marginTop: 4 }}>
            <InputNumber
              min={1}
              max={730}
              addonAfter="天"
              value={cfg?.expire_days}
              disabled={!cfg?.enabled}
              onBlur={(e) => {
                const n = Number(e.target.value);
                if (cfg && n && n !== cfg.expire_days) save({ expire_days: n });
              }}
            />
          </div>
          <Typography.Text type="secondary">新產生或延長的連結從當天起算。</Typography.Text>
        </div>
      </Space>
    </Card>
  );
}
