"use client";

import { App, Button, Card, Form, InputNumber, Select, Space } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type Group, type ServiceSettings } from "@/lib/api";

/** 系統頁：服務與保固設定（P77）。 */
export default function ServiceSettingsCard() {
  const { message } = App.useApp();
  const [cfg, setCfg] = useState<ServiceSettings | null>(null);
  const [groups, setGroups] = useState<Group[]>([]);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api<ServiceSettings>("/api/service/settings")
      .then(setCfg)
      .catch((e) => message.error(e.message));
    api<Group[]>("/api/groups").then(setGroups).catch(() => {});
  }, [message]);

  const set = (patch: Partial<ServiceSettings>) => cfg && setCfg({ ...cfg, ...patch });

  async function save() {
    if (!cfg) return;
    setSaving(true);
    try {
      setCfg(await api<ServiceSettings>("/api/service/settings", { method: "PUT", json: cfg }));
      message.success("已儲存服務與保固設定");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card title="服務與保固" data-testid="service-settings" extra={<Link href="/service?tab=warranty">保固到期清單</Link>}>
      {cfg && (
        <Form layout="vertical" style={{ maxWidth: 640 }}>
          <Form.Item label="預設保固" extra="機種沒有設定保固規則時使用；機種規則在機種文件的「備品」分頁設定，個別機台可在機台頁覆寫。">
            <Space>
              <InputNumber min={0} max={120} value={cfg.months} onChange={(v) => set({ months: v ?? 12 })} addonAfter="個月" data-testid="service-months" />
              <Select
                style={{ width: 140 }}
                value={cfg.basis}
                onChange={(v) => set({ basis: v })}
                options={[
                  { value: "shipped", label: "出貨日起算" },
                  { value: "accepted", label: "驗收日起算" },
                ]}
              />
            </Space>
          </Form.Item>
          <Form.Item label="到期提醒" extra="保固到期前幾天通知一次（每日排程）。">
            <InputNumber min={0} max={365} value={cfg.remind_days} onChange={(v) => set({ remind_days: v ?? 30 })} addonAfter="天前" />
          </Form.Item>
          <Form.Item label="服務群組" extra="保固到期通知與首頁「即將到期的保固」給這個群組；空白表示管理員收通知、工程師以上看待辦。">
            <Select
              allowClear
              placeholder="不指定"
              value={cfg.group_id ?? undefined}
              onChange={(v) => set({ group_id: v ?? null })}
              options={groups.map((g) => ({ value: g.id, label: g.name }))}
              style={{ width: 260 }}
            />
          </Form.Item>
          <Button type="primary" onClick={save} loading={saving} data-testid="service-settings-save">
            儲存
          </Button>
        </Form>
      )}
    </Card>
  );
}
