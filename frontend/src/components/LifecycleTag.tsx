"use client";

import { WarningOutlined } from "@ant-design/icons";
import { Tag, Tooltip } from "antd";
import { LIFECYCLE, type Lifecycle } from "@/lib/api";

/** 外購件生命週期標籤（P46）；量產中預設不顯示。滑過顯示停產說明與建議改用的料號。 */
export default function LifecycleTag({
  lifecycle,
  message,
  suggest,
  showActive = false,
  testid,
}: {
  lifecycle?: Lifecycle | null;
  message?: string;
  suggest?: string;
  showActive?: boolean;
  testid?: string;
}) {
  if (!lifecycle || (lifecycle === "active" && !showActive)) return null;
  const tag = (
    <Tag
      color={LIFECYCLE[lifecycle].color}
      icon={lifecycle === "eol" || lifecycle === "obsolete" ? <WarningOutlined /> : undefined}
      style={{ marginInlineEnd: 4 }}
      data-testid={testid}
    >
      {LIFECYCLE[lifecycle].label}
    </Tag>
  );
  if (!message && !suggest) return tag;
  return (
    <Tooltip
      title={
        <div>
          {message && <div>{message}</div>}
          {suggest && <div>建議改用：{suggest}</div>}
        </div>
      }
    >
      {tag}
    </Tooltip>
  );
}
