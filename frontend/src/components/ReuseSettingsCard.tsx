"use client";

import { App, Button, Card, InputNumber, Select, Space, Typography } from "antd";
import { useEffect, useState } from "react";
import { api, REUSE_CHECK_MODE, type ReuseCheckMode, type ReuseSettings } from "@/lib/api";

/** 系統頁：標準件與共用件設定（P41）。 */
export default function ReuseSettingsCard() {
  const { message } = App.useApp();
  const [cfg, setCfg] = useState<ReuseSettings | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api<ReuseSettings>("/api/reuse/settings")
      .then(setCfg)
      .catch((e) => message.error(e.message));
  }, [message]);

  async function save() {
    if (!cfg) return;
    setSaving(true);
    try {
      setCfg(await api<ReuseSettings>("/api/reuse/settings", { method: "PUT", json: cfg }));
      message.success("已儲存共用件設定");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card title="標準件與共用件" data-testid="reuse-settings" loading={!cfg}>
      {cfg && (
        <Space direction="vertical" size={12}>
          <Space wrap>
            <Typography.Text strong>送審時 BOM 含限用件</Typography.Text>
            <Select<ReuseCheckMode>
              style={{ width: 180 }}
              value={cfg.restricted_check}
              onChange={(v) => setCfg({ ...cfg, restricted_check: v })}
              options={(Object.keys(REUSE_CHECK_MODE) as ReuseCheckMode[]).map((k) => ({ value: k, label: REUSE_CHECK_MODE[k] }))}
              data-testid="reuse-check-mode"
            />
          </Space>
          <Space wrap>
            <Typography.Text strong>推薦門檻</Typography.Text>
            <InputNumber min={0.3} max={0.9} step={0.05} value={cfg.min_score} onChange={(v) => setCfg({ ...cfg, min_score: v ?? 0.45 })} />
            <Typography.Text type="secondary">相似度達到才列入推薦，越高越嚴格</Typography.Text>
          </Space>
          <Space wrap>
            <Typography.Text strong>重複候選門檻</Typography.Text>
            <InputNumber min={0.5} max={0.99} step={0.01} value={cfg.dup_score} onChange={(v) => setCfg({ ...cfg, dup_score: v ?? 0.8 })} />
            <Typography.Text type="secondary">自製件相似度達到才列為可能重複</Typography.Text>
          </Space>
          <Button type="primary" onClick={save} loading={saving}>
            儲存
          </Button>
        </Space>
      )}
    </Card>
  );
}
