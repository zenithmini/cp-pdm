"use client";

import { Tag, Tooltip } from "antd";
import { PERIODIC_REVIEW_STATUS, type PeriodicReviewInfo } from "@/lib/api";

/** 定期複審狀態標籤（P27）。onlyAttention 時只顯示需要注意的狀態（即將到期、逾期、改版中）。 */
export default function PeriodicReviewTag({ info, onlyAttention = false }: { info?: PeriodicReviewInfo | null; onlyAttention?: boolean }) {
  if (!info || info.status === "none") return null;
  if (onlyAttention && info.status === "ok") return null;
  const st = PERIODIC_REVIEW_STATUS[info.status];
  const tip =
    info.status === "revising"
      ? "複審結果需改版，新版尚未發行"
      : info.due
        ? `複審到期日 ${info.due}${info.days_left != null ? (info.days_left < 0 ? `（逾期 ${-info.days_left} 天）` : `（${info.days_left} 天後）`) : ""}`
        : "";
  return (
    <Tooltip title={tip}>
      <Tag color={st.color} data-testid="pr-tag">
        {st.label}
      </Tag>
    </Tooltip>
  );
}
