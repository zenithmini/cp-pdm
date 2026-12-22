"use client";

import { DownloadOutlined, EditOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Descriptions, Empty, Popconfirm, Space, Table, Tag, Tooltip, Typography } from "antd";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { DesignReviewModal, DrActionModal } from "@/components/DesignReviewModals";
import { DrAiPanel, DrPrepCard } from "@/components/DrAi";
import DrActionTable from "@/components/DrActionTable";
import { api, DOC_STATES, DR_CONCLUSION, DR_STAGES, DR_STATUS, type DesignReviewDetail, type DrAction, type DrStatus } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

export default function DesignReviewPage() {
  const { id } = useParams<{ id: string }>();
  const user = useCurrentUser();
  const router = useRouter();
  const { message } = App.useApp();
  const [r, setR] = useState<DesignReviewDetail | null>(null);
  const [editing, setEditing] = useState(false);
  const [actionEdit, setActionEdit] = useState<DrAction | null | "new">(null);

  const load = useCallback(() => {
    api<DesignReviewDetail>(`/api/design-reviews/${id}`)
      .then(setR)
      .catch((e) => message.error(e.message));
  }, [id, message]);
  useEffect(load, [load]);

  if (!r) return <Card loading />;

  const manage = !!r.can_manage && canEdit(user);
  const closed = r.status === "closed";

  const setStatus = async (status: DrStatus) => {
    try {
      setR(await api<DesignReviewDetail>(`/api/design-reviews/${r.id}/status`, { method: "POST", json: { status } }));
      message.success(status === "held" ? "已標記為已開會" : status === "closed" ? "會議已結案" : "已重新開啟");
    } catch (e) {
      message.error((e as Error).message);
    }
  };

  const remove = async () => {
    try {
      await api(`/api/design-reviews/${r.id}`, { method: "DELETE" });
      message.success("已刪除會議");
      router.push("/design-reviews");
    } catch (e) {
      message.error((e as Error).message);
    }
  };

  const statusButtons = manage && (
    <Space wrap>
      {r.status === "planned" && (
        <Tooltip title={r.held_on ? "" : "請先填寫開會日期"}>
          <Button type="primary" disabled={!r.held_on} onClick={() => setStatus("held")} data-testid="dr-held">
            開會完成
          </Button>
        </Tooltip>
      )}
      {r.status === "held" && (
        <Tooltip title={r.open_actions ? `還有 ${r.open_actions} 項待辦未結案` : ""}>
          <Button type="primary" disabled={r.open_actions > 0} onClick={() => setStatus("closed")} data-testid="dr-close-meeting">
            會議結案
          </Button>
        </Tooltip>
      )}
      {closed && (
        <Button onClick={() => setStatus("held")} data-testid="dr-reopen">
          重新開啟
        </Button>
      )}
      {!closed && (
        <Button icon={<EditOutlined />} onClick={() => setEditing(true)} data-testid="dr-edit">
          編輯
        </Button>
      )}
      {(user.role === "admin" || (r.status === "planned" && r.action_count === 0)) && (
        <Popconfirm title="刪除這場會議？" onConfirm={remove}>
          <Button danger>刪除</Button>
        </Popconfirm>
      )}
    </Space>
  );

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card
        title={
          <Space>
            <span>
              {r.number} {r.title}
            </span>
            <Tag color={DR_STATUS[r.status].color}>{DR_STATUS[r.status].label}</Tag>
            {r.conclusion && <Tag color={DR_CONCLUSION[r.conclusion].color}>{DR_CONCLUSION[r.conclusion].label}</Tag>}
          </Space>
        }
        extra={
          <Space wrap>
            {statusButtons}
            <Button icon={<DownloadOutlined />} href={`/api/design-reviews/${r.id}/export.xlsx`} data-testid="dr-export">
              匯出會議紀錄
            </Button>
          </Space>
        }
      >
        <Descriptions size="small" column={{ xs: 1, md: 3 }} data-testid="dr-info">
          <Descriptions.Item label="階段">{DR_STAGES[r.stage]}</Descriptions.Item>
          <Descriptions.Item label="專案">
            {r.project ? <Link href={`/projects/${r.project.id}`}>{`${r.project.code} ${r.project.name}`}</Link> : "—"}
          </Descriptions.Item>
          <Descriptions.Item label="日期">{r.held_on ?? "未定"}</Descriptions.Item>
          <Descriptions.Item label="地點">{r.location || "—"}</Descriptions.Item>
          <Descriptions.Item label="主持人">{r.chair?.display_name ?? "—"}</Descriptions.Item>
          <Descriptions.Item label="建立人">{r.created_by?.display_name ?? "—"}</Descriptions.Item>
          <Descriptions.Item label="與會人" span={3}>
            {r.attendees.length ? r.attendees.map((u) => <Tag key={u.id}>{u.display_name}</Tag>) : "—"}
            {r.external_attendees && <Typography.Text type="secondary">外部：{r.external_attendees}</Typography.Text>}
          </Descriptions.Item>
          <Descriptions.Item label="會議紀要" span={3}>
            {r.minutes ? <div style={{ whiteSpace: "pre-wrap" }}>{r.minutes}</div> : <Typography.Text type="secondary">尚未填寫</Typography.Text>}
          </Descriptions.Item>
        </Descriptions>
      </Card>

      {!closed && (
        <DrAiPanel
          kind="prep"
          base={`/api/design-reviews/${r.id}/ai/prep`}
          canRun={manage}
          disabledReason={r.documents.length ? "" : "請先加入審查文件"}
          onApplied={load}
        />
      )}
      <DrPrepCard rid={r.id} prep={r.ai_prep} editor={canEdit(user)} onChange={(ai_prep) => setR({ ...r, ai_prep })} />
      {!closed && (
        <DrAiPanel
          kind="minutes"
          base={`/api/design-reviews/${r.id}/ai/minutes`}
          canRun={manage}
          disabledReason={r.minutes.trim() ? "" : "請先填寫會議紀要，再讓 AI 整理決議與待辦"}
          onApplied={load}
        />
      )}

      <Card title={`審查文件（${r.documents.length}）`} size="small">
        {r.documents.length ? (
          <Table
            rowKey="id"
            size="small"
            pagination={false}
            dataSource={r.documents}
            data-testid="dr-docs"
            columns={[
              { title: "圖號", width: 170, render: (_, d) => <Link href={`/documents/${d.id}?tab=dr`}>{d.full_number}</Link> },
              { title: "名稱", dataIndex: "title" },
              { title: "審查時版次", dataIndex: "reviewed_revision", width: 110 },
              {
                title: "目前",
                width: 180,
                render: (_, d) => (
                  <Space size={4}>
                    <span>{d.revision}</span>
                    <Tag color={DOC_STATES[d.state].color}>{DOC_STATES[d.state].label}</Tag>
                    {d.revised && <Tag color="purple">已改版</Tag>}
                  </Space>
                ),
              },
            ]}
          />
        ) : (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="還沒加入審查文件" />
        )}
      </Card>

      <Card
        title={
          <Space>
            <span>待辦（{r.action_count}）</span>
            {r.open_actions > 0 && <Tag color="orange">未結案 {r.open_actions}</Tag>}
            {r.overdue_actions > 0 && <Tag color="red">逾期 {r.overdue_actions}</Tag>}
          </Space>
        }
        size="small"
        extra={
          manage &&
          !closed && (
            <Button size="small" type="primary" icon={<PlusOutlined />} onClick={() => setActionEdit("new")} data-testid="dr-action-new">
              新增待辦
            </Button>
          )
        }
      >
        <DrActionTable rows={r.actions} canEditUser={canEdit(user)} onEdit={(a) => setActionEdit(a)} onChanged={load} />
      </Card>

      <DesignReviewModal
        open={editing}
        review={r}
        onClose={() => setEditing(false)}
        onSaved={(x) => {
          setEditing(false);
          setR(x);
        }}
      />
      <DrActionModal
        open={actionEdit !== null}
        review={r}
        action={actionEdit === "new" ? null : actionEdit}
        onClose={() => setActionEdit(null)}
        onSaved={() => {
          setActionEdit(null);
          load();
        }}
      />
    </Space>
  );
}
