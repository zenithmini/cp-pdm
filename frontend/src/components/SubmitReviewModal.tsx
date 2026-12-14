"use client";

import { Alert, App, Form, Input, List, Modal, Tag, Typography } from "antd";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, DOC_TYPES, type AnnotationPrecheck, type BomTree, type CalcPrecheck, type DfmPrecheck, type DrPrecheck, type FmeaPrecheck, type GatePrecheck, type Review, type ReusePrecheck, type ScPrecheck, type SubmitChecklist, type TitleblockInfo } from "@/lib/api";
import { ScStateTag } from "./DocSelfCheck";
import PrecheckPanel from "./ai/PrecheckPanel";
import SubmitChecklistPanel, { missingCount } from "./SubmitChecklistPanel";

export interface SubmitDoc {
  id: number;
  doc_number: string;
  title: string;
  doc_type: keyof typeof DOC_TYPES;
  version: string;
}

/** 送審文件發行：可以一次送多份。 */
export default function SubmitReviewModal({
  docs,
  open,
  onClose,
}: {
  docs: SubmitDoc[];
  open: boolean;
  onClose: () => void;
}) {
  const router = useRouter();
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [saving, setSaving] = useState(false);
  const [unresolved, setUnresolved] = useState<string[]>([]);
  const [tbIssues, setTbIssues] = useState<{ number: string; messages: string[]; error: boolean }[]>([]);
  const [tbBlock, setTbBlock] = useState(false);
  const [checklist, setChecklist] = useState<SubmitChecklist | null>(null);
  const [checked, setChecked] = useState<string[]>([]);
  const [calc, setCalc] = useState<CalcPrecheck | null>(null);
  const [dr, setDr] = useState<DrPrecheck | null>(null);
  const [sc, setSc] = useState<ScPrecheck | null>(null);
  const [fm, setFm] = useState<FmeaPrecheck | null>(null);
  const [dfm, setDfm] = useState<DfmPrecheck | null>(null);
  const [ru, setRu] = useState<ReusePrecheck | null>(null);
  const [an, setAn] = useState<AnnotationPrecheck | null>(null);
  const [gate, setGate] = useState<GatePrecheck | null>(null);

  // BOM 有未對應的行時提醒（不阻擋送審）；docs 每次 render 都是新陣列，用 id 串當依賴
  const docKey = docs.map((d) => d.id).join(",");
  useEffect(() => {
    if (!open) return;
    const targets = docs.filter((d) => d.doc_type === "model_3d" || d.doc_type === "drawing_2d");
    Promise.all(
      targets.map((d) =>
        api<BomTree>(`/api/documents/${d.id}/bom`)
          .then((t) => (t.unresolved ? `${d.doc_number}（${t.unresolved} 行）` : null))
          .catch(() => null),
      ),
    ).then((r) => setUnresolved(r.filter((x): x is string => !!x)));
    // 送審前檢查（P32）：適用的檢查表與必看設計經驗
    setChecked([]);
    api<SubmitChecklist>(`/api/lessons/for-submit?document_ids=${docKey}`)
      .then((c) => setChecklist(c.enabled && (c.checklists.length || c.lessons.length) ? c : null))
      .catch(() => setChecklist(null));
    // 計算書檢查（P34）：關聯的計算書待確認、計算書本身有 NG
    api<CalcPrecheck>(`/api/calcs/precheck?${docs.map((d) => `document_ids=${d.id}`).join("&")}`)
      .then(setCalc)
      .catch(() => setCalc(null));
    // 設計審查待辦（P36）：文件還有未結案的審查待辦
    api<DrPrecheck>(`/api/design-reviews/precheck?${docs.map((d) => `document_ids=${d.id}`).join("&")}`)
      .then(setDr)
      .catch(() => setDr(null));
    // 逐份自檢（P39）：每份文件的自檢表要完成
    api<ScPrecheck>(`/api/self-checks/precheck?${docs.map((d) => `document_ids=${d.id}`).join("&")}`)
      .then((r) => setSc(r.enabled && r.items.length ? r : null))
      .catch(() => setSc(null));
    // DFMEA（P40）：送審文件的 AP＝H 項目要有對策
    api<FmeaPrecheck>(`/api/fmeas/precheck?${docs.map((d) => `document_ids=${d.id}`).join("&")}`)
      .then((r) => setFm(r.enabled && r.items.length ? r : null))
      .catch(() => setFm(null));
    // DFM 檢查（P53）：未完成或有未解決的必須項目
    api<DfmPrecheck>(`/api/dfm/precheck?${docs.map((d) => `document_ids=${d.id}`).join("&")}`)
      .then((r) => setDfm(r.enabled && r.items.length ? r : null))
      .catch(() => setDfm(null));
    // 限用料號（P41）：BOM 含限用件時提示或擋下
    api<ReusePrecheck>(`/api/reuse/precheck?${docs.map((d) => `document_ids=${d.id}`).join("&")}`)
      .then((r) => setRu(r.enabled && r.items.length ? r : null))
      .catch(() => setRu(null));
    // 設計階段閘門（P57）：文件屬於的交付階段之前，還有閘門沒通過
    api<GatePrecheck>(`/api/gates/precheck?${docs.map((d) => `document_ids=${d.id}`).join("&")}`)
      .then((r) => setGate(r.enabled && r.items.length ? r : null))
      .catch(() => setGate(null));
    // 圖面標註檢查（P50）：標註不符合公司製圖規範、尚未放行
    api<AnnotationPrecheck>(`/api/drawing-standards/precheck?${docs.map((d) => `document_ids=${d.id}`).join("&")}`)
      .then((r) => setAn(r.enabled && r.items.length ? r : null))
      .catch(() => setAn(null));
    // 標題欄檢查（P23）：送出時後端會重跑過時的檢查，這裡先顯示目前結果
    Promise.all(
      docs
        .filter((d) => d.doc_type === "drawing_2d")
        .map((d) =>
          api<TitleblockInfo>(`/api/documents/${d.id}/titleblock`)
            .then((t) => ({ d, t }))
            .catch(() => null),
        ),
    ).then((rows) => {
      const issues = [];
      let block = false;
      for (const x of rows) {
        if (!x || !x.t.check || x.t.check.ignored) continue;
        block = block || x.t.block_submit;
        const msgs = x.t.check.findings.filter((f) => f.level !== "info").map((f) => f.message);
        if (msgs.length) issues.push({ number: x.d.doc_number, messages: msgs, error: x.t.check.status === "mismatch" });
      }
      setTbIssues(issues);
      setTbBlock(block);
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, docKey]);

  async function submit() {
    const v = await form.validateFields();
    setSaving(true);
    try {
      const r = await api<Review>("/api/reviews", {
        method: "POST",
        json: { document_ids: docs.map((d) => d.id), title: v.title ?? "", comment: v.comment ?? "", checklist_confirmed: checked },
      });
      message.success(`已送審：${r.number}，目前在「${r.current_step_name}」`);
      form.resetFields();
      onClose();
      router.push(`/reviews/${r.id}`);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  const missing = missingCount(checklist, checked);
  const calcBlocked = !!calc?.blocked;
  const drBlocked = !!dr?.blocked;
  const scBlocked = !!sc?.enforce && sc.missing > 0;
  const fmBlocked = !!fm?.blocked;
  const dfmBlocked = !!dfm?.blocked;
  const ruBlocked = !!ru?.blocked;
  const anBlocked = !!an?.blocked;
  const gateBlocked = !!gate?.blocked;
  const blocked = (!!checklist?.enforce && missing > 0) || calcBlocked || drBlocked || scBlocked || fmBlocked || dfmBlocked || ruBlocked || anBlocked || gateBlocked;

  return (
    <Modal
      title="送審發行"
      width={720}
      open={open}
      onOk={submit}
      okText={gateBlocked ? "送出（設計閘門未通過）" : anBlocked ? "送出（圖面標註不符合規範）" : dfmBlocked ? "送出（DFM 檢查未完成）" : fmBlocked ? "送出（DFMEA 有 H 項目沒有對策）" : scBlocked ? `送出（${sc!.missing} 份未完成自檢）` : calcBlocked ? "送出（計算書待確認）" : drBlocked ? "送出（審查待辦未結案）" : blocked ? `送出（還有 ${missing} 項未勾）` : "送出"}
      okButtonProps={{ disabled: blocked }}
      confirmLoading={saving}
      onCancel={onClose}
      destroyOnHidden
    >
      <List
        size="small"
        bordered
        style={{ marginBottom: 16 }}
        dataSource={docs}
        renderItem={(d) => (
          <List.Item>
            <span>
              <strong>{d.doc_number}</strong> {d.title}
            </span>
            <span>
              <Tag>{DOC_TYPES[d.doc_type]}</Tag>
              <Tag color="blue">{d.version}</Tag>
            </span>
          </List.Item>
        )}
      />
      {unresolved.length > 0 && (
        <Alert
          style={{ marginBottom: 16 }}
          type="warning"
          showIcon
          message="BOM 有未對應的行"
          description={`${unresolved.join("、")} 的 BOM 有料號找不到對應的文件或外購件。仍可送審，但建議先在 BOM 分頁處理。`}
        />
      )}
      {tbIssues.length > 0 && (
        <Alert
          style={{ marginBottom: 16 }}
          type={tbBlock && tbIssues.some((i) => i.error) ? "error" : "warning"}
          showIcon
          data-testid="submit-titleblock"
          message={
            tbBlock && tbIssues.some((i) => i.error)
              ? "標題欄與系統不一致：管理員已設定不一致時不能送審"
              : "標題欄與系統資料不一致"
          }
          description={
            <ul style={{ margin: 0, paddingLeft: 18 }}>
              {tbIssues.map((i) => (
                <li key={i.number}>
                  <strong>{i.number}</strong>：{i.messages.join("；")}
                </li>
              ))}
            </ul>
          }
        />
      )}
      {calc && calc.pending.length > 0 && (
        <Alert
          style={{ marginBottom: 16 }}
          type={calc.blocked ? "error" : "warning"}
          showIcon
          data-testid="submit-calcs"
          message={calc.blocked ? "計算書待確認：管理員已設定待確認時不能送審" : "關聯的計算書待確認"}
          description={
            <ul style={{ margin: 0, paddingLeft: 18 }}>
              {calc.pending.map((p) => (
                <li key={p.link_id}>
                  <strong>{p.full_number}</strong>：計算書{" "}
                  <Link href={`/documents/${p.document_id}?tab=calc`} target="_blank">
                    {p.calc.full_number} {p.calc.title}
                  </Link>{" "}
                  {p.status === "unreleased" ? "尚未發行" : `上次確認在 ${p.checked_revision ?? "—"} 版`}
                </li>
              ))}
            </ul>
          }
        />
      )}
      {calc && calc.ng.length > 0 && (
        <Alert
          style={{ marginBottom: 16 }}
          type="warning"
          showIcon
          data-testid="submit-calc-ng"
          message="計算結果有 NG 項目"
          description={calc.ng.map((n) => `${n.full_number}：${n.items.join("、")}`).join("；") + "。仍可送審，請在送審說明交代。"}
        />
      )}
      {dr && dr.items.length > 0 && (
        <Alert
          style={{ marginBottom: 16 }}
          type={dr.blocked ? "error" : "warning"}
          showIcon
          data-testid="submit-dr"
          message={dr.blocked ? "設計審查待辦未結案：管理員已設定未結案時不能送審" : `設計審查還有 ${dr.items.length} 項待辦未結案`}
          description={
            <ul style={{ margin: 0, paddingLeft: 18 }}>
              {dr.items.map((a) => (
                <li key={a.id}>
                  <strong>{a.for_document.full_number}</strong>：
                  <Link href={`/design-reviews/${a.review_id}`} target="_blank">
                    {a.label}
                  </Link>{" "}
                  {a.title}（{a.owner?.display_name ?? "未指派"}
                  {a.due_date ? `，期限 ${a.due_date}` : ""}）
                </li>
              ))}
            </ul>
          }
        />
      )}
      {gate && (
        <Alert
          style={{ marginBottom: 16 }}
          type={gate.blocked ? "error" : "warning"}
          showIcon
          data-testid="submit-gates"
          message={gate.blocked ? "設計階段閘門未通過：管理員已設定未通過時不能送審" : "前面階段的設計閘門還沒通過"}
          description={
            <ul style={{ margin: 0, paddingLeft: 18 }}>
              {gate.items.map((g) => (
                <li key={`${g.project.id}-${g.stage_key}`}>
                  <strong>{g.for_document.full_number}</strong> 屬於「{g.for_stage}」，但 {g.project.code} 的{" "}
                  <Link href={g.link} target="_blank">
                    {g.stage}
                  </Link>{" "}
                  閘門{g.status_label}
                </li>
              ))}
            </ul>
          }
        />
      )}
      {an && (
        <Alert
          style={{ marginBottom: 16 }}
          type={an.blocked ? "error" : "warning"}
          showIcon
          data-testid="submit-annotations"
          message={`圖面標註不符合公司製圖規範${an.blocked ? "，修正或放行後才能送審" : "，建議修正"}`}
          description={
            <ul style={{ margin: 0, paddingLeft: 18 }}>
              {an.items.map((x) => (
                <li key={x.document_id}>
                  <Link href={`/documents/${x.document_id}?tab=annotations`} target="_blank">
                    {x.full_number}
                  </Link>
                  ：{x.messages.slice(0, 3).join("；")}
                  {x.messages.length > 3 ? ` 等 ${x.messages.length} 項` : ""}
                </li>
              ))}
            </ul>
          }
        />
      )}
      {ru && (
        <Alert
          style={{ marginBottom: 16 }}
          type={ru.blocked ? "error" : "warning"}
          showIcon
          data-testid="submit-reuse"
          message={`BOM 含${ru.items.some((x) => x.lines.some((l) => l.reason && l.reason !== "restricted")) ? "限用或停產" : "限用"}料號${ru.blocked ? "，改用建議料號後才能送審" : "，建議改用建議料號"}`}
          description={
            <ul style={{ margin: 0, paddingLeft: 18 }}>
              {ru.items.map((x) => (
                <li key={x.document_id}>
                  <Link href={`/documents/${x.document_id}?tab=bom`} target="_blank">
                    {x.full_number}
                  </Link>
                  ：
                  {x.lines
                    .map(
                      (ln) =>
                        `${ln.number} ${ln.name}${ln.reason && ln.reason !== "restricted" ? ` ${ln.note}` : ""}${ln.alt_number ? `（建議改用 ${ln.alt_number}）` : ""}`,
                    )
                    .join("、")}
                </li>
              ))}
            </ul>
          }
        />
      )}
      {fm && (
        <Alert
          style={{ marginBottom: 16 }}
          type="error"
          showIcon
          data-testid="submit-fmea"
          message="DFMEA 有 AP＝H 的項目沒有對策，填寫對策後才能送審"
          description={
            <ul style={{ margin: 0, paddingLeft: 18 }}>
              {fm.items.map((x) => (
                <li key={x.id}>
                  <strong>{x.full_number}</strong>：
                  <Link href={`/fmeas/${x.id}`} target="_blank">
                    {x.number}
                  </Link>{" "}
                  {x.title}（{x.missing} 項：{x.rows.join("、")}）
                </li>
              ))}
            </ul>
          }
        />
      )}
      {dfm && (
        <Alert
          style={{ marginBottom: 16 }}
          type={dfm.blocked ? "error" : "warning"}
          showIcon
          data-testid="submit-dfm"
          message={dfm.blocked ? "DFM 檢查未完成或有必須項目不符合，處理後才能送審" : "DFM 檢查尚未完成"}
          description={
            <ul style={{ margin: 0, paddingLeft: 18 }}>
              {dfm.items.map((x) => (
                <li key={x.document_id}>
                  <Link href={`/documents/${x.document_id}?tab=dfm`} target="_blank">
                    {x.full_number}
                  </Link>{" "}
                  {x.title}：{x.reasons.join("、")}
                </li>
              ))}
            </ul>
          }
        />
      )}
      {sc && (
        <Alert
          style={{ marginBottom: 16 }}
          type={sc.missing ? (sc.enforce ? "error" : "warning") : "success"}
          showIcon
          data-testid="submit-sc"
          message={sc.missing ? `${sc.missing} 份文件尚未完成自檢${sc.enforce ? "，完成後才能送審" : ""}` : "每份文件都已完成自檢"}
          description={
            <ul style={{ margin: 0, paddingLeft: 18 }}>
              {sc.items.map((r) => (
                <li key={r.document_id}>
                  <Link href={`/documents/${r.document_id}?tab=selfcheck`} target="_blank" data-testid={`submit-sc-${r.document_id}`}>
                    {r.full_number}
                  </Link>{" "}
                  {r.title}：<ScStateTag state={r.state} />
                  {r.needs_sync && <Typography.Text type="warning"> 需更新項目</Typography.Text>}
                </li>
              ))}
            </ul>
          }
        />
      )}
      {checklist && <SubmitChecklistPanel data={checklist} checked={checked} onChange={setChecked} multi={docs.length > 1} />}
      <div style={{ marginBottom: 16 }}>
        <PrecheckPanel documentIds={docs.map((d) => d.id)} />
      </div>
      <Form form={form} layout="vertical">
        <Form.Item name="title" label="審核單標題" extra="留空則用第一份文件的圖號與名稱">
          <Input maxLength={255} />
        </Form.Item>
        <Form.Item name="comment" label="送審說明">
          <Input.TextArea rows={3} placeholder="例如：修改內容、注意事項" />
        </Form.Item>
      </Form>
      <div style={{ color: "#888", fontSize: 12 }}>送審後文件會鎖定，直到審核通過（自動發行）、退回或撤回。</div>
    </Modal>
  );
}
