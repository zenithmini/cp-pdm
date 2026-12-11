"use client";

import { CheckCircleOutlined, EyeInvisibleOutlined, ReloadOutlined, WarningOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Checkbox, Form, Input, Modal, Space, Table, Tag, Tooltip, Typography } from "antd";
import dayjs from "dayjs";
import { useCallback, useEffect, useState } from "react";
import { api, TITLEBLOCK_STATUS, type TitleblockFinding, type TitleblockInfo } from "@/lib/api";

const LEVEL = {
  error: { label: "錯誤", color: "red" },
  warning: { label: "提醒", color: "orange" },
  info: { label: "說明", color: "default" },
} as const;
const FIELD: Record<string, string> = { doc_number: "圖號", revision: "版次", title: "品名" };

/** 文件頁：圖面標題欄自動檢查（P23）。 */
export default function TitleblockCard({
  docId,
  canCheck,
  isAdmin,
  refresh,
}: {
  docId: number;
  canCheck: boolean;
  isAdmin: boolean;
  refresh: string;
}) {
  const { message } = App.useApp();
  const [info, setInfo] = useState<TitleblockInfo | null>(null);
  const [busy, setBusy] = useState(false);
  const [useAi, setUseAi] = useState(true);
  const [ignoring, setIgnoring] = useState(false);
  const [form] = Form.useForm();

  const load = useCallback(async () => setInfo(await api<TitleblockInfo>(`/api/documents/${docId}/titleblock`)), [docId]);
  useEffect(() => {
    load().catch(() => setInfo(null));
  }, [load, refresh]);

  if (!info || !info.applicable || (!info.enabled && !info.check)) return null;
  const c = info.check;

  async function recheck() {
    setBusy(true);
    try {
      setInfo(await api<TitleblockInfo>(`/api/documents/${docId}/titleblock/check`, { method: "POST", json: { use_ai: info!.ai_ready && useAi } }));
      message.success("已重新檢查");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function ignore() {
    const v = await form.validateFields();
    try {
      setInfo(await api<TitleblockInfo>(`/api/documents/${docId}/titleblock/ignore`, { method: "POST", json: v }));
      setIgnoring(false);
      form.resetFields();
      message.success("已忽略");
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  const st = c ? TITLEBLOCK_STATUS[c.status] : null;
  const shown = c ? c.findings : [];
  return (
    <Card
      size="small"
      data-testid="titleblock-card"
      title={
        <Space wrap>
          <span>標題欄檢查</span>
          {st ? (
            <Tag color={c!.ignored ? "default" : st.color} icon={c!.status === "ok" ? <CheckCircleOutlined /> : c!.status === "mismatch" ? <WarningOutlined /> : undefined}>
              {st.label}
            </Tag>
          ) : (
            <Tag>尚未檢查</Tag>
          )}
          {c?.ignored && <Tag icon={<EyeInvisibleOutlined />}>已忽略</Tag>}
          {c?.stale && (
            <Tooltip title="檢查後圖號、版次或品名有改過，請重新檢查">
              <Tag color="gold">已過時</Tag>
            </Tooltip>
          )}
          {c && (
            <Typography.Text type="secondary" style={{ fontSize: 12, fontWeight: "normal" }}>
              {info.version_label} 版・{c.method === "text+ai" ? "文字比對＋AI" : "文字比對"}・{dayjs(c.checked_at).format("MM-DD HH:mm")}
            </Typography.Text>
          )}
        </Space>
      }
      extra={
        <Space>
          {canCheck && info.ai_ready && (
            <Checkbox checked={useAi} onChange={(e) => setUseAi(e.target.checked)}>
              必要時用 AI
            </Checkbox>
          )}
          {canCheck && (
            <Button size="small" icon={<ReloadOutlined />} loading={busy} onClick={recheck}>
              重新檢查
            </Button>
          )}
          {isAdmin && c && !c.ignored && (c.status === "mismatch" || c.status === "warning") && (
            <Button size="small" icon={<EyeInvisibleOutlined />} onClick={() => setIgnoring(true)}>
              忽略
            </Button>
          )}
        </Space>
      }
    >
      {!c && <Typography.Text type="secondary">這個版本還沒有檢查結果，按「重新檢查」比對標題欄。</Typography.Text>}
      {c && c.status === "ok" && shown.length === 0 && (
        <Typography.Text type="secondary">
          圖面上找到 {c.expected_number}
          {c.expected_title ? ` 與品名「${c.expected_title}」` : ""}，和系統資料一致。
        </Typography.Text>
      )}
      {c?.ignored && (
        <Alert
          style={{ marginBottom: 8 }}
          type="info"
          showIcon
          message={`${c.ignored_by} 已忽略（${c.ignored_at ? dayjs(c.ignored_at).format("YYYY-MM-DD HH:mm") : ""}）：${c.ignore_reason}`}
        />
      )}
      {c && !c.ignored && c.status === "mismatch" && info.block_submit && (
        <Alert style={{ marginBottom: 8 }} type="error" showIcon message="管理員已設定標題欄不一致時不能送審：請修正檔案後簽入，或請管理員確認後忽略。" />
      )}
      {shown.length > 0 && (
        <Table<TitleblockFinding>
          rowKey={(f, i) => `${f.code}-${i}`}
          size="small"
          pagination={false}
          dataSource={shown}
          columns={[
            { title: "等級", width: 70, render: (_, f) => <Tag color={LEVEL[f.level].color}>{LEVEL[f.level].label}</Tag> },
            { title: "欄位", width: 70, render: (_, f) => FIELD[f.field] ?? "—" },
            { title: "說明", dataIndex: "message" },
            { title: "系統", width: 130, render: (_, f) => f.expected || "—" },
            { title: "圖面", width: 130, render: (_, f) => (f.found ? <Typography.Text type="danger">{f.found}</Typography.Text> : "—") },
            {
              title: "位置",
              width: 110,
              render: (_, f) =>
                f.page ? (
                  <a href={`/documents/${docId}?tab=preview&page=${f.page}${info.version_id ? `&version=${info.version_id}` : ""}`}>第 {f.page} 頁</a>
                ) : (
                  <Typography.Text type="secondary">{f.basis}</Typography.Text>
                ),
            },
          ]}
        />
      )}
      <Modal title="忽略標題欄不一致" open={ignoring} onOk={ignore} okText="忽略" onCancel={() => setIgnoring(false)} destroyOnHidden>
        <Typography.Paragraph type="secondary">忽略後，這個版本送審不會被擋下；審核人會看到忽略的原因。重新檢查或簽入新檔案後失效。</Typography.Paragraph>
        <Form form={form} layout="vertical">
          <Form.Item name="reason" label="原因" rules={[{ required: true, whitespace: true, message: "請填寫原因" }]}>
            <Input.TextArea rows={3} placeholder="例如：客戶要求沿用原標題欄格式" maxLength={1000} />
          </Form.Item>
        </Form>
      </Modal>
    </Card>
  );
}
