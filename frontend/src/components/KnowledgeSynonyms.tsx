"use client";

import { DeleteOutlined, DownloadOutlined, EditOutlined, ImportOutlined, PlusOutlined, UploadOutlined } from "@ant-design/icons";
import { App, Button, Form, Input, Modal, Popconfirm, Space, Table, Tag, Typography, Upload } from "antd";
import { useCallback, useEffect, useMemo, useState } from "react";
import { api, apiForm, type KnowledgeSynonym } from "@/lib/api";

/** 設計知識搜尋的同義詞庫（P86） */
export default function KnowledgeSynonyms({ editor }: { editor: boolean }) {
  const { message } = App.useApp();
  const [rows, setRows] = useState<KnowledgeSynonym[]>([]);
  const [q, setQ] = useState("");
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState("");
  const [editing, setEditing] = useState<KnowledgeSynonym | null | undefined>(undefined);
  const [form] = Form.useForm<{ terms: string; note: string }>();

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setRows(await api<KnowledgeSynonym[]>("/api/knowledge/synonyms"));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [message]);
  useEffect(() => {
    load();
  }, [load]);

  async function act(key: string, fn: () => Promise<string | void>) {
    setBusy(key);
    try {
      const msg = await fn();
      if (msg) message.success(msg);
      await load();
      return true;
    } catch (e) {
      message.error((e as Error).message);
      return false;
    } finally {
      setBusy("");
    }
  }

  function open(g: KnowledgeSynonym | null) {
    setEditing(g);
    form.setFieldsValue({ terms: g ? g.terms.join("、") : "", note: g?.note ?? "" });
  }

  async function submit() {
    const v = await form.validateFields();
    const done = await act("save", async () => {
      if (editing) await api(`/api/knowledge/synonyms/${editing.id}`, { method: "PUT", json: v });
      else await api("/api/knowledge/synonyms", { method: "POST", json: v });
      return "已存檔";
    });
    if (done) setEditing(undefined);
  }

  const shown = useMemo(() => {
    const k = q.trim().toLowerCase();
    return k ? rows.filter((g) => g.terms.some((t) => t.toLowerCase().includes(k)) || g.note.toLowerCase().includes(k)) : rows;
  }, [rows, q]);

  return (
    <Space direction="vertical" style={{ width: "100%" }}>
      <Space wrap>
        <Input.Search allowClear placeholder="找詞，例如：滾子" style={{ width: 240 }} onSearch={setQ} onChange={(e) => !e.target.value && setQ("")} />
        {editor && (
          <>
            <Button type="primary" icon={<PlusOutlined />} onClick={() => open(null)} data-testid="syn-add">
              新增同義詞組
            </Button>
            <Popconfirm title="把對照詞庫已確認的英文帶入同義詞？" onConfirm={() => act("glossary", async () => {
              const r = await api<{ created: number; merged: number }>("/api/knowledge/synonyms/from-glossary", { method: "POST" });
              return `新增 ${r.created} 組、併入 ${r.merged} 組`;
            })}>
              <Button icon={<ImportOutlined />} loading={busy === "glossary"}>
                從對照詞庫帶入
              </Button>
            </Popconfirm>
          </>
        )}
        <Button icon={<DownloadOutlined />} href="/api/knowledge/synonyms/export.xlsx">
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
                const r = await apiForm<{ created: number; merged: number; skipped: string[] }>("/api/knowledge/synonyms/import", f);
                if (r.skipped.length) message.warning(r.skipped.slice(0, 5).join("；"));
                return `新增 ${r.created} 組、併入 ${r.merged} 組${r.skipped.length ? `、略過 ${r.skipped.length} 列` : ""}`;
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
        搜尋時查詢中出現同組任一詞，其他詞會一起搜尋（原詞排序較重）。同一個詞只能在一組；每組 2～12 個詞。Excel 每列一組，詞用「、」或逗號分隔。
      </Typography.Text>
      <Table<KnowledgeSynonym>
        rowKey="id"
        size="small"
        loading={loading}
        dataSource={shown}
        pagination={{ pageSize: 50, hideOnSinglePage: true }}
        data-testid="syn-table"
        columns={[
          {
            title: "同義詞",
            render: (_, g) => (
              <Space size={[4, 4]} wrap>
                {g.terms.map((t) => (
                  <Tag key={t}>{t}</Tag>
                ))}
              </Space>
            ),
          },
          { title: "備註", dataIndex: "note", width: 240 },
          ...(editor
            ? [
                {
                  title: "",
                  width: 96,
                  render: (_: unknown, g: KnowledgeSynonym) => (
                    <Space size={0}>
                      <Button type="text" icon={<EditOutlined />} onClick={() => open(g)} aria-label="編輯" />
                      <Popconfirm title="刪除這組同義詞？" onConfirm={() => act(`del-${g.id}`, async () => {
                        await api(`/api/knowledge/synonyms/${g.id}`, { method: "DELETE" });
                      })}>
                        <Button type="text" danger icon={<DeleteOutlined />} aria-label="刪除" />
                      </Popconfirm>
                    </Space>
                  ),
                },
              ]
            : []),
        ]}
      />
      <Modal
        open={editing !== undefined}
        title={editing ? "編輯同義詞組" : "新增同義詞組"}
        okText="存檔"
        onOk={submit}
        confirmLoading={busy === "save"}
        onCancel={() => setEditing(undefined)}
        destroyOnClose
      >
        <Form form={form} layout="vertical">
          <Form.Item name="terms" label="同義詞（用「、」或逗號分隔）" rules={[{ required: true, message: "請輸入至少 2 個詞" }]}>
            <Input.TextArea autoSize={{ minRows: 2 }} placeholder="例如：轉塔滾子、從動滾子、cam follower" data-testid="syn-terms" />
          </Form.Item>
          <Form.Item name="note" label="備註">
            <Input />
          </Form.Item>
        </Form>
      </Modal>
    </Space>
  );
}
