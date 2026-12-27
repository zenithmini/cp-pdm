"use client";

import { PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Empty, Grid, Segmented, Space, Spin, Typography } from "antd";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import TaskDrawer, { TaskActions } from "@/components/TaskDrawer";
import TaskEditModal from "@/components/TaskEditModal";
import TaskTable from "@/components/TaskTable";
import { TaskDue, TaskTags } from "@/components/TaskTags";
import { api, type TaskList, type WorkTask } from "@/lib/api";

type Scope = "mine" | "assigned" | "all";

/** 依急迫程度分段；一項工作只出現在一段。 */
const SECTIONS: { key: string; title: string; match: (t: WorkTask) => boolean }[] = [
  { key: "overdue", title: "逾期", match: (t) => t.overdue },
  { key: "blocked", title: "卡住", match: (t) => !!t.blocked },
  { key: "soon", title: "三天內到期", match: (t) => t.days_left != null && t.days_left <= 3 },
  { key: "review", title: "待審查", match: (t) => t.status === "in_review" },
  { key: "doing", title: "進行中", match: (t) => t.status === "in_progress" },
  { key: "todo", title: "未開始", match: (t) => t.status === "not_started" },
  { key: "closed", title: "最近兩週結束", match: () => true },
];
/** 專案暫停的工作先挑出來，排在未開始之後，不和要做的混在一起。 */
const PAUSED = { key: "paused", title: "專案暫停中", match: (t: WorkTask) => !!t.project && t.project.status !== "active" && t.status !== "done" && t.status !== "cancelled" };

function MobileList({ rows, onOpen, onDone }: { rows: WorkTask[]; onOpen: (id: number) => void; onDone: () => void }) {
  return (
    <Space direction="vertical" size={8} style={{ width: "100%" }}>
      {rows.map((t) => (
        <Card key={t.id} size="small" hoverable onClick={() => onOpen(t.id)}>
          <Space direction="vertical" size={6} style={{ width: "100%" }}>
            <Typography.Text strong>{t.title}</Typography.Text>
            <Typography.Text type="secondary">
              {[t.project?.code, t.stage, t.owner.display_name].filter(Boolean).join("・")}
            </Typography.Text>
            <Space wrap size={6}>
              <TaskTags t={t} />
              <TaskDue t={t} />
            </Space>
            <TaskActions t={t} onDone={onDone} size="middle" />
          </Space>
        </Card>
      ))}
    </Space>
  );
}

function Tasks() {
  const search = useSearchParams();
  const router = useRouter();
  const { message } = App.useApp();
  const wide = Grid.useBreakpoint().md;
  const [scope, setScope] = useState<Scope>("mine");
  const [data, setData] = useState<TaskList | null>(null);
  const [adding, setAdding] = useState(false);
  const openId = Number(search.get("task")) || null;
  const open = (id: number | null) => router.replace(id ? `/tasks?task=${id}` : "/tasks", { scroll: false });

  const load = useCallback(() => {
    api<TaskList>(`/api/tasks?scope=${scope}`)
      .then(setData)
      .catch((e) => message.error(e.message));
  }, [scope, message]);
  useEffect(load, [load]);

  const left = new Set(data?.items ?? []);
  const take = (s: (typeof SECTIONS)[number]) => {
    const rows = [...left].filter(s.match);
    rows.forEach((r) => left.delete(r));
    return { ...s, rows };
  };
  const paused = take(PAUSED);
  const taken = SECTIONS.map(take);
  const sections = [...taken.slice(0, -1), paused, ...taken.slice(-1)].filter((s) => s.rows.length);

  return (
    <Card
      title="我的工作"
      extra={
        <Button type="primary" icon={<PlusOutlined />} onClick={() => setAdding(true)} data-testid="task-new">
          新增工作
        </Button>
      }
    >
      <Space direction="vertical" size={16} style={{ width: "100%" }}>
        <Segmented
          value={scope}
          onChange={(v) => setScope(v as Scope)}
          options={[
            { value: "mine", label: "我負責的" },
            { value: "assigned", label: "我派出去的" },
            ...(data?.is_manager ? [{ value: "all", label: "全部" }] : []),
          ]}
        />
        {!data ? (
          <Spin />
        ) : sections.length ? (
          sections.map((s) => (
            <div key={s.key} data-testid={`sec-${s.key}`}>
              <Typography.Title level={5} style={{ color: s.key === "overdue" || s.key === "blocked" ? "#cf1322" : undefined }}>
                {s.title}（{s.rows.length}）
              </Typography.Title>
              {wide ? (
                <TaskTable rows={s.rows} onOpen={open} onDone={load} showProject />
              ) : (
                <MobileList rows={s.rows} onOpen={open} onDone={load} />
              )}
            </div>
          ))
        ) : (
          <Empty description={scope === "assigned" ? "沒有派出去的工作" : "目前沒有工作"} />
        )}
      </Space>
      <TaskEditModal editing={adding ? "new" : null} onClose={() => setAdding(false)} onSaved={load} />
      <TaskDrawer taskId={openId} onClose={() => open(null)} onChanged={load} />
    </Card>
  );
}

export default function TasksPage() {
  return (
    <Suspense>
      <Tasks />
    </Suspense>
  );
}
