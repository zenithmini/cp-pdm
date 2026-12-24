"use client";

import {
  DeleteOutlined,
  DownOutlined,
  EditOutlined,
  FilePdfOutlined,
  PictureOutlined,
  PlusOutlined,
  ReloadOutlined,
  RollbackOutlined,
} from "@ant-design/icons";
import {
  Alert,
  App,
  Badge,
  Button,
  Card,
  Col,
  Drawer,
  Dropdown,
  Empty,
  Form,
  Input,
  InputNumber,
  Modal,
  Progress,
  Row,
  Segmented,
  Select,
  Space,
  Switch,
  Table,
  Tabs,
  Tag,
  Typography,
} from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import HelpMarkdown from "@/components/HelpMarkdown";
import { api, apiForm, type HelpArticle, type HelpArticleRow, type HelpList, type HelpStats, ROLES } from "@/lib/api";
import { PasteZone } from "@/lib/feedback";
import { useCurrentUser } from "@/lib/session";

type Draft = {
  id?: number;
  slug: string;
  title: string;
  category: string;
  audience: string[];
  paths: string;
  sort: number;
  published: boolean;
  body: string;
};

function Editor({
  init,
  meta,
  onClose,
  onSaved,
}: {
  init: Draft;
  meta: HelpList;
  onClose: () => void;
  onSaved: (a: HelpArticle) => void;
}) {
  const { message } = App.useApp();
  const [d, setD] = useState<Draft>(init);
  const [busy, setBusy] = useState(false);
  const ref = useRef<HTMLTextAreaElement | null>(null);
  const set = (p: Partial<Draft>) => setD((cur) => ({ ...cur, ...p }));

  const insert = (text: string) => {
    const el = ref.current;
    const pos = el ? el.selectionStart : d.body.length;
    const body = d.body.slice(0, pos) + text + d.body.slice(pos);
    set({ body });
  };

  const upload = async (files: File[]) => {
    for (const f of files) {
      if (!f.type.startsWith("image/")) {
        message.warning("只能插入圖片");
        continue;
      }
      const fd = new FormData();
      fd.append("file", f, f.name);
      try {
        const r = await apiForm<{ id: number; name: string; url: string }>("/api/help/images", fd);
        insert(`\n![${r.name.replace(/\.[a-z]+$/i, "")}](${r.url})\n`);
      } catch (e) {
        message.error((e as Error).message);
      }
    }
  };

  const save = async () => {
    const json = {
      title: d.title,
      category: d.category,
      audience: d.audience,
      paths: d.paths.split(/[\s,，]+/).filter(Boolean),
      sort: d.sort,
      published: d.published,
      body: d.body,
    };
    setBusy(true);
    try {
      const a = d.id
        ? await api<HelpArticle>(`/api/help/articles/${d.id}`, { method: "PUT", json })
        : await api<HelpArticle>("/api/help", { method: "POST", json: { ...json, slug: d.slug } });
      message.success("已儲存");
      onSaved(a);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Drawer
      open
      width="90%"
      title={d.id ? `編輯說明：${init.title}` : "新增說明文章"}
      onClose={onClose}
      extra={
        <Button type="primary" loading={busy} onClick={save} data-testid="help-save">
          儲存
        </Button>
      }
    >
      <Row gutter={12}>
        <Col span={6}>
          <Form layout="vertical" size="small">
            {!d.id && (
              <Form.Item label="代號（網址用，小寫英文與連字號）" required>
                <Input value={d.slug} onChange={(e) => set({ slug: e.target.value })} placeholder="例如 cnc-drawing-rules" />
              </Form.Item>
            )}
            <Form.Item label="標題" required>
              <Input value={d.title} onChange={(e) => set({ title: e.target.value })} data-testid="help-title" />
            </Form.Item>
            <Form.Item label="分類">
              <Select
                value={d.category}
                onChange={(v) => set({ category: v })}
                options={Object.entries(meta.categories).map(([value, label]) => ({ value, label }))}
              />
            </Form.Item>
            <Form.Item label="對象">
              <Select
                mode="multiple"
                value={d.audience}
                onChange={(v) => set({ audience: v })}
                options={Object.entries(meta.audiences).map(([value, label]) => ({ value, label }))}
              />
            </Form.Item>
            <Form.Item label="對應頁面（頁首「這頁怎麼用」會開這篇）" extra="例如 /numbers；/documents/ 表示文件詳細頁。多個用空白分隔">
              <Input value={d.paths} onChange={(e) => set({ paths: e.target.value })} />
            </Form.Item>
            <Form.Item label="排序（小的在前）">
              <InputNumber value={d.sort} onChange={(v) => set({ sort: Number(v ?? 0) })} style={{ width: "100%" }} />
            </Form.Item>
            <Form.Item label="發布">
              <Switch checked={d.published} onChange={(v) => set({ published: v })} />
            </Form.Item>
          </Form>
        </Col>
        <Col span={9}>
          <Space style={{ marginBottom: 8 }}>
            <Typography.Text strong>內容（Markdown）</Typography.Text>
            <label style={{ color: "var(--cp-accent)", cursor: "pointer" }}>
              <PictureOutlined /> 插入圖片
              <input
                type="file"
                accept="image/png,image/jpeg,image/gif,image/webp"
                multiple
                style={{ display: "none" }}
                onChange={(e) => {
                  upload(Array.from(e.target.files ?? []));
                  e.target.value = "";
                }}
              />
            </label>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              可直接 Ctrl+V 貼上截圖
            </Typography.Text>
          </Space>
          <PasteZone onFiles={(fs) => upload(fs.map((f) => f.file))} onError={(m) => message.warning(m)}>
            <Input.TextArea
              ref={(x) => {
                ref.current = x?.resizableTextArea?.textArea ?? null;
              }}
              value={d.body}
              onChange={(e) => set({ body: e.target.value })}
              style={{ fontFamily: "monospace", fontSize: 13, height: "calc(100vh - 190px)" }}
              data-testid="help-body"
            />
          </PasteZone>
        </Col>
        <Col span={9}>
          <Typography.Text strong>預覽</Typography.Text>
          <Card size="small" style={{ marginTop: 8, height: "calc(100vh - 190px)", overflow: "auto" }} data-testid="help-preview">
            <Typography.Title level={4} style={{ marginTop: 0 }}>
              {d.title}
            </Typography.Title>
            <HelpMarkdown body={d.body} />
          </Card>
        </Col>
      </Row>
    </Drawer>
  );
}

function StatsTab() {
  const [s, setS] = useState<HelpStats | null>(null);
  const { message } = App.useApp();
  useEffect(() => {
    api<HelpStats>("/api/help/stats").then(setS).catch((e) => message.error(e.message));
  }, [message]);
  if (!s) return <Card loading />;
  return (
    <Row gutter={16}>
      <Col xs={24} lg={13}>
        <Card size="small" title="同仁閱讀進度（該讀＝對象符合的已發布文章）">
          <Table
            rowKey="id"
            size="small"
            pagination={{ pageSize: 20, hideOnSinglePage: true }}
            dataSource={s.users}
            data-testid="help-stats-users"
            tableLayout="fixed"
            columns={[
              { title: "同仁", dataIndex: "name", width: 110, ellipsis: true },
              {
                title: "角色",
                width: 130,
                render: (_, u) => (
                  <Space size={4}>
                    {ROLES[u.role]}
                    {u.approver && <Tag>審核者</Tag>}
                  </Space>
                ),
              },
              {
                title: "已讀",
                width: 150,
                render: (_, u) => (
                  <Progress
                    size="small"
                    percent={u.required ? Math.round((u.read / u.required) * 100) : 100}
                    format={() => `${u.read}/${u.required}`}
                  />
                ),
              },
              {
                title: "未讀",
                ellipsis: true,
                render: (_, u) => (
                  <Typography.Text type="secondary" style={{ fontSize: 12 }} ellipsis={{ tooltip: u.unread.map((x) => x.title).join("、") }}>
                    {u.unread.map((x) => x.title).join("、") || "—"}
                  </Typography.Text>
                ),
              },
            ]}
          />
        </Card>
      </Col>
      <Col xs={24} lg={11}>
        <Card size="small" title="各篇讀過人數">
          <Table
            rowKey="id"
            size="small"
            pagination={{ pageSize: 20, hideOnSinglePage: true }}
            dataSource={s.articles}
            data-testid="help-stats-articles"
            columns={[
              { title: "分類", dataIndex: "category_label", width: 100 },
              { title: "文章", dataIndex: "title", render: (v, a) => <Link href={`/help?a=${a.slug}`}>{v}</Link> },
              { title: "讀過", dataIndex: "readers", width: 70 },
            ]}
          />
        </Card>
      </Col>
    </Row>
  );
}

export default function HelpPage() {
  const user = useCurrentUser();
  const isAdmin = user.role === "admin";
  const { message, modal } = App.useApp();
  const router = useRouter();
  const params = useSearchParams();
  const slug = params.get("a");
  const [scope, setScope] = useState<"mine" | "all">(isAdmin ? "all" : "mine");
  const [q, setQ] = useState("");
  const [list, setList] = useState<HelpList | null>(null);
  const [article, setArticle] = useState<HelpArticle | null>(null);
  const [full, setFull] = useState<HelpArticle | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [tab, setTab] = useState("read");
  const [busy, setBusy] = useState(false);

  const loadList = useCallback(() => {
    const sp = new URLSearchParams({ scope });
    if (q.trim()) sp.set("q", q.trim());
    api<HelpList>(`/api/help?${sp}`)
      .then(setList)
      .catch((e) => message.error(e.message));
  }, [scope, q, message]);
  useEffect(loadList, [loadList]);

  const open = useCallback(
    (s: string | null) => {
      router.replace(s ? `/help?a=${s}` : "/help");
    },
    [router],
  );

  useEffect(() => {
    if (!slug) {
      setArticle(null);
      return;
    }
    api<HelpArticle>(`/api/help/${slug}`)
      .then((a) => {
        setArticle(a);
        setList((cur) => cur && { ...cur, items: cur.items.map((x) => (x.slug === a.slug ? { ...x, read: true } : x)) });
      })
      .catch((e) => message.error(e.message));
  }, [slug, message]);

  useEffect(() => {
    if (isAdmin && article) api<HelpArticle>(`/api/help/articles/${article.id}`).then(setFull).catch(() => undefined);
    else setFull(null);
  }, [isAdmin, article]);

  const groups = useMemo(() => {
    if (!list) return [];
    return Object.entries(list.categories)
      .map(([key, label]) => ({ key, label, items: list.items.filter((a) => a.category === key) }))
      .filter((g) => g.items.length);
  }, [list]);

  // 沒指定文章時開第一篇未讀（或第一篇）
  useEffect(() => {
    if (!slug && list && list.items.length && !q) {
      const first = list.items.find((a) => !a.read && a.published) ?? list.items[0];
      router.replace(`/help?a=${first.slug}`);
    }
  }, [slug, list, q, router]);

  const loadDefaults = async () => {
    setBusy(true);
    try {
      const r = await api<{ added: number; updated: number; kept: number }>("/api/help/defaults", { method: "POST" });
      message.success(`新增 ${r.added} 篇、更新 ${r.updated} 篇${r.kept ? `；${r.kept} 篇改過的文章保留，有新版預設內容可比較` : ""}`);
      loadList();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const toDraft = (a: HelpArticle): Draft => ({
    id: a.id,
    slug: a.slug,
    title: a.title,
    category: a.category,
    audience: a.audience,
    paths: a.paths.join(" "),
    sort: a.sort,
    published: a.published,
    body: a.body,
  });

  const reset = () =>
    full &&
    modal.confirm({
      title: "還原成預設內容？",
      content: "你對這篇做的修改會被系統內建的內容取代。",
      okText: "還原",
      onOk: async () => {
        const a = await api<HelpArticle>(`/api/help/articles/${full.id}/reset`, { method: "POST" });
        setFull(a);
        setArticle({ ...a, read: true });
        loadList();
      },
    });

  const compare = () =>
    full?.default &&
    Modal.info({
      title: "比較預設內容",
      width: 1100,
      content: (
        <Row gutter={16} style={{ maxHeight: "65vh", overflow: "auto" }}>
          <Col span={12}>
            <Typography.Text strong>目前內容</Typography.Text>
            <HelpMarkdown body={full.body} />
          </Col>
          <Col span={12}>
            <Typography.Text strong>預設內容（系統新版）</Typography.Text>
            <HelpMarkdown body={full.default.body} />
          </Col>
        </Row>
      ),
    });

  const remove = () =>
    full &&
    modal.confirm({
      title: `刪除「${full.title}」？`,
      okButtonProps: { danger: true },
      okText: "刪除",
      onOk: async () => {
        await api(`/api/help/articles/${full.id}`, { method: "DELETE" });
        open(null);
        loadList();
      },
    });

  const reader = (
    <Row gutter={16}>
      <Col xs={24} md={7} xl={6}>
        <Card size="small" bodyStyle={{ padding: 12 }}>
          <Space direction="vertical" style={{ width: "100%" }}>
            <Input.Search allowClear placeholder="搜尋說明" onSearch={setQ} data-testid="help-search" />
            <Segmented
              block
              value={scope}
              onChange={(v) => setScope(v as "mine" | "all")}
              options={[
                { value: "mine", label: "給我的" },
                { value: "all", label: "全部" },
              ]}
            />
            {list && !list.items.length && (
              <Empty
                image={Empty.PRESENTED_IMAGE_SIMPLE}
                description={q ? "找不到符合的說明" : isAdmin ? "還沒有文章，請按「載入預設文章」" : "還沒有說明文章"}
              />
            )}
            <div data-testid="help-toc">
              {groups.map((g) => (
                <div key={g.key} style={{ marginBottom: 10 }}>
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    {g.label}
                  </Typography.Text>
                  {g.items.map((a) => (
                    <div
                      key={a.slug}
                      onClick={() => open(a.slug)}
                      data-testid={`help-toc-${a.slug}`}
                      style={{
                        padding: "4px 8px",
                        borderRadius: 6,
                        cursor: "pointer",
                        background: a.slug === slug ? "var(--cp-tint)" : undefined,
                        color: a.slug === slug ? "var(--cp-accent)" : undefined,
                        display: "flex",
                        justifyContent: "space-between",
                        gap: 6,
                      }}
                    >
                      <span style={{ opacity: a.published ? 1 : 0.5 }}>{a.title}</span>
                      {!a.read && <Badge status="processing" data-testid={`help-unread-${a.slug}`} />}
                    </div>
                  ))}
                </div>
              ))}
            </div>
          </Space>
        </Card>
      </Col>
      <Col xs={24} md={17} xl={18}>
        {article ? (
          <Card
            data-testid="help-article"
            title={
              <Space>
                {article.title}
                <Tag>{article.category_label}</Tag>
                {!article.published && <Tag color="orange">未發布</Tag>}
              </Space>
            }
            extra={
              isAdmin &&
              full && (
                <Space>
                  {full.default_newer && (
                    <Button size="small" onClick={compare}>
                      比較預設內容
                    </Button>
                  )}
                  {full.builtin && full.edited && (
                    <Button size="small" icon={<RollbackOutlined />} onClick={reset}>
                      還原預設內容
                    </Button>
                  )}
                  {!full.builtin && (
                    <Button size="small" danger icon={<DeleteOutlined />} onClick={remove}>
                      刪除
                    </Button>
                  )}
                  <Button size="small" type="primary" icon={<EditOutlined />} onClick={() => setDraft(toDraft(full))} data-testid="help-edit">
                    編輯
                  </Button>
                </Space>
              )
            }
          >
            {isAdmin && full?.default_newer && (
              <Alert type="info" showIcon style={{ marginBottom: 16 }} message="系統有這篇的新版預設內容；你改過這篇，所以沒有自動更新。可以按「比較預設內容」再決定是否還原。" />
            )}
            <HelpMarkdown body={article.body} />
            <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginTop: 24, marginBottom: 0 }}>
              {article.paths.filter((p) => !p.endsWith("/")).length > 0 && (
                <>
                  對應頁面：
                  {article.paths
                    .filter((p) => !p.endsWith("/"))
                    .map((p) => (
                      <Link key={p} href={p} style={{ marginRight: 8 }}>
                        {p}
                      </Link>
                    ))}
                  ・
                </>
              )}
              更新：{dayjs(article.updated_at).format("YYYY-MM-DD")}
              {article.updated_by ? ` ${article.updated_by}` : ""}
            </Typography.Paragraph>
          </Card>
        ) : (
          <Card>
            <Empty description="從左側選一篇說明" />
          </Card>
        )}
      </Col>
    </Row>
  );

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Space style={{ width: "100%", justifyContent: "space-between" }}>
        <Space direction="vertical" size={0}>
          <Typography.Title level={4} style={{ margin: 0 }}>
            說明中心
          </Typography.Title>
          <Typography.Text type="secondary">
            操作教學。任何頁面右上角按 <QuestionMark /> 可以直接看「這頁怎麼用」；找不到答案請按右下角「意見回報」。
          </Typography.Text>
        </Space>
        <Space wrap>
          <Dropdown
            menu={{
              items: [
                { key: "pdf", label: <a href="/api/help/manual.pdf" data-testid="manual-pdf">使用說明書（PDF）</a> },
                { key: "docx", label: <a href="/api/help/manual.docx" data-testid="manual-docx">使用說明書（Word）</a> },
                ...(isAdmin
                  ? [
                      { type: "divider" as const },
                      { key: "ipdf", label: <a href="/api/help/install-guide.pdf" data-testid="install-pdf">安裝步驟說明書（PDF）</a> },
                      { key: "idocx", label: <a href="/api/help/install-guide.docx" data-testid="install-docx">安裝步驟說明書（Word）</a> },
                    ]
                  : []),
              ],
            }}
          >
            <Button icon={<FilePdfOutlined />} data-testid="manual-download">
              下載說明書 <DownOutlined />
            </Button>
          </Dropdown>
        {isAdmin && (
          <>
            <Button icon={<ReloadOutlined />} loading={busy} onClick={loadDefaults} data-testid="help-defaults">
              載入預設文章
            </Button>
            <Button
              icon={<PlusOutlined />}
              onClick={() =>
                setDraft({ slug: "", title: "", category: "flow", audience: ["all"], paths: "", sort: 1000, published: true, body: "" })
              }
            >
              新增文章
            </Button>
          </>
        )}
        </Space>
      </Space>
      {isAdmin ? (
        <Tabs
          activeKey={tab}
          onChange={setTab}
          items={[
            { key: "read", label: "文章", children: reader },
            { key: "stats", label: "閱讀情形", children: tab === "stats" ? <StatsTab /> : null },
          ]}
        />
      ) : (
        reader
      )}
      {draft && list && (
        <Editor
          init={draft}
          meta={list}
          onClose={() => setDraft(null)}
          onSaved={(a) => {
            setDraft(null);
            setFull(a);
            setArticle({ ...a, read: true });
            loadList();
            if (a.slug !== slug) open(a.slug);
          }}
        />
      )}
    </Space>
  );
}

function QuestionMark() {
  return (
    <span
      style={{
        display: "inline-flex",
        width: 16,
        height: 16,
        borderRadius: 8,
        border: "1px solid currentColor",
        alignItems: "center",
        justifyContent: "center",
        fontSize: 11,
        lineHeight: 1,
      }}
    >
      ?
    </span>
  );
}
