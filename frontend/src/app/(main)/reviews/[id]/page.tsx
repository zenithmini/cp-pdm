"use client";

import { ArrowLeftOutlined, CheckOutlined, CloseOutlined, RollbackOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Descriptions, Form, Input, Modal, Popconfirm, Select, Space, Spin, Steps, Table, Tag, Timeline, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import FileViewer from "@/components/FileViewer";
import { useCurrentUser } from "@/lib/session";
import {
  api,
  DOC_STATES,
  DOC_TYPES,
  fileUrl,
  REVIEW_KINDS,
  REVIEW_STATUS,
  STEP_MODES,
  type Review,
  type Version,
} from "@/lib/api";

const fmt = (t: string) => dayjs(t).format("YYYY-MM-DD HH:mm");

export default function ReviewPage() {
  const { id } = useParams<{ id: string }>();
  const { message } = App.useApp();
  const me = useCurrentUser();
  const [r, setR] = useState<Review | null>(null);
  const [deciding, setDeciding] = useState<"approve" | "reject" | null>(null);
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<{ docId: number; version: Version } | null>(null);
  const [form] = Form.useForm();

  const load = useCallback(async () => setR(await api<Review>(`/api/reviews/${id}`)), [id]);
  useEffect(() => {
    load().catch((e) => message.error(e.message));
  }, [load, message]);

  async function decide() {
    const v = await form.validateFields();
    setBusy(true);
    try {
      const res = await api<Review>(`/api/reviews/${id}/decide`, {
        method: "POST",
        json: {
          decision: deciding,
          comment: v.comment ?? "",
          on_behalf_of: v.on_behalf_of && v.on_behalf_of !== me.id ? v.on_behalf_of : null,
        },
      });
      message.success(
        deciding === "reject" ? "已退回" : res.status === "approved" ? "已核准，審核全部通過" : `已核准，進入「${res.current_step_name ?? ""}」`,
      );
      setDeciding(null);
      form.resetFields();
      setR(res);
      window.dispatchEvent(new Event("pdm:inbox-changed")); // 更新選單的待辦數
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function cancel() {
    try {
      setR(await api<Review>(`/api/reviews/${id}/cancel`, { method: "POST", json: {} }));
      message.success("已撤回，文件回到工作中");
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function openPreview(docId: number, versionId: number) {
    const versions = await api<Version[]>(`/api/documents/${docId}/versions`);
    const v = versions.find((x) => x.id === versionId);
    if (v) setPreview({ docId, version: v });
  }

  if (!r) return <Spin />;

  const current = r.steps.findIndex((s) => s.status === "active");
  const activeStep = current >= 0 ? r.steps[current] : null;
  const proxyOnly = r.acting_options.length > 0 && r.acting_options[0].id !== me.id;
  const stepStatus = (s: Review["steps"][number]) =>
    s.status === "approved" ? "finish" : s.status === "rejected" ? "error" : s.status === "active" ? "process" : "wait";

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Link href="/reviews">
        <ArrowLeftOutlined /> 回審核單
      </Link>
      <Card
        title={
          <Space>
            <span>{r.number}</span>
            <span>{r.title}</span>
            <Tag color={REVIEW_STATUS[r.status].color}>{REVIEW_STATUS[r.status].label}</Tag>
          </Space>
        }
        extra={
          <Space>
            {r.can_decide && (
              <>
                {proxyOnly && <Tag color="purple">代理 {r.acting_options.map((u) => u.display_name).join("、")}</Tag>}
                <Button type="primary" icon={<CheckOutlined />} onClick={() => setDeciding("approve")}>
                  {proxyOnly ? "代理核准" : "核准"}
                </Button>
                <Button danger icon={<CloseOutlined />} onClick={() => setDeciding("reject")}>
                  退回
                </Button>
              </>
            )}
            {r.can_cancel && (
              <Popconfirm title="撤回這張審核單？" description="文件會回到工作中，可以修改後再送審" onConfirm={cancel}>
                <Button icon={<RollbackOutlined />}>撤回</Button>
              </Popconfirm>
            )}
          </Space>
        }
      >
        <Descriptions size="small" column={{ xs: 1, md: 2, xl: 3 }}>
          <Descriptions.Item label="類別">{REVIEW_KINDS[r.kind]}</Descriptions.Item>
          <Descriptions.Item label="流程">{r.template_name}</Descriptions.Item>
          <Descriptions.Item label="送審">
            {r.submitted_by.display_name}・{fmt(r.created_at)}
          </Descriptions.Item>
          {r.closed_at && <Descriptions.Item label="結束">{fmt(r.closed_at)}</Descriptions.Item>}
          {r.ecr && (
            <Descriptions.Item label="ECR">
              <Link href={`/changes/ecr/${r.ecr.id}`}>
                {r.ecr.number} {r.ecr.title}
              </Link>
            </Descriptions.Item>
          )}
          {r.ecn && (
            <Descriptions.Item label="ECN">
              <Link href={`/changes/ecn/${r.ecn.id}`}>{r.ecn.number}</Link>
            </Descriptions.Item>
          )}
          {r.comment && (
            <Descriptions.Item label="送審說明" span={3}>
              <span style={{ whiteSpace: "pre-line" }}>{r.comment}</span>
            </Descriptions.Item>
          )}
        </Descriptions>
      </Card>

      <Card title="審核進度">
        <Steps
          current={current < 0 ? r.steps.length : current}
          items={r.steps.map((s) => ({
            title: s.name,
            status: stepStatus(s),
            description: (
              <span style={{ fontSize: 12 }}>
                {s.groups.map((g) => (
                  <div key={g.group.id}>
                    {s.status === "active" && g.done ? <CheckOutlined style={{ color: "#52c41a" }} /> : null} {g.group.name}・
                    {STEP_MODES[g.mode]}
                  </div>
                ))}
                {s.approvers.map((u) => u.display_name).join("、")}
              </span>
            ),
          }))}
        />
        {activeStep && activeStep.delegations.length > 0 && (
          <Alert
            style={{ marginTop: 16 }}
            type="info"
            showIcon
            message={activeStep.delegations
              .map((d) => `${d.user.display_name} 請假中，由 ${d.delegate.display_name} 代理（至 ${d.ends_on}）`)
              .join("；")}
          />
        )}
        <Timeline
          style={{ marginTop: 24 }}
          items={[
            { color: "blue", children: `${fmt(r.created_at)}　${r.submitted_by.display_name} 送審` },
            ...r.steps.flatMap((s) =>
              s.decisions.map((d) => ({
                color: d.decision === "approve" ? "green" : "red",
                children: (
                  <>
                    {fmt(d.decided_at)}　{d.user.display_name}
                    {d.on_behalf_of && <Tag style={{ marginLeft: 4 }}>代理 {d.on_behalf_of.display_name}</Tag>}（{s.name}）
                    <Tag color={d.decision === "approve" ? "green" : "red"} style={{ marginLeft: 8 }}>
                      {d.decision === "approve" ? "核准" : "退回"}
                    </Tag>
                    {d.comment && <Typography.Text type="secondary">{d.comment}</Typography.Text>}
                  </>
                ),
              })),
            ),
            ...(r.status === "cancelled" && r.closed_at ? [{ color: "gray", children: `${fmt(r.closed_at)}　撤回` }] : []),
          ]}
        />
      </Card>

      {r.kind === "release" && (
        <Card title={`送審文件（${r.items.length}）`}>
          <Table
            rowKey={(i) => i.document.id}
            size="small"
            pagination={false}
            dataSource={r.items}
            columns={[
              {
                title: "圖號",
                render: (_, i) => <Link href={`/documents/${i.document.id}`}>{i.version.full_number}</Link>,
              },
              { title: "名稱", render: (_, i) => i.document.title },
              { title: "類型", width: 110, render: (_, i) => DOC_TYPES[i.document.doc_type] },
              { title: "送審版本", width: 120, render: (_, i) => `${i.version.revision} 版（${i.version.label}）` },
              { title: "檔名", render: (_, i) => i.version.filename },
              {
                title: "目前狀態",
                width: 100,
                render: (_, i) => <Tag color={DOC_STATES[i.document.state].color}>{DOC_STATES[i.document.state].label}</Tag>,
              },
              {
                title: "",
                width: 150,
                render: (_, i) => (
                  <Space size={0}>
                    <Button type="link" size="small" onClick={() => openPreview(i.document.id, i.version.id)}>
                      預覽
                    </Button>
                    <Button type="link" size="small" href={fileUrl(i.document.id, i.version.id, "download")}>
                      下載
                    </Button>
                  </Space>
                ),
              },
            ]}
          />
          {preview && (
            <div style={{ marginTop: 16 }}>
              <Typography.Title level={5}>
                預覽：{preview.version.full_number}（{preview.version.label}）
              </Typography.Title>
              <FileViewer key={preview.version.id} docId={preview.docId} version={preview.version} />
            </div>
          )}
        </Card>
      )}

      <Modal
        title={deciding === "reject" ? "退回" : "核准"}
        open={!!deciding}
        onOk={decide}
        okText={deciding === "reject" ? "退回" : "核准"}
        okButtonProps={{ danger: deciding === "reject" }}
        confirmLoading={busy}
        onCancel={() => setDeciding(null)}
        destroyOnHidden
      >
        <Form form={form} layout="vertical" initialValues={{ on_behalf_of: r.acting_options[0]?.id }}>
          {(r.acting_options.length > 1 || proxyOnly) && (
            <Form.Item name="on_behalf_of" label="簽核身分" extra="代理簽核會記錄為「你 代理 被代理人」，並通知被代理人">
              <Select
                aria-label="簽核身分"
                options={r.acting_options.map((u) => ({
                  value: u.id,
                  label: u.id === me.id ? `${u.display_name}（本人）` : `代理 ${u.display_name}`,
                }))}
              />
            </Form.Item>
          )}
          <Form.Item
            name="comment"
            label={deciding === "reject" ? "退回原因" : "意見（選填）"}
            rules={deciding === "reject" ? [{ required: true, message: "請填寫退回原因" }] : []}
          >
            <Input.TextArea rows={3} autoFocus />
          </Form.Item>
        </Form>
      </Modal>
    </Space>
  );
}
