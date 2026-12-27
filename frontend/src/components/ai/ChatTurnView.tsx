"use client";

import { BulbOutlined, CloudOutlined, CopyOutlined, DislikeOutlined, FlagOutlined, HomeOutlined, LikeOutlined, ReloadOutlined, StopOutlined } from "@ant-design/icons";
import { Alert, App, Button, Checkbox, Collapse, Input, List, Modal, Space, Spin, Tag, Tooltip, Typography } from "antd";
import Link from "next/link";
import { useState } from "react";
import ChatAnswer from "@/components/ai/ChatAnswer";
import ManualPromptModal from "@/components/ai/ManualPromptModal";
import LessonModal from "@/components/LessonModal";
import { api, type ChatTurn, type LessonDraft } from "@/lib/api";
import { can, canEdit, useCurrentUser } from "@/lib/session";

export const isRunning = (t: ChatTurn) => t.status === "queued" || t.status === "running";

function stageText(t: ChatTurn) {
  if (t.status === "queued") return "排隊中…";
  return t.stage === "answer" ? (t.answer ? "回答中…" : `找到 ${t.sources.length} 筆資料，回答中…`) : "找資料中…";
}

export default function ChatTurnView({ turn: t, last, onChange, onPoll, picked, onPick }: {
  turn: ChatTurn;
  last: boolean;
  onChange: (t: ChatTurn) => void;
  /** 重新回答之後由外層繼續輪詢 */
  onPoll: (t: ChatTurn) => void;
  picked?: boolean;
  onPick?: (on: boolean) => void;
}) {
  const { message } = App.useApp();
  const user = useCurrentUser();
  const [manual, setManual] = useState(false);
  const [report, setReport] = useState(false);
  const [note, setNote] = useState("");
  const [draft, setDraft] = useState<LessonDraft | null>(null);
  const [open, setOpen] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const running = isRunning(t);
  const u = `/api/ai/chat/turns/${t.id}`;

  async function act(fn: () => Promise<void>) {
    setBusy(true);
    try {
      await fn();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const post = (path: string, json: unknown = {}) => api<ChatTurn>(`${u}/${path}`, { method: "POST", json });
  const rate = (rating: string) => act(async () => onChange(await post("rating", { rating: t.rating === rating ? "" : rating })));
  const cited = t.sources.filter((s) => t.cited.includes(s.n));
  const old = t.sources.filter((s) => s.outdated);

  return (
    <div className="chat-turn" data-testid="chat-turn" data-status={t.status}>
      <div className="chat-question">
        {onPick && t.status === "done" && t.answer && !t.hidden && (
          <Checkbox checked={picked} onChange={(e) => onPick(e.target.checked)} aria-label="選入簡報" data-testid="chat-pick" style={{ marginRight: 8 }} />
        )}
        {t.question}
        {t.images.length > 0 && (
          <Space wrap style={{ marginTop: 8, width: "100%" }}>
            {t.images.map((x, i) => (
              <Tooltip key={i} title={`${x.label}${x.outdated ? "（已有新版）" : ""}`}>
                <Link href={x.link ?? "#"}>
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img src={x.url} alt={x.label} className="chat-thumb" />
                </Link>
              </Tooltip>
            ))}
          </Space>
        )}
      </div>

      {t.hidden && <Alert type="warning" showIcon message={`這則回答用到「${t.hidden}」的資料，你目前沒有查看權限，所以不顯示`} />}
      {t.answer && !t.hidden && <ChatAnswer text={t.answer} sources={t.sources} checks={running ? [] : t.checks} />}
      {running && (
        <Space data-testid="chat-running">
          <Spin size="small" />
          <Typography.Text type="secondary">{stageText(t)}</Typography.Text>
          <Button size="small" icon={<StopOutlined />} loading={busy} onClick={() => act(async () => onChange(await post("stop")))} data-testid="chat-stop">
            停止
          </Button>
        </Space>
      )}
      {t.status === "cancelled" && <Typography.Text type="secondary">已停止回答</Typography.Text>}
      {t.status === "error" && <Alert type="error" showIcon message={t.error} data-testid="chat-error" />}
      {t.notice && <Alert type="info" showIcon message={t.notice} data-testid="chat-notice" />}
      {t.manual && !t.answer && (
        <Alert
          type="info"
          showIcon
          message={`手動模式：已整理好提示與 ${t.sources.length} 筆參考資料，請貼到自己的 AI 對話，再把回答貼回來`}
          action={<Button size="small" onClick={() => setManual(true)}>開啟提示</Button>}
        />
      )}
      {t.status === "done" && t.checks.length > 0 && (
        <Alert type="warning" showIcon data-testid="chat-checks" message={`紅字的 ${t.checks.length} 個數字或型號在參考資料裡找不到，使用前請核對原文`} />
      )}
      {t.status === "done" && t.images.length > 0 && !t.hidden && (
        <Alert type="warning" showIcon message="看圖回答不會自動核對，尺寸與公差請核對原圖" />
      )}
      {old.length > 0 && (
        <Alert type="warning" showIcon data-testid="chat-outdated" message={`來源 ${old.map((s) => `[${s.n}]`).join("")} 已有新版或已作廢，請重新提問`} />
      )}

      {t.status !== "queued" && t.sources.length > 0 && !t.hidden && (
        <Collapse
          ghost
          size="small"
          activeKey={open}
          onChange={(k) => setOpen(k as string[])}
          items={[{
            key: "s",
            label: <span data-testid="chat-sources">參考資料 {t.sources.length} 筆{cited.length > 0 && `，引用 ${cited.length} 筆`}</span>,
            children: (
              <List
                size="small"
                dataSource={[...cited, ...t.sources.filter((s) => !t.cited.includes(s.n))]}
                renderItem={(s) => (
                  <List.Item>
                    <List.Item.Meta
                      title={
                        <Space wrap size={6}>
                          <Tag color={t.cited.includes(s.n) ? "orange" : "default"}>[{s.n}]</Tag>
                          <Tag>{s.type_label}</Tag>
                          <Link href={s.link}>{s.number} {s.title}</Link>
                          {s.page ? <Tag>第 {s.page} 頁</Tag> : null}
                          {s.outdated && <Tag color="red">已有新版</Tag>}
                        </Space>
                      }
                      description={<Typography.Paragraph type="secondary" style={{ marginBottom: 0 }} ellipsis={{ rows: 2, expandable: true, symbol: "展開" }}>{s.text}</Typography.Paragraph>}
                    />
                  </List.Item>
                )}
              />
            ),
          }]}
        />
      )}

      {!running && !t.hidden && (
        <Space wrap size={4} className="chat-actions">
          {t.status === "done" && t.provider && (
            <Tooltip title={`${t.model}${t.data_labels ? `；使用資料：${t.data_labels}` : ""}`}>
              <Tag icon={t.cloud ? <CloudOutlined /> : <HomeOutlined />} color={t.cloud ? "blue" : "green"} data-testid="chat-where">
                {t.cloud ? "雲端" : "本機"}
              </Tag>
            </Tooltip>
          )}
          {t.status === "done" && t.answer && (
            <>
              <Tooltip title="有幫助">
                <Button size="small" type={t.rating === "good" ? "primary" : "text"} icon={<LikeOutlined />} aria-label="有幫助" onClick={() => rate("good")} />
              </Tooltip>
              <Tooltip title="不正確">
                <Button size="small" type={t.rating === "bad" ? "primary" : "text"} icon={<DislikeOutlined />} aria-label="不正確" onClick={() => rate("bad")} data-testid="chat-bad" />
              </Tooltip>
              <Button size="small" type="text" icon={<CopyOutlined />} onClick={() => navigator.clipboard?.writeText(t.answer).then(() => message.success("已複製"), () => message.warning("瀏覽器不允許複製"))}>
                複製
              </Button>
              {can(user, "design", "edit") && canEdit(user, "design") && (
                <Button size="small" type="text" icon={<BulbOutlined />} data-testid="chat-lesson" onClick={() => act(async () => setDraft(await api<LessonDraft>(`${u}/lesson-draft`)))}>
                  存成設計經驗
                </Button>
              )}
              <Button size="small" type="text" icon={<FlagOutlined />} disabled={t.reported} onClick={() => setReport(true)} data-testid="chat-report">
                {t.reported ? "已回報" : "回報給主管"}
              </Button>
            </>
          )}
          {last && (
            <Button size="small" type="text" icon={<ReloadOutlined />} loading={busy} onClick={() => act(async () => onPoll(await post("retry")))} data-testid="chat-retry">
              重新回答
            </Button>
          )}
        </Space>
      )}

      <ManualPromptModal
        payload={manual ? t.manual : null}
        onClose={() => setManual(false)}
        onText={(answer) => act(async () => onChange(await post("paste", { answer })))}
      />
      <LessonModal open={!!draft} draft={draft} onClose={() => setDraft(null)} onSaved={() => setDraft(null)} />
      <Modal
        open={report}
        title="回報給主管"
        okText="送出"
        cancelText="取消"
        confirmLoading={busy}
        onCancel={() => setReport(false)}
        onOk={() => act(async () => {
          onChange(await post("rating", { rating: t.rating || "bad", report: true, note }));
          setReport(false);
          message.success("已回報");
        })}
      >
        <Typography.Paragraph type="secondary">主管會看到這一題的問題、回答與出處；同一個對話的其他內容不會送出。</Typography.Paragraph>
        <Input.TextArea rows={3} maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} placeholder="哪裡不正確，或缺少什麼資料？" data-testid="chat-report-note" />
      </Modal>
    </div>
  );
}
