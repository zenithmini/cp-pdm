"use client";

import { App, Button, Space, Table, Tag, Tooltip, Typography } from "antd";
import Link from "next/link";
import { useState } from "react";
import { DrCloseModal } from "@/components/DesignReviewModals";
import LessonFromSource from "@/components/LessonFromSource";
import { api, DR_ACTION_STATUS, DR_STAGES, type DrAction } from "@/lib/api";

/** 設計審查待辦表格：會議詳細頁、待辦清單、文件頁共用。 */
export default function DrActionTable({
  rows,
  loading,
  showReview = false,
  canEditUser = false,
  onEdit,
  onChanged,
}: {
  rows: DrAction[];
  loading?: boolean;
  showReview?: boolean;
  canEditUser?: boolean;
  onEdit?: (a: DrAction) => void;
  onChanged: () => void;
}) {
  const { message } = App.useApp();
  const [closing, setClosing] = useState<DrAction | null>(null);

  const reopen = async (a: DrAction) => {
    try {
      await api(`/api/dr-actions/${a.id}/reopen`, { method: "POST" });
      message.success(`${a.label} 已重新開啟`);
      onChanged();
    } catch (e) {
      message.error((e as Error).message);
    }
  };

  return (
    <>
      <Table<DrAction>
        rowKey="id"
        size="small"
        loading={loading}
        tableLayout="fixed"
        scroll={{ x: 1050 }}
        dataSource={rows}
        pagination={{ pageSize: 30, hideOnSinglePage: true }}
        data-testid="dr-action-table"
        columns={[
          {
            title: showReview ? "編號／會議" : "編號",
            width: showReview ? 190 : 120,
            render: (_, a) => (
              <div>
                <Link href={`/design-reviews/${a.review_id}`}>{a.label}</Link>
                {showReview && (
                  <div>
                    <Typography.Text type="secondary" style={{ fontSize: 12 }} ellipsis={{ tooltip: a.review_title }}>
                      {DR_STAGES[a.review_stage].split(" ")[0]}
                      {a.project ? `・${a.project.code}` : ""}・{a.review_title}
                    </Typography.Text>
                  </div>
                )}
              </div>
            ),
          },
          {
            title: "待辦",
            render: (_, a) => (
              <div>
                <Space size={4}>
                  {a.severity === "important" && <Tag color="red">重要</Tag>}
                  <span>{a.title}</span>
                </Space>
                {a.detail && (
                  <div>
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      {a.detail}
                    </Typography.Text>
                  </div>
                )}
                {a.resolution && (
                  <div>
                    <Typography.Text type="success" style={{ fontSize: 12 }}>
                      處理：{a.resolution}
                      {a.closed_by ? `（${a.closed_by.display_name}）` : ""}
                    </Typography.Text>
                  </div>
                )}
              </div>
            ),
          },
          {
            title: "文件",
            width: 150,
            render: (_, a) =>
              a.document ? (
                <Link href={`/documents/${a.document.id}`}>{a.document.full_number}</Link>
              ) : (
                <Typography.Text type="secondary">整個會議</Typography.Text>
              ),
          },
          { title: "負責人", width: 90, render: (_, a) => a.owner?.display_name ?? "—" },
          {
            title: "期限",
            width: 120,
            render: (_, a) =>
              !a.due_date ? (
                "—"
              ) : a.overdue_days > 0 ? (
                <Tooltip title={`逾期 ${a.overdue_days} 天`}>
                  <Typography.Text type="danger" data-testid="dr-overdue">
                    {a.due_date}（逾 {a.overdue_days} 天）
                  </Typography.Text>
                </Tooltip>
              ) : (
                a.due_date
              ),
          },
          {
            title: "狀態",
            width: 80,
            render: (_, a) => <Tag color={DR_ACTION_STATUS[a.status].color}>{DR_ACTION_STATUS[a.status].label}</Tag>,
          },
          {
            title: "",
            width: 200,
            render: (_, a) => (
              <Space size={4} wrap>
                {a.status === "open" && a.can_edit && onEdit && (
                  <Button size="small" onClick={() => onEdit(a)}>
                    編輯
                  </Button>
                )}
                {a.status === "open" && a.can_close && (
                  <Button size="small" type="primary" onClick={() => setClosing(a)} data-testid={`dr-close-${a.seq}`}>
                    結案
                  </Button>
                )}
                {a.status !== "open" && a.can_close && a.review_status !== "closed" && (
                  <Button size="small" onClick={() => reopen(a)}>
                    重新開啟
                  </Button>
                )}
                {a.status === "done" && canEditUser && <LessonFromSource sourceType="design_review" sourceId={a.id} size="small" label="轉成設計經驗" />}
              </Space>
            ),
          },
        ]}
      />
      <DrCloseModal
        action={closing}
        onClose={() => setClosing(null)}
        onSaved={() => {
          setClosing(null);
          onChanged();
        }}
      />
    </>
  );
}
