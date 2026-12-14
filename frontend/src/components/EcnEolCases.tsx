"use client";

import { Alert } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type EolCase } from "@/lib/api";

/** ECN 頁：來自哪個停產處理案（P46）。 */
export default function EcnEolCases({ ecnId }: { ecnId: number }) {
  const [rows, setRows] = useState<EolCase[]>([]);
  useEffect(() => {
    api<EolCase[]>(`/api/eol-cases?ecn_id=${ecnId}`)
      .then(setRows)
      .catch(() => setRows([]));
  }, [ecnId]);
  if (!rows.length) return null;
  return (
    <Alert
      type="info"
      showIcon
      data-testid="ecn-eol"
      message={
        <span>
          來自停產處理案：
          {rows.map((c, i) => (
            <span key={c.id}>
              {i > 0 && "、"}
              <Link href={`/eol/${c.id}`}>{c.number}</Link>（{c.part.part_number} {c.part.name}，{c.part.lifecycle_label}
              {c.alt_part ? `，改用 ${c.alt_part.part_number}` : ""}）
            </span>
          ))}
        </span>
      }
    />
  );
}
