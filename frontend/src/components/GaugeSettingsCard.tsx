"use client";

import { App, Button, Card, Form, InputNumber, Radio, Select } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type GaugeSettings, type Group } from "@/lib/api";

/** 系統頁：量具與治具設定（P79）。 */
export default function GaugeSettingsCard() {
  const { message } = App.useApp();
  const [cfg, setCfg] = useState<GaugeSettings | null>(null);
  const [groups, setGroups] = useState<Group[]>([]);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api<GaugeSettings>("/api/gauges/settings")
      .then(setCfg)
      .catch((e) => message.error(e.message));
    api<Group[]>("/api/groups").then(setGroups).catch(() => {});
  }, [message]);

  async function save() {
    if (!cfg) return;
    setSaving(true);
    try {
      const { group_name: _g, ...body } = cfg;
      void _g;
      setCfg(await api<GaugeSettings>("/api/gauges/settings", { method: "PUT", json: body }));
      message.success("已儲存量具設定");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card title="量具與治具" data-testid="gauge-settings" extra={<Link href="/gauges">量具清單</Link>}>
      {cfg && (
        <Form layout="vertical" style={{ maxWidth: 640 }}>
          <Form.Item label="量具無效時（過期、未校正、停用、治具待確認）" extra="擋下：檢驗與組裝量測時不能選用，管理員可填原因特准；提醒：照常記錄，使用紀錄會標示。">
            <Radio.Group
              value={cfg.expired_action}
              onChange={(e) => setCfg({ ...cfg, expired_action: e.target.value })}
              options={[
                { value: "block", label: "擋下（建議）" },
                { value: "warn", label: "只提醒" },
              ]}
              data-testid="gauge-expired-action"
            />
          </Form.Item>
          <Form.Item label="即將到期提醒" extra="校正或點檢到期前幾天通知保管人與量具管理群組（各一次），並列入首頁待辦。">
            <InputNumber min={0} max={180} value={cfg.due_soon_days} onChange={(v) => setCfg({ ...cfg, due_soon_days: v ?? 14 })} addonAfter="天" />
          </Form.Item>
          <Form.Item label="量具管理群組" extra="收到到期與校正不合格通知；空白表示管理員。">
            <Select
              allowClear
              placeholder="不指定（管理員）"
              value={cfg.group_id ?? undefined}
              onChange={(v) => setCfg({ ...cfg, group_id: v ?? null })}
              options={groups.map((g) => ({ value: g.id, label: g.name }))}
              style={{ width: 260 }}
            />
          </Form.Item>
          <Form.Item label="預設借用天數">
            <InputNumber min={1} max={365} value={cfg.borrow_days} onChange={(v) => setCfg({ ...cfg, borrow_days: v ?? 7 })} addonAfter="天" />
          </Form.Item>
          <Button type="primary" onClick={save} loading={saving} data-testid="gauge-settings-save">
            儲存
          </Button>
        </Form>
      )}
    </Card>
  );
}
