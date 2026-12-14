"use client";

import { CheckCircleOutlined, ReloadOutlined, SafetyCertificateOutlined, WarningOutlined } from "@ant-design/icons";
import { Alert, App, Button, Descriptions, Empty, Form, Input, Modal, Space, Table, Tag, Tooltip, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { ANNOTATION_STATUS, api, type AnnotationCheckInfo, type AnnotationFinding, type Annotations } from "@/lib/api";

const LEVEL = {
  error: { label: "錯誤", color: "red" },
  warning: { label: "提示", color: "orange" },
} as const;

const ANN_ROWS: { key: keyof Annotations; label: string }[] = [
  { key: "general_tol", label: "一般公差" },
  { key: "roughness", label: "表面粗糙度" },
  { key: "fit", label: "配合公差" },
  { key: "tolerances", label: "± 公差" },
  { key: "heat", label: "熱處理" },
  { key: "hardness", label: "硬度" },
  { key: "thread", label: "螺紋" },
  { key: "materials", label: "材質" },
];

type FitDev = { text: string; size: number; code: string; upper: number; lower: number };
const sgn = (v: number) => (v > 0 ? `+${v}` : `${v}`);

export function AnnotationSummary({ a, fitDevs }: { a: Annotations; fitDevs?: FitDev[] }) {
  return (
    <Descriptions size="small" column={{ xs: 1, md: 2 }} bordered data-testid="ann-summary">
      {ANN_ROWS.map(({ key, label }) => {
        const vals = (a[key] as string[] | undefined) ?? [];
        return (
          <Descriptions.Item key={key} label={label}>
            {vals.length ? (
              <Space size={[4, 4]} wrap>
                {vals.slice(0, 20).map((v) => (
                  <Tag key={v} style={{ marginInlineEnd: 0 }}>
                    {v}
                  </Tag>
                ))}
                {vals.length > 20 && <Typography.Text type="secondary">等 {vals.length} 種</Typography.Text>}
              </Space>
            ) : (
              <Typography.Text type="secondary">—</Typography.Text>
            )}
            {key === "fit" && (fitDevs?.length || a.fit_pair?.length) ? (
              <div style={{ marginTop: 6 }} data-testid="ann-fit-devs">
                {fitDevs?.map((d) => (
                  <div key={d.text} style={{ fontSize: 12 }}>
                    {d.text}：
                    <Typography.Text strong>
                      {sgn(d.upper)}／{sgn(d.lower)} μm
                    </Typography.Text>
                    <Typography.Text type="secondary">
                      （{(d.size + d.lower / 1000).toFixed(3)}～{(d.size + d.upper / 1000).toFixed(3)} mm）
                    </Typography.Text>
                  </div>
                ))}
                {a.fit_pair?.map((fp) => {
                  const [h, sh] = fp.split("/");
                  return (
                    <div key={fp} style={{ fontSize: 12 }}>
                      <Link href={`/mech-calc?tool=fit&hole=${encodeURIComponent(h)}&shaft=${encodeURIComponent(sh)}`}>開啟配合查表 {fp}</Link>
                    </div>
                  );
                })}
              </div>
            ) : null}
            {key === "materials" && a.item_material ? (
              <Typography.Text type="secondary" style={{ marginLeft: 8 }}>
                料號材質 {a.item_material}
              </Typography.Text>
            ) : null}
          </Descriptions.Item>
        );
      })}
    </Descriptions>
  );
}

export function FindingTable({
  findings,
  pageHref,
  testid,
}: {
  findings: AnnotationFinding[];
  pageHref?: (page: number) => string;
  testid?: string;
}) {
  return (
    <Table<AnnotationFinding>
      data-testid={testid}
      rowKey={(f, i) => `${f.code}-${f.value}-${i}`}
      size="small"
      pagination={false}
      dataSource={findings}
      columns={[
        { title: "等級", width: 70, render: (_, f) => <Tag color={LEVEL[f.level].color}>{LEVEL[f.level].label}</Tag> },
        { title: "規則", width: 150, render: (_, f) => f.rule },
        {
          title: "說明",
          render: (_, f) => (
            <>
              <div>
                {f.message}
                {f.count > 1 && <Typography.Text type="secondary">（{f.count} 處）</Typography.Text>}
              </div>
              {f.snippet && (
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  {f.snippet}
                </Typography.Text>
              )}
            </>
          ),
        },
        {
          title: "依據",
          width: 170,
          render: (_, f) =>
            f.standard || f.clause ? (
              <Space direction="vertical" size={0}>
                {f.standard && <Link href={`/documents/${f.standard.id}`}>{f.standard.full_number || f.standard.title}</Link>}
                {f.clause && <Typography.Text type="secondary" style={{ fontSize: 12 }}>{f.clause}</Typography.Text>}
              </Space>
            ) : (
              "—"
            ),
        },
        {
          title: "位置",
          width: 80,
          render: (_, f) => (f.page ? pageHref ? <a href={pageHref(f.page)}>第 {f.page} 頁</a> : `第 ${f.page} 頁` : "—"),
        },
      ]}
    />
  );
}

/** 文件頁「標註檢查」分頁（P50）。 */
export default function DocAnnotations({ docId, canCheck, onChanged }: { docId: number; canCheck: boolean; onChanged?: () => void }) {
  const { message } = App.useApp();
  const [info, setInfo] = useState<AnnotationCheckInfo | null>(null);
  const [busy, setBusy] = useState(false);
  const [waiving, setWaiving] = useState(false);
  const [form] = Form.useForm();

  const load = useCallback(async () => setInfo(await api<AnnotationCheckInfo>(`/api/documents/${docId}/annotations`)), [docId]);
  useEffect(() => {
    load().catch(() => setInfo(null));
  }, [load]);

  if (!info) return null;
  const c = info.check;

  async function recheck() {
    setBusy(true);
    try {
      setInfo(await api<AnnotationCheckInfo>(`/api/documents/${docId}/annotations/check`, { method: "POST" }));
      message.success("已重新檢查");
      onChanged?.();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function waive() {
    const v = await form.validateFields();
    try {
      setInfo(await api<AnnotationCheckInfo>(`/api/documents/${docId}/annotations/waive`, { method: "POST", json: v }));
      setWaiving(false);
      message.success("已放行");
      onChanged?.();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  const st = c ? ANNOTATION_STATUS[c.status] : null;
  const pageHref = (p: number) => `/documents/${docId}?tab=preview&page=${p}${info.version_id ? `&version=${info.version_id}` : ""}`;
  return (
    <div data-testid="doc-annotations">
      <Space wrap style={{ marginBottom: 12, width: "100%", justifyContent: "space-between" }}>
        <Space wrap>
          {st ? (
            <Tag
              data-testid="ann-status"
              color={c!.waived ? "default" : st.color}
              icon={c!.status === "ok" ? <CheckCircleOutlined /> : c!.status === "error" || c!.status === "warning" ? <WarningOutlined /> : undefined}
            >
              {st.label}
            </Tag>
          ) : (
            <Tag>尚未檢查</Tag>
          )}
          {c?.waived && <Tag icon={<SafetyCertificateOutlined />}>已放行</Tag>}
          {c && (
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {info.version_label} 版・錯誤 {c.errors}・提示 {c.warnings}・{dayjs(c.checked_at).format("MM-DD HH:mm")}
            </Typography.Text>
          )}
          {info.mode === "off" && <Tag>管理員已關閉送審檢查</Tag>}
        </Space>
        <Space>
          <Link href="/drawing-standards">標註規範</Link>
          {canCheck && (
            <Button size="small" icon={<ReloadOutlined />} loading={busy} onClick={recheck} data-testid="ann-recheck">
              重新檢查
            </Button>
          )}
          {canCheck && c && c.status === "error" && !c.waived && (
            <Button size="small" danger icon={<SafetyCertificateOutlined />} onClick={() => setWaiving(true)} data-testid="ann-waive">
              放行
            </Button>
          )}
        </Space>
      </Space>
      {!c && <Empty description="這個版本還沒有檢查結果" />}
      {c?.status === "no_text" && <Alert type="info" showIcon message="圖面讀不到文字（沒有文字層，OCR 也沒有結果），無法檢查標註。" />}
      {c?.waived && (
        <Alert
          style={{ marginBottom: 8 }}
          type="info"
          showIcon
          message={`${c.waived_by} 已放行（${c.waived_at ? dayjs(c.waived_at).format("YYYY-MM-DD HH:mm") : ""}）：${c.waive_reason}`}
        />
      )}
      {c && c.status === "error" && !c.waived && info.mode === "block" && (
        <Alert style={{ marginBottom: 8 }} type="error" showIcon message="管理員已設定標註錯誤時不能送審：請修正圖面後簽入，或寫明原因放行。" />
      )}
      {c && c.findings.length > 0 && (
        <div style={{ marginBottom: 12 }}>
          <FindingTable findings={c.findings} pageHref={pageHref} testid="ann-findings" />
        </div>
      )}
      {c && c.status === "ok" && (
        <Typography.Paragraph type="secondary">
          <CheckCircleOutlined /> 圖面標註符合目前所有啟用的規則。
        </Typography.Paragraph>
      )}
      {c && !["no_text", "unsupported", "failed"].includes(c.status) && (
        <>
          <Typography.Title level={5} style={{ marginTop: 8 }}>
            抽出的標註
            <Tooltip title="從 PDF 文字層或 OCR 讀出的文字判斷；圖形符號（粗糙度三角形、幾何公差框）讀不到">
              <Typography.Text type="secondary" style={{ fontSize: 12, fontWeight: "normal", marginLeft: 8 }}>
                只讀文字
              </Typography.Text>
            </Tooltip>
          </Typography.Title>
          <AnnotationSummary a={c.annotations} fitDevs={c.fit_deviations} />
        </>
      )}
      <Modal
        title="放行標註檢查"
        open={waiving}
        onOk={waive}
        okText="放行"
        okButtonProps={{ "data-testid": "ann-waive-ok" } as never}
        onCancel={() => setWaiving(false)}
        destroyOnHidden
      >
        <Typography.Paragraph type="secondary">放行後這個版本送審不會被擋下，審核人會看到原因；之後如果多出新的錯誤，放行會失效。</Typography.Paragraph>
        <Form form={form} layout="vertical" preserve={false}>
          <Form.Item name="reason" label="原因" rules={[{ required: true, whitespace: true, message: "請填寫原因" }]}>
            <Input.TextArea rows={3} placeholder="例如：客戶圖面指定 Ra2.5" maxLength={1000} data-testid="ann-waive-reason" />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
}
