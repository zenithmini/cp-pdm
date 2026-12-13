"use client";

import { Tag } from "antd";
import { QC_RESULT, QC_STATUS, type Inspection } from "@/lib/api";

/** 檢驗單結果標籤：檢驗中／合格／特採／不合格。 */
export default function QcResultTag({ x }: { x: Pick<Inspection, "status" | "result"> }) {
  if (x.status === "draft" || !x.result) return <Tag color={QC_STATUS.draft.color}>{QC_STATUS.draft.label}</Tag>;
  return <Tag color={QC_RESULT[x.result].color}>{QC_RESULT[x.result].label}</Tag>;
}
