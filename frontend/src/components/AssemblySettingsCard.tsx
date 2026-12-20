"use client";

import { App, Button, Card, Radio, Space, Typography } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type AssemblySettings } from "@/lib/api";

/** 系統頁：組裝紀錄出貨檢查設定（P75）。 */
export default function AssemblySettingsCard() {
  const { message } = App.useApp();
  const [cfg, setCfg] = useState<AssemblySettings | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api<AssemblySettings>("/api/assembly/settings")
      .then(setCfg)
      .catch((e) => message.error(e.message));
  }, [message]);

  async function save() {
    if (!cfg) return;
    setSaving(true);
    try {
      setCfg(await api<AssemblySettings>("/api/assembly/settings", { method: "PUT", json: cfg }));
      message.success("已儲存組裝紀錄設定");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card title="組裝紀錄出貨檢查" data-testid="assembly-settings" extra={<Link href="/assembly">作業指導書／組裝紀錄</Link>}>
      <Space direction="vertical" size={12}>
        <Typography.Text type="secondary">
          機台改成「已出貨」時，檢查 BOM 裡有發行作業指導書的文件是否都已完成組裝紀錄（特採放行也算完成）。
        </Typography.Text>
        <Radio.Group
          value={cfg?.ship_check}
          disabled={!cfg}
          onChange={(e) => cfg && setCfg({ ship_check: e.target.value })}
          options={[
            { value: "off", label: "關閉" },
            { value: "warn", label: "提醒（可出貨，顯示缺少的紀錄）" },
            { value: "block", label: "擋下（未完成不能改成已出貨）" },
          ]}
        />
        <Button type="primary" loading={saving} disabled={!cfg} onClick={save}>
          儲存
        </Button>
      </Space>
    </Card>
  );
}
