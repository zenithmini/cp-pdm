"use client";

import { Alert, Empty, Image, Space, Spin, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import PreferenceTag from "@/components/PreferenceTag";
import { api, DOC_STATES, DOC_TYPES, fileUrl, PART_STATUS, type SimilarItem } from "@/lib/api";

/** 相似件：3D 外形特徵＋名稱相似度（文件），規格距離＋品名型號（外購件）。不需要 AI。 */
export default function SimilarItems({ kind, id }: { kind: "document" | "part"; id: number }) {
  const [items, setItems] = useState<SimilarItem[] | null>(null);
  const [hint, setHint] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (kind === "document") {
      api<{ items: SimilarItem[]; geometry_hint: string | null }>(`/api/documents/${id}/similar`)
        .then((r) => {
          setItems(r.items);
          setHint(r.geometry_hint);
        })
        .catch((e) => setError(e.message));
    } else {
      api<SimilarItem[]>(`/api/parts/${id}/similar`)
        .then(setItems)
        .catch((e) => setError(e.message));
    }
  }, [kind, id]);

  if (error) return <Alert type="error" message={error} />;
  if (!items) return <Spin />;
  return (
    <Space direction="vertical" style={{ width: "100%" }}>
      {hint && <Alert type="info" showIcon message={hint} />}
      {kind === "document" && (
        <Link href={`/part-search?tab=geometry&doc=${id}`} data-testid="similar-library-search">
          在整個庫中搜尋 3D 外形相似件（可加尺寸、材質、零件族篩選）→
        </Link>
      )}
      {items.length === 0 ? (
        <Empty description="沒有找到相似的項目" />
      ) : (
        <Table<SimilarItem>
          rowKey="id"
          size="small"
          pagination={false}
          dataSource={items}
          columns={[
            ...(kind === "document"
              ? [
                  {
                    title: "",
                    width: 72,
                    render: (_: unknown, r: SimilarItem) =>
                      r.has_thumbnail && r.version_id ? (
                        <Image src={fileUrl(r.id, r.version_id, "thumbnail")} width={56} height={56} style={{ objectFit: "contain" }} preview={false} alt="" />
                      ) : null,
                  },
                ]
              : []),
            {
              title: kind === "document" ? "圖號" : "料號",
              width: 170,
              render: (_, r) => <Link href={kind === "document" ? `/documents/${r.id}` : `/parts/${r.id}`}>{r.number}</Link>,
            },
            {
              title: "名稱",
              render: (_, r) => (
                <Space size={4} wrap>
                  {r.title}
                  {r.doc_type && <Tag>{DOC_TYPES[r.doc_type]}</Tag>}
                  {r.state && <Tag color={DOC_STATES[r.state].color}>{DOC_STATES[r.state].label}</Tag>}
                  {r.status && r.status !== "active" && <Tag color={PART_STATUS[r.status].color}>{PART_STATUS[r.status].label}</Tag>}
                  {r.model_no && <Typography.Text type="secondary">{[r.manufacturer, r.model_no].filter(Boolean).join(" ")}</Typography.Text>}
                  <PreferenceTag mark={r} />
                  {!!r.uses && <Typography.Text type="secondary">用在 {r.uses} 個組立</Typography.Text>}
                </Space>
              ),
            },
            { title: "相似度", dataIndex: "score", width: 90, render: (s: number) => `${Math.round(s * 100)}%` },
            { title: "依據", render: (_, r) => r.reasons.join("、") },
          ]}
        />
      )}
    </Space>
  );
}
