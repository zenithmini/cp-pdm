"use client";

import { Input, InputNumber, Select, Space, Typography } from "antd";
import type { PartClass } from "@/lib/api";

export type SpecCondition = Record<string, { min?: number; max?: number } | string>;

/** 依外購件分類的規格欄位產生搜尋條件：數字欄位用範圍，選項用下拉，文字用包含比對 */
export default function SpecFilter({
  partClass,
  value,
  onChange,
}: {
  partClass: PartClass;
  value: SpecCondition;
  onChange: (v: SpecCondition) => void;
}) {
  function set(key: string, cond: SpecCondition[string] | undefined) {
    const next = { ...value };
    const empty =
      cond === undefined ||
      cond === "" ||
      (typeof cond === "object" && cond.min === undefined && cond.max === undefined);
    if (empty) delete next[key];
    else next[key] = cond;
    onChange(next);
  }

  return (
    <Space wrap size={[16, 8]}>
      {partClass.spec_fields.map((f) => {
        const cur = value[f.key];
        const label = (
          <Typography.Text type="secondary">
            {f.label}
            {f.unit && `（${f.unit}）`}
          </Typography.Text>
        );
        if (f.type === "number") {
          const range = (typeof cur === "object" ? cur : {}) as { min?: number; max?: number };
          const num = (v: number | null) => (v === null ? undefined : v);
          return (
            <Space key={f.key} size={4}>
              {label}
              <InputNumber
                placeholder="最小"
                style={{ width: 90 }}
                value={range.min}
                onChange={(v) => set(f.key, { ...range, min: num(v) })}
                aria-label={`${f.label} 最小`}
              />
              ~
              <InputNumber
                placeholder="最大"
                style={{ width: 90 }}
                value={range.max}
                onChange={(v) => set(f.key, { ...range, max: num(v) })}
                aria-label={`${f.label} 最大`}
              />
            </Space>
          );
        }
        if (f.type === "select") {
          return (
            <Space key={f.key} size={4}>
              {label}
              <Select
                allowClear
                style={{ width: 120 }}
                value={typeof cur === "string" ? cur : undefined}
                onChange={(v) => set(f.key, v)}
                options={f.options.map((o) => ({ value: o, label: o }))}
              />
            </Space>
          );
        }
        return (
          <Space key={f.key} size={4}>
            {label}
            <Input
              allowClear
              style={{ width: 140 }}
              value={typeof cur === "string" ? cur : ""}
              onChange={(e) => set(f.key, e.target.value)}
            />
          </Space>
        );
      })}
    </Space>
  );
}
