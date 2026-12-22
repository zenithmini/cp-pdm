"use client";

import { DeleteOutlined, DownloadOutlined, EditOutlined, PlusOutlined, RobotOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Checkbox, Empty, Input, List, Modal, Popconfirm, Space, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import ManualPromptModal from "@/components/ai/ManualPromptModal";
import { VERDICT_COLOR } from "@/components/CamShared";
import { aiEnabled, aiModeText, useAiStatus } from "@/lib/ai";
import {
  api,
  type CamCaseDetail,
  type CamCheck,
  type CamChecklist,
  type CamReview,
  type CamReviewRun,
  type CamReviewSource,
  type ManualPayload,
} from "@/lib/api";

const VERDICT_LABEL: Record<string, string> = { good: "良好", issue: "有問題", unknown: "未評估" };

function Refs({ refs, sources }: { refs: number[]; sources: CamReviewSource[] }) {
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

/** 案例頁：設計檢查重點（AI 套用或手動維護）。 */
export function CamChecksCard({ c, editor, onSaved }: { c: CamCaseDetail; editor: boolean; onSaved: () => void }) {
  const { message } = App.useApp();
  const [editing, setEditing] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [adding, setAdding] = useState(false);

  async function save(checks: Partial<CamCheck>[]) {
    try {
      await api(`/api/cam-cases/${c.id}`, { method: "PUT", json: { checks } });
      setEditing(null);
      setAdding(false);
      setText("");
      onSaved();
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  const submit = () => {
    if (!text.trim()) return;
    if (adding) save([...c.checks, { text }]);
    else save(c.checks.map((x) => (x.id === editing ? { ...x, text } : x)));
  };

  return (
    <Card
      size="small"
      title={`設計檢查重點（${c.checks.length}）`}
      data-testid="cam-checks"
      extra={
        editor && (
          <Button size="small" icon={<PlusOutlined />} onClick={() => { setAdding(true); setEditing(null); setText(""); }} data-testid="cam-check-add">
            新增
          </Button>
        )
      }
    >
      <List
        size="small"
        dataSource={c.checks}
        locale={{ emptyText: "尚未整理；可以按「AI 彙整經驗」或手動新增" }}
        renderItem={(x, i) => (
          <List.Item
            actions={
              editor
                ? [
                    <Button key="e" size="small" type="text" icon={<EditOutlined />} onClick={() => { setEditing(x.id); setAdding(false); setText(x.text); }} />,
                    <Popconfirm key="d" title="刪除這條檢查重點？" onConfirm={() => save(c.checks.filter((y) => y.id !== x.id))}>
                      <Button size="small" type="text" danger icon={<DeleteOutlined />} />
                    </Popconfirm>,
                  ]
                : []
            }
          >
            {editing === x.id ? (
              <Space.Compact style={{ width: "100%" }}>
                <Input value={text} maxLength={300} onChange={(e) => setText(e.target.value)} onPressEnter={submit} />
                <Button type="primary" onClick={submit}>儲存</Button>
                <Button onClick={() => setEditing(null)}>取消</Button>
              </Space.Compact>
            ) : (
              <Space direction="vertical" size={2}>
                <span>
                  {i + 1}. {x.text} <Tag color={x.source === "ai" ? "purple" : undefined}>{x.source === "ai" ? "AI" : "手動"}</Tag>
                </span>
                {x.refs.length > 0 && (
                  <Space size={2} wrap>
                    {x.refs.map((r) => (
                      <Link key={`${r.type}-${r.id}`} href={r.link}>
                        <Tag style={{ fontSize: 11 }}>{r.number}</Tag>
                      </Link>
                    ))}
                  </Space>
                )}
              </Space>
            )}
          </List.Item>
        )}
      />
      {adding && (
        <Space.Compact style={{ width: "100%", marginTop: 8 }}>
          <Input autoFocus value={text} maxLength={300} placeholder="例如：預壓依中心距實測調整，並記錄調整量" onChange={(e) => setText(e.target.value)}
            onPressEnter={submit} data-testid="cam-check-input" />
          <Button type="primary" onClick={submit} data-testid="cam-check-save">儲存</Button>
          <Button onClick={() => setAdding(false)}>取消</Button>
        </Space.Compact>
      )}
    </Card>
  );
}

/** 案例頁：AI 彙整經驗按鈕與草稿面板。 */
export function CamAiPanel({ c, editor, onApplied }: { c: CamCaseDetail; editor: boolean; onApplied: () => void }) {
  const { message } = App.useApp();
  const status = useAiStatus();
  const on = aiEnabled(status, "cam");
  const [draft, setDraft] = useState<CamReview | null>(null);
  const [busy, setBusy] = useState(false);
  const [manual, setManual] = useState<ManualPayload | null>(null);
  const [summary, setSummary] = useState("");
  const [takeSummary, setTakeSummary] = useState(false);
  const [takeVerdict, setTakeVerdict] = useState(false);
  const [checks, setChecks] = useState<{ on: boolean; text: string }[]>([]);

  const show = useCallback(
    (r: CamReview | null) => {
      setDraft(r);
      if (!r) return;
      setSummary(r.data.summary);
      setTakeSummary(!!r.data.summary && !c.summary);
      setTakeVerdict(r.data.verdict !== "unknown" && c.verdict === "unknown");
      setChecks(r.data.checks.map((x) => ({ on: true, text: x.text })));
    },
    [c.summary, c.verdict],
  );
  useEffect(() => {
    api<{ draft: CamReview | null }>(`/api/cam-cases/${c.id}/ai-review`).then((r) => show(r.draft)).catch(() => {});
    // 只在換案例時載入草稿
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [c.id]);

  async function runAi() {
    setBusy(true);
    try {
      const r = await api<CamReviewRun>(`/api/cam-cases/${c.id}/ai-review`, { method: "POST" });
      if (r.manual) setManual(r.manual);
      else show(r.review);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function apply() {
    if (!draft) return;
    setBusy(true);
    try {
      await api(`/api/cam-cases/reviews/${draft.id}/apply`, {
        method: "POST",
        json: {
          summary: takeSummary ? summary : null,
          verdict: takeVerdict,
          checks: checks.map((x, i) => ({ i, text: x.text, on: x.on })).filter((x) => x.on).map(({ i, text }) => ({ i, text })),
        },
      });
      message.success("已套用到案例");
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
      await api(`/api/cam-cases/reviews/${draft.id}/dismiss`, { method: "POST" });
      setDraft(null);
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  if (!editor || !status || (!on && !draft)) return null;
  const d = draft?.data;
  return (
    <>
      {!draft && (
        <Card size="small">
          <Space wrap>
            <Button icon={<RobotOutlined />} loading={busy} onClick={runAi} data-testid="cam-ai-run">
              AI 彙整經驗
            </Button>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              AI 讀案例參數與相關問題，草擬經驗摘要、判定與設計檢查重點；勾選確認後才寫入（{aiModeText(status, "cam")}）
            </Typography.Text>
          </Space>
        </Card>
      )}
      {draft && d && (
        <Card
          size="small"
          title={<Space><RobotOutlined />AI 建議（草稿）<Typography.Text type="secondary" style={{ fontSize: 12 }}>{draft.provider === "manual" ? "手動貼回" : draft.model}・{draft.created_by}</Typography.Text></Space>}
          style={{ borderColor: "#d3adf7" }}
          data-testid="cam-ai-draft"
          extra={
            <Space>
              {on && <Button size="small" onClick={runAi} loading={busy}>重新彙整</Button>}
              <Button size="small" onClick={dismiss} data-testid="cam-ai-dismiss">不採用</Button>
              <Button size="small" type="primary" onClick={apply} loading={busy} data-testid="cam-ai-apply">套用勾選項目</Button>
            </Space>
          }
        >
          <Space direction="vertical" style={{ width: "100%" }}>
            <Alert type="info" showIcon message="AI 只依下方列出的記錄整理，出處 [編號] 可點開原記錄；請確認內容正確再套用。" />
            <div>
              <Checkbox checked={takeSummary} onChange={(e) => setTakeSummary(e.target.checked)} data-testid="cam-ai-take-summary">
                經驗摘要{c.summary ? "（會取代原本的摘要）" : ""}
              </Checkbox>
              <Input.TextArea value={summary} onChange={(e) => setSummary(e.target.value)} autoSize={{ minRows: 2, maxRows: 8 }}
                style={{ marginTop: 4 }} data-testid="cam-ai-summary" />
            </div>
            <Checkbox checked={takeVerdict} disabled={d.verdict === "unknown"} onChange={(e) => setTakeVerdict(e.target.checked)}
              data-testid="cam-ai-take-verdict">
              判定改為 <Tag color={VERDICT_COLOR[d.verdict]}>{VERDICT_LABEL[d.verdict]}</Tag>
              <Typography.Text type="secondary">{d.verdict_reason}</Typography.Text>
            </Checkbox>
            {d.key_issues.length > 0 && (
              <Table
                size="small"
                rowKey={(_, i) => String(i)}
                pagination={false}
                dataSource={d.key_issues}
                columns={[
                  { title: "主要問題", dataIndex: "issue", width: "22%" },
                  { title: "原因", dataIndex: "cause" },
                  { title: "對策", dataIndex: "countermeasure" },
                  { title: "出處", width: 180, render: (_, x) => <Refs refs={x.refs} sources={draft.sources} /> },
                ]}
              />
            )}
            <Typography.Text strong>設計檢查重點（勾選的會加入案例，可以先修改文字）</Typography.Text>
            {checks.length === 0 && <Typography.Text type="secondary">AI 沒有提出檢查重點</Typography.Text>}
            {checks.map((x, i) => (
              <Space key={i} align="start" style={{ width: "100%" }}>
                <Checkbox checked={x.on} onChange={(e) => setChecks((cs) => cs.map((y, j) => (j === i ? { ...y, on: e.target.checked } : y)))}
                  data-testid={`cam-ai-check-${i}`} />
                <Input size="small" value={x.text} maxLength={300} style={{ width: 520 }}
                  onChange={(e) => setChecks((cs) => cs.map((y, j) => (j === i ? { ...y, text: e.target.value } : y)))} />
                <Refs refs={d.checks[i]?.refs ?? []} sources={draft.sources} />
              </Space>
            ))}
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              送給 AI 的記錄（{draft.sources.length} 筆）：
              {draft.sources.map((s) => `[${s.n}] ${s.number}`).join("、") || "無（只用經驗摘要）"}
            </Typography.Text>
          </Space>
        </Card>
      )}
      <ManualPromptModal
        payload={manual}
        onClose={() => setManual(null)}
        onResult={(r) => {
          const x = r as CamReviewRun;
          show(x.review);
        }}
      />
    </>
  );
}

/** 清單與找相似設計：合併勾選案例的檢查重點，成為新設計檢查清單。 */
export function CamChecklistModal({ ids, onClose }: { ids: number[] | null; onClose: () => void }) {
  const { message } = App.useApp();
  const status = useAiStatus();
  const [data, setData] = useState<CamChecklist | null>(null);
  const [busy, setBusy] = useState(false);
  const [manual, setManual] = useState<ManualPayload | null>(null);

  useEffect(() => {
    if (!ids) return;
    setData(null);
    api<CamChecklist>("/api/cam-cases/checklist", { method: "POST", json: { ids } })
      .then(setData)
      .catch((e) => message.error((e as Error).message));
  }, [ids, message]);

  async function merge() {
    setBusy(true);
    try {
      const r = await api<CamChecklist>("/api/cam-cases/checklist", { method: "POST", json: { ids, ai: true } });
      if (r.manual) setManual(r.manual);
      setData(r);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal open={!!ids} title="新設計檢查清單" footer={null} onCancel={onClose} width={980} destroyOnClose>
      <Space direction="vertical" style={{ width: "100%" }}>
        <Space wrap>
          {data?.cases.map((c) => (
            <Link key={c.id} href={`/cam-cases/${c.id}`}>
              <Tag color={VERDICT_COLOR[c.verdict]}>{`${c.number} ${c.title}`}</Tag>
            </Link>
          ))}
        </Space>
        <Space>
          <Button icon={<DownloadOutlined />} href={`/api/cam-cases/checklist.xlsx?ids=${ids?.join(",") ?? ""}`} data-testid="cam-checklist-xlsx">
            匯出 Excel
          </Button>
          {aiEnabled(status, "cam") && (
            <Button icon={<RobotOutlined />} loading={busy} disabled={!data?.items.length} onClick={merge} data-testid="cam-checklist-ai">
              AI 整併
            </Button>
          )}
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>有問題案例的項目與多案共有的項目排前面</Typography.Text>
        </Space>
        {data?.note && <Alert type="warning" showIcon message={data.note} />}
        {data?.merged && data.merged.length > 0 && (
          <Card size="small" title="AI 整併建議（不寫入，可參考）" style={{ borderColor: "#d3adf7" }} data-testid="cam-checklist-merged">
            <List
              size="small"
              dataSource={data.merged}
              renderItem={(m, i) => (
                <List.Item>
                  {i + 1}. {m.text} <Typography.Text type="secondary" style={{ fontSize: 12 }}>（原條目 {m.refs.map((r) => `[${r}]`).join("")}）</Typography.Text>
                </List.Item>
              )}
            />
          </Card>
        )}
        <Table
          size="small"
          rowKey="n"
          pagination={false}
          loading={!data}
          data-testid="cam-checklist"
          dataSource={data?.items ?? []}
          locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="這些案例還沒有設計檢查重點" /> }}
          columns={[
            { title: "#", dataIndex: "n", width: 44 },
            { title: "檢查項目", dataIndex: "text" },
            {
              title: "來自案例",
              width: 220,
              render: (_, x) => (
                <Space size={2} wrap>
                  {x.cases.map((k) => (
                    <Tag key={k.id} color={VERDICT_COLOR[k.verdict]}>{k.number}</Tag>
                  ))}
                </Space>
              ),
            },
            {
              title: "出處",
              width: 180,
              render: (_, x) => (
                <Space size={2} wrap>
                  {x.refs.map((r) => (
                    <Link key={`${r.type}-${r.id}`} href={r.link}><Tag>{r.number}</Tag></Link>
                  ))}
                </Space>
              ),
            },
          ]}
        />
        {data && data.open_issues.length > 0 && (
          <Card size="small" title={`未結案問題（${data.open_issues.length}）`} data-testid="cam-checklist-open">
            <List
              size="small"
              dataSource={data.open_issues}
              renderItem={(o) => (
                <List.Item>
                  <Space>
                    <Tag>{o.type_label}</Tag>
                    <Link href={o.link}>{`${o.number} ${o.title}`}</Link>
                    <Tag color="orange">{o.status_label}</Tag>
                    <Typography.Text type="secondary">{o.case}</Typography.Text>
                  </Space>
                </List.Item>
              )}
            />
          </Card>
        )}
      </Space>
      <ManualPromptModal payload={manual} onClose={() => setManual(null)} />
    </Modal>
  );
}
