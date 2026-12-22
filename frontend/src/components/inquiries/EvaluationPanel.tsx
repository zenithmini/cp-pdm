"use client";

import { RobotOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Checkbox, Col, Form, Input, Popconfirm, Row, Select, Space, Tag, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import ManualPromptModal from "@/components/ai/ManualPromptModal";
import { api, INQUIRY_VERDICT, type CalcPackRow, type Inquiry, type InquiryAiDraft, type ManualPayload } from "@/lib/api";

const lines = (s: string) => s.split("\n").map((x) => x.trim()).filter(Boolean);
const FIELD_LABEL: Record<string, string> = { verdict: "結論", pack: "建議機種", summary: "摘要", risks: "風險", questions: "待確認事項", reply: "回覆內容" };

interface Values {
  verdict: string;
  pack_id: number | null;
  summary: string;
  risks: string;
  questions: string;
  reply: string;
  internal_note: string;
}

function AiDraft({ inquiry, onApplied }: { inquiry: Inquiry; onApplied: () => void }) {
  const { message } = App.useApp();
  const [draft, setDraft] = useState<InquiryAiDraft | null>(null);
  const [manual, setManual] = useState<ManualPayload | null>(null);
  const [picked, setPicked] = useState<string[]>([]);
  const [reply, setReply] = useState("");
  const [busy, setBusy] = useState(false);
  const base = `/api/inquiries/${inquiry.id}/ai`;

  const show = useCallback((d: InquiryAiDraft | null) => {
    setDraft(d);
    if (d) {
      setPicked(Object.keys(FIELD_LABEL).filter((k) => {
        const v = d.data[k as keyof InquiryAiDraft["data"]];
        return Array.isArray(v) ? v.length > 0 : !!v;
      }));
      setReply(d.data.reply);
    }
  }, []);

  useEffect(() => {
    api<{ draft: InquiryAiDraft | null }>(base).then((r) => show(r.draft)).catch(() => undefined);
  }, [base, show]);

  async function run() {
    setBusy(true);
    try {
      const r = await api<{ draft: InquiryAiDraft | null; manual: ManualPayload | null }>(base, { method: "POST" });
      if (r.manual) setManual(r.manual);
      else show(r.draft);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function apply() {
    if (!draft) return;
    try {
      await api(`/api/inquiries/ai/${draft.id}/apply`, { method: "POST", json: { fields: picked, edits: { reply } } });
      message.success(`已套用 ${picked.length} 個欄位`);
      setDraft(null);
      onApplied();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function dismiss() {
    if (!draft) return;
    await api(`/api/inquiries/ai/${draft.id}/dismiss`, { method: "POST" });
    setDraft(null);
  }

  const d = draft?.data;
  const ref = (n: number) => {
    const s = draft?.sources.find((x) => x.n === n);
    return s ? (
      <Link key={n} href={s.link} title={`${s.type_label} ${s.number} ${s.title}`}>
        [{n}]
      </Link>
    ) : null;
  };
  const row = (k: string, body: React.ReactNode) => (
    <Row key={k} gutter={8} style={{ marginBottom: 8 }}>
      <Col flex="120px">
        <Checkbox
          checked={picked.includes(k)}
          data-testid={`iq-ai-pick-${k}`}
          onChange={(e) => setPicked(e.target.checked ? [...picked, k] : picked.filter((x) => x !== k))}
        >
          {FIELD_LABEL[k]}
        </Checkbox>
      </Col>
      <Col flex="auto">{body}</Col>
    </Row>
  );

  return (
    <Card
      size="small"
      title={
        <Space>
          <RobotOutlined />
          AI 草擬評估
        </Space>
      }
      style={{ borderColor: "#d3adf7" }}
      extra={
        draft ? (
          <Space>
            <Button size="small" onClick={dismiss}>
              不採用
            </Button>
            <Button size="small" type="primary" disabled={!picked.length} onClick={apply} data-testid="iq-ai-apply">
              套用勾選欄位
            </Button>
          </Space>
        ) : (
          <Button size="small" icon={<RobotOutlined />} loading={busy} onClick={run} data-testid="iq-ai-run">
            AI 草擬
          </Button>
        )
      }
    >
      {!d ? (
        <Typography.Text type="secondary">AI 依對照結果（機種規格、凸輪案例範圍、設計經驗、類似詢價）草擬結論與回覆，逐欄勾選後才寫入評估。</Typography.Text>
      ) : (
        <div data-testid="iq-ai-draft">
          {row("verdict", d.verdict ? <Tag color={INQUIRY_VERDICT[d.verdict].color}>{INQUIRY_VERDICT[d.verdict].label}</Tag> : "—")}
          {row("pack", d.pack ? `${d.pack.number} ${d.pack.title}` : "—")}
          {row("summary", <Typography.Paragraph style={{ margin: 0, whiteSpace: "pre-wrap" }}>{d.summary || "—"}</Typography.Paragraph>)}
          {row(
            "risks",
            <ul style={{ margin: 0, paddingLeft: 18 }}>
              {d.risks.map((r, i) => (
                <li key={i}>
                  {r.text} {r.refs.map(ref)}
                </li>
              ))}
            </ul>,
          )}
          {row(
            "questions",
            <ul style={{ margin: 0, paddingLeft: 18 }}>
              {d.questions.map((q, i) => (
                <li key={i}>{q}</li>
              ))}
            </ul>,
          )}
          {row("reply", <Input.TextArea autoSize={{ minRows: 2 }} value={reply} onChange={(e) => setReply(e.target.value)} data-testid="iq-ai-reply" />)}
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {draft.provider === "manual" ? "手動模式" : `${draft.provider} ${draft.model}`}・{draft.created_by}・出處：
            {draft.sources.map((s) => (
              <span key={s.n}>
                {" "}
                [{s.n}] {s.type_label} {s.number}
              </span>
            ))}
          </Typography.Text>
        </div>
      )}
      <ManualPromptModal payload={manual} onClose={() => setManual(null)} onResult={(r) => show((r as { draft: InquiryAiDraft }).draft)} />
    </Card>
  );
}

/** 評估與回覆：工程師填寫結論、建議機種、風險、待確認事項與回覆；可用 AI 草擬 */
export default function EvaluationPanel({ inquiry, onChange }: { inquiry: Inquiry; onChange: (i: Inquiry) => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm<Values>();
  const [packs, setPacks] = useState<CalcPackRow[]>([]);
  const ev = inquiry.evaluation;
  const editable = inquiry.can.evaluate;

  const load = useCallback(() => {
    const e = inquiry.evaluation;
    form.setFieldsValue({
      verdict: e?.verdict || undefined,
      pack_id: e?.pack_id ?? null,
      summary: e?.summary ?? "",
      risks: (e?.risks ?? []).join("\n"),
      questions: (e?.questions ?? []).join("\n"),
      reply: e?.reply ?? "",
      internal_note: e?.internal_note ?? "",
    } as Values);
  }, [inquiry, form]);
  useEffect(load, [load]);
  useEffect(() => {
    if (editable) api<{ items: CalcPackRow[] }>("/api/calc-packs").then((r) => setPacks(r.items)).catch(() => undefined);
  }, [editable]);

  async function save(andReply = false) {
    const v = form.getFieldsValue();
    try {
      let r = await api<Inquiry>(`/api/inquiries/${inquiry.id}/evaluation`, {
        method: "PUT",
        json: { ...v, verdict: v.verdict || "", risks: lines(v.risks || ""), questions: lines(v.questions || "") },
      });
      if (andReply) r = await api<Inquiry>(`/api/inquiries/${inquiry.id}/reply`, { method: "POST" });
      message.success(andReply ? "已回覆並通知建立者" : "已儲存評估");
      onChange(r);
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function refresh() {
    onChange(await api<Inquiry>(`/api/inquiries/${inquiry.id}`));
  }

  if (!editable) {
    if (!ev) return <Alert type="info" message="工程師評估回覆後，這裡會顯示結論與回覆內容。" />;
    return (
      <Card size="small" data-testid="iq-evaluation">
        <Space direction="vertical" style={{ width: "100%" }}>
          <div>
            結論：{ev.verdict ? <Tag color={INQUIRY_VERDICT[ev.verdict].color}>{INQUIRY_VERDICT[ev.verdict].label}</Tag> : "—"}　建議機種：
            {ev.pack ? `${ev.pack.number} ${ev.pack.title}` : "—"}
          </div>
          {ev.summary && <Typography.Paragraph style={{ whiteSpace: "pre-wrap" }}>{ev.summary}</Typography.Paragraph>}
          {!!ev.risks?.length && (
            <div>
              <Typography.Text strong>風險與注意事項</Typography.Text>
              <ul>{ev.risks.map((x, i) => <li key={i}>{x}</li>)}</ul>
            </div>
          )}
          {!!ev.questions?.length && (
            <div>
              <Typography.Text strong>需向客戶確認</Typography.Text>
              <ul>{ev.questions.map((x, i) => <li key={i}>{x}</li>)}</ul>
            </div>
          )}
          {ev.reply && (
            <Card size="small" title="回覆內容" type="inner">
              <Typography.Paragraph style={{ whiteSpace: "pre-wrap", margin: 0 }}>{ev.reply}</Typography.Paragraph>
            </Card>
          )}
          <Typography.Text type="secondary">
            評估：{ev.by}　{ev.at?.slice(0, 10)}
          </Typography.Text>
        </Space>
      </Card>
    );
  }

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <AiDraft inquiry={inquiry} onApplied={refresh} />
      <Card size="small" title="評估" data-testid="iq-evaluation">
        <Form form={form} layout="vertical">
          <Row gutter={12}>
            <Col span={8}>
              <Form.Item name="verdict" label="結論">
                <Select
                  data-testid="iq-verdict"
                  allowClear
                  options={Object.entries(INQUIRY_VERDICT).map(([value, v]) => ({ value, label: v.label }))}
                />
              </Form.Item>
            </Col>
            <Col span={16}>
              <Form.Item name="pack_id" label="建議機種">
                <Select
                  allowClear
                  showSearch
                  optionFilterProp="label"
                  data-testid="iq-pack"
                  options={packs.map((p) => ({ value: p.id, label: `${p.number} ${p.model_document.full_number} ${p.model_document.title} ${p.variant}` }))}
                />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item name="summary" label="摘要">
            <Input.TextArea autoSize={{ minRows: 2 }} data-testid="iq-summary" />
          </Form.Item>
          <Row gutter={12}>
            <Col span={12}>
              <Form.Item name="risks" label="風險與注意事項（一行一項）">
                <Input.TextArea autoSize={{ minRows: 3 }} data-testid="iq-risks" />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="questions" label="需向客戶確認（一行一項）">
                <Input.TextArea autoSize={{ minRows: 3 }} data-testid="iq-questions" />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item name="reply" label="回覆客戶的內容（會印在技術評估書）">
            <Input.TextArea autoSize={{ minRows: 3 }} data-testid="iq-reply" />
          </Form.Item>
          <Form.Item name="internal_note" label="內部備註（只有工程師看得到）">
            <Input.TextArea autoSize={{ minRows: 1 }} data-testid="iq-internal" />
          </Form.Item>
          <Space>
            <Button onClick={() => save(false)} data-testid="iq-eval-save">
              儲存評估
            </Button>
            <Popconfirm title={inquiry.status === "replied" ? "重新回覆並通知建立者？" : "回覆並通知建立者？"} onConfirm={() => save(true)} okButtonProps={{ id: "iq-reply-ok" }}>
              <Button type="primary" data-testid="iq-reply-btn">
                {inquiry.status === "replied" ? "儲存並重新回覆" : "儲存並回覆"}
              </Button>
            </Popconfirm>
          </Space>
        </Form>
      </Card>
      {inquiry.history.length > 0 && (
        <Card size="small" title={`回覆紀錄（${inquiry.history.length}）`}>
          <ul style={{ margin: 0, paddingLeft: 20 }}>
            {inquiry.history.map((h, i) => (
              <li key={i}>
                {h.at.slice(0, 16).replace("T", " ")} {h.by}：{h.verdict ? INQUIRY_VERDICT[h.verdict].label : "—"}
                <Typography.Text type="secondary">　{(h.reply ?? "").slice(0, 80)}</Typography.Text>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </Space>
  );
}
