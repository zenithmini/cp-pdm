"use client";

import { App, Button, Input, Popover, Space, Tag, Tooltip, Typography } from "antd";
import dayjs from "dayjs";
import { useState } from "react";
import { api, type Retrofit } from "@/lib/api";

const COLOR = { pending: "orange", done: "green", not_needed: "default" } as const;

/** 改裝紀錄的狀態與操作：標示已改裝、不需改裝（要寫原因）、改回待改裝。 */
export default function RetrofitActions({
  retrofit,
  editable,
  testId,
  onDone,
}: {
  retrofit: Retrofit | null;
  editable: boolean;
  testId: string;
  onDone: () => void;
}) {
  const { message } = App.useApp();
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const [open, setOpen] = useState(false);

  if (!retrofit) return <Typography.Text type="secondary">—</Typography.Text>;

  async function set(status: Retrofit["status"], n = "") {
    if (!retrofit) return;
    setBusy(true);
    try {
      await api(`/api/machines/retrofits/${retrofit.id}`, { method: "POST", json: { status, note: n } });
      message.success(status === "done" ? "已標示改裝完成" : status === "not_needed" ? "已標示不需改裝" : "已改回待改裝");
      setOpen(false);
      setNote("");
      onDone();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const tag = (
    <Tooltip
      title={
        retrofit.done_at
          ? `${retrofit.done_by ?? ""} ${dayjs(retrofit.done_at).format("YYYY-MM-DD")}${retrofit.note ? `：${retrofit.note}` : ""}`
          : retrofit.note || undefined
      }
    >
      <Tag color={COLOR[retrofit.status]} data-testid={`${testId}-status`}>
        {retrofit.status_label}
      </Tag>
    </Tooltip>
  );
  if (!editable) return tag;
  return (
    <Space size={4} wrap>
      {tag}
      {retrofit.status === "pending" ? (
        <>
          <Button size="small" type="link" loading={busy} onClick={() => set("done")} data-testid={`${testId}-done`}>
            已改裝
          </Button>
          <Popover
            trigger="click"
            open={open}
            onOpenChange={setOpen}
            title="不需改裝的原因"
            content={
              <Space direction="vertical" style={{ width: 260 }}>
                <Input.TextArea rows={2} value={note} onChange={(e) => setNote(e.target.value)} placeholder="例如：客戶已停用這台機台" />
                <Button type="primary" size="small" disabled={!note.trim()} loading={busy} onClick={() => set("not_needed", note.trim())}>
                  確定
                </Button>
              </Space>
            }
          >
            <Button size="small" type="link">
              不需改裝
            </Button>
          </Popover>
        </>
      ) : (
        <Button size="small" type="link" loading={busy} onClick={() => set("pending")} data-testid={`${testId}-undo`}>
          改回待改裝
        </Button>
      )}
    </Space>
  );
}
