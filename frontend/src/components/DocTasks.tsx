"use client";

import { Card, Space, Typography } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { TaskDue, TaskTags } from "@/components/TaskTags";
import { api, type TaskBrief } from "@/lib/api";
import { gated } from "@/lib/session";

/** 文件頁：這份圖面屬於哪些工作（P105）。沒有時不顯示。 */
function DocTasks({ docId, refresh }: { docId: number; refresh: string }) {
  const [rows, setRows] = useState<TaskBrief[]>([]);
  useEffect(() => {
    api<TaskBrief[]>(`/api/documents/${docId}/tasks`)
      .then(setRows)
      .catch(() => setRows([]));
  }, [docId, refresh]);
  if (!rows.length) return null;
  return (
    <Card size="small" title="所屬工作" data-testid="doc-tasks">
      <Space direction="vertical" size={6} style={{ width: "100%" }}>
        {rows.map((t) => (
          <Space key={t.id} wrap>
            <Link href={`/tasks?task=${t.id}`}>{t.title}</Link>
            <TaskTags t={t} />
            <Typography.Text type="secondary">
              {t.project ? `${t.project.code}・` : ""}
              {t.owner?.display_name}
            </Typography.Text>
            <TaskDue t={t} />
          </Space>
        ))}
      </Space>
    </Card>
  );
}

export default gated("projects", DocTasks);
