"use client";

import { Progress, Table, Typography } from "antd";
import { TaskActions } from "@/components/TaskDrawer";
import { TaskDue, TaskTags } from "@/components/TaskTags";
import type { WorkTask } from "@/lib/api";

/** 工作清單（電腦版表格）：點一列開啟詳細內容。 */
export default function TaskTable({
  rows,
  onOpen,
  onDone,
  showProject = false,
  empty = "沒有工作",
}: {
  rows: WorkTask[];
  onOpen: (id: number) => void;
  onDone: () => void;
  showProject?: boolean;
  empty?: string;
}) {
  return (
    <Table<WorkTask>
      rowKey="id"
      size="small"
      dataSource={rows}
      pagination={{ pageSize: 50, hideOnSinglePage: true }}
      locale={{ emptyText: empty }}
      scroll={{ x: 1000 }}
      onRow={(t) => ({ onClick: () => onOpen(t.id), style: { cursor: "pointer" } })}
      columns={[
        {
          title: "工作",
          width: 200,
          render: (_, t) => (
            <div>
              <Typography.Link>{t.title}</Typography.Link>
              {t.waiting_for.length > 0 && (
                <div>
                  <Typography.Text type="warning" style={{ fontSize: 12 }}>
                    等待：{t.waiting_for.join("、")}
                  </Typography.Text>
                </div>
              )}
            </div>
          ),
        },
        ...(showProject
          ? [{ title: "專案", width: 95, render: (_: unknown, t: WorkTask) => t.project?.code ?? "—" }]
          : []),
        { title: "階段", dataIndex: "stage", width: 85, render: (v: string) => v || "—" },
        { title: "負責人", width: 80, render: (_, t) => t.owner.display_name },
        { title: "狀態", width: 145, render: (_, t) => <TaskTags t={t} /> },
        { title: "完成日", width: 185, render: (_, t) => <TaskDue t={t} /> },
        {
          title: "圖面",
          width: 80,
          render: (_, t) =>
            t.units ? <Progress size="small" percent={Math.round(t.progress * 100)} format={() => `${t.units_done}/${t.units}`} /> : "—",
        },
        { title: "", width: 175, fixed: "right" as const, render: (_, t) => <TaskActions t={t} onDone={onDone} /> },
      ]}
    />
  );
}
