"use client";

import { MessageOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Grid, List, Popconfirm, QRCode, Space, Steps, Switch, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { KIND_HINT, type LineCode, type LineKind, type LineMe } from "@/lib/line";

/** 我的帳號的「LINE 通知」：綁定、選擇要收哪些、解除綁定。沒有啟用或職務用不到時不顯示。 */
export default function LineCard() {
  const { message } = App.useApp();
  const [me, setMe] = useState<LineMe | null>(null);
  const [code, setCode] = useState<LineCode | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => api<LineMe>("/api/line/me").then(setMe), []);
  useEffect(() => {
    load().catch(() => setMe(null));
  }, [load]);

  // 等手機送出綁定碼
  useEffect(() => {
    if (!code) return;
    const timer = setInterval(async () => {
      if (new Date(code.expires_at).getTime() < Date.now()) {
        setCode(null);
        message.warning("綁定碼已過期，請重新產生");
        return;
      }
      const now = await api<LineMe>("/api/line/me").catch(() => null);
      if (now?.bound) {
        setMe(now);
        setCode(null);
        message.success("LINE 綁定完成");
      }
    }, 3000);
    return () => clearInterval(timer);
  }, [code, message]);

  if (!me || (!me.available && !me.bound)) return null;

  async function run(job: () => Promise<void>) {
    setBusy(true);
    try {
      await job();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const start = () => run(async () => setCode(await api<LineCode>("/api/line/me/code", { method: "POST" })));
  const unbind = () =>
    run(async () => {
      setMe(await api<LineMe>("/api/line/me", { method: "DELETE" }));
      message.success("已解除綁定");
    });
  const toggle = (key: LineKind, on: boolean) =>
    run(async () => {
      const muted = me.kinds.filter((k) => (k.key === key ? !on : !k.on)).map((k) => k.key);
      setMe(await api<LineMe>("/api/line/me", { method: "PUT", json: { muted } }));
    });

  return (
    <Card
      title="LINE 通知"
      data-testid="line-card"
      extra={
        me.bound && (
          <Popconfirm title="解除 LINE 綁定？" description="解除後不會再收到 LINE 通知，PDM 內的通知照常。" okText="解除綁定" cancelText="先不要" onConfirm={unbind}>
            <Button size="small" disabled={busy}>
              解除綁定
            </Button>
          </Popconfirm>
        )
      }
    >
      {me.bound ? (
        <>
          <Typography.Paragraph type="secondary">
            已綁定「{me.bot_name}」。{me.quiet_from} 之後與假日的變動，會併入下一個工作日 {me.digest_time} 的彙整。
            <Link href="/help?a=line-notify">在 LINE 怎麼查？</Link>
          </Typography.Paragraph>
          <List
            dataSource={me.kinds}
            rowKey="key"
            renderItem={(k) => (
              <List.Item
                extra={<Switch checked={k.on} disabled={busy} onChange={(on) => toggle(k.key, on)} aria-label={k.label} data-testid={`line-kind-${k.key}`} />}
              >
                <List.Item.Meta title={k.key === "digest" ? `每天早上 ${me.digest_time} 彙整` : k.label} description={KIND_HINT[k.key]} />
              </List.Item>
            )}
          />
        </>
      ) : code ? (
        <Bind code={code} onCancel={() => setCode(null)} />
      ) : (
        <Space direction="vertical">
          <Typography.Text>需求單、訂單、詢價與客戶機台有變動時，在 LINE 通知你，也可以在 LINE 查進度。手機不用連到公司網路。</Typography.Text>
          <Button type="primary" icon={<MessageOutlined />} onClick={start} loading={busy}>
            綁定 LINE
          </Button>
        </Space>
      )}
    </Card>
  );
}

function Bind({ code, onCancel }: { code: LineCode; onCancel: () => void }) {
  const wide = Grid.useBreakpoint().md;
  const until = new Date(code.expires_at).toLocaleTimeString("zh-TW", { hour: "2-digit", minute: "2-digit", hour12: false });
  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Space size={24} align="start" wrap>
        {wide && <QRCode value={code.url} size={184} errorLevel="M" data-testid="line-qr" />}
        <Steps
          direction="vertical"
          size="small"
          current={-1}
          style={{ maxWidth: 320 }}
          items={[
            wide
              ? { title: "用手機掃描 QR 碼", description: `會開啟 LINE 官方帳號「${code.bot_name}」` }
              : {
                  title: "開啟 LINE",
                  description: (
                    <Button type="primary" href={code.url} target="_blank" rel="noreferrer">
                      在 LINE 開啟「{code.bot_name}」
                    </Button>
                  ),
                },
            { title: "按傳送", description: "綁定碼已經填在輸入框，直接送出" },
            { title: "完成", description: "LINE 回覆「綁定完成」後，這裡會自動更新" },
          ]}
        />
      </Space>
      <Alert
        type="info"
        message={`沒有自動帶出文字時，先加官方帳號 ${code.bot_id} 為好友，再傳送：`}
        description={
          <Typography.Text strong copyable={{ text: `綁定 ${code.code}` }} style={{ fontSize: 18 }} data-testid="line-code">
            綁定 {code.code}
          </Typography.Text>
        }
      />
      <Space>
        <Button onClick={onCancel}>取消</Button>
        <Typography.Text type="secondary">{until} 前有效，只能用一次</Typography.Text>
      </Space>
    </Space>
  );
}
