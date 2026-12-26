"use client";

import { WarningOutlined } from "@ant-design/icons";
import { Alert, App, Button, Input, Modal, Select, Space, Tag, Typography } from "antd";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { api, QI_SEVERITY, type QiDetail, type QiSourceType } from "@/lib/api";
import { canEdit, useCurrentUser, gated } from "@/lib/session";

type Existing = { id: number; number: string; status: string; status_label: string } | null;
type Draft = { fields: Record<string, unknown> & { title: string; description: string; severity?: string }; photos: number; existing: Existing };

/** 「開品質異常單」（P78）：組裝紀錄、檢驗單、現場回報、服務工單、試作問題共用。已開過時顯示單號。 */
function QualityFromSource({
  sourceType,
  sourceId,
  enabled = true,
  size,
}: {
  sourceType: Exclude<QiSourceType, "manual">;
  sourceId: number;
  enabled?: boolean;
  size?: "small" | "middle" | "large";
}) {
  const user = useCurrentUser();
  const router = useRouter();
  const { message } = App.useApp();
  const [existing, setExisting] = useState<Existing | undefined>();
  const [draft, setDraft] = useState<Draft | null>(null);
  const [title, setTitle] = useState("");
  const [severity, setSeverity] = useState("major");
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api<{ issue: Existing }>(`/api/quality/source?type=${sourceType}&id=${sourceId}`)
      .then((r) => setExisting(r.issue))
      .catch(() => setExisting(null));
  }, [sourceType, sourceId]);
  useEffect(load, [load]);

  if (existing === undefined) return null;
  if (existing)
    return (
      <Link href={`/quality/${existing.id}`} data-testid="qi-source-link">
        <Tag icon={<WarningOutlined />} color="orange">
          品質異常 {existing.number}・{existing.status_label}
        </Tag>
      </Link>
    );
  if (!enabled || !canEdit(user)) return null;

  async function open() {
    setBusy(true);
    try {
      const d = await api<Draft>(`/api/quality/source/draft?type=${sourceType}&id=${sourceId}`);
      setDraft(d);
      setTitle(d.fields.title);
      setSeverity(d.fields.severity ?? "major");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function create() {
    setBusy(true);
    try {
      const x = await api<QiDetail>("/api/quality/issues/from-source", {
        method: "POST",
        json: { source_type: sourceType, source_id: sourceId, data: { title, severity } },
      });
      message.success(`已建立 ${x.number}`);
      router.push(`/quality/${x.id}`);
    } catch (e) {
      message.error((e as Error).message);
      load();
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <Button icon={<WarningOutlined />} size={size} loading={busy && !draft} onClick={open} data-testid="qi-from-source">
        開品質異常單
      </Button>
      <Modal
        title="開品質異常單"
        open={!!draft}
        onCancel={() => setDraft(null)}
        onOk={create}
        okText="建立"
        confirmLoading={busy}
        width={640}
        okButtonProps={{ disabled: !title.trim() }}
      >
        {draft && (
          <Space direction="vertical" style={{ width: "100%" }}>
            <Input value={title} onChange={(e) => setTitle(e.target.value)} addonBefore="標題" />
            <Space>
              <span>嚴重度</span>
              <Select
                style={{ width: 110 }}
                value={severity}
                onChange={setSeverity}
                options={Object.entries(QI_SEVERITY).map(([value, s]) => ({ value, label: s.label }))}
                data-testid="qi-from-source-severity"
              />
              <Typography.Text type="secondary">輕微：簡易處置；主要、嚴重：完整 8D，結案要核准</Typography.Text>
            </Space>
            <Typography.Text type="secondary">問題描述（建立後可修改）</Typography.Text>
            <Typography.Paragraph style={{ whiteSpace: "pre-wrap", background: "#fafafa", padding: 8, maxHeight: 240, overflow: "auto" }}>
              {draft.fields.description}
            </Typography.Paragraph>
            {draft.photos > 0 && <Alert type="info" showIcon message={`${draft.photos} 張照片會一併帶入`} />}
          </Space>
        )}
      </Modal>
    </>
  );
}

export default gated("quality", QualityFromSource);
