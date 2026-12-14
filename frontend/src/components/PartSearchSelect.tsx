"use client";

import { Select } from "antd";
import { useEffect, useRef, useState } from "react";
import LifecycleTag from "@/components/LifecycleTag";
import { api, type Part } from "@/lib/api";

/** 搜尋外購件（料號、品名、廠牌、型號），exclude 的 id 不列出。 */
export default function PartSearchSelect({
  value,
  onChange,
  exclude = [],
  placeholder = "搜尋料號、品名或型號",
  testid,
}: {
  value?: number | null;
  onChange?: (id: number | null) => void;
  exclude?: number[];
  placeholder?: string;
  testid?: string;
}) {
  const [items, setItems] = useState<Part[]>([]);
  const [loading, setLoading] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout>>();

  useEffect(() => () => clearTimeout(timer.current), []);

  const search = (q: string) => {
    clearTimeout(timer.current);
    if (!q.trim()) return;
    timer.current = setTimeout(async () => {
      setLoading(true);
      try {
        setItems((await api<{ total: number; items: Part[] }>(`/api/parts?limit=30&q=${encodeURIComponent(q)}`)).items);
      } finally {
        setLoading(false);
      }
    }, 250);
  };

  return (
    <Select
      showSearch
      allowClear
      filterOption={false}
      onSearch={search}
      loading={loading}
      placeholder={placeholder}
      value={value ?? undefined}
      onChange={(v) => onChange?.(v ?? null)}
      notFoundContent={loading ? "搜尋中…" : "輸入關鍵字搜尋"}
      data-testid={testid}
      options={items
        .filter((p) => !exclude.includes(p.id))
        .map((p) => ({
          value: p.id,
          label: (
            <span>
              {p.part_number} {p.name}
              {p.model_no ? `（${p.manufacturer} ${p.model_no}）` : ""} <LifecycleTag lifecycle={p.lifecycle} />
            </span>
          ),
        }))}
    />
  );
}
