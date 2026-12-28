"use client";

import { ArrowLeftOutlined, CheckOutlined, CloseOutlined, DownloadOutlined, HighlightOutlined, RollbackOutlined, SendOutlined } from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  Descriptions,
  Drawer,
  Form,
  Input,
  Modal,
  Popconfirm,
  Radio,
  Select,
  Space,
  Spin,
  Steps,
  Table,
  Tag,
  Timeline,
  Typography,
} from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import FileViewer from "@/components/FileViewer";
import ReviewChecklistCard from "@/components/ReviewChecklistCard";
import ReviewSelfCheckCard from "@/components/ReviewSelfCheckCard";
import { canEdit, useCurrentUser } from "@/lib/session";
import { EcrChecklistCard, EcrSummaryCard } from "@/components/EcrAi";
import { api, DECISIONS, DOC_STATES, DOC_TYPES, fileUrl, REVIEW_KINDS, REVIEW_STATUS, STEP_MODES, TITLEBLOCK_STATUS, type Review, type Version } from "@/lib/api";
import DownloadButton from "@/components/DownloadButton";
import MarkupViewer from "@/components/MarkupViewer";
import ImpactPanel from "@/components/ImpactPanel";
import type { ECR, ECRImpact } from "@/lib/api";

const fmt = (t: string) => dayjs(t).format("YYYY-MM-DD HH:mm");

export default function ReviewPage() {
  const { id } = useParams<{ id: string }>();
  const { message } = App.useApp();
  const me = useCurrentUser();
  const [r, setR] = useState<Review | null>(null);
  const [deciding, setDeciding] = useState<"approve" | "return" | null>(null);
  const [resubmitting, setResubmitting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<{ docId: number; version: Version } | null>(null);
  const [form] = Form.useForm();
  const [marking, setMarking] = useState<Review["items"][number] | null>(null);
  const [openMarkups, setOpenMarkups] = useState(0);

  const load = useCallback(async () => {
    const res = await api<Review>(`/api/reviews/${id}`);
    setR(res);
    setOpenMarkups(res.open_markups ?? 0);
  }, [id]);
  const onMarkups = useCallback(() => {
    api<Review>(`/api/reviews/${id}`)
      .then((res) => setOpenMarkups(res.open_markups ?? 0))
      .catch(() => undefined);
  }, [id]);
  useEffect(() => {
    load().catch((e) => message.error(e.message));
  }, [load, message]);

  async function decide() {
    const v = await form.validateFields().catch(() => null);
    if (!v) return;
    const decision = deciding === "approve" ? "approve" : v.mode;
    setBusy(true);
    try {
      const res = await api<Review>(`/api/reviews/${id}/decide`, {
        method: "POST",
        json: {
          decision,
          comment: v.comment ?? "",
          on_behalf_of: v.on_behalf_of && v.on_behalf_of !== me.id ? v.on_behalf_of : null,
          return_to: decision === "return_step" ? v.return_to : null,
        },
      });
      message.success(
        decision === "return_step"
          ? `已退回到「${res.current_step_name ?? ""}」重新審核`
          : decision === "return_submitter"
            ? "已退回送審人修改"
            : decision === "reject"
              ? "已結案退回"
              : res.status === "approved"
                ? "已核准，審核全部通過"
                : `已核准，進入「${res.current_step_name ?? ""}」`,
      );
      res.warnings?.forEach((w) => message.warning(w));
      setDeciding(null);
      form.resetFields();
      setR(res);
      setOpenMarkups(res.open_markups ?? 0);
      window.dispatchEvent(new Event("pdm:inbox-changed")); // 更新選單的待辦數
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function resubmit() {
    const v = await form.validateFields().catch(() => null);
    if (!v) return;
    setBusy(true);
    try {
      const res = await api<Review>(`/api/reviews/${id}/resubmit`, { method: "POST", json: { comment: v.comment ?? "" } });
      message.success(`已重新送出，從「${res.current_step_name ?? ""}」接著審核`);
      setResubmitting(false);
      form.resetFields();
      setR(res);
      window.dispatchEvent(new Event("pdm:inbox-changed"));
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
      window.dispatchEvent(new Event("pdm:inbox-changed"));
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
  const stepName = (order: number | null) => r.steps.find((s) => s.order === order)?.name ?? "";
  const returnedStep = r.returned ? r.steps.find((s) => s.decisions.some((d) => d.id === r.returned!.id)) : null;
  const decisions = r.steps.flatMap((s) => s.decisions.map((d) => ({ ...d, step: s }))).sort((a, b) => a.id - b.id);
  const multiRound = r.steps.some((s) => s.round > 1);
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
            {openMarkups > 0 && (
              <Tag color="red" icon={<HighlightOutlined />} data-testid="open-markups">
                未結案意見 {openMarkups}
              </Tag>
            )}
          </Space>
        }
        extra={
          <Space>
            {r.kind === "release" && (
              <Button icon={<DownloadOutlined />} href={`/api/reviews/${r.id}/markups/export.xlsx`}>
                匯出意見清單
              </Button>
            )}
            {r.can_decide && (
              <>
                {proxyOnly && <Tag color="purple">代理 {r.acting_options.map((u) => u.display_name).join("、")}</Tag>}
                <Button type="primary" icon={<CheckOutlined />} onClick={() => setDeciding("approve")}>
                  {proxyOnly ? "代理核准" : "核准"}
                </Button>
                <Button danger icon={<CloseOutlined />} onClick={() => setDeciding("return")}>
                  退回
                </Button>
              </>
            )}
            {r.can_resubmit && (
              <Button type="primary" icon={<SendOutlined />} onClick={() => setResubmitting(true)}>
                重新送出
              </Button>
            )}
            {r.can_cancel && (
              <Popconfirm
                title={r.status === "returned" ? "撤回並結案？" : "撤回這張審核單？"}
                description={r.status === "returned" ? "審核單結案，之後要發行需重新送審" : "文件會回到工作中，可以修改後再送審"}
                onConfirm={cancel}
              >
                <Button icon={<RollbackOutlined />}>{r.status === "returned" ? "撤回結案" : "撤回"}</Button>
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

      {r.status === "returned" && r.returned && (
        <Alert
          type="warning"
          showIcon
          message={`已退回修改：${r.returned.user.display_name} 在「${returnedStep?.name ?? ""}」關卡退回`}
          description={
            <>
              <div>原因：{r.returned.comment}</div>
              <div>
                {r.kind === "release" ? "文件已回到工作中，可以簽出修改。" : "ECR 可以修改。"}
                改好後由送審人按「重新送出」，會從「{returnedStep?.name ?? ""}」接著審核，前面已通過的關卡不用重簽。
              </div>
            </>
          }
        />
      )}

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
                    {s.status === "active" && g.done ? <CheckOutlined style={{ color: "#52c41a" }} /> : null} {g.group.name}・{STEP_MODES[g.mode]}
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
            ...decisions.map((d) => ({
              color: d.decision === "approve" ? "green" : d.decision === "reject" ? "red" : "orange",
              children: (
                <>
                  {fmt(d.decided_at)}　{d.user.display_name}
                  {d.on_behalf_of && <Tag style={{ marginLeft: 4 }}>代理 {d.on_behalf_of.display_name}</Tag>}（{d.step.name}
                  {multiRound && d.round > 0 ? `・第 ${d.round} 輪` : ""}）
                  <Tag color={DECISIONS[d.decision].color} style={{ marginLeft: 8 }}>
                    {d.decision === "return_step" ? `退回到「${stepName(d.return_to)}」` : DECISIONS[d.decision].label}
                  </Tag>
                  {d.comment && <Typography.Text type="secondary">{d.comment}</Typography.Text>}
                </>
              ),
            })),
            ...(r.status === "cancelled" && r.closed_at ? [{ color: "gray", children: `${fmt(r.closed_at)}　撤回` }] : []),
          ]}
        />
      </Card>

      {r.checklist && <ReviewChecklistCard data={r.checklist} />}
      {r.kind === "release" && <ReviewSelfCheckCard reviewId={r.id} refreshKey={`${r.status}-${r.current_step_name}`} />}

      {r.ecr && <EcrAiCard ecrId={r.ecr.id} editor={canEdit(me)} />}
      {r.ecr && <EcrImpactCard ecrId={r.ecr.id} />}

      {r.kind === "release" && (
        <Card title={`送審文件（${r.items.length}）`}>
          <Table
            rowKey={(i) => i.document.id}
            size="small"
            pagination={false}
            dataSource={r.items}
            scroll={{ x: 1080 }}
            columns={[
              {
                title: "圖號",
                width: 130,
                render: (_, i) => <Link href={`/documents/${i.document.id}`}>{i.version.full_number}</Link>,
              },
              {
                title: "名稱",
                render: (_, i) => (
                  <>
                    {i.document.title}
                    <div style={{ fontSize: 12, color: "#595959" }}>{DOC_TYPES[i.document.doc_type]}</div>
                  </>
                ),
              },
              { title: "送審版本", width: 116, render: (_, i) => `${i.version.revision} 版（${i.version.label}）` },
              { title: "檔名", width: 160, render: (_, i) => <span style={{ wordBreak: "break-all" }}>{i.version.filename}</span> },
              {
                title: "目前狀態",
                width: 90,
                render: (_, i) => <Tag color={DOC_STATES[i.document.state].color}>{DOC_STATES[i.document.state].label}</Tag>,
              },
              {
                title: "標題欄",
                width: 180,
                render: (_, i) => {
                  const tb = i.titleblock;
                  if (!tb) return <Typography.Text type="secondary">—</Typography.Text>;
                  const st = TITLEBLOCK_STATUS[tb.status];
                  return (
                    <div data-testid="review-titleblock">
                      <Tag color={tb.ignored ? "default" : st.color}>{st.label}</Tag>
                      {tb.ignored && <Tag>已忽略</Tag>}
                      {tb.messages.length > 0 && (
                        <div style={{ fontSize: 12, color: tb.ignored ? "#999" : undefined }}>{tb.messages.join("；")}</div>
                      )}
                      {tb.ignored && <div style={{ fontSize: 12 }}>忽略原因：{tb.ignore_reason}</div>}
                    </div>
                  );
                },
              },
              {
                title: "",
                width: 240,
                render: (_, i) => (
                  <Space size={0} wrap>
                    <Button type="link" size="small" icon={<HighlightOutlined />} onClick={() => setMarking(i)}>
                      {r.can_markup ? "標註意見" : "查看標註"}
                    </Button>
                    <Button type="link" size="small" onClick={() => openPreview(i.document.id, i.version.id)}>
                      預覽
                    </Button>
                    <DownloadButton type="link" size="small" icon={false} docId={i.document.id} version={i.version} />
                    {i.base_version_id && (
                      <Link href={`/documents/${i.document.id}/compare?from=${i.base_version_id}&to=${i.version.id}`}>
                        <Button type="link" size="small">
                          比對前一發行版
                        </Button>
                      </Link>
                    )}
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

      <Drawer
        title={marking ? `審查標註：${marking.version.full_number} ${marking.document.title}（${marking.version.label}）` : ""}
        open={!!marking}
        onClose={() => setMarking(null)}
        width="min(1400px, 96vw)"
        destroyOnHidden
      >
        {marking && (
          <MarkupViewer
            docId={marking.document.id}
            versions={[{ id: marking.version.id, label: marking.version.label }]}
            defaultVersionId={marking.version.id}
            reviewId={r.id}
            canAdd={r.can_markup}
            onChanged={onMarkups}
            height={typeof window !== "undefined" ? Math.max(420, window.innerHeight - 200) : 680}
          />
        )}
      </Drawer>

      <Modal
        title={deciding === "return" ? "退回" : "核准"}
        open={!!deciding}
        onOk={decide}
        okText={deciding === "return" ? "退回" : "核准"}
        okButtonProps={{ danger: deciding === "return", disabled: deciding === "approve" && openMarkups > 0 && r.markup_block }}
        confirmLoading={busy}
        onCancel={() => setDeciding(null)}
        destroyOnHidden
      >
        {deciding === "approve" && openMarkups > 0 && (
          <Alert
            style={{ marginBottom: 16 }}
            type={r.markup_block ? "error" : "warning"}
            showIcon
            message={
              r.markup_block
                ? `尚有 ${openMarkups} 則未結案的審查意見，不能核准`
                : `尚有 ${openMarkups} 則未結案的審查意見，確定要核准嗎？`
            }
            description={r.markup_block ? "請先在「標註意見」把意見結案或不採納，或改為退回。" : "系統設定為只提醒，核准後意見仍會保留紀錄。"}
          />
        )}
        {deciding === "return" && openMarkups > 0 && (
          <Alert style={{ marginBottom: 16 }} type="info" showIcon message={`會一併附上 ${openMarkups} 則未結案的標註意見`} />
        )}
        <Form
          form={form}
          layout="vertical"
          initialValues={{
            on_behalf_of: r.acting_options[0]?.id,
            mode: r.returnable_steps.length ? "return_step" : "return_submitter",
            return_to: r.returnable_steps[r.returnable_steps.length - 1]?.order,
          }}
        >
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
          {deciding === "return" && (
            <>
              <Form.Item name="mode" label="退回方式">
                <Radio.Group>
                  <Space direction="vertical">
                    {r.returnable_steps.length > 0 && <Radio value="return_step">退回到前面的關卡重新審核（從那一關起都要重簽）</Radio>}
                    <Radio value="return_submitter">退回送審人修改（改好後重新送出，從這一關接著審）</Radio>
                    <Radio value="reject">不同意並結案（審核單結束，要再送需重新送審）</Radio>
                  </Space>
                </Radio.Group>
              </Form.Item>
              <Form.Item noStyle shouldUpdate={(a, b) => a.mode !== b.mode}>
                {({ getFieldValue }) =>
                  getFieldValue("mode") === "return_step" && r.returnable_steps.length > 1 ? (
                    <Form.Item name="return_to" label="退回到">
                      <Select aria-label="退回到" options={r.returnable_steps.map((s) => ({ value: s.order, label: s.name }))} />
                    </Form.Item>
                  ) : getFieldValue("mode") === "return_step" ? (
                    <Typography.Paragraph type="secondary">退回到「{r.returnable_steps[0]?.name}」</Typography.Paragraph>
                  ) : null
                }
              </Form.Item>
            </>
          )}
          <Form.Item
            name="comment"
            label={deciding === "return" ? "退回原因" : "意見（選填）"}
            rules={deciding === "return" ? [{ required: true, message: "請填寫退回原因" }] : []}
          >
            <Input.TextArea rows={3} autoFocus />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title="重新送出"
        open={resubmitting}
        onOk={resubmit}
        okText="重新送出"
        confirmLoading={busy}
        onCancel={() => setResubmitting(false)}
        destroyOnHidden
      >
        <Typography.Paragraph>
          會從「{returnedStep?.name ?? r.current_step_name}」接著審核。
          {r.kind === "release" && "文件會改用目前的最新版本送審（需先簽入）："}
        </Typography.Paragraph>
        {r.kind === "release" && (
          <ul>
            {r.items.map((i) => (
              <li key={i.document.id}>
                {i.version.full_number} {i.document.title}：原送審 {i.version.label}
                {i.document.state !== "in_work" && (
                  <Tag color="red" style={{ marginLeft: 6 }}>
                    {DOC_STATES[i.document.state].label}
                  </Tag>
                )}
              </li>
            ))}
          </ul>
        )}
        <Form form={form} layout="vertical">
          <Form.Item name="comment" label="修改說明（選填）">
            <Input.TextArea rows={3} placeholder="例：已依意見修正孔位" />
          </Form.Item>
        </Form>
      </Modal>
    </Space>
  );
}

/** ECR 審核單：AI 影響摘要與變更檢查清單（P90）。 */
function EcrAiCard({ ecrId, editor }: { ecrId: number; editor: boolean }) {
  const [e, setE] = useState<ECR | null>(null);
  useEffect(() => {
    api<ECR>(`/api/changes/ecr/${ecrId}`).then(setE).catch(() => {});
  }, [ecrId]);
  if (!e || (!e.ai_summary && !e.checklist.total)) return null;
  return (
    <Space direction="vertical" style={{ width: "100%" }} data-testid="review-ecr-ai">
      <EcrSummaryCard s={e.ai_summary} />
      {e.checklist.total > 0 && (
        <EcrChecklistCard ecrId={e.id} list={e.checklist} editor={editor} onChange={(c) => setE({ ...e, checklist: c })} />
      )}
    </Space>
  );
}

/** ECR 審核單：送審時凍結的變更影響清單，可切換看目前的結果。 */
function EcrImpactCard({ ecrId }: { ecrId: number }) {
  const [impact, setImpact] = useState<ECRImpact | null>(null);
  useEffect(() => {
    api<ECRImpact>(`/api/changes/ecr/${ecrId}/impact`).then(setImpact);
  }, [ecrId]);
  if (!impact) return null;
  return (
    <Card title="變更影響" data-testid="review-impact">
      <ImpactPanel
        live={impact.live}
        frozen={impact.snapshot}
        frozenAt={impact.snapshot_at}
        diff={impact.diff}
        exportHref={(frozen) => `/api/changes/ecr/${ecrId}/impact.xlsx${frozen ? "?frozen=true" : ""}`}
      />
    </Card>
  );
}
