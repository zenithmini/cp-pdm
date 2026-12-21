"use client";

import { App, Button, Card, Checkbox, Form, InputNumber, Select, Switch } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type Group, type SpcRule, type SpcSettings } from "@/lib/api";

/** 系統頁：SPC 設定（P80）。 */
export default function SpcSettingsCard() {
  const { message } = App.useApp();
  const [cfg, setCfg] = useState<SpcSettings | null>(null);
  const [groups, setGroups] = useState<Group[]>([]);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api<SpcSettings>("/api/spc/settings")
      .then(setCfg)
      .catch((e) => message.error(e.message));
    api<Group[]>("/api/groups").then(setGroups).catch(() => {});
  }, [message]);

  async function save() {
    if (!cfg) return;
    setSaving(true);
    try {
      const { group_id, cpk_target, min_points, rules, weekly_digest } = cfg;
      setCfg(await api<SpcSettings>("/api/spc/settings", { method: "PUT", json: { group_id, cpk_target, min_points, rules, weekly_digest } }));
      message.success("已儲存 SPC 設定");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  const labels = cfg?.rule_labels ?? ({} as Record<SpcRule, string>);
  return (
    <Card title="量測統計 SPC" data-testid="spc-settings" extra={<Link href="/spc">管制項目</Link>}>
      {cfg && (
        <Form layout="vertical" style={{ maxWidth: 680 }}>
          <Form.Item label="SPC 群組" extra="收到所有管制項目的異常通知與每週摘要，首頁待辦看得到全部未處理異常；空白表示管理員。">
            <Select
              allowClear
              placeholder="不指定（管理員）"
              value={cfg.group_id ?? undefined}
              onChange={(v) => setCfg({ ...cfg, group_id: v ?? null })}
              options={groups.map((g) => ({ value: g.id, label: g.name }))}
              style={{ width: 260 }}
              data-testid="spc-settings-group"
            />
          </Form.Item>
          <Form.Item label="預設 Cpk 目標" extra="新建立的管制項目帶入；各項目可另外調整。">
            <InputNumber min={0.5} max={5} step={0.01} value={cfg.cpk_target} onChange={(v) => setCfg({ ...cfg, cpk_target: v ?? 1.33 })} />
          </Form.Item>
          <Form.Item label="製程能力最少點數" extra="值的個數少於這個數字時，Cp／Cpk 只供參考，不判定 Cpk 不足。">
            <InputNumber min={5} max={500} value={cfg.min_points} onChange={(v) => setCfg({ ...cfg, min_points: v ?? 20 })} addonAfter="個值" />
          </Form.Item>
          <Form.Item label="新項目預設判異規則">
            <Checkbox.Group
              value={cfg.rules}
              onChange={(v) => setCfg({ ...cfg, rules: v as SpcRule[] })}
              options={(Object.keys(labels) as SpcRule[]).map((r) => ({ value: r, label: labels[r] }))}
              style={{ display: "grid", gap: 4 }}
            />
          </Form.Item>
          <Form.Item label="每週摘要" extra="每週一寄給 SPC 群組：上週新異常、未處理異常、Cpk 不足的項目（站內通知＋Email）。">
            <Switch checked={cfg.weekly_digest} onChange={(v) => setCfg({ ...cfg, weekly_digest: v })} />
          </Form.Item>
          <Button type="primary" onClick={save} loading={saving} data-testid="spc-settings-save">
            儲存
          </Button>
        </Form>
      )}
    </Card>
  );
}
