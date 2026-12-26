"use client";

import { CheckOutlined, CloseOutlined, RobotOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Input, Space, Table, Tag, Typography } from "antd";
import { useCallback, useEffect, useState } from "react";
import { api, type AiSuggestion, type ExtractCheck, type ExtractResult, type ManualPayload } from "@/lib/api";
import { aiEnabled, aiModeText, useAiStatus } from "@/lib/ai";
import { gated } from "@/lib/session";
import ManualPromptModal from "./ManualPromptModal";

/** 「AI 建議」區塊：擷取按鈕＋逐欄「目前值 → 建議值」，人工套用或忽略。 */
function AiSuggestions({
  targetType,
  targetId,
  editable,
  onApplied,
}: {
  targetType: "document" | "part";
  targetId: number;
  editable: boolean;
  onApplied: () => void;
}) {
  const { message } = App.useApp();
  const status = useAiStatus();
  const [items, setItems] = useState<AiSuggestion[]>([]);
  const [values, setValues] = useState<Record<number, string>>({});
  const [checks, setChecks] = useState<ExtractCheck[]>([]);
  const [manual, setManual] = useState<ManualPayload | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    const r = await api<AiSuggestion[]>(`/api/ai/suggestions?target_type=${targetType}&target_id=${targetId}`);
    setItems(r);
    setValues(Object.fromEntries(r.map((s) => [s.id, s.value])));
  }, [targetType, targetId]);

  useEffect(() => {
    load().catch(() => {});
  }, [load]);

  function took(r: ExtractResult) {
    setChecks(r.checks ?? []);
    const n = r.suggestions?.length ?? 0;
    if (n) message.success(`AI 建議 ${n} 個欄位，請確認後套用`);
    else message.info("AI 讀到的資料與目前資料相同，沒有新的建議");
    load();
  }

  async function extract() {
    setBusy("extract");
    try {
      const path = targetType === "document" ? `/api/documents/${targetId}/ai/extract` : `/api/parts/${targetId}/ai/extract`;
      const r = await api<ExtractResult>(path, { method: "POST" });
      if (r.manual) setManual(r.manual);
      else took(r);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function decide(s: AiSuggestion, action: "accept" | "reject") {
    setBusy(`${action}-${s.id}`);
    try {
      await api(`/api/ai/suggestions/${s.id}/${action}`, {
        method: "POST",
        json: action === "accept" ? { value: values[s.id] } : undefined,
      });
      message.success(action === "accept" ? `已套用「${s.label}」` : `已忽略「${s.label}」`);
      await load();
      if (action === "accept") onApplied();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  const canExtract = editable && aiEnabled(status, "extract");
  if (!items.length && !canExtract && !checks.length) return null;

  return (
    <Card
      size="small"
      title={
        <Space>
          <RobotOutlined />
          待確認的資料建議
          <Typography.Text type="secondary" style={{ fontWeight: "normal", fontSize: 12 }}>
            AI 或 CAD 原檔讀出的資料要人工確認才會寫入
          </Typography.Text>
        </Space>
      }
      extra={
        canExtract && (
          <Button size="small" icon={<RobotOutlined />} loading={busy === "extract"} onClick={extract}>
            AI 擷取資料（{aiModeText(status, "extract")}）
          </Button>
        )
      }
    >
      {checks.length > 0 && (
        <Alert
          style={{ marginBottom: 12 }}
          type={checks.every((c) => c.match) ? "success" : "warning"}
          showIcon
          message={checks.map((c) => `${c.label}：標題欄 ${c.extracted}，系統 ${c.system || "—"}${c.match ? "（一致）" : "（不一致）"}`).join("；")}
        />
      )}
      {items.length === 0 ? (
        <Typography.Text type="secondary">目前沒有待確認的建議</Typography.Text>
      ) : (
        <Table<AiSuggestion>
          rowKey="id"
          size="small"
          pagination={false}
          dataSource={items}
          columns={[
            { title: "欄位", dataIndex: "label", width: 120 },
            {
              title: "目前值",
              dataIndex: "current_value",
              width: "30%",
              render: (v) => v || <Typography.Text type="secondary">（空白）</Typography.Text>,
            },
            {
              title: "建議值",
              render: (_, s) =>
                editable ? (
                  <Input
                    size="small"
                    value={values[s.id]}
                    onChange={(e) => setValues({ ...values, [s.id]: e.target.value })}
                    aria-label={`${s.label} 建議值`}
                  />
                ) : (
                  s.value
                ),
            },
            {
              title: "來源",
              dataIndex: "provider",
              width: 90,
              render: (p) => (p === "cad" ? <Tag color="geekblue">CAD 屬性</Tag> : <Tag>{p}</Tag>),
            },
            ...(editable
              ? [
                  {
                    title: "",
                    width: 150,
                    render: (_: unknown, s: AiSuggestion) => (
                      <Space size={0}>
                        <Button type="link" size="small" icon={<CheckOutlined />} loading={busy === `accept-${s.id}`} onClick={() => decide(s, "accept")}>
                          套用
                        </Button>
                        <Button type="link" size="small" icon={<CloseOutlined />} loading={busy === `reject-${s.id}`} onClick={() => decide(s, "reject")}>
                          忽略
                        </Button>
                      </Space>
                    ),
                  },
                ]
              : []),
          ]}
        />
      )}
      <ManualPromptModal payload={manual} onClose={() => setManual(null)} onResult={(r) => took(r as ExtractResult)} />
    </Card>
  );
}

export default gated("ai", AiSuggestions);
