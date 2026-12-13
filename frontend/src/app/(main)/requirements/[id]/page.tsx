"use client";

import { CheckOutlined, DeleteOutlined, EditOutlined, LinkOutlined, StopOutlined, UndoOutlined } from "@ant-design/icons";
import { App, Alert, Button, Card, Descriptions, Empty, Input, Modal, Popconfirm, Space, Table, Timeline, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { ReqLinkTag, ReqPriorityTag, ReqStatusTag, ReqVerifyTag, StaleTag } from "@/components/ReqTags";
import RequirementFormModal from "@/components/RequirementFormModal";
import RequirementLinkModal from "@/components/RequirementLinkModal";
import { api, REQ_CRITERION, type Requirement, type RequirementLink } from "@/lib/api";

export default function RequirementPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { message, modal } = App.useApp();
  const [r, setR] = useState<Requirement | null>(null);
  const [editing, setEditing] = useState(false);
  const [linking, setLinking] = useState(false);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api<Requirement>(`/api/requirements/${id}`)
      .then(setR)
      .catch((e) => message.error(e.message));
  }, [id, message]);
  useEffect(load, [load]);

  async function act(path: string, init: { method?: string; json?: unknown } = { method: "POST" }, done?: string) {
    setBusy(true);
    try {
      const next = await api<Requirement>(`/api/requirements/${id}${path}`, { method: "POST", ...init });
      setR(next);
      if (done) message.success(done);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function cancel() {
    let reason = "";
    modal.confirm({
      title: `取消需求 ${r?.number}`,
      content: <Input.TextArea autoSize={{ minRows: 2 }} placeholder="取消原因，例如：客戶取消此項" onChange={(e) => (reason = e.target.value)} />,
      okText: "取消需求",
      okButtonProps: { danger: true },
      cancelText: "返回",
      onOk: () => act("/cancel", { json: { reason } }, "已取消需求"),
    });
  }

  async function remove() {
    try {
      await api(`/api/requirements/${id}`, { method: "DELETE" });
      message.success("已刪除");
      router.push(`/requirements?project=${r?.project.id}`);
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  if (!r) return <Card loading />;
  const links = r.links ?? [];
  const realize = links.filter((l) => l.kind === "realize");
  const verify = links.filter((l) => l.kind === "verify");
  const editable = !!r.can_edit;

  const linkColumns = (kind: "realize" | "verify") => [
    ...(kind === "verify" ? [{ title: "類型", width: 90, render: (_: unknown, l: RequirementLink) => l.type_label }] : []),
    {
      title: "目標",
      width: 260,
      ellipsis: true,
      render: (_: unknown, l: RequirementLink) =>
        l.missing ? (
          <Typography.Text type="secondary" delete>
            {l.label}
          </Typography.Text>
        ) : (
          <Link href={l.link} title={l.title}>
            {l.label} {l.title}
          </Link>
        ),
    },
    ...(kind === "verify" ? [{ title: "計算結果", width: 110, ellipsis: true, render: (_: unknown, l: RequirementLink) => l.result_name || "—" }] : []),
    { title: "結果摘要", ellipsis: true, render: (_: unknown, l: RequirementLink) => l.summary },
    {
      title: "狀態",
      width: 190,
      render: (_: unknown, l: RequirementLink) => <ReqLinkTag status={l.status} stale={l.stale} testid={`req-link-status-${l.id}`} />,
    },
    {
      title: "確認",
      width: 140,
      render: (_: unknown, l: RequirementLink) => (
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          v{l.confirmed_revision}
          {l.confirmed_by ? `・${l.confirmed_by.display_name}` : ""}
          {l.note ? <div>{l.note}</div> : null}
        </Typography.Text>
      ),
    },
    ...(editable
      ? [
          {
            title: "",
            width: 150,
            render: (_: unknown, l: RequirementLink) => (
              <Space size={4}>
                {l.stale && (
                  <Button
                    size="small"
                    type="primary"
                    ghost
                    icon={<CheckOutlined />}
                    loading={busy}
                    onClick={() => act(`/links/${l.id}/confirm`, { method: "POST" }, "已確認")}
                    data-testid={`req-link-confirm-${l.id}`}
                  >
                    確認
                  </Button>
                )}
                <Popconfirm title="移除這筆關聯？" onConfirm={() => act(`/links/${l.id}`, { method: "DELETE" }, "已移除")}>
                  <Button size="small" type="text" danger icon={<DeleteOutlined />} aria-label="移除關聯" />
                </Popconfirm>
              </Space>
            ),
          },
        ]
      : []),
  ];

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <div>
        <Typography.Text type="secondary">
          <Link href={`/requirements?project=${r.project.id}`}>需求追溯</Link> / {r.project.code} {r.project.name}
        </Typography.Text>
        <Space style={{ width: "100%", justifyContent: "space-between", marginTop: 4 }} wrap align="start">
          <Space direction="vertical" size={4}>
            <Typography.Title level={3} style={{ margin: 0 }} data-testid="req-title">
              {r.code && <span style={{ marginRight: 8 }}>{r.code}</span>}
              {r.title}
            </Typography.Title>
            <Space size={6} wrap>
              <Typography.Text type="secondary">{r.number}</Typography.Text>
              <ReqStatusTag status={r.status} />
              <Typography.Text strong data-testid="req-revision">
                v{r.revision}
              </Typography.Text>
              <ReqPriorityTag priority={r.priority} />
              <ReqVerifyTag verify={r.verify} testid="req-verify" />
              {r.stale > 0 && <StaleTag />}
              {r.target_text && (
                <Typography.Text strong style={{ fontSize: 16, marginLeft: 8 }} data-testid="req-target">
                  目標 {r.target_text}
                </Typography.Text>
              )}
            </Space>
          </Space>
          <Space wrap>
            {editable && (
              <Button icon={<EditOutlined />} onClick={() => setEditing(true)} data-testid="req-edit">
                修改
              </Button>
            )}
            {r.can_approve && (
              <Button type="primary" icon={<CheckOutlined />} loading={busy} onClick={() => act("/approve", { method: "POST" }, "已核定")} data-testid="req-approve">
                核定
              </Button>
            )}
            {r.can_reopen && (
              <Button icon={<UndoOutlined />} loading={busy} onClick={() => act("/reopen", { method: "POST" }, "已重新開啟")}>
                重新開啟
              </Button>
            )}
            {r.can_cancel && (
              <Button icon={<StopOutlined />} onClick={cancel}>
                取消需求
              </Button>
            )}
            {r.can_delete && (
              <Popconfirm title="刪除這條草稿需求？" onConfirm={remove}>
                <Button danger icon={<DeleteOutlined />}>
                  刪除
                </Button>
              </Popconfirm>
            )}
          </Space>
        </Space>
      </div>

      {r.status === "cancelled" && <Alert type="info" showIcon message={`已取消：${r.cancel_reason}`} />}
      {r.verify === "failed" && <Alert type="error" showIcon message={`${r.ng} 筆驗證結果不符合，請檢討設計或計算`} />}
      {r.stale > 0 && (
        <Alert
          type="warning"
          showIcon
          message={`需求已修訂為 v${r.revision}，有 ${r.stale} 筆關聯還沒重新確認`}
          description="請確認相關的設計與驗證是否仍符合新的需求，再按各列的「確認」。"
        />
      )}

      <Card size="small">
        <Descriptions size="small" column={{ xs: 1, md: 3 }}>
          <Descriptions.Item label="類別">{r.category}</Descriptions.Item>
          <Descriptions.Item label="判定">{REQ_CRITERION[r.criterion]}</Descriptions.Item>
          <Descriptions.Item label="負責人">{r.owner?.display_name ?? "—"}</Descriptions.Item>
          <Descriptions.Item label="來源">{r.source || "—"}</Descriptions.Item>
          <Descriptions.Item label="來源規格書">
            {r.source_document ? (
              <Link href={`/documents/${r.source_document.id}`}>
                {r.source_document.full_number} {r.source_document.title}
              </Link>
            ) : (
              "—"
            )}
          </Descriptions.Item>
          <Descriptions.Item label="核定">
            {r.approved_by ? `${r.approved_by.display_name} ${dayjs(r.approved_at).format("YYYY-MM-DD")}` : "—"}
          </Descriptions.Item>
          <Descriptions.Item label="建立">
            {r.created_by.display_name} {dayjs(r.created_at).format("YYYY-MM-DD")}
          </Descriptions.Item>
          <Descriptions.Item label="說明" span={2}>
            <Typography.Paragraph style={{ whiteSpace: "pre-wrap", margin: 0 }}>{r.description || "—"}</Typography.Paragraph>
          </Descriptions.Item>
        </Descriptions>
      </Card>

      <Card
        size="small"
        title={`驗證（${verify.length}）`}
        extra={
          editable && (
            <Button type="primary" size="small" icon={<LinkOutlined />} onClick={() => setLinking(true)} data-testid="req-add-link">
              新增關聯
            </Button>
          )
        }
      >
        <Table<RequirementLink>
          rowKey="id"
          size="small"
          pagination={false}
          tableLayout="fixed"
          scroll={{ x: 980 }}
          dataSource={verify}
          columns={linkColumns("verify")}
          locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="還沒有驗證紀錄：關聯計算書、公差分析、DFMEA 或檢驗單" /> }}
          data-testid="req-verify-links"
        />
      </Card>
      <Card size="small" title={`實現文件（${realize.length}）`}>
        <Table<RequirementLink>
          rowKey="id"
          size="small"
          pagination={false}
          tableLayout="fixed"
          scroll={{ x: 800 }}
          dataSource={realize}
          columns={linkColumns("realize")}
          locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="還沒有實現文件：新增關聯時選「實現文件」" /> }}
          data-testid="req-realize-links"
        />
      </Card>

      <Card size="small" title="修訂紀錄">
        {r.history?.length ? (
          <Timeline
            items={[...r.history].reverse().map((h) => ({
              children: (
                <div>
                  <Typography.Text strong>v{h.revision}</Typography.Text>{" "}
                  <Typography.Text type="secondary">
                    {h.by}・{dayjs(h.at).format("YYYY-MM-DD HH:mm")}
                  </Typography.Text>
                  <div>{h.note}</div>
                  {h.changes.map((c) => (
                    <div key={c.field} style={{ fontSize: 12 }}>
                      {c.label}：{c.before || "（空白）"} → {c.after || "（空白）"}
                    </div>
                  ))}
                </div>
              ),
            }))}
          />
        ) : (
          <Typography.Text type="secondary">v1，尚未修訂。已核定的需求修改目標、判定、單位、標題、說明或優先度時會加版次並留下紀錄。</Typography.Text>
        )}
      </Card>

      <RequirementFormModal
        open={editing}
        initial={r}
        onClose={() => setEditing(false)}
        onSaved={(next) => {
          setEditing(false);
          setR(next);
        }}
      />
      <RequirementLinkModal
        req={r}
        open={linking}
        onClose={() => setLinking(false)}
        onSaved={(next) => {
          setLinking(false);
          setR(next);
        }}
      />
    </Space>
  );
}
