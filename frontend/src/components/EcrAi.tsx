"use client";

import { CheckOutlined, DeleteOutlined, DownloadOutlined, EditOutlined, PlusOutlined, RobotOutlined, UndoOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Checkbox, Input, List, Popconfirm, Progress, Select, Space, Tag, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import ManualPromptModal from "@/components/ai/ManualPromptModal";
import { aiEnabled, aiModeText, useAiStatus } from "@/lib/ai";
import {
  api,
  ECR_AREA,
  ECR_LEVEL,
  ECR_PHASE,
  type CamReviewSource,
  type EcrAiCurrent,
  type EcrAiReview,
  type EcrAiRun,
  type EcrAiSummary,
  type EcrChecklist,
  type EcrCheckItem,
  type EcrPhase,
  type EcrRef,
  type ManualPayload,
} from "@/lib/api";

export function Refs({ refs, sources }: { refs: number[]; sources: CamReviewSource[] }) {
  const by = Object.fromEntries(sources.map((s) => [s.n, s]));
  return (
    <Space size={2} wrap>
      {refs
        .filter((n) => by[n])
        .map((n) => (
          <Link key={n} href={by[n].link} title={`${by[n].type_label} ${by[n].number} ${by[n].title}`}>
            <Tag style={{ marginInlineEnd: 0 }}>[{n}] {by[n].number}</Tag>
          </Link>
        ))}
    </Space>
  );
}

export function RefLinks({ refs }: { refs: EcrRef[] }) {
  if (!refs.length) return null;
  return (
    <Space size={2} wrap>
      {refs.map((r) => (
        <Link key={`${r.type}-${r.id}`} href={r.link}>
          <Tag style={{ fontSize: 11, marginInlineEnd: 0 }}>{r.number}</Tag>
        </Link>
      ))}
    </Space>
  );
}

/** 已套用的 AI 影響摘要（ECR 頁、審核單共用）。 */
export function EcrSummaryCard({ s }: { s: EcrAiSummary | null }) {
  if (!s) return null;
  const lv = ECR_LEVEL[s.level] ?? ECR_LEVEL.medium;
  return (
    <Card
      size="small"
      data-testid="ecr-ai-summary"
      title={
        <Space>
          <RobotOutlined />
          AI 影響評估
          <Tag color={lv.color} data-testid="ecr-ai-level">影響程度：{lv.label}</Tag>
        </Space>
      }
      extra={<Typography.Text type="secondary" style={{ fontSize: 12 }}>{s.by}・{dayjs(s.at).format("YYYY-MM-DD HH:mm")} 套用</Typography.Text>}
    >
      <Space direction="vertical" style={{ width: "100%" }}>
        {s.text && <Typography.Paragraph style={{ whiteSpace: "pre-line", marginBottom: 0 }}>{s.text}</Typography.Paragraph>}
        {s.areas.map((a, i) => (
          <div key={i}>
            <Tag>{ECR_AREA[a.area] ?? a.area}</Tag> {a.text} <RefLinks refs={a.refs} />
          </div>
        ))}
        {s.history.length > 0 && (
          <>
            <Typography.Text strong>過去類似變更與問題</Typography.Text>
            {s.history.map((h, i) => (
              <div key={i}>
                <RefLinks refs={h.refs} /> {h.note}
              </div>
            ))}
          </>
        )}
      </Space>
    </Card>
  );
}

/** 變更檢查清單：ECR 頁可編輯；審核單、ECN 頁可以勾選完成（readOnly 只看）。 */
export function EcrChecklistCard({
  ecrId,
  list,
  editor,
  canEditItems,
  readOnly,
  title,
  onChange,
}: {
  ecrId: number;
  list: EcrChecklist;
  editor: boolean;
  canEditItems?: boolean;
  readOnly?: boolean;
  title?: React.ReactNode;
  onChange: (c: EcrChecklist) => void;
}) {
  const { message } = App.useApp();
  const [editing, setEditing] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [text, setText] = useState("");
  const [phase, setPhase] = useState<EcrPhase>("review");
  const [noteFor, setNoteFor] = useState<string | null>(null);
  const [note, setNote] = useState("");

  async function save(items: Partial<EcrCheckItem>[]) {
    try {
      onChange(await api<EcrChecklist>(`/api/changes/ecr/${ecrId}/checklist`, { method: "PUT", json: { items } }));
      setEditing(null);
      setAdding(false);
      setText("");
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  async function mark(id: string, done: boolean, n = "") {
    try {
      onChange(await api<EcrChecklist>(`/api/changes/ecr/${ecrId}/checklist/${id}/done`, { method: "POST", json: { done, note: n } }));
      setNoteFor(null);
      setNote("");
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  const submit = () => {
    if (!text.trim()) return;
    if (adding) save([...list.items, { text, phase }]);
    else save(list.items.map((x) => (x.id === editing ? { ...x, text, phase } : x)));
  };
  const editItems = editor && canEditItems && !readOnly;
  const pct = list.total ? Math.round((list.done / list.total) * 100) : 0;

  return (
    <Card
      size="small"
      data-testid="ecr-checklist"
      title={
        <Space>
          {title ?? "變更檢查清單"}
          <Typography.Text type="secondary" data-testid="ecr-checklist-count">
            {list.done}／{list.total} 完成
          </Typography.Text>
          {list.total > 0 && <Progress percent={pct} size="small" style={{ width: 120, margin: 0 }} />}
        </Space>
      }
      extra={
        <Space>
          {list.total > 0 && (
            <Button size="small" icon={<DownloadOutlined />} href={`/api/changes/ecr/${ecrId}/checklist.xlsx`}>
              Excel
            </Button>
          )}
          {editItems && (
            <Button size="small" icon={<PlusOutlined />} onClick={() => { setAdding(true); setEditing(null); setText(""); setPhase("review"); }}
              data-testid="ecr-check-add">
              新增
            </Button>
          )}
        </Space>
      }
    >
      {list.open_execute > 0 && readOnly === false && (
        <Alert type="warning" showIcon style={{ marginBottom: 8 }} message={`還有 ${list.open_execute} 條「ECN 執行」階段的項目沒完成`} />
      )}
      <List
        size="small"
        dataSource={list.items}
        locale={{ emptyText: "尚無檢查項目；可以按「AI 影響分析」或手動新增" }}
        renderItem={(x, i) => (
          <List.Item
            data-testid={`ecr-check-${i}`}
            actions={
              editItems
                ? [
                    <Button key="e" size="small" type="text" icon={<EditOutlined />} onClick={() => { setEditing(x.id); setAdding(false); setText(x.text); setPhase(x.phase); }} />,
                    <Popconfirm key="d" title="刪除這條檢查項目？" onConfirm={() => save(list.items.filter((y) => y.id !== x.id))}>
                      <Button size="small" type="text" danger icon={<DeleteOutlined />} />
                    </Popconfirm>,
                  ]
                : []
            }
          >
            {editing === x.id ? (
              <Space.Compact style={{ width: "100%" }}>
                <Select value={phase} style={{ width: 120 }} onChange={setPhase}
                  options={Object.entries(ECR_PHASE).map(([value, p]) => ({ value, label: p.label }))} />
                <Input value={text} maxLength={300} onChange={(e) => setText(e.target.value)} onPressEnter={submit} />
                <Button type="primary" onClick={submit}>儲存</Button>
                <Button onClick={() => setEditing(null)}>取消</Button>
              </Space.Compact>
            ) : (
              <Space direction="vertical" size={2} style={{ width: "100%" }}>
                <Space align="start">
                  {editor && !readOnly ? (
                    <Checkbox
                      checked={x.done}
                      data-testid={`ecr-check-done-${i}`}
                      onChange={(e) => {
                        if (e.target.checked) {
                          setNoteFor(x.id);
                          setNote("");
                        } else mark(x.id, false);
                      }}
                    />
                  ) : x.done ? (
                    <CheckOutlined style={{ color: "#52c41a" }} />
                  ) : (
                    <span style={{ display: "inline-block", width: 14 }} />
                  )}
                  <span style={x.done ? { textDecoration: "line-through", color: "#8c8c8c" } : undefined}>{x.text}</span>
                  <Tag color={ECR_PHASE[x.phase]?.color}>{ECR_PHASE[x.phase]?.label}</Tag>
                  <Tag color={x.source === "ai" ? "purple" : undefined}>{x.source === "ai" ? "AI" : "手動"}</Tag>
                </Space>
                <RefLinks refs={x.refs} />
                {x.done && (
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    {x.done_by}・{x.done_at ? dayjs(x.done_at).format("YYYY-MM-DD HH:mm") : ""} 完成{x.note ? `：${x.note}` : ""}
                  </Typography.Text>
                )}
                {noteFor === x.id && (
                  <Space.Compact style={{ width: "100%" }}>
                    <Input autoFocus size="small" placeholder="完成說明（選填），例如：已附計算書 CR-0012" value={note} maxLength={300}
                      onChange={(e) => setNote(e.target.value)} onPressEnter={() => mark(x.id, true, note)} data-testid="ecr-check-note" />
                    <Button size="small" type="primary" onClick={() => mark(x.id, true, note)} data-testid="ecr-check-confirm">完成</Button>
                    <Button size="small" icon={<UndoOutlined />} onClick={() => setNoteFor(null)}>取消</Button>
                  </Space.Compact>
                )}
              </Space>
            )}
          </List.Item>
        )}
      />
      {adding && (
        <Space.Compact style={{ width: "100%", marginTop: 8 }}>
          <Select value={phase} style={{ width: 120 }} onChange={setPhase}
            options={Object.entries(ECR_PHASE).map(([value, p]) => ({ value, label: p.label }))} />
          <Input autoFocus value={text} maxLength={300} placeholder="例如：重新計算凸輪接觸應力並附計算書" onChange={(e) => setText(e.target.value)}
            onPressEnter={submit} data-testid="ecr-check-input" />
          <Button type="primary" onClick={submit} data-testid="ecr-check-save">儲存</Button>
          <Button onClick={() => setAdding(false)}>取消</Button>
        </Space.Compact>
      )}
    </Card>
  );
}

/** ECR 頁：AI 影響分析按鈕與草稿面板。 */
export function EcrAiPanel({
  ecrId,
  editor,
  canAddDocs,
  hasDocs,
  onApplied,
}: {
  ecrId: number;
  editor: boolean;
  canAddDocs: boolean;
  hasDocs: boolean;
  onApplied: (c: EcrAiCurrent) => void;
}) {
  const { message } = App.useApp();
  const status = useAiStatus();
  const on = aiEnabled(status, "ecr");
  const [draft, setDraft] = useState<EcrAiReview | null>(null);
  const [busy, setBusy] = useState(false);
  const [manual, setManual] = useState<ManualPayload | null>(null);
  const [summary, setSummary] = useState("");
  const [takeSummary, setTakeSummary] = useState(true);
  const [areas, setAreas] = useState<boolean[]>([]);
  const [history, setHistory] = useState<boolean[]>([]);
  const [checks, setChecks] = useState<{ on: boolean; text: string }[]>([]);
  const [docs, setDocs] = useState<boolean[]>([]);

  const show = useCallback((r: EcrAiReview | null) => {
    setDraft(r);
    if (!r) return;
    setSummary(r.data.summary);
    setTakeSummary(!!r.data.summary);
    setAreas(r.data.areas.map(() => true));
    setHistory(r.data.history.map(() => true));
    setChecks(r.data.checks.map((x) => ({ on: true, text: x.text })));
    setDocs(r.data.add_docs.map(() => false));
  }, []);
  useEffect(() => {
    api<EcrAiCurrent>(`/api/changes/ecr/${ecrId}/ai-review`).then((r) => show(r.draft)).catch(() => {});
  }, [ecrId, show]);

  async function runAi() {
    setBusy(true);
    try {
      const r = await api<EcrAiRun>(`/api/changes/ecr/${ecrId}/ai-review`, { method: "POST" });
      if (r.manual) setManual(r.manual);
      else show(r.review);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const idx = (xs: boolean[]) => xs.map((v, i) => (v ? i : -1)).filter((i) => i >= 0);
  async function apply() {
    if (!draft) return;
    setBusy(true);
    try {
      const r = await api<EcrAiCurrent & { review: EcrAiReview }>(`/api/changes/ecr/reviews/${draft.id}/apply`, {
        method: "POST",
        json: {
          summary: takeSummary ? summary || true : false,
          areas: idx(areas),
          history: idx(history),
          checks: checks.map((x, i) => ({ i, text: x.text, on: x.on })).filter((x) => x.on).map(({ i, text }) => ({ i, text })),
          add_docs: canAddDocs ? idx(docs) : [],
        },
      });
      const added = (r.review.applied?.add_docs as string[] | undefined) ?? [];
      message.success(added.length ? `已套用，並加入 ${added.length} 份文件` : "已套用到 ECR");
      setDraft(null);
      onApplied(r);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function dismiss() {
    if (!draft) return;
    try {
      await api(`/api/changes/ecr/reviews/${draft.id}/dismiss`, { method: "POST" });
      setDraft(null);
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  if (!editor || !status || (!on && !draft)) return null;
  const d = draft?.data;
  const byD = Object.fromEntries((draft?.candidates ?? []).map((c) => [c.d, c]));
  return (
    <>
      {!draft && (
        <Card size="small" data-testid="ecr-ai">
          <Space wrap>
            <Button icon={<RobotOutlined />} loading={busy} disabled={!hasDocs} onClick={runAi} data-testid="ecr-ai-run">
              AI 影響分析
            </Button>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {hasDocs
                ? `AI 讀 ECR 內容、變更影響與受影響零件過去的 ECR／ECN、8D、現場回報、試作問題、設計經驗，草擬影響摘要、檢查清單與建議補加文件；勾選確認後才寫入（${aiModeText(status, "ecr")}）`
                : "請先加入受影響的文件"}
            </Typography.Text>
          </Space>
        </Card>
      )}
      {draft && d && (
        <Card
          size="small"
          title={
            <Space>
              <RobotOutlined />
              AI 影響分析（草稿）
              <Tag color={ECR_LEVEL[d.level]?.color}>影響程度：{ECR_LEVEL[d.level]?.label}</Tag>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {draft.provider === "manual" ? "手動貼回" : draft.model}・{draft.created_by}
              </Typography.Text>
            </Space>
          }
          style={{ borderColor: "#d3adf7" }}
          data-testid="ecr-ai-draft"
          extra={
            <Space>
              {on && <Button size="small" onClick={runAi} loading={busy}>重新分析</Button>}
              <Button size="small" onClick={dismiss} data-testid="ecr-ai-dismiss">不採用</Button>
              <Button size="small" type="primary" onClick={apply} loading={busy} data-testid="ecr-ai-apply">套用勾選項目</Button>
            </Space>
          }
        >
          <Space direction="vertical" style={{ width: "100%" }}>
            <Alert type="info" showIcon message="AI 只依下方列出的記錄與系統影響分析整理，出處 [編號] 可點開原記錄；請確認內容正確再套用。" />
            <div>
              <Checkbox checked={takeSummary} onChange={(e) => setTakeSummary(e.target.checked)} data-testid="ecr-ai-take-summary">
                <Typography.Text strong>影響評估摘要</Typography.Text>（套用後取代原本的摘要）
              </Checkbox>
              <Input.TextArea value={summary} onChange={(e) => setSummary(e.target.value)} autoSize={{ minRows: 2, maxRows: 8 }}
                style={{ marginTop: 4 }} data-testid="ecr-ai-summary-text" />
            </div>
            {d.areas.length > 0 && <Typography.Text strong>各面向影響</Typography.Text>}
            {d.areas.map((a, i) => (
              <Space key={i} align="start">
                <Checkbox checked={areas[i]} onChange={(e) => setAreas((xs) => xs.map((v, j) => (j === i ? e.target.checked : v)))}
                  data-testid={`ecr-ai-area-${i}`} />
                <Tag>{ECR_AREA[a.area]}</Tag>
                <span>{a.text}</span>
                <Refs refs={a.refs} sources={draft.sources} />
              </Space>
            ))}
            <Typography.Text strong>變更檢查清單（勾選的會加入 ECR，可以先修改文字）</Typography.Text>
            {checks.length === 0 && <Typography.Text type="secondary">AI 沒有提出檢查項目</Typography.Text>}
            {checks.map((x, i) => (
              <Space key={i} align="start" style={{ width: "100%" }}>
                <Checkbox checked={x.on} onChange={(e) => setChecks((cs) => cs.map((y, j) => (j === i ? { ...y, on: e.target.checked } : y)))}
                  data-testid={`ecr-ai-check-${i}`} />
                <Tag color={ECR_PHASE[d.checks[i]?.phase]?.color}>{ECR_PHASE[d.checks[i]?.phase]?.label}</Tag>
                <Input size="small" value={x.text} maxLength={300} style={{ width: 480 }}
                  onChange={(e) => setChecks((cs) => cs.map((y, j) => (j === i ? { ...y, text: e.target.value } : y)))} />
                <Refs refs={d.checks[i]?.refs ?? []} sources={draft.sources} />
              </Space>
            ))}
            <Typography.Text strong>過去類似變更與問題</Typography.Text>
            {d.history.length === 0 && <Typography.Text type="secondary">沒有找到相關的過去記錄</Typography.Text>}
            {d.history.map((h, i) => (
              <Space key={i} align="start">
                <Checkbox checked={history[i]} onChange={(e) => setHistory((xs) => xs.map((v, j) => (j === i ? e.target.checked : v)))}
                  data-testid={`ecr-ai-history-${i}`} />
                <Refs refs={[h.ref]} sources={draft.sources} />
                <span>{h.note}</span>
              </Space>
            ))}
            <Typography.Text strong>建議補加的受影響文件</Typography.Text>
            {d.add_docs.length === 0 && <Typography.Text type="secondary">沒有建議補加的文件</Typography.Text>}
            {d.add_docs.length > 0 && !canAddDocs && (
              <Alert type="warning" showIcon message="ECR 已送審或核准（或您不是提出人），不能直接加入文件；需要時請退回後再補加。" />
            )}
            {d.add_docs.map((a, i) => {
              const c = byD[a.doc];
              return (
                <Space key={i} align="start">
                  <Checkbox checked={docs[i]} disabled={!canAddDocs}
                    onChange={(e) => setDocs((xs) => xs.map((v, j) => (j === i ? e.target.checked : v)))} data-testid={`ecr-ai-doc-${i}`} />
                  {c ? <Link href={`/documents/${c.id}`}>{`${c.number} ${c.title}`}</Link> : a.doc}
                  <Typography.Text type="secondary">{a.reason || c?.reason}</Typography.Text>
                </Space>
              );
            })}
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              送給 AI 的記錄（{draft.sources.length} 筆）：
              {draft.sources.map((s) => `[${s.n}] ${s.number}`).join("、") || "無"}；候選文件 {draft.candidates.length} 份
            </Typography.Text>
          </Space>
        </Card>
      )}
      <ManualPromptModal payload={manual} onClose={() => setManual(null)} onResult={(r) => show((r as EcrAiRun).review)} />
    </>
  );
}
