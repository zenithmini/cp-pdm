"use client";

import { App, Card, InputNumber, Space, Switch, Typography } from "antd";
import { useEffect, useState } from "react";
import { api, type MachineSettings } from "@/lib/api";

/** 系統狀態頁：機台履歷提醒設定（P45）。 */
export default function MachineSettingsCard() {
  const { message } = App.useApp();
  const [cfg, setCfg] = useState<MachineSettings | null>(null);

  useEffect(() => {
    api<MachineSettings>("/api/machines/settings")
      .then(setCfg)
      .catch(() => {});
  }, []);

  async function save(next: MachineSettings) {
    try {
      setCfg(await api<MachineSettings>("/api/machines/settings", { method: "PUT", json: next }));
      message.success("已儲存");
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  if (!cfg) return null;
  return (
    <Card title="機台序號履歷" size="small">
      <Space direction="vertical">
        <Space>
          <Switch checked={cfg.remind} onChange={(v) => save({ ...cfg, remind: v })} data-testid="machine-remind" />
          <span>每日提醒：機台用舊版但不符 ECN 生效點（第一次發現時通知 ECN 建立人）、待改裝逾期</span>
        </Space>
        <Space>
          <span>待改裝超過</span>
          <InputNumber
            min={1}
            max={365}
            value={cfg.retrofit_days}
            disabled={!cfg.remind}
            onChange={(v) => v && save({ ...cfg, retrofit_days: Number(v) })}
          />
          <span>天提醒</span>
        </Space>
        <Typography.Text type="secondary">提醒跟著每日排程執行，也可以按上方「立即執行提醒」。</Typography.Text>
      </Space>
    </Card>
  );
}
