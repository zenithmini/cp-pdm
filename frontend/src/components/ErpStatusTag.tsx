"use client";

import { Tag, Tooltip } from "antd";
import dayjs from "dayjs";
import { ERP_STATUS, type ErpState } from "@/lib/api";

/** ERP 同步狀態：顏色一定搭配文字；滑過顯示時間與錯誤訊息。 */
export default function ErpStatusTag({ erp }: { erp: ErpState | null | undefined }) {
  if (!erp) return null;
  const s = ERP_STATUS[erp.status];
  const tip = [erp.at ? dayjs(erp.at).format("YYYY-MM-DD HH:mm") : "", erp.error].filter(Boolean).join("：");
  const tag = (
    <Tag color={s.color} data-testid="erp-status">
      {s.label}
    </Tag>
  );
  return tip ? <Tooltip title={tip}>{tag}</Tooltip> : tag;
}
