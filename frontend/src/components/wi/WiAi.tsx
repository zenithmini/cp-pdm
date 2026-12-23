"use client";

import { RobotOutlined } from "@ant-design/icons";
import { Alert, App, Button, Checkbox, Empty, Modal, Space, Table, Tag, Typography } from "antd";
import { useState } from "react";
import ManualPromptModal from "@/components/ai/ManualPromptModal";
import { api, WI_CHECK_KINDS, type ManualPayload, type WiAiDraft, type WiAiStep, type WiStep } from "@/lib/api";

type Field = "body" | "caution" | "tools" | "checks";
const FIELDS: { key: Field; label: string }[] = [
  { key: "body", label: "說明" },
  { key: "caution", label: "注意事項" },
  { key: "tools", label: "工具與治具" },
  { key: "checks", label: "檢查項" },
];

function has(a: WiAiStep, f: Field) {
  return f === "checks" ? a.checks.length > 0 : !!a[f];
}

/** AI 草擬步驟說明：產生（或手動貼回）→ 逐步逐欄勾選 → 寫入草稿 */
export default function WiAi({ wiId, steps, dirty, onApplied }: { wiId: number; steps: WiStep[]; dirty: boolean; onApplied: () => void }) {
  const { message } = App.useApp();
  const [busy, setBusy] = useState(false);
  const [manual, setManual] = useState<ManualPayload | null>(null);
  const [draft, setDraft] = useState<WiAiDraft | null>(null);
  const [pick, setPick] = useState<Record<number, Field[]>>({});
  const [notes, setNotes] = useState<number[]>([]);

  const show = (d: WiAiDraft | null) => {
    setDraft(d);
    if (!d) return;
    // 預設勾選：原本空白的欄位與檢查項；已有內容的不勾，避免覆蓋
    const p: Record<number, Field[]> = {};
    for (const a of d.data.steps) {
      const cur = steps.find((s) => s.seq === a.seq);
      p[a.seq] = FIELDS.map((f) => f.key).filter((f) => has(a, f) && (f === "checks" || !cur?.[f]));
    }
    setPick(p);
    setNotes(d.data.notes.map((_, i) => i));
  };

  async function run() {
    if (dirty) {
      message.warning("請先儲存草稿，再用 AI 草擬");
      return;
    }
    setBusy(true);
    try {
      const cur = await api<{ draft: WiAiDraft | null }>(`/api/assembly/instructions/${wiId}/ai`);
      if (cur.draft) {
        show(cur.draft);
        return;
      }
      const r = await api<{ draft: WiAiDraft | null; manual: ManualPayload | null }>(`/api/assembly/instructions/${wiId}/ai`, { method: "POST" });
      if (r.manual) setManual(r.manual);
      else show(r.draft);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function regenerate() {
    if (!draft) return;
    await api(`/api/assembly/ai-drafts/${draft.id}/dismiss`, { method: "POST" });
    setDraft(null);
    run();
  }
  async function apply() {
    if (!draft) return;
    setBusy(true);
    try {
      await api(`/api/assembly/ai-drafts/${draft.id}/apply`, { method: "POST", json: { take: { steps: pick, notes } } });
      message.success("已套用到草稿");
      setDraft(null);
      onApplied();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const toggle = (seq: number, f: Field, on: boolean) =>
    setPick((p) => ({ ...p, [seq]: on ? [...(p[seq] ?? []), f] : (p[seq] ?? []).filter((x) => x !== f) }));
  const ref = (refs: number[]) =>
    refs.map((n) => {
      const s = draft?.sources.find((x) => x.n === n);
      return s ? (
        <Tag key={n} style={{ fontSize: 11 }} title={`${s.type_label} ${s.number} ${s.title}`}>
          [{n}] {s.type_label} {s.number}
        </Tag>
      ) : null;
    });

  return (
    <>
      <Button icon={<RobotOutlined />} loading={busy} onClick={run} data-testid="wi-ai">
        AI 草擬說明
      </Button>
      <ManualPromptModal payload={manual} onClose={() => setManual(null)} onResult={(r) => show((r as { draft: WiAiDraft }).draft)} />
      <Modal
        open={!!draft}
        onCancel={() => setDraft(null)}
        width={1000}
        title="AI 草擬的步驟說明"
        footer={
          <Space>
            <Button onClick={regenerate}>重新草擬</Button>
            <Button onClick={() => setDraft(null)}>稍後再看</Button>
            <Button type="primary" loading={busy} onClick={apply} id="wi-ai-apply">
              套用勾選的內容
            </Button>
          </Space>
        }
      >
        {draft && (
          <Space direction="vertical" style={{ width: "100%" }} data-testid="wi-ai-draft">
            <Alert
              type="info"
              showIcon
              message="勾選的說明、注意事項、工具會取代原內容，檢查項接在原有檢查項後面；扭力檢查項請用螺絲欄位產生。請確認內容符合實際作業再發行。"
            />
            {!draft.data.steps.length && <Empty description="AI 沒有回覆可用的步驟內容" />}
            <Table<WiAiStep>
              rowKey="seq"
              size="small"
              pagination={false}
              dataSource={draft.data.steps}
              columns={[
                { title: "步驟", width: 150, render: (_, a) => `${a.seq}. ${steps.find((s) => s.seq === a.seq)?.title ?? ""}` },
                {
                  title: "AI 草擬",
                  render: (_, a) => (
                    <Space direction="vertical" size={4} style={{ width: "100%" }}>
                      {FIELDS.filter((f) => has(a, f.key)).map((f) => (
                        <Checkbox
                          key={f.key}
                          checked={(pick[a.seq] ?? []).includes(f.key)}
                          onChange={(e) => toggle(a.seq, f.key, e.target.checked)}
                          data-testid={`wi-ai-${f.key}`}
                        >
                          <b>{f.label}：</b>
                          {f.key === "checks" ? a.checks.map((c) => `${c.label}（${WI_CHECK_KINDS[c.kind]}${c.spec ? " " + c.spec : ""}）`).join("、") : a[f.key]}
                        </Checkbox>
                      ))}
                      <div>{ref(a.refs)}</div>
                    </Space>
                  ),
                },
              ]}
            />
            {draft.data.notes.length > 0 && (
              <>
                <Typography.Text strong>共通注意事項（加到指導書備註）</Typography.Text>
                {draft.data.notes.map((n, i) => (
                  <Checkbox key={i} checked={notes.includes(i)} onChange={(e) => setNotes(e.target.checked ? [...notes, i] : notes.filter((x) => x !== i))}>
                    {n.text} {ref(n.refs)}
                  </Checkbox>
                ))}
              </>
            )}
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {draft.provider === "manual" ? "手動貼回" : `${draft.provider} ${draft.model}`}・{draft.created_by}
            </Typography.Text>
          </Space>
        )}
      </Modal>
    </>
  );
}
