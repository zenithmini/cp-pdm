"use client";

import { CheckOutlined, EditOutlined, RobotOutlined, TranslationOutlined } from "@ant-design/icons";
import { App, Button, Card, Input, Space, Table, Tag, Tooltip, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import ManualPromptModal from "@/components/ai/ManualPromptModal";
import { aiEnabled, useAiStatus } from "@/lib/ai";
import {
  api,
  DOC_LANGS,
  TARGET_LANGS,
  TR_STATE,
  type AiSuggestResult,
  type ManualPayload,
  type TargetLang,
  type TrKind,
  type TrObject,
} from "@/lib/api";

/** P84：文件、料號、外購件頁的「多語品名」小卡片。文件的譯名存在同號料號上（3D、2D 共用）。 */
export default function TranslationCard({ kind, id, editable }: { kind: TrKind; id: number; editable: boolean }) {
  const { message } = App.useApp();
  const ai = useAiStatus(editable);
  const [data, setData] = useState<TrObject | null>(null);
  const [editing, setEditing] = useState<TargetLang | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [manual, setManual] = useState<ManualPayload | null>(null);

  const load = useCallback(() => {
    api<TrObject>(`/api/translations/${kind}/${id}`).then(setData).catch(() => setData(null));
  }, [kind, id]);
  useEffect(load, [load]);

  async function save(lang: TargetLang, value: string, status: "confirmed" | "suggested" = "confirmed") {
    if (!data) return;
    setBusy(lang);
    try {
      setData(await api<TrObject>(`/api/translations/${data.kind}/${data.id}`, { method: "PUT", json: { [lang]: { text: value, status } } }));
      setEditing(null);
      message.success(value ? "已存譯名" : "已清除譯名");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function suggest(lang: TargetLang) {
    if (!data) return;
    setBusy(`ai-${lang}`);
    try {
      const r = await api<AiSuggestResult>("/api/translations/suggest", {
        method: "POST",
        json: { lang, items: [{ kind: data.kind, id: data.id }] },
      });
      if (r.manual) setManual(r.manual);
      else message.success(r.saved ? "AI 已提供建議，請確認" : "AI 沒有回傳譯名");
      load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  if (!data) return null;
  const rows = TARGET_LANGS.map((lang) => ({ lang, ...data.langs[lang] }));
  return (
    <Card
      size="small"
      title={
        <Space>
          <TranslationOutlined />
          多語品名
          {data.shared && (
            <Tooltip title="同圖號的 3D、2D 共用料號的譯名">
              <Tag>料號 {data.number}</Tag>
            </Tooltip>
          )}
        </Space>
      }
      extra={<Link href="/translations">翻譯工作台</Link>}
      data-testid="translation-card"
    >
      <Table
        size="small"
        pagination={false}
        rowKey="lang"
        dataSource={rows}
        columns={[
          { title: "語言", dataIndex: "lang", width: 110, render: (l: TargetLang) => DOC_LANGS[l] },
          {
            title: "譯名",
            render: (_, r) =>
              editing === r.lang ? (
                <Space.Compact style={{ width: "100%" }}>
                  <Input
                    value={text}
                    onChange={(e) => setText(e.target.value)}
                    onPressEnter={() => save(r.lang, text)}
                    data-testid={`tr-input-${r.lang}`}
                    autoFocus
                  />
                  <Button type="primary" loading={busy === r.lang} onClick={() => save(r.lang, text)} data-testid={`tr-save-${r.lang}`}>
                    存並確認
                  </Button>
                  <Button onClick={() => setEditing(null)}>取消</Button>
                </Space.Compact>
              ) : (
                <Typography.Text type={r.state === "missing" ? "secondary" : undefined} data-testid={`tr-text-${r.lang}`}>
                  {r.effective || "（尚未翻譯）"}
                </Typography.Text>
              ),
          },
          {
            title: "狀態",
            width: 150,
            render: (_, r) => <Tag color={TR_STATE[r.state].color}>{TR_STATE[r.state].label}</Tag>,
          },
          ...(editable
            ? [
                {
                  title: "",
                  width: 200,
                  render: (_: unknown, r: (typeof rows)[number]) =>
                    editing !== r.lang && (
                      <Space size={4}>
                        <Button
                          size="small"
                          icon={<EditOutlined />}
                          onClick={() => {
                            setEditing(r.lang);
                            setText(r.text || r.effective);
                          }}
                          data-testid={`tr-edit-${r.lang}`}
                        />
                        {r.state === "suggested" && (
                          <Button size="small" icon={<CheckOutlined />} loading={busy === r.lang} onClick={() => save(r.lang, r.text)}
                            data-testid={`tr-confirm-${r.lang}`}>
                            確認
                          </Button>
                        )}
                        {r.state !== "confirmed" && aiEnabled(ai, "translate") && (
                          <Button size="small" icon={<RobotOutlined />} loading={busy === `ai-${r.lang}`} onClick={() => suggest(r.lang)}
                            data-testid={`tr-ai-${r.lang}`}>
                            AI
                          </Button>
                        )}
                      </Space>
                    ),
                },
              ]
            : []),
        ]}
      />
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        出貨文件只用「已確認」或「詞庫」的譯名；簡體中文沒有譯名時自動由繁體轉換。
      </Typography.Text>
      <ManualPromptModal payload={manual} onClose={() => setManual(null)} />
    </Card>
  );
}
