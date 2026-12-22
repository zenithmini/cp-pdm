"use client";

import { ArrowDownOutlined, ArrowUpOutlined, DeleteOutlined, PlusOutlined, RobotOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Checkbox, Divider, Drawer, Input, InputNumber, Radio, Select, Space, Switch, Tag, Typography } from "antd";
import { useCallback, useEffect, useRef, useState } from "react";
import ManualPromptModal from "@/components/ai/ManualPromptModal";
import { Refs } from "@/components/EcrAi";
import { aiEnabled, aiModeText, useAiStatus } from "@/lib/ai";
import {
  api,
  TRAINING_TYPES,
  type ManualPayload,
  type TrainingItemType,
  type TrainingPath,
  type TrainingPathItem,
  type TrainingQuestion,
  type TrainingQuizDraft,
  type TrainingStage,
} from "@/lib/api";

type Opt = { value: number; label: string };

async function searchRefs(type: TrainingItemType, q: string): Promise<Opt[]> {
  const k = encodeURIComponent(q);
  if (type === "help") {
    const r = await api<{ items: { id: number; title: string }[] }>(`/api/help?scope=all&q=${k}`);
    return r.items.slice(0, 30).map((a) => ({ value: a.id, label: a.title }));
  }
  if (type === "lesson") {
    const r = await api<{ items: { id: number; number: string; title: string }[] }>(`/api/lessons?page_size=30&q=${k}`);
    return r.items.map((a) => ({ value: a.id, label: `${a.number} ${a.title}` }));
  }
  if (type === "cam") {
    const r = await api<{ id: number; number: string; title: string }[]>(`/api/cam-cases?q=${k}`);
    return r.slice(0, 30).map((a) => ({ value: a.id, label: `${a.number} ${a.title}` }));
  }
  const r = await api<{ items: { id: number; full_number: string; title: string }[] }>(`/api/documents?limit=30&q=${k}`);
  return r.items.map((a) => ({ value: a.id, label: `${a.full_number} ${a.title}` }));
}

function RefPicker({ item, onChange, testid }: { item: TrainingPathItem; onChange: (id: number, label: string) => void; testid: string }) {
  const [opts, setOpts] = useState<Opt[]>(item.ref_id ? [{ value: item.ref_id, label: item.title }] : []);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const search = (q: string) => {
    clearTimeout(timer.current);
    timer.current = setTimeout(() => searchRefs(item.type, q).then(setOpts).catch(() => undefined), 250);
  };
  return (
    <Select
      showSearch
      filterOption={false}
      style={{ width: 380 }}
      placeholder={`搜尋${TRAINING_TYPES[item.type]}`}
      value={item.ref_id ?? undefined}
      options={opts}
      onSearch={search}
      onFocus={() => !opts.length && search("")}
      onChange={(v, o) => onChange(v, (o as Opt).label)}
      data-testid={testid}
    />
  );
}

const blankQ = (): TrainingQuestion => ({ q: "", options: ["", "", "", ""], answer: 0, explain: "" });

/** 主管 AI 草擬某階段題目：勾選（可改題目）後加到題庫。 */
function AiQuiz({ pathId, stageKey, onApplied }: { pathId: number; stageKey: string; onApplied: () => void }) {
  const { message } = App.useApp();
  const status = useAiStatus();
  const [draft, setDraft] = useState<TrainingQuizDraft | null>(null);
  const [pick, setPick] = useState<{ on: boolean; q: string }[]>([]);
  const [busy, setBusy] = useState(false);
  const [manual, setManual] = useState<ManualPayload | null>(null);
  const base = `/api/training/paths/${pathId}/ai-quiz/${stageKey}`;
  const show = useCallback((d: TrainingQuizDraft | null) => {
    setDraft(d);
    setPick((d?.data.questions ?? []).map((q) => ({ on: true, q: q.q })));
  }, []);
  useEffect(() => {
    api<{ draft: TrainingQuizDraft | null }>(base).then((r) => show(r.draft)).catch(() => undefined);
  }, [base, show]);
  if (!aiEnabled(status, "training") && !draft) return null;
  async function run() {
    setBusy(true);
    try {
      const r = await api<{ draft: TrainingQuizDraft | null; manual: ManualPayload | null }>(base, { method: "POST" });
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
      const qs = pick.map((p, i) => ({ i, q: p.q, on: p.on })).filter((x) => x.on).map(({ i, q }) => ({ i, q }));
      const r = await api<{ added: number }>(`/api/training/ai-quiz/${draft.id}/apply`, { method: "POST", json: { questions: qs } });
      message.success(`已加入 ${r.added} 題`);
      setDraft(null);
      onApplied();
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  async function dismiss() {
    if (!draft) return;
    await api(`/api/training/ai-quiz/${draft.id}/dismiss`, { method: "POST" }).catch(() => undefined);
    setDraft(null);
  }
  return (
    <div style={{ marginTop: 8 }}>
      {!draft ? (
        <Space>
          <Button size="small" icon={<RobotOutlined />} loading={busy} onClick={run} data-testid={`tr-ai-run-${stageKey}`}>AI 草擬題目</Button>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>依這個階段已儲存的項目內容草擬四選一題目，勾選後才加入（{aiModeText(status, "training")}）</Typography.Text>
        </Space>
      ) : (
        <Card size="small" style={{ borderColor: "#d3adf7" }} data-testid={`tr-ai-draft-${stageKey}`}
          title={<Space><RobotOutlined />AI 草擬題目（草稿）</Space>}
          extra={
            <Space>
              <Button size="small" onClick={dismiss}>不採用</Button>
              <Button size="small" type="primary" onClick={apply} data-testid={`tr-ai-apply-${stageKey}`}>加入勾選題目</Button>
            </Space>
          }>
          {draft.data.questions.length === 0 && <Typography.Text type="secondary">AI 沒有產生可用的題目</Typography.Text>}
          {draft.data.questions.map((q, i) => (
            <div key={i} style={{ marginBottom: 8 }}>
              <Space align="start">
                <Checkbox checked={pick[i]?.on} onChange={(e) => setPick((p) => p.map((x, j) => (j === i ? { ...x, on: e.target.checked } : x)))}
                  data-testid={`tr-ai-q-${i}`} />
                <Input size="small" style={{ width: 520 }} value={pick[i]?.q}
                  onChange={(e) => setPick((p) => p.map((x, j) => (j === i ? { ...x, q: e.target.value } : x)))} />
                <Refs refs={q.refs} sources={draft.sources} />
              </Space>
              <div style={{ marginLeft: 24, fontSize: 12 }}>
                {q.options.map((o, k) => (
                  <span key={k} style={{ marginRight: 12, color: k === q.answer ? "#389e0d" : undefined, fontWeight: k === q.answer ? 600 : undefined }}>
                    {"ABCD"[k]}. {o}
                  </span>
                ))}
                {q.explain && <Typography.Text type="secondary">（{q.explain}）</Typography.Text>}
              </div>
            </div>
          ))}
        </Card>
      )}
      <ManualPromptModal payload={manual} onClose={() => setManual(null)} onResult={(r) => show((r as { draft: TrainingQuizDraft }).draft)} />
    </div>
  );
}

/** 學習路徑編輯（新增或修改）：階段、項目（上下移動排序）、小測驗與 AI 草擬題目。 */
export default function PathEditor({ path, onClose, onSaved }: { path: TrainingPath | "new" | null; onClose: () => void; onSaved: () => void }) {
  const { message } = App.useApp();
  const [d, setD] = useState<TrainingPath | null>(null);
  const [busy, setBusy] = useState(false);

  const reload = useCallback(
    (id: number) => api<TrainingPath>(`/api/training/paths/${id}`).then(setD).catch((e) => message.error((e as Error).message)),
    [message],
  );
  useEffect(() => {
    if (path === "new")
      setD({ id: 0, name: "", description: "", audience: "", is_active: true, stage_count: 0, item_count: 0, question_count: 0,
        active_enrollments: 0, created_by: "", updated_at: null,
        stages: [{ name: "第一階段", items: [], quiz: { pass_score: 80, questions: [] } }] });
    else if (path) reload(path.id);
    else setD(null);
  }, [path, reload]);

  if (!d) return <Drawer open={!!path} onClose={onClose} width={1000} title="學習路徑" loading />;
  const stages = d.stages ?? [];
  const setStages = (f: (s: TrainingStage[]) => TrainingStage[]) => setD({ ...d, stages: f(stages) });
  const setStage = (i: number, p: Partial<TrainingStage>) => setStages((s) => s.map((x, j) => (j === i ? { ...x, ...p } : x)));
  const move = <T,>(arr: T[], i: number, k: number) => {
    const a = [...arr];
    if (k < 0 || k >= a.length) return a;
    [a[i], a[k]] = [a[k], a[i]];
    return a;
  };

  async function save() {
    setBusy(true);
    try {
      const body = { name: d!.name, description: d!.description, audience: d!.audience, is_active: d!.is_active, stages };
      const r = d!.id
        ? await api<TrainingPath>(`/api/training/paths/${d!.id}`, { method: "PUT", json: body })
        : await api<TrainingPath>("/api/training/paths", { method: "POST", json: body });
      message.success("已儲存");
      setD(r);
      onSaved();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Drawer
      open={!!path}
      onClose={onClose}
      width={1040}
      title={d.id ? `學習路徑：${d.name}` : "新增學習路徑"}
      extra={<Button type="primary" loading={busy} onClick={save} data-testid="tr-path-save">儲存</Button>}
      destroyOnClose
    >
      <Space direction="vertical" style={{ width: "100%" }}>
        {d.active_enrollments > 0 && (
          <Alert type="info" showIcon message={`有 ${d.active_enrollments} 位學員進行中；修改只影響之後指派的學員。`} />
        )}
        <Space wrap>
          <Input placeholder="路徑名稱" style={{ width: 280 }} value={d.name} onChange={(e) => setD({ ...d, name: e.target.value })} data-testid="tr-path-name" />
          <Input placeholder="對象，例如：新進機構工程師" style={{ width: 260 }} value={d.audience} onChange={(e) => setD({ ...d, audience: e.target.value })} />
          <Space>啟用<Switch checked={d.is_active} onChange={(v) => setD({ ...d, is_active: v })} /></Space>
        </Space>
        <Input.TextArea placeholder="說明" autoSize={{ minRows: 1, maxRows: 4 }} value={d.description} onChange={(e) => setD({ ...d, description: e.target.value })} />

        {stages.map((s, i) => (
          <Card
            key={i}
            size="small"
            data-testid={`tr-edit-stage-${i}`}
            title={
              <Space>
                <span>{i + 1}.</span>
                <Input size="small" style={{ width: 260 }} value={s.name} onChange={(e) => setStage(i, { name: e.target.value })} data-testid={`tr-stage-name-${i}`} />
              </Space>
            }
            extra={
              <Space>
                <Button size="small" icon={<ArrowUpOutlined />} disabled={i === 0} onClick={() => setStages((x) => move(x, i, i - 1))} />
                <Button size="small" icon={<ArrowDownOutlined />} disabled={i === stages.length - 1} onClick={() => setStages((x) => move(x, i, i + 1))} />
                <Button size="small" danger icon={<DeleteOutlined />} disabled={stages.length === 1} onClick={() => setStages((x) => x.filter((_, j) => j !== i))} />
              </Space>
            }
          >
            {s.items.map((it, k) => {
              const setItem = (p: Partial<TrainingPathItem>) => setStage(i, { items: s.items.map((x, j) => (j === k ? { ...x, ...p } : x)) });
              return (
                <Space key={k} wrap style={{ display: "flex", marginBottom: 6 }} data-testid={`tr-edit-item-${i}-${k}`}>
                  <Select size="middle" style={{ width: 120 }} value={it.type}
                    options={Object.entries(TRAINING_TYPES).map(([v, l]) => ({ value: v, label: l }))}
                    onChange={(v) => setItem({ type: v, ref_id: null, title: "" })} data-testid={`tr-item-type-${i}-${k}`} />
                  {it.type === "task" ? (
                    <Input style={{ width: 380 }} placeholder="實作任務內容" value={it.title} onChange={(e) => setItem({ title: e.target.value })}
                      data-testid={`tr-item-title-${i}-${k}`} />
                  ) : (
                    <RefPicker key={it.type} item={it} onChange={(id, label) => setItem({ ref_id: id, title: label })} testid={`tr-item-ref-${i}-${k}`} />
                  )}
                  <Input style={{ width: 200 }} placeholder="提示（選填）" value={it.note} onChange={(e) => setItem({ note: e.target.value })} />
                  <Checkbox checked={it.required} onChange={(e) => setItem({ required: e.target.checked })}>必修</Checkbox>
                  <Button size="small" type="text" icon={<ArrowUpOutlined />} disabled={k === 0} onClick={() => setStage(i, { items: move(s.items, k, k - 1) })} />
                  <Button size="small" type="text" icon={<ArrowDownOutlined />} disabled={k === s.items.length - 1}
                    onClick={() => setStage(i, { items: move(s.items, k, k + 1) })} />
                  <Button size="small" type="text" danger icon={<DeleteOutlined />} onClick={() => setStage(i, { items: s.items.filter((_, j) => j !== k) })} />
                </Space>
              );
            })}
            <Button size="small" type="dashed" icon={<PlusOutlined />} data-testid={`tr-add-item-${i}`}
              onClick={() => setStage(i, { items: [...s.items, { type: "help", ref_id: null, title: "", note: "", required: true }] })}>
              加項目
            </Button>

            <Divider style={{ margin: "12px 0" }} />
            <Space>
              <Typography.Text strong>小測驗（{s.quiz.questions.length} 題）</Typography.Text>
              及格分數
              <InputNumber size="small" min={50} max={100} value={s.quiz.pass_score}
                onChange={(v) => setStage(i, { quiz: { ...s.quiz, pass_score: v ?? 80 } })} />
            </Space>
            {s.quiz.questions.map((q, k) => {
              const setQ = (p: Partial<TrainingQuestion>) =>
                setStage(i, { quiz: { ...s.quiz, questions: s.quiz.questions.map((x, j) => (j === k ? { ...x, ...p } : x)) } });
              return (
                <Card key={k} size="small" style={{ marginTop: 8 }} data-testid={`tr-q-${i}-${k}`}>
                  <Space align="start" style={{ display: "flex" }}>
                    <Tag>{k + 1}</Tag>
                    <Input value={q.q} placeholder="題目" style={{ width: 640 }} onChange={(e) => setQ({ q: e.target.value })} data-testid={`tr-q-text-${i}-${k}`} />
                    <Button size="small" type="text" danger icon={<DeleteOutlined />}
                      onClick={() => setStage(i, { quiz: { ...s.quiz, questions: s.quiz.questions.filter((_, j) => j !== k) } })} />
                  </Space>
                  <Radio.Group value={q.answer} onChange={(e) => setQ({ answer: e.target.value })} style={{ marginTop: 6, display: "block" }}>
                    {q.options.map((o, m) => (
                      <Radio key={m} value={m} style={{ marginBottom: 4 }}>
                        <Input size="small" style={{ width: 300 }} value={o} placeholder={`選項 ${"ABCD"[m]}`}
                          onChange={(e) => setQ({ options: q.options.map((x, n) => (n === m ? e.target.value : x)) })} data-testid={`tr-q-opt-${i}-${k}-${m}`} />
                      </Radio>
                    ))}
                  </Radio.Group>
                  <Input size="small" placeholder="解說（答錯時顯示）" value={q.explain} onChange={(e) => setQ({ explain: e.target.value })} />
                </Card>
              );
            })}
            <Button size="small" type="dashed" style={{ marginTop: 8 }} icon={<PlusOutlined />} data-testid={`tr-add-q-${i}`}
              onClick={() => setStage(i, { quiz: { ...s.quiz, questions: [...s.quiz.questions, blankQ()] } })}>
              加題目（選正確答案的圓點）
            </Button>
            {d.id > 0 && s.key && <AiQuiz pathId={d.id} stageKey={s.key} onApplied={() => reload(d.id)} />}
          </Card>
        ))}
        <Button type="dashed" icon={<PlusOutlined />} data-testid="tr-add-stage"
          onClick={() => setStages((x) => [...x, { name: `第 ${x.length + 1} 階段`, items: [], quiz: { pass_score: 80, questions: [] } }])}>
          加階段
        </Button>
      </Space>
    </Drawer>
  );
}
