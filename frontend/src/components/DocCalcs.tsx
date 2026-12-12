"use client";

import { Alert, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { CalcLinkTable } from "@/components/CalcSheetPanel";
import { api, type CalcLink, type CalcSettings } from "@/lib/api";

export interface DocCalcsData {
  items: CalcLink[];
  pending: number;
  config: CalcSettings;
}

/** 一般文件頁「計算書」分頁：這份零件或組立背後的計算書、關鍵結果與狀態。 */
export default function DocCalcs({ docId, editable, onChanged }: { docId: number; editable: boolean; onChanged?: () => void }) {
  const [data, setData] = useState<DocCalcsData | null>(null);
  const load = useCallback(() => {
    api<DocCalcsData>(`/api/documents/${docId}/calcs`)
      .then(setData)
      .catch(() => setData({ items: [], pending: 0, config: { enabled: true, on_submit: "warn", notify_on_release: true } }));
  }, [docId]);
  useEffect(load, [load]);

  const pending = data?.items.filter((x) => x.status === "pending").length ?? 0;
  return (
    <>
      {pending > 0 && (
        <Alert
          style={{ marginBottom: 12 }}
          type={data?.config.on_submit === "block" ? "error" : "warning"}
          showIcon
          data-testid="doc-calcs-pending"
          message={`有 ${pending} 份計算書待確認`}
          description={
            data?.config.on_submit === "block"
              ? "這份文件改版後還沒確認計算是否仍適用；管理員已設定待確認時不能送審。"
              : "這份文件改版後還沒確認計算是否仍適用；送審時會提醒審核者。"
          }
        />
      )}
      <CalcLinkTable
        rows={data?.items ?? []}
        loading={data === null}
        side="target"
        canEdit={editable}
        onChanged={() => {
          load();
          onChanged?.();
        }}
      />
      <Typography.Paragraph type="secondary" style={{ marginTop: 8, marginBottom: 0 }}>
        計算書在計算書文件的「計算資料」分頁關聯到零件或組立。<Link href="/calcs">看全部計算書</Link>
      </Typography.Paragraph>
    </>
  );
}
