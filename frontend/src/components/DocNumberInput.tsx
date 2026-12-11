"use client";

import { AutoComplete, Typography } from "antd";
import { useEffect, useState } from "react";
import { api, type DocType, type NumberCheck, type NumberItem } from "@/lib/api";

type Props = {
  value?: string;
  onChange?: (v: string) => void;
  docType: DocType;
  /** 選了自己預約的號碼時帶入品名、專案 */
  onPick?: (item: NumberItem) => void;
  /** 檢查結果（不能用時由表單擋下送出） */
  onCheck?: (c: NumberCheck | null) => void;
};

type Avail = { revision_start: string; revision_types: DocType[]; items: NumberItem[] };

/** 文件編號：下拉列出自己預約、還沒用的圖號，輸入時即時檢查能不能用。 */
export default function DocNumberInput({ value, onChange, docType, onPick, onCheck }: Props) {
  const [avail, setAvail] = useState<Avail | null>(null);
  const [check, setCheck] = useState<NumberCheck | null>(null);

  useEffect(() => {
    api<Avail>(`/api/numbers/mine-available?doc_type=${docType}`)
      .then(setAvail)
      .catch(() => setAvail(null));
  }, [docType]);

  useEffect(() => {
    const v = (value ?? "").trim();
    if (!v) {
      setCheck(null);
      onCheck?.(null);
      return;
    }
    const t = setTimeout(() => {
      api<NumberCheck>(`/api/numbers/check?number=${encodeURIComponent(v)}&doc_type=${docType}`)
        .then((c) => {
          setCheck(c);
          onCheck?.(c);
        })
        .catch(() => undefined);
    }, 300);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value, docType]);

  const withRev = (n: string) => (avail?.revision_types.includes(docType) ? n + avail.revision_start : n);
  const options = (avail?.items ?? []).map((it) => ({
    value: withRev(it.number),
    label: (
      <span>
        <b>{withRev(it.number)}</b>
        <Typography.Text type="secondary" style={{ marginLeft: 8 }}>
          {it.title || "（未填品名）"}
          {it.project ? `・${it.project.code}` : ""}
        </Typography.Text>
      </span>
    ),
  }));

  return (
    <div>
      <AutoComplete
        aria-label="文件編號"
        value={value}
        options={options}
        onChange={(v) => onChange?.(v)}
        onSelect={(v: string) => {
          const it = avail?.items.find((x) => withRev(x.number) === v);
          if (it) onPick?.(it);
        }}
        placeholder={options.length ? `選擇你預約的圖號（${options.length} 個），或輸入編號` : "例：RSH320AB0000"}
        filterOption={(input, opt) => String(opt?.value ?? "").toUpperCase().includes(input.toUpperCase())}
      />
      {check && check.message && (
        <Typography.Text
          data-testid="doc-number-check"
          type={check.ok ? (check.status === "mine" ? "success" : "secondary") : "danger"}
          style={{ fontSize: 12, display: "block", marginTop: 4 }}
        >
          {check.message}
        </Typography.Text>
      )}
    </div>
  );
}
