"use client";

import { App, Button, Card, Checkbox, Form, Input, InputNumber, Select, Space, Typography } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type Group, type ShipDocsSettings } from "@/lib/api";

/** 系統頁：出貨文件包設定（P76）。 */
export default function ShipDocsSettingsCard() {
  const { message } = App.useApp();
  const [cfg, setCfg] = useState<ShipDocsSettings | null>(null);
  const [groups, setGroups] = useState<Group[]>([]);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api<ShipDocsSettings>("/api/ship-docs/settings")
      .then(setCfg)
      .catch((e) => message.error(e.message));
    api<Group[]>("/api/groups").then(setGroups).catch(() => {});
  }, [message]);

  const set = (patch: Partial<ShipDocsSettings>) => cfg && setCfg({ ...cfg, ...patch });

  async function save() {
    if (!cfg) return;
    setSaving(true);
    try {
      setCfg(await api<ShipDocsSettings>("/api/ship-docs/settings", { method: "PUT", json: cfg }));
      message.success("已儲存出貨文件包設定");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card title="出貨文件包" data-testid="ship-docs-settings" extra={<Link href="/ship-packages">出貨文件包清單</Link>}>
      {cfg && (
        <Form layout="vertical" style={{ maxWidth: 640 }}>
          <Form.Item extra="依「組裝紀錄出貨檢查」的提醒／擋下設定：沒有已核准的文件包（或核准後內容已變更）就列為缺項。">
            <Checkbox checked={cfg.require_package} onChange={(e) => set({ require_package: e.target.checked })} data-testid="ship-require">
              出貨檢查要求已核准的出貨文件包
            </Checkbox>
          </Form.Item>
          <Form.Item extra="機台的出貨文件語言是英文或簡體時，出貨組態與備品的品名要有確認過的譯名才能核准（簡體自動轉換不算缺）。">
            <Checkbox
              checked={cfg.require_translations ?? true}
              onChange={(e) => set({ require_translations: e.target.checked })}
              data-testid="ship-require-translations"
            >
              外語文件包要求品名翻譯都已確認
            </Checkbox>
          </Form.Item>
          <Form.Item extra="機台有已再驗的分度補償（P98）時，出貨文件包附上分度補償報告（在出貨精度檢驗報告之後）。">
            <Checkbox
              checked={cfg.include_comp_report ?? true}
              onChange={(e) => set({ include_comp_report: e.target.checked })}
              data-testid="ship-include-comp"
            >
              附上分度補償報告
            </Checkbox>
          </Form.Item>
          <Form.Item label="品保核准群組" extra="有設定時只有這個群組的成員可以核准；空白表示工程師以上都可以核准。">
            <Select
              allowClear
              placeholder="不限"
              value={cfg.qa_group_id ?? undefined}
              onChange={(v) => set({ qa_group_id: v ?? null })}
              options={groups.map((g) => ({ value: g.id, label: g.name }))}
              style={{ width: 260 }}
            />
          </Form.Item>
          <Form.Item label="客戶連結有效天數">
            <InputNumber min={1} max={365} value={cfg.link_days} onChange={(v) => set({ link_days: v ?? 30 })} addonAfter="天" />
          </Form.Item>
          <Form.Item label="客戶版浮水印">
            <Space>
              <Checkbox checked={cfg.watermark} onChange={(e) => set({ watermark: e.target.checked })}>
                隨機文件加浮水印
              </Checkbox>
              <Input value={cfg.watermark_text} maxLength={40} disabled={!cfg.watermark} onChange={(e) => set({ watermark_text: e.target.value })} style={{ width: 200 }} />
            </Space>
          </Form.Item>
          <Form.Item label="合格聲明預設文字" extra="新建立的文件包會帶入，核准前可以個別修改。外語版用內建譯文（維持預設文字時）或詞庫中整句相符的譯文。">
            <Input.TextArea rows={3} maxLength={2000} value={cfg.cert_note} onChange={(e) => set({ cert_note: e.target.value })} />
          </Form.Item>
          <Typography.Paragraph type="secondary">隨機文件清單在機種文件頁的「隨機文件」分頁設定；出廠檢驗用機種的「作業指導書 → 出廠檢驗」。</Typography.Paragraph>
          <Button type="primary" loading={saving} onClick={save}>
            儲存
          </Button>
        </Form>
      )}
    </Card>
  );
}
