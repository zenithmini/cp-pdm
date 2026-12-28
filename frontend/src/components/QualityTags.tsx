"use client";

import { Tag } from "antd";
import Link from "next/link";
import { QI_SEVERITY, QI_STATUS_COLOR, type QiBrief } from "@/lib/api";

/** 品質異常（P78）共用標籤與欄位。 */
export function QiStatusTag({ x }: { x: Pick<QiBrief, "status" | "status_label" | "overdue"> }) {
  return (
    <>
      <Tag color={QI_STATUS_COLOR[x.status]}>{x.status_label}</Tag>
      {x.overdue && <Tag color="red">逾期</Tag>}
    </>
  );
}

export function QiSeverityTag({ s }: { s: QiBrief["severity"] }) {
  return <Tag color={QI_SEVERITY[s].color}>{QI_SEVERITY[s].label}</Tag>;
}

export const qiColumns = [
  { title: "單號", width: 130, render: (_: unknown, x: QiBrief) => <Link href={`/quality/${x.id}`}>{x.number}</Link> },
  { title: "嚴重度", width: 76, render: (_: unknown, x: QiBrief) => <QiSeverityTag s={x.severity} /> },
  { title: "標題", dataIndex: "title", ellipsis: true, width: 260 },
  { title: "狀態", width: 150, render: (_: unknown, x: QiBrief) => <QiStatusTag x={x} /> },
];
