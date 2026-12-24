"use client";

import { BulbOutlined } from "@ant-design/icons";
import { Card, List, Space, Tag, Typography } from "antd";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import PreferenceTag from "@/components/PreferenceTag";
import ReuseThumb from "@/components/ReuseThumb";
import { api, type ReuseCandidate, type ReuseRecommendIn } from "@/lib/api";

/** 依品名、規格推薦現有料號（優選件、常用件排前面）。輸入停頓 400ms 後查詢；沒有結果時不顯示。 */
export default function ReuseSuggest({
  query,
  title = "現有相似料號",
  hint,
  onResult,
  onPick,
  pickLabel = "改用這個",
  testid = "reuse-suggest",
}: {
  query: ReuseRecommendIn;
  title?: string;
  hint?: string;
  onResult?: (items: ReuseCandidate[]) => void;
  onPick?: (c: ReuseCandidate) => void;
  pickLabel?: string;
  testid?: string;
}) {
  const [items, setItems] = useState<ReuseCandidate[]>([]);
  const timer = useRef<ReturnType<typeof setTimeout>>();
  const key = JSON.stringify(query);
  const resultRef = useRef(onResult);
  resultRef.current = onResult;

  useEffect(() => {
    clearTimeout(timer.current);
    const text = `${query.name ?? ""}${query.spec ?? ""}`.trim();
    const hasParams = !!query.family_id && Object.values(query.params ?? {}).some((v) => v !== null && v !== undefined && v !== "");
    if (text.length < 2 && !hasParams) {
      setItems([]);
      resultRef.current?.([]);
      return;
    }
    timer.current = setTimeout(() => {
      api<{ items: ReuseCandidate[] }>("/api/reuse/recommend", { method: "POST", json: { limit: 6, ...query } })
        .then((r) => {
          setItems(r.items);
          resultRef.current?.(r.items);
        })
        .catch(() => setItems([]));
    }, 400);
    return () => clearTimeout(timer.current);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  if (!items.length) return null;
  return (
    <Card
      size="small"
      data-testid={testid}
      style={{ marginBottom: 16, borderColor: "#91caff" }}
      title={
        <Space>
          <BulbOutlined style={{ color: "var(--cp-accent)" }} />
          {title}
          <Typography.Text type="secondary" style={{ fontWeight: 400, fontSize: 12 }}>
            {hint ?? "先看看有沒有現成的，可以減少重複出圖與料號"}
          </Typography.Text>
        </Space>
      }
    >
      <List
        size="small"
        dataSource={items}
        renderItem={(c) => (
          <List.Item
            data-testid={`${testid}-item`}
            actions={[
              onPick ? (
                <a key="pick" onClick={() => onPick(c)}>
                  {pickLabel}
                </a>
              ) : (
                <Link key="open" href={c.link} target="_blank">
                  開啟
                </Link>
              ),
            ]}
          >
            <List.Item.Meta
              avatar={<ReuseThumb c={c} />}
              title={
                <Space size={4} wrap>
                  <Link href={c.link} target="_blank" style={{ fontFamily: "monospace" }}>
                    {c.number}
                  </Link>
                  <span>{c.name}</span>
                  {c.material && <Tag style={{ marginInlineEnd: 0 }}>{c.material}</Tag>}
                  <PreferenceTag mark={c} />
                  <Typography.Text type={c.uses ? undefined : "secondary"} style={{ fontSize: 12 }}>
                    {c.uses ? `用在 ${c.uses} 個組立` : "尚未用在 BOM"}
                  </Typography.Text>
                </Space>
              }
              description={
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  {(c.reasons ?? []).filter((r) => !r.startsWith("用在")).join("・")}
                  {c.preference === "restricted" && c.alt ? `・建議改用 ${c.alt.number} ${c.alt.name}` : ""}
                </Typography.Text>
              }
            />
          </List.Item>
        )}
      />
    </Card>
  );
}
