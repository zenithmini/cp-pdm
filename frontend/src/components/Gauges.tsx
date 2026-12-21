"use client";

import { App, Input, Select, Space, Tag, Tooltip } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, type GaugeBrief } from "@/lib/api";

/** 量具與治具（P79）共用元件。 */

export const VALIDITY_COLOR: Record<GaugeBrief["validity"], string> = { valid: "green", due_soon: "orange", invalid: "red" };

export function GaugeValidityTag({ g }: { g: Pick<GaugeBrief, "validity" | "validity_label" | "validity_reason"> }) {
  const tag = (
    <Tag color={VALIDITY_COLOR[g.validity]} data-testid="gauge-validity">
      {g.validity_label}
    </Tag>
  );
  return g.validity_reason ? <Tooltip title={g.validity_reason}>{tag}</Tooltip> : tag;
}

export function GaugeLink({ g }: { g: Pick<GaugeBrief, "id" | "number" | "name"> }) {
  return (
    <Link href={`/gauges/${g.id}`}>
      {g.number} {g.name}
    </Link>
  );
}

let cache: Promise<GaugeBrief[]> | null = null;
let cacheAt = 0;

/** 量測用量具清單（同一頁面 60 秒內共用）。 */
export function loadMeasuringGauges(force = false): Promise<GaugeBrief[]> {
  if (force || !cache || Date.now() - cacheAt > 60_000) {
    cacheAt = Date.now();
    cache = api<GaugeBrief[]>("/api/gauges?kind=measuring").catch((e) => {
      cache = null;
      throw e;
    });
  }
  return cache;
}

/** 選量具：列出量具、儀器（含效期狀態）；無效的仍可選，儲存時由後端依設定擋下或提醒。 */
export function GaugeSelect({
  value,
  onChange,
  size,
  style,
  disabled,
  testid = "gauge-select",
}: {
  value?: number | null;
  onChange: (id: number | null, g: GaugeBrief | null) => void;
  size?: "small" | "middle" | "large";
  style?: React.CSSProperties;
  disabled?: boolean;
  testid?: string;
}) {
  const [rows, setRows] = useState<GaugeBrief[]>([]);
  useEffect(() => {
    loadMeasuringGauges()
      .then(setRows)
      .catch(() => setRows([]));
  }, []);
  const cur = rows.find((g) => g.id === value);
  return (
    <Select
      allowClear
      showSearch
      size={size}
      disabled={disabled}
      placeholder="選量具"
      value={value ?? undefined}
      style={{ minWidth: 180, ...style }}
      status={cur && cur.validity === "invalid" ? "warning" : undefined}
      optionFilterProp="search"
      popupMatchSelectWidth={false}
      onChange={(v) => onChange(v ?? null, rows.find((g) => g.id === v) ?? null)}
      data-testid={testid}
      options={rows.map((g) => ({
        value: g.id,
        search: `${g.number} ${g.name} ${g.spec}`,
        label: (
          <Space size={4}>
            <span>
              {g.number} {g.name}
            </span>
            {g.validity !== "valid" && <Tag color={VALIDITY_COLOR[g.validity]}>{g.validity === "invalid" ? "無效" : "將到期"}</Tag>}
          </Space>
        ),
      }))}
    />
  );
}

/**
 * 儲存量測時遇到量具無效被擋下（422、訊息含「特准」）：管理員可輸入原因後重送。
 * 用法：const run = useGaugeOverride(isAdmin); await run((reason) => api(..., { json: { ..., override_reason: reason } }))
 */
export function useGaugeOverride(isAdmin: boolean) {
  const { modal } = App.useApp();
  const reasonRef = useRef("");
  return useCallback(
    async <T,>(fn: (reason?: string) => Promise<T>): Promise<T> => {
      try {
        return await fn();
      } catch (e) {
        if (!(e instanceof ApiError) || e.status !== 422 || !e.message.includes("特准") || !isAdmin) throw e;
        reasonRef.current = "";
        const go = await new Promise<boolean>((resolve) => {
          modal.confirm({
            title: "量具無效，要特准使用嗎？",
            width: 480,
            content: (
              <Space direction="vertical" style={{ width: "100%" }}>
                <span>{e.message}</span>
                <Input.TextArea
                  rows={2}
                  placeholder="特准原因（會記入量具履歷與稽核紀錄）"
                  onChange={(ev) => (reasonRef.current = ev.target.value)}
                  data-testid="gauge-override-reason"
                />
              </Space>
            ),
            okText: "特准使用",
            cancelText: "取消",
            onOk: () => {
              if (!reasonRef.current.trim()) return Promise.reject(new Error("請填寫原因"));
              resolve(true);
            },
            onCancel: () => resolve(false),
          });
        });
        if (!go) throw e;
        return fn(reasonRef.current.trim());
      }
    },
    [isAdmin, modal],
  );
}
