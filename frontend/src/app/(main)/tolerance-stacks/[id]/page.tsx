"use client";

import { CheckCircleOutlined, CopyOutlined, DownloadOutlined, FileTextOutlined, SaveOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Col, Descriptions, Input, InputNumber, Popconfirm, Row, Space, Tag, Tooltip, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import ToleranceStackEditor, { draftNumbers, fromDrafts, toDrafts, type TsConverted, type TsDraft } from "@/components/ToleranceStackEditor";
import TsAdvanced from "@/components/tolstack/TsAdvanced";
import ToCalcModal from "@/components/tolstack/ToCalcModal";
import TsResultCard from "@/components/TsResultCard";
import { TsResultTag, TsStatusTag } from "@/components/TsTags";
import {
  api,
  tsCalc,
  tsFmt,
  TS_RESULT,
  type ToleranceStack,
  type TsAllocation,
  type TsAnalysis,
  type TsCalc,
  type TsGdtType,
  type TsSpc,
} from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

interface Header {
  title: string;
  description: string;
  unit: string;
  req_lower: number | null;
  req_upper: number | null;
  delta_t: number | null;
  mc_runs: number;
  mc_seed: number;
  shim_step: number | null;
}

interface Live {
  calc: TsCalc;
  hot: TsCalc | null;
  items: TsConverted[];
}

/** 和後端 clean_items 一樣略過空白列，讓結果對回草稿列。 */
const blank = (r: TsDraft) => !r.label.trim() && !r.nominal.trim() && !r.document && !(r.kind === "gdt" && r.gdt_value.trim());
function align<T>(rows: TsDraft[], vals: T[] | undefined): (T | null)[] {
  let k = 0;
  return rows.map((r) => (blank(r) ? null : (vals?.[k++] ?? null)));
}

function headerOf(r: ToleranceStack): Header {
  return {
    title: r.title,
    description: r.description,
    unit: r.unit,
    req_lower: r.req_lower,
    req_upper: r.req_upper,
    delta_t: r.delta_t ?? null,
    mc_runs: r.mc_runs ?? 100000,
    mc_seed: r.mc_seed ?? 1,
    shim_step: r.shim_step ?? null,
  };
}

export default function ToleranceStackPage() {
  const { id } = useParams<{ id: string }>();
  const user = useCurrentUser();
  const router = useRouter();
  const { message } = App.useApp();
  const [s, setS] = useState<ToleranceStack | null>(null);
  const [rows, setRows] = useState<TsDraft[]>([]);
  const [header, setHeader] = useState<Header>({
    title: "",
    description: "",
    unit: "mm",
    req_lower: null,
    req_upper: null,
    delta_t: null,
    mc_runs: 100000,
    mc_seed: 1,
    shim_step: null,
  });
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [gdtTypes, setGdtTypes] = useState<TsGdtType[]>([]);
  const [live, setLive] = useState<Live | null>(null);
  const [liveError, setLiveError] = useState("");
  const [analysis, setAnalysis] = useState<TsAnalysis | null>(null);
  const [method, setMethod] = useState<"wc" | "rss">("wc");
  const [running, setRunning] = useState(false);
  const [toCalc, setToCalc] = useState(false);
  const seq = useRef(0);

  const apply = useCallback((r: ToleranceStack) => {
    setS(r);
    setRows(toDrafts(r.items ?? []));
    setHeader(headerOf(r));
    setLive(null);
    setLiveError("");
    setDirty(false);
  }, []);

  useEffect(() => {
    api<{ gdt_types: TsGdtType[] }>("/api/tolerance-stacks/templates")
      .then((r) => setGdtTypes(r.gdt_types))
      .catch(() => undefined);
  }, []);

  // 已儲存內容的公差分配與墊片分級
  useEffect(() => {
    if (!s) return;
    api<TsAnalysis>(`/api/tolerance-stacks/${s.id}/allocate?method=${method}`)
      .then(setAnalysis)
      .catch(() => setAnalysis(null));
  }, [s, method]);

  // 編輯中：送後端即時計算（一般公差、幾何公差換算與分佈、SPC 都以後端為準）
  useEffect(() => {
    if (!dirty) return;
    const my = ++seq.current;
    const t = setTimeout(() => {
      api<TsCalc & { hot: TsCalc | null; items: TsConverted[] }>("/api/tolerance-stacks/calc", {
        method: "POST",
        json: { req_lower: header.req_lower, req_upper: header.req_upper, delta_t: header.delta_t, items: fromDrafts(rows) },
      })
        .then((r) => {
          if (my !== seq.current) return;
          setLive({ calc: r, hot: r.hot, items: r.items });
          setLiveError("");
        })
        .catch((e) => my === seq.current && setLiveError((e as Error).message));
    }, 350);
    return () => clearTimeout(t);
  }, [dirty, rows, header.req_lower, header.req_upper, header.delta_t]);

  const load = useCallback(() => {
    api<ToleranceStack>(`/api/tolerance-stacks/${id}`)
      .then(apply)
      .catch((e) => message.error(e.message));
  }, [id, apply, message]);
  useEffect(load, [load]);

  const quick = useMemo(() => tsCalc(draftNumbers(rows), header.req_lower, header.req_upper), [rows, header.req_lower, header.req_upper]);

  const save = useCallback(async () => {
    if (!s) return null;
    if (header.req_lower !== null && header.req_upper !== null && header.req_upper < header.req_lower) {
      message.error("設計要求上限不能小於下限");
      return null;
    }
    setSaving(true);
    try {
      const r = await api<ToleranceStack>(`/api/tolerance-stacks/${s.id}`, { method: "PUT", json: { ...header, items: fromDrafts(rows) } });
      apply(r);
      message.success("已儲存");
      return r;
    } catch (e) {
      message.error((e as Error).message);
      return null;
    } finally {
      setSaving(false);
    }
  }, [s, header, rows, apply, message]);

  if (!s) return <Card loading />;
  const editable = !!s.can_edit;
  const change = (patch: Partial<Header>) => {
    setHeader((h) => ({ ...h, ...patch }));
    setDirty(true);
  };

  const simulate = async () => {
    if (dirty && !(await save())) return;
    setRunning(true);
    try {
      apply(await api<ToleranceStack>(`/api/tolerance-stacks/${s.id}/simulate`, { method: "POST" }));
      message.success("模擬完成");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setRunning(false);
    }
  };

  const applyAllocation = (a: TsAllocation) => {
    const idx = rows.map((r, i) => (blank(r) ? -1 : i)).filter((i) => i >= 0);
    const next = rows.map((r) => ({ ...r }));
    for (const it of a.items) {
      const i = idx[it.index];
      if (i === undefined) continue;
      const r = next[i];
      const up = Number(r.upper_tol) || 0;
      const lo = Number(r.lower_tol) || 0;
      const center = r.kind === "general" ? 0 : (up + lo) / 2;
      const f = (v: number) => String(Math.round(v * 10000) / 10000);
      next[i] = { ...r, kind: "dim", upper_tol: f(center + it.suggested_half), lower_tol: f(center - it.suggested_half) };
    }
    setRows(next);
    setDirty(true);
    message.info("已套用建議公差，請確認後儲存");
  };

  const post = async (path: string, done: string) => {
    try {
      const r = await api<ToleranceStack>(`/api/tolerance-stacks/${s.id}/${path}`, { method: "POST" });
      if (path === "copy") {
        message.success(`已複製成 ${r.number}`);
        router.push(`/tolerance-stacks/${r.id}`);
        return;
      }
      apply(r);
      message.success(done);
    } catch (e) {
      message.error((e as Error).message);
    }
  };

  const confirm = async () => {
    if (dirty && !(await save())) return;
    await post("confirm", "已確認公差分析");
  };

  const remove = async () => {
    try {
      await api(`/api/tolerance-stacks/${s.id}`, { method: "DELETE" });
      message.success("已刪除");
      router.push("/tolerance-stacks");
    } catch (e) {
      message.error((e as Error).message);
    }
  };

  const saved = { ...s.calc, contributions: s.items?.map((it) => it.contribution ?? null), stats: s.items?.map((it) => it.stat ?? null) };
  const calc: TsCalc = editable && dirty ? (live?.calc ?? quick) : saved;
  const hot: TsCalc | null = editable && dirty ? (live?.hot ?? null) : (s.calc_hot ?? null);
  const shown = calc;
  const worst = (a: string, b: string) => (["fail", "statistical", "pass", ""].find((x) => x === a || x === b) ?? "") as TsCalc["result"];
  const overall = hot ? worst(calc.result, hot.result) : calc.result;
  const verdict = editable ? { status: s.status, result: overall } : s;
  const converted: (TsConverted | null)[] =
    editable && dirty ? (live ? align(rows, live.items) : rows.map(() => null)) : (s.items ?? []).map((it) => ({ nominal: it.nominal, upper_tol: it.upper_tol, lower_tol: it.lower_tol }));
  const spcInfo: (TsSpc | null)[] = editable && dirty ? [] : (s.items ?? []).map((it) => it.spc ?? null);
  const contribs = editable && dirty && live ? align(rows, calc.contributions) : shown.contributions;
  const stats = editable && dirty && live ? align(rows, calc.stats) : shown.stats;

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card
        title={
          <Space wrap>
            <span>
              {s.number} {s.title}
            </span>
            <TsResultTag s={verdict} />
            <TsStatusTag s={s} />
          </Space>
        }
        extra={
          <Space wrap>
            {editable && (
              <>
                <Button icon={<SaveOutlined />} loading={saving} disabled={!dirty} onClick={save} data-testid="ts-save">
                  儲存
                </Button>
                <Popconfirm
                  title="確認這張公差分析？"
                  description="會記下組立與各零件目前的發行版次；之後改版發行會標示需重新確認。"
                  onConfirm={confirm}
                  disabled={!rows.length || overall === "fail"}
                >
                  <Button type="primary" icon={<CheckCircleOutlined />} disabled={!rows.length || overall === "fail"} data-testid="ts-confirm">
                    確認
                  </Button>
                </Popconfirm>
              </>
            )}
            {editable && (
              <Button icon={<FileTextOutlined />} onClick={() => setToCalc(true)} disabled={dirty} data-testid="ts-to-calc">
                寫入計算書
              </Button>
            )}
            {s.can_reopen && (
              <Button onClick={() => post("reopen", "已重新開啟")} data-testid="ts-reopen">
                重新開啟
              </Button>
            )}
            {canEdit(user) && (
              <Button icon={<CopyOutlined />} onClick={() => post("copy", "")} data-testid="ts-copy">
                複製
              </Button>
            )}
            <Button icon={<DownloadOutlined />} href={`/api/tolerance-stacks/${s.id}/export.xlsx`} data-testid="ts-export">
              匯出
            </Button>
            {s.can_delete && (
              <Popconfirm title="刪除這張公差分析？" onConfirm={remove}>
                <Button danger>刪除</Button>
              </Popconfirm>
            )}
          </Space>
        }
      >
        {s.stale && (
          <Alert
            type="warning"
            showIcon
            style={{ marginBottom: 12 }}
            data-testid="ts-stale"
            message="確認後有文件改版發行，請檢查尺寸是否仍正確，再重新開啟並確認"
            description={
              <ul style={{ margin: 0, paddingInlineStart: 18 }}>
                {s.changes.map((c) => (
                  <li key={c.document_id}>
                    <Link href={`/documents/${c.document_id}`}>{c.text}</Link>　{c.title}
                  </li>
                ))}
              </ul>
            }
          />
        )}
        {editable && liveError && dirty && (
          <Alert type="warning" showIcon style={{ marginBottom: 12 }} message={`即時計算：${liveError}`} data-testid="ts-live-error" />
        )}
        {editable && overall === "fail" && (
          <Alert
            type="error"
            showIcon
            style={{ marginBottom: 12 }}
            message={`統計 3σ 範圍也超出設計要求${hot && hot.result === "fail" && calc.result !== "fail" ? "（運轉溫度）" : ""}，判定為不合格；可看下方「公差分配」的建議`}
          />
        )}
        <Descriptions size="small" column={{ xs: 1, md: 2 }} bordered>
          <Descriptions.Item label="組立">
            <Link href={`/documents/${s.document.id}?tab=ts`}>
              {s.document.doc_number} {s.document.title}
            </Link>
            {s.document.released_revision ? `（最新發行 ${s.document.released_revision} 版）` : "（未發行）"}
          </Descriptions.Item>
          <Descriptions.Item label="專案">{s.project ? `${s.project.code} ${s.project.name}` : "—"}</Descriptions.Item>
          <Descriptions.Item label="標題">
            {editable ? <Input value={header.title} maxLength={255} onChange={(e) => change({ title: e.target.value })} /> : s.title}
          </Descriptions.Item>
          <Descriptions.Item label="設計要求">
            {editable ? (
              <Space>
                <InputNumber
                  value={header.req_lower}
                  step={0.01}
                  placeholder="下限"
                  style={{ width: 110 }}
                  onChange={(v) => change({ req_lower: v ?? null })}
                  data-testid="ts-edit-lower"
                />
                ～
                <InputNumber
                  value={header.req_upper}
                  step={0.01}
                  placeholder="上限"
                  style={{ width: 110 }}
                  onChange={(v) => change({ req_upper: v ?? null })}
                  data-testid="ts-edit-upper"
                />
                <Input value={header.unit} maxLength={16} style={{ width: 64 }} onChange={(e) => change({ unit: e.target.value })} />
              </Space>
            ) : s.req_lower === null && s.req_upper === null ? (
              "未設定"
            ) : (
              `${s.req_lower ?? "−∞"} ～ ${s.req_upper ?? "+∞"} ${s.unit}`
            )}
          </Descriptions.Item>
          <Descriptions.Item label={<Tooltip title="運轉溫度和 20 °C 的差；有填線膨脹係數的項目會加上 α·L·ΔT">溫度差 ΔT</Tooltip>}>
            {editable ? (
              <Space>
                <InputNumber
                  value={header.delta_t}
                  step={5}
                  min={-100}
                  max={200}
                  placeholder="不修正"
                  style={{ width: 110 }}
                  onChange={(v) => change({ delta_t: v ?? null })}
                  data-testid="ts-delta-t"
                />
                °C
              </Space>
            ) : s.delta_t ? (
              `${s.delta_t} °C`
            ) : (
              "—"
            )}
            {hot && (
              <Typography.Text type="secondary" style={{ marginLeft: 8, fontSize: 12 }} data-testid="ts-hot">
                運轉溫度：統計 {hot.rss ? `${tsFmt(hot.rss.min)} ～ ${tsFmt(hot.rss.max)}` : "—"}　{hot.result ? TS_RESULT[hot.result].label : "未判定"}
              </Typography.Text>
            )}
          </Descriptions.Item>
          <Descriptions.Item label="模擬與墊片">
            {editable ? (
              <Space wrap>
                次數
                <InputNumber
                  value={header.mc_runs}
                  step={10000}
                  min={1000}
                  max={1000000}
                  style={{ width: 110 }}
                  onChange={(v) => change({ mc_runs: v ?? 100000 })}
                  data-testid="ts-mc-runs"
                />
                種子
                <InputNumber value={header.mc_seed} min={1} style={{ width: 70 }} onChange={(v) => change({ mc_seed: v ?? 1 })} />
                墊片級距
                <InputNumber
                  value={header.shim_step}
                  step={0.01}
                  min={0.001}
                  placeholder="自動"
                  style={{ width: 90 }}
                  onChange={(v) => change({ shim_step: v ?? null })}
                  data-testid="ts-shim-step"
                />
              </Space>
            ) : (
              `${(s.mc_runs ?? 100000).toLocaleString()} 次、種子 ${s.mc_seed ?? 1}${s.shim_step ? `、墊片級距 ${s.shim_step}` : ""}`
            )}
          </Descriptions.Item>
          {(s.template_name || s.calc_document) && (
            <Descriptions.Item label="範本／計算書" span={2}>
              <Space wrap>
                {s.template_name && <Tag>{s.template_name}</Tag>}
                {s.calc_document && (
                  <Link href={`/documents/${s.calc_document.id}?tab=calc`} data-testid="ts-calc-link">
                    {s.calc_document.doc_number} {s.calc_document.title}
                  </Link>
                )}
              </Space>
            </Descriptions.Item>
          )}
          <Descriptions.Item label="建立人">
            {s.created_by?.display_name ?? "—"}　{dayjs(s.created_at).format("YYYY-MM-DD")}
          </Descriptions.Item>
          <Descriptions.Item label="確認">
            {s.confirmed_by ? (
              <>
                {s.confirmed_by.display_name}　{dayjs(s.confirmed_at).format("YYYY-MM-DD HH:mm")}
                {s.confirmed_revision && `（組立 ${s.confirmed_revision} 版）`}
              </>
            ) : (
              "—"
            )}
          </Descriptions.Item>
          <Descriptions.Item label="說明" span={2}>
            {editable ? (
              <Input.TextArea
                value={header.description}
                autoSize={{ minRows: 2, maxRows: 6 }}
                placeholder="例：封閉尺寸為軸承外環端面到軸承座蓋的軸向間隙，正值為間隙"
                onChange={(e) => change({ description: e.target.value })}
              />
            ) : (
              <Typography.Paragraph style={{ whiteSpace: "pre-wrap", margin: 0 }}>{s.description || "—"}</Typography.Paragraph>
            )}
          </Descriptions.Item>
        </Descriptions>
      </Card>
      <Row gutter={[16, 16]}>
        <Col span={24}>
          <Card size="small" title={`尺寸鏈（${rows.length} 項）`} extra={<Typography.Text type="secondary">＋ 使封閉尺寸變大，− 使它變小</Typography.Text>}>
            <ToleranceStackEditor
              rows={rows}
              editable={editable}
              unit={header.unit}
              contributions={contribs}
              converted={converted}
              stats={stats}
              spcInfo={spcInfo}
              gdtTypes={gdtTypes}
              onChange={(r) => {
                setRows(r);
                setDirty(true);
              }}
            />
          </Card>
        </Col>
        <Col span={24}>
          <TsResultCard
            calc={shown}
            labels={rows.map((r) => r.label)}
            reqLower={editable ? header.req_lower : s.req_lower}
            reqUpper={editable ? header.req_upper : s.req_upper}
            unit={header.unit}
            live={editable && dirty}
          />
        </Col>
        <Col span={24}>
          <Card size="small" title="蒙地卡羅、公差分配與墊片" extra={dirty ? <Typography.Text type="secondary">以已儲存的內容計算</Typography.Text> : null}>
            <TsAdvanced
              mc={s.mc}
              analysis={analysis}
              method={method}
              onMethod={setMethod}
              reqLower={s.req_lower}
              reqUpper={s.req_upper}
              unit={s.unit}
              editable={editable}
              running={running}
              onRun={simulate}
              onApply={applyAllocation}
            />
          </Card>
        </Col>
      </Row>
      <ToCalcModal
        open={toCalc}
        stack={s}
        onClose={() => setToCalc(false)}
        onDone={(r) => {
          setToCalc(false);
          apply(r);
        }}
      />
    </Space>
  );
}
