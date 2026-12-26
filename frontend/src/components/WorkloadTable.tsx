"use client";

import { Empty, Popover, Space, Tag, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { DELIVERABLE_STATUS, TASK_STATUS, type DeliverableStatus, type TaskStatus, type Workload, type WorkloadItem } from "@/lib/api";

/** 單一藍色由淺到深（數量），深色格用白字。 */
const STEPS = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac"];

export type WorkloadCell = { ownerId: number; ownerName: string; week: string | "overdue" };

function shade(n: number, max: number) {
  if (!n) return { background: undefined, color: undefined };
  const i = max <= 1 ? 0 : Math.min(STEPS.length - 1, Math.floor(((n - 1) / (max - 1)) * (STEPS.length - 1)));
  return { background: STEPS[i], color: i >= 3 ? "#fff" : "#141414" };
}

function StatusTag({ item }: { item: WorkloadItem }) {
  const s = item.kind === "task" ? TASK_STATUS[item.status as TaskStatus] : DELIVERABLE_STATUS[item.status as DeliverableStatus];
  return <Tag color={s.color}>{s.label}</Tag>;
}

function ItemList({ items, linkProject }: { items: WorkloadItem[]; linkProject: boolean }) {
  return (
    <Space direction="vertical" size={4} style={{ maxWidth: 360, maxHeight: 320, overflow: "auto" }}>
      {items.map((i) => (
        <div key={`${i.kind}-${i.id}`}>
          {linkProject && (
            <Link href={`/projects/${i.project.id}?tab=schedule`}>
              <Typography.Text type="secondary">{i.project.code}</Typography.Text>{" "}
            </Link>
          )}
          {i.doc_number && <Typography.Text code>{i.doc_number}</Typography.Text>} {i.title}
          <div>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              預定 {i.due_date}
            </Typography.Text>{" "}
            <StatusTag item={i} />
            {i.overdue_days > 0 && <Tag color="red">逾期 {i.overdue_days} 天</Tag>}
          </div>
        </div>
      ))}
    </Space>
  );
}

/**
 * 負責人工作量熱度表：列為負責人，欄為「已逾期」與各週（週一起）。
 * 有 onSelect 時點格子交給呼叫端（例如篩選甘特圖）；沒有時用 Popover 列出項目。
 */
export default function WorkloadTable({
  data,
  selected,
  onSelect,
  linkProject = false,
}: {
  data: Workload;
  selected?: WorkloadCell | null;
  onSelect?: (c: WorkloadCell) => void;
  linkProject?: boolean;
}) {
  if (!data.owners.length) return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="沒有已指定負責人且有完成日的未完成工作或交付項目" />;
  const thisWeek = data.weeks.find((w) => !dayjs(data.today).isBefore(w) && dayjs(data.today).diff(w, "day") < 7);

  function cell(owner: Workload["owners"][number], week: string | "overdue", items: WorkloadItem[]) {
    const n = items.length;
    const isSel = selected && selected.ownerId === owner.owner.id && selected.week === week;
    const overdue = week === "overdue";
    const style = overdue ? { color: n ? "#cf1322" : undefined, fontWeight: n ? 600 : undefined } : shade(n, data.max);
    const label = week === "overdue" ? "已逾期" : `${dayjs(week).format("M/D")} 那週`;
    const content = n ? (
      <button
        type="button"
        className="wl-btn"
        aria-label={`${owner.owner.display_name} ${label} ${n} 項`}
        data-testid={`wl-${owner.owner.id}-${week}`}
        onClick={onSelect ? () => onSelect({ ownerId: owner.owner.id, ownerName: owner.owner.display_name, week }) : undefined}
      >
        {n}
      </button>
    ) : null;
    return (
      <td key={week} style={{ ...style, outline: isSel ? "2px solid #141414" : undefined, outlineOffset: -2 }}>
        {n && !onSelect ? (
          <Popover
            trigger="click"
            title={`${owner.owner.display_name}・${label}（${n} 項）`}
            content={<ItemList items={items} linkProject={linkProject} />}
          >
            {content}
          </Popover>
        ) : (
          content
        )}
      </td>
    );
  }

  return (
    <div style={{ overflowX: "auto" }}>
      <table className="wl-table">
        <thead>
          <tr>
            <th style={{ textAlign: "left", minWidth: 110 }}>負責人</th>
            <th>已逾期</th>
            {data.weeks.map((w) => (
              <th key={w} title={`${w} 起的一週`} style={w === thisWeek ? { color: "var(--cp-accent)" } : undefined}>
                {w === thisWeek ? "本週" : dayjs(w).format("M/D")}
              </th>
            ))}
            <th title="表格範圍之後到期">之後</th>
          </tr>
        </thead>
        <tbody>
          {data.owners.map((o) => (
            <tr key={o.owner.id}>
              <th style={{ textAlign: "left", fontWeight: 400 }}>{o.owner.display_name}</th>
              {cell(o, "overdue", o.overdue)}
              {data.weeks.map((w, i) => cell(o, w, o.weeks[i]))}
              <td style={{ color: "#8c8c8c" }}>{o.later || ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        格內數字是該週到期的未完成項目數（已完成與不需交付不計），顏色越深越多；週一起算。
        {onSelect ? "點數字可只看那些項目。" : "點數字可看項目清單。"}
      </Typography.Text>
      <style>{`
        .wl-table { border-collapse: separate; border-spacing: 2px; font-size: 13px; }
        .wl-table th { font-weight: 500; color: #595959; padding: 2px 6px; white-space: nowrap; text-align: center; }
        .wl-table td { width: 44px; height: 28px; text-align: center; border-radius: 4px; background: #fafafa; padding: 0; }
        .wl-btn { all: unset; cursor: pointer; display: block; width: 100%; height: 100%; line-height: 28px; font-variant-numeric: tabular-nums; }
        .wl-btn:focus-visible { outline: 2px solid var(--cp-accent); border-radius: 4px; }
      `}</style>
    </div>
  );
}
