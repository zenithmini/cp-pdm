"use client";

import { App, Card, InputNumber, Space, Switch, Typography } from "antd";
import { useEffect, useState } from "react";
import { api, type PaperSettings } from "@/lib/api";

/** 系統頁：紙本圖設定（P31）。 */
export default function PaperSettingsCard() {
  const { message } = App.useApp();
  const [cfg, setCfg] = useState<PaperSettings | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api<PaperSettings>("/api/paper-copies/settings")
      .then(setCfg)
      .catch((e) => message.error(e.message));
  }, [message]);

  async function save(patch: Partial<PaperSettings>) {
    if (!cfg) return;
    setSaving(true);
    try {
      setCfg(await api<PaperSettings>("/api/paper-copies/settings", { method: "PUT", json: { ...cfg, ...patch } }));
      message.success("已儲存紙本圖設定");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  const toggle = (key: keyof PaperSettings, label: string, help: string, needsEnabled = true) => (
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
  const days = (key: "recall_days" | "loan_days", label: string, max: number, help: string) => (
    <div>
      <Typography.Text strong>{label}</Typography.Text>
      <div style={{ marginTop: 4 }}>
        <InputNumber
          min={1}
          max={max}
          addonAfter="天"
          value={cfg?.[key]}
          disabled={!cfg?.enabled}
          onBlur={(e) => {
            const n = Number(e.target.value);
            if (cfg && n && n !== cfg[key]) save({ [key]: n });
          }}
        />
      </div>
      <Typography.Text type="secondary">{help}</Typography.Text>
    </div>
  );

  return (
    <Card title="紙本圖" data-testid="paper-settings">
      <Space direction="vertical" size={12}>
        {toggle("enabled", "啟用紙本圖登記", "登記紙本發給誰、放在哪裡；文件出新版或作廢時自動列出要回收的舊版紙本。資料室正本可以借閱。", false)}
        {toggle("from_transmittals", "發圖單發出時自動登記", "依發圖單每一項的份數登記紙本，持有者為收件單位。預設只登記製造／加工與送審核可用途。")}
        {toggle("include_reference", "參考、報價用途也登記", "開啟後，參考與報價用途的發圖單也會自動登記紙本，改版時一樣要回收。")}
        {days("recall_days", "回收期限", 180, "列為待回收後幾天內要收回；逾期每 7 天提醒追回收的人（發圖單發出人或登記人）。")}
        {days("loan_days", "預設借期", 90, "借出正本時預設的歸還日；逾期每 3 天提醒借閱人與經手人。")}
      </Space>
    </Card>
  );
}
