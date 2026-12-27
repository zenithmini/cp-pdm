"use client";

import { DownOutlined, FileImageOutlined, FilePptOutlined, SendOutlined, UpOutlined } from "@ant-design/icons";
import { Alert, App, Button, Checkbox, Input, Segmented, Select, Space, Spin, Typography } from "antd";
import { useCallback, useEffect, useRef, useState } from "react";
import AskPageModal from "@/components/ai/AskPageModal";
import SlidesModal from "@/components/ai/SlidesModal";
import ChatTurnView, { isRunning } from "@/components/ai/ChatTurnView";
import {
  api,
  type AiPrefer,
  type AiTargetType,
  type ChatConversation,
  type ChatImage,
  type ChatScope,
  type ChatTurn,
  type KnowledgeType,
  type Project,
} from "@/lib/api";
import { projectFilterOptions } from "@/lib/projects";
import { useAiStatus } from "@/lib/ai";

export interface ChatTarget {
  type: AiTargetType;
  id: number;
  title: string;
  /** 文件目前顯示的版本：框選時用這一版 */
  versionId?: number;
}
const EMPTY: ChatScope = { types: [], project_id: null, open_only: false };
const newId = () => (typeof crypto !== "undefined" && crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`);

/** 一個對話：問題與回答、輸入框、範圍選項。AI 助理頁與各頁面的「問 AI」共用。 */
export default function ChatPanel({ conversationId, target, initial, autoAsk, examples, onCreated }: {
  conversationId: number | null;
  target?: ChatTarget;
  initial?: { question?: string; scope?: Partial<ChatScope> };
  /** 帶著問題進來時直接送出（設計知識的「AI 彙整」） */
  autoAsk?: boolean;
  examples?: string[];
  onCreated?: (id: number) => void;
}) {
  const { message } = App.useApp();
  const status = useAiStatus();
  const [conv, setConv] = useState<ChatConversation | null>(null);
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [question, setQuestion] = useState(initial?.question ?? "");
  const [scope, setScope] = useState<ChatScope>({ ...EMPTY, ...initial?.scope });
  const [prefer, setPrefer] = useState<AiPrefer>("auto");
  const [more, setMore] = useState(!!initial?.scope && Object.values(initial.scope).some((v) => (Array.isArray(v) ? v.length : v)));
  const [projects, setProjects] = useState<Project[]>([]);
  const [kinds, setKinds] = useState<{ key: KnowledgeType; label: string }[]>([]);
  const [images, setImages] = useState<ChatImage[]>([]);
  const [picking, setPicking] = useState(false);
  const [picked, setPicked] = useState<number[]>([]);
  const [slides, setSlides] = useState(false);
  const [sending, setSending] = useState(false);
  const [loading, setLoading] = useState(false);
  const cid = useRef<number | null>(conversationId);
  const pending = useRef<{ key: string; id: string } | null>(null); // 沒收到回應時重送用同一個編號，不會問成兩次
  const asked = useRef(false);
  const end = useRef<HTMLDivElement>(null);

  const load = useCallback(async (id: number) => {
    const c = await api<ChatConversation>(`/api/ai/chat/${id}`);
    if (cid.current !== id) return;
    setConv(c);
    setTurns(c.turns);
    setScope(c.scope);
  }, []);

  useEffect(() => {
    if (conversationId === null || conversationId === cid.current && turns.length) return;
    cid.current = conversationId;
    setLoading(true);
    load(conversationId).catch((e) => message.error((e as Error).message)).finally(() => setLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [conversationId, load]);

  useEffect(() => {
    if (!more) return;
    api<Project[]>("/api/projects").then(setProjects).catch(() => {});
    api<{ key: KnowledgeType; label: string }[]>("/api/knowledge/sources").then(setKinds).catch(() => {});
  }, [more]);

  const put = useCallback((t: ChatTurn) => {
    setTurns((xs) => (xs.some((x) => x.id === t.id) ? xs.map((x) => (x.id === t.id ? t : x)) : [...xs, t]));
  }, []);

  const active = turns.find(isRunning);
  const activeId = active?.id;
  useEffect(() => {
    if (!activeId) return;
    let stop = false;
    let failed = 0;
    let timer: ReturnType<typeof setTimeout>;
    const tick = async () => {
      try {
        const t = await api<ChatTurn>(`/api/ai/chat/turns/${activeId}`);
        if (stop) return;
        failed = 0;
        put(t);
        if (!isRunning(t)) {
          load(t.conversation_id).catch(() => {});
          return;
        }
      } catch (e) {
        if (stop) return;
        if (++failed === 5) message.warning(`連線不穩，會繼續重試：${(e as Error).message}`);
      }
      timer = setTimeout(tick, failed ? 3000 : 800);
    };
    timer = setTimeout(tick, 500);
    return () => {
      stop = true;
      clearTimeout(timer);
    };
  }, [activeId, put, load, message]);

  useEffect(() => {
    end.current?.scrollIntoView({ block: "nearest" });
  }, [turns.length, active?.answer, active?.stage]);

  async function send(text = question) {
    const q = text.trim();
    if (!q || sending || active) return;
    setSending(true);
    const key = JSON.stringify([cid.current, q, images.map((x) => x.url)]);
    if (pending.current?.key !== key) pending.current = { key, id: newId() };
    try {
      const t = await api<ChatTurn>("/api/ai/chat", {
        method: "POST",
        json: {
          question: q, request_id: pending.current.id, conversation_id: cid.current, prefer, scope,
          images: images.map(({ version_id, page, box }) => ({ version_id, page, box })),
          ...(target && !cid.current ? { target_type: target.type, target_id: target.id } : {}),
        },
      });
      pending.current = null;
      setQuestion("");
      setImages([]);
      put(t);
      if (!cid.current) {
        cid.current = t.conversation_id;
        onCreated?.(t.conversation_id);
      }
      if (!isRunning(t)) load(t.conversation_id).catch(() => {});
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSending(false);
    }
  }

  const f = status?.features.ask;
  const off = f?.mode === "off";
  useEffect(() => {
    if (!autoAsk || asked.current || !status || off || !initial?.question) return;
    asked.current = true;
    void send(initial.question);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoAsk, status, off]);

  const locked = !!conv?.cloud_locked;
  const docTarget = conv ? (conv.target_type === "document" ? conv.target_id ?? undefined : undefined) : target?.type === "document" ? target.id : undefined;
  const title = conv?.target_title || target?.title;
  return (
    <div className="chat-panel" data-testid="chat-panel">
      {title && (
        <Typography.Paragraph type="secondary" style={{ marginBottom: 8 }}>
          針對 <Typography.Text strong>{title}</Typography.Text> 提問
        </Typography.Paragraph>
      )}
      <div className="chat-turns" aria-live="polite">
        {loading && <Spin />}
        {!loading && turns.length === 0 && (
          <Space direction="vertical">
            <Typography.Text type="secondary">依公司的規範、型錄與設計知識回答，並附上出處；可以接著追問。</Typography.Text>
            {!off && (examples ?? []).map((x) => (
              <Button key={x} style={{ height: "auto", whiteSpace: "normal", textAlign: "left" }} onClick={() => setQuestion(x)}>{x}</Button>
            ))}
          </Space>
        )}
        {turns.map((t, i) => (
          <ChatTurnView key={t.id} turn={t} last={i === turns.length - 1 && !active} onChange={put} onPoll={put} picked={picked.includes(t.id)} onPick={(on) => setPicked(on ? [...picked, t.id] : picked.filter((x) => x !== t.id))} />
        ))}
        <div ref={end} />
      </div>
      <div className="chat-input">
        {off && <Alert type="info" showIcon message="AI 尚未開啟，請洽管理員在「AI 設定」選擇供應者。" />}
        {picked.length > 0 && (
          <Space data-testid="chat-picked">
            <Typography.Text>已選 {picked.length} 則回答</Typography.Text>
            <Button size="small" type="primary" icon={<FilePptOutlined />} onClick={() => setSlides(true)} data-testid="chat-slides">做成簡報</Button>
            <Button size="small" type="text" onClick={() => setPicked([])}>取消選取</Button>
          </Space>
        )}
        {images.length > 0 && (
          <Space wrap data-testid="chat-images">
            {images.map((x, i) => (
              // eslint-disable-next-line @next/next/no-img-element
              <img key={i} src={x.url} alt={x.label} title={x.label} className="chat-thumb" />
            ))}
            <Button size="small" type="text" onClick={() => setImages([])}>移除圖片</Button>
          </Space>
        )}
        <Input.TextArea
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder={turns.length ? "接著問…" : title ? "想知道什麼？" : "例如：滾子從動件的預壓量要抓多少？"}
          autoSize={{ minRows: 2, maxRows: 8 }}
          maxLength={4000}
          disabled={off}
          aria-label="問題"
          data-testid="chat-input"
          onPressEnter={(e) => {
            // 注音、倉頡選字時按 Enter 不送出
            if (e.shiftKey || e.nativeEvent.isComposing || e.keyCode === 229) return;
            e.preventDefault();
            void send();
          }}
        />
        <div className="chat-bar">
          <Space size={4}>
          <Button type="text" size="small" icon={<FileImageOutlined />} disabled={off} onClick={() => setPicking(true)} data-testid="chat-page">
            看圖
          </Button>
          <Button type="text" size="small" icon={more ? <UpOutlined /> : <DownOutlined />} onClick={() => setMore(!more)} data-testid="chat-more">
            更多
          </Button>
          </Space>
          <Button type="primary" icon={<SendOutlined />} loading={sending} disabled={off || !question.trim() || !!active} onClick={() => send()} data-testid="chat-send">
            提問
          </Button>
        </div>
        {more && (
          <Space wrap data-testid="chat-scope">
            <Select
              mode="multiple"
              allowClear
              maxTagCount={2}
              placeholder="全部來源"
              style={{ minWidth: 200 }}
              value={scope.types}
              onChange={(types) => setScope({ ...scope, types })}
              options={kinds.map((k) => ({ value: k.key, label: k.label }))}
              aria-label="來源"
            />
            <Select
              allowClear
              showSearch
              optionFilterProp="label"
              placeholder="不限專案"
              style={{ minWidth: 200 }}
              value={scope.project_id ?? undefined}
              onChange={(v) => setScope({ ...scope, project_id: v ?? null })}
              options={projectFilterOptions(projects)}
              aria-label="專案"
            />
            <Checkbox checked={scope.open_only} onChange={(e) => setScope({ ...scope, open_only: e.target.checked })}>只找未結案</Checkbox>
            {(status?.local || f?.provider === "ollama") && (
              <Segmented
                size="small"
                value={prefer}
                onChange={(v) => setPrefer(v as AiPrefer)}
                options={[{ value: "auto", label: "自動" }, { value: "local", label: "本機" }, { value: "cloud", label: "雲端", disabled: locked || f?.provider === "ollama" }]}
              />
            )}
          </Space>
        )}
        {locked && (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>這個對話用過「{conv?.locked_by}」，之後只會用本機模型回答。</Typography.Text>
        )}
      </div>
      <AskPageModal
        open={picking}
        docId={docTarget}
        versionId={target?.versionId}
        value={images}
        onClose={() => setPicking(false)}
        onDone={(xs) => {
          setImages(xs);
          setPicking(false);
        }}
      />
      {cid.current && picked.length > 0 && <SlidesModal conversationId={cid.current} turnIds={turns.filter((t) => picked.includes(t.id)).map((t) => t.id)} open={slides} onClose={() => setSlides(false)} />}
    </div>
  );
}
