"use client";

import { App, Button, Card, InputNumber, Space, Typography } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type ShopSettings } from "@/lib/api";

/** 系統頁：車間平板看圖設定（P74）。 */
export default function ShopSettingsCard() {
  const { message } = App.useApp();
  const [cfg, setCfg] = useState<ShopSettings | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api<ShopSettings>("/api/shop/settings")
      .then(setCfg)
      .catch((e) => message.error(e.message));
  }, [message]);

  async function save() {
    if (!cfg) return;
    setSaving(true);
    try {
      setCfg(await api<ShopSettings>("/api/shop/settings", { method: "PUT", json: cfg }));
      message.success("已儲存車間看圖設定");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card title="車間平板看圖" data-testid="shop-settings" extra={<Link href="/shop">開啟車間模式</Link>}>
      <Space direction="vertical" size={12}>
        <Typography.Text type="secondary">
          平板開啟 /shop，掃描 QR 碼或輸入圖號、料號、機台序號直接看最新發行版。可在平板瀏覽器「加到主畫面」當成 App 使用。
        </Typography.Text>
        <Space wrap>
          <span>離線快取份數</span>
          <InputNumber
            aria-label="離線快取份數"
            min={0}
            max={100}
            value={cfg?.offline_limit}
            disabled={!cfg}
            onChange={(v) => cfg && setCfg({ ...cfg, offline_limit: v ?? 0 })}
          />
          <Typography.Text type="secondary">每台平板保留最近看過的幾份圖面，斷線時也能開（0 = 不快取）。</Typography.Text>
        </Space>
        <Space wrap>
          <span>閒置自動登出</span>
          <InputNumber
            aria-label="閒置自動登出分鐘"
            min={0}
            max={480}
            addonAfter="分鐘"
            value={cfg?.idle_logout_minutes}
            disabled={!cfg}
            onChange={(v) => cfg && setCfg({ ...cfg, idle_logout_minutes: v ?? 0 })}
          />
          <Typography.Text type="secondary">共用平板建議設定，登出時會一併清除離線快取（0 = 不自動登出）。</Typography.Text>
        </Space>
        <Button type="primary" loading={saving} disabled={!cfg} onClick={save}>
          儲存
        </Button>
      </Space>
    </Card>
  );
}
