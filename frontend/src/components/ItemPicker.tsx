"use client";

import { Select, Tag } from "antd";
import { useEffect, useRef, useState } from "react";
import PreferenceTag from "@/components/PreferenceTag";
import { api, DOC_STATES, type BomSearchItem } from "@/lib/api";

const keyOf = (i: BomSearchItem) => `${i.kind === "document" ? "d" : "p"}:${i.id}`;

/** 搜尋文件（3D／2D）與外購件，給 BOM 編輯使用。 */
export default function ItemPicker({
  value,
  onSelect,
  placeholder = "搜尋圖號、料號或名稱",
  style,
}: {
  value?: BomSearchItem | null;
  onSelect: (item: BomSearchItem) => void;
  placeholder?: string;
  style?: React.CSSProperties;
}) {
  const [items, setItems] = useState<BomSearchItem[]>(value ? [value] : []);
  const [loading, setLoading] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout>>();

  useEffect(() => () => clearTimeout(timer.current), []);

  const search = (q: string) => {
    clearTimeout(timer.current);
    if (!q.trim()) return;
    timer.current = setTimeout(async () => {
      setLoading(true);
      try {
        setItems(await api<BomSearchItem[]>(`/api/bom/items?q=${encodeURIComponent(q)}`));
      } finally {
        setLoading(false);
      }
    }, 250);
  };

  return (
    <Select
      showSearch
      filterOption={false}
      onSearch={search}
      loading={loading}
      placeholder={placeholder}
      style={{ minWidth: 260, ...style }}
      value={value ? keyOf(value) : undefined}
      notFoundContent={loading ? "搜尋中…" : "輸入關鍵字搜尋"}
      onChange={(k: string) => {
        const item = items.find((i) => keyOf(i) === k);
        if (item) onSelect(item);
      }}
      options={items.map((i) => ({
        value: keyOf(i),
        label: (
          <span>
            {i.kind === "document" ? (
              <Tag color="blue">文件</Tag>
            ) : (
              <Tag color="cyan">外購件</Tag>
            )}
            {i.number} {i.title}
            {i.kind === "document" && (
              <Tag style={{ marginLeft: 6 }} color={DOC_STATES[i.state].color}>
                {DOC_STATES[i.state].label}
              </Tag>
            )}
            <span style={{ marginLeft: 6 }}>
              <PreferenceTag mark={i} showNote={false} />
            </span>
            {!!i.uses && <span style={{ color: "#8c8c8c", fontSize: 12 }}>用在 {i.uses} 個組立</span>}
          </span>
        ),
      }))}
    />
  );
}
