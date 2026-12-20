"use client";

import {
  CheckCircleFilled,
  CloseCircleFilled,
  ExclamationCircleFilled,
  FilePdfOutlined,
  FileTextOutlined,
  LoginOutlined,
  NotificationOutlined,
  StopOutlined,
  TabletOutlined,
  WarningFilled,
} from "@ant-design/icons";
import { Alert, Button, Card, Descriptions, List, Result, Space, Spin, Tag, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import FieldReportForm from "@/components/FieldReportForm";
import { auth, fileUrl, type QrLookup, type QrVerdict } from "@/lib/api";

const VERDICT: Record<QrVerdict, { color: string; bg: string; icon: React.ReactNode; text: (r: QrLookup) => string; hint: string }> = {
  latest: {
    color: "#237804",
    bg: "#f6ffed",
    icon: <CheckCircleFilled />,
    text: () => "最新版，可使用",
    hint: "手上這張是目前有效的最新發行版。",
  },
  superseded: {
    color: "#a8071a",
    bg: "#fff1f0",
    icon: <CloseCircleFilled />,
    text: (r) => `已有新版 ${r.latest?.revision ?? ""}，請勿使用`,
    hint: "手上這張是舊版，請向設計單位索取最新版圖面。",
  },
  obsolete: {
    color: "#434343",
    bg: "#f5f5f5",
    icon: <StopOutlined />,
    text: () => "已作廢",
    hint: "這份圖面已經作廢，請勿使用。",
  },
  unreleased: {
    color: "#ad4e00",
    bg: "#fff7e6",
    icon: <ExclamationCircleFilled />,
    text: () => "未發行版本",
    hint: "這不是正式發行的圖面，只能參考。",
  },
};

const STATE_NOTE: Record<string, string> = {
  in_work: "設計單位已開新版次修改中",
  in_review: "新版次審核中",
};

function day(v: string | null | undefined) {
  return v ? dayjs(v).format("YYYY-MM-DD") : "—";
}

/** 圖面 QR 碼查詢頁（P25）：手機掃描圖面上的 QR 碼後開啟，不需要登入。 */
export default function QrPage() {
  const { token } = useParams<{ token: string }>();
  const [data, setData] = useState<QrLookup | null>(null);
  const [error, setError] = useState<{ status: number; message: string } | null>(null);
  const [reporting, setReporting] = useState(false);

  useEffect(() => {
    const headers: Record<string, string> = {};
    if (auth.token) headers.Authorization = `Bearer ${auth.token}`;
    fetch(`/api/qr/${encodeURIComponent(token)}`, { headers })
      .then(async (res) => {
        const body = await res.json().catch(() => null);
        if (!res.ok) setError({ status: res.status, message: typeof body?.detail === "string" ? body.detail : "查詢失敗" });
        else setData(body as QrLookup);
      })
      .catch(() => setError({ status: 0, message: "連不到 PDM，請確認手機已連上公司網路或 VPN" }));
  }, [token]);

  const loginHref = `/login?next=${encodeURIComponent(`/q/${token}`)}`;
  const wrap = (children: React.ReactNode) => (
    <div style={{ maxWidth: 480, margin: "0 auto", padding: 16, minHeight: "100vh", background: "#f5f5f5" }}>
      <Typography.Text type="secondary">PDM 圖面查詢</Typography.Text>
      <div style={{ marginTop: 8 }}>{children}</div>
    </div>
  );

  if (error) {
    return wrap(
      <Result
        status={error.status === 404 ? "warning" : "info"}
        title={error.message}
        subTitle={error.status === 404 ? "QR 碼可能印壞了，或不是本系統的圖面。" : undefined}
        extra={
          error.status === 401 ? (
            <Link href={loginHref}>
              <Button type="primary" icon={<LoginOutlined />}>
                登入
              </Button>
            </Link>
          ) : null
        }
      />,
    );
  }
  if (!data) return wrap(<Spin />);

  const v = VERDICT[data.verdict];
  return wrap(
    <Space direction="vertical" size={12} style={{ width: "100%" }}>
      <div
        data-testid="qr-verdict"
        style={{ background: v.bg, border: `2px solid ${v.color}`, borderRadius: 8, padding: "20px 16px", color: v.color, textAlign: "center" }}
      >
        <div style={{ fontSize: 40, lineHeight: 1 }}>{v.icon}</div>
        <div style={{ fontSize: 24, fontWeight: 700, marginTop: 8 }}>{v.text(data)}</div>
        <div style={{ marginTop: 6 }}>{v.hint}</div>
      </div>

      {data.changes.length > 0 && (
        <Alert
          type="warning"
          showIcon
          icon={<WarningFilled />}
          message="有變更進行中，可能即將改版"
          description={
            <List
              size="small"
              dataSource={data.changes}
              renderItem={(c) => (
                <List.Item style={{ padding: "4px 0" }}>
                  <Space wrap size={4}>
                    <Tag>{c.label}</Tag>
                    {c.link ? <Link href={c.link}>{c.number}</Link> : c.number}
                    {c.title && <span>{c.title}</span>}
                  </Space>
                </List.Item>
              )}
            />
          }
        />
      )}
      {data.verdict === "latest" && STATE_NOTE[data.state] && data.changes.length === 0 && (
        <Alert type="info" showIcon message={STATE_NOTE[data.state]} />
      )}

      <Card size="small">
        <Descriptions column={1} size="small">
          <Descriptions.Item label="圖號">{data.number || "—"}</Descriptions.Item>
          <Descriptions.Item label="品名">{data.title}</Descriptions.Item>
          <Descriptions.Item label="手上這張">
            {data.scanned.revision} 版・發行 {day(data.scanned.released_at)}
          </Descriptions.Item>
          <Descriptions.Item label="最新發行版">
            {data.latest ? `${data.latest.revision} 版・發行 ${day(data.latest.released_at)}` : "尚未發行"}
          </Descriptions.Item>
        </Descriptions>
      </Card>

      {data.report_enabled &&
        (reporting ? (
          <FieldReportForm token={token} data={data} onCancel={() => setReporting(false)} />
        ) : (
          <Button block size="large" danger icon={<NotificationOutlined />} onClick={() => setReporting(true)}>
            回報圖面問題
          </Button>
        ))}

      {data.logged_in ? (
        <Space direction="vertical" style={{ width: "100%" }}>
          {data.document_id && data.latest_version_id && (
            <a href={fileUrl(data.document_id, data.latest_version_id, "preview")} target="_blank" rel="noreferrer">
              <Button type="primary" block size="large" icon={<FilePdfOutlined />}>
                開啟最新版 PDF
              </Button>
            </a>
          )}
          {data.document_id && (
            <Link href={`/documents/${data.document_id}`}>
              <Button block icon={<FileTextOutlined />}>
                文件頁
              </Button>
            </Link>
          )}
          {data.document_id && data.latest_version_id && (
            <Link href={`/shop?d=${data.document_id}&src=scan${data.verdict === "superseded" ? `&old=${data.scanned.revision}` : ""}`}>
              <Button block icon={<TabletOutlined />}>
                在車間模式開啟
              </Button>
            </Link>
          )}
        </Space>
      ) : (
        <Link href={loginHref}>
          <Button block size="large" icon={<LoginOutlined />}>
            登入查看圖面
          </Button>
        </Link>
      )}
    </Space>,
  );
}
