"use client";

import {
  CheckOutlined,
  DeleteOutlined,
  DownloadOutlined,
  PlusOutlined,
  RobotOutlined,
  SaveOutlined,
  TranslationOutlined,
  UploadOutlined,
} from "@ant-design/icons";
import { Alert, App, Button, Card, Form, Input, Modal, Popconfirm, Segmented, Select, Space, Table, Tabs, Tag, Typography, Upload } from "antd";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import ManualPromptModal from "@/components/ai/ManualPromptModal";
import DocPicker from "@/components/DocPicker";
import { aiEnabled, useAiStatus } from "@/lib/ai";
import {
  api,
  apiForm,
  DOC_LANGS,
  TARGET_LANGS,
  TERM_STATUS,
  TR_STATE,
  type AiSuggestResult,
  type GlossaryList,
  type GlossaryTerm,
  type ManualPayload,
  type TargetLang,
  type TermCategory,
  type TrRow,
  type TrState,
  type TrWorkbench,
} from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

const AI_MAX = 50;
const key = (r: { kind: string; id: number }) => `${r.kind}:${r.id}`;

export default function TranslationsPage() {
  return (
    <Suspense>
      <Inner />
    </Suspense>
  );
}

function Inner() {
  const params = useSearchParams();
  const router = useRouter();
  const tab = params.get("tab") === "glossary" ? "glossary" : "names";
  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Space align="center">
        <TranslationOutlined style={{ fontSize: 22 }} />
        <Typography.Title level={3} style={{ margin: 0 }}>
          多語對照與翻譯
        </Typography.Title>
      </Space>
      <Typography.Text type="secondary">
        外銷出貨文件（合格證、出貨組態、檢驗紀錄、備品清單、BOM）用的英文與簡體中文。AI 只提供建議，人工確認後才會用在出貨文件；簡體中文沒有譯名時由繁體自動轉換。
      </Typography.Text>
      <Tabs
        activeKey={tab}
        onChange={(k) => router.replace(k === "glossary" ? "/translations?tab=glossary" : "/translations")}
        items={[
          { key: "names", label: "品名翻譯", children: <Names /> },
          { key: "glossary", label: "對照詞庫", children: <Glossary /> },
        ]}
      />
    </Space>
  );
}

// ---------------------------------------------------------------- 品名翻譯工作台

function Names() {
  const { message } = App.useApp();
  const params = useSearchParams();
  const user = useCurrentUser();
  const editor = canEdit(user);
  const ai = useAiStatus(editor);
  const init = params.get("scope") || "all";
  const [lang, setLang] = useState<TargetLang>((params.get("lang") as TargetLang) === "zh-CN" ? "zh-CN" : "en");
  const [scopeType, setScopeType] = useState<"all" | "model" | "machine">(
    init.startsWith("model:") ? "model" : init.startsWith("machine:") ? "machine" : "all",
  );
  const [modelId, setModelId] = useState<number | null>(init.startsWith("model:") ? Number(init.slice(6)) : null);
  const [serial, setSerial] = useState(init.startsWith("machine:") ? init.slice(8) : "");
  const [status, setStatus] = useState(params.get("status") || "todo");
  const [q, setQ] = useState("");
  const [data, setData] = useState<TrWorkbench | null>(null);
  const [loading, setLoading] = useState(false);
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [sel, setSel] = useState<string[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [manual, setManual] = useState<ManualPayload | null>(null);

  const scope = scopeType === "model" && modelId ? `model:${modelId}` : scopeType === "machine" && serial.trim() ? `machine:${serial.trim()}` : "all";
  const load = useCallback(() => {
    setLoading(true);
    const sp = new URLSearchParams({ lang, scope, status, q });
    api<TrWorkbench>(`/api/translations?${sp}`)
      .then((d) => {
        setData(d);
        setEdits({});
        setSel([]);
      })
      .catch((e) => message.error((e as Error).message))
      .finally(() => setLoading(false));
  }, [lang, scope, status, q, message]);
  useEffect(load, [load]);

  const rows = data?.rows ?? [];
  const byKey = useMemo(() => Object.fromEntries(rows.map((r) => [key(r), r])), [rows]);
  const dirty = Object.keys(edits).filter((k) => byKey[k] && edits[k] !== (byKey[k].text || ""));
  const picked = sel.map((k) => byKey[k]).filter(Boolean);

  async function run(name: string, fn: () => Promise<string>) {
    setBusy(name);
    try {
      message.success(await fn());
      load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  const saveAll = (confirm: boolean) =>
    run(confirm ? "save-confirm" : "save", async () => {
      const items = dirty.map((k) => ({ kind: byKey[k].kind, id: byKey[k].id, text: edits[k] }));
      const r = await api<{ saved: number }>("/api/translations", { method: "PUT", json: { lang, items, confirm } });
      return `已存 ${r.saved} 筆`;
    });

  const confirmSel = () =>
    run("confirm", async () => {
      const r = await api<{ confirmed: number }>("/api/translations/confirm", {
        method: "POST",
        json: { lang, items: picked.map((x) => ({ kind: x.kind, id: x.id })) },
      });
      return `已確認 ${r.confirmed} 筆`;
    });

  async function suggest() {
    const items = picked.filter((x) => x.state !== "confirmed" && x.state !== "glossary").slice(0, AI_MAX);
    if (!items.length) {
      message.info("勾選的項目都已有確認的譯名");
      return;
    }
    setBusy("ai");
    try {
      const r = await api<AiSuggestResult>("/api/translations/suggest", {
        method: "POST",
        json: { lang, items: items.map((x) => ({ kind: x.kind, id: x.id })) },
      });
      if (r.manual) setManual(r.manual);
      else message.success(`AI 已建議 ${r.saved} 筆，請檢查後確認`);
      load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  const counts = data?.counts;
  const exportUrl = `/api/translations/export.xlsx?${new URLSearchParams({ lang, scope, status })}`;
  return (
    <Card>
      <Space direction="vertical" size={12} style={{ width: "100%" }}>
        <Space wrap>
          <Segmented
            value={lang}
            onChange={(v) => setLang(v as TargetLang)}
            options={TARGET_LANGS.map((l) => ({ value: l, label: DOC_LANGS[l] }))}
            data-testid="tr-lang"
          />
          <Select
            value={scopeType}
            onChange={setScopeType}
            style={{ width: 120 }}
            options={[
              { value: "all", label: "全部" },
              { value: "model", label: "機種 BOM" },
              { value: "machine", label: "機台" },
            ]}
            data-testid="tr-scope"
          />
          {scopeType === "model" && (
            <div style={{ width: 300 }}>
              <DocPicker value={modelId ? [modelId] : []} onChange={(ids) => setModelId(ids.length ? ids[ids.length - 1] : null)} placeholder="選擇機種頂層組立" />
            </div>
          )}
          {scopeType === "machine" && (
            <Input.Search defaultValue={serial} placeholder="機台序號" onSearch={setSerial} style={{ width: 200 }} data-testid="tr-serial" />
          )}
          <Select
            value={status}
            onChange={setStatus}
            style={{ width: 170 }}
            options={[
              { value: "todo", label: "待處理（缺、建議、自動）" },
              { value: "", label: "全部狀態" },
              ...(Object.keys(TR_STATE) as TrState[]).map((s) => ({ value: s, label: TR_STATE[s].label })),
            ]}
            data-testid="tr-status"
          />
          <Input.Search placeholder="圖號或名稱" allowClear onSearch={setQ} style={{ width: 200 }} />
        </Space>
        {counts && (
          <Space wrap>
            <Typography.Text type="secondary">共 {data?.total} 個品名：</Typography.Text>
            {(Object.keys(TR_STATE) as TrState[])
              .filter((s) => counts[s])
              .map((s) => (
                <Tag key={s} color={TR_STATE[s].color}>
                  {TR_STATE[s].label} {counts[s]}
                </Tag>
              ))}
          </Space>
        )}
        <Space wrap>
          {editor && (
            <>
              <Button type="primary" icon={<SaveOutlined />} disabled={!dirty.length} loading={busy === "save-confirm"} onClick={() => saveAll(true)}
                data-testid="tr-save-confirm">
                存檔並確認（{dirty.length}）
              </Button>
              <Button icon={<SaveOutlined />} disabled={!dirty.length} loading={busy === "save"} onClick={() => saveAll(false)}>
                存成建議
              </Button>
              <Button icon={<CheckOutlined />} disabled={!picked.length} loading={busy === "confirm"} onClick={confirmSel} data-testid="tr-confirm">
                確認勾選（{picked.length}）
              </Button>
              {aiEnabled(ai, "translate") && (
                <Button icon={<RobotOutlined />} disabled={!picked.length} loading={busy === "ai"} onClick={suggest} data-testid="tr-ai">
                  AI 建議（最多 {AI_MAX} 筆）
                </Button>
              )}
            </>
          )}
          <Button icon={<DownloadOutlined />} href={exportUrl}>
            匯出 Excel
          </Button>
          {editor && (
            <Upload
              accept=".xlsx"
              showUploadList={false}
              customRequest={({ file }) => {
                const f = new FormData();
                f.append("file", file as File);
                run("import", async () => {
                  const r = await apiForm<{ saved: number; skipped: number }>(`/api/translations/import?lang=${lang}`, f);
                  return `已匯入 ${r.saved} 筆${r.skipped ? `，略過 ${r.skipped} 筆` : ""}`;
                });
              }}
            >
              <Button icon={<UploadOutlined />} loading={busy === "import"}>
                匯入 Excel
              </Button>
            </Upload>
          )}
        </Space>
        {data?.truncated && <Alert type="info" showIcon message="只顯示前 1000 筆，請用範圍或搜尋縮小。" />}
        <Table<TrRow>
          size="small"
          rowKey={key}
          loading={loading}
          dataSource={rows}
          pagination={{ pageSize: 50, showSizeChanger: false }}
          rowSelection={editor ? { selectedRowKeys: sel, onChange: (ks) => setSel(ks as string[]) } : undefined}
          data-testid="tr-table"
          columns={[
            { title: "類型", dataIndex: "kind_label", width: 80 },
            { title: "圖號／料號", dataIndex: "number", width: 170 },
            { title: "中文", dataIndex: "zh", width: 220 },
            {
              title: DOC_LANGS[lang],
              render: (_, r) =>
                editor ? (
                  <Input
                    value={edits[key(r)] ?? r.text}
                    placeholder={r.state === "glossary" || r.state === "auto" ? r.effective : "輸入譯名"}
                    onChange={(e) => setEdits((x) => ({ ...x, [key(r)]: e.target.value }))}
                    data-testid={`tr-row-${r.number}`}
                  />
                ) : (
                  r.effective || "—"
                ),
            },
            {
              title: "狀態",
              width: 150,
              render: (_, r) => <Tag color={TR_STATE[r.state].color}>{TR_STATE[r.state].label}</Tag>,
            },
          ]}
        />
      </Space>
      <ManualPromptModal payload={manual} onClose={() => setManual(null)} />
    </Card>
  );
}

// ---------------------------------------------------------------- 對照詞庫

const CAT_COLOR: Record<TermCategory, string> = { part: "blue", term: "purple", phrase: "geekblue", unit: "default" };

function Glossary() {
  const { message } = App.useApp();
  const user = useCurrentUser();
  const editor = canEdit(user);
  const ai = useAiStatus(editor);
  const [data, setData] = useState<GlossaryList | null>(null);
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [loading, setLoading] = useState(false);
  const [sel, setSel] = useState<number[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [manual, setManual] = useState<ManualPayload | null>(null);
  const [form] = Form.useForm();

  const load = useCallback(() => {
    setLoading(true);
    api<GlossaryList>(`/api/glossary?${new URLSearchParams({ q, status })}`)
      .then((d) => {
        setData(d);
        setSel([]);
      })
      .finally(() => setLoading(false));
  }, [q, status]);
  useEffect(load, [load]);

  async function patch(t: GlossaryTerm, body: Partial<GlossaryTerm>) {
    try {
      const r = await api<GlossaryTerm>(`/api/glossary/${t.id}`, { method: "PUT", json: body });
      setData((d) => (d ? { ...d, items: d.items.map((x) => (x.id === r.id ? r : x)) } : d));
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function act(name: string, fn: () => Promise<string | null>) {
    setBusy(name);
    try {
      const m = await fn();
      if (m) message.success(m);
      load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  const suggest = (lang: TargetLang) =>
    act(`ai-${lang}`, async () => {
      const r = await api<AiSuggestResult>("/api/glossary/suggest", { method: "POST", json: { lang, ids: sel.slice(0, AI_MAX) } });
      if (r.manual) {
        setManual(r.manual);
        return null;
      }
      return `AI 已建議 ${r.saved} 個詞，請確認`;
    });
  const confirm = (lang: TargetLang) =>
    act(`ok-${lang}`, async () => {
      const r = await api<{ confirmed: number }>("/api/glossary/confirm", { method: "POST", json: { lang, ids: sel } });
      return `已確認 ${r.confirmed} 個詞`;
    });

  const cell = (t: GlossaryTerm, field: "en" | "zh_cn", st: "en_status" | "cn_status") => (
    <Space direction="vertical" size={2} style={{ width: "100%" }}>
      {editor ? (
        <Input
          defaultValue={t[field]}
          key={`${t.id}-${t[field]}`}
          onBlur={(e) => e.target.value !== t[field] && patch(t, { [field]: e.target.value })}
          onPressEnter={(e) => (e.target as HTMLInputElement).blur()}
          data-testid={`gl-${field}-${t.zh}`}
        />
      ) : (
        t[field] || "—"
      )}
      {t[field] && (
        <Space size={4}>
          <Tag color={TERM_STATUS[t[st]].color}>{TERM_STATUS[t[st]].label}</Tag>
          {editor && t[st] === "suggested" && (
            <Button size="small" type="link" onClick={() => patch(t, { [st]: "confirmed" })} data-testid={`gl-ok-${field}-${t.zh}`}>
              確認
            </Button>
          )}
        </Space>
      )}
    </Space>
  );

  return (
    <Card>
      <Space direction="vertical" size={12} style={{ width: "100%" }}>
        <Space wrap>
          <Input.Search placeholder="中文、英文、簡體" allowClear onSearch={setQ} style={{ width: 220 }} />
          <Select
            value={status}
            onChange={setStatus}
            style={{ width: 140 }}
            options={[
              { value: "", label: "全部" },
              { value: "todo", label: "未確認" },
              { value: "suggested", label: "AI 建議" },
              { value: "confirmed", label: "已確認" },
            ]}
          />
          {editor && (
            <>
              <Button type="primary" icon={<PlusOutlined />} onClick={() => setAdding(true)} data-testid="gl-add">
                新增詞
              </Button>
              {aiEnabled(ai, "translate") &&
                TARGET_LANGS.map((l) => (
                  <Button key={l} icon={<RobotOutlined />} disabled={!sel.length} loading={busy === `ai-${l}`} onClick={() => suggest(l)}
                    data-testid={`gl-ai-${l}`}>
                    AI 建議{DOC_LANGS[l]}
                  </Button>
                ))}
              {TARGET_LANGS.map((l) => (
                <Button key={l} icon={<CheckOutlined />} disabled={!sel.length} loading={busy === `ok-${l}`} onClick={() => confirm(l)}
                  data-testid={`gl-confirm-${l}`}>
                  確認{DOC_LANGS[l]}
                </Button>
              ))}
            </>
          )}
          <Button icon={<DownloadOutlined />} href="/api/glossary/export.xlsx">
            匯出 Excel
          </Button>
          {editor && (
            <Upload
              accept=".xlsx"
              showUploadList={false}
              customRequest={({ file }) => {
                const f = new FormData();
                f.append("file", file as File);
                act("import", async () => {
                  const r = await apiForm<{ created: number; updated: number }>("/api/glossary/import", f);
                  return `新增 ${r.created}、更新 ${r.updated} 個詞`;
                });
              }}
            >
              <Button icon={<UploadOutlined />} loading={busy === "import"}>
                匯入 Excel
              </Button>
            </Upload>
          )}
        </Space>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          Excel 欄位：中文、英文、英文狀態、簡體、簡體狀態、類別、備註。匯入時狀態空白視為已確認。詞庫整句相符的品名、檢驗項目會直接套用已確認的譯名。
        </Typography.Text>
        <Table<GlossaryTerm>
          size="small"
          rowKey="id"
          loading={loading}
          dataSource={data?.items ?? []}
          pagination={{ pageSize: 50, showSizeChanger: false }}
          rowSelection={editor ? { selectedRowKeys: sel, onChange: (ks) => setSel(ks as number[]) } : undefined}
          data-testid="gl-table"
          columns={[
            { title: "中文", dataIndex: "zh", width: 200 },
            { title: "English", render: (_, t) => cell(t, "en", "en_status") },
            { title: "简体中文", render: (_, t) => cell(t, "zh_cn", "cn_status") },
            {
              title: "類別",
              width: 130,
              render: (_, t) =>
                editor ? (
                  <Select
                    size="small"
                    value={t.category}
                    style={{ width: 120 }}
                    onChange={(v) => patch(t, { category: v })}
                    options={Object.entries(data?.categories ?? {}).map(([value, label]) => ({ value, label }))}
                  />
                ) : (
                  <Tag color={CAT_COLOR[t.category]}>{t.category_label}</Tag>
                ),
            },
            { title: "備註", dataIndex: "note", width: 160 },
            ...(editor
              ? [
                  {
                    title: "",
                    width: 50,
                    render: (_: unknown, t: GlossaryTerm) => (
                      <Popconfirm title={`刪除「${t.zh}」？`} onConfirm={() => act("del", async () => {
                        await api(`/api/glossary/${t.id}`, { method: "DELETE" });
                        return "已刪除";
                      })}>
                        <Button size="small" type="text" danger icon={<DeleteOutlined />} />
                      </Popconfirm>
                    ),
                  },
                ]
              : []),
          ]}
        />
      </Space>
      <Modal
        open={adding}
        title="新增詞"
        onCancel={() => setAdding(false)}
        okText="新增"
        destroyOnHidden
        onOk={() =>
          form.validateFields().then((v) =>
            act("add", async () => {
              await api("/api/glossary", { method: "POST", json: v });
              setAdding(false);
              form.resetFields();
              return `已新增「${v.zh}」`;
            }),
          )
        }
      >
        <Form form={form} layout="vertical" initialValues={{ category: "term" }}>
          <Form.Item name="zh" label="中文（繁體原文）" rules={[{ required: true, message: "請填中文" }]}>
            <Input data-testid="gl-new-zh" />
          </Form.Item>
          <Form.Item name="en" label="English（填了就視為已確認）">
            <Input data-testid="gl-new-en" />
          </Form.Item>
          <Form.Item name="zh_cn" label="简体中文（填了就視為已確認）">
            <Input />
          </Form.Item>
          <Form.Item name="category" label="類別">
            <Select options={Object.entries(data?.categories ?? {}).map(([value, label]) => ({ value, label }))} />
          </Form.Item>
          <Form.Item name="note" label="備註">
            <Input />
          </Form.Item>
        </Form>
      </Modal>
      <ManualPromptModal payload={manual} onClose={() => setManual(null)} />
    </Card>
  );
}
