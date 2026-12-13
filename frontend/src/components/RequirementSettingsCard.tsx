"use client";

import { App, Button, Card, Select, Space, Switch, Typography } from "antd";
import { useEffect, useState } from "react";
import { api, type ReqSettings } from "@/lib/api";

/** 系統頁：需求追溯設定（P42）。 */
export default function RequirementSettingsCard() {
  const { message } = App.useApp();
  const [cfg, setCfg] = useState<ReqSettings | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api<ReqSettings>("/api/requirements/settings")
      .then(setCfg)
      .catch((e) => message.error(e.message));
  }, [message]);

  async function save() {
    if (!cfg) return;
    setSaving(true);
    try {
      setCfg(await api<ReqSettings>("/api/requirements/settings", { method: "PUT", json: cfg }));
      message.success("已儲存需求追溯設定");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card title="需求追溯" data-testid="req-settings" loading={!cfg}>
      {cfg && (
        <Space direction="vertical" size={12} style={{ width: "100%" }}>
          <div>
            <Typography.Text strong>需求類別</Typography.Text>
            <Select
              mode="tags"
              style={{ width: "100%", marginTop: 4 }}
              value={cfg.categories}
              onChange={(v) => setCfg({ ...cfg, categories: v })}
              tokenSeparators={[",", "、"]}
              data-testid="req-settings-categories"
            />
            <Typography.Text type="secondary">輸入後按 Enter 新增；已用在需求上的類別刪除後，該需求修改時要重新選擇。</Typography.Text>
          </div>
          <Space>
            <Switch checked={cfg.require_owner} onChange={(v) => setCfg({ ...cfg, require_owner: v })} />
            <Typography.Text>核定需求時要有負責人</Typography.Text>
          </Space>
          <Button type="primary" onClick={save} loading={saving}>
            儲存
          </Button>
        </Space>
      )}
    </Card>
  );
}
