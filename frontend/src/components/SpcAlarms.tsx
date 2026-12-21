"use client";

import { WarningOutlined } from "@ant-design/icons";
import { App, Button, Input, Modal, Space, Table, Tag, Typography } from "antd";
import type { ButtonProps } from "antd";
import Link from "next/link";
import { useState } from "react";
import QualityFromSource from "@/components/QualityFromSource";
import { fmt } from "@/components/Spc";
import { api, type SpcAlarm } from "@/lib/api";

const STATUS_COLOR: Record<SpcAlarm["status"], string> = { open: "red", acknowledged: "gold", closed: "default" };

/** SPC 異常清單（P80）：確認、結案、一鍵開品質異常單。 */
export default function SpcAlarms({
  rows,
  loading,
  canHandle,
  showCharacteristic = false,
  onChanged,
}: {
  rows: SpcAlarm[];
  loading?: boolean;
  canHandle: (a: SpcAlarm) => boolean;
  showCharacteristic?: boolean;
  onChanged: () => void;
}) {
  const { message } = App.useApp();
  const [act, setAct] = useState<{ a: SpcAlarm; kind: "ack" | "close" } | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit() {
    if (!act) return;
    setBusy(true);
    try {
      await api(`/api/spc/alarms/${act.a.id}/${act.kind}`, { method: "POST", json: { note } });
      message.success(act.kind === "ack" ? "已確認" : "已結案");
      setAct(null);
      setNote("");
      onChanged();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <Table<SpcAlarm>
        rowKey="id"
        size="small"
        loading={loading}
        dataSource={rows}
        pagination={{ pageSize: 20, hideOnSinglePage: true }}
        locale={{ emptyText: "沒有異常" }}
        data-testid="spc-alarms"
        columns={[
          { title: "發生日", dataIndex: "detected_on", width: 100 },
          ...(showCharacteristic
            ? [
                {
                  title: "管制項目",
                  render: (_: unknown, a: SpcAlarm) => (
                    <Link href={`/spc/${a.characteristic.id}`}>
                      {a.characteristic.number} {a.characteristic.name}
                    </Link>
                  ),
                },
              ]
            : []),
          {
            title: "判異規則",
            render: (_: unknown, a: SpcAlarm) => (
              <Space size={4}>
                <WarningOutlined style={{ color: a.status === "closed" ? "#98a2b3" : "#d92d20" }} />
                {a.rule_label}
              </Space>
            ),
          },
          { title: "點", dataIndex: "point_label", width: 150, ellipsis: true },
          { title: "值", width: 90, align: "right" as const, render: (_: unknown, a: SpcAlarm) => (a.rule === "r8" ? "" : fmt(a.value, 6)) },
          { title: "狀態", width: 80, render: (_: unknown, a: SpcAlarm) => <Tag color={STATUS_COLOR[a.status]}>{a.status_label}</Tag> },
          {
            title: "說明",
            render: (_: unknown, a: SpcAlarm) => (
              <Typography.Text type="secondary" style={{ whiteSpace: "pre-line", fontSize: 12 }}>
                {a.note}
                {a.by ? `（${a.by}）` : ""}
              </Typography.Text>
            ),
          },
          {
            title: "處理",
            width: 260,
            render: (_: unknown, a: SpcAlarm) => (
              <Space size={4} wrap>
                {a.quality_issue ? (
                  <Link href={`/quality/${a.quality_issue.id}`}>
                    <Tag color="orange">品質異常 {a.quality_issue.number}</Tag>
                  </Link>
                ) : (
                  a.status !== "closed" && <QualityFromSource sourceType="spc_alarm" sourceId={a.id} size="small" />
                )}
                {canHandle(a) && a.status === "open" && (
                  <Button size="small" onClick={() => setAct({ a, kind: "ack" })} data-testid="spc-alarm-ack">
                    確認
                  </Button>
                )}
                {canHandle(a) && a.status !== "closed" && (
                  <Button size="small" onClick={() => setAct({ a, kind: "close" })} data-testid="spc-alarm-close">
                    結案
                  </Button>
                )}
              </Space>
            ),
          },
        ]}
      />
      <Modal
        title={act?.kind === "ack" ? "確認異常" : "異常結案"}
        open={!!act}
        onCancel={() => setAct(null)}
        onOk={submit}
        okButtonProps={{ loading: busy, disabled: act?.a.status === "open" && !note.trim(), "data-testid": "spc-alarm-submit" } as ButtonProps}
        destroyOnClose
      >
        {act && (
          <Space direction="vertical" style={{ width: "100%" }}>
            <Typography.Text>
              {act.a.rule_label}：{act.a.point_label}
            </Typography.Text>
            <Input.TextArea
              rows={3}
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder={act.kind === "ack" ? "原因與處置（必填），例如：刀具磨耗已更換、量測失誤已重測" : "結案說明"}
              data-testid="spc-alarm-note"
            />
          </Space>
        )}
      </Modal>
    </>
  );
}
