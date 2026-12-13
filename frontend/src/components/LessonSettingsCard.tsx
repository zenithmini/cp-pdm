"use client";

import { App, Card, Select, Space, Switch, Typography } from "antd";
import { useEffect, useState } from "react";
import { api, LESSON_SEVERITY, type LessonSettings, type LessonSeverity } from "@/lib/api";

/** 系統頁：設計經驗與送審檢查設定（P32）。 */
export default function LessonSettingsCard() {
  const { message } = App.useApp();
  const [cfg, setCfg] = useState<LessonSettings | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api<LessonSettings>("/api/lessons/settings")
      .then(setCfg)
      .catch((e) => message.error(e.message));
  }, [message]);

  async function save(patch: Partial<LessonSettings>) {
    if (!cfg) return;
    setSaving(true);
    try {
      setCfg(await api<LessonSettings>("/api/lessons/settings", { method: "PUT", json: { ...cfg, ...patch } }));
      message.success("已儲存設計經驗設定");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  const toggle = (key: "enabled" | "enforce" | "self_check", label: string, help: string, needsEnabled = true) => (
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
    <Card title="設計經驗與送審檢查" data-testid="lesson-settings">
      <Space direction="vertical" size={12}>
        {toggle("enabled", "送審時提示檢查表與設計經驗", "送審視窗列出適用的送審檢查表與設計經驗，勾選結果留在審核單上給審核者看。", false)}
        {toggle(
          "self_check",
          "逐份自檢",
          "開啟後檢查表改在文件頁「自檢」分頁逐份填寫（符合／不適用／待修正），送審時檢查每份文件都已完成自檢，審核人可以逐項打回。",
        )}
        {toggle("enforce", "沒勾完或沒自檢不能送審", "關閉後只提示：未勾選或未完成自檢仍可送出，審核單上會標出哪些沒完成。")}
        <div>
          <Typography.Text strong>必勾的設計經驗</Typography.Text>
          <div style={{ marginTop: 4 }}>
            <Select<LessonSeverity>
              style={{ width: 200 }}
              value={cfg?.lesson_min_severity}
              disabled={!cfg?.enabled}
              onChange={(v) => save({ lesson_min_severity: v })}
              options={(["info", "important", "critical"] as LessonSeverity[]).map((k) => ({
                value: k,
                label: k === "critical" ? "只有「必看」" : `「${LESSON_SEVERITY[k].label}」以上`,
              }))}
            />
          </div>
          <Typography.Text type="secondary">嚴重度較低的經驗仍會顯示，但不必勾選。未開啟逐份自檢時，檢查表項目一律要勾。</Typography.Text>
        </div>
      </Space>
    </Card>
  );
}
