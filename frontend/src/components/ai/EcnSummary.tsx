"use client";

import { FileTextOutlined, SaveOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Collapse, Input, Space, Tag, Typography } from "antd";
import { useState } from "react";
import { api, type EcnSummary as Summary, type ManualPayload } from "@/lib/api";
import { aiModeText, useAiStatus } from "@/lib/ai";
import ManualPromptModal from "./ManualPromptModal";
import { DiffView } from "./VersionCompare";

/** ECN 變更摘要：程式算出差異，AI 寫說明草稿；使用者編輯後存到 ECN 說明。 */
export default function EcnSummary({ ecnId, editable, onSaved }: { ecnId: number; editable: boolean; onSaved: () => void }) {
  const { message } = App.useApp();
  const status = useAiStatus();
  const [data, setData] = useState<Summary | null>(null);
  const [draft, setDraft] = useState("");
  const [manual, setManual] = useState<ManualPayload | null>(null);
  const [busy, setBusy] = useState<"gen" | "save" | null>(null);

  async function generate() {
    setBusy("gen");
    try {
      const r = await api<Summary>(`/api/changes/ecn/${ecnId}/summary`, { method: "POST" });
      setData(r);
      setDraft(r.draft);
      if (r.manual) setManual(r.manual);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function save() {
    setBusy("save");
    try {
      await api(`/api/changes/ecn/${ecnId}`, { method: "PATCH", json: { description: draft } });
      message.success("已存到 ECN 變更內容");
      onSaved();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  return (
    <Card
      title="變更摘要"
      extra={
        editable && (
          <Button icon={<FileTextOutlined />} loading={busy === "gen"} onClick={generate}>
            產生變更摘要{status && status.features.summary.mode !== "off" ? `（${aiModeText(status, "summary")}）` : ""}
          </Button>
        )
      }
    >
      {!data ? (
        <Typography.Text type="secondary">
          比對每份文件 ECN 前後版本的檔案與 BOM 差異{status?.features.summary.mode !== "off" ? "，並由 AI 寫成變更說明草稿" : ""}。
        </Typography.Text>
      ) : (
        <Space direction="vertical" style={{ width: "100%" }}>
          {data.error && <Alert type="warning" showIcon message={`AI 草稿未產生：${data.error}；先用系統條列`} />}
          <Collapse
            size="small"
            items={data.diffs.map((d) => ({
              key: d.document.id,
              label: (
                <Space>
                  {d.document.number} {d.document.title}
                  {d.from && <Tag>{`${d.from.revision} → ${d.to.revision}`}</Tag>}
                </Space>
              ),
              children: <DiffView diff={d} />,
            }))}
          />
          <Space>
            <Typography.Text strong>說明草稿</Typography.Text>
            {data.ai ? <Tag color="purple">AI 草稿，請確認後再存</Tag> : <Tag>系統條列</Tag>}
          </Space>
          <Input.TextArea value={draft} onChange={(e) => setDraft(e.target.value)} autoSize={{ minRows: 6, maxRows: 20 }} aria-label="變更說明草稿" />
          {editable && (
            <Button type="primary" icon={<SaveOutlined />} loading={busy === "save"} disabled={!draft.trim()} onClick={save}>
              存到 ECN 變更內容
            </Button>
          )}
        </Space>
      )}
      <ManualPromptModal payload={manual} onClose={() => setManual(null)} onText={(t) => t && setDraft(t)} />
    </Card>
  );
}
