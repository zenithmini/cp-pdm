"use client";

import { ArrowLeftOutlined, DownloadOutlined } from "@ant-design/icons";
import { SpecialTag } from "@/components/ControlPlan";
import { Alert, App, Button, Card, Descriptions, Image, Input, Modal, Space, Spin, Table, Tag, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { loadMeasuringGauges } from "@/components/Gauges";
import QualityFromSource from "@/components/QualityFromSource";
import { WiStepView } from "@/components/WorkInstructionTab";
import { api, authUrl, WI_CHECK_KINDS, type AssemblyCheck, type AssemblyRecord, type GaugeBrief } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

const RESULT: Record<string, { label: string; color: string }> = {
  pass: { label: "OK", color: "green" },
  fail: { label: "NG", color: "red" },
  na: { label: "不適用", color: "default" },
};

function fmt(at: string | null | undefined) {
  return at ? dayjs(at).format("YYYY-MM-DD HH:mm") : "";
}

const OPEN_LABEL: Record<string, [string, string, string]> = {
  preload: ["preload", "開啟預壓調整", "查看預壓調整"],
  clamp: ["clamp", "開啟夾緊測試", "查看夾緊測試"],
  lube: ["lube", "開啟加注紀錄", "查看加注紀錄"],
};

function PreloadOpen({ recordId, seq, k, text, canOpen, kind }: { recordId: number; seq: number; k: string; text?: string; canOpen: boolean; kind: string }) {
  const router = useRouter();
  const { message } = App.useApp();
  const [path, openLabel, viewLabel] = OPEN_LABEL[kind];
  return (
    <>
      {text && <div>{text}</div>}
      {canOpen && (
        <Button
          size="small"
          data-testid={`asm-${kind}-web`}
          onClick={async () => {
            try {
              const p = await api<{ id: number }>(`/api/assembly/records/${recordId}/steps/${seq}/${path}?key=${encodeURIComponent(k)}`, { method: "POST" });
              router.push(`/${path}/${p.id}`);
            } catch (e) {
              message.error((e as Error).message);
            }
          }}
        >
          {text ? viewLabel : openLabel}
        </Button>
      )}
    </>
  );
}

export default function AssemblyRecordPage() {
  const { id } = useParams<{ id: string }>();
  const user = useCurrentUser();
  const { message } = App.useApp();
  const [r, setR] = useState<AssemblyRecord | null>(null);
  const [dlg, setDlg] = useState<"deviation" | "reopen" | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [gauges, setGauges] = useState<Record<number, GaugeBrief>>({});

  const load = useCallback(() => {
    api<AssemblyRecord>(`/api/assembly/records/${id}`)
      .then(setR)
      .catch((e) => message.error(e.message));
  }, [id, message]);
  useEffect(load, [load]);
  const hasGauge = !!r?.steps.some((s) => s.checks.some((c) => c.entry?.gauge_id));
  useEffect(() => {
    if (hasGauge)
      loadMeasuringGauges()
        .then((rows) => setGauges(Object.fromEntries(rows.map((g) => [g.id, g]))))
        .catch(() => undefined);
  }, [hasGauge]);

  if (!r) return <Spin />;
  const allDone = r.done === r.step_total;
  const submit = async () => {
    setBusy(true);
    try {
      const url = dlg === "reopen" ? `/api/assembly/records/${r.id}/reopen` : `/api/assembly/records/${r.id}/complete`;
      setR(await api<AssemblyRecord>(url, { method: "POST", json: dlg === "reopen" ? { reason: text } : { deviation_note: text } }));
      message.success(dlg === "reopen" ? "已重新開啟" : "已特採放行並完成");
      setDlg(null);
      setText("");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Space direction="vertical" style={{ width: "100%" }} data-testid="asm-record">
      <Card
        title={
          <Space>
            <Link href="/assembly">
              <ArrowLeftOutlined />
            </Link>
            <span>組裝紀錄 {r.number}</span>
            <Tag color={r.status === "completed" ? "green" : "processing"}>{r.status_label}</Tag>
            {r.deviation && <Tag color="orange">特採放行</Tag>}
          </Space>
        }
        extra={
          <Space>
            <QualityFromSource sourceType="assembly_record" sourceId={r.id} enabled={r.fail > 0 || !!r.deviation_note} />
            {r.status === "in_progress" && (
              <Button href={`/shop?r=${r.id}`} target="_blank">
                在現場平板開啟
              </Button>
            )}
            {r.status === "in_progress" && allDone && r.fail > 0 && canEdit(user) && (
              <Button type="primary" danger onClick={() => setDlg("deviation")} data-testid="asm-deviation">
                特採放行
              </Button>
            )}
            {r.status === "completed" && user?.role === "admin" && (
              <Button onClick={() => setDlg("reopen")} data-testid="asm-reopen">
                重新開啟
              </Button>
            )}
            <Button icon={<DownloadOutlined />} href={authUrl(`/api/assembly/records/${r.id}/export.xlsx`)} data-testid="asm-export">
              匯出 Excel
            </Button>
          </Space>
        }
      >
        <Descriptions size="small" column={3}>
          <Descriptions.Item label="機台">
            <Link href={`/machines/${r.machine.id}`}>{r.machine.serial}</Link> {r.machine.customer}
          </Descriptions.Item>
          <Descriptions.Item label="文件">
            <Link href={`/documents/${r.document.id}?tab=wi`}>{r.document.full_number}</Link> {r.document.title}
          </Descriptions.Item>
          <Descriptions.Item label="作業指導書">
            {r.wi.number} 第 {r.wi.rev} 版（依 {r.based_on_revision} 版）
          </Descriptions.Item>
          <Descriptions.Item label="進度">
            {r.done}/{r.step_total} 步{r.fail > 0 && <Tag color="red" style={{ marginLeft: 8 }}>NG {r.fail}</Tag>}
          </Descriptions.Item>
          <Descriptions.Item label="開始">
            {r.started_by} {fmt(r.started_at)}
          </Descriptions.Item>
          <Descriptions.Item label="完成">{r.completed_by ? `${r.completed_by} ${fmt(r.completed_at)}` : "—"}</Descriptions.Item>
        </Descriptions>
        {r.deviation_note && <Alert type="warning" showIcon message={`特採放行（${r.deviation_by}）：${r.deviation_note}`} />}
        {r.status === "in_progress" && allDone && r.fail > 0 && (
          <Alert type="error" showIcon message={`全部步驟已完成，但有 ${r.fail} 個 NG 項目，需要工程師特採放行才能完成。`} />
        )}
      </Card>
      {r.steps.map((s) => (
        <WiStepView
          key={s.seq}
          step={s}
          model={r.model}
          extra={
            <>
              <Table<AssemblyCheck>
                rowKey="key"
                size="small"
                pagination={false}
                dataSource={s.checks}
                locale={{ emptyText: "這一步沒有檢查項" }}
                columns={[
                  {
                    title: "檢查項",
                    render: (_, c) => (
                      <>
                        <SpecialTag mark={c.special} />
                        {c.label}
                      </>
                    ),
                  },
                  { title: "種類", width: 60, render: (_, c) => WI_CHECK_KINDS[c.kind] },
                  { title: "規格", width: 170, render: (_, c) => c.spec || "—" },
                  {
                    title: "實測／內容",
                    width: 120,
                    render: (_, c) =>
                      c.kind === "preload" || c.kind === "clamp" || c.kind === "lube" ? (
                        <PreloadOpen recordId={r.id} seq={s.seq} k={c.key} text={c.entry?.text} canOpen={r.status === "in_progress" || !!c.entry} kind={c.kind} />
                      ) : c.entry ? (
                        c.entry.value != null ? `${c.entry.value} ${c.unit}` : c.entry.text || ""
                      ) : (
                        <Typography.Text type="secondary">未填</Typography.Text>
                      ),
                  },
                  {
                    title: "判定",
                    width: 70,
                    render: (_, c) => (c.entry?.result ? <Tag color={RESULT[c.entry.result].color}>{RESULT[c.entry.result].label}</Tag> : ""),
                  },
                  {
                    title: "量具",
                    width: 130,
                    render: (_, c) => {
                      const g = c.entry?.gauge_id ? gauges[c.entry.gauge_id] : null;
                      return c.entry?.gauge_id ? <Link href={`/gauges/${c.entry.gauge_id}`}>{g ? `${g.number} ${g.name}` : "量具"}</Link> : "";
                    },
                  },
                  { title: "說明", render: (_, c) => c.entry?.note },
                  { title: "照片", width: 70, render: (_, c) => (c.entry?.photo_url ? <Image src={c.entry.photo_url} width={48} alt="" /> : "") },
                  { title: "填寫", width: 140, render: (_, c) => (c.entry ? `${c.entry.by} ${dayjs(c.entry.at).format("MM-DD HH:mm")}` : "") },
                ]}
              />
              <div style={{ marginTop: 8 }}>
                {s.done ? (
                  <Tag color="green">
                    已完成：{s.done.by} {fmt(s.done.at)}
                  </Tag>
                ) : (
                  <Tag>未完成{s.missing.length ? `（${s.missing.join("、")}）` : ""}</Tag>
                )}
              </div>
            </>
          }
        />
      ))}
      <Modal
        title={dlg === "reopen" ? "重新開啟組裝紀錄" : "特採放行"}
        open={dlg !== null}
        onCancel={() => setDlg(null)}
        onOk={submit}
        okText={dlg === "reopen" ? "重新開啟" : "特採放行並完成"}
        okButtonProps={{ disabled: !text.trim(), loading: busy, "data-testid": "asm-dlg-ok" } as never}
        destroyOnClose
      >
        <Input.TextArea
          rows={3}
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder={dlg === "reopen" ? "重新開啟的原因" : "特採原因（例：跳動 0.007 mm 經品保確認在客戶允收範圍）"}
          data-testid="asm-dlg-text"
        />
      </Modal>
    </Space>
  );
}
