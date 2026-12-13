"use client";

import { Card, Collapse, Segmented, Space, Typography } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { ChangeTags, CompareTable, SummaryBar } from "@/components/BomCompare";
import { api, type EcnBomDiff as Diff } from "@/lib/api";

/** ECN 頁「BOM 差異」：受影響組立的原版次發行版 vs ECN 開出的新版本。 */
export default function EcnBomDiff({ ecnId, refreshKey }: { ecnId: number; refreshKey: string }) {
  const [data, setData] = useState<Diff | null>(null);
  const [mode, setMode] = useState<"tree" | "flat">("tree");
  useEffect(() => {
    api<Diff>(`/api/changes/ecn/${ecnId}/bom-diff`)
      .then(setData)
      .catch(() => setData(null));
  }, [ecnId, refreshKey]);

  if (!data || !data.executed || !data.items.length) return null;
  return (
    <Card
      title="BOM 差異"
      data-testid="ecn-bom-diff"
      extra={
        <Segmented
          size="small"
          value={mode}
          onChange={(v) => setMode(v as "tree" | "flat")}
          options={[
            { value: "tree", label: "第一階" },
            { value: "flat", label: "總量" },
          ]}
        />
      }
    >
      <Collapse
        defaultActiveKey={data.items.map((i) => String(i.document_id))}
        items={data.items.map((i) => {
          const s = mode === "flat" ? i.flat_summary : i.summary;
          const changed = (["added", "removed", "qty", "revision", "unit"] as const).filter((k) => s[k]);
          return {
            key: String(i.document_id),
            label: (
              <Space wrap>
                <strong>{i.left.number}</strong>
                <span>{i.title}</span>
                <span>
                  {i.left.label} → {i.right.label}
                </span>
                {changed.length ? <ChangeTags changes={[...changed]} /> : <Typography.Text type="secondary">BOM 沒有變更</Typography.Text>}
              </Space>
            ),
            extra: (
              <Link
                href={`/documents/${i.document_id}?tab=bom&view=compare&left=${i.left.version_id}&right=${i.right.version_id}`}
                onClick={(e) => e.stopPropagation()}
              >
                開啟完整比較
              </Link>
            ),
            children: (
              <Space direction="vertical" size={12} style={{ width: "100%" }}>
                <SummaryBar s={s} flat={mode === "flat"} />
                <CompareTable rows={(mode === "flat" ? i.flat_rows : i.rows).map((r) => ({ ...r, children: undefined }))} flat={mode === "flat"} />
              </Space>
            ),
          };
        })}
      />
      <Typography.Paragraph type="secondary" style={{ marginTop: 8, marginBottom: 0, fontSize: 12 }}>
        比較原版次的發行版與 ECN 開出的新版本；新版本修改中時以目前內容比較。
      </Typography.Paragraph>
    </Card>
  );
}
