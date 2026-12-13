"use client";

import { Space, Tag, Tooltip } from "antd";
import { FMEA_ACTION_STATUS, FMEA_AP, FMEA_STATUS, type Fmea, type FmeaActionStatus, type FmeaAp } from "@/lib/api";

/** AP 色塊：H 高／M 中／L 低，文字與顏色並用。 */
export function ApTag({ ap, testid }: { ap?: FmeaAp; testid?: string }) {
  if (!ap) return <span style={{ color: "#bfbfbf" }}>—</span>;
  const a = FMEA_AP[ap];
  return (
    <Tag color={a.bg} style={{ color: a.color, borderColor: a.color, marginInlineEnd: 0, fontWeight: 600 }} data-testid={testid}>
      {ap} {a.label}
    </Tag>
  );
}

export function FmeaActionTag({ status, overdue }: { status: FmeaActionStatus; overdue?: number }) {
  if (!status) return null;
  const s = FMEA_ACTION_STATUS[status];
  return (
    <Space size={2}>
      <Tag color={s.color} style={{ marginInlineEnd: 0 }}>
        {s.label}
      </Tag>
      {!!overdue && <Tag color="red">逾期 {overdue} 天</Tag>}
    </Space>
  );
}

export function FmeaStatusTag({ f }: { f: Pick<Fmea, "status" | "needs_review"> }) {
  const s = FMEA_STATUS[f.status];
  return (
    <Space size={2}>
      <Tag color={s.color} style={{ marginInlineEnd: 0 }}>
        {s.label}
      </Tag>
      {f.needs_review && (
        <Tooltip title="分析對象或關聯文件已發行新版，請檢討後重新確認">
          <Tag color="warning" data-testid="fmea-needs-review">
            需重新檢討
          </Tag>
        </Tooltip>
      )}
    </Space>
  );
}

export function ApCounts({ f }: { f: Pick<Fmea, "counts"> }) {
  const c = f.counts;
  return (
    <Space size={4}>
      <ApTag ap="H" />
      {c.H}
      <ApTag ap="M" />
      {c.M}
      <ApTag ap="L" />
      {c.L}
    </Space>
  );
}
