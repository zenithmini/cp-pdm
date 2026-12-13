"use client";

import { App, Button, Card, InputNumber, Select, Space, Typography } from "antd";
import { useEffect, useState } from "react";
import { api, type TsSettings } from "@/lib/api";

/** 系統頁：設計工時設定（P43）。 */
export default function TimesheetSettingsCard() {
  const { message } = App.useApp();
  const [cfg, setCfg] = useState<TsSettings | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api<TsSettings>("/api/timesheets/settings")
      .then(setCfg)
      .catch((e) => message.error(e.message));
  }, [message]);

  async function save() {
    if (!cfg) return;
    setSaving(true);
    try {
      setCfg(await api<TsSettings>("/api/timesheets/settings", { method: "PUT", json: cfg }));
      message.success("已儲存設計工時設定");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card title="設計工時" data-testid="ts-settings" loading={!cfg}>
      {cfg && (
        <Space direction="vertical" size={12} style={{ width: "100%" }}>
          <div>
            <Typography.Text strong>作業類別</Typography.Text>
            <Select
              mode="tags"
              style={{ width: "100%", marginTop: 4 }}
              value={cfg.activities}
              onChange={(v) => setCfg({ ...cfg, activities: v })}
              tokenSeparators={[",", "、"]}
            />
            <Typography.Text type="secondary">
              「設計變更」類別的工時會算進設計變更工時；刪掉的類別不能再新增，舊工時保留原類別。
            </Typography.Text>
          </div>
          <Space wrap size={24}>
            <Space>
              每日上限
              <InputNumber min={1} max={24} step={0.5} value={cfg.daily_max} onChange={(v) => setCfg({ ...cfg, daily_max: v ?? 12 })} addonAfter="小時" />
            </Space>
            <Space>
              鎖定天數
              <InputNumber min={0} max={365} value={cfg.lock_days} onChange={(v) => setCfg({ ...cfg, lock_days: v ?? 14 })} addonAfter="天" />
            </Space>
            <Space>
              預設時薪
              <InputNumber
                min={0}
                step={50}
                value={cfg.default_rate ?? undefined}
                placeholder="未設"
                onChange={(v) => setCfg({ ...cfg, default_rate: v ?? null })}
              />
            </Space>
            <Space>
              週提醒門檻
              <InputNumber
                min={0}
                max={80}
                value={cfg.remind_below}
                onChange={(v) => setCfg({ ...cfg, remind_below: v ?? 0 })}
                addonAfter="小時"
                data-testid="ts-remind-below"
              />
            </Space>
          </Space>
          <Typography.Text type="secondary">
            超過鎖定天數的工時只有管理員能改（0＝不鎖定）。個人時薪在使用者管理設定，沒設時用預設時薪；成本只有管理員看得到。週提醒門檻
            0＝不提醒，設定後每週一通知上週工時低於門檻的工程師。
          </Typography.Text>
          <Button type="primary" onClick={save} loading={saving} data-testid="ts-settings-save">
            儲存
          </Button>
        </Space>
      )}
    </Card>
  );
}
