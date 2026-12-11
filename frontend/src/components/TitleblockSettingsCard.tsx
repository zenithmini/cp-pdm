"use client";

import { ScanOutlined } from "@ant-design/icons";
import { App, Button, Card, Space, Statistic, Switch, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { api, type TitleblockCounts, type TitleblockSettings } from "@/lib/api";

const SWITCHES: { key: keyof Omit<TitleblockSettings, "ai_ready">; label: string; hint: string }[] = [
  { key: "enabled", label: "上傳或簽入 2D 圖面後自動檢查標題欄", hint: "比對 PDF 文字層（或 OCR 結果）中的圖號、版次與品名" },
  { key: "block_submit", label: "圖號或版次不一致時不能送審", hint: "管理員可在文件頁對已確認的個案按「忽略」並註明原因" },
  { key: "use_ai", label: "文字比對無法判斷時用 AI 讀標題欄", hint: "只在讀不到文字、找不到圖號或版次時才呼叫 AI" },
  { key: "check_title", label: "檢查品名", hint: "圖面上找不到系統品名時提醒（不擋送審）" },
];

/** 系統頁：圖面標題欄檢查設定（P23）。 */
export default function TitleblockSettingsCard() {
  const { message } = App.useApp();
  const [cfg, setCfg] = useState<TitleblockSettings | null>(null);
  const [counts, setCounts] = useState<TitleblockCounts | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    const [a, b] = await Promise.all([api<TitleblockSettings>("/api/titleblock/settings"), api<TitleblockCounts>("/api/titleblock/summary")]);
    setCfg(a);
    setCounts(b);
  }, []);
  useEffect(() => {
    load().catch((e) => message.error(e.message));
  }, [load, message]);

  async function save(key: string, value: boolean) {
    try {
      setCfg(await api<TitleblockSettings>("/api/titleblock/settings", { method: "PUT", json: { [key]: value } }));
      message.success("已儲存");
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function checkAll() {
    setBusy(true);
    try {
      const r = await api<{ scheduled: number }>("/api/titleblock/check-all", { method: "POST" });
      message.success(r.scheduled ? `已排入 ${r.scheduled} 份圖面檢查` : "所有圖面都已檢查過");
      await load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (!cfg || !counts) return null;
  return (
    <Card
      title="圖面標題欄檢查"
      data-testid="titleblock-settings"
      extra={
        <Button icon={<ScanOutlined />} loading={busy} onClick={checkAll}>
          檢查全部圖面
        </Button>
      }
    >
      <Space direction="vertical" size={12} style={{ width: "100%" }}>
        {SWITCHES.map((s) => (
          <Space key={s.key} align="start">
            <Switch
              checked={cfg[s.key]}
              disabled={s.key !== "enabled" && !cfg.enabled}
              onChange={(v) => save(s.key, v)}
              aria-label={s.label}
            />
            <div>
              <div>{s.label}</div>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {s.hint}
                {s.key === "use_ai" && !cfg.ai_ready && "（AI 目前未開啟或為手動模式，不會呼叫）"}
              </Typography.Text>
            </div>
          </Space>
        ))}
        <Space wrap size={32}>
          <Statistic title="2D 圖面（最新版）" value={counts.drawings} />
          <Statistic title="一致" value={counts.ok} />
          <Statistic title="不一致" value={counts.mismatch} valueStyle={counts.mismatch ? { color: "#cf1322" } : undefined} />
          <Statistic title="需留意" value={counts.warning} />
          <Statistic title="讀不到文字" value={counts.no_text} />
          <Statistic title="已忽略" value={counts.ignored} />
          <Statistic title="尚未檢查" value={counts.unchecked} />
        </Space>
        <Space>
          <Link href="/documents?titleblock=mismatch">查看不一致的圖面</Link>
          <Link href="/documents?titleblock=issues">查看不一致或需留意的圖面</Link>
        </Space>
      </Space>
    </Card>
  );
}
