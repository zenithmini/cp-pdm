"use client";

import { ExclamationCircleOutlined, StopOutlined } from "@ant-design/icons";
import { Tag, Tooltip, Typography } from "antd";
import { TASK_STATUS, type TaskBrief } from "@/lib/api";

/** 工作狀態與標記：狀態、優先、卡住、圖面張數。 */
export function TaskTags({ t }: { t: TaskBrief }) {
  const s = TASK_STATUS[t.status];
  return (
    <span style={{ display: "inline-flex", flexWrap: "wrap", gap: 4 }}>
      <Tag color={s.color} style={{ marginRight: 0 }}>
        {s.label}
        {t.units > 0 && t.status !== "done" && ` ${t.units_done}/${t.units}`}
      </Tag>
      {t.blocked && (
        <Tooltip title={t.blocked}>
          <Tag color="volcano" icon={<StopOutlined />} style={{ marginRight: 0 }}>
            卡住
          </Tag>
        </Tooltip>
      )}
      {t.rework && (
        <Tooltip title={t.rework}>
          <Tag color="magenta" style={{ marginRight: 0 }}>
            業務退回
          </Tag>
        </Tooltip>
      )}
      {t.project && t.project.status !== "active" && t.status !== "done" && t.status !== "cancelled" && (
        <Tag style={{ marginRight: 0 }}>{t.project.status === "paused" ? "專案暫停" : "專案已結案"}</Tag>
      )}
      {t.priority === "high" && t.status !== "done" && t.status !== "cancelled" && <Tag style={{ marginRight: 0 }}>優先</Tag>}
    </span>
  );
}

/** 完成日與逾期。 */
export function TaskDue({ t }: { t: TaskBrief }) {
  if (t.status === "done")
    return (
      <Typography.Text type="secondary">
        {t.done_on} 完成{t.late && "（逾期）"}
      </Typography.Text>
    );
  if (t.overdue)
    return (
      <span style={{ whiteSpace: "nowrap" }}>
        {t.due_date}{" "}
        <Tag color="red" icon={<ExclamationCircleOutlined />} style={{ marginRight: 0 }}>
          逾期 {t.overdue_days} 天
        </Tag>
      </span>
    );
  return (
    <Typography.Text type={t.days_left != null && t.days_left <= 3 ? undefined : "secondary"} style={{ whiteSpace: "nowrap" }}>
      {t.due_date ?? "未定完成日"}
      {t.days_left != null && t.days_left <= 7 && `（${t.days_left === 0 ? "今天" : `${t.days_left} 天後`}）`}
    </Typography.Text>
  );
}
