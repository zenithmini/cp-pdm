"use client";

import { ArrowLeftOutlined, EditOutlined, FileAddOutlined, PrinterOutlined, SendOutlined } from "@ant-design/icons";
import { App, Button, Card, Col, Descriptions, Form, Input, Modal, Row, Select, Space, Spin, Table, Tag } from "antd";
import AskAiButton from "@/components/ai/AskAiButton";
import dayjs from "dayjs";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import DocPicker from "@/components/DocPicker";
import DocRefTable from "@/components/DocRefTable";
import { EcrAiPanel, EcrChecklistCard, EcrSummaryCard } from "@/components/EcrAi";
import ImpactPanel from "@/components/ImpactPanel";
import LessonFromSource from "@/components/LessonFromSource";
import ProjectSelect from "@/components/ProjectSelect";
import {
  api,
  authUrl,
  ECN_STATUS,
  ECR_STATUS,
  PRIORITIES,
  REVIEW_STATUS,
  type ECN,
  type ECR,
  type ECRImpact,
  type Project,
  type Review,
} from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

const fmt = (t: string) => dayjs(t).format("YYYY-MM-DD HH:mm");

export default function ECRPage() {
  const { id } = useParams<{ id: string }>();
  const user = useCurrentUser();
  const router = useRouter();
  const { message } = App.useApp();
  const [e, setE] = useState<ECR | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [editing, setEditing] = useState(false);
  const [form] = Form.useForm();

  const [impact, setImpact] = useState<ECRImpact | null>(null);
  const load = useCallback(async () => {
    const [a, b] = await Promise.all([api<ECR>(`/api/changes/ecr/${id}`), api<ECRImpact>(`/api/changes/ecr/${id}/impact`)]);
    setE(a);
    setImpact(b);
  }, [id]);
  useEffect(() => {
    load().catch((err) => message.error(err.message));
    api<Project[]>("/api/projects").then(setProjects);
  }, [load, message]);

  if (!e) return <Spin />;
  const owner = e.raised_by.id === user.id || user.role === "admin";
  const editable = owner && (e.status === "draft" || e.status === "rejected" || e.status === "returned");
  const returnedReview = e.reviews.find((r) => r.status === "returned");

  async function save() {
    const v = await form.validateFields();
    try {
      setE(await api<ECR>(`/api/changes/ecr/${id}`, { method: "PATCH", json: { ...v, project_id: v.project_id ?? null } }));
      setImpact(await api<ECRImpact>(`/api/changes/ecr/${id}/impact`));
      setEditing(false);
      message.success("已儲存");
    } catch (err) {
      message.error((err as Error).message);
    }
  }

  async function addDocs(ids: number[]) {
    try {
      const all = Array.from(new Set([...e!.documents.map((d) => d.id), ...ids]));
      await api<ECR>(`/api/changes/ecr/${id}`, { method: "PATCH", json: { document_ids: all } });
      await load();
      message.success(`已加入 ${ids.length} 份文件`);
    } catch (err) {
      message.error((err as Error).message);
    }
  }

  async function submit() {
    try {
      const r = await api<Review>(`/api/changes/ecr/${id}/submit`, { method: "POST", json: {} });
      message.success(`已送審：${r.number}`);
      router.push(`/reviews/${r.id}`);
    } catch (err) {
      message.error((err as Error).message);
    }
  }

  async function openEcn() {
    try {
      const n = await api<ECN>("/api/changes/ecn", { method: "POST", json: { ecr_id: e!.id } });
      message.success(`已開立 ${n.number}`);
      router.push(`/changes/ecn/${n.id}`);
    } catch (err) {
      message.error((err as Error).message);
    }
  }

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Link href="/changes?tab=ecr">
        <ArrowLeftOutlined /> 回變更管理
      </Link>
      <Card
        title={
          <Space>
            <span>{e.number}</span>
            <span>{e.title}</span>
            <Tag color={ECR_STATUS[e.status].color}>{ECR_STATUS[e.status].label}</Tag>
          </Space>
        }
        extra={
          <Space wrap>
            <Button icon={<PrinterOutlined />} href={authUrl(`/api/changes/ecr/${e.id}/form.pdf`)} target="_blank" data-testid="ecr-form">
              列印設計變更單
            </Button>
            <AskAiButton target={{ type: "ecr", id: e.id, title: `${e.number ?? ""} ${e.title}`.trim() }} />
            {canEdit(user) && <LessonFromSource sourceType="ecr" sourceId={e.id} />}
            {editable && (
              <>
                <Button
                  icon={<EditOutlined />}
                  onClick={() => {
                    form.setFieldsValue({ ...e, project_id: e.project?.id, document_ids: e.documents.map((d) => d.id) });
                    setEditing(true);
                  }}
                >
                  編輯
                </Button>
                {returnedReview ? (
                  <Button type="primary" icon={<SendOutlined />} onClick={() => router.push(`/reviews/${returnedReview.id}`)}>
                    到審核單重新送出
                  </Button>
                ) : (
                  <Button type="primary" icon={<SendOutlined />} onClick={submit}>
                    送審
                  </Button>
                )}
              </>
            )}
            {canEdit(user) && e.status === "approved" && (
              <Button type="primary" icon={<FileAddOutlined />} onClick={openEcn}>
                開立 ECN
              </Button>
            )}
          </Space>
        }
      >
        <Descriptions size="small" column={{ xs: 1, md: 2, xl: 3 }}>
          <Descriptions.Item label="優先">
            <Tag color={PRIORITIES[e.priority]?.color}>{PRIORITIES[e.priority]?.label}</Tag>
          </Descriptions.Item>
          <Descriptions.Item label="專案">{e.project ? `${e.project.code} ${e.project.name}` : "—（預設流程）"}</Descriptions.Item>
          <Descriptions.Item label="提出">
            {e.raised_by.display_name}・{fmt(e.created_at)}
          </Descriptions.Item>
          <Descriptions.Item label="變更原因" span={3}>
            <span style={{ whiteSpace: "pre-line" }}>{e.reason || "—"}</span>
          </Descriptions.Item>
          {(e.before_text || e.after_text) && (
            <>
              <Descriptions.Item label="變更前" span={3}>
                <span style={{ whiteSpace: "pre-line" }}>{e.before_text || "—"}</span>
              </Descriptions.Item>
              <Descriptions.Item label="變更後" span={3}>
                <span style={{ whiteSpace: "pre-line" }}>{e.after_text || "—"}</span>
              </Descriptions.Item>
            </>
          )}
          <Descriptions.Item label="變更內容" span={3}>
            <span style={{ whiteSpace: "pre-line" }}>{e.description || "—"}</span>
          </Descriptions.Item>
        </Descriptions>
      </Card>
      <Card title={`受影響的文件（${e.documents.length}）`}>
        <DocRefTable docs={e.documents} />
      </Card>
      {impact && (
        <Card title="變更影響" data-testid="ecr-impact">
          <ImpactPanel
            key={`${impact.snapshot_at ?? ""}-${e.documents.length}`}
            live={impact.live}
            frozen={impact.snapshot}
            frozenAt={impact.snapshot_at}
            diff={impact.diff}
            onAddDocs={editable ? addDocs : undefined}
            exportHref={(frozen) => `/api/changes/ecr/${id}/impact.xlsx${frozen ? "?frozen=true" : ""}`}
          />
        </Card>
      )}
      <EcrAiPanel
        ecrId={e.id}
        editor={canEdit(user)}
        canAddDocs={editable}
        hasDocs={e.documents.length > 0}
        onApplied={() => load().catch((err) => message.error(err.message))}
      />
      <EcrSummaryCard s={e.ai_summary} />
      <EcrChecklistCard
        ecrId={e.id}
        list={e.checklist}
        editor={canEdit(user)}
        canEditItems={e.status !== "closed"}
        readOnly={e.status === "closed" ? true : undefined}
        onChange={(c) => setE({ ...e, checklist: c })}
      />
      {(e.reviews.length > 0 || e.notices.length > 0 || !!e.prototype_issues?.length) && (
        <Card title="相關單據">
          <Space direction="vertical">
            {e.prototype_issues?.map((x) => (
              <Link key={`pi-${x.id}`} href={`/prototypes/${x.build_id}?issue=${x.id}`} data-testid="ecr-proto-issue">
                來源試作問題 {x.number}（{x.build_code}）{x.title} <Tag>{x.status_label}</Tag>
              </Link>
            ))}
            {e.reviews.map((r) => (
              <Link key={r.id} href={`/reviews/${r.id}`}>
                審核單 {r.number} <Tag color={REVIEW_STATUS[r.status].color}>{REVIEW_STATUS[r.status].label}</Tag>
              </Link>
            ))}
            {e.notices.map((n) => (
              <Link key={n.id} href={`/changes/ecn/${n.id}`}>
                {n.number} {n.title} <Tag color={ECN_STATUS[n.status].color}>{ECN_STATUS[n.status].label}</Tag>
              </Link>
            ))}
          </Space>
        </Card>
      )}
      <Modal title="編輯 ECR" open={editing} onOk={save} onCancel={() => setEditing(false)} width={640} destroyOnHidden>
        <Form form={form} layout="vertical">
          <Form.Item name="title" label="標題" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item name="reason" label="變更原因">
            <Input.TextArea rows={2} />
          </Form.Item>
          <Row gutter={12}>
            <Col xs={24} sm={12}>
              <Form.Item name="before_text" label="變更前">
                <Input.TextArea rows={3} placeholder="例如：油孔孔徑 4 mm" />
              </Form.Item>
            </Col>
            <Col xs={24} sm={12}>
              <Form.Item name="after_text" label="變更後">
                <Input.TextArea rows={3} placeholder="例如：油孔孔徑 6 mm" />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item name="priority" label="優先順序">
            <Select options={Object.entries(PRIORITIES).map(([value, p]) => ({ value, label: p.label }))} />
          </Form.Item>
          <Form.Item name="project_id" label="專案">
            <ProjectSelect projects={projects} allowClear />
          </Form.Item>
          <Form.Item name="description" label="變更內容說明">
            <Input.TextArea rows={3} />
          </Form.Item>
          <Form.Item name="document_ids" label="受影響的文件">
            <DocPicker initial={e.documents} />
          </Form.Item>
        </Form>
      </Modal>
    </Space>
  );
}
