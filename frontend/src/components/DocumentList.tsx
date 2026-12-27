"use client";

import { DownloadOutlined, FileOutlined, LockOutlined, PlusOutlined, SendOutlined } from "@ant-design/icons";
import { App, Button, Card, Checkbox, Input, Select, Space, Switch, Table, Tag, Tooltip, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import NewDocumentModal from "@/components/NewDocumentModal";
import PeriodicReviewTag from "@/components/PeriodicReviewTag";
import SubmitReviewModal from "@/components/SubmitReviewModal";
import { api, DOC_STATES, DOC_TYPES, fileUrl, versionText, type Category, type Doc, type DocType, type Project } from "@/lib/api";
import { projectFilterOptions } from "@/lib/projects";
import { canEdit, useCurrentUser } from "@/lib/session";
import DownloadButton from "@/components/DownloadButton";

const PAGE_SIZE = 20;

/** 內容搜尋的片段：關鍵字以 <mark> 標示 */
function Snippet({ text, q }: { text: string; q: string }) {
  const i = q ? text.toLowerCase().indexOf(q.toLowerCase()) : -1;
  if (i < 0) return <>{text}</>;
  return (
    <>
      {text.slice(0, i)}
      <mark>{text.slice(i, i + q.length)}</mark>
      {text.slice(i + q.length)}
    </>
  );
}

function Thumb({ doc }: { doc: Doc }) {
  const v = doc.latest_version;
  if (v?.has_thumbnail) {
    // eslint-disable-next-line @next/next/no-img-element
    return <img src={fileUrl(doc.id, v.id, "thumbnail")} alt="" style={{ width: 48, height: 48, objectFit: "contain" }} />;
  }
  return <FileOutlined style={{ fontSize: 28, color: "#bbb", width: 48, textAlign: "center" }} />;
}

interface Props {
  /** 固定文件類型（設計規範、表單範本頁使用），不顯示類型篩選 */
  fixedType?: DocType;
  title?: string;
  /** 預設只顯示已發行 */
  releasedByDefault?: boolean;
  /** 顯示「下載發行版」欄（表單範本） */
  showReleasedDownload?: boolean;
  /** 固定專案（專案詳細頁使用），不顯示專案篩選 */
  fixedProject?: number;
}

export default function DocumentList({ fixedType, title, releasedByDefault = false, showReleasedDownload = false, fixedProject }: Props) {
  const user = useCurrentUser();
  const router = useRouter();
  const params = useSearchParams();
  const mine = !fixedType && !fixedProject && params.get("mine") === "1";
  const { message } = App.useApp();

  const [q, setQ] = useState("");
  // 搜尋檔案內容（含掃描檔 OCR 出來的文字）；狀態保留在網址參數
  const [content, setContent] = useState(params.get("content") === "1");
  const [docType, setDocType] = useState<DocType | undefined>(fixedType);
  const [releasedOnly, setReleasedOnly] = useState(releasedByDefault);
  // 標題欄檢查（P23）：mismatch 不一致；issues 不一致或需留意；狀態保留在網址參數
  const tbParam = params.get("titleblock");
  const [titleblock, setTitleblock] = useState<string | undefined>(tbParam === "mismatch" || tbParam === "issues" ? tbParam : undefined);
  const [projectId, setProjectId] = useState<number | undefined>(fixedProject);
  const [page, setPage] = useState(1);
  const [data, setData] = useState<{ total: number; items: Doc[] }>({ total: 0, items: [] });
  const [loading, setLoading] = useState(false);
  const [projects, setProjects] = useState<Project[]>([]);
  const [categories, setCategories] = useState<Category[]>([]);
  const [creating, setCreating] = useState(false);
  const [selected, setSelected] = useState<Doc[]>([]);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    api<Project[]>("/api/projects").then(setProjects);
    api<Category[]>("/api/categories").then(setCategories);
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    const sp = new URLSearchParams({ offset: String((page - 1) * PAGE_SIZE), limit: String(PAGE_SIZE) });
    if (q) sp.set("q", q);
    if (q && content) sp.set("content", "true");
    if (docType) sp.set("doc_type", docType);
    if (projectId) sp.set("project_id", String(projectId));
    if (mine) sp.set("checked_out_by_me", "true");
    if (titleblock) sp.set("titleblock", titleblock);
    if (releasedOnly) {
      sp.set("released_only", "true");
      sp.set("include_obsolete", "false");
    }
    try {
      setData(await api(`/api/documents?${sp}`));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [q, content, docType, projectId, page, mine, releasedOnly, titleblock, message]);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <Card
      title={title ?? (mine ? "我簽出的文件" : "文件庫")}
      extra={
        canEdit(user) && (
          <Space>
            {selected.length > 0 && (
              <Button icon={<SendOutlined />} onClick={() => setSubmitting(true)}>
                送審選取的 {selected.length} 份
              </Button>
            )}
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreating(true)}>
              新增文件
            </Button>
          </Space>
        )
      }
    >
      <Space wrap style={{ marginBottom: 16 }}>
        <Input.Search
          placeholder={content ? "搜尋文件編號、名稱、說明、檔名與檔案內容" : "搜尋文件編號、名稱、說明、檔名"}
          allowClear
          style={{ width: 320 }}
          onSearch={(v) => {
            setPage(1);
            setQ(v);
          }}
        />
        <Checkbox
          checked={content}
          onChange={(e) => {
            const on = e.target.checked;
            setPage(1);
            setContent(on);
            const sp = new URLSearchParams(params.toString());
            if (on) sp.set("content", "1");
            else sp.delete("content");
            router.replace(`?${sp}`, { scroll: false });
          }}
        >
          搜尋檔案內容
        </Checkbox>
        {!fixedType && (
          <Select
            placeholder="類型"
            allowClear
            style={{ width: 140 }}
            value={docType}
            onChange={(v) => {
              setPage(1);
              setDocType(v);
            }}
            options={Object.entries(DOC_TYPES).map(([value, label]) => ({ value, label }))}
          />
        )}
        {!fixedProject && (
          <Select
            placeholder="專案"
            allowClear
            style={{ width: 200 }}
            value={projectId}
            onChange={(v) => {
              setPage(1);
              setProjectId(v);
            }}
            options={projectFilterOptions(projects)}
          />
        )}
        {(!fixedType || fixedType === "drawing_2d") && (
          <Select
            placeholder="標題欄檢查"
            allowClear
            style={{ width: 180 }}
            value={titleblock}
            onChange={(v) => {
              setPage(1);
              setTitleblock(v);
              const sp = new URLSearchParams(params.toString());
              if (v) sp.set("titleblock", v);
              else sp.delete("titleblock");
              router.replace(`?${sp}`, { scroll: false });
            }}
            options={[
              { value: "mismatch", label: "標題欄不一致" },
              { value: "issues", label: "標題欄不一致或需留意" },
            ]}
          />
        )}
        <Space size={6}>
          <Switch
            size="small"
            checked={releasedOnly}
            onChange={(v) => {
              setPage(1);
              setReleasedOnly(v);
            }}
          />
          只顯示已發行
        </Space>
      </Space>
      <Table<Doc>
        className="pdm-sticky"
        rowKey="id"
        loading={loading}
        rowSelection={
          canEdit(user)
            ? {
                selectedRowKeys: selected.map((d) => d.id),
                onChange: (_, rows) => setSelected(rows),
                // 只有工作中、沒被簽出的文件可以送審
                getCheckboxProps: (d) => ({ disabled: d.state !== "in_work" || !!d.checkout }),
                preserveSelectedRowKeys: true,
              }
            : undefined
        }
        dataSource={data.items}
        onRow={(doc) => ({ onClick: () => router.push(`/documents/${doc.id}`), style: { cursor: "pointer" } })}
        pagination={{ current: page, pageSize: PAGE_SIZE, total: data.total, onChange: setPage, showTotal: (t) => `共 ${t} 筆` }}
        columns={[
          { title: "", width: 64, render: (_, d) => <Thumb doc={d} /> },
          {
            title: "文件編號",
            dataIndex: "doc_number",
            width: 170,
            render: (v, d) => {
              const tb = d.latest_version?.titleblock;
              return (
                <>
                  <Link href={`/documents/${d.id}`} onClick={(e) => e.stopPropagation()}>
                    {v}
                  </Link>
                  {tb && !tb.ignored && (tb.status === "mismatch" || tb.status === "warning") && (
                    <div>
                      <Tooltip title={<div style={{ whiteSpace: "pre-line" }}>{tb.messages.join("\n")}</div>}>
                        <Tag color={tb.status === "mismatch" ? "red" : "orange"} style={{ marginTop: 4 }}>
                          {tb.status === "mismatch" ? "標題欄不一致" : "標題欄需留意"}
                        </Tag>
                      </Tooltip>
                    </div>
                  )}
                </>
              );
            },
          },
          {
            title: "名稱",
            render: (_, d) => (
              <>
                <Typography.Text strong>{d.title}</Typography.Text>
                <br />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  {d.latest_version?.filename}
                </Typography.Text>
                {d.content_hit && (
                  <Link
                    href={`/documents/${d.id}?page=${d.content_hit.page || 1}`}
                    onClick={(e) => e.stopPropagation()}
                    style={{ display: "block", fontSize: 12, color: "#595959", marginTop: 4 }}
                  >
                    {d.content_hit.page > 0 && <Tag style={{ fontSize: 11, marginRight: 6 }}>第 {d.content_hit.page} 頁</Tag>}
                    <Snippet text={d.content_hit.snippet} q={q} />
                  </Link>
                )}
              </>
            ),
          },
          ...(fixedType ? [] : [{ title: "類型", dataIndex: "doc_type", width: 110, render: (t: DocType) => DOC_TYPES[t] }]),
          { title: "專案", width: 140, render: (_, d) => d.project?.code ?? "—" },
          {
            title: "版本",
            width: 150,
            render: (_, d) => (
              <>
                {d.latest_version && versionText(d.latest_version)}
                {d.latest_released_version && d.latest_released_version.id !== d.latest_version?.id && (
                  <Typography.Text type="secondary" style={{ fontSize: 12, display: "block" }}>
                    發行版 {d.latest_released_version.revision}
                  </Typography.Text>
                )}
              </>
            ),
          },
          {
            title: "狀態",
            width: 150,
            render: (_, d) => (
              <Space size={4}>
                <Tag color={DOC_STATES[d.state].color}>{DOC_STATES[d.state].label}</Tag>
                <PeriodicReviewTag info={d.periodic_review} onlyAttention />
                {d.checkout && (
                  <Tooltip title={`${d.checkout.user.display_name} 於 ${dayjs(d.checkout.checked_out_at).format("YYYY-MM-DD HH:mm")} 簽出`}>
                    <Tag icon={<LockOutlined />} color={d.checkout.user.id === user.id ? "gold" : "red"}>
                      {d.checkout.user.display_name}
                    </Tag>
                  </Tooltip>
                )}
              </Space>
            ),
          },
          { title: "更新時間", dataIndex: "updated_at", width: 150, render: (v) => dayjs(v).format("YYYY-MM-DD HH:mm") },
          ...(showReleasedDownload
            ? [
                {
                  title: "",
                  width: 170,
                  render: (_: unknown, d: Doc) =>
                    d.latest_released_version && (
                      <DownloadButton size="small" docId={d.id} version={d.latest_released_version}>
                        下載 {d.latest_released_version.revision} 版
                      </DownloadButton>
                    ),
                },
              ]
            : []),
        ]}
      />
      <SubmitReviewModal
        open={submitting}
        onClose={() => {
          setSubmitting(false);
          setSelected([]);
        }}
        docs={selected.map((d) => ({
          id: d.id,
          doc_number: d.doc_number,
          title: d.title,
          doc_type: d.doc_type,
          version: d.latest_version ? versionText(d.latest_version) : "",
        }))}
      />
      <NewDocumentModal
        open={creating}
        defaultType={fixedType}
        projects={projects}
        categories={categories}
        onClose={() => setCreating(false)}
        onCreated={(doc) => {
          setCreating(false);
          router.push(`/documents/${doc.id}`);
        }}
      />
    </Card>
  );
}
