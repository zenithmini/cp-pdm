"use client";

import { DeleteOutlined, FileSearchOutlined, RobotOutlined, SearchOutlined, StarOutlined, TeamOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Checkbox, Col, DatePicker, Empty, Form, Input, List, Modal, Popconfirm, Row, Select, Space, Spin, Tabs, Tag, Tooltip, Typography } from "antd";
import type { Dayjs } from "dayjs";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import ManualPromptModal from "@/components/ai/ManualPromptModal";
import KnowledgeStats from "@/components/KnowledgeStats";
import KnowledgeSynonyms from "@/components/KnowledgeSynonyms";
import {
  api,
  type KnowledgeAnswer,
  type KnowledgeHit,
  type KnowledgeSaved,
  type KnowledgeSearch,
  type KnowledgeType,
  type ManualPayload,
  type Project,
} from "@/lib/api";
import { aiModeText, useAiStatus } from "@/lib/ai";
import { canEdit, useCurrentUser } from "@/lib/session";

const COLORS: Record<KnowledgeType, string> = {
  document: "blue",
  calc: "cyan",
  mech: "geekblue",
  lesson: "gold",
  quality: "red",
  ecr: "purple",
  ecn: "magenta",
  field: "volcano",
  fmea: "orange",
  proto: "lime",
  review: "green",
  cam: "#8c6d1f",
};

/** 片段中的命中詞標亮 */
function Highlight({ text, terms }: { text: string; terms: string[] }) {
  if (!text) return null;
  const ts = terms.filter((t) => t.length > 0).sort((a, b) => b.length - a.length);
  if (!ts.length) return <>{text}</>;
  const re = new RegExp(`(${ts.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "gi");
  return (
    <>
      {text.split(re).map((p, i) =>
        ts.some((t) => t.toLowerCase() === p.toLowerCase()) ? (
          <mark key={i} style={{ padding: 0, background: "#fff1b8" }}>
            {p}
          </mark>
        ) : (
          <span key={i}>{p}</span>
        ),
      )}
    </>
  );
}

/** 答案中的 [1]、[2, 3] 變成可點的出處 */
function AnswerText({ text, sources }: { text: string; sources: KnowledgeHit[] }) {
  const parts = text.split(/(\[\d+(?:\s*[,，、]\s*\d+)*\])/g);
  return (
    <Typography.Paragraph style={{ whiteSpace: "pre-wrap", fontSize: 15 }} data-testid="kb-answer">
      {parts.map((p, i) => {
        const m = p.match(/^\[(.+)\]$/);
        if (!m) return <span key={i}>{p}</span>;
        return (
          <sup key={i}>
            {m[1].split(/[,，、]/).map((x) => {
              const s = sources.find((src) => src.n === Number(x.trim()));
              return s ? (
                <Link key={x} href={s.link} title={`${s.type_label} ${s.number} ${s.title}`} style={{ marginInline: 2 }}>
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

function HitItem({ h, terms, cited, onOpen }: { h: KnowledgeHit; terms: string[]; cited?: boolean; onOpen?: () => void }) {
  return (
    <List.Item data-testid="kb-hit" data-type={h.type} data-match={h.match}>
      <List.Item.Meta
        title={
          <Space wrap size={6}>
            {h.n !== undefined && <Tag color={cited ? "purple" : "default"}>[{h.n}]</Tag>}
            <Tag color={COLORS[h.type]}>{h.type_label}</Tag>
            <Link href={h.link} onClick={onOpen}>
              {h.number && <Typography.Text strong>{h.number} </Typography.Text>}
              <Highlight text={h.title} terms={terms} />
            </Link>
            {h.status_label && <Tag>{h.status_label}</Tag>}
            {h.match === "semantic" && (
              <Tooltip title="字面不同、意思相近（向量語意比對）">
                <Tag color="purple" data-testid="kb-semantic">
                  語意相近
                </Tag>
              </Tooltip>
            )}
            {h.page ? <Tag>第 {h.page} 頁</Tag> : null}
            {h.date && (
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {h.date}
              </Typography.Text>
            )}
          </Space>
        }
        description={
          h.snippet ? (
            <Typography.Paragraph type="secondary" style={{ marginBottom: 0 }} ellipsis={{ rows: 3, expandable: true, symbol: "展開" }}>
              <Highlight text={h.snippet} terms={terms} />
            </Typography.Paragraph>
          ) : null
        }
      />
    </List.Item>
  );
}

function KnowledgePage() {
  const params = useSearchParams();
  const router = useRouter();
  const user = useCurrentUser();
  const editor = canEdit(user);
  const tab = params.get("tab") ?? "search";
  const go = (t: string, q?: string) => {
    const sp = new URLSearchParams();
    if (t !== "search") sp.set("tab", t);
    if (q) sp.set("q", q);
    router.push(`/knowledge${sp.toString() ? `?${sp}` : ""}`);
  };
  return (
    <Tabs
      activeKey={tab}
      onChange={(t) => go(t)}
      items={[
        { key: "search", label: "搜尋", children: <SearchTab /> },
        { key: "synonyms", label: <span data-testid="kb-tab-synonyms">同義詞庫</span>, children: <KnowledgeSynonyms editor={editor} /> },
        ...(editor
          ? [{ key: "stats", label: <span data-testid="kb-tab-stats">搜尋統計</span>, children: <KnowledgeStats onSearch={(q: string) => go("search", q)} /> }]
          : []),
      ]}
    />
  );
}

function SearchTab() {
  const { message } = App.useApp();
  const router = useRouter();
  const params = useSearchParams();
  const status = useAiStatus();
  const user = useCurrentUser();
  const editor = canEdit(user);
  const q0 = params.get("q") ?? "";
  const [saved, setSaved] = useState<{ shared: KnowledgeSaved[]; mine: KnowledgeSaved[] }>({ shared: [], mine: [] });
  const [saving, setSaving] = useState(false);
  const [saveForm] = Form.useForm<{ title: string; shared: boolean }>();
  const [input, setInput] = useState(q0);
  const [sources, setSources] = useState<{ key: KnowledgeType; label: string }[]>([]);
  const [types, setTypes] = useState<KnowledgeType[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectId, setProjectId] = useState<number | undefined>();
  const [openOnly, setOpenOnly] = useState(false);
  const [range, setRange] = useState<[Dayjs | null, Dayjs | null] | null>(null);
  const [data, setData] = useState<KnowledgeSearch | null>(null);
  const [all, setAll] = useState<KnowledgeSearch | null>(null); // 不分來源的筆數（標籤列用）
  const [loading, setLoading] = useState(false);
  const [answer, setAnswer] = useState<KnowledgeAnswer | null>(null);
  const [asking, setAsking] = useState(false);
  const [manual, setManual] = useState<ManualPayload | null>(null);

  useEffect(() => {
    api<{ key: KnowledgeType; label: string }[]>("/api/knowledge/sources").then(setSources).catch(() => {});
    api<Project[]>("/api/projects").then(setProjects).catch(() => {});
  }, []);
  const loadSaved = useCallback(() => {
    api<{ shared: KnowledgeSaved[]; mine: KnowledgeSaved[] }>("/api/knowledge/saved").then(setSaved).catch(() => {});
  }, []);
  useEffect(() => {
    loadSaved();
  }, [loadSaved]);
  useEffect(() => setInput(q0), [q0]);

  const common = useMemo(() => {
    const sp = new URLSearchParams({ q: q0 });
    if (projectId) sp.set("project_id", String(projectId));
    if (openOnly) sp.set("open_only", "true");
    if (range?.[0]) sp.set("date_from", range[0].format("YYYY-MM-DD"));
    if (range?.[1]) sp.set("date_to", range[1].format("YYYY-MM-DD"));
    return sp;
  }, [q0, projectId, openOnly, range]);

  const load = useCallback(async () => {
    if (!q0.trim()) {
      setData(null);
      setAll(null);
      return;
    }
    setLoading(true);
    try {
      const sp = new URLSearchParams(common);
      sp.set("limit", "100");
      const everything = await api<KnowledgeSearch>(`/api/knowledge/search?${sp}${types.length ? "&log=false" : ""}`);
      setAll(everything);
      if (types.length) {
        sp.set("types", types.join(","));
        setData(await api<KnowledgeSearch>(`/api/knowledge/search?${sp}`));
      } else setData(everything);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [common, types, q0, message]);

  useEffect(() => {
    load();
  }, [load]);
  useEffect(() => setAnswer(null), [q0]);

  function go(v: string, ts: KnowledgeType[] = types) {
    const q = v.trim();
    setTypes(ts);
    router.push(q ? `/knowledge?q=${encodeURIComponent(q)}` : "/knowledge");
  }

  function opened(h: KnowledgeHit, rank: number) {
    if (!data?.query_id) return;
    api("/api/knowledge/click", { method: "POST", json: { query_id: data.query_id, type: h.type, id: h.id, rank } }).catch(() => {});
  }

  async function saveSearch() {
    const v = await saveForm.validateFields();
    try {
      await api("/api/knowledge/saved", { method: "POST", json: { q: q0, types, title: v.title, shared: !!v.shared } });
      message.success(v.shared ? "已加入團隊常見問題" : "已收藏");
      setSaving(false);
      loadSaved();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function unsave(id: number) {
    try {
      await api(`/api/knowledge/saved/${id}`, { method: "DELETE" });
      loadSaved();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  const savedList = (title: React.ReactNode, items: KnowledgeSaved[], testid: string) =>
    items.length > 0 && (
      <Card size="small" title={title} data-testid={testid}>
        <List
          size="small"
          dataSource={items}
          renderItem={(x) => (
            <List.Item
              actions={
                x.can_delete
                  ? [
                      <Popconfirm key="d" title="刪除這筆？" onConfirm={() => unsave(x.id)}>
                        <Button type="text" size="small" icon={<DeleteOutlined />} aria-label="刪除" />
                      </Popconfirm>,
                    ]
                  : []
              }
            >
              <Space direction="vertical" size={0}>
                <Typography.Link onClick={() => go(x.q, x.types)}>{x.title}</Typography.Link>
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  {x.title !== x.q ? `搜尋「${x.q}」` : ""}
                  {x.types.length ? `（限 ${x.types.length} 種來源）` : ""}
                  {x.shared && x.owner ? ` · ${x.owner}` : ""}
                </Typography.Text>
              </Space>
            </List.Item>
          )}
        />
      </Card>
    );

  async function ask() {
    setAsking(true);
    try {
      const r = await api<KnowledgeAnswer>("/api/knowledge/ask", {
        method: "POST",
        json: { q: q0, types, project_id: projectId ?? null, open_only: openOnly },
      });
      setAnswer(r);
      if (r.manual) setManual(r.manual);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setAsking(false);
    }
  }

  const aiOff = status?.features.ask.mode === "off";
  const terms = data?.terms ?? [];
  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card
        title={
          <Space>
            <FileSearchOutlined />
            設計知識搜尋
          </Space>
        }
      >
        <Input.Search
          size="large"
          allowClear
          enterButton={<SearchOutlined />}
          placeholder="例如：蝸輪磨耗、夾緊力不足、熱變位"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onSearch={(v) => go(v)}
          data-testid="kb-input"
        />
        <Space wrap style={{ marginTop: 12 }} data-testid="kb-sources">
          {sources.map((s) => {
            const n = all?.counts[s.key] ?? 0;
            const on = types.includes(s.key);
            return (
              <Tag.CheckableTag
                key={s.key}
                checked={on}
                onChange={(c) => setTypes(c ? [...types, s.key] : types.filter((t) => t !== s.key))}
                data-testid={`kb-src-${s.key}`}
                style={{ border: "1px solid #d9d9d9", opacity: all && !n && !on ? 0.5 : 1 }}
              >
                {s.label}
                {all ? ` ${n}` : ""}
              </Tag.CheckableTag>
            );
          })}
          {types.length > 0 && (
            <Button size="small" type="link" onClick={() => setTypes([])}>
              全部來源
            </Button>
          )}
        </Space>
        <Space wrap style={{ marginTop: 12 }}>
          <Select
            allowClear
            placeholder="不限專案"
            style={{ width: 220 }}
            value={projectId}
            onChange={setProjectId}
            options={projects.map((p) => ({ value: p.id, label: `${p.code} ${p.name}` }))}
          />
          <DatePicker.RangePicker value={range} onChange={(v) => setRange(v as [Dayjs | null, Dayjs | null] | null)} placeholder={["起日", "迄日"]} />
          <Checkbox checked={openOnly} onChange={(e) => setOpenOnly(e.target.checked)}>
            只看未結案
          </Checkbox>
        </Space>
      </Card>

      {!q0.trim() ? (
        <Space direction="vertical" size={16} style={{ width: "100%" }}>
          <Row gutter={16}>
            <Col xs={24} lg={12}>
              {savedList(
                <Space>
                  <TeamOutlined />
                  團隊常見問題
                </Space>,
                saved.shared,
                "kb-shared",
              )}
            </Col>
            <Col xs={24} lg={12}>
              {savedList(
                <Space>
                  <StarOutlined />
                  我的收藏
                </Space>,
                saved.mine,
                "kb-mine",
              )}
            </Col>
          </Row>
          <Card>
            <Empty description="輸入關鍵字，一次搜尋文件、計算書、設計經驗、8D、ECR／ECN、現場回報、DFMEA、試作問題與審查待辦；例如「滾子凸輪 點蝕」「轉塔滾子 預壓」" />
          </Card>
        </Space>
      ) : (
        <Row gutter={16}>
          <Col xs={24} lg={14}>
            <Card
              title={data ? `搜尋結果（${data.total} 筆${data.total > data.results.length ? `，列出前 ${data.results.length} 筆` : ""}）` : "搜尋結果"}
              extra={
                <Button icon={<StarOutlined />} onClick={() => { saveForm.setFieldsValue({ title: q0, shared: false }); setSaving(true); }} data-testid="kb-save">
                  收藏這個搜尋
                </Button>
              }
            >
              {data && (data.expanded.length > 0 || data.semantic) && (
                <Typography.Paragraph type="secondary" style={{ fontSize: 12 }} data-testid="kb-expanded">
                  {data.expanded.length > 0 && <>也搜尋了：{data.expanded.join("、")}。</>}
                  {data.semantic && <>已加入語意相近的結果。</>}
                </Typography.Paragraph>
              )}
              {data?.semantic_error && <Alert type="warning" showIcon style={{ marginBottom: 12 }} message={`語意比對暫時無法使用，只用關鍵字：${data.semantic_error}`} />}
              <Spin spinning={loading}>
                {data && !data.results.length ? (
                  <Empty description="沒有找到，換個說法或放寬篩選條件" />
                ) : (
                  <List
                    dataSource={data?.results ?? []}
                    renderItem={(h, i) => <HitItem h={h} terms={terms} onOpen={() => opened(h, i + 1)} />}
                    data-testid="kb-results"
                  />
                )}
              </Spin>
            </Card>
          </Col>
          <Col xs={24} lg={10}>
            <Card
              title={
                <Space>
                  <RobotOutlined />
                  AI 彙整
                </Space>
              }
              extra={status && <Tag color={aiOff ? "default" : "purple"}>{aiModeText(status, "ask")}</Tag>}
            >
              {aiOff ? (
                <Alert type="info" showIcon message="AI 尚未開啟，請洽管理員在「AI 設定」的「規範問答」選擇供應者。" />
              ) : (
                <Space direction="vertical" style={{ width: "100%" }}>
                  <Typography.Text type="secondary">把最相關的 10 筆交給 AI，整理答案與類似案例，並標示出處。</Typography.Text>
                  <Button type="primary" icon={<RobotOutlined />} loading={asking} onClick={ask} disabled={!data?.total} data-testid="kb-ask">
                    AI 彙整
                  </Button>
                </Space>
              )}
              {answer && (
                <div style={{ marginTop: 16 }}>
                  {answer.manual ? (
                    <Space direction="vertical">
                      <Typography.Text>手動模式：已整理好提示與 {answer.sources.length} 筆參考資料。</Typography.Text>
                      <Button onClick={() => setManual(answer.manual!)}>開啟提示</Button>
                    </Space>
                  ) : (
                    <AnswerText text={answer.answer} sources={answer.sources} />
                  )}
                  {answer.sources.length > 0 && (
                    <List
                      size="small"
                      header={<Typography.Text type="secondary">出處</Typography.Text>}
                      dataSource={answer.sources}
                      renderItem={(h) => <HitItem h={h} terms={terms} cited={answer.cited.includes(h.n ?? -1)} />}
                    />
                  )}
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    AI 只根據上列資料整理；數值與對策請回原始資料確認。
                  </Typography.Text>
                </div>
              )}
            </Card>
          </Col>
        </Row>
      )}
      <ManualPromptModal payload={manual} onClose={() => setManual(null)} />
      <Modal open={saving} title="收藏這個搜尋" okText="收藏" onOk={saveSearch} onCancel={() => setSaving(false)} destroyOnClose>
        <Form form={saveForm} layout="vertical">
          <Form.Item name="title" label="名稱" extra="例如：轉塔滾子預壓怎麼調">
            <Input maxLength={200} data-testid="kb-save-title" />
          </Form.Item>
          {editor && (
            <Form.Item name="shared" valuePropName="checked">
              <Checkbox data-testid="kb-save-shared">設為團隊常見問題（大家打開知識搜尋時都看得到）</Checkbox>
            </Form.Item>
          )}
        </Form>
      </Modal>
    </Space>
  );
}

export default function Page() {
  return (
    <Suspense>
      <KnowledgePage />
    </Suspense>
  );
}
