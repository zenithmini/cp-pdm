"use client";

import { App, Card, Radio, Space, Switch, Typography } from "antd";
import { useEffect, useState } from "react";
import { api, type CalcOnSubmit, type CalcSettings } from "@/lib/api";

/** 系統頁：設計計算書設定（P34）。 */
export default function CalcSettingsCard() {
  const { message } = App.useApp();
  const [cfg, setCfg] = useState<CalcSettings | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api<CalcSettings>("/api/calcs/settings")
      .then(setCfg)
      .catch((e) => message.error(e.message));
  }, [message]);

  async function save(patch: Partial<CalcSettings>) {
    if (!cfg) return;
    setSaving(true);
    try {
      setCfg(await api<CalcSettings>("/api/calcs/settings", { method: "PUT", json: { ...cfg, ...patch } }));
      message.success("已儲存計算書設定");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  const toggle = (key: "enabled" | "notify_on_release", label: string, help: string, needsEnabled = true) => (
    <Space align="start">
      <Switch
        aria-label={label}
        checked={!!cfg?.[key]}
        disabled={needsEnabled && !cfg?.enabled}
        loading={!cfg || saving}
        onChange={(v) => save({ [key]: v })}
      />
      <div>
        <Typography.Text strong>{label}</Typography.Text>
        <div>
          <Typography.Text type="secondary">{help}</Typography.Text>
        </div>
      </div>
    </Space>
  );

  return (
    <Card title="設計計算書" data-testid="calc-settings">
      <Space direction="vertical" size={12}>
        {toggle("enabled", "啟用計算書檢查", "零件或組立改版後，關聯的計算書變成「待確認」，在文件頁與送審視窗提示。", false)}
        {toggle("notify_on_release", "改版發行時通知", "關聯的零件或組立發行新版次時，通知計算書建立人與最後確認人重新確認。")}
        <div>
          <Typography.Text strong>送審時有待確認的計算書</Typography.Text>
          <div style={{ marginTop: 4 }}>
            <Radio.Group
              value={cfg?.on_submit}
              disabled={!cfg?.enabled || saving}
              onChange={(e) => save({ on_submit: e.target.value as CalcOnSubmit })}
              data-testid="calc-on-submit"
              options={[
                { value: "off", label: "不檢查" },
                { value: "warn", label: "提醒但可送出" },
                { value: "block", label: "擋下" },
              ]}
            />
          </div>
          <Typography.Text type="secondary">計算書本身的結果有 NG 時一律只提醒，不擋送審。</Typography.Text>
        </div>
      </Space>
    </Card>
  );
}
