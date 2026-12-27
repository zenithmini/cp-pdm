"use client";

import { FileSearchOutlined, ReloadOutlined, SaveOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Col, Descriptions, Divider, Form, Input, InputNumber, Popconfirm, Row, Select, Space, Spin, Switch, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { api, CONTENT_STATUS } from "@/lib/api";
import { resetAiStatus } from "@/lib/ai";
import AiDataPolicy, { type AiImpact, type DataClass } from "@/components/ai/AiDataPolicy";
import KnowledgeVectorCard from "@/components/KnowledgeVectorCard";
import { useCurrentUser } from "@/lib/session";

interface ProviderInfo {
  name: string;
  label: string;
  available: boolean;
  reason: string;
  reads_pdf: boolean;
  citations: boolean;
  vision: boolean;
}
interface AiConfig {
  provider: string;
  features: Record<string, string>;
  models: Record<string, string>;
  ollama_url: string;
  embedding: { enabled: boolean; provider: string; model: string };
  auto_extract: boolean;
  monthly_token_limit: number;
  cloud_data: string[];
  cloud_reviewed: boolean;
  local_fallback: boolean;
  chat_days: number;
  ocr: { engine: "local" | "ai" | "off"; languages: string; max_pages: number };
}
interface ContentIndex {
  counts: Record<string, number>;
  tesseract: { installed: boolean; version: string; languages: string[] };
}
interface SettingsOut {
  config: AiConfig;
  providers: ProviderInfo[];
  features: Record<string, string>;
  embed_providers: Record<string, string>;
  ocr_engines: Record<string, string>;
  classes: DataClass[];
  presets: Record<string, string[]>;
  impact: AiImpact[];
  default_ollama_url: string;
  reindexing?: number;
}
interface IndexStatus {
  versions: Record<string, number>;
  chunks: number;
  embedded: number;
  problems: { document_id: number; title: string; status: string; filename: string }[];
}
interface UsageRow {
  month: string;
  user: string;
  provider: string;
  model: string;
  requests: number;
  cloud: number;
  failed: number;
  input_tokens: number;
  output_tokens: number;
}

const INDEX_STATUS: Record<string, string> = { done: "完成", no_text: "無文字層", failed: "失敗", pending: "排隊中" };
const MODEL_PROVIDERS = ["claude", "openai", "gemini", "grok", "ollama"];

export default function AiSettingsPage() {
  const user = useCurrentUser();
  const { message } = App.useApp();
  const [form] = Form.useForm<AiConfig>();
  const [data, setData] = useState<SettingsOut | null>(null);
  const [index, setIndex] = useState<IndexStatus | null>(null);
  const [usage, setUsage] = useState<{ rows: UsageRow[]; this_month_tokens: number; monthly_token_limit: number } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [contentIndex, setContentIndex] = useState<ContentIndex | null>(null);
  const ocrEngine = Form.useWatch(["ocr", "engine"], form);

  const load = useCallback(async () => {
    const [s, i, u] = await Promise.all([
      api<SettingsOut>("/api/ai/settings"),
      api<IndexStatus>("/api/ai/index"),
      api<{ rows: UsageRow[]; this_month_tokens: number; monthly_token_limit: number }>("/api/ai/usage"),
    ]);
    setData(s);
    setIndex(i);
    setUsage(u);
    setContentIndex(await api<ContentIndex>("/api/system/content-index"));
    form.setFieldsValue(s.config);
  }, [form]);

  useEffect(() => {
    if (user.role === "admin") load().catch((e) => message.error(e.message));
  }, [load, message, user.role]);

  if (user.role !== "admin") return <Alert type="error" message="只有管理員可以修改 AI 設定" />;
  if (!data) return <Spin />;

  const providerOptions = data.providers.map((p) => ({
    value: p.name,
    disabled: !p.available,
    label: (
      <Space size={4}>
        {p.label}
        {!p.available && <Typography.Text type="secondary">（{p.reason}）</Typography.Text>}
      </Space>
    ),
  }));

  async function save() {
    const v = await form.validateFields();
    setBusy("save");
    try {
      const r = await api<SettingsOut>("/api/ai/settings", { method: "PUT", json: v });
      setData(r);
      form.setFieldsValue(r.config);
      resetAiStatus();
      message.success(r.reindexing ? `已儲存，正在用新的向量設定重建 ${r.reindexing} 份文件的索引` : "已儲存 AI 設定");
      setIndex(await api<IndexStatus>("/api/ai/index"));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function reindex() {
    setBusy("reindex");
    try {
      const r = await api<{ scheduled: number }>("/api/ai/reindex", { method: "POST" });
      message.success(`已排入 ${r.scheduled} 份文件重建索引`);
      setIndex(await api<IndexStatus>("/api/ai/index"));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function contentBackfill(onlyMissing: boolean) {
    setBusy(onlyMissing ? "content-missing" : "content-all");
    try {
      const r = await api<{ scheduled: number }>("/api/system/content-index", { method: "POST", json: { only_missing: onlyMissing } });
      message.success(r.scheduled ? `已排入 ${r.scheduled} 份文件在背景處理` : "沒有需要處理的文件");
      setContentIndex(await api<ContentIndex>("/api/system/content-index"));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  const visionOptions = providerOptions.filter((o) => data.providers.find((p) => p.name === o.value)?.vision);

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card
        title="AI 設定"
        extra={
          <Button type="primary" icon={<SaveOutlined />} loading={busy === "save"} onClick={save}>
            儲存
          </Button>
        }
      >
        <Alert
          style={{ marginBottom: 16 }}
          type="info"
          showIcon
          message="API 金鑰只能用伺服器環境變數設定（PDM_ANTHROPIC_API_KEY、PDM_OPENAI_API_KEY、PDM_GEMINI_API_KEY、PDM_XAI_API_KEY），不會存進資料庫。"
          description="Claude、ChatGPT 等聊天訂閱不能讓伺服器呼叫；沒有 API 金鑰時可選「手動模式」：系統整理好提示，讓使用者貼到自己的 AI 對話。"
        />
        <Form form={form} layout="vertical">
          <Divider orientation="left" plain style={{ marginTop: 0 }}>
            資料範圍
          </Divider>
          <AiDataPolicy classes={data.classes} presets={data.presets} impact={data.impact} reviewed={data.config.cloud_reviewed} />
          <Divider orientation="left" plain>
            供應者與模型
          </Divider>
          <Row gutter={24}>
            <Col xs={24} md={12}>
              <Form.Item name="provider" label="預設供應者" rules={[{ required: true }]}>
                <Select options={providerOptions} aria-label="預設供應者" />
              </Form.Item>
              {Object.entries(data.features)
                .filter(([key]) => key !== "ocr")
                .map(([key, label]) => (
                <Form.Item key={key} name={["features", key]} label={`${label}使用`}>
                  <Select options={[{ value: "", label: "跟著預設供應者" }, ...providerOptions]} />
                </Form.Item>
              ))}
            </Col>
            <Col xs={24} md={12}>
              {MODEL_PROVIDERS.map((p) => (
                <Form.Item key={p} name={["models", p]} label={`${data.providers.find((x) => x.name === p)?.label ?? p} 模型名稱`}>
                  <Input placeholder="依各家官方文件填寫" />
                </Form.Item>
              ))}
              <Form.Item name="ollama_url" label="Ollama 網址" extra={`留空使用環境變數設定：${data.default_ollama_url}`}>
                <Input placeholder={data.default_ollama_url} />
              </Form.Item>
            </Col>
          </Row>
          <Row gutter={24}>
            <Col xs={24} md={8}>
              <Form.Item name={["embedding", "enabled"]} label="向量搜尋" valuePropName="checked" extra="預設只用關鍵字搜尋；開啟後問答會混合語意相近的段落">
                <Switch />
              </Form.Item>
            </Col>
            <Col xs={12} md={8}>
              <Form.Item name={["embedding", "provider"]} label="向量來源" extra="Ollama：資料不出公司">
                <Select options={Object.keys(data.embed_providers).map((p) => ({ value: p, label: p }))} />
              </Form.Item>
            </Col>
            <Col xs={12} md={8}>
              <Form.Item name={["embedding", "model"]} label="向量模型" extra="留空用預設">
                <Input placeholder={data.embed_providers[form.getFieldValue(["embedding", "provider"]) ?? "ollama"]} />
              </Form.Item>
            </Col>
            <Col xs={24} md={8}>
              <Form.Item name="auto_extract" label="上傳後自動擷取資料" valuePropName="checked" extra="PDF 圖面上傳或簽入後，在背景產生 AI 建議（手動模式不適用）">
                <Switch />
              </Form.Item>
            </Col>
            <Col xs={24} md={8}>
              <Form.Item name="monthly_token_limit" label="每月 token 上限" extra="0 = 不限制">
                <InputNumber min={0} step={100000} style={{ width: "100%" }} />
              </Form.Item>
            </Col>
          </Row>
          <Divider orientation="left" plain>
            掃描文字辨識（OCR）
          </Divider>
          <Row gutter={24}>
            <Col xs={24} md={6}>
              <Form.Item name={["ocr", "engine"]} label="辨識引擎" extra="掃描 PDF 與舊圖面掃描檔的文字，用於文件庫內容搜尋與規範問答">
                <Select options={Object.entries(data.ocr_engines).map(([value, label]) => ({ value, label }))} aria-label="辨識引擎" />
              </Form.Item>
            </Col>
            {ocrEngine === "ai" && (
              <Col xs={24} md={6}>
                <Form.Item name={["features", "ocr"]} label="AI 供應者" extra="要能讀圖片">
                  <Select options={[{ value: "", label: "跟著預設供應者" }, ...visionOptions]} />
                </Form.Item>
              </Col>
            )}
            <Col xs={12} md={6}>
              <Form.Item name={["ocr", "languages"]} label="辨識語言" extra="Tesseract 語言代碼，例如 chi_tra+eng">
                <Input disabled={ocrEngine !== "local"} />
              </Form.Item>
            </Col>
            <Col xs={12} md={6}>
              <Form.Item name={["ocr", "max_pages"]} label="每份最多辨識頁數" extra="超過的頁不辨識，標成「部分辨識」">
                <InputNumber min={1} max={2000} style={{ width: "100%" }} />
              </Form.Item>
            </Col>
          </Row>
          {ocrEngine === "ai" && (
            <Alert
              type="warning"
              showIcon
              style={{ marginBottom: 16 }}
              message="AI 引擎每一頁掃描圖都會送到外部供應者並計費；不能送外部的文件會改用本機 Tesseract（記在 AI 用量，受每月上限限制）；舊圖大量補做前請先估算頁數。"
            />
          )}
        </Form>
        <Table<ProviderInfo>
          rowKey="name"
          size="small"
          pagination={false}
          dataSource={data.providers.filter((p) => p.name !== "off")}
          columns={[
            { title: "供應者", dataIndex: "label" },
            { title: "狀態", render: (_, p) => (p.available ? <Tag color="green">可使用</Tag> : <Tag>{p.reason}</Tag>) },
            { title: "直接讀 PDF（含掃描圖）", render: (_, p) => (p.reads_pdf ? "可以" : "只讀文字層／頁面圖片") },
            { title: "可做文字辨識", render: (_, p) => (p.vision ? "可以" : "—") },
            { title: "問答出處", render: (_, p) => (p.citations ? "原生引用" : "[編號] 標示") },
          ]}
        />
      </Card>

      <Card
        title="全文索引（設計規範、型錄、規格書）"
        extra={
          <Button icon={<ReloadOutlined />} loading={busy === "reindex"} onClick={reindex}>
            全部重建
          </Button>
        }
      >
        {index && (
          <Space direction="vertical" style={{ width: "100%" }}>
            <Descriptions size="small" column={{ xs: 1, md: 4 }}>
              {Object.entries(index.versions).map(([k, n]) => (
                <Descriptions.Item key={k} label={INDEX_STATUS[k] ?? k}>
                  {n} 份
                </Descriptions.Item>
              ))}
              <Descriptions.Item label="段落">{index.chunks}</Descriptions.Item>
              <Descriptions.Item label="已建向量">{index.embedded}</Descriptions.Item>
            </Descriptions>
            {index.problems.length > 0 && (
              <Table
                rowKey={(r) => `${r.document_id}-${r.filename}`}
                size="small"
                pagination={{ pageSize: 10 }}
                dataSource={index.problems}
                columns={[
                  { title: "文件", render: (_, r) => <Link href={`/documents/${r.document_id}`}>{r.title}</Link> },
                  { title: "檔案", dataIndex: "filename" },
                  { title: "狀態", dataIndex: "status", render: (s) => <Tag color="orange">{INDEX_STATUS[s] ?? s}</Tag> },
                ]}
              />
            )}
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              掃描 PDF 會先做文字辨識再建立索引；「無文字層」代表辨識後仍沒有文字（空白頁、圖片、或文字辨識已關閉）。
            </Typography.Text>
          </Space>
        )}
      </Card>

      <Card
        title="檔案內容與文字辨識（所有文件的最新版本）"
        extra={
          <Space>
            <Button icon={<FileSearchOutlined />} loading={busy === "content-missing"} onClick={() => contentBackfill(true)}>
              補做未處理的文件
            </Button>
            <Popconfirm
              title="重新辨識全部文件？"
              description="會清掉現有內容重新抽取與辨識；文件多時要跑很久，AI 引擎會計費。"
              onConfirm={() => contentBackfill(false)}
            >
              <Button icon={<ReloadOutlined />} loading={busy === "content-all"}>
                重新辨識全部
              </Button>
            </Popconfirm>
          </Space>
        }
      >
        {contentIndex && (
          <Space direction="vertical" style={{ width: "100%" }}>
            <Descriptions size="small" column={{ xs: 1, md: 4 }}>
              {Object.entries(contentIndex.counts).map(([k, n]) => (
                <Descriptions.Item key={k} label={CONTENT_STATUS[k]?.label ?? k}>
                  {n} 份
                </Descriptions.Item>
              ))}
            </Descriptions>
            {data.config.ocr.engine === "local" && (
              <Typography.Text type={contentIndex.tesseract.installed ? "secondary" : "danger"} style={{ fontSize: 12 }}>
                {contentIndex.tesseract.installed
                  ? `${contentIndex.tesseract.version}；已安裝語言：${contentIndex.tesseract.languages.join("、")}`
                  : "伺服器沒有安裝 Tesseract，掃描檔會辨識失敗"}
              </Typography.Text>
            )}
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              新上傳或簽入的檔案會自動處理。NAS 匯入舊資料或變更辨識引擎後，按「補做未處理的文件」或「重新辨識全部」。
            </Typography.Text>
          </Space>
        )}
      </Card>

      <KnowledgeVectorCard reloadKey={data.config.embedding.enabled} />

      <Card title="AI 用量">
        {usage && (
          <Space direction="vertical" style={{ width: "100%" }}>
            <Typography.Text>
              本月合計 {usage.this_month_tokens.toLocaleString()} tokens
              {usage.monthly_token_limit > 0 && `／上限 ${usage.monthly_token_limit.toLocaleString()}`}
            </Typography.Text>
            <Table<UsageRow>
              rowKey={(r) => `${r.month}-${r.user}-${r.provider}-${r.model}`}
              size="small"
              dataSource={usage.rows}
              pagination={{ pageSize: 20 }}
              columns={[
                { title: "月份", dataIndex: "month", width: 90 },
                { title: "使用者", dataIndex: "user" },
                { title: "供應者", dataIndex: "provider" },
                { title: "模型", dataIndex: "model" },
                { title: "次數", dataIndex: "requests", width: 80 },
                { title: "送外部", dataIndex: "cloud", width: 80 },
                { title: "失敗", dataIndex: "failed", width: 70 },
                { title: "輸入 tokens", dataIndex: "input_tokens", render: (n: number) => n.toLocaleString() },
                { title: "輸出 tokens", dataIndex: "output_tokens", render: (n: number) => n.toLocaleString() },
              ]}
            />
          </Space>
        )}
      </Card>
    </Space>
  );
}
