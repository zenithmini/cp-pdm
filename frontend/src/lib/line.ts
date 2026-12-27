// P110 LINE 通知與查詢。

export type LineKind = "request" | "order" | "inquiry" | "service" | "digest";

export interface LineMe {
  available: boolean;
  bound: boolean;
  bound_at: string | null;
  bot_name: string;
  digest_time: string;
  quiet_from: string;
  kinds: { key: LineKind; label: string; on: boolean }[];
}
export interface LineCode {
  code: string;
  expires_at: string;
  bot_name: string;
  bot_id: string;
  url: string;
  friend_url: string;
}
/** 每一類會通知什麼。 */
export const KIND_HINT: Record<LineKind, string> = {
  request: "派工、預計完成日改變、請你補充、等你確認",
  order: "藍單已登錄、改單、可能延誤、已出貨",
  inquiry: "工程師已回覆評估",
  service: "你負責的客戶機台：服務工單、品質異常",
  digest: "待處理、有狀況的訂單、逾期與快到期的事，沒有事情就不發",
};

export interface LineCheckItem {
  name: string;
  ok: boolean;
  text: string;
  fix: string;
}
export interface LineEdit {
  enabled: boolean;
  digest_time: string;
  quiet_from: string;
  combine_minutes: number;
  show_link: boolean;
}
export interface LineAccountRow {
  id: number;
  user: { id: number; display_name: string; username: string };
  usable: boolean;
  jobs: string[];
  muted: string[];
  bound_at: string;
  seen_at: string | null;
}
export interface LinePushRow {
  id: number;
  user: string;
  kind: string;
  items: number;
  status: "pending" | "sent" | "failed" | "skipped" | "cancelled";
  status_label: string;
  attempts: number;
  error: string;
  created_at: string;
  sent_at: string | null;
}
export interface LineOverview {
  settings: LineEdit;
  missing: string[];
  bot: { id: string; name: string };
  webhook_url: string;
  relay: { running: boolean; connected: boolean; at: string | null; since: string | null; last_event_at: string | null; error: string };
  menu: boolean;
  usage: { limit: number | null; used: number | null; at: string | null; error: string; sent: number; level: "ok" | "soft" | "full" };
  waiting: number;
  accounts: LineAccountRow[];
  unbound: { id: number; display_name: string }[];
  pushes: LinePushRow[];
}
