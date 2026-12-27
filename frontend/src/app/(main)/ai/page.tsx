"use client";

import { BarChartOutlined, DeleteOutlined, HistoryOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Drawer, Empty, Grid, Input, List, Popconfirm, Space, Tag, Typography } from "antd";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import ChatPanel from "@/components/ai/ChatPanel";
import ChatStatsDrawer from "@/components/ai/ChatStatsDrawer";
import { api, type ChatBrief, type KnowledgeType } from "@/lib/api";
import { aiModeText, useAiStatus } from "@/lib/ai";

const EXAMPLES = ["滾子從動件的預壓量要抓多少？依據是什麼？", "交叉滾子軸承的鎖附扭力與順序？", "搖擺頭過去出現過哪些背隙問題？怎麼解決？"];
const TARGET: Record<string, string> = { document: "文件", project: "專案", ecr: "ECR", quality: "8D" };

function AiPage() {
  const { message } = App.useApp();
  const router = useRouter();
  const params = useSearchParams();
  const status = useAiStatus();
  const wide = Grid.useBreakpoint().lg ?? true;
  const cid = Number(params.get("c")) || null;
  const [items, setItems] = useState<ChatBrief[]>([]);
  const [review, setReview] = useState(false);
  const [stats, setStats] = useState(false);
  const [history, setHistory] = useState(false);
  const [q, setQ] = useState("");
  const [fresh, setFresh] = useState(0);
  // 剛建立的對話：網址換成 ?c= 時不要重新載入畫面
  const [created, setCreated] = useState<number | null>(null);

  const load = useCallback(() => {
    api<{ items: ChatBrief[]; can_review: boolean }>(`/api/ai/chat?q=${encodeURIComponent(q)}`)
      .then((r) => {
        setItems(r.items);
        setReview(r.can_review);
      })
      .catch(() => {});
  }, [q]);
  useEffect(() => {
    const t = setTimeout(load, q ? 300 : 0);
    return () => clearTimeout(t);
  }, [load, q, cid]);

  const initial = useMemo(() => {
    const types = (params.get("types") ?? "").split(",").filter(Boolean) as KnowledgeType[];
    const project = Number(params.get("project")) || null;
    return { question: params.get("q") ?? "", scope: { types, project_id: project, open_only: params.get("open") === "1" } };
    // 只在第一次進來時讀
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const go = (id: number | null) => {
    setHistory(false);
    setCreated(null);
    if (id === null) setFresh((n) => n + 1);
    router.push(id ? `/ai?c=${id}` : "/ai");
  };

  const list = (
    <Space direction="vertical" style={{ width: "100%" }}>
      <Input.Search allowClear placeholder="搜尋我的對話" value={q} onChange={(e) => setQ(e.target.value)} />
      <List
        size="small"
        dataSource={items}
        locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="還沒有對話" /> }}
        renderItem={(c) => (
          <List.Item className={`chat-item${c.id === (cid ?? created) ? " chat-item-on" : ""}`} data-testid="chat-item">
            <button type="button" className="chat-item-main" onClick={() => go(c.id)}>
              <Typography.Text ellipsis style={{ display: "block" }}>{c.title}</Typography.Text>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {c.target_type && <Tag style={{ marginRight: 4 }}>{TARGET[c.target_type]}</Tag>}
                {new Date(c.updated_at).toLocaleDateString("zh-TW")}
              </Typography.Text>
            </button>
            <Popconfirm
              title="刪除這個對話？"
              okText="刪除"
              cancelText="取消"
              onConfirm={() => api(`/api/ai/chat/${c.id}`, { method: "DELETE" }).then(() => {
                if (c.id === (cid ?? created)) go(null);
                load();
              }).catch((e) => message.error((e as Error).message))}
            >
              <Button type="text" size="small" icon={<DeleteOutlined />} aria-label="刪除對話" />
            </Popconfirm>
          </List.Item>
        )}
      />
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>對話只有你自己看得到，太久沒用會自動刪除。</Typography.Text>
    </Space>
  );

  return (
    <div className="chat-page">
      {wide && <Card size="small" className="chat-side" title="對話" extra={<Button size="small" icon={<PlusOutlined />} onClick={() => go(null)} data-testid="chat-new">新對話</Button>}>{list}</Card>}
      <Card
        size="small"
        className="chat-main"
        title="AI 助理"
        extra={
          <Space>
            {status && <Tag color={status.features.ask.mode === "off" ? "default" : "blue"}>{aiModeText(status, "ask")}</Tag>}
            {review && <Button size="small" icon={<BarChartOutlined />} onClick={() => setStats(true)} data-testid="chat-stats">{wide ? "使用狀況" : ""}</Button>}
            {!wide && <Button size="small" icon={<HistoryOutlined />} onClick={() => setHistory(true)} aria-label="對話紀錄" />}
            {!wide && <Button size="small" icon={<PlusOutlined />} onClick={() => go(null)} aria-label="新對話" />}
          </Space>
        }
      >
        <ChatPanel
          key={cid && cid !== created ? `c${cid}` : `n${fresh}`}
          conversationId={cid && cid !== created ? cid : null}
          initial={initial.question && !cid && fresh === 0 ? initial : undefined}
          autoAsk={params.get("ask") === "1"}
          examples={EXAMPLES}
          onCreated={(id) => {
            setCreated(id);
            window.history.replaceState(null, "", `/ai?c=${id}`);
            load();
          }}
        />
      </Card>
      <Drawer title="對話" placement="left" open={history} onClose={() => setHistory(false)} width="min(320px, 85vw)">{list}</Drawer>
      <ChatStatsDrawer open={stats} onClose={() => setStats(false)} />
    </div>
  );
}

export default function Page() {
  return (
    <Suspense>
      <AiPage />
    </Suspense>
  );
}
