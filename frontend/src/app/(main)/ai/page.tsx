"use client";

import { RobotOutlined, SendOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Empty, Input, List, Radio, Select, Space, Tag, Typography } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import ManualPromptModal from "@/components/ai/ManualPromptModal";
import { api, DOC_TYPES, type AiSource, type AskResult, type ManualPayload, type Project } from "@/lib/api";
import { aiModeText, useAiStatus } from "@/lib/ai";

function sourceHref(s: AiSource) {
  return `/documents/${s.document_id}?version=${s.version_id}${s.page ? `&page=${s.page}` : ""}`;
}

/** 把答案中的 [1]、[2, 3] 變成可點的出處標號 */
function AnswerText({ text, sources }: { text: string; sources: AiSource[] }) {
  const parts = text.split(/(\[\d+(?:\s*[,，、]\s*\d+)*\])/g);
  return (
    <Typography.Paragraph style={{ whiteSpace: "pre-wrap", fontSize: 15 }}>
      {parts.map((p, i) => {
        const m = p.match(/^\[(.+)\]$/);
        if (!m) return <span key={i}>{p}</span>;
        return (
          <sup key={i}>
            {m[1].split(/[,，、]/).map((x) => {
              const s = sources.find((src) => src.n === Number(x.trim()));
              return s ? (
                <Link key={x} href={sourceHref(s)} title={`${s.number} ${s.title}${s.page ? ` 第 ${s.page} 頁` : ""}`} style={{ marginInline: 2 }}>
                  [{s.n}]
                </Link>
              ) : (
                <span key={x}>[{x}]</span>
              );
            })}
          </sup>
        );
      })}
    </Typography.Paragraph>
  );
}

export default function AiAssistantPage() {
  const { message } = App.useApp();
  const status = useAiStatus();
  const [question, setQuestion] = useState("");
  const [scope, setScope] = useState<"standard" | "catalog" | "all">("all");
  const [projectId, setProjectId] = useState<number | undefined>();
  const [projects, setProjects] = useState<Project[]>([]);
  const [result, setResult] = useState<AskResult | null>(null);
  const [manual, setManual] = useState<ManualPayload | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api<Project[]>("/api/projects").then(setProjects).catch(() => {});
  }, []);

  async function ask() {
    if (!question.trim()) return;
    setBusy(true);
    try {
      const r = await api<AskResult>("/api/ai/ask", { method: "POST", json: { question, scope, project_id: projectId ?? null } });
      setResult(r);
      if (r.manual) setManual(r.manual);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const off = status?.features.ask.mode === "off";
  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card
        title={
          <Space>
            <RobotOutlined />
            AI 助理：設計規範與型錄問答
          </Space>
        }
        extra={status && <Tag color={off ? "default" : "purple"}>{aiModeText(status, "ask")}</Tag>}
      >
        {off && <Alert style={{ marginBottom: 16 }} type="info" showIcon message="AI 問答尚未開啟，請洽管理員在「AI 設定」選擇供應者。" />}
        <Space direction="vertical" style={{ width: "100%" }}>
          <Input.TextArea
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder="例如：M8 螺栓的鎖附扭力是多少？不鏽鋼零件要做什麼表面處理？"
            autoSize={{ minRows: 2, maxRows: 6 }}
            onPressEnter={(e) => {
              if (!e.shiftKey) {
                e.preventDefault();
                ask();
              }
            }}
            disabled={off}
            aria-label="問題"
          />
          <Space wrap>
            <Radio.Group value={scope} onChange={(e) => setScope(e.target.value)} optionType="button">
              <Radio.Button value="all">全部</Radio.Button>
              <Radio.Button value="standard">設計規範</Radio.Button>
              <Radio.Button value="catalog">型錄／規格書</Radio.Button>
            </Radio.Group>
            <Select
              allowClear
              placeholder="不限專案"
              style={{ width: 220 }}
              value={projectId}
              onChange={setProjectId}
              options={projects.map((p) => ({ value: p.id, label: `${p.code} ${p.name}` }))}
            />
            <Button type="primary" icon={<SendOutlined />} loading={busy} onClick={ask} disabled={off || !question.trim()}>
              提問
            </Button>
          </Space>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            只根據系統內已上傳、有文字層的規範與型錄回答；答案請以原文件為準。
          </Typography.Text>
        </Space>
      </Card>

      {result && (
        <Card title="回答">
          {result.manual ? (
            <Space direction="vertical">
              <Typography.Text>手動模式：系統已整理好提示與 {result.sources.length} 段參考資料。</Typography.Text>
              <Button onClick={() => setManual(result.manual!)}>開啟提示</Button>
            </Space>
          ) : (
            <AnswerText text={result.answer} sources={result.sources} />
          )}
          {result.model && (
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {result.provider}・{result.model}
            </Typography.Text>
          )}
        </Card>
      )}

      {result && (
        <Card title={`參考資料（${result.sources.length}）`}>
          {result.sources.length === 0 ? (
            <Empty description="沒有找到相關段落" />
          ) : (
            <List<AiSource>
              dataSource={result.sources}
              renderItem={(s) => (
                <List.Item>
                  <List.Item.Meta
                    title={
                      <Space wrap>
                        <Tag color={result.cited.includes(s.n) ? "purple" : "default"}>[{s.n}]</Tag>
                        <Link href={sourceHref(s)}>
                          {s.number} {s.title}
                        </Link>
                        <Tag>{DOC_TYPES[s.doc_type]}</Tag>
                        <Tag color={s.released ? "green" : "orange"}>{s.revision} 版{s.released ? "" : "（未發行）"}</Tag>
                        {s.page > 0 && <Tag>第 {s.page} 頁</Tag>}
                      </Space>
                    }
                    description={<Typography.Paragraph ellipsis={{ rows: 3, expandable: true, symbol: "展開" }}>{s.text}</Typography.Paragraph>}
                  />
                </List.Item>
              )}
            />
          )}
        </Card>
      )}
      <ManualPromptModal payload={manual} onClose={() => setManual(null)} />
    </Space>
  );
}
