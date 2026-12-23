"use client";

import { DownloadOutlined, FileExcelOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Checkbox, DatePicker, Descriptions, Input, InputNumber, Modal, Select, Space, Tag, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import PrecisionItemCard from "@/components/precision/PrecisionItemCard";
import { canEdit, useCurrentUser } from "@/lib/session";
import { api, authUrl, PRECISION_GROUPS, PRECISION_RESULT, PRECISION_STATUS, type GaugeBrief, type PrecisionGroup, type PrecisionTest } from "@/lib/api";

export default function PrecisionTestPage() {
  const { id } = useParams<{ id: string }>();
  const { message } = App.useApp();
  const user = useCurrentUser();
  const editor = canEdit(user);
  const [t, setT] = useState<PrecisionTest | null>(null);
  const [gauges, setGauges] = useState<GaugeBrief[]>([]);
  const [approveOpen, setApproveOpen] = useState(false);
  const [devNote, setDevNote] = useState("");
  const [confirmLoose, setConfirmLoose] = useState(false);
  const [reasonOpen, setReasonOpen] = useState<"" | "reopen" | "cancel">("");
  const [reason, setReason] = useState("");

  const load = useCallback(() => {
    api<PrecisionTest>(`/api/precision-tests/${id}`).then(setT).catch((e) => message.error(e.message));
  }, [id, message]);
  useEffect(load, [load]);
  useEffect(() => {
    api<GaugeBrief[]>("/api/gauges?kind=measuring").then(setGauges).catch(() => setGauges([]));
  }, []);

  async function act(path: string, json?: unknown) {
    try {
      setT(await api<PrecisionTest>(`/api/precision-tests/${id}${path}`, { method: path ? "POST" : "PUT", json }));
      return true;
    } catch (e) {
      message.error((e as Error).message);
      return false;
    }
  }
  const header = (json: Record<string, unknown>) =>
    api<PrecisionTest>(`/api/precision-tests/${id}`, { method: "PUT", json })
      .then(setT)
      .catch((e) => message.error(e.message));

  if (!t) return <Card loading />;
  const editable = !!t.can_edit;
  const loose = t.items.filter((x) => !x.na && x.loosened.length);
  const fails = t.items.filter((x) => !x.na && x.judge === "fail");
  return (
    <div data-testid="pt-detail">
      <Card
        title={
          <Space wrap>
            <span>精度檢驗 {t.number}</span>
            <Tag color={PRECISION_STATUS[t.status].color} data-testid="pt-status">
              {t.status_label}
            </Tag>
            {t.comp_job && (
              <Link href={`/index-comp/${t.comp_job.id}`} data-testid="pt-comp-job">
                <Tag color="purple">再驗：{t.comp_job.number}</Tag>
              </Link>
            )}
            {(t.comp_jobs ?? []).map((c) => (
              <Link key={c.id} href={`/index-comp/${c.id}`}>
                <Tag color="blue">補償：{c.number}</Tag>
              </Link>
            ))}
            {t.result && (
              <Tag color={PRECISION_RESULT[t.result].color} data-testid="pt-result">
                {t.result_label}
              </Tag>
            )}
          </Space>
        }
        extra={
          <Space wrap>
            <Button icon={<DownloadOutlined />} href={authUrl(`/api/precision-tests/${t.id}/pdf`)} target="_blank" data-testid="pt-pdf">
              報告 PDF（{t.lang_label}）
            </Button>
            <Button icon={<FileExcelOutlined />} href={authUrl(`/api/precision-tests/${t.id}/export.xlsx`)}>
              Excel
            </Button>
            {editable && (
              <Button type="primary" disabled={t.problems.length > 0} onClick={() => act("/complete")} data-testid="pt-complete">
                完成量測
              </Button>
            )}
            {t.status === "completed" && t.can_approve && (
              <Button type="primary" onClick={() => (setDevNote(""), setConfirmLoose(false), setApproveOpen(true))} data-testid="pt-approve">
                核准
              </Button>
            )}
            {((t.status === "completed" && editor) || (t.status === "approved" && t.can_approve)) && (
              <Button onClick={() => (setReason(""), setReasonOpen("reopen"))} data-testid="pt-reopen">
                重開
              </Button>
            )}
            {editor && t.status !== "cancelled" && (t.status !== "approved" || t.can_approve) && (
              <Button danger onClick={() => (setReason(""), setReasonOpen("cancel"))}>
                作廢
              </Button>
            )}
          </Space>
        }
      >
        <Descriptions size="small" column={{ xs: 1, md: 3 }}>
          <Descriptions.Item label="機台">
            <Link href={`/machines/${t.machine.id}`}>{t.machine.serial}</Link>
            {t.machine.customer && `（${t.machine.customer}）`}
          </Descriptions.Item>
          <Descriptions.Item label="機種">
            {t.machine.model && (
              <Link href={`/precision-tests/templates/${t.machine.model.id}`}>
                {t.machine.model.doc_number} {t.machine.model.title}
              </Link>
            )}
            {t.template_now !== null && t.template_now !== t.template_rev && (
              <Tag color="orange" style={{ marginLeft: 6 }}>
                範本已改為第 {t.template_now} 版（本單用第 {t.template_rev} 版）
              </Tag>
            )}
          </Descriptions.Item>
          <Descriptions.Item label="報告語言">{t.lang_label}</Descriptions.Item>
          <Descriptions.Item label="檢驗日期">
            <DatePicker size="small" disabled={!editable} value={t.tested_on ? dayjs(t.tested_on) : null} onChange={(d) => header({ tested_on: d ? d.format("YYYY-MM-DD") : null })} />
          </Descriptions.Item>
          <Descriptions.Item label="環境溫度">
            <InputNumber size="small" disabled={!editable} defaultValue={t.ambient_temp ?? undefined} addonAfter="°C" style={{ width: 130 }}
              onBlur={(e) => {
                const v = e.target.value === "" ? null : Number(e.target.value);
                if (v !== t.ambient_temp) header({ ambient_temp: v });
              }} data-testid="pt-ambient" />
          </Descriptions.Item>
          <Descriptions.Item label="檢驗人">{t.tested_by?.display_name}</Descriptions.Item>
          <Descriptions.Item label="量具" span={3}>
            <Select
              mode="multiple"
              size="small"
              disabled={!editable}
              style={{ minWidth: 360 }}
              placeholder="選擇使用的量具（雷射干涉儀、量表、電子水平儀…）"
              value={t.gauge_ids}
              optionFilterProp="label"
              onChange={(ids) => header({ gauge_ids: ids })}
              options={[
                ...gauges.map((g) => ({ value: g.id, label: `${g.number} ${g.name}` })),
                ...t.gauges.filter((g) => !gauges.some((x) => x.id === g.id)).map((g) => ({ value: g.id, label: `${g.number} ${g.name}` })),
              ]}
            />
            {t.gauges.filter((g) => g.expired).map((g) => (
              <Tag key={g.id} color="orange" style={{ marginLeft: 6 }}>
                {g.number} 校正已過期（{g.next_due_on}）
              </Tag>
            ))}
          </Descriptions.Item>
          {t.approved_by && <Descriptions.Item label="核准">{`${t.approved_by.display_name} ${dayjs(t.approved_at).format("YYYY-MM-DD HH:mm")}`}</Descriptions.Item>}
          {t.deviation_note && <Descriptions.Item label="特採說明" span={2}>{t.deviation_note}</Descriptions.Item>}
          {t.cancel_reason && <Descriptions.Item label="作廢原因">{t.cancel_reason}</Descriptions.Item>}
        </Descriptions>
        {t.note && <Typography.Paragraph type="secondary" style={{ marginBottom: 0 }}>{t.note}</Typography.Paragraph>}
        {t.problems.length > 0 && (
          <Alert type="info" showIcon style={{ marginTop: 8 }} message={`還有 ${t.problems.length} 項要處理才能完成`} description={t.problems.slice(0, 6).join("；")} data-testid="pt-problems" />
        )}
      </Card>

      {(Object.keys(PRECISION_GROUPS) as PrecisionGroup[]).map((g) => {
        const its = t.items.filter((x) => x.group === g);
        if (!its.length) return null;
        return (
          <Card key={g} title={PRECISION_GROUPS[g]} size="small" style={{ marginTop: 12 }} styles={{ body: { padding: 0 } }} data-testid={`pt-group-${g}`}>
            {its.map((it) => (
              <PrecisionItemCard key={it.id} test={t} item={it} editable={editable} canComp={editor && !t.comp_job} onChange={setT} />
            ))}
          </Card>
        );
      })}

      <Modal title={`核准 ${t.number}`} open={approveOpen} onCancel={() => setApproveOpen(false)} okText="核准" okButtonProps={{ "data-testid": "pt-approve-ok" } as never}
        onOk={async () => {
          if (await act("/approve", { deviation_note: devNote, confirm_loosened: confirmLoose })) setApproveOpen(false);
        }}>
        {fails.length > 0 && (
          <>
            <Alert type="error" showIcon message={`不合格：${fails.map((x) => x.name).join("、")}`} style={{ marginBottom: 8 }} />
            <Input.TextArea rows={3} placeholder="特採說明（必填）" value={devNote} onChange={(e) => setDevNote(e.target.value)} data-testid="pt-deviation" />
          </>
        )}
        {loose.length > 0 && (
          <div style={{ marginTop: 8 }}>
            <Alert type="warning" showIcon message="以下項目放寬了機種範本的容許值" description={loose.map((x) => `${x.name}：${x.spec_text}（${x.override_reason}）`).join("；")} />
            <Checkbox checked={confirmLoose} onChange={(e) => setConfirmLoose(e.target.checked)} style={{ marginTop: 6 }} data-testid="pt-confirm-loose">
              我已確認放寬的容許值
            </Checkbox>
          </div>
        )}
        {!fails.length && !loose.length && <Typography.Text>全部項目合格，核准後報告會放進出貨文件包。</Typography.Text>}
      </Modal>
      <Modal title={reasonOpen === "reopen" ? "重開檢驗單" : "作廢檢驗單"} open={!!reasonOpen} onCancel={() => setReasonOpen("")}
        onOk={async () => {
          if (await act(`/${reasonOpen}`, { reason })) setReasonOpen("");
        }}>
        <Input placeholder={reasonOpen === "reopen" ? "重開原因（已核准的必填）" : "作廢原因"} value={reason} onChange={(e) => setReason(e.target.value)} data-testid="pt-reason" />
      </Modal>
    </div>
  );
}
