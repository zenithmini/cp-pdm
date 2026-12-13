"use client";

import { App, Card, Space, Switch, Typography } from "antd";
import { useEffect, useState } from "react";
import { api, type EcnEffSettings } from "@/lib/api";

/** 系統頁：ECN 生效點與處置設定（P44）。 */
export default function EcnEffectivitySettingsCard() {
  const { message } = App.useApp();
  const [cfg, setCfg] = useState<EcnEffSettings | null>(null);
  useEffect(() => {
    api<EcnEffSettings>("/api/changes/effectivity/settings")
      .then(setCfg)
      .catch((e) => message.error(e.message));
  }, [message]);

  async function save(next: EcnEffSettings) {
    try {
      setCfg(await api<EcnEffSettings>("/api/changes/effectivity/settings", { method: "PUT", json: next }));
      message.success("已儲存 ECN 生效設定");
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  return (
    <Card title="ECN 生效點與處置" loading={!cfg} data-testid="ecn-eff-settings">
      {cfg && (
        <Space direction="vertical">
          <Space>
            <Switch checked={cfg.require_before_execute} onChange={(v) => save({ ...cfg, require_before_execute: v })} />
            <Typography.Text>執行 ECN 前，每個受影響文件都要設定生效點</Typography.Text>
          </Space>
          <Space>
            <Switch checked={cfg.remind_overdue} onChange={(v) => save({ ...cfg, remind_overdue: v })} />
            <Typography.Text>每天提醒逾期未完成的舊版處置（通知負責人，沒有負責人時通知 ECN 建立人）</Typography.Text>
          </Space>
          <Typography.Text type="secondary">指定日期生效的 ECN 到期會自動標示已生效，並送「ecn.effective」事件給 ERP。</Typography.Text>
        </Space>
      )}
    </Card>
  );
}
