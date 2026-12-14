"use client";

import { App, Card, InputNumber, Space, Switch, Typography } from "antd";
import { useEffect, useState } from "react";
import { api, type EolSettings } from "@/lib/api";

/** 系統狀態頁：停產處理案提醒設定（P46）。 */
export default function PartEolSettingsCard() {
  const { message } = App.useApp();
  const [cfg, setCfg] = useState<EolSettings | null>(null);

  useEffect(() => {
    api<EolSettings>("/api/eol/settings")
      .then(setCfg)
      .catch(() => {});
  }, []);

  async function save(next: EolSettings) {
    try {
      setCfg(await api<EolSettings>("/api/eol/settings", { method: "PUT", json: next }));
      message.success("已儲存");
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  if (!cfg) return null;
  const [first, second] = cfg.remind_days;
  return (
    <Card title="外購件停產" size="small">
      <Space direction="vertical">
        <Space>
          <Switch checked={cfg.remind} onChange={(v) => save({ ...cfg, remind: v })} data-testid="eol-remind" />
          <span>每日提醒未結案停產處理案的負責人（沒有負責人時通知管理員）</span>
        </Space>
        <Space wrap>
          <span>預定日前</span>
          <InputNumber
            min={1}
            max={365}
            value={first}
            disabled={!cfg.remind}
            onChange={(v) => v && save({ ...cfg, remind_days: [Number(v), ...(second ? [second] : [])] })}
          />
          <span>天、</span>
          <InputNumber
            min={1}
            max={365}
            value={second}
            disabled={!cfg.remind}
            placeholder="不用"
            onChange={(v) => save({ ...cfg, remind_days: [first, ...(v ? [Number(v)] : [])] })}
          />
          <span>天各提醒一次，逾期再提醒一次</span>
        </Space>
        <Typography.Text type="secondary">提醒跟著每日排程執行，也可以按上方「立即執行提醒」。</Typography.Text>
      </Space>
    </Card>
  );
}
