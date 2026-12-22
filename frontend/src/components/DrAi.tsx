"use client";

import { RobotOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Checkbox, DatePicker, Input, List, Select, Space, Tag, Typography } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import { useCallback, useEffect, useState } from "react";
import ManualPromptModal from "@/components/ai/ManualPromptModal";
import { RefLinks, Refs } from "@/components/EcrAi";
import { aiEnabled, aiModeText, useAiStatus } from "@/lib/ai";
import {
  api,
  DR_AI_TOPIC,
  DR_CONCLUSION,
  GATE_AI_LEVEL,
  type DrAiKind,
  type DrAiPrep,
  type DrAiReview,
  type DrAiRun,
  type GateAiCheck,
  type ManualPayload,
} from "@/lib/api";

type Row = { on: boolean; text: string };
type ActRow = { on: boolean; title: string; owner_id: number | null; due: Dayjs; severity: "normal" | "important"; document_id: number | null };

const LABEL: Record<DrAiKind, { run: string; title: string; hint: string }> = {
  prep: {
    run: "AI 審查重點",
    title: "AI 審查重點（草稿）",
    hint: "AI 讀審查文件、專案需求、計算結果、DFMEA 與過去相關記錄，草擬審查重點與提問清單；勾選確認後才寫入",
  },
  minutes: {
    run: "AI 整理決議",
    title: "AI 決議與待辦（草稿）",
    hint: "AI 只從會議紀錄整理結論、決議摘要與待辦（負責人限與會人）；勾選確認後才建立待辦",
  },
  gate: {
    run: "AI 過關檢查",
    title: "AI 過關檢查（草稿）",
    hint: "AI 讀自動檢查、人工項目、DR 會議與相關記錄，列出缺漏項目與建議附帶條件；AI 不會簽核",
  },
};

/** 會議頁／閘門頁：AI 按鈕與草稿面板（prep、minutes、gate 共用）。 */
export function DrAiPanel({
  kind,
  base,
  canRun,
  disabledReason,
  onApplied,
}: {
  kind: DrAiKind;
  base: string; // /api/design-reviews/{id}/ai/prep 或 /api/projects/{pid}/gates/{key}/ai
  canRun: boolean;
  disabledReason?: string;
  onApplied: () => void;
}) {
  const { message } = App.useApp();
  const status = useAiStatus();
  const on = aiEnabled(status, "dr");
  const [draft, setDraft] = useState<DrAiReview | null>(null);
  const [busy, setBusy] = useState(false);
  const [manual, setManual] = useState<ManualPayload | null>(null);
  const [summary, setSummary] = useState("");
  const [takeSummary, setTakeSummary] = useState(true);
  const [rows, setRows] = useState<Record<string, Row[]>>({});
  const [acts, setActs] = useState<ActRow[]>([]);
  const [takeConclusion, setTakeConclusion] = useState(true);

  const show = useCallback((r: DrAiReview | null) => {
    setDraft(r);
    if (!r) return;
    const d = r.data;
    setSummary(d.summary ?? d.decision ?? "");
    setTakeSummary(!!(d.summary ?? d.decision));
    setTakeConclusion(!!d.conclusion);
    setRows({
      focus: (d.focus ?? []).map((x) => ({ on: true, text: x.text })),
      questions: (d.questions ?? []).map((x) => ({ on: true, text: x.text })),
      gaps: (d.gaps ?? []).map((x) => ({ on: true, text: x.text })),
      conditions: (d.conditions ?? []).map((x) => ({ on: true, text: x })),
    });
    const users = Object.fromEntries((r.candidates.users ?? []).map((u) => [u.u, u.id]));
    const docs = Object.fromEntries((r.candidates.docs ?? []).map((x) => [x.d, x.id]));
    setActs((d.actions ?? []).map((a) => ({ on: true, title: a.title, owner_id: users[a.owner] ?? null, due: dayjs().add(a.due_days, "day"),
      severity: a.severity, document_id: docs[a.doc] ?? null })));
  }, []);
  useEffect(() => {
    api<{ draft: DrAiReview | null }>(base).then((r) => show(r.draft)).catch(() => {});
  }, [base, show]);

  async function runAi() {
    setBusy(true);
    try {
      const r = await api<DrAiRun>(base, { method: "POST" });
      if (r.manual) setManual(r.manual);
      else show(r.review);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const pick = (k: string) => (rows[k] ?? []).map((x, i) => ({ i, text: x.text, on: x.on })).filter((x) => x.on).map(({ i, text }) => ({ i, text }));
  async function apply() {
    if (!draft) return;
    const take: Record<string, unknown> =
      kind === "minutes"
        ? {
            conclusion: takeConclusion,
            decision: takeSummary ? summary || true : false,
            actions: acts
              .map((a, i) => ({ ...a, i }))
              .filter((a) => a.on)
              .map((a) => ({ i: a.i, title: a.title, owner_id: a.owner_id, due_date: a.due.format("YYYY-MM-DD"), severity: a.severity,
                document_id: a.document_id })),
          }
        : kind === "prep"
          ? { summary: takeSummary ? summary || true : false, focus: pick("focus"), questions: pick("questions") }
          : { summary: takeSummary ? summary || true : false, gaps: pick("gaps").map((x) => x.i), conditions: pick("conditions") };
    setBusy(true);
    try {
      await api(`/api/dr-ai/${draft.id}/apply`, { method: "POST", json: take });
      message.success(kind === "minutes" ? "已套用，待辦已建立並通知負責人" : "已套用");
      setDraft(null);
      onApplied();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function dismiss() {
    if (!draft) return;
    try {
      await api(`/api/dr-ai/${draft.id}/dismiss`, { method: "POST" });
      setDraft(null);
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  if (!status || (!on && !draft) || (!canRun && !draft)) return null;
  const d = draft?.data;
  const L = LABEL[kind];
  const list = (k: string, refs: (i: number) => number[], label: (i: number) => React.ReactNode = () => null) =>
    (rows[k] ?? []).map((x, i) => (
      <Space key={i} align="start" style={{ width: "100%" }}>
        <Checkbox checked={x.on} data-testid={`dr-ai-${k}-${i}`}
          onChange={(e) => setRows((rs) => ({ ...rs, [k]: rs[k].map((y, j) => (j === i ? { ...y, on: e.target.checked } : y)) }))} />
        {label(i)}
        <Input size="small" value={x.text} maxLength={300} style={{ width: 520 }}
          onChange={(e) => setRows((rs) => ({ ...rs, [k]: rs[k].map((y, j) => (j === i ? { ...y, text: e.target.value } : y)) }))} />
        {draft && <Refs refs={refs(i)} sources={draft.sources} />}
      </Space>
    ));
  return (
    <>
      {!draft && (
        <Space wrap data-testid={`dr-ai-${kind}`}>
          <Button icon={<RobotOutlined />} loading={busy} disabled={!!disabledReason} onClick={runAi} data-testid={`dr-ai-run-${kind}`}>
            {L.run}
          </Button>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {disabledReason || `${L.hint}（${aiModeText(status, "dr")}）`}
          </Typography.Text>
        </Space>
      )}
      {draft && d && (
        <Card
          size="small"
          style={{ borderColor: "#d3adf7" }}
          data-testid={`dr-ai-draft-${kind}`}
          title={
            <Space>
              <RobotOutlined />
              {L.title}
              {d.level && <Tag color={GATE_AI_LEVEL[d.level]?.color}>{GATE_AI_LEVEL[d.level]?.label}</Tag>}
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {draft.provider === "manual" ? "手動貼回" : draft.model}・{draft.created_by}
              </Typography.Text>
            </Space>
          }
          extra={
            canRun && (
              <Space>
                {on && <Button size="small" onClick={runAi} loading={busy}>重新分析</Button>}
                <Button size="small" onClick={dismiss} data-testid={`dr-ai-dismiss-${kind}`}>不採用</Button>
                <Button size="small" type="primary" onClick={apply} loading={busy} data-testid={`dr-ai-apply-${kind}`}>套用勾選項目</Button>
              </Space>
            )
          }
        >
          <Space direction="vertical" style={{ width: "100%" }}>
            <Alert type="info" showIcon message="AI 只依下方資料整理，出處 [編號] 可點開原記錄；請確認內容正確再套用。" />
            {kind === "minutes" && d.conclusion && (
              <Checkbox checked={takeConclusion} onChange={(e) => setTakeConclusion(e.target.checked)} data-testid="dr-ai-take-conclusion">
                結論改為 <Tag color={DR_CONCLUSION[d.conclusion as keyof typeof DR_CONCLUSION]?.color}>
                  {DR_CONCLUSION[d.conclusion as keyof typeof DR_CONCLUSION]?.label}
                </Tag>
              </Checkbox>
            )}
            <div>
              <Checkbox checked={takeSummary} onChange={(e) => setTakeSummary(e.target.checked)} data-testid="dr-ai-take-summary">
                <Typography.Text strong>{kind === "minutes" ? "決議摘要（附加到會議紀錄最後）" : kind === "prep" ? "審查摘要" : "判斷理由"}</Typography.Text>
              </Checkbox>
              <Input.TextArea value={summary} onChange={(e) => setSummary(e.target.value)} autoSize={{ minRows: 2, maxRows: 8 }}
                style={{ marginTop: 4 }} data-testid="dr-ai-summary" />
            </div>
            {kind === "prep" && (
              <>
                <Typography.Text strong>審查重點</Typography.Text>
                {list("focus", (i) => d.focus?.[i]?.refs ?? [], (i) => <Tag>{DR_AI_TOPIC[d.focus?.[i]?.topic ?? "other"]}</Tag>)}
                <Typography.Text strong>提問清單</Typography.Text>
                {list("questions", (i) => d.questions?.[i]?.refs ?? [])}
              </>
            )}
            {kind === "gate" && (
              <>
                <Typography.Text strong>缺漏或風險項目</Typography.Text>
                {(rows.gaps ?? []).length === 0 && <Typography.Text type="secondary">AI 沒有列出缺漏項目</Typography.Text>}
                {list("gaps", (i) => d.gaps?.[i]?.refs ?? [])}
                <Typography.Text strong>建議附帶條件</Typography.Text>
                {(rows.conditions ?? []).length === 0 && <Typography.Text type="secondary">沒有建議條件</Typography.Text>}
                {list("conditions", () => [])}
              </>
            )}
            {kind === "minutes" && (
              <>
                <Typography.Text strong>待辦（勾選的會建立並通知負責人，可以先修改）</Typography.Text>
                {acts.length === 0 && <Typography.Text type="secondary">AI 沒有從會議紀錄找到待辦</Typography.Text>}
                {acts.map((a, i) => {
                  const set = (patch: Partial<ActRow>) => setActs((xs) => xs.map((y, j) => (j === i ? { ...y, ...patch } : y)));
                  return (
                    <Space key={i} wrap align="start" data-testid={`dr-ai-action-${i}`}>
                      <Checkbox checked={a.on} onChange={(e) => set({ on: e.target.checked })} data-testid={`dr-ai-action-on-${i}`} />
                      <Input size="small" value={a.title} maxLength={255} style={{ width: 320 }} onChange={(e) => set({ title: e.target.value })} />
                      <Select size="small" allowClear placeholder="負責人" style={{ width: 130 }} value={a.owner_id ?? undefined}
                        onChange={(v) => set({ owner_id: v ?? null })} data-testid={`dr-ai-action-owner-${i}`}
                        options={(draft.candidates.users ?? []).map((u) => ({ value: u.id, label: u.name }))} />
                      <DatePicker size="small" value={a.due} allowClear={false} onChange={(v) => v && set({ due: v })} />
                      <Select size="small" style={{ width: 80 }} value={a.severity} onChange={(v) => set({ severity: v })}
                        options={[{ value: "normal", label: "一般" }, { value: "important", label: "重要" }]} />
                      <Select size="small" allowClear placeholder="相關文件" style={{ width: 170 }} value={a.document_id ?? undefined}
                        onChange={(v) => set({ document_id: v ?? null })}
                        options={(draft.candidates.docs ?? []).map((x) => ({ value: x.id, label: x.number }))} />
                    </Space>
                  );
                })}
              </>
            )}
            {kind !== "minutes" && (
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                送給 AI 的記錄（{draft.sources.length} 筆）：{draft.sources.map((s) => `[${s.n}] ${s.number}`).join("、") || "無"}
              </Typography.Text>
            )}
          </Space>
        </Card>
      )}
      <ManualPromptModal payload={manual} onClose={() => setManual(null)} onResult={(r) => show((r as DrAiRun).review)} />
    </>
  );
}

/** 會議頁：已套用的審查重點與提問清單（會中勾「已提問」）。 */
export function DrPrepCard({ rid, prep, editor, onChange }: { rid: number; prep: DrAiPrep | null; editor: boolean; onChange: (p: DrAiPrep) => void }) {
  const { message } = App.useApp();
  if (!prep) return null;
  async function ask(i: number, asked: boolean) {
    try {
      onChange(await api<DrAiPrep>(`/api/design-reviews/${rid}/ai-prep/questions/${i}`, { method: "PUT", json: { asked } }));
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  const n = prep.questions.filter((q) => q.asked).length;
  return (
    <Card
      size="small"
      data-testid="dr-prep"
      title={<Space><RobotOutlined />審查重點與提問<Typography.Text type="secondary">已提問 {n}／{prep.questions.length}</Typography.Text></Space>}
      extra={<Typography.Text type="secondary" style={{ fontSize: 12 }}>{prep.by}・{dayjs(prep.at).format("YYYY-MM-DD HH:mm")} 套用</Typography.Text>}
    >
      {prep.text && <Typography.Paragraph style={{ whiteSpace: "pre-line" }}>{prep.text}</Typography.Paragraph>}
      {prep.focus.map((f, i) => (
        <div key={i} style={{ marginBottom: 4 }}>
          <Tag>{DR_AI_TOPIC[f.topic] ?? f.topic}</Tag> {f.text} <RefLinks refs={f.refs} />
        </div>
      ))}
      {prep.questions.length > 0 && (
        <List
          size="small"
          header={<Typography.Text strong>提問清單</Typography.Text>}
          dataSource={prep.questions}
          renderItem={(q, i) => (
            <List.Item>
              <Space align="start">
                <Checkbox checked={q.asked} disabled={!editor} onChange={(e) => ask(i, e.target.checked)} data-testid={`dr-prep-asked-${i}`} />
                <span style={q.asked ? { color: "#8c8c8c" } : undefined}>{q.text}</span>
                <RefLinks refs={q.refs} />
              </Space>
            </List.Item>
          )}
        />
      )}
    </Card>
  );
}

/** 閘門頁：已套用的 AI 過關檢查。 */
export function GateAiCard({ c }: { c: GateAiCheck | null }) {
  if (!c) return null;
  const lv = GATE_AI_LEVEL[c.level] ?? GATE_AI_LEVEL.not_ready;
  return (
    <Alert
      type={c.level === "ready" ? "success" : c.level === "conditional" ? "warning" : "error"}
      data-testid="gate-ai-check"
      message={
        <Space>
          <RobotOutlined />
          AI 過關檢查：<Tag color={lv.color}>{lv.label}</Tag>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>{c.by}・{dayjs(c.at).format("YYYY-MM-DD HH:mm")}（僅供參考，由核准人判斷）</Typography.Text>
        </Space>
      }
      description={
        <Space direction="vertical" size={2} style={{ width: "100%" }}>
          {c.text && <span style={{ whiteSpace: "pre-line" }}>{c.text}</span>}
          {c.gaps.map((g, i) => (
            <span key={i}>・{g.text} <RefLinks refs={g.refs} /></span>
          ))}
          {c.conditions.length > 0 && <span>建議附帶條件：{c.conditions.join("；")}</span>}
        </Space>
      }
    />
  );
}
