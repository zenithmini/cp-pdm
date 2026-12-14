"use client";

import { Alert, Checkbox, Radio, Space, Spin, Typography } from "antd";
import { useEffect, useState } from "react";
import { api, validateOptions, type ModelOptions, type OptionGroup } from "@/lib/api";

/** 依機種的選配群組勾選配置（P48）：單選用 Radio、複選用 Checkbox；即時檢查必選與規則。
 *  value 是 undefined 時帶入預設值。沒有選配的機種不顯示任何東西。 */
export default function OptionPicker({
  modelId,
  value,
  onChange,
  disabled,
  onLoaded,
}: {
  modelId?: number | null;
  value?: number[];
  onChange?: (v: number[]) => void;
  disabled?: boolean;
  onLoaded?: (groups: OptionGroup[]) => void;
}) {
  const [data, setData] = useState<ModelOptions | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    setData(null);
    if (!modelId) return;
    setLoading(true);
    api<ModelOptions>(`/api/documents/${modelId}/options`)
      .then((d) => {
        setData(d);
        onLoaded?.(d.groups);
        if (value === undefined && d.groups.length) onChange?.(d.defaults);
      })
      .catch(() => setData(null))
      .finally(() => setLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [modelId]);

  if (loading) return <Spin size="small" />;
  if (!data || !data.groups.length) return null;
  const ids = value ?? [];
  const errors = validateOptions(data.groups, ids);
  const setGroup = (g: OptionGroup, picked: number[]) => {
    const others = ids.filter((i) => !g.values.some((v) => v.id === i));
    onChange?.([...others, ...picked]);
  };

  return (
    <Space direction="vertical" size={6} style={{ width: "100%" }} data-testid="option-picker">
      {data.groups.map((g) => {
        const picked = g.values.filter((v) => ids.includes(v.id)).map((v) => v.id);
        return (
          <Space key={g.id} align="start" wrap>
            <Typography.Text style={{ display: "inline-block", width: 120 }}>
              {g.required && <Typography.Text type="danger">* </Typography.Text>}
              {g.name}
            </Typography.Text>
            {g.mode === "single" ? (
              <Radio.Group
                disabled={disabled}
                value={picked[0] ?? 0}
                onChange={(e) => setGroup(g, e.target.value ? [e.target.value] : [])}
                data-testid={`opt-group-${g.code}`}
              >
                {g.values.map((v) => (
                  <Radio key={v.id} value={v.id} data-testid={`opt-${g.code}-${v.code}`}>
                    {v.name}
                  </Radio>
                ))}
                {!g.required && <Radio value={0}>不選</Radio>}
              </Radio.Group>
            ) : (
              <Checkbox.Group
                disabled={disabled}
                value={picked}
                onChange={(v) => setGroup(g, v as number[])}
                options={g.values.map((v) => ({ value: v.id, label: <span data-testid={`opt-${g.code}-${v.code}`}>{v.name}</span> }))}
              />
            )}
          </Space>
        );
      })}
      {errors.length > 0 && (
        <Alert type="error" showIcon message={errors.join("；")} data-testid="option-errors" style={{ padding: "4px 12px" }} />
      )}
    </Space>
  );
}
