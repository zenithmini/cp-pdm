"use client";

import { Tag } from "antd";
import { TS_RESULT, TS_STATUS, type ToleranceStack } from "@/lib/api";

/** 判定標籤：已確認用確認時的判定，編輯中用目前計算結果（淡色）。 */
export function TsResultTag({ s }: { s: Pick<ToleranceStack, "status" | "result"> }) {
  if (!s.result) return <Tag>未判定</Tag>;
  const r = TS_RESULT[s.result];
  return (
    <Tag color={r.color} bordered={s.status === "confirmed"} style={s.status === "draft" ? { opacity: 0.75 } : undefined}>
      {r.label}
    </Tag>
  );
}

export function TsStatusTag({ s }: { s: Pick<ToleranceStack, "status" | "stale"> }) {
  return (
    <>
      <Tag color={TS_STATUS[s.status].color}>{TS_STATUS[s.status].label}</Tag>
      {s.stale && (
        <Tag color="volcano" data-testid="ts-stale-tag">
          需重新確認
        </Tag>
      )}
    </>
  );
}
