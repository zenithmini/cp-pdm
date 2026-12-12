"use client";

import { App, Button, Dropdown, Input, Space, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useState } from "react";
import { ExtendModal, LendModal, MarkModal } from "@/components/PaperCopyModals";
import { api, PAPER_KIND, PAPER_REASON, PAPER_STATUS, type PaperCopyBrief } from "@/lib/api";

function dueCell(c: PaperCopyBrief) {
  if (c.loan)
    return (
      <Typography.Text type={c.loan.overdue ? "danger" : undefined}>
        {c.loan.borrower} 借，{c.loan.due_on} 還
      </Typography.Text>
    );
  if (c.status === "recall" && c.recall_due)
    return <Typography.Text type={c.overdue === "recall" ? "danger" : undefined}>回收期限 {c.recall_due}</Typography.Text>;
  if (c.returned_at) return <Typography.Text type="secondary">{c.returned_at.slice(0, 10)} {c.returned_by}</Typography.Text>;
  return <Typography.Text type="secondary">—</Typography.Text>;
}

/** 紙本清單（紙本圖頁與文件頁共用）：狀態、回收、借閱與處理。 */
export default function PaperCopyTable({
  rows,
  loading,
  editable,
  showDocument = true,
  selectable = false,
  loanDays = 7,
  onChanged,
  pagination,
}: {
  rows: PaperCopyBrief[];
  loading?: boolean;
  editable: boolean;
  showDocument?: boolean;
  selectable?: boolean;
  loanDays?: number;
  onChanged: () => void;
  pagination?: { current: number; total: number; onChange: (p: number) => void };
}) {
  const { message, modal } = App.useApp();
  const [selected, setSelected] = useState<number[]>([]);
  const [marking, setMarking] = useState<PaperCopyBrief[]>([]);
  const [lending, setLending] = useState<PaperCopyBrief | null>(null);
  const [extending, setExtending] = useState<PaperCopyBrief | null>(null);

  const done = () => {
    setMarking([]);
    setLending(null);
    setExtending(null);
    setSelected([]);
    onChanged();
  };

  async function receive(c: PaperCopyBrief) {
    try {
      await api(`/api/paper-loans/${c.loan!.id}/return`, { method: "POST", json: {} });
      message.success("已登記歸還");
      done();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  function cancel(c: PaperCopyBrief) {
    let reason = "";
    modal.confirm({
      title: `作廢登記 ${c.number}？`,
      content: <Input.TextArea rows={2} placeholder="作廢原因，例如：重複登記" onChange={(e) => (reason = e.target.value)} />,
      okText: "作廢",
      okButtonProps: { danger: true },
      onOk: async () => {
        try {
          await api(`/api/paper-copies/${c.id}/cancel`, { method: "POST", json: { reason } });
          done();
        } catch (e) {
          message.error((e as Error).message);
          throw e;
        }
      },
    });
  }

  function actions(c: PaperCopyBrief) {
    if (!editable || (c.status !== "active" && c.status !== "recall")) return null;
    const buttons: React.ReactNode[] = [];
    if (c.loan) {
      buttons.push(
        <Button key="ret" size="small" type="primary" onClick={() => receive(c)}>
          登記歸還
        </Button>,
        <Button key="ext" size="small" onClick={() => setExtending(c)}>
          延期
        </Button>,
      );
    } else {
      if (c.kind === "master" && c.status === "active")
        buttons.push(
          <Button key="lend" size="small" onClick={() => setLending(c)}>
            借出
          </Button>,
        );
      buttons.push(
        <Button key="mark" size="small" type={c.status === "recall" ? "primary" : "default"} onClick={() => setMarking([c])}>
          回收結果
        </Button>,
      );
    }
    return (
      <Space size={4} onClick={(e) => e.stopPropagation()}>
        {buttons}
        {!c.loan && (
          <Dropdown menu={{ items: [{ key: "cancel", label: "作廢登記", danger: true, onClick: () => cancel(c) }] }}>
            <Button size="small" type="text">
              …
            </Button>
          </Dropdown>
        )}
      </Space>
    );
  }

  const markable = rows.filter((c) => selected.includes(c.id));
  return (
    <>
      {selectable && editable && (
        <Space style={{ marginBottom: 8 }}>
          <Button disabled={!markable.length} onClick={() => setMarking(markable)} data-testid="paper-bulk-mark">
            登記勾選的回收結果（{markable.length}）
          </Button>
        </Space>
      )}
      <Table<PaperCopyBrief>
        rowKey="id"
        size="small"
        loading={loading}
        dataSource={rows}
        scroll={{ x: showDocument ? 1080 : 890 }}
        locale={{ emptyText: "沒有紙本登記" }}
        pagination={
          pagination ? { current: pagination.current, pageSize: 50, total: pagination.total, onChange: pagination.onChange, hideOnSinglePage: true } : false
        }
        rowSelection={
          selectable && editable
            ? {
                selectedRowKeys: selected,
                onChange: (keys) => setSelected(keys as number[]),
                getCheckboxProps: (c) => ({ disabled: !!c.loan || (c.status !== "active" && c.status !== "recall") }),
              }
            : undefined
        }
        columns={[
          { title: "編號", dataIndex: "number", width: 90, render: (v: string) => <span style={{ whiteSpace: "nowrap" }}>{v}</span> },
          ...(showDocument
            ? [
                {
                  title: "圖號／名稱",
                  width: 190,
                  render: (_: unknown, c: PaperCopyBrief) => (
                    <div>
                      <Link href={`/documents/${c.document.id}?tab=paper`}>{c.document.number}</Link>
                      <div>
                        <Typography.Text type="secondary" ellipsis style={{ maxWidth: 170 }}>
                          {c.document.title}
                        </Typography.Text>
                      </div>
                    </div>
                  ),
                },
              ]
            : []),
          {
            title: "版次",
            width: 96,
            render: (_, c) => (
              <Space size={4}>
                {c.revision}
                {c.latest_revision && c.latest_revision !== c.revision && <Tag color="purple">最新 {c.latest_revision}</Tag>}
              </Space>
            ),
          },
          {
            title: "持有者",
            width: 210,
            render: (_, c) => (
              <div>
                <div>
                  {c.holder_name} <Typography.Text type="secondary">×{c.copies} 份</Typography.Text>
                </div>
                <Space size={6} wrap>
                  {c.transmittal ? <Link href={`/transmittals/${c.transmittal.id}`}>{c.transmittal.number}</Link> : <Tag style={{ marginInlineEnd: 0 }}>{PAPER_KIND[c.kind]}</Tag>}
                  {c.location && <Typography.Text type="secondary">{c.location}</Typography.Text>}
                </Space>
              </div>
            ),
          },
          {
            title: "狀態",
            width: 140,
            render: (_, c) => (
              <Space size={4} wrap>
                <Tag color={PAPER_STATUS[c.status].color}>{PAPER_STATUS[c.status].label}</Tag>
                {c.status === "recall" && c.recall_reason && c.recall_reason !== "superseded" && <Tag>{PAPER_REASON[c.recall_reason]}</Tag>}
                {c.overdue === "recall" && <Tag color="red">回收逾期</Tag>}
                {c.loan && <Tag color={c.loan.overdue ? "red" : "cyan"}>{c.loan.overdue ? "借閱逾期" : "借出中"}</Tag>}
              </Space>
            ),
          },
          { title: "期限／結果", width: 150, render: (_, c) => dueCell(c) },
          { title: "", width: 180, fixed: "right" as const, render: (_, c) => actions(c) },
        ]}
      />
      <MarkModal copies={marking} onClose={() => setMarking([])} onDone={done} />
      <LendModal copy={lending} loanDays={loanDays} onClose={() => setLending(null)} onDone={done} />
      <ExtendModal copy={extending} onClose={() => setExtending(null)} onDone={done} />
    </>
  );
}
