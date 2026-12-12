"use client";

import { Button, Descriptions, Space, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { LESSON_SEVERITY, LESSON_SOURCES, type Lesson } from "@/lib/api";

export function LessonDetail({ x }: { x: Lesson }) {
  return (
    <Descriptions size="small" column={1} bordered labelStyle={{ width: 110 }}>
      {x.problem && <Descriptions.Item label="發生了什麼"><span style={{ whiteSpace: "pre-wrap" }}>{x.problem}</span></Descriptions.Item>}
      {x.cause && <Descriptions.Item label="原因"><span style={{ whiteSpace: "pre-wrap" }}>{x.cause}</span></Descriptions.Item>}
      {x.recommendation && (
        <Descriptions.Item label="下次怎麼做"><span style={{ whiteSpace: "pre-wrap" }}>{x.recommendation}</span></Descriptions.Item>
      )}
      {x.documents.length > 0 && (
        <Descriptions.Item label="關聯文件">
          <Space wrap>
            {x.documents.map((d) => (
              <Link key={d.id} href={`/documents/${d.id}`}>
                {d.number} {d.title}
              </Link>
            ))}
          </Space>
        </Descriptions.Item>
      )}
      <Descriptions.Item label="建立">
        {x.created_by}・{x.created_at.slice(0, 10)}
      </Descriptions.Item>
    </Descriptions>
  );
}

export function SourceLink({ x }: { x: Lesson }) {
  if (x.source.type === "manual") return <Typography.Text type="secondary">手動</Typography.Text>;
  const text = `${LESSON_SOURCES[x.source.type] ?? x.source.type} ${x.source.label}`;
  return x.source.link ? <Link href={x.source.link}>{text}</Link> : <span>{text}</span>;
}

/** 經驗條目表格；點列展開完整內容。 */
export default function LessonTable({
  rows,
  loading,
  total,
  page,
  onPage,
  onEdit,
  onToggle,
  compact,
}: {
  rows: Lesson[];
  loading?: boolean;
  total?: number;
  page?: number;
  onPage?: (p: number) => void;
  onEdit?: (x: Lesson) => void;
  onToggle?: (x: Lesson) => void;
  compact?: boolean;
}) {
  return (
    <Table<Lesson>
      rowKey="id"
      size="middle"
      loading={loading}
      dataSource={rows}
      scroll={{ x: compact ? 880 : 1020 }}
      pagination={onPage ? { current: page, total, pageSize: 50, onChange: onPage, showSizeChanger: false } : false}
      expandable={{ expandedRowRender: (x) => <LessonDetail x={x} />, expandRowByClick: true }}
      columns={[
        { title: "編號", dataIndex: "number", width: 100, render: (v) => <span style={{ whiteSpace: "nowrap" }}>{v}</span> },
        {
          title: "標題",
          dataIndex: "title",
          width: compact ? 280 : 300,
          render: (v, x) => (
            <Space direction="vertical" size={0} style={{ width: "100%" }}>
              <span>
                {v} {x.linked && <Tag color="blue">關聯此文件</Tag>}
                {x.status === "archived" && <Tag>已封存</Tag>}
              </span>
              {x.recommendation && (
                <Typography.Text type="secondary" ellipsis style={{ display: "block", maxWidth: compact ? 260 : 280 }}>
                  下次：{x.recommendation}
                </Typography.Text>
              )}
            </Space>
          ),
        },
        {
          title: "嚴重度",
          dataIndex: "severity",
          width: 80,
          render: (v: Lesson["severity"]) => <Tag color={LESSON_SEVERITY[v].color}>{LESSON_SEVERITY[v].label}</Tag>,
        },
        {
          title: "標籤",
          dataIndex: "tags",
          width: 120,
          render: (v: string[]) => (
            <Space size={[0, 4]} wrap>
              {v.map((t) => (
                <Tag key={t}>{t}</Tag>
              ))}
            </Space>
          ),
        },
        ...(compact ? [] : [{ title: "適用範圍", dataIndex: "scope", width: 140 }]),
        { title: "來源", width: 140, render: (_: unknown, x: Lesson) => <SourceLink x={x} /> },
        ...(onEdit || onToggle
          ? [
              {
                title: "",
                width: 120,
                fixed: "right" as const,
                render: (_: unknown, x: Lesson) =>
                  x.can_edit && (
                    <Space onClick={(e) => e.stopPropagation()}>
                      {onEdit && x.status === "active" && (
                        <Button size="small" onClick={() => onEdit(x)}>
                          編輯
                        </Button>
                      )}
                      {onToggle && (
                        <Button size="small" onClick={() => onToggle(x)}>
                          {x.status === "active" ? "封存" : "恢復"}
                        </Button>
                      )}
                    </Space>
                  ),
              },
            ]
          : []),
      ]}
    />
  );
}
