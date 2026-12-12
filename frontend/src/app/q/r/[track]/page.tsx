"use client";

import { Alert, Card, Descriptions, Result, Space, Spin, Tag, Timeline, Typography } from "antd";
import dayjs from "dayjs";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import { FIELD_REPORT_STATUS, type FieldReportTrack } from "@/lib/api";

function time(v: string | null | undefined) {
  return v ? dayjs(v).format("YYYY-MM-DD HH:mm") : "—";
}

/** 現場回報追蹤頁（P26）：回報者用送出後拿到的連結查看處理進度，不需要登入。 */
export default function TrackPage() {
  const { track } = useParams<{ track: string }>();
  const [data, setData] = useState<FieldReportTrack | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    fetch(`/api/field-reports/track/${encodeURIComponent(track)}`)
      .then(async (res) => {
        const body = await res.json().catch(() => null);
        if (!res.ok) setError(typeof body?.detail === "string" ? body.detail : "查詢失敗");
        else setData(body as FieldReportTrack);
      })
      .catch(() => setError("連不到 PDM，請確認手機已連上公司網路或 VPN"));
  }, [track]);

  const wrap = (children: React.ReactNode) => (
    <div style={{ maxWidth: 480, margin: "0 auto", padding: 16, minHeight: "100vh", background: "#f5f5f5" }}>
      <Typography.Text type="secondary">PDM 現場回報追蹤</Typography.Text>
      <div style={{ marginTop: 8 }}>{children}</div>
    </div>
  );

  if (error) return wrap(<Result status="warning" title={error} subTitle="連結可能不完整；也可以提供單號請設計單位查詢。" />);
  if (!data) return wrap(<Spin />);

  const st = FIELD_REPORT_STATUS[data.status];
  return wrap(
    <Space direction="vertical" size={12} style={{ width: "100%" }}>
      <Card size="small" data-testid="fr-track">
        <Space align="center" style={{ justifyContent: "space-between", width: "100%" }}>
          <Typography.Title level={4} style={{ margin: 0 }}>
            {data.number}
          </Typography.Title>
          <Tag color={st.color} style={{ fontSize: 16, padding: "4px 10px" }}>
            {st.label}
          </Tag>
        </Space>
        <Descriptions column={1} size="small" style={{ marginTop: 8 }}>
          <Descriptions.Item label="圖面">
            {data.document.number} {data.document.title}（{data.document.revision} 版）
          </Descriptions.Item>
          <Descriptions.Item label="類別">{data.category_label}</Descriptions.Item>
          <Descriptions.Item label="回報時間">{time(data.created_at)}</Descriptions.Item>
          {data.assignee && <Descriptions.Item label="處理人">{data.assignee}</Descriptions.Item>}
          {data.photo_count > 0 && <Descriptions.Item label="照片">{data.photo_count} 張</Descriptions.Item>}
        </Descriptions>
        <Typography.Paragraph style={{ whiteSpace: "pre-wrap", marginTop: 8, marginBottom: 0 }}>{data.description}</Typography.Paragraph>
      </Card>

      {data.ecr_number && (
        <Alert type="info" showIcon message={`已轉成工程變更 ${data.ecr_number}`} description="設計單位會依變更流程修改圖面，新版發行後請改用新版。" />
      )}
      {data.resolution && data.status === "resolved" && (
        <Alert type="success" showIcon message="已結案" description={<span style={{ whiteSpace: "pre-wrap" }}>{data.resolution}</span>} />
      )}

      <Card size="small" title="設計單位回覆">
        {data.replies.length === 0 ? (
          <Typography.Text type="secondary">尚未回覆</Typography.Text>
        ) : (
          <Timeline
            items={data.replies.map((r) => ({
              children: (
                <div>
                  <Typography.Text type="secondary">
                    {r.by}・{time(r.created_at)}
                  </Typography.Text>
                  <div style={{ whiteSpace: "pre-wrap" }}>{r.body}</div>
                </div>
              ),
            }))}
          />
        )}
      </Card>
    </Space>,
  );
}
