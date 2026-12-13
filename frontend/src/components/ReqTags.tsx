"use client";

import { CheckCircleFilled, CloseCircleFilled, ExclamationCircleFilled, MinusCircleOutlined, SyncOutlined } from "@ant-design/icons";
import { Tag, Tooltip } from "antd";
import {
  REQ_LINK_STATUS,
  REQ_PRIORITY,
  REQ_STATUS,
  REQ_VERIFY,
  type ReqLinkStatus,
  type ReqPriority,
  type ReqStatus,
  type ReqVerify,
} from "@/lib/api";

const VERIFY_ICON: Record<ReqVerify, React.ReactNode> = {
  verified: <CheckCircleFilled />,
  verifying: <SyncOutlined />,
  unverified: <MinusCircleOutlined />,
  failed: <CloseCircleFilled />,
};

/** 需求驗證狀態：顏色、圖示與文字並用。 */
export function ReqVerifyTag({ verify, testid }: { verify: ReqVerify; testid?: string }) {
  const v = REQ_VERIFY[verify];
  return (
    <Tag color={v.color} icon={VERIFY_ICON[verify]} style={{ marginInlineEnd: 0 }} data-testid={testid}>
      {v.label}
    </Tag>
  );
}

export function ReqLinkTag({ status, stale, testid }: { status: ReqLinkStatus; stale?: boolean; testid?: string }) {
  const s = REQ_LINK_STATUS[status];
  return (
    <>
      <Tag color={s.color} style={{ marginInlineEnd: stale ? 4 : 0 }} data-testid={testid}>
        {s.label}
      </Tag>
      {stale && <StaleTag />}
    </>
  );
}

export function StaleTag() {
  return (
    <Tooltip title="需求修訂後還沒重新確認這筆關聯">
      <Tag color="warning" icon={<ExclamationCircleFilled />} style={{ marginInlineEnd: 0 }} data-testid="req-stale">
        需重新確認
      </Tag>
    </Tooltip>
  );
}

export function ReqPriorityTag({ priority }: { priority: ReqPriority }) {
  const p = REQ_PRIORITY[priority];
  return (
    <Tag color={p.color} style={{ marginInlineEnd: 0 }}>
      {p.label}
    </Tag>
  );
}

export function ReqStatusTag({ status }: { status: ReqStatus }) {
  const s = REQ_STATUS[status];
  return (
    <Tag color={s.color} style={{ marginInlineEnd: 0, ...(status === "cancelled" ? { textDecoration: "line-through" } : {}) }}>
      {s.label}
    </Tag>
  );
}
