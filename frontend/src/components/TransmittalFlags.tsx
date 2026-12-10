"use client";

import { ExclamationCircleOutlined } from "@ant-design/icons";
import { Tag } from "antd";
import type { TransmittalBrief } from "@/lib/api";

/** 發圖單的提醒標籤：回覆逾期、待回覆、已有新版。 */
export default function TransmittalFlags({ t }: { t: Pick<TransmittalBrief, "overdue" | "superseded" | "needs_reply"> }) {
  return (
    <>
      {t.overdue && (
        <Tag color="red" icon={<ExclamationCircleOutlined />}>
          回覆逾期
        </Tag>
      )}
      {!t.overdue && t.needs_reply && <Tag color="orange">待回覆</Tag>}
      {t.superseded && <Tag color="purple">已有新版</Tag>}
    </>
  );
}
