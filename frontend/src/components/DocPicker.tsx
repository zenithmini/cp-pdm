"use client";

import { Select, Tag } from "antd";
import { useEffect, useRef, useState } from "react";
import { api, DOC_STATES, type Doc, type DocRef } from "@/lib/api";

/** 多選文件（遠端搜尋圖號、名稱）。 */
export default function DocPicker({
  value,
  onChange,
  initial = [],
  placeholder = "輸入圖號或名稱搜尋",
  maxCount,
}: {
  value?: number[];
  onChange?: (ids: number[]) => void;
  initial?: DocRef[];
  placeholder?: string;
  maxCount?: number;
}) {
  const [options, setOptions] = useState<{ value: number; label: React.ReactNode; text: string }[]>(
    initial.map((d) => ({ value: d.id, label: `${d.doc_number} ${d.title}`, text: `${d.doc_number} ${d.title}` })),
  );
  const [loading, setLoading] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout>>();

  const search = (q: string) => {
    clearTimeout(timer.current);
    timer.current = setTimeout(async () => {
      setLoading(true);
      try {
        const sp = new URLSearchParams({ limit: "30", include_obsolete: "false" });
        if (q) sp.set("q", q);
        const page = await api<{ items: Doc[] }>(`/api/documents?${sp}`);
        setOptions((prev) => {
          const keep = prev.filter((o) => value?.includes(o.value));
          const fresh = page.items
            .filter((d) => !keep.some((k) => k.value === d.id))
            .map((d) => ({
              value: d.id,
              text: `${d.doc_number} ${d.title}`,
              label: (
                <span>
                  {d.doc_number} {d.title} <Tag color={DOC_STATES[d.state].color}>{DOC_STATES[d.state].label}</Tag>
                </span>
              ),
            }));
          return [...keep, ...fresh];
        });
      } finally {
        setLoading(false);
      }
    }, 250);
  };

  useEffect(() => {
    search("");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <Select
      mode="multiple"
      maxCount={maxCount}
      value={value}
      onChange={onChange}
      options={options}
      filterOption={false}
      onSearch={search}
      loading={loading}
      placeholder={placeholder}
      optionLabelProp="text"
      style={{ width: "100%" }}
    />
  );
}
