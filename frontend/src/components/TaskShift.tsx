"use client";

import { Alert, Button, Input, Modal, Table, Typography } from "antd";
import { useCallback, useRef, useState, type ReactNode } from "react";
import { api, type TaskShift } from "@/lib/api";

type Mode = "only" | "cascade";
interface Ask {
  title: string;
  plan: TaskShift;
}

const range = (s: string | null, d: string | null) => (s ? `${s} ～ ${d ?? "—"}` : (d ?? "—"));

/**
 * 改工作日期：先試算後續工作，有影響時請使用者選「一起順延」或「只改這一項」。
 * 回傳 false 表示取消，沒有任何變更。
 */
export function useReschedule(): [(t: { id: number; title: string }, start: string | null, due: string | null) => Promise<boolean>, ReactNode] {
  const [ask, setAsk] = useState<Ask | null>(null);
  const [reason, setReason] = useState("");
  const reasonRef = useRef("");
  reasonRef.current = reason;
  const answer = useRef<(m: Mode | null) => void>();

  const run = useCallback(async (t: { id: number; title: string }, start: string | null, due: string | null) => {
    const body = { start_date: start, due_date: due };
    const plan = await api<TaskShift>(`/api/tasks/${t.id}/reschedule`, { method: "POST", json: body });
    let mode: Mode | null = "only";
    let why = "";
    if (plan.affected.length) {
      setReason("");
      setAsk({ title: t.title, plan });
      mode = await new Promise<Mode | null>((resolve) => {
        answer.current = resolve;
      });
      why = reasonRef.current;
      setAsk(null);
    }
    if (!mode) return false;
    await api(`/api/tasks/${t.id}/reschedule`, { method: "POST", json: { ...body, mode, reason: why } });
    return true;
  }, []);

  const node = (
    <Modal
      open={!!ask}
      title={`後續有 ${ask?.plan.affected.length ?? 0} 項工作受影響`}
      width={780}
      onCancel={() => answer.current?.(null)}
      footer={[
        <Button key="c" onClick={() => answer.current?.(null)}>
          取消
        </Button>,
        <Button key="o" onClick={() => answer.current?.("only")} data-testid="shift-only">
          只改這一項
        </Button>,
        <Button key="a" type="primary" disabled={!ask?.plan.can_cascade} onClick={() => answer.current?.("cascade")} data-testid="shift-cascade">
          一起順延
        </Button>,
      ]}
    >
      <Typography.Paragraph>「{ask?.title}」改日期後，下列工作會在它完成前就開始。建議日期依工作天往後推，會跳過週末與國定假日。</Typography.Paragraph>
      {ask && !ask.plan.can_cascade && (
        <Alert type="info" showIcon style={{ marginBottom: 12 }} message="後續工作由別人安排，只能先改這一項，再請主管或專案負責人調整。" />
      )}
      <Table
        rowKey="id"
        size="small"
        pagination={false}
        scroll={{ x: 640, y: 320 }}
        dataSource={ask?.plan.affected ?? []}
        columns={[
          { title: "工作", dataIndex: "title" },
          { title: "負責人", width: 90, render: (_, r) => r.owner.display_name },
          { title: "原日期", width: 215, render: (_, r) => range(r.start_date, r.due_date) },
          { title: "建議日期", width: 215, render: (_, r) => <b>{range(r.new_start, r.new_due)}</b> },
        ]}
      />
      <Input style={{ marginTop: 12 }} value={reason} onChange={(e) => setReason(e.target.value)} maxLength={500} placeholder="原因（選填，會通知負責人）" />
    </Modal>
  );
  return [run, node];
}
