"use client";

import { App, Button, Card, Col, Drawer, Empty, List, Row, Space, Spin, Statistic, Tag, Typography } from "antd";
import { useCallback, useEffect, useState } from "react";
import ChatAnswer from "@/components/ai/ChatAnswer";
import { api, type ChatStats } from "@/lib/api";

/** 主管看的 AI 使用狀況：只有次數，內容只有同仁主動回報的。 */
export default function ChatStatsDrawer({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { message } = App.useApp();
  const [data, setData] = useState<ChatStats | null>(null);
  const load = useCallback(() => {
    api<ChatStats>("/api/ai/chat/stats").then(setData).catch((e) => message.error((e as Error).message));
  }, [message]);
  useEffect(() => {
    if (open) load();
  }, [open, load]);
  return (
    <Drawer title="AI 使用狀況與回報" open={open} onClose={onClose} width="min(720px, 100vw)">
      {!data ? <Spin /> : (
        <Space direction="vertical" size={16} style={{ width: "100%" }}>
          <Typography.Text type="secondary">最近 {data.days} 天。只統計次數，看不到同仁問了什麼；下方是同仁主動回報的題目。</Typography.Text>
          <Row gutter={[12, 12]}>
            {([["提問", data.questions], ["找不到資料", data.not_found], ["有幫助", data.good], ["不正確", data.bad], ["回答失敗", data.errors], ["使用雲端", data.cloud]] as const).map(([k, v]) => (
              <Col xs={12} sm={8} key={k}><Card size="small"><Statistic title={k} value={v} /></Card></Col>
            ))}
          </Row>
          <List
            header={<b>回報</b>}
            dataSource={data.reports}
            locale={{ emptyText: <Empty description="沒有回報" /> }}
            renderItem={(r) => (
              <List.Item
                data-testid="chat-report-item"
                extra={
                  <Button size="small" onClick={() => api(`/api/ai/chat/reports/${r.id}`, { method: "PUT", json: { done: !r.done } }).then(load).catch((e) => message.error((e as Error).message))}>
                    {r.done ? "改回待處理" : "標成已處理"}
                  </Button>
                }
              >
                <Space direction="vertical" style={{ width: "100%" }}>
                  <Space wrap>
                    <Tag color={r.done ? "green" : "orange"}>{r.done ? "已處理" : "待處理"}</Tag>
                    <Typography.Text type="secondary">{r.user}・{new Date(r.reported_at).toLocaleString("zh-TW")}</Typography.Text>
                  </Space>
                  <Typography.Text strong>{r.question}</Typography.Text>
                  {r.note && <Typography.Text type="danger">{r.note}</Typography.Text>}
                  {r.hidden ? <Typography.Text type="secondary">回答用到「{r.hidden}」的資料，你沒有查看權限</Typography.Text> : <ChatAnswer text={r.answer} sources={r.sources} checks={r.checks} />}
                </Space>
              </List.Item>
            )}
          />
        </Space>
      )}
    </Drawer>
  );
}
