"use client";

import { CheckSquareOutlined, BorderOutlined } from "@ant-design/icons";
import { Card, Space, Tag, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { LESSON_SEVERITY, type ReviewChecklist } from "@/lib/api";

/** 審核單上的「送審前檢查」：設計人送出時勾選的項目。 */
export default function ReviewChecklistCard({ data }: { data: ReviewChecklist }) {
  const groups: { name: string; items: ReviewChecklist["items"] }[] = [];
  for (const i of data.items) {
    const g = groups.find((x) => x.name === i.group) ?? (groups.push({ name: i.group, items: [] }), groups[groups.length - 1]);
    g.items.push(i);
  }
  return (
    <Card
      title="送審前檢查"
      data-testid="review-checklist"
      extra={
        <Space>
          <Typography.Text type="secondary">
            {data.by} 於 {dayjs(data.confirmed_at).format("YYYY-MM-DD HH:mm")} 確認
          </Typography.Text>
          {data.missing > 0 ? <Tag color="gold">{data.missing} 項未勾選</Tag> : <Tag color="green">已全部確認</Tag>}
        </Space>
      }
    >
      {groups.map((g) => (
        <div key={g.name} style={{ marginBottom: 12 }}>
          <Typography.Text strong>{g.name}</Typography.Text>
          <div style={{ paddingLeft: 8, marginTop: 4 }}>
            {g.items.map((i) => (
              <div key={i.key} style={{ marginBottom: 4 }}>
                <Space align="start">
                  {i.checked ? (
                    <CheckSquareOutlined style={{ color: "#52c41a" }} />
                  ) : (
                    <BorderOutlined style={{ color: i.required ? "#faad14" : "#bfbfbf" }} />
                  )}
                  <span>
                    {i.severity && <Tag color={LESSON_SEVERITY[i.severity].color}>{LESSON_SEVERITY[i.severity].label}</Tag>}
                    {i.kind === "lesson" && i.number ? <Link href={`/lessons?q=${encodeURIComponent(i.number)}`}>{i.text}</Link> : i.text}
                    {i.documents.length > 0 && (
                      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                        {" "}
                        （{i.documents.join("、")}）
                      </Typography.Text>
                    )}
                    {i.recommendation && <div style={{ color: "#595959", fontSize: 13 }}>下次怎麼做：{i.recommendation}</div>}
                  </span>
                </Space>
              </div>
            ))}
          </div>
        </div>
      ))}
    </Card>
  );
}
