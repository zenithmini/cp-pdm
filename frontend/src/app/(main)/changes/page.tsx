"use client";

import { PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Checkbox, Col, Form, Input, Modal, Row, Segmented, Select, Space, Table, Tag, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import DispositionReport from "@/components/DispositionReport";
import DocPicker from "@/components/DocPicker";
import ProjectSelect from "@/components/ProjectSelect";
import {
  api,
  ECN_STATUS,
  ECR_STATUS,
  PRIORITIES,
  type ECN,
  type ECNBrief,
  type ECR,
  type ECRBrief,
  type DocRef,
  type Project,
} from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

const fmt = (t: string) => dayjs(t).format("YYYY-MM-DD HH:mm");

function Changes() {
  const user = useCurrentUser();
  const router = useRouter();
  const params = useSearchParams();
  const { message } = App.useApp();
  const tab = params.get("tab") === "ecn" ? "ecn" : params.get("tab") === "disposition" ? "disposition" : "ecr";
  const dispOpen = params.get("disposition") === "open";
  const [ecrs, setEcrs] = useState<ECRBrief[]>([]);
  const [ecns, setEcns] = useState<ECNBrief[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [q, setQ] = useState("");
  const [creating, setCreating] = useState<"ecr" | "ecn" | null>(null);
  const [saving, setSaving] = useState(false);
  const [initialDocs, setInitialDocs] = useState<DocRef[]>([]);
  const [form] = Form.useForm();

  // 從文件頁「提出 ECR」進來：?new=ecr&doc=ID 帶入受影響文件
  const newKind = params.get("new");
  const newDoc = params.get("doc");
  useEffect(() => {
    if (newKind !== "ecr" && newKind !== "ecn") return;
    (async () => {
      if (newDoc) {
        const d = await api<DocRef>(`/api/documents/${newDoc}`);
        setInitialDocs([d]);
        form.setFieldsValue({ document_ids: [d.id] });
      }
      setCreating(newKind);
    })().catch((e) => message.error(e.message));
  }, [newKind, newDoc, form, message]);

  const load = useCallback(async () => {
    const sp = q ? `?q=${encodeURIComponent(q)}` : "";
    const ecnSp = new URLSearchParams(q ? { q } : {});
    if (dispOpen) ecnSp.set("disposition", "open");
    const [a, b] = await Promise.all([api<ECRBrief[]>(`/api/changes/ecr${sp}`), api<ECNBrief[]>(`/api/changes/ecn?${ecnSp}`)]);
    setEcrs(a);
    setEcns(b);
  }, [q, dispOpen]);

  useEffect(() => {
    load().catch((e) => message.error(e.message));
    api<Project[]>("/api/projects").then(setProjects);
  }, [load, message]);

  async function create() {
    const v = await form.validateFields();
    setSaving(true);
    try {
      if (creating === "ecr") {
        const e = await api<ECR>("/api/changes/ecr", { method: "POST", json: { ...v, document_ids: v.document_ids ?? [] } });
        router.push(`/changes/ecr/${e.id}`);
      } else {
        const n = await api<ECN>("/api/changes/ecn", { method: "POST", json: { ...v, document_ids: v.document_ids ?? [] } });
        router.push(`/changes/ecn/${n.id}`);
      }
      setCreating(null);
      form.resetFields();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card
      title="變更管理"
      extra={
        canEdit(user) && (
          <Space>
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreating("ecr")}>
              提出 ECR
            </Button>
            <Button icon={<PlusOutlined />} onClick={() => setCreating("ecn")}>
              直接開 ECN
            </Button>
          </Space>
        )
      }
    >
      <Space wrap style={{ marginBottom: 16 }}>
        <Segmented
          value={tab}
          onChange={(v) => router.push(`/changes?tab=${v}`)}
          options={[
            { value: "ecr", label: `ECR 變更申請（${ecrs.length}）` },
            { value: "ecn", label: `ECN 變更通知（${ecns.length}）` },
            { value: "disposition", label: "處置與成本" },
          ]}
        />
        {tab !== "disposition" && <Input.Search placeholder="搜尋單號、標題" allowClear style={{ width: 240 }} onSearch={setQ} />}
        {tab === "ecn" && (
          <Checkbox
            checked={dispOpen}
            data-testid="filter-disp-open"
            onChange={(e) => router.push(`/changes?tab=ecn${e.target.checked ? "&disposition=open" : ""}`)}
          >
            只看處置未完成
          </Checkbox>
        )}
      </Space>
      {tab === "disposition" ? (
        <DispositionReport />
      ) : tab === "ecr" ? (
        <Table<ECRBrief>
        className="pdm-sticky"
          rowKey="id"
          dataSource={ecrs}
          onRow={(e) => ({ onClick: () => router.push(`/changes/ecr/${e.id}`), style: { cursor: "pointer" } })}
          columns={[
            { title: "單號", dataIndex: "number", width: 120, render: (v, e) => <Link href={`/changes/ecr/${e.id}`}>{v}</Link> },
            { title: "標題", dataIndex: "title" },
            {
              title: "優先",
              dataIndex: "priority",
              width: 80,
              render: (p) => <Tag color={PRIORITIES[p]?.color}>{PRIORITIES[p]?.label ?? p}</Tag>,
            },
            {
              title: "狀態",
              dataIndex: "status",
              width: 100,
              render: (s: ECRBrief["status"]) => <Tag color={ECR_STATUS[s].color}>{ECR_STATUS[s].label}</Tag>,
            },
            { title: "提出人", width: 110, render: (_, e) => e.raised_by.display_name },
            { title: "建立時間", dataIndex: "created_at", width: 150, render: fmt },
          ]}
        />
      ) : (
        <Table<ECNBrief>
        className="pdm-sticky"
          rowKey="id"
          dataSource={ecns}
          onRow={(n) => ({ onClick: () => router.push(`/changes/ecn/${n.id}`), style: { cursor: "pointer" } })}
          columns={[
            { title: "單號", dataIndex: "number", width: 120, render: (v, n) => <Link href={`/changes/ecn/${n.id}`}>{v}</Link> },
            { title: "標題", dataIndex: "title" },
            { title: "來源 ECR", width: 120, render: (_, n) => n.ecr?.number ?? "—" },
            {
              title: "狀態",
              width: 140,
              render: (_, n) => (
                <Space size={4}>
                  <Tag color={ECN_STATUS[n.status].color}>{ECN_STATUS[n.status].label}</Tag>
                  {!n.executed_at && <Tag>未執行</Tag>}
                </Space>
              ),
            },
            {
              title: "生效",
              width: 170,
              render: (_, n) =>
                n.effective ? <Tag color="green">已生效</Tag> : <Typography.Text>{n.effectivity_text || "—"}</Typography.Text>,
            },
            {
              title: "舊版處置",
              width: 110,
              render: (_, n) =>
                !n.disposition_total ? (
                  <Typography.Text type="secondary">—</Typography.Text>
                ) : n.disposition_open ? (
                  <Tag color="orange">
                    {n.disposition_total - n.disposition_open} / {n.disposition_total}
                  </Tag>
                ) : (
                  <Tag color="green">完成</Tag>
                ),
            },
            { title: "開立人", width: 110, render: (_, n) => n.created_by.display_name },
            { title: "建立時間", dataIndex: "created_at", width: 150, render: fmt },
          ]}
        />
      )}

      <Modal
        title={creating === "ecr" ? "提出 ECR（工程變更申請）" : "開立 ECN（不經 ECR）"}
        open={!!creating}
        onOk={create}
        confirmLoading={saving}
        onCancel={() => setCreating(null)}
        destroyOnHidden
        width={640}
      >
        <Form form={form} layout="vertical" initialValues={{ priority: "normal" }} preserve={false}>
          <Form.Item name="title" label="標題" rules={[{ required: true, message: "請輸入標題" }]}>
            <Input maxLength={255} />
          </Form.Item>
          {creating === "ecr" && (
            <>
              <Form.Item name="reason" label="變更原因">
                <Input.TextArea rows={2} placeholder="例如：組裝干涉、客戶要求、降低成本" />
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
              <Space style={{ width: "100%" }} styles={{ item: { flex: 1 } }}>
                <Form.Item name="priority" label="優先順序">
                  <Select options={Object.entries(PRIORITIES).map(([value, p]) => ({ value, label: p.label }))} />
                </Form.Item>
                <Form.Item name="project_id" label="專案" extra="決定使用哪個審核流程">
                  <ProjectSelect projects={projects} allowClear />
                </Form.Item>
              </Space>
            </>
          )}
          <Form.Item name="description" label="變更內容說明">
            <Input.TextArea rows={3} />
          </Form.Item>
          <Form.Item
            name="document_ids"
            label="受影響的文件"
            rules={creating === "ecn" ? [{ required: true, message: "請選擇文件" }] : []}
          >
            <DocPicker key={initialDocs.map((d) => d.id).join(",")} initial={initialDocs} />
          </Form.Item>
        </Form>
      </Modal>
    </Card>
  );
}

export default function ChangesPage() {
  return (
    <Suspense>
      <Changes />
    </Suspense>
  );
}
