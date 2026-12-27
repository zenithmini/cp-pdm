"use client";

import { ArrowLeftOutlined, EditOutlined, FilePdfOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Checkbox, Descriptions, Form, Input, Modal, Popconfirm, Select, Space, Spin, Table, Tabs, Tag, Typography } from "antd";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import EvaluationPanel from "@/components/inquiries/EvaluationPanel";
import InquiryForm from "@/components/inquiries/InquiryForm";
import MatchView from "@/components/inquiries/MatchView";
import { api, authUrl, INQUIRY_STATUS, INQUIRY_VERDICT, type CalcPackRow, type Inquiry, type InquiryItem } from "@/lib/api";
import { can, canEdit, useCurrentUser } from "@/lib/session";

const CRIT: Record<string, string> = { ">=": "≥", "<=": "≤", text: "文字" };

function ConvertModal({ inquiry, open, onClose, onDone }: { inquiry: Inquiry; open: boolean; onClose: () => void; onDone: (i: Inquiry) => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [packs, setPacks] = useState<CalcPackRow[]>([]);
  useEffect(() => {
    if (!open) return;
    api<{ items: CalcPackRow[] }>("/api/calc-packs").then((r) => setPacks(r.items));
    form.setFieldsValue({ code: "", name: `${inquiry.customer} ${inquiry.title}`.slice(0, 200), pack_id: inquiry.evaluation?.pack_id ?? null, make_estimate: true });
  }, [open, inquiry, form]);
  async function save() {
    const v = await form.validateFields();
    try {
      const r = await api<Inquiry>(`/api/inquiries/${inquiry.id}/convert`, { method: "POST", json: v });
      message.success(`已建立專案 ${r.project?.code}`);
      onDone(r);
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  return (
    <Modal open={open} title="接單轉專案" onCancel={onClose} onOk={save} okText="建立專案" okButtonProps={{ id: "iq-convert-ok" }}>
      <Form form={form} layout="vertical">
        <Form.Item name="code" label="專案代號" rules={[{ required: true, message: "請填專案代號" }]}>
          <Input data-testid="iq-convert-code" />
        </Form.Item>
        <Form.Item name="name" label="專案名稱" rules={[{ required: true, message: "請填專案名稱" }]}>
          <Input />
        </Form.Item>
        <Form.Item name="pack_id" label="機種（成本估算用）">
          <Select
            allowClear
            showSearch
            optionFilterProp="label"
            options={packs.map((p) => ({ value: p.id, label: `${p.number} ${p.model_document.full_number} ${p.model_document.title} ${p.variant}` }))}
          />
        </Form.Item>
        <Form.Item name="make_estimate" valuePropName="checked">
          <Checkbox data-testid="iq-convert-estimate">同時開成本估算單</Checkbox>
        </Form.Item>
        <Typography.Text type="secondary">每項客戶需求會寫入新專案的「需求追溯」。</Typography.Text>
      </Form>
    </Modal>
  );
}

export default function InquiryPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const user = useCurrentUser();
  const eng = canEdit(user);
  const register = can(user, "sales", "edit") && can(user, "projects", "edit");
  const { message } = App.useApp();
  const [inq, setInq] = useState<Inquiry | null>(null);
  const [err, setErr] = useState("");
  const [tab, setTab] = useState("items");
  const [editing, setEditing] = useState(false);
  const [converting, setConverting] = useState(false);
  const [lostOpen, setLostOpen] = useState(false);
  const [reason, setReason] = useState("");

  const load = useCallback(() => {
    api<Inquiry>(`/api/inquiries/${id}`).then(setInq).catch((e) => setErr((e as Error).message));
  }, [id]);
  useEffect(load, [load]);
  useEffect(() => {
    if (inq && eng && inq.status !== "draft" && tab === "items" && inq.status === "evaluating") setTab("match");
    // 只在第一次載入時切換
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [inq?.id]);

  async function act(path: string, ok: string, json?: unknown) {
    try {
      setInq(await api<Inquiry>(`/api/inquiries/${id}/${path}`, { method: "POST", json }));
      message.success(ok);
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  if (err) return <Alert type="error" message={err} />;
  if (!inq) return <Spin />;
  const ev = inq.evaluation;
  const c = inq.can;

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Button icon={<ArrowLeftOutlined />} onClick={() => router.push("/inquiries")}>
        返回客戶詢價
      </Button>
      <Card
        data-testid="iq-detail"
        title={
          <Space>
            {inq.number}
            <span>{inq.customer}：{inq.title}</span>
            <Tag color={INQUIRY_STATUS[inq.status].color} data-testid="iq-status">
              {inq.status_label}
            </Tag>
            {inq.verdict && (
              <Tag color={INQUIRY_VERDICT[inq.verdict].color} data-testid="iq-verdict-tag">
                {INQUIRY_VERDICT[inq.verdict].label}
              </Tag>
            )}
          </Space>
        }
        extra={
          <Space wrap>
            {c.edit && (
              <Button icon={<EditOutlined />} onClick={() => setEditing(true)} data-testid="iq-edit">
                修改
              </Button>
            )}
            {c.submit && (
              <Button type="primary" onClick={() => act("submit", "已送出評估")} data-testid="iq-submit">
                送出評估
              </Button>
            )}
            {c.pdf && (
              <Button icon={<FilePdfOutlined />} href={authUrl(`/api/inquiries/${inq.id}/report.pdf`)} target="_blank" data-testid="iq-pdf">
                技術評估書
              </Button>
            )}
            {c.convert && (
              <Button type="primary" onClick={() => setConverting(true)} data-testid="iq-convert">
                接單轉專案
              </Button>
            )}
            {register && (inq.status === "replied" || inq.status === "won") && (
              <Button onClick={() => router.push(`/orders?new=1&inquiry=${inq.id}`)} data-testid="iq-order">
                登錄藍單
              </Button>
            )}
            {eng && (inq.status === "evaluating" || inq.status === "replied") && (
              <Button onClick={() => setLostOpen(true)} data-testid="iq-lost">
                未成交
              </Button>
            )}
            {c.reopen && (
              <Button onClick={() => act("reopen", "已重新開啟評估")} data-testid="iq-reopen">
                重新評估
              </Button>
            )}
            {c.cancel && (
              <Popconfirm title="取消這張詢價？" onConfirm={() => act("cancel", "已取消")}>
                <Button danger>取消詢價</Button>
              </Popconfirm>
            )}
            {c.delete && (
              <Popconfirm
                title="刪除這張詢價？"
                onConfirm={async () => {
                  await api(`/api/inquiries/${inq.id}`, { method: "DELETE" });
                  router.push("/inquiries");
                }}
              >
                <Button danger>刪除</Button>
              </Popconfirm>
            )}
          </Space>
        }
      >
        <Descriptions size="small" column={4}>
          <Descriptions.Item label="產品">{inq.product_label}</Descriptions.Item>
          <Descriptions.Item label="數量">{inq.quantity ?? "—"}</Descriptions.Item>
          <Descriptions.Item label="聯絡人">{inq.contact || "—"}</Descriptions.Item>
          <Descriptions.Item label="回覆期限">
            {inq.reply_due ?? "—"}
            {inq.days_left !== null && inq.days_left < 0 && <Tag color="red" style={{ marginLeft: 8 }}>逾期 {-inq.days_left} 天</Tag>}
          </Descriptions.Item>
          <Descriptions.Item label="評估工程師">{inq.assignee?.name ?? "—"}</Descriptions.Item>
          <Descriptions.Item label="建立">{inq.created_by?.name}　{inq.created_at.slice(0, 10)}</Descriptions.Item>
          {inq.project && (
            <Descriptions.Item label="專案">
              <Link href={`/requirements?project=${inq.project.id}`} data-testid="iq-project">
                {inq.project.code} {inq.project.name}
              </Link>
            </Descriptions.Item>
          )}
          {inq.estimate && (
            <Descriptions.Item label="成本估算">
              <Link href={`/estimates/${inq.estimate.id}`} data-testid="iq-estimate">
                {inq.estimate.number}
              </Link>
            </Descriptions.Item>
          )}
          {inq.lost_reason && <Descriptions.Item label="未成交原因">{inq.lost_reason}</Descriptions.Item>}
          {inq.application && (
            <Descriptions.Item label="應用說明" span={4}>
              {inq.application}
            </Descriptions.Item>
          )}
          {inq.documents.length > 0 && (
            <Descriptions.Item label="關聯文件" span={4}>
              <Space wrap>
                {inq.documents.map((d) => (
                  <Link key={d.id} href={`/documents/${d.id}`}>
                    {d.number} {d.title}
                  </Link>
                ))}
              </Space>
            </Descriptions.Item>
          )}
          {inq.notes && (
            <Descriptions.Item label="備註" span={4}>
              {inq.notes}
            </Descriptions.Item>
          )}
        </Descriptions>
        <Tabs
          activeKey={tab}
          onChange={setTab}
          items={[
            {
              key: "items",
              label: `客戶需求（${inq.items.length}）`,
              children: (
                <Table<InquiryItem>
                  rowKey={(_, i) => String(i)}
                  size="small"
                  pagination={false}
                  dataSource={inq.items}
                  data-testid="iq-items-view"
                  columns={[
                    { title: "項目", dataIndex: "label" },
                    {
                      title: "需求",
                      render: (_, r) => (r.criterion === "text" ? "—" : `${CRIT[r.criterion]} ${r.value} ${r.unit}`),
                    },
                    { title: "優先度", width: 80, render: (_, r) => (r.priority === "must" ? <Tag color="blue">必須</Tag> : <Tag>希望</Tag>) },
                    { title: "說明", dataIndex: "note" },
                  ]}
                />
              ),
            },
            ...(eng && inq.status !== "draft" ? [{ key: "match", label: "對照結果", children: <MatchView id={inq.id} /> }] : []),
            ...(inq.status !== "draft"
              ? [{ key: "eval", label: ev?.verdict ? "評估與回覆" : "評估與回覆（未完成）", children: <EvaluationPanel inquiry={inq} onChange={setInq} /> }]
              : []),
          ]}
        />
      </Card>
      <InquiryForm
        open={editing}
        inquiry={inq}
        onClose={() => setEditing(false)}
        onSaved={(i) => {
          setEditing(false);
          setInq(i);
        }}
      />
      <ConvertModal
        inquiry={inq}
        open={converting}
        onClose={() => setConverting(false)}
        onDone={(i) => {
          setConverting(false);
          setInq(i);
        }}
      />
      <Modal
        open={lostOpen}
        title="標示未成交"
        onCancel={() => setLostOpen(false)}
        okButtonProps={{ id: "iq-lost-ok" }}
        onOk={async () => {
          await act("lost", "已標示未成交", { reason });
          setLostOpen(false);
        }}
      >
        <Input.TextArea rows={3} placeholder="未成交原因（價格、交期、規格不符…）" value={reason} onChange={(e) => setReason(e.target.value)} data-testid="iq-lost-reason" />
      </Modal>
    </Space>
  );
}
