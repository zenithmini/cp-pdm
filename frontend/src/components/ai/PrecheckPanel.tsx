"use client";

import { SafetyCertificateOutlined } from "@ant-design/icons";
import { Alert, App, Button, Checkbox, List, Space, Tag, Typography } from "antd";
import { useState } from "react";
import { api, FINDING_LEVELS, type ManualPayload, type PrecheckFinding, type PrecheckResult } from "@/lib/api";
import { aiEnabled, aiModeText, useAiStatus } from "@/lib/ai";
import ManualPromptModal from "./ManualPromptModal";

/** 送審前檢查：列出警告，不阻擋送審。 */
export default function PrecheckPanel({ documentIds }: { documentIds: number[] }) {
  const { message } = App.useApp();
  const status = useAiStatus();
  const [useAi, setUseAi] = useState(false);
  const [result, setResult] = useState<PrecheckResult | null>(null);
  const [manual, setManual] = useState<ManualPayload | null>(null);
  const [busy, setBusy] = useState(false);

  async function run() {
    setBusy(true);
    try {
      setResult(await api<PrecheckResult>("/api/ai/precheck", { method: "POST", json: { document_ids: documentIds, use_ai: useAi } }));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const findings = result?.findings ?? [];
  return (
    <Space direction="vertical" style={{ width: "100%" }}>
      <Space wrap>
        <Button icon={<SafetyCertificateOutlined />} loading={busy} onClick={run} disabled={!documentIds.length}>
          送審前檢查
        </Button>
        {aiEnabled(status, "summary") && (
          <Checkbox checked={useAi} onChange={(e) => setUseAi(e.target.checked)}>
            用 AI 讀圖面標題欄（{aiModeText(status, "summary")}）
          </Checkbox>
        )}
      </Space>
      {result && (
        <>
          {result.ai_error && <Alert type="warning" showIcon message={`AI 檢查未完成：${result.ai_error}`} />}
          {findings.length === 0 ? (
            <Alert type="success" showIcon message={`檢查了 ${result.checked} 份文件，沒有發現問題`} />
          ) : (
            <List<PrecheckFinding>
              size="small"
              bordered
              dataSource={findings}
              renderItem={(f) => (
                <List.Item>
                  <Space size={6} wrap>
                    <Tag color={FINDING_LEVELS[f.level].color}>{FINDING_LEVELS[f.level].label}</Tag>
                    <Typography.Text strong>{f.number}</Typography.Text>
                    <span>{f.message}</span>
                    {f.basis && <Typography.Text type="secondary">（{f.basis}）</Typography.Text>}
                  </Space>
                </List.Item>
              )}
            />
          )}
          {result.manual.length > 0 && (
            <Space wrap>
              <Typography.Text type="secondary">手動模式：</Typography.Text>
              {result.manual.map((m) => (
                <Button key={m.target?.id} size="small" onClick={() => setManual(m)}>
                  複製標題欄檢查提示（文件 #{m.target?.id}）
                </Button>
              ))}
            </Space>
          )}
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            檢查結果僅供參考，不會阻擋送審。
          </Typography.Text>
        </>
      )}
      <ManualPromptModal
        payload={manual}
        onClose={() => setManual(null)}
        onResult={(r) => {
          const extra = (r as { findings: PrecheckFinding[] }).findings;
          setResult((prev) => (prev ? { ...prev, findings: [...prev.findings, ...extra] } : prev));
          if (!extra.length) message.success("標題欄與系統資料一致");
        }}
      />
    </Space>
  );
}
