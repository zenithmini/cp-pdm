"use client";

import { PlusOutlined, SnippetsOutlined } from "@ant-design/icons";
import { App, Button, Segmented, Select, Space, Spin, Typography } from "antd";
import { useCallback, useEffect, useMemo, useState } from "react";
import TaskDrawer from "@/components/TaskDrawer";
import TaskEditModal from "@/components/TaskEditModal";
import TaskTable from "@/components/TaskTable";
import { ApplyTemplateModal } from "@/components/TaskTemplates";
import { api, type Project, type TaskList } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

/** 專案頁「工作」分頁（P105）。 */
export default function ProjectTasks({ project }: { project: Project }) {
  const user = useCurrentUser();
  const { message } = App.useApp();
  const [data, setData] = useState<TaskList | null>(null);
  const [filter, setFilter] = useState<"open" | "attention" | "all">("open");
  const [owner, setOwner] = useState<number>();
  const [adding, setAdding] = useState(false);
  const [template, setTemplate] = useState(false);
  const [openId, setOpenId] = useState<number | null>(null);

  const load = useCallback(() => {
    api<TaskList>(`/api/tasks?project_id=${project.id}`)
      .then(setData)
      .catch((e) => message.error(e.message));
  }, [project.id, message]);
  useEffect(load, [load]);

  const owners = useMemo(() => [...new Map((data?.items ?? []).map((t) => [t.owner.id, t.owner.display_name])).entries()], [data]);
  if (!data) return <Spin />;
  const closed = (s: string) => s === "done" || s === "cancelled";
  const rows = data.items.filter(
    (t) => (filter === "all" || (filter === "open" ? !closed(t.status) : t.overdue || !!t.blocked)) && (!owner || t.owner.id === owner),
  );
  const n = (f: (t: TaskList["items"][number]) => boolean) => data.items.filter(f).length;

  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }}>
      <Space wrap>
        <Segmented
          value={filter}
          onChange={(v) => setFilter(v as typeof filter)}
          options={[
            { value: "open", label: `未完成 ${n((t) => !closed(t.status))}` },
            { value: "attention", label: `逾期或卡住 ${n((t) => t.overdue || !!t.blocked)}` },
            { value: "all", label: `全部 ${data.items.length}` },
          ]}
        />
        <Select
          allowClear
          placeholder="負責人"
          style={{ width: 140 }}
          value={owner}
          onChange={setOwner}
          options={owners.map(([value, label]) => ({ value, label }))}
        />
        {canEdit(user) && project.status !== "closed" && (
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setAdding(true)} data-testid="task-new">
            新增工作
          </Button>
        )}
        {data.can_assign && project.status !== "closed" && (
          <Button icon={<SnippetsOutlined />} onClick={() => setTemplate(true)} data-testid="tpl-open">
            帶入工作範本
          </Button>
        )}
        {!data.can_assign && canEdit(user) && project.status !== "closed" && (
          <Typography.Text type="secondary">派工給別人請找主管{project.owner_name ? `或專案負責人 ${project.owner_name}` : ""}</Typography.Text>
        )}
      </Space>
      <TaskTable
        rows={rows}
        onOpen={setOpenId}
        onDone={load}
        empty={data.items.length ? "沒有符合條件的工作" : data.can_assign ? "還沒有工作，可以用「帶入工作範本」一次建立" : "還沒有工作"}
      />
      <TaskEditModal editing={adding ? "new" : null} projectId={project.id} onClose={() => setAdding(false)} onSaved={load} />
      <ApplyTemplateModal project={project} existing={data.items} open={template} onClose={() => setTemplate(false)} onDone={load} />
      <TaskDrawer taskId={openId} onClose={() => setOpenId(null)} onChanged={load} />
    </Space>
  );
}
