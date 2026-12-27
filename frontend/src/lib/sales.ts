// P109 業務需求單、訂單與交期。

import type { Person, TaskStatus } from "@/lib/api";

export type RequestStatus = "waiting" | "need_info" | "doing" | "confirming" | "closed" | "cancelled";
export const REQUEST_STATUS: Record<RequestStatus, { label: string; color: string }> = {
  waiting: { label: "待派工", color: "gold" },
  need_info: { label: "待補充", color: "volcano" },
  doing: { label: "進行中", color: "blue" },
  confirming: { label: "待業務確認", color: "purple" },
  closed: { label: "已結案", color: "green" },
  cancelled: { label: "已取消", color: "default" },
};

export interface SalesFile {
  id: number;
  name: string;
  size: number;
  inline: boolean;
  image: boolean;
  scan: boolean;
  by: string;
  at: string;
  can_delete: boolean;
}
export interface SalesEvent {
  id: number;
  action: string;
  text: string;
  data: { changes?: { label: string; before: string; after: string }[]; owner?: string; promised_on?: string; before?: string; after?: string };
  by: string;
  at: string;
}
export interface SalesRequestRow {
  id: number;
  number: string;
  kind: string;
  title: string;
  customer: string;
  status: RequestStatus;
  status_label: string;
  wanted_on: string;
  promised_on: string | null;
  days_left: number | null;
  overdue: boolean;
  late_promise: boolean;
  requester: Person;
  assignee: Person | null;
  created_at: string;
  finished_at: string | null;
  auto_closed: boolean;
  order: { id: number; number: string; customer: string } | null;
  inquiry: { id: number; number: string; title: string } | null;
}
export interface SalesRequest extends SalesRequestRow {
  note: string;
  question: string;
  created_by: Person | null;
  task: {
    id: number;
    status: TaskStatus;
    units: number;
    units_done: number;
    blocked: string;
    visible: boolean;
    files: { id: number; name: string; size: number; inline: boolean; by: string; at: string }[];
    documents: { id: number; number: string; title: string; revision: string; released: boolean }[];
    hidden_documents: number;
  } | null;
  can: Record<"edit" | "dispatch" | "ask" | "confirm" | "reject" | "cancel" | "comment" | "add_file", boolean>;
  files: SalesFile[];
  events: SalesEvent[];
}
export interface SalesRequestList {
  items: SalesRequestRow[];
  counts: Record<"waiting" | "need_info" | "doing" | "confirming" | "open" | "todo", number>;
  today: string;
  can_create: boolean;
  can_dispatch: boolean;
  sees_all: boolean;
}

export type StageKey = "design" | "purchase" | "assembly" | "inspection" | "ship";
export type StageStatus = "skip" | "not_started" | "in_progress" | "done";
export const STAGE_LABEL: Record<StageKey, string> = { design: "設計出圖", purchase: "採購加工", assembly: "組裝", inspection: "檢驗", ship: "出貨" };
export const STAGE_STATUS: Record<StageStatus, { label: string; color: string }> = {
  skip: { label: "不需要", color: "default" },
  not_started: { label: "未開始", color: "default" },
  in_progress: { label: "進行中", color: "blue" },
  done: { label: "完成", color: "green" },
};
export type RiskLevel = "ok" | "risk" | "late";
export const RISK: Record<RiskLevel, { label: string; color: string }> = {
  ok: { label: "正常", color: "green" },
  risk: { label: "可能延誤", color: "orange" },
  late: { label: "已逾期", color: "red" },
};
export type DesignNeed = "reuse" | "modify" | "new";
export const DESIGN_NEED: Record<DesignNeed, string> = { reuse: "沿用既有圖面", modify: "修改既有設計", new: "新設計" };
export type CheckStatus = "pending" | "ok" | "wrong";
export const CHECK: Record<CheckStatus, { label: string; color: string }> = {
  pending: { label: "待業務核對", color: "gold" },
  ok: { label: "業務已核對", color: "green" },
  wrong: { label: "業務回報要修改", color: "volcano" },
};

export interface OrderRow {
  id: number;
  number: string;
  customer: string;
  sales: Person | null;
  ordered_on: string;
  due_on: string;
  expected_on: string | null;
  shipped_on: string | null;
  status: "open" | "shipped" | "cancelled";
  status_label: string;
  days_left: number | null;
  check_status: CheckStatus;
  check_label: string;
  design_need: DesignNeed;
  design_label: string;
  models: string;
  quantity: number;
  stage: StageKey | null;
  stage_label: string;
  shipped_count: { done: number; total: number } | null;
  risk: RiskLevel;
  risk_label: string;
  reasons: string[];
  project: { id: number; code: string; name: string } | null;
  progress: { key: StageKey; label: string; status: StageStatus; late: boolean }[];
}
export interface OrderLine {
  id?: number;
  model: string;
  quantity: number;
  accessory: boolean;
  spec: string;
  part_no: string;
  document?: { id: number; number: string; title: string } | null;
}
export interface OrderStage {
  key: StageKey;
  label: string;
  planned_on: string | null;
  fixed: boolean;
  status: StageStatus;
  manual: boolean;
  inferred: boolean;
  source: string;
  done_on: string | null;
  count: { done: number; total: number } | null;
  note: string;
  updated_by: string;
  reported: "" | "in_progress" | "done";
  can_report: boolean;
  late_days: number;
}
export interface Order extends OrderRow {
  special: string;
  check_note: string;
  created_by: Person | null;
  created_at: string;
  can: Record<"edit" | "due" | "stages" | "check" | "project" | "machines" | "cancel" | "restore" | "delete" | "request", boolean>;
  inquiry: { id: number; number: string; title: string } | null;
  lines: OrderLine[];
  stages: OrderStage[];
  machines: { id: number; serial: string; model: string; status: string; shipped_on: string | null; visible: boolean; assembly: StageStatus; inspection: StageStatus }[];
  requests: SalesRequestRow[];
  files: SalesFile[];
  events: SalesEvent[];
}
export interface OrderList {
  items: OrderRow[];
  counts: { open: number; late: number; risk: number; due_soon: number; check: number };
  today: string;
  can_register: boolean;
  sees_all: boolean;
  can_set_owners: boolean;
}
export interface CustomerRow {
  customer: string;
  sales: Person | null;
  assigned: boolean;
}
export interface SalesPerson extends Person {
  is_sales: boolean;
}

/** 經過紀錄的動作名稱。 */
export const SALES_EVENTS: Record<string, string> = {
  create: "建立",
  update: "修改內容",
  supply: "業務補充",
  comment: "說明",
  dispatch: "派工",
  need_info: "請業務補充",
  date: "預計完成日改變",
  done: "設計部完成",
  reopen: "重新處理",
  confirm: "業務確認符合",
  reject: "業務退回",
  auto_close: "自動結案",
  cancel: "取消",
  restore: "恢復",
  file_add: "加附件",
  file_delete: "刪除附件",
  revise: "改單",
  link: "連結",
  check_ok: "業務核對無誤",
  check_wrong: "業務回報要修改",
  stage: "回報進度",
  stage_done: "階段完成",
  replan: "重算預定日",
  project: "建立專案",
  machines: "加入機台",
  part_shipped: "部分出貨",
  shipped: "全部出貨",
  unship: "取消出貨",
  risk: "可能延誤",
  late: "超過交期",
  recovered: "回到正常",
};

/** 「3 天後」「今天」「逾期 2 天」。 */
export function daysText(n: number | null): string {
  if (n === null) return "";
  return n < 0 ? `逾期 ${-n} 天` : n === 0 ? "今天" : `${n} 天後`;
}
