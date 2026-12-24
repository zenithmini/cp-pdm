"use client";

import { BellOutlined } from "@ant-design/icons";
import { Badge, Button, Empty, List, Popover, Typography } from "antd";
import dayjs from "dayjs";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { api, type Notification } from "@/lib/api";

const POLL_MS = 60_000;

/** 頁首的通知鈴鐺：每 60 秒更新未讀數，點開列出最近通知。 */
export default function NotificationBell({ onChange }: { onChange?: () => void }) {
  const router = useRouter();
  const [unread, setUnread] = useState(0);
  const [items, setItems] = useState<Notification[]>([]);
  const [open, setOpen] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const r = await api<{ count: number }>("/api/notifications/unread-count");
      setUnread(r.count);
    } catch {
      /* 離線時略過 */
    }
  }, []);

  useEffect(() => {
    refresh();
    const t = setInterval(refresh, POLL_MS);
    return () => clearInterval(t);
  }, [refresh]);

  async function loadList() {
    const page = await api<{ unread: number; items: Notification[] }>("/api/notifications?limit=20");
    setItems(page.items);
    setUnread(page.unread);
  }

  async function openItem(n: Notification) {
    if (!n.read_at) await api(`/api/notifications/${n.id}/read`, { method: "POST" });
    setOpen(false);
    refresh();
    onChange?.();
    if (n.link) router.push(n.link);
  }

  async function readAll() {
    await api("/api/notifications/read-all", { method: "POST" });
    await loadList();
    onChange?.();
  }

  return (
    <Popover
      open={open}
      onOpenChange={(v) => {
        setOpen(v);
        if (v) loadList();
      }}
      trigger="click"
      placement="bottomRight"
      title={
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <span>通知</span>
          {unread > 0 && (
            <Button size="small" type="link" onClick={readAll}>
              全部標為已讀
            </Button>
          )}
        </div>
      }
      content={
        <div style={{ width: 360, maxHeight: 420, overflowY: "auto" }}>
          {items.length === 0 ? (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="沒有通知" />
          ) : (
            <List
              size="small"
              dataSource={items}
              renderItem={(n) => (
                <List.Item
                  onClick={() => openItem(n)}
                  style={{ cursor: "pointer", background: n.read_at ? undefined : "var(--cp-tint)", paddingInline: 8 }}
                >
                  <List.Item.Meta
                    title={<Typography.Text strong={!n.read_at}>{n.title}</Typography.Text>}
                    description={
                      <>
                        <Typography.Paragraph type="secondary" ellipsis={{ rows: 2 }} style={{ marginBottom: 0, fontSize: 12, whiteSpace: "pre-line" }}>
                          {n.body}
                        </Typography.Paragraph>
                        <Typography.Text type="secondary" style={{ fontSize: 11 }}>
                          {dayjs(n.created_at).format("MM-DD HH:mm")}
                        </Typography.Text>
                      </>
                    }
                  />
                </List.Item>
              )}
            />
          )}
        </div>
      }
    >
      <Badge count={unread} size="small" offset={[-4, 4]}>
        <Button type="text" icon={<BellOutlined style={{ fontSize: 18 }} />} aria-label="通知" />
      </Badge>
    </Popover>
  );
}
