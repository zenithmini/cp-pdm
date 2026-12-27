"use client";

import { CheckCircleFilled, ExclamationCircleFilled, FilePdfOutlined, SearchOutlined } from "@ant-design/icons";
import { Alert, App, Button, Checkbox, Drawer, Dropdown, Form, Grid, Input, Segmented, Select, Space, Spin, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import DocPicker from "@/components/DocPicker";
import { api, authUrl, formatSize } from "@/lib/api";
import type { LegacyPdf, LegacyPdfs, PdfAction } from "@/lib/legacy";

const FLAG_COLOR: Record<string, string> = { same_file: "purple", same_standard: "purple", editions: "blue", scan: "orange", missing: "red" };
type View = "todo" | "flag" | "done" | "all";
type Values = Pick<LegacyPdf, "action" | "title" | "doc_type" | "standard_no" | "edition" | "maker" | "document_id" | "obsolete">;

const needsDoc = (a: PdfAction | undefined) => a === "revision" || a === "existing";
const okRow = (p: LegacyPdf) => p.result === "done" || (p.confirmed && !p.problem);

function Preview({ url, alt }: { url: string; alt: string }) {
  const [state, setState] = useState<"loading" | "ok" | "bad">("loading");
  return (
    <div style={{ textAlign: "center", background: "#f5f5f5", minHeight: 240, padding: 8 }}>
      {state === "loading" && <Spin style={{ marginTop: 100 }} />}
      {state === "bad" ? (
        <Typography.Text type="secondary">這份 PDF 無法產生預覽</Typography.Text>
      ) : (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={url} alt={alt} style={{ maxWidth: "100%", maxHeight: "62vh", display: state === "ok" ? "inline" : "none", border: "1px solid #ddd" }}
          onLoad={() => setState("ok")} onError={() => setState("bad")} />
      )}
    </div>
  );
}

/** 逐份確認：左邊首頁、右邊欄位，確認後自動跳到下一份。 */
function Editor({ row, meta, base, locked, onSave, onReset, onClose, left }: {
  row: LegacyPdf | null;
  meta: LegacyPdfs;
  base: string;
  locked: boolean;
  onSave: (v: Values, next: boolean) => Promise<boolean>;
  onReset: () => void;
  onClose: () => void;
  left: number;
}) {
  const wide = Grid.useBreakpoint().md;
  const [form] = Form.useForm<Values>();
  const [saving, setSaving] = useState(false);
  const v = Form.useWatch([], form) as Partial<Values> | undefined;
  useEffect(() => {
    if (row) form.setFieldsValue(row);
  }, [row, form]);
  if (!row) return null;
  const file = `${base}/pdfs/${encodeURIComponent(row.legacy_id)}`;
  const missing = row.flags.includes("missing");
  const readOnly = locked || row.result === "done" || missing;
  const picked = row.document ?? row.match;

  async function save(next: boolean) {
    const x = await form.validateFields().catch(() => null);
    if (!x) return;
    setSaving(true);
    await onSave({ ...row!, ...form.getFieldsValue(true) }, next);
    setSaving(false);
  }

  return (
    <Drawer
      open
      onClose={onClose}
      width={wide ? 980 : "100%"}
      title={row.filename}
      extra={!missing && <a href={authUrl(`${file}/file`)} target="_blank" rel="noreferrer"><FilePdfOutlined /> 開啟原檔</a>}
      footer={
        readOnly ? null : (
          <Space wrap>
            <Button type="primary" loading={saving} onClick={() => save(true)} data-testid="legacy-pdf-next">
              {left > (row.confirmed ? 0 : 1) ? "確認並看下一份" : "確認"}
            </Button>
            {row.confirmed && <Button onClick={onReset}>改回系統建議</Button>}
            <Typography.Text type="secondary">還有 {left} 份待確認</Typography.Text>
          </Space>
        )
      }
      data-testid="legacy-pdf-editor"
    >
      <div style={{ display: "grid", gridTemplateColumns: wide ? "minmax(0, 1fr) 380px" : "1fr", gap: 16 }}>
        {missing ? <Alert type="warning" showIcon message="備份裡沒有這個檔案，不能匯入" /> : <Preview key={row.legacy_id} url={authUrl(`${file}/preview`)} alt={`${row.filename} 首頁`} />}
        <div>
          <Space direction="vertical" size={8} style={{ width: "100%", marginBottom: 12 }}>
            <Typography.Text type="secondary">
              舊系統：{row.old_title}・{row.category}・{row.status}・{row.pages ?? "?"} 頁・{formatSize(row.size)}
            </Typography.Text>
            <Space wrap size={4}>
              {row.flags.map((f) => <Tag key={f} color={FLAG_COLOR[f]}>{meta.flags[f] ?? f}</Tag>)}
            </Space>
            {row.match && (
              <Typography.Text>
                PDM 現有：
                <Link href={`/documents/${row.match.id}`} target="_blank">
                  {row.match.number} {row.match.title}
                </Link>
                {row.match.edition ? `（${row.match.edition}）` : ""}
              </Typography.Text>
            )}
            {row.problem && <Alert type="error" showIcon message={row.problem} />}
            {row.error && <Alert type="error" showIcon message={`沒有匯入成功：${row.error}`} />}
            {row.result === "done" && row.target_id && <Alert type="success" showIcon message={<>已匯入，<Link href={`/documents/${row.target_id}`}>開啟文件</Link></>} />}
          </Space>
          <Form form={form} layout="vertical" disabled={readOnly} requiredMark={false}>
            <Form.Item name="action" label="處理方式">
              <Select options={Object.entries(meta.actions).map(([value, label]) => ({ value, label }))} data-testid="legacy-pdf-action" />
            </Form.Item>
            {needsDoc(v?.action) && (
              <Form.Item
                name="document_id"
                label={v?.action === "revision" ? "加到哪一份文件" : "使用哪一份文件"}
                rules={[{ required: true, message: "請選擇 PDM 的文件" }]}
                getValueProps={(x) => ({ value: x ? [x] : [] })}
                getValueFromEvent={(ids: number[]) => ids[ids.length - 1] ?? null}
              >
                <DocPicker key={row.legacy_id} initial={picked ? [{ id: picked.id, doc_number: picked.number, title: picked.title } as never] : []} />
              </Form.Item>
            )}
            {(v?.action === "import" || v?.action === "revision") && (
              <>
                {v.action === "import" && (
                  <Form.Item name="title" label="名稱" rules={[{ required: true, whitespace: true, message: "請填名稱" }]}>
                    <Input maxLength={255} />
                  </Form.Item>
                )}
                <Form.Item name="doc_type" label="分類">
                  <Segmented block options={Object.entries(meta.types).map(([value, label]) => ({ value, label }))} />
                </Form.Item>
                {v.doc_type === "standard" && (
                  <Form.Item name="standard_no" label="標準編號" extra="不含年版，例如 ISO 230-2、JIS B 0401-1">
                    <Input maxLength={100} />
                  </Form.Item>
                )}
                <Form.Item name="edition" label="年版">
                  <Input maxLength={40} placeholder="例如 2014" />
                </Form.Item>
                {v.doc_type === "catalog" && (
                  <Form.Item name="maker" label="廠牌">
                    <Input maxLength={100} />
                  </Form.Item>
                )}
                {v.action === "import" && (
                  <Form.Item name="obsolete" valuePropName="checked" extra="作廢的文件仍可查看，但搜尋預設不顯示，AI 助理也不會引用">
                    <Checkbox>這是舊年版，匯入後標為作廢</Checkbox>
                  </Form.Item>
                )}
              </>
            )}
          </Form>
        </div>
      </div>
    </Drawer>
  );
}

/** 第三步：PDF 整理。每份都要確認過才匯入；沒確認的不擋住專案與工作。 */
export default function PdfStep({ id, locked, imported, onChanged }: { id: number; locked: boolean; imported: boolean; onChanged: () => void }) {
  const { message } = App.useApp();
  const wide = Grid.useBreakpoint().lg;
  const base = `/api/legacy/imports/${id}`;
  const [data, setData] = useState<LegacyPdfs | null>(null);
  const [view, setView] = useState<View>("todo");
  const [q, setQ] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [openId, setOpenId] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const load = useCallback(() => {
    api<LegacyPdfs>(`${base}/pdfs`).then(setData).catch((e) => message.error(e.message));
  }, [base, message]);
  useEffect(load, [load]);

  const items = useMemo(() => data?.items ?? [], [data]);
  const todo = items.filter((p) => !okRow(p) && !p.flags.includes("missing"));
  const rows = items.filter(
    (p) =>
      (view === "all" || (view === "todo" ? todo.includes(p) : view === "done" ? okRow(p) : p.flags.length > 0)) &&
      (!q || `${p.filename} ${p.title} ${p.standard_no} ${p.maker} ${p.old_title}`.toLowerCase().includes(q.toLowerCase())),
  );

  async function put(ids: string[], change: Partial<Values> = {}, reset = false) {
    setSaving(true);
    try {
      setData(await api<LegacyPdfs>(`${base}/pdfs`, { method: "PUT", json: { ids, data: change, reset } }));
      onChanged();
      return true;
    } catch (e) {
      message.error((e as Error).message);
      return false;
    } finally {
      setSaving(false);
    }
  }
  const bulk = async (change: Partial<Values>) => {
    const n = picked.length;
    if (await put(picked, change)) {
      setPicked([]);
      message.success(`已確認 ${n} 份`);
    }
  };

  if (!data) return <Table loading columns={[]} />;
  if (!items.length) return <Alert type="info" showIcon message="備份裡沒有知識庫 PDF" />;
  const row = items.find((p) => p.legacy_id === openId) ?? null;
  const label = (p: LegacyPdf) =>
    p.result === "done" ? (
      <Tag color="green">已匯入</Tag>
    ) : p.result === "error" ? (
      <Tag color="red">失敗</Tag>
    ) : p.problem ? (
      <Typography.Text type="danger"><ExclamationCircleFilled /> {p.problem}</Typography.Text>
    ) : p.confirmed ? (
      <Typography.Text type="success"><CheckCircleFilled /> 已確認</Typography.Text>
    ) : (
      <Tag>待確認</Tag>
    );
  const plan = (p: LegacyPdf) => (
    <Space direction="vertical" size={0}>
      <span>
        {data.actions[p.action]}
        {p.action === "import" && p.obsolete ? "（舊年版，標為作廢）" : ""}
      </span>
      {needsDoc(p.action) && p.document && (
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          {p.document.number} {p.document.title}
        </Typography.Text>
      )}
    </Space>
  );
  const detail = (p: LegacyPdf) => [p.standard_no, p.edition, p.maker].filter(Boolean).join("・") || "—";
  const flags = (p: LegacyPdf) => <Space size={4} wrap>{p.flags.map((f) => <Tag key={f} color={FLAG_COLOR[f]} style={{ marginInlineEnd: 0 }}>{data.flags[f] ?? f}</Tag>)}</Space>;

  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }} data-testid="legacy-pdfs">
      <Typography.Text type="secondary">
        系統從檔名與前兩頁文字找出名稱、分類、標準編號與年版，請逐份或一次多份確認。沒有使用 AI，內容不會外送。沒確認的不匯入，之後可以再補。
      </Typography.Text>
      {imported && todo.length > 0 && <Alert type="info" showIcon message={`還有 ${todo.length} 份待確認；確認後到「總檢查與匯入」按「補匯入」`} />}
      <Space wrap>
        <Segmented<View>
          value={view}
          onChange={(x) => { setView(x); setPicked([]); }}
          options={[
            { value: "todo", label: `待確認 ${todo.length}` },
            { value: "flag", label: `有標記 ${items.filter((p) => p.flags.length).length}` },
            { value: "done", label: `已確認 ${items.filter(okRow).length}` },
            { value: "all", label: `全部 ${items.length}` },
          ]}
        />
        <Input allowClear prefix={<SearchOutlined />} placeholder="檔名、名稱、標準編號" value={q} onChange={(e) => setQ(e.target.value)} style={{ width: 220 }} />
      </Space>
      {!locked && (
        <Space wrap>
          <Button type="primary" disabled={!picked.length} loading={saving} onClick={() => bulk({})} data-testid="legacy-pdf-confirm">
            照建議確認 {picked.length} 份
          </Button>
          <Dropdown
            disabled={!picked.length}
            menu={{
              items: [
                ...Object.entries(data.types).map(([k, name]) => ({ key: k, label: `分類改為「${name}」並確認` })),
                { type: "divider" as const },
                { key: "skip", label: "不匯入" },
              ],
              onClick: ({ key }) => bulk(key === "skip" ? { action: "skip" } : { doc_type: key as Values["doc_type"] }),
            }}
          >
            <Button disabled={!picked.length}>其他處理</Button>
          </Dropdown>
        </Space>
      )}
      <Table<LegacyPdf>
        rowKey="legacy_id"
        size="small"
        dataSource={rows}
        loading={saving}
        locale={{ emptyText: view === "todo" ? "全部確認完了" : "沒有符合的 PDF" }}
        pagination={{ defaultPageSize: 50, showSizeChanger: true, pageSizeOptions: [50, 100, 300], hideOnSinglePage: rows.length <= 50 }}
        rowSelection={
          locked ? undefined : {
            selectedRowKeys: picked,
            onChange: (k) => setPicked(k as string[]),
            getCheckboxProps: (p) => ({ disabled: p.result === "done" || p.flags.includes("missing") }),
          }
        }
        onRow={(p) => ({ onClick: () => setOpenId(p.legacy_id), style: { cursor: "pointer" } })}
        columns={
          wide
            ? [
                {
                  title: "PDF",
                  render: (_, p) => (
                    <Space direction="vertical" size={0}>
                      <a>{p.title}</a>
                      <Typography.Text type="secondary" style={{ fontSize: 12 }}>{p.filename}</Typography.Text>
                    </Space>
                  ),
                },
                {
                  title: "分類",
                  width: 170,
                  render: (_, p) => (
                    <Space direction="vertical" size={0}>
                      {data.types[p.doc_type]}
                      {detail(p) !== "—" && <Typography.Text type="secondary" style={{ fontSize: 12 }}>{detail(p)}</Typography.Text>}
                    </Space>
                  ),
                },
                { title: "舊分類", width: 100, dataIndex: "category" },
                { title: "標記", width: 170, render: (_, p) => flags(p) },
                { title: "處理方式", width: 170, render: (_, p) => plan(p) },
                { title: "狀態", width: 120, render: (_, p) => label(p) },
              ]
            : [
                {
                  title: "PDF",
                  render: (_, p) => (
                    <Space direction="vertical" size={2}>
                      <a>{p.title}</a>
                      <Typography.Text type="secondary">{[data.types[p.doc_type], detail(p)].filter((x) => x !== "—").join("・")}</Typography.Text>
                      {flags(p)}
                      {plan(p)}
                      {label(p)}
                    </Space>
                  ),
                },
              ]
        }
      />
      {row && (
        <Editor
          row={row}
          meta={data}
          base={base}
          locked={locked}
          left={todo.length}
          onClose={() => setOpenId(null)}
          onReset={() => put([row.legacy_id], {}, true)}
          onSave={async (v, next) => {
            const { action, title, doc_type, standard_no, edition, maker, document_id, obsolete } = v;
            const ok = await put([row.legacy_id], { action, title, doc_type, standard_no, edition, maker, document_id, obsolete });
            if (ok && next) {
              const at = todo.findIndex((p) => p.legacy_id === row.legacy_id);
              const more = [...todo.slice(at + 1), ...todo.slice(0, Math.max(at, 0))].find((p) => p.legacy_id !== row.legacy_id);
              setOpenId(more?.legacy_id ?? null);
              if (!more) message.success("全部確認完了");
            }
            return ok;
          }}
        />
      )}
    </Space>
  );
}
