"use client";

import { Input, InputNumber, Select, Space, Typography } from "antd";
import type { FamilyField } from "@/lib/api";

type Params = Record<string, string | number | null | undefined>;

/** 依零件族參數範本產生輸入欄。only="required" 時只顯示必填欄（申請圖號時用）。 */
export default function FamilyParamsInput({
  fields,
  value,
  onChange,
  only,
  testid = "fp",
  width = 150,
}: {
  fields: FamilyField[];
  value: Params;
  onChange: (v: Params) => void;
  only?: "required" | "number";
  testid?: string;
  width?: number;
}) {
  const shown = fields.filter((f) => (only === "required" ? f.required : only === "number" ? f.type === "number" : true));
  const set = (k: string, v: string | number | null | undefined) => onChange({ ...value, [k]: v });
  return (
    <Space wrap size={[12, 8]}>
      {shown.map((f) => (
        <Space key={f.key} size={4}>
          <Typography.Text>
            {f.required && <span style={{ color: "#ff4d4f" }}>* </span>}
            {f.label}
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              （{f.key}）
            </Typography.Text>
          </Typography.Text>
          {f.type === "number" ? (
            <InputNumber
              min={0}
              style={{ width }}
              value={value[f.key] as number | null | undefined}
              onChange={(v) => set(f.key, v)}
              addonAfter={f.unit || undefined}
              data-testid={`${testid}-${f.key}`}
            />
          ) : f.type === "select" ? (
            <Select
              allowClear
              style={{ width }}
              value={(value[f.key] as string | undefined) || undefined}
              onChange={(v) => set(f.key, v)}
              options={(f.options ?? []).map((o) => ({ value: o, label: o }))}
              data-testid={`${testid}-${f.key}`}
            />
          ) : (
            <Input style={{ width }} value={(value[f.key] as string) ?? ""} onChange={(e) => set(f.key, e.target.value)} data-testid={`${testid}-${f.key}`} />
          )}
        </Space>
      ))}
    </Space>
  );
}

/** 去掉空值，送後端前用。 */
export function compactParams(v: Params): Record<string, string | number> {
  const out: Record<string, string | number> = {};
  for (const [k, x] of Object.entries(v)) if (x !== null && x !== undefined && x !== "") out[k] = x;
  return out;
}
