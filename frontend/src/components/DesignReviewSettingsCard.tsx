"use client";

import { App, Card, InputNumber, Radio, Space, Switch, Typography } from "antd";
import { useEffect, useState } from "react";
import { api, type DrOnSubmit, type DrSettings } from "@/lib/api";

/** 系統頁：設計審查設定（P36）。 */
export default function DesignReviewSettingsCard() {
  const { message } = App.useApp();
  const [cfg, setCfg] = useState<DrSettings | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api<DrSettings>("/api/design-reviews/settings")
      .then(setCfg)
      .catch((e) => message.error(e.message));
  }, [message]);

  async function save(patch: Partial<DrSettings>) {
    if (!cfg) return;
    setSaving(true);
    try {
      setCfg(await api<DrSettings>("/api/design-reviews/settings", { method: "PUT", json: { ...cfg, ...patch } }));
      message.success("已儲存設計審查設定");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card title="設計審查" data-testid="dr-settings">
      <Space direction="vertical" size={12}>
        <Space align="start">
          <Switch aria-label="啟用設計審查檢查" checked={!!cfg?.enabled} loading={!cfg || saving} onChange={(v) => save({ enabled: v })} />
          <div>
            <Typography.Text strong>啟用待辦提醒與送審檢查</Typography.Text>
            <div>
              <Typography.Text type="secondary">關閉後不發到期提醒，送審時也不檢查審查待辦。</Typography.Text>
            </div>
          </div>
        </Space>
        <div>
          <Typography.Text strong>送審時文件還有未結案的審查待辦</Typography.Text>
          <div style={{ marginTop: 4 }}>
            <Radio.Group
              value={cfg?.on_submit}
              disabled={!cfg?.enabled || saving}
              onChange={(e) => save({ on_submit: e.target.value as DrOnSubmit })}
              data-testid="dr-on-submit"
              options={[
                { value: "off", label: "不檢查" },
                { value: "warn", label: "提醒但可送出" },
                { value: "block", label: "擋下" },
              ]}
            />
          </div>
        </div>
        <Space>
          <Typography.Text strong>到期前</Typography.Text>
          <InputNumber
            min={0}
            max={30}
            value={cfg?.remind_days}
            disabled={!cfg?.enabled || saving}
            onChange={(v) => typeof v === "number" && save({ remind_days: v })}
            style={{ width: 70 }}
          />
          <Typography.Text>天開始每天提醒負責人；逾期時同時通知主持人。</Typography.Text>
        </Space>
      </Space>
    </Card>
  );
}
