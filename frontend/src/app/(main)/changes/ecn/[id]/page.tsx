"use client";

import { ArrowLeftOutlined, ThunderboltOutlined } from "@ant-design/icons";
import { App, Alert, Button, Card, Descriptions, Popconfirm, Space, Spin, Table, Tag } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import HoursSummary from "@/components/HoursSummary";
import EcnEffectivityPanel from "@/components/EcnEffectivityPanel";
import { api, DOC_STATES, ECN_STATUS, REVIEW_STATUS, type ECN, type ImpactResult } from "@/lib/api";
import ImpactPanel from "@/components/ImpactPanel";
import ReissueCard from "@/components/ReissueCard";
import EcnBomDiff from "@/components/EcnBomDiff";
import EcnEolCases from "@/components/EcnEolCases";
import EcnMachines from "@/components/EcnMachines";
import { can, canEdit, useCurrentUser } from "@/lib/session";
import EcnSummary from "@/components/ai/EcnSummary";
import { EcrChecklistCard } from "@/components/EcrAi";

const fmt = (t: string) => dayjs(t).format("YYYY-MM-DD HH:mm");
type Item = ECN["items"][number];

export default function ECNPage() {
  const { id } = useParams<{ id: string }>();
  const user = useCurrentUser();
  const { message } = App.useApp();
  const [n, setN] = useState<ECN | null>(null);
  const [busy, setBusy] = useState(false);

  const [impact, setImpact] = useState<ImpactResult | null>(null);
  const load = useCallback(async () => {
    const [a, b] = await Promise.all([api<ECN>(`/api/changes/ecn/${id}`), api<ImpactResult>(`/api/changes/ecn/${id}/impact`)]);
    setN(a);
    setImpact(b);
  }, [id]);
  useEffect(() => {
    load().catch((e) => message.error(e.message));
  }, [load, message]);

  async function execute() {
    setBusy(true);
    try {
      await api<ECN>(`/api/changes/ecn/${id}/execute`, { method: "POST" });
      await load();
      message.success("已執行：受影響文件都已開新版次");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (!n) return <Spin />;
  const done = n.items.filter((i) => i.done).length;

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Link href="/changes?tab=ecn">
        <ArrowLeftOutlined /> 回變更管理
      </Link>
      <Card
        title={
          <Space>
            <span>{n.number}</span>
            <span>{n.title}</span>
            <Tag color={ECN_STATUS[n.status].color}>{ECN_STATUS[n.status].label}</Tag>
          </Space>
        }
        extra={
          canEdit(user) &&
          !n.executed_at && (
            <Popconfirm
              title="執行 ECN？"
              description={
                <>
                  每份受影響文件都會從最新發行版開新版次（例如 00 → 01），狀態回到工作中
                  {!!n.ecr_checklist?.open_execute && (
                    <div style={{ color: "#d46b08", marginTop: 4 }} data-testid="ecn-check-warn">
                      注意：來源 ECR 還有 {n.ecr_checklist.open_execute} 條「ECN 執行」檢查項目沒完成
                    </div>
                  )}
                </>
              }
              onConfirm={execute}
            >
              <Button type="primary" icon={<ThunderboltOutlined />} loading={busy}>
                執行（開新版次）
              </Button>
            </Popconfirm>
          )
        }
      >
        {n.executed_at && n.status === "open" && (
          <Alert
            showIcon
            style={{ marginBottom: 16 }}
            message={`已執行：${done} / ${n.items.length} 份文件的新版次已發行`}
            description="請到各文件簽出修改、簽入後送審；全部發行後 ECN 會自動結案。"
          />
        )}
        <Descriptions size="small" column={{ xs: 1, md: 2, xl: 3 }}>
          <Descriptions.Item label="來源 ECR">
            {n.ecr ? <Link href={`/changes/ecr/${n.ecr.id}`}>{n.ecr.number}</Link> : "—（直接開立）"}
          </Descriptions.Item>
          <Descriptions.Item label="開立">
            {n.created_by.display_name}・{fmt(n.created_at)}
          </Descriptions.Item>
          <Descriptions.Item label="執行">{n.executed_at ? fmt(n.executed_at) : "尚未執行"}</Descriptions.Item>
          {n.closed_at && <Descriptions.Item label="結案">{fmt(n.closed_at)}</Descriptions.Item>}
          {can(user, "timesheet") && (
            <Descriptions.Item label="累計設計工時">
              <HoursSummary url={`/api/changes/ecn/${n.id}/hours`} testId="ecn-hours" />
            </Descriptions.Item>
          )}
          <Descriptions.Item label="變更內容" span={3}>
            <span style={{ whiteSpace: "pre-line" }}>{n.description || "—"}</span>
          </Descriptions.Item>
        </Descriptions>
      </Card>
      <Card title={`受影響的文件（${n.items.length}）`}>
        <Table<Item>
          rowKey={(i) => i.document.id}
          size="small"
          pagination={false}
          dataSource={n.items}
          columns={[
            {
              title: "文件",
              render: (_, i) => (
                <Link href={`/documents/${i.document.id}`}>
                  {i.document.doc_number} {i.document.title}
                </Link>
              ),
            },
            { title: "原版次", render: (_, i) => i.from_revision || "—", width: 90 },
            {
              title: "新版次（完整圖號）",
              render: (_, i) => (i.to_version ? `${i.to_version.revision}（${i.to_version.full_number}）` : "—"),
            },
            {
              title: "文件狀態",
              width: 100,
              render: (_, i) => <Tag color={DOC_STATES[i.document.state].color}>{DOC_STATES[i.document.state].label}</Tag>,
            },
            {
              title: "完成",
              width: 90,
              render: (_, i) => (i.done ? <Tag color="green">已發行</Tag> : n.executed_at ? <Tag color="orange">修改中</Tag> : "—"),
            },
            {
              title: "",
              width: 80,
              render: (_, i) =>
                i.to_version && i.from_version_id && i.from_version_id !== i.to_version.id ? (
                  <Link href={`/documents/${i.document.id}/compare?from=${i.from_version_id}&to=${i.to_version.id}`}>比對</Link>
                ) : null,
            },
          ]}
        />
      </Card>
      {n.ecr && n.ecr_checklist && n.ecr_checklist.total > 0 && (
        <EcrChecklistCard
          ecrId={n.ecr.id}
          list={n.ecr_checklist}
          editor={canEdit(user)}
          readOnly={n.status === "closed" ? true : false}
          title={`來源 ${n.ecr.number} 的變更檢查清單`}
          onChange={(c) => setN({ ...n, ecr_checklist: c })}
        />
      )}
      <EcnEolCases ecnId={n.id} />
      <EcnEffectivityPanel key={n.executed_at ?? "draft"} ecnId={n.id} />
      <EcnMachines ecnId={n.id} refreshKey={`${n.executed_at ?? ""}-${done}`} />
      <EcnBomDiff ecnId={n.id} refreshKey={`${n.status}-${n.executed_at ?? ""}-${done}`} />
      {(n.executed_at || n.status === "closed") && (
        <ReissueCard ecnId={n.id} canCreate={canEdit(user)} refreshKey={`${n.status}-${done}`} />
      )}
      {impact && (
        <Card title="變更影響" data-testid="ecn-impact">
          <ImpactPanel live={impact} exportHref={() => `/api/changes/ecn/${id}/impact.xlsx`} />
        </Card>
      )}
      <EcnSummary ecnId={n.id} editable={canEdit(user) && n.status === "open"} onSaved={() => load()} />
      {n.reviews.length > 0 && (
        <Card title="相關審核單">
          <Space direction="vertical">
            {n.reviews.map((r) => (
              <Link key={r.id} href={`/reviews/${r.id}`}>
                {r.number} {r.title} <Tag color={REVIEW_STATUS[r.status].color}>{REVIEW_STATUS[r.status].label}</Tag>
              </Link>
            ))}
          </Space>
        </Card>
      )}
    </Space>
  );
}
