"use client";

import { AimOutlined, CaretDownOutlined, CaretRightOutlined, FlagOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Radio, Space, Spin, Switch, Tag, Tooltip, Typography } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import DeliverableEditModal from "@/components/DeliverableEditModal";
import MilestoneModal from "@/components/MilestoneModal";
import TaskDrawer from "@/components/TaskDrawer";
import { useReschedule } from "@/components/TaskShift";
import WorkloadTable, { type WorkloadCell } from "@/components/WorkloadTable";
import {
  api,
  DELIVERABLE_STATUS,
  TASK_STATUS,
  type Deliverable,
  type DeliverableStatus,
  type Schedule,
  type ScheduleTask,
  type TaskStatus,
  type User,
  type Workload,
} from "@/lib/api";

/** 長條顏色依狀態；左欄與圖例一定有文字，不只靠顏色。 */
const BAR: Record<DeliverableStatus | TaskStatus, string> = {
  not_started: "#a3a3a3",
  in_work: "#257de0",
  in_progress: "#257de0",
  cancelled: "#d9d9d9",
  in_review: "#f47230",
  done: "#00b894",
  waived: "#d9d9d9",
};
const RED = "#cf1322";
const LABEL_W = 320;
const ROW_H = 34;
const ROW_PITCH = ROW_H; // 列高含底線（border-box）
const barId = (b: Bar) => (b.kind === "task" ? `bar-t${b.id}` : `bar-${b.id}`);
const PX: Record<Zoom, number> = { week: 24, month: 6 };
const fmt = (d: Dayjs) => d.format("YYYY-MM-DD");

type Zoom = "week" | "month";
type GroupBy = "milestone" | "owner";
type DragMode = "move" | "start" | "end" | "point";
/** 時程圖上的一列：工作，或交付項目（nested = 歸在上一列的工作底下）。 */
interface Bar {
  key: string;
  kind: "task" | "deliverable";
  id: number;
  title: string;
  doc_number: string;
  stage: string;
  owner: { id: number; display_name: string } | null;
  start_date: string | null;
  due_date: string | null;
  status: DeliverableStatus | TaskStatus;
  done_on: string | null;
  overdue: boolean;
  overdue_days: number;
  late: boolean;
  editable: boolean;
  nested: boolean;
  blocked: string;
  depends_on: number[];
  units: string;
  item?: Deliverable;
}
interface Drag {
  key: string;
  mode: DragMode;
  x0: number;
  start: string | null;
  due: string | null;
  days: number;
}
interface Group {
  key: string;
  name: string;
  planned: [string | null, string | null];
  derived: [string | null, string | null];
  total: number;
  done: number;
  overdue: number;
  items: Bar[];
  unassigned?: boolean;
}

function monday(d: Dayjs) {
  return d.subtract((d.day() + 6) % 7, "day");
}

const statusOf = (b: Bar) => (b.kind === "task" ? TASK_STATUS[b.status as TaskStatus] : DELIVERABLE_STATUS[b.status as DeliverableStatus]);

function taskBar(t: ScheduleTask): Bar {
  return {
    ...t,
    key: `t${t.id}`,
    kind: "task",
    doc_number: "",
    editable: t.can_edit && t.status !== "done" && t.status !== "cancelled",
    nested: false,
    depends_on: t.depends_on_ids,
    units: t.units ? `${t.units_done}/${t.units}` : "",
  };
}
function itemBarOf(d: Deliverable, editable: boolean, nested: boolean): Bar {
  return { ...d, key: `d${d.id}`, kind: "deliverable", stage: d.milestone, editable, nested, blocked: "", depends_on: [], units: "", item: d };
}

function derive(items: Bar[]): [string | null, string | null] {
  const s = items.map((i) => i.start_date ?? i.due_date).filter(Boolean) as string[];
  const e = items.map((i) => i.due_date ?? i.start_date).filter(Boolean) as string[];
  return [s.length ? s.sort()[0] : null, e.length ? e.sort().reverse()[0] : null];
}

/** 拖動中的預覽日期：依模式平移、改開始日或改預定日，並保持開始日 ≤ 預定日。 */
function preview(d: Drag): { start: string | null; due: string | null } {
  const add = (v: string | null) => (v ? fmt(dayjs(v).add(d.days, "day")) : v);
  if (d.mode === "move") return { start: add(d.start), due: add(d.due) };
  if (d.mode === "start") {
    const s = add(d.start)!;
    return { start: d.due && s > d.due ? d.due : s, due: d.due };
  }
  if (d.mode === "end") {
    const e = add(d.due)!;
    return { start: d.start, due: d.start && e < d.start ? d.start : e };
  }
  return d.due ? { start: d.start, due: add(d.due) } : { start: add(d.start), due: d.due };
}

export default function GanttChart({ projectId, editable, users }: { projectId: number; editable: boolean; users: User[] }) {
  const { message } = App.useApp();
  const [data, setData] = useState<Schedule | null>(null);
  const [workload, setWorkload] = useState<Workload | null>(null);
  const [zoom, setZoom] = useState<Zoom>("week");
  const [groupBy, setGroupBy] = useState<GroupBy>("milestone");
  const [openOnly, setOpenOnly] = useState(false);
  const [cell, setCell] = useState<WorkloadCell | null>(null);
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [openTask, setOpenTask] = useState<number | null>(null);
  const [reschedule, shiftModal] = useReschedule();
  const [editing, setEditing] = useState<Deliverable | "new" | null>(null);
  const [msOpen, setMsOpen] = useState(false);
  const [drag, setDrag] = useState<Drag | null>(null);
  const dragRef = useRef<Drag | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const scrolled = useRef(false);

  const load = useCallback(() => {
    api<Schedule>(`/api/projects/${projectId}/schedule`)
      .then(setData)
      .catch((e) => message.error(e.message));
    api<Workload>(`/api/reports/workload?project_id=${projectId}`)
      .then(setWorkload)
      .catch(() => {});
  }, [projectId, message]);
  useEffect(load, [load]);

  const px = PX[zoom];
  const axis = useMemo(() => {
    if (!data) return null;
    let start = dayjs(data.range.start).subtract(7, "day");
    let end = dayjs(data.range.end).add(21, "day");
    if (zoom === "month") {
      start = start.startOf("month");
      end = end.endOf("month").startOf("day");
    } else start = monday(start);
    return { start, days: end.diff(start, "day") + 1 };
  }, [data, zoom]);
  const x = useCallback((d: string | Dayjs) => (axis ? dayjs(d).diff(axis.start, "day") * px : 0), [axis, px]);

  const scrollToToday = useCallback(() => {
    if (scroller.current && data) scroller.current.scrollLeft = Math.max(0, x(data.today) - 160);
  }, [data, x]);
  useEffect(() => {
    if (data && !scrolled.current) {
      scrolled.current = true;
      scrollToToday();
    }
  }, [data, scrollToToday]);
  useEffect(() => {
    if (scrolled.current) scrollToToday();
  }, [zoom]);

  const groups: Group[] = useMemo(() => {
    if (!data) return [];
    const byId = new Map(data.items.map((i) => [i.id, i]));
    const taskById = new Map(data.tasks.map((t) => [t.id, t]));
    const underTask = new Set(data.tasks.flatMap((t) => t.item_ids));
    let gs: Group[];
    if (groupBy === "milestone")
      gs = data.milestones.map((m) => ({
        key: `m-${m.id ?? m.name}`,
        name: m.name,
        planned: [m.start_date, m.end_date],
        derived: [m.derived_start, m.derived_end],
        total: m.total,
        done: m.done,
        overdue: m.overdue,
        items: [
          ...m.task_ids.flatMap((id) => {
            const t = taskById.get(id);
            if (!t) return [];
            const kids = t.item_ids.map((k) => byId.get(k)).filter((d): d is Deliverable => !!d);
            return [taskBar(t), ...kids.map((d) => itemBarOf(d, editable, true))];
          }),
          ...m.item_ids
            .filter((id) => !underTask.has(id) && byId.has(id))
            .map((id) => itemBarOf(byId.get(id)!, editable, false)),
        ],
        unassigned: m.unassigned,
      }));
    else {
      const map = new Map<string, Bar[]>();
      for (const i of [...data.tasks.map(taskBar), ...data.items.map((d) => itemBarOf(d, editable, false))]) {
        const k = i.owner?.display_name ?? "";
        map.set(k, [...(map.get(k) ?? []), i]);
      }
      gs = [...map.entries()]
        .sort(([a], [b]) => (a === "" ? 1 : b === "" ? -1 : a.localeCompare(b)))
        .map(([name, items]) => {
          const counted = items.filter((i) => i.status !== "waived");
          return {
            key: `o-${name}`,
            name: name || "（未指定負責人）",
            planned: [null, null],
            derived: derive(items),
            total: counted.length,
            done: counted.filter((i) => i.status === "done").length,
            overdue: counted.filter((i) => i.overdue).length,
            items,
            unassigned: !name,
          };
        });
    }
    const filtering = openOnly || cell;
    const keep = (i: Bar) => {
      if (openOnly && (i.status === "done" || i.status === "waived")) return false;
      if (cell) {
        if (i.owner?.id !== cell.ownerId || i.status === "done" || i.status === "waived") return false;
        if (cell.week === "overdue") return i.overdue;
        if (!i.due_date) return false;
        const d = dayjs(i.due_date).diff(cell.week, "day");
        return d >= 0 && d < 7 && !i.overdue;
      }
      return true;
    };
    return gs.map((g) => ({ ...g, items: g.items.filter(keep) })).filter((g) => !filtering || g.items.length);
  }, [data, groupBy, openOnly, cell, editable]);

  // ---------------------------------------------------------------- 拖動
  const finish = useCallback(
    async (cancel: boolean) => {
      const d = dragRef.current;
      dragRef.current = null;
      setDrag(null);
      if (!d || cancel || d.days === 0 || !data) return;
      const p = preview(d);
      const old = data;
      const id = Number(d.key.slice(1));
      const isTask = d.key[0] === "t";
      const moved = { start_date: p.start, due_date: p.due };
      setData(
        isTask
          ? { ...data, tasks: data.tasks.map((t) => (t.id === id ? { ...t, ...moved } : t)) }
          : { ...data, items: data.items.map((i) => (i.id === id ? { ...i, ...moved } : i)) },
      );
      try {
        if (isTask) {
          const t = data.tasks.find((x) => x.id === id)!;
          if (!(await reschedule(t, p.start, p.due))) {
            setData(old);
            return;
          }
        } else await api(`/api/deliverables/${id}/dates`, { method: "PATCH", json: moved });
        message.success(p.start ? `已改為 ${p.start} ～ ${p.due ?? "—"}` : `預定日改為 ${p.due}`);
        load();
      } catch (e) {
        setData(old);
        message.error((e as Error).message);
      }
    },
    [data, load, message, reschedule],
  );
  useEffect(() => {
    if (!drag) return;
    const move = (e: PointerEvent) => {
      const d = dragRef.current;
      if (!d) return;
      const days = Math.round((e.clientX - d.x0) / px);
      if (days !== d.days) {
        dragRef.current = { ...d, days };
        setDrag(dragRef.current);
      }
    };
    const up = () => finish(false);
    const key = (e: KeyboardEvent) => e.key === "Escape" && finish(true);
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("keydown", key);
    return () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("keydown", key);
    };
  }, [drag, finish, px]);

  function begin(e: React.PointerEvent, i: Bar, mode: DragMode) {
    if (!i.editable || e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    dragRef.current = { key: i.key, mode, x0: e.clientX, start: i.start_date, due: i.due_date, days: 0 };
    setDrag(dragRef.current);
  }

  if (!data || !axis || !workload) return <Spin />;
  const W = axis.days * px;
  const todayX = x(data.today);

  // ---------------------------------------------------------------- 刻度
  const months: { key: string; left: number; width: number; label: string }[] = [];
  for (let m = axis.start.startOf("month"); m.isBefore(axis.start.add(axis.days, "day")); m = m.add(1, "month")) {
    const s = m.isBefore(axis.start) ? axis.start : m;
    const e = m.endOf("month").startOf("day");
    const last = axis.start.add(axis.days - 1, "day");
    const width = ((e.isAfter(last) ? last : e).diff(s, "day") + 1) * px;
    months.push({ key: m.format("YYYY-MM"), left: x(s), width, label: width > 80 ? m.format("YYYY 年 M 月") : m.format("M月") });
  }
  const weeks: Dayjs[] = [];
  for (let w = monday(axis.start); w.isBefore(axis.start.add(axis.days, "day")); w = w.add(7, "day")) if (!w.isBefore(axis.start)) weeks.push(w);
  const weekOffset = x(weeks[0] ?? axis.start);

  // ---------------------------------------------------------------- 列
  function itemBar(i: Bar) {
    const editable = i.editable;
    const active = drag?.key === i.key ? preview(drag) : null;
    const start = active ? active.start : i.start_date;
    const due = active ? active.due : i.due_date;
    const color = BAR[i.status];
    const waived = i.status === "waived";
    const outline = i.overdue ? `2px solid ${RED}` : undefined;
    const tip = (
      <div style={{ fontSize: 12 }}>
        <div>
          {i.doc_number && <b>{i.doc_number} </b>}
          {i.title}
        </div>
        <div>負責人：{i.owner?.display_name ?? "—"}</div>
        <div>
          {start ? `${start} ～ ${due ?? "—"}` : `預定日 ${due ?? "—"}`}
          {start && due && `（${dayjs(due).diff(start, "day") + 1} 天）`}
        </div>
        <div>
          狀態：{statusOf(i).label}
          {i.units && `（圖面 ${i.units}）`}
          {i.done_on && `，${i.done_on} 完成`}
          {i.overdue && `，逾期 ${i.overdue_days} 天`}
          {i.late && "（逾期完成）"}
        </div>
        {i.blocked && <div>卡住：{i.blocked}</div>}
        {editable && <div style={{ opacity: 0.75 }}>拖動可改日期，按 Esc 取消</div>}
      </div>
    );
    const end = due ?? start;
    if (!end)
      return (
        <Typography.Text type="secondary" style={{ position: "absolute", left: Math.max(4, todayX + px + 8), top: 8, fontSize: 12 }}>
          未排日期
        </Typography.Text>
      );
    const after = x(end) + px + 6;
    const doneMark = i.done_on && (
      <Tooltip title={`${i.done_on} 完成`}>
        <span className="gantt-done" style={{ left: x(i.done_on) + px / 2 - 5 }} aria-label={`${i.done_on} 完成`} />
      </Tooltip>
    );
    const tail = (
      <span style={{ position: "absolute", left: after + 4, top: 8, fontSize: 12, whiteSpace: "nowrap" }}>
        {i.overdue && <span style={{ color: RED, fontWeight: 600 }}>逾期 {i.overdue_days} 天</span>}
        {i.blocked && <span style={{ color: RED, fontWeight: 600 }}> 卡住</span>}
        {waived && <span style={{ color: "#8c8c8c" }}>不需交付</span>}
        {active && <span style={{ color: "var(--cp-accent)" }}> {start ? `${dayjs(start).format("M/D")}～${dayjs(due).format("M/D")}` : dayjs(due ?? start).format("M/D")}</span>}
      </span>
    );
    const cursor = editable ? (drag ? "grabbing" : "grab") : "default";
    if (start && due) {
      const left = x(start);
      const width = (dayjs(due).diff(start, "day") + 1) * px;
      return (
        <>
          <Tooltip title={tip} open={drag ? false : undefined} mouseEnterDelay={0.15}>
            <div
              className={`gantt-bar${waived ? " gantt-waived" : ""}${i.nested ? " gantt-nested" : ""}`}
              data-testid={barId(i)}
              style={{ left, width, background: waived ? undefined : color, outline, cursor, opacity: active ? 0.85 : 1 }}
              onPointerDown={(e) => begin(e, i, "move")}
            >
              {editable && (
                <>
                  <span className="gantt-handle" style={{ left: -3 }} data-testid={`${barId(i)}-start`} onPointerDown={(e) => begin(e, i, "start")} />
                  <span className="gantt-handle" style={{ right: -3 }} data-testid={`${barId(i)}-end`} onPointerDown={(e) => begin(e, i, "end")} />
                </>
              )}
            </div>
          </Tooltip>
          {doneMark}
          {tail}
        </>
      );
    }
    return (
      <>
        <Tooltip title={tip} open={drag ? false : undefined} mouseEnterDelay={0.15}>
          <div
            className="gantt-diamond"
            data-testid={barId(i)}
            style={{ left: x(end) + px / 2 - 7, background: waived ? "#f0f0f0" : color, outline, cursor }}
            onPointerDown={(e) => begin(e, i, "point")}
          />
        </Tooltip>
        {doneMark}
        {tail}
      </>
    );
  }

  function groupBar(g: Group) {
    const planned = !!(g.planned[0] || g.planned[1]);
    const s = planned ? (g.planned[0] ?? g.derived[0] ?? g.planned[1]) : g.derived[0];
    const e = planned ? (g.planned[1] ?? g.derived[1] ?? g.planned[0]) : g.derived[1];
    const ratio = g.total ? g.done / g.total : 0;
    if (!s || !e)
      return (
        <Typography.Text type="secondary" style={{ position: "absolute", left: Math.max(4, todayX + px + 8), top: 9, fontSize: 12 }}>
          {g.total ? "項目都還沒排日期" : "沒有項目"}
        </Typography.Text>
      );
    const left = x(s);
    const width = (dayjs(e).diff(s, "day") + 1) * px;
    const tip = (
      <div style={{ fontSize: 12 }}>
        <b>{g.name}</b>
        <div>
          {planned ? "計畫" : "推算（依項目日期）"}：{s} ～ {e}
        </div>
        {planned && g.derived[0] && (
          <div>
            項目日期：{g.derived[0]} ～ {g.derived[1]}
          </div>
        )}
        <div>
          完成 {g.done}/{g.total}
          {g.overdue > 0 && `，逾期 ${g.overdue}`}
        </div>
      </div>
    );
    return (
      <>
        <Tooltip title={tip} mouseEnterDelay={0.15}>
          <div className={`gantt-summary${planned ? "" : " gantt-derived"}`} style={{ left, width }} data-testid={`summary-${g.key}`}>
            <div className="gantt-fill" style={{ width: `${ratio * 100}%` }} />
          </div>
        </Tooltip>
        <span style={{ position: "absolute", left: left + width + 8, top: 7, fontSize: 12, whiteSpace: "nowrap" }}>
          {g.done}/{g.total}
          {!planned && <Typography.Text type="secondary"> 推算</Typography.Text>}
          {g.overdue > 0 && (
            <Tag color="red" style={{ marginLeft: 6 }}>
              逾期 {g.overdue}
            </Tag>
          )}
        </span>
      </>
    );
  }

  const legend = (
    <Space size={14} wrap style={{ fontSize: 12, color: "#595959" }}>
      {(["not_started", "in_work", "in_review", "done"] as DeliverableStatus[]).map((k) => (
        <span key={k}>
          <span className="lg-bar" style={{ background: BAR[k] }} /> {DELIVERABLE_STATUS[k].label}
        </span>
      ))}
      <span>
        <span className="lg-bar gantt-waived" /> 不需交付
      </span>
      <span>
        <span className="lg-bar" style={{ background: "#fff", outline: `2px solid ${RED}` }} /> 逾期
      </span>
      <span>
        <span className="lg-diamond" /> 只有預定日
      </span>
      <span>
        <span className="lg-done" /> 完成日
      </span>
      <span>
        <span className="lg-bar" style={{ background: "#d9d9d9", border: "1px solid #8c8c8c" }} /> 階段（計畫）
      </span>
      <span>
        <span className="lg-bar" style={{ background: "#fafafa", border: "1px dashed #8c8c8c" }} /> 階段（推算）
      </span>
      <span>
        <span className="lg-today" /> 今天
      </span>
      {data.tasks.some((t) => t.depends_on_ids.length > 0) && <span>細線：前置工作 → 後續工作（紅線表示排得太早）</span>}
    </Space>
  );

  const rowsOut: React.ReactNode[] = [];
  /** 工作在第幾列，畫前置關係用 */
  const rowOf = new Map<number, { row: number; bar: Bar }>();
  for (const g of groups) {
    const closed = collapsed.has(g.key);
    rowsOut.push(
      <div className="gantt-row gantt-group" key={g.key} style={{ width: LABEL_W + W }}>
        <div className="gantt-label">
          <button
            type="button"
            className="gantt-toggle"
            onClick={() =>
              setCollapsed((c) => {
                const n = new Set(c);
                if (n.has(g.key)) n.delete(g.key);
                else n.add(g.key);
                return n;
              })
            }
            aria-expanded={!closed}
          >
            {closed ? <CaretRightOutlined /> : <CaretDownOutlined />}
            <span style={{ fontWeight: 600, color: g.unassigned ? "#8c8c8c" : undefined }}>{g.name}</span>
          </button>
          <Typography.Text type="secondary" style={{ fontSize: 12, marginLeft: 6 }}>
            {g.items.length} 項
          </Typography.Text>
        </div>
        <div className="gantt-track">{groupBar(g)}</div>
      </div>,
    );
    if (closed) continue;
    for (const i of g.items) {
      if (i.kind === "task") rowOf.set(i.id, { row: rowsOut.length, bar: i });
      rowsOut.push(
        <div className={`gantt-row${i.overdue ? " gantt-row-overdue" : ""}`} key={`${g.key}-${i.key}`} style={{ width: LABEL_W + W }}>
          <div className="gantt-label" style={{ paddingLeft: i.nested ? 46 : 26 }}>
            <div style={{ flex: 1, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
              {i.kind === "task" ? (
                <button type="button" className="gantt-name" style={{ fontWeight: 600 }} onClick={() => setOpenTask(i.id)} title="開啟工作">
                  {i.title}
                </button>
              ) : i.editable ? (
                <button type="button" className="gantt-name" onClick={() => setEditing(i.item!)} title="編輯交付項目">
                  {i.title}
                </button>
              ) : (
                i.title
              )}
              <Typography.Text type="secondary" style={{ fontSize: 12, marginLeft: 6 }}>
                {groupBy === "milestone" ? (i.owner?.display_name ?? "") : i.stage}
              </Typography.Text>
            </div>
            <Tag color={statusOf(i).color} style={{ marginRight: 0 }}>
              {statusOf(i).label}
            </Tag>
          </div>
          <div className="gantt-track">{itemBar(i)}</div>
        </div>,
      );
    }
  }

  // 前置關係：前置工作的完成日 → 後續工作的開始；後續排在前置完成之前時畫紅線
  const links: { key: string; d: string; bad: boolean }[] = [];
  rowOf.forEach(({ row, bar }) => {
    const to = bar.start_date ?? bar.due_date;
    for (const id of bar.depends_on) {
      const p = rowOf.get(id);
      const from = p && (p.bar.due_date ?? p.bar.start_date);
      if (!p || !from || !to) continue;
      const x1 = x(from) + px;
      const x2 = x(to);
      const y1 = p.row * ROW_PITCH + 17;
      const y2 = row * ROW_PITCH + 17;
      const down = y2 > y1 ? 1 : -1;
      const d =
        x2 - x1 >= 14
          ? `M${x1} ${y1} H${x1 + 7} V${y2} H${x2 - 2}`
          : `M${x1} ${y1} H${x1 + 7} V${y2 - down * 14} H${x2 - 10} V${y2} H${x2 - 2}`;
      links.push({ key: `${id}-${bar.id}`, d, bad: to <= from && bar.status !== "done" });
    }
  });

  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }}>
      <Space wrap>
        <Radio.Group value={zoom} onChange={(e) => setZoom(e.target.value)} optionType="button" size="small">
          <Radio.Button value="week">週</Radio.Button>
          <Radio.Button value="month">月</Radio.Button>
        </Radio.Group>
        <Radio.Group value={groupBy} onChange={(e) => setGroupBy(e.target.value)} optionType="button" size="small">
          <Radio.Button value="milestone">依階段</Radio.Button>
          <Radio.Button value="owner">依負責人</Radio.Button>
        </Radio.Group>
        <Space size={6}>
          <Switch size="small" checked={openOnly} onChange={setOpenOnly} />
          只看未完成
        </Space>
        <Button size="small" icon={<AimOutlined />} onClick={scrollToToday}>
          捲到今天
        </Button>
        {editable && (
          <Button size="small" icon={<FlagOutlined />} onClick={() => setMsOpen(true)}>
            階段管理
          </Button>
        )}
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          {editable ? "拖動長條可改日期（拖兩端改起訖），" : ""}詳細清單在「工作」與「交付清單」分頁。
        </Typography.Text>
      </Space>
      {cell && (
        <Alert
          type="info"
          showIcon
          message={`只顯示 ${cell.ownerName} ${cell.week === "overdue" ? "已逾期" : `在 ${dayjs(cell.week).format("M/D")} 那週到期`}的項目`}
          action={
            <Button size="small" onClick={() => setCell(null)}>
              顯示全部
            </Button>
          }
        />
      )}
      {legend}
      {data.items.length + data.tasks.length + data.milestones.length === 0 ? (
        <Alert type="info" showIcon message="還沒有工作或交付項目。到「工作」或「交付清單」分頁新增，或用「階段管理」先建立階段。" />
      ) : (
        <div className="gantt" ref={scroller} data-testid="gantt" style={{ userSelect: drag ? "none" : undefined }}>
          <div className="gantt-head" style={{ width: LABEL_W + W }}>
            <div className="gantt-label gantt-corner">{groupBy === "milestone" ? "階段／工作與交付項目" : "負責人／工作與交付項目"}</div>
            <div className="gantt-track" style={{ height: 62 }}>
              {months.map((m) => (
                <div key={m.key} className="gantt-month" style={{ left: m.left, width: m.width }}>
                  <span>{m.label}</span>
                </div>
              ))}
              <div className="gantt-today-label" style={{ left: todayX + px / 2 }}>
                今天
              </div>
              {weeks.map((w) => (
                <div key={fmt(w)} className="gantt-week" style={{ left: x(w), width: 7 * px }} title={`${fmt(w)} 那週`}>
                  {zoom === "week" || px * 7 >= 36 ? w.format("M/D") : ""}
                </div>
              ))}
            </div>
          </div>
          <div style={{ position: "relative", width: LABEL_W + W }}>
            <div
              className="gantt-grid"
              style={{
                left: LABEL_W,
                width: W,
                backgroundImage: `repeating-linear-gradient(to right, #f0f0f0 0 1px, transparent 1px ${7 * px}px)`,
                backgroundPosition: `${weekOffset}px 0`,
              }}
            />
            <div className="gantt-today" style={{ left: LABEL_W + todayX + px / 2 }} />
            {rowsOut.length ? rowsOut : <div style={{ padding: 16, color: "#8c8c8c" }}>沒有符合條件的項目</div>}
            {links.length > 0 && (
              <svg className="gantt-links" style={{ left: LABEL_W, width: W, height: rowsOut.length * ROW_PITCH }} data-testid="gantt-links" aria-hidden>
                <defs>
                  {[false, true].map((bad) => (
                    <marker key={String(bad)} id={`arrow-${bad}`} viewBox="0 0 6 6" refX="5" refY="3" markerWidth="6" markerHeight="6" orient="auto">
                      <path d="M0 0 L6 3 L0 6 Z" fill={bad ? RED : "#8c8c8c"} />
                    </marker>
                  ))}
                </defs>
                {links.map((l) => (
                  <path key={l.key} d={l.d} fill="none" stroke={l.bad ? RED : "#8c8c8c"} strokeWidth={1.2} markerEnd={`url(#arrow-${l.bad})`} />
                ))}
              </svg>
            )}
          </div>
        </div>
      )}

      <Card size="small" title="負責人工作量（未來 12 週，本專案）">
        <WorkloadTable data={workload} selected={cell} onSelect={(c) => setCell(cell && cell.ownerId === c.ownerId && cell.week === c.week ? null : c)} />
      </Card>

      <DeliverableEditModal
        projectId={projectId}
        editing={editing}
        users={users}
        milestones={data.milestones.filter((m) => !m.unassigned).map((m) => m.name)}
        onClose={() => setEditing(null)}
        onSaved={load}
      />
      <TaskDrawer taskId={openTask} onClose={() => setOpenTask(null)} onChanged={load} />
      {shiftModal}
      <MilestoneModal projectId={projectId} open={msOpen} onClose={() => setMsOpen(false)} onChanged={load} />

      <style>{`
        .gantt { position: relative; overflow: auto; max-height: 640px; border: 1px solid #f0f0f0; border-radius: 6px; }
        .gantt-head { position: sticky; top: 0; z-index: 4; display: flex; background: #fff; border-bottom: 1px solid #d9d9d9; }
        .gantt-links { position: absolute; top: 0; z-index: 1; pointer-events: none; overflow: visible; }
        .gantt-row { box-sizing: border-box; display: flex; height: ${ROW_H}px; border-bottom: 1px solid #f5f5f5; }
        .gantt-group { background: #fafafa88; }
        .gantt-row-overdue .gantt-label { background: #fff1f0; }
        .gantt-label { position: sticky; left: 0; z-index: 3; width: ${LABEL_W}px; min-width: ${LABEL_W}px; display: flex; align-items: center; gap: 6px;
          padding: 0 8px; background: #fff; border-right: 1px solid #e8e8e8; font-size: 13px; }
        .gantt-group .gantt-label { background: #fafafa; }
        .gantt-corner { color: #8c8c8c; font-size: 12px; z-index: 5; }
        .gantt-track { position: relative; flex: 1; }
        .gantt-month { position: absolute; top: 0; height: 22px; line-height: 22px; font-size: 12px; font-weight: 600;
          border-left: 1px solid #d9d9d9; white-space: nowrap; }
        .gantt-month span { position: sticky; left: ${LABEL_W + 6}px; padding: 0 6px; }
        .gantt-week { position: absolute; top: 22px; height: 22px; line-height: 22px; padding-left: 3px; font-size: 11px; color: #8c8c8c;
          border-left: 1px solid #f0f0f0; white-space: nowrap; overflow: hidden; }
        .gantt-grid { position: absolute; top: 0; bottom: 0; pointer-events: none; }
        .gantt-today { position: absolute; top: 0; bottom: 0; width: 0; border-left: 2px solid ${RED}; z-index: 2; pointer-events: none; }
        .gantt-today-label { position: absolute; top: 44px; z-index: 1; transform: translateX(-50%); padding: 0 4px; font-size: 11px; line-height: 16px;
          color: #fff; background: ${RED}; border-radius: 3px; white-space: nowrap; }
        .gantt-bar { position: absolute; top: 9px; height: 16px; border-radius: 4px; touch-action: none; box-shadow: 0 0 0 2px #fff; }
        .gantt-waived, .lg-bar.gantt-waived { background: repeating-linear-gradient(135deg, #e8e8e8 0 4px, #fafafa 4px 8px) !important;
          border: 1px solid #bfbfbf; }
        .gantt-nested { top: 12px; height: 10px; }
        .gantt-handle { position: absolute; top: -2px; width: 8px; height: 20px; cursor: ew-resize; }
        .gantt-bar:hover .gantt-handle { background: #14141433; border-radius: 3px; }
        .gantt-diamond { position: absolute; top: 10px; width: 14px; height: 14px; transform: rotate(45deg); border-radius: 2px; touch-action: none;
          box-shadow: 0 0 0 2px #fff; }
        .gantt-done { position: absolute; top: 12px; width: 10px; height: 10px; border-radius: 50%; background: #fff; border: 2px solid #141414;
          z-index: 1; }
        .gantt-summary { position: absolute; top: 11px; height: 12px; border-radius: 3px; background: #d9d9d9; border: 1px solid #8c8c8c;
          overflow: hidden; }
        .gantt-derived { background: #fafafa; border: 1px dashed #8c8c8c; }
        .gantt-fill { height: 100%; background: #595959; }
        .gantt-derived .gantt-fill { background: #bfbfbf; }
        .gantt-name { all: unset; cursor: pointer; color: var(--cp-accent); }
        .gantt-name:hover { text-decoration: underline; }
        .gantt-name:focus-visible { outline: 2px solid var(--cp-accent); }
        .gantt-toggle { all: unset; cursor: pointer; display: inline-flex; align-items: center; gap: 4px; }
        .gantt-toggle:focus-visible { outline: 2px solid var(--cp-accent); }
        .lg-bar { display: inline-block; width: 20px; height: 10px; border-radius: 3px; vertical-align: middle; }
        .lg-diamond { display: inline-block; width: 9px; height: 9px; transform: rotate(45deg); background: #257de0; margin: 0 2px; }
        .lg-done { display: inline-block; width: 9px; height: 9px; border-radius: 50%; border: 2px solid #141414; vertical-align: middle; }
        .lg-today { display: inline-block; width: 0; height: 12px; border-left: 2px solid ${RED}; vertical-align: middle; }
      `}</style>
    </Space>
  );
}
