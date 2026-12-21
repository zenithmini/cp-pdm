"use client";

import { App, Button, Card, Form, InputNumber, Select, Space } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type Group, type QiSettings } from "@/lib/api";

/** 系統頁：品質異常設定（P78）。 */
export default function QualitySettingsCard() {
  const { message } = App.useApp();
  const [cfg, setCfg] = useState<QiSettings | null>(null);
  const [groups, setGroups] = useState<Group[]>([]);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api<QiSettings>("/api/quality/settings")
      .then(setCfg)
      .catch((e) => message.error(e.message));
    api<Group[]>("/api/groups").then(setGroups).catch(() => {});
  }, [message]);

  async function save() {
    if (!cfg) return;
    setSaving(true);
    try {
      setCfg(await api<QiSettings>("/api/quality/settings", { method: "PUT", json: cfg }));
      message.success("已儲存品質異常設定");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  const day = (k: keyof QiSettings["due_days"], label: string) => (
    <InputNumber
      min={1}
      max={365}
      value={cfg?.due_days[k]}
      addonBefore={label}
      addonAfter="天"
      style={{ width: 150 }}
      onChange={(v) => cfg && setCfg({ ...cfg, due_days: { ...cfg.due_days, [k]: v ?? 1 } })}
    />
  );

  return (
    <Card title="品質異常" data-testid="quality-settings" extra={<Link href="/quality">品質異常清單</Link>}>
      {cfg && (
        <Form layout="vertical" style={{ maxWidth: 640 }}>
          <Form.Item label="品質核准群組" extra="主要、嚴重異常的 8D 送核准後，由這個群組的成員核准結案（不能核准自己送出的）；空白表示由管理員核准。">
            <Select
              allowClear
              placeholder="不指定（管理員）"
              value={cfg.approver_group_id ?? undefined}
              onChange={(v) => setCfg({ ...cfg, approver_group_id: v ?? null })}
              options={groups.map((g) => ({ value: g.id, label: g.name }))}
              style={{ width: 260 }}
              data-testid="quality-group"
            />
          </Form.Item>
          <Form.Item label="預設處理期限" extra="開單時依嚴重度帶入，負責人可以調整；逾期每天提醒一次。">
            <Space wrap>
              {day("critical", "嚴重")}
              {day("major", "主要")}
              {day("minor", "輕微")}
            </Space>
          </Form.Item>
          <Form.Item label="廠商回覆連結有效天數" extra="請廠商線上回覆 8D 是選填的；連結過期後可重新產生。">
            <InputNumber min={1} max={365} value={cfg.link_days} onChange={(v) => setCfg({ ...cfg, link_days: v ?? 30 })} addonAfter="天" />
          </Form.Item>
          <Button type="primary" onClick={save} loading={saving} data-testid="quality-settings-save">
            儲存
          </Button>
        </Form>
      )}
    </Card>
  );
}
