"use client";

import { CheckOutlined, CustomerServiceOutlined, DiffOutlined, RollbackOutlined, UserAddOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Checkbox, Descriptions, Image, Input, Modal, Space, Spin, Tag, Timeline, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import QualityFromSource from "@/components/QualityFromSource";
import FieldReportMachine from "@/components/FieldReportMachine";
import LessonFromSource from "@/components/LessonFromSource";
import { api, FIELD_REPORT_STATUS, type FieldReport, type ServiceOrder } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

function time(v: string | null | undefined) {
  return v ? dayjs(v).format("YYYY-MM-DD HH:mm") : "—";
}

export default function FieldReportPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const user = useCurrentUser();
  const editable = canEdit(user);
  const { message, modal } = App.useApp();
  const [r, setR] = useState<FieldReport | null>(null);
  const [reply, setReply] = useState("");
  const [publicReply, setPublicReply] = useState(true);
  const [resolving, setResolving] = useState(false);
  const [resolution, setResolution] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api<FieldReport>(`/api/field-reports/${id}`)
      .then(setR)
      .catch((e) => message.error(e.message));
  }, [id, message]);
  useEffect(load, [load]);

  async function act(path: string, json?: unknown) {
    setBusy(true);
    try {
      const out = await api<FieldReport>(`/api/field-reports/${id}/${path}`, { method: "POST", json });
      setR(out);
      return true;
    } catch (e) {
      message.error((e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  }

  function convert() {
    modal.confirm({
      title: "轉成 ECR？",
      content: "會建立一張 ECR 草稿，內容帶入回報說明與回報者，這筆回報改為「已轉 ECR」。",
      okText: "轉成 ECR",
      onOk: async () => {
        try {
          const out = await api<{ ecr_id: number; ecr_number: string }>(`/api/field-reports/${id}/convert`, { method: "POST" });
          message.success(`已建立 ${out.ecr_number}，請補充變更內容後送審`);
          router.push(`/changes/ecr/${out.ecr_id}`);
        } catch (e) {
          message.error((e as Error).message);
        }
      },
    });
  }

  function toService() {
    modal.confirm({
      title: "轉成服務工單？",
      content: `會為機台 ${r?.machine?.serial} 建立維修工單，帶入回報說明與照片；工單完成時會回覆這筆回報。`,
      okText: "轉服務工單",
      onOk: async () => {
        try {
          const o = await api<ServiceOrder>(`/api/service/orders/from-report/${id}`, { method: "POST", json: {} });
          message.success(`已建立 ${o.number}`);
          router.push(`/service/${o.id}`);
        } catch (e) {
          message.error((e as Error).message);
        }
      },
    });
  }

  if (!r) return <Spin />;
  const st = FIELD_REPORT_STATUS[r.status];
  const open = r.status === "open" || r.status === "acknowledged";
  const who = r.reporter.user?.display_name ?? r.reporter.name;

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card
        title={
          <Space>
            <span>現場回報 {r.number}</span>
            <Tag color={st.color}>{st.label}</Tag>
            <Tag>{r.category_label}</Tag>
          </Space>
        }
        extra={
          editable && (
            <Space wrap>
              <LessonFromSource sourceType="field_report" sourceId={r.id} />
              {r.status === "open" && (
                <Button icon={<UserAddOutlined />} loading={busy} onClick={() => act("acknowledge")}>
                  認領
                </Button>
              )}
              {open && (
                <Button icon={<CheckOutlined />} onClick={() => setResolving(true)}>
                  結案
                </Button>
              )}
              <QualityFromSource sourceType="field_report" sourceId={r.id} />
              {open && r.machine && (
                <Button icon={<CustomerServiceOutlined />} onClick={toService} data-testid="report-to-service">
                  轉服務工單
                </Button>
              )}
              {open && (
                <Button type="primary" icon={<DiffOutlined />} onClick={convert}>
                  轉成 ECR
                </Button>
              )}
              {r.status === "resolved" && (
                <Button icon={<RollbackOutlined />} loading={busy} onClick={() => act("reopen")}>
                  重新開啟
                </Button>
              )}
            </Space>
          )
        }
      >
        {r.old_version && (
          <Alert
            type="warning"
            showIcon
            style={{ marginBottom: 12 }}
            message={`回報的是舊版 ${r.version.revision}，最新發行版是 ${r.latest_revision}`}
            description="現場可能拿著舊圖加工或組裝；請先確認新版是否已修正，並提醒現場改用新版。"
          />
        )}
        {r.ecr && (
          <Alert
            type="info"
            showIcon
            style={{ marginBottom: 12 }}
            message={
              <span>
                已轉成 <Link href={`/changes/ecr/${r.ecr.id}`}>{r.ecr.number}</Link>
              </span>
            }
          />
        )}
        <Descriptions column={{ xs: 1, md: 2 }} size="small">
          <Descriptions.Item label="圖面">
            <Link href={`/documents/${r.document.id}`}>
              {r.version.full_number || r.document.doc_number} {r.document.title}
            </Link>
            <Tag style={{ marginLeft: 6 }}>{r.version.revision} 版</Tag>
          </Descriptions.Item>
          <Descriptions.Item label="回報時間">{time(r.created_at)}</Descriptions.Item>
          <Descriptions.Item label="回報者">
            {who}
            {r.reporter.company && `（${r.reporter.company}）`}
            {!r.reporter.user && (
              <Tag style={{ marginLeft: 6 }} color="default">
                未登入
              </Tag>
            )}
          </Descriptions.Item>
          <Descriptions.Item label="聯絡方式">{r.reporter.contact || "—"}</Descriptions.Item>
          <Descriptions.Item label="機台">
            <FieldReportMachine report={r} editable={editable} onChange={setR} />
          </Descriptions.Item>
          <Descriptions.Item label="處理人">{r.assignee?.display_name ?? "—"}</Descriptions.Item>
          {r.first_response_at && <Descriptions.Item label="首次回應">{time(r.first_response_at)}</Descriptions.Item>}
          {r.resolved_at && (
            <Descriptions.Item label="結案">
              {r.resolved_by?.display_name}・{time(r.resolved_at)}
            </Descriptions.Item>
          )}
        </Descriptions>
        <Typography.Paragraph style={{ whiteSpace: "pre-wrap", fontSize: 15, marginTop: 12 }}>{r.description}</Typography.Paragraph>
        {r.resolution && (
          <Alert type="success" showIcon message="結案說明" description={<span style={{ whiteSpace: "pre-wrap" }}>{r.resolution}</span>} />
        )}
        {(r.photos?.length ?? 0) > 0 && (
          <Image.PreviewGroup>
            <Space wrap style={{ marginTop: 12 }} data-testid="fr-photos">
              {r.photos!.map((p) => (
                <Image
                  key={p.n}
                  width={140}
                  height={140}
                  style={{ objectFit: "cover", borderRadius: 4 }}
                  src={`/api/field-reports/${r.id}/photos/${p.n}`}
                  alt={`照片 ${p.n}`}
                />
              ))}
            </Space>
          </Image.PreviewGroup>
        )}
      </Card>

      <Card title="回覆紀錄" size="small">
        {(r.replies?.length ?? 0) === 0 ? (
          <Typography.Text type="secondary">尚無回覆</Typography.Text>
        ) : (
          <Timeline
            items={r.replies!.map((x) => ({
              color: x.public ? "blue" : "gray",
              children: (
                <div>
                  <Space size={4}>
                    <Typography.Text strong>{x.user.display_name}</Typography.Text>
                    <Typography.Text type="secondary">{time(x.created_at)}</Typography.Text>
                    {!x.public && <Tag>僅內部</Tag>}
                  </Space>
                  <div style={{ whiteSpace: "pre-wrap" }}>{x.body}</div>
                </div>
              ),
            }))}
          />
        )}
        {editable && (
          <Space direction="vertical" style={{ width: "100%", marginTop: 8 }}>
            <Input.TextArea rows={3} maxLength={2000} value={reply} onChange={(e) => setReply(e.target.value)} placeholder="回覆內容" />
            <Space>
              <Checkbox checked={publicReply} onChange={(e) => setPublicReply(e.target.checked)}>
                回報者看得到（顯示在追蹤頁）
              </Checkbox>
              <Button
                type="primary"
                loading={busy}
                disabled={!reply.trim()}
                onClick={async () => {
                  if (await act("reply", { body: reply, public: publicReply })) setReply("");
                }}
              >
                送出回覆
              </Button>
            </Space>
          </Space>
        )}
      </Card>

      <Modal
        title="結案"
        open={resolving}
        okText="結案"
        okButtonProps={{ disabled: !resolution.trim(), loading: busy }}
        onCancel={() => setResolving(false)}
        onOk={async () => {
          if (await act("resolve", { resolution })) {
            setResolving(false);
            setResolution("");
          }
        }}
      >
        <Typography.Paragraph type="secondary">結案說明會顯示在回報者的追蹤頁。</Typography.Paragraph>
        <Input.TextArea
          rows={4}
          value={resolution}
          onChange={(e) => setResolution(e.target.value)}
          placeholder="例如：已確認圖面無誤，現場說明完畢／01 版已修正，請改用新版"
        />
      </Modal>
    </Space>
  );
}
