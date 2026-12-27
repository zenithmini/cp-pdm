"use client";

import { DeleteOutlined, ExclamationCircleOutlined, PaperClipOutlined, PlusOutlined, WarningOutlined } from "@ant-design/icons";
import { App, AutoComplete, Button, List, Popconfirm, Space, Tag, Timeline, Tooltip, Typography, Upload } from "antd";
import dayjs from "dayjs";
import { useEffect, useMemo, useState } from "react";
import { api, apiForm, formatSize } from "@/lib/api";
import { BRAND } from "@/lib/brand";
import { RISK, SALES_EVENTS, STAGE_STATUS, type CustomerRow, type OrderRow, type SalesEvent, type SalesFile } from "@/lib/sales";

const PRE = { whiteSpace: "pre-wrap", wordBreak: "break-word" } as const;

/** 客戶名稱：打字就建議用過的名稱，避免同一家寫成兩種。 */
export function CustomerInput({
  value,
  onChange,
  onPick,
  id,
}: {
  value?: string;
  onChange?: (v: string) => void;
  /** 選了既有客戶（或輸入完成）時 */
  onPick?: (c: CustomerRow | undefined, name: string) => void;
  id?: string;
}) {
  const [rows, setRows] = useState<CustomerRow[]>([]);
  useEffect(() => {
    api<CustomerRow[]>("/api/sales-orders/customers").then(setRows).catch(() => {});
  }, []);
  const q = (value ?? "").trim().toLowerCase();
  const find = (v: string) => rows.find((r) => r.customer.toLowerCase() === v.trim().toLowerCase());
  return (
    <AutoComplete
      id={id}
      value={value}
      onChange={onChange}
      onSelect={(v: string) => onPick?.(find(v), v)}
      onBlur={() => value && onPick?.(find(value), value.trim())}
      maxLength={200}
      placeholder="客戶名稱"
      options={rows.filter((r) => !q || r.customer.toLowerCase().includes(q)).slice(0, 30).map((r) => ({ value: r.customer }))}
    />
  );
}

/** 附件清單與上傳。 */
export function SalesFiles({
  files,
  base,
  canAdd,
  onChanged,
  title = "附件",
}: {
  files: SalesFile[];
  /** 例如 /api/sales-requests/3 */
  base: string;
  canAdd: boolean;
  onChanged: () => void;
  title?: string;
}) {
  const { message } = App.useApp();
  const [busy, setBusy] = useState(0);
  if (!files.length && !canAdd) return null;
  async function upload(file: File) {
    const form = new FormData();
    form.append("file", file);
    setBusy((n) => n + 1);
    try {
      await apiForm(`${base}/files`, form);
      onChanged();
    } catch (e) {
      message.error(`${file.name}：${(e as Error).message}`);
    } finally {
      setBusy((n) => n - 1);
    }
  }
  return (
    <div data-testid="sales-files">
      <Typography.Title level={5}>{title}</Typography.Title>
      <FileList
        files={files}
        href={(f) => `/api/sales-requests/files/${f.id}`}
        onDelete={async (f) => {
          try {
            await api(`${base}/files/${f.id}`, { method: "DELETE" });
            onChanged();
          } catch (e) {
            message.error((e as Error).message);
          }
        }}
      />
      {canAdd && (
        <Upload
          multiple
          showUploadList={false}
          beforeUpload={(f) => {
            void upload(f as File);
            return false;
          }}
        >
          <Button icon={<PlusOutlined />} loading={busy > 0} data-testid="sales-file-add">
            加附件
          </Button>
        </Upload>
      )}
    </div>
  );
}

type AnyFile = { id: number; name: string; size: number; inline: boolean; by: string; at: string; can_delete?: boolean; scan?: boolean };

export function FileList<F extends AnyFile>({ files, href, onDelete }: { files: F[]; href: (f: F) => string; onDelete?: (f: F) => void }) {
  if (!files.length) return null;
  return (
    <List size="small" bordered style={{ marginBottom: 8 }}>
      {files.map((f) => (
        <List.Item
          key={f.id}
          actions={
            f.can_delete && onDelete
              ? [
                  <Popconfirm key="x" title="刪除這個附件？" onConfirm={() => onDelete(f)}>
                    <Button type="text" size="small" aria-label={`刪除 ${f.name}`} icon={<DeleteOutlined />} />
                  </Popconfirm>,
                ]
              : undefined
          }
        >
          <Space size={8} wrap style={{ minWidth: 0 }}>
            <a href={href(f)} target={f.inline ? "_blank" : undefined} rel="noreferrer" style={{ wordBreak: "break-all" }}>
              <PaperClipOutlined /> {f.name}
            </a>
            {f.scan && <Tag style={{ marginRight: 0 }}>藍單</Tag>}
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {[formatSize(f.size), f.by, dayjs(f.at).format("YYYY-MM-DD")].filter(Boolean).join("・")}
            </Typography.Text>
          </Space>
        </List.Item>
      ))}
    </List>
  );
}

const DOT: Record<string, string> = {
  reject: "red", check_wrong: "red", late: "red", cancel: "gray", risk: "orange", need_info: "orange", confirm: "green", check_ok: "green",
  shipped: "green", part_shipped: "green", stage_done: "green", done: "green",
};

/** 經過紀錄，新的在上面；改單列出前後差異。 */
export function Events({ events }: { events: SalesEvent[] }) {
  const [all, setAll] = useState(false);
  const rows = useMemo(() => [...events].reverse(), [events]);
  const shown = all ? rows : rows.slice(0, 8);
  return (
    <div data-testid="sales-events">
      <Typography.Title level={5}>經過</Typography.Title>
      <Timeline
        items={shown.map((e) => ({
          key: e.id,
          color: DOT[e.action] ?? "blue",
          children: (
            <div style={PRE}>
              <Typography.Text strong>{SALES_EVENTS[e.action] ?? e.action}</Typography.Text>{" "}
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {dayjs(e.at).format("MM-DD HH:mm")}　{e.by}
              </Typography.Text>
              {e.action === "dispatch" && (
                <div>
                  由 {e.data.owner} 處理，預計 {e.data.promised_on} 完成
                </div>
              )}
              {e.action === "date" && (
                <div>
                  {e.data.before} → {e.data.after}
                </div>
              )}
              {e.data.changes?.map((c) => (
                <div key={c.label}>
                  {c.label}：<Typography.Text delete type="secondary">{c.before || "（空白）"}</Typography.Text> → {c.after || "（空白）"}
                </div>
              ))}
              {e.text && <div>{e.data.changes ? `原因：${e.text}` : e.text}</div>}
            </div>
          ),
        }))}
      />
      {rows.length > shown.length && (
        <Button type="link" size="small" onClick={() => setAll(true)}>
          顯示全部 {rows.length} 筆
        </Button>
      )}
    </div>
  );
}

/** 交期狀況：正常不強調，可能延誤與逾期附圖示與原因。 */
export function RiskTag({ o }: { o: Pick<OrderRow, "risk" | "reasons" | "status" | "status_label"> }) {
  if (o.status !== "open") return <Tag color={o.status === "shipped" ? "green" : "default"}>{o.status_label}</Tag>;
  const r = RISK[o.risk];
  return (
    <Tooltip title={o.reasons.length ? o.reasons.map((x) => <div key={x}>{x}</div>) : undefined}>
      <Tag color={r.color} icon={o.risk === "late" ? <ExclamationCircleOutlined /> : o.risk === "risk" ? <WarningOutlined /> : undefined} style={{ marginRight: 0 }}>
        {r.label}
      </Tag>
    </Tooltip>
  );
}

const FILL: Record<string, string> = { done: "#5B8C3E", in_progress: BRAND.orange, not_started: "#D5D9DD", skip: "transparent" };

/** 五個階段的小進度條；游標停留或讀屏會說明各階段狀態。 */
export function StageBar({ o }: { o: Pick<OrderRow, "progress" | "stage_label" | "status" | "shipped_count"> }) {
  const text = o.progress.map((s) => `${s.label}：${STAGE_STATUS[s.status].label}${s.late ? "（超過預定日）" : ""}`);
  const count = o.shipped_count && o.shipped_count.total > 1 && o.shipped_count.done > 0 && o.status === "open" ? `已出 ${o.shipped_count.done}／${o.shipped_count.total} 台` : "";
  return (
    <Tooltip title={text.map((t) => <div key={t}>{t}</div>)}>
      <div style={{ minWidth: 120 }}>
        <div role="img" aria-label={text.join("，")} style={{ display: "flex", gap: 2 }}>
          {o.progress.map((s) => (
            <span
              key={s.key}
              style={{
                flex: 1,
                height: 6,
                borderRadius: 3,
                background: s.late ? "#CF1322" : FILL[s.status],
                border: s.status === "skip" ? "1px dashed #B5BCC3" : undefined,
                boxSizing: "border-box",
              }}
            />
          ))}
        </div>
        <div style={{ fontSize: 12, marginTop: 4 }}>{[o.status === "open" ? o.stage_label : "", count].filter(Boolean).join("・")}</div>
      </div>
    </Tooltip>
  );
}
