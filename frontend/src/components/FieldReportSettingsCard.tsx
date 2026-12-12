"use client";

import { App, Card, Select, Space, Switch, Typography } from "antd";
import { useEffect, useState } from "react";
import { api, type FieldReportSettings, type Group } from "@/lib/api";

/** 系統頁：現場回報設定（P26）。 */
export default function FieldReportSettingsCard() {
  const { message } = App.useApp();
  const [cfg, setCfg] = useState<FieldReportSettings | null>(null);
  const [groups, setGroups] = useState<Group[]>([]);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api<FieldReportSettings>("/api/field-reports/settings")
      .then(setCfg)
      .catch((e) => message.error(e.message));
    api<Group[]>("/api/groups").then(setGroups).catch(() => {});
  }, [message]);

  async function save(patch: Partial<FieldReportSettings>) {
    if (!cfg) return;
    setSaving(true);
    try {
      setCfg(await api<FieldReportSettings>("/api/field-reports/settings", { method: "PUT", json: { ...cfg, ...patch } }));
      message.success("已儲存現場回報設定");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card title="現場回報" data-testid="field-report-settings">
      <Space direction="vertical" size={12}>
        <Space align="start">
          <Switch aria-label="接受現場回報" checked={!!cfg?.enabled} loading={!cfg || saving} onChange={(v) => save({ enabled: v })} />
          <div>
            <Typography.Text strong>接受現場回報</Typography.Text>
            <div>
              <Typography.Text type="secondary">圖面 QR 查詢頁顯示「回報圖面問題」，現場可以附照片回報。</Typography.Text>
            </div>
          </div>
        </Space>
        <Space align="start">
          <Switch
            aria-label="免登入回報"
            checked={!!cfg?.public}
            disabled={!cfg?.enabled}
            loading={!cfg || saving}
            onChange={(v) => save({ public: v })}
          />
          <div>
            <Typography.Text strong>不登入也能回報</Typography.Text>
            <div>
              <Typography.Text type="secondary">
                包商、廠商沒有帳號時填姓名與聯絡方式即可回報（每個 IP 每小時最多 10 筆）。關閉後只有登入者能回報。需要同時開啟「浮水印與核准章」的免登入 QR 查詢。
              </Typography.Text>
            </div>
          </div>
        </Space>
        <div>
          <Typography.Text strong>處理群組</Typography.Text>
          <div style={{ marginTop: 4 }}>
            <Select
              allowClear
              style={{ width: 280 }}
              placeholder="不指定（只通知圖面負責人）"
              value={cfg?.group_id ?? undefined}
              disabled={!cfg}
              options={groups.map((g) => ({ value: g.id, label: g.name }))}
              onChange={(v) => save({ group_id: v ?? null })}
            />
          </div>
          <Typography.Text type="secondary">
            除了文件建立者、最新版建立者與發行送審人，這個群組的成員也會收到每一筆回報的通知。
          </Typography.Text>
        </div>
      </Space>
    </Card>
  );
}
