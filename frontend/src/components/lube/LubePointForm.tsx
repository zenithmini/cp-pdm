"use client";

// P101：一個潤滑點的輸入：動作（加注、換油、補油、只檢查）、油品、批號、量，回廠時的檢查值（外觀與油位、污染與金屬粉、黏度、漏油）。
// 輸入時即時判定。

import { Alert, Button, Col, Descriptions, Input, InputNumber, Row, Segmented, Select, Space, Tag, Typography } from "antd";
import { useEffect, useMemo, useState } from "react";
import {
  api,
  LUBE_ACTIONS,
  LUBE_COLORS,
  LUBE_JUDGE,
  LUBE_LEVELS,
  LUBE_METAL,
  type LubeData,
  type LubeItem,
  type LubePreview,
  type LubeRecord,
  type LubeResults,
} from "@/lib/api";

type Form = { action: string; oil_id: number | null; lot: string; qty: number | null; data: LubeData; note: string };

const RED = "#cf1322";

export function LubeResultLines({ res, unit = "" }: { res: LubeResults; unit?: string }) {
  const line = (j: string, s: React.ReactNode, k: string) => (
    <span key={k} style={{ color: j === "fail" ? RED : undefined }}>
      {s}
    </span>
  );
  const out: React.ReactNode[] = [];
  if (res.fill)
    out.push(
      line(
        res.fill.judge,
        <>
          {res.fill.oil ?? "—"}
          {res.fill.match === "alternate" && <Tag style={{ marginLeft: 4 }}>替代品</Tag>}
          {res.fill.qty !== undefined && ` ${res.fill.qty} ${unit}`}
          {res.fill.notes.length > 0 && `：${res.fill.notes.join("、")}`}
        </>,
        "fill",
      ),
    );
  if (res.appearance)
    out.push(
      line(
        res.appearance.judge,
        `外觀 ${LUBE_COLORS[res.appearance.color ?? ""] ?? "—"}、油位 ${LUBE_LEVELS[res.appearance.level ?? ""] ?? "—"}${res.appearance.notes.length ? `：${res.appearance.notes.join("、")}` : ""}`,
        "ap",
      ),
    );
  if (res.contamination)
    out.push(
      line(
        res.contamination.judge,
        `清淨度 ${res.contamination.iso ?? "—"}${res.contamination.iso_max ? `（上限 ${res.contamination.iso_max}）` : ""}、金屬粉 ${LUBE_METAL[res.contamination.metal ?? ""] ?? "—"}${res.contamination.notes.length ? `：${res.contamination.notes.join("、")}` : ""}`,
        "ct",
      ),
    );
  if (res.viscosity)
    out.push(
      line(
        res.viscosity.judge,
        `黏度 ${res.viscosity.nu40} mm²/s${res.viscosity.ref ? `（新油 ${res.viscosity.ref}，變化 ${res.viscosity.change}%）` : ""}${res.viscosity.notes.length ? `：${res.viscosity.notes.join("、")}` : ""}`,
        "vs",
      ),
    );
  if (res.leak)
    out.push(
      line(
        res.leak.judge,
        res.leak.leak ? `漏油${res.leak.where ? `：${res.leak.where}` : ""}${res.leak.seal ? `（油封 ${res.leak.seal}）` : ""}` : "沒有漏油",
        "lk",
      ),
    );
  return (
    <Space direction="vertical" size={2} data-testid="lb-result">
      {out}
      {res._missing?.length ? <Typography.Text type="warning">未填：{res._missing.join("、")}</Typography.Text> : null}
    </Space>
  );
}

function opts(m: Record<string, string>) {
  return [{ value: "", label: "未填" }, ...Object.entries(m).map(([value, label]) => ({ value, label }))];
}

export default function LubePointForm({ rec, item, tablet, onSaved }: { rec: LubeRecord; item: LubeItem; tablet?: boolean; onSaved: (r: LubeRecord) => void }) {
  const p = item.point;
  const fillKind = rec.kind === "assembly" || rec.kind === "ship";
  const [f, setF] = useState<Form>(() => ({
    action: item.action,
    oil_id: item.oil_id ?? (item.data || item.action === "checked" ? null : p.oil_id),
    lot: item.lot,
    qty: item.qty ?? (item.data || item.action === "checked" ? null : p.qty),
    data: item.data ?? {},
    note: item.note,
  }));
  const [pv, setPv] = useState<LubePreview | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const size = tablet ? "large" : "middle";
  const fills = f.action !== "checked";
  const showChecks = rec.kind === "service" || rec.kind === "change";
  const json = useMemo(() => ({ action: f.action, oil_id: fills ? f.oil_id : null, lot: f.lot, qty: fills ? f.qty : null, data: f.data, note: f.note }), [f, fills]);
  useEffect(() => {
    const h = setTimeout(() => {
      api<LubePreview>(`/api/lube/${rec.id}/preview`, { method: "POST", json: { key: p.key, ...json } })
        .then((x) => (setPv(x), setErr("")))
        .catch((e) => setErr(e.message));
    }, 300);
    return () => clearTimeout(h);
  }, [json, rec.id, p.key]);
  const set = (x: Partial<Form>) => setF((o) => ({ ...o, ...x }));
  const setD = (x: Partial<LubeData>) => setF((o) => ({ ...o, data: { ...o.data, ...x } }));
  const ck = p.checks;
  const opt = (k: keyof typeof ck) => (ck[k].required ? "" : "（選填）");
  const specOil = p.oil;
  const alts = new Set(specOil?.alternates ?? []);
  const actions = fillKind ? ["filled", "topped"] : rec.kind === "change" ? ["changed", "topped", "checked"] : ["checked", "topped", "changed"];

  async function save() {
    setBusy(true);
    try {
      onSaved(await api<LubeRecord>(`/api/lube/${rec.id}/items/${p.key}`, { method: "PUT", json }));
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div data-testid="lb-form" data-key={p.key} style={{ fontSize: tablet ? 18 : undefined }}>
      <Typography.Paragraph type="secondary" style={{ marginBottom: 8 }}>
        {item.part_label}・{item.method_label}・指定 {specOil?.label ?? "—"}，{p.qty} {p.unit}
        {p.level && `，${p.level}`}
      </Typography.Paragraph>
      <Row gutter={16}>
        <Col xs={24} lg={showChecks ? 10 : 24}>
          <Space direction="vertical" style={{ width: "100%" }}>
            <Segmented size={size} value={f.action} onChange={(v) => set({ action: v as string })} options={actions.map((a) => ({ value: a, label: LUBE_ACTIONS[a] }))} data-testid="lb-action" />
            {fills && (
              <>
                <Select
                  size={size}
                  value={f.oil_id ?? undefined}
                  onChange={(v) => set({ oil_id: v ?? null })}
                  placeholder="油品"
                  style={{ width: "100%", maxWidth: 460 }}
                  allowClear
                  showSearch
                  optionFilterProp="label"
                  options={rec.oils.map((o) => ({
                    value: o.id,
                    label: `${o.label}${o.id === p.oil_id ? "（指定）" : alts.has(o.id) ? "（替代品）" : ""}`,
                  }))}
                  data-testid="lb-oil"
                />
                <Space wrap>
                  <InputNumber size={size} min={0} addonBefore="量" addonAfter={p.unit} value={f.qty} onChange={(v) => set({ qty: v === null ? null : Number(v) })} style={{ width: 200 }} data-testid="lb-qty" />
                  <Input size={size} addonBefore="批號" value={f.lot} onChange={(e) => set({ lot: e.target.value })} style={{ width: 240 }} data-testid="lb-lot" />
                </Space>
              </>
            )}
          </Space>
        </Col>
        {showChecks && (
          <Col xs={24} lg={14}>
            <Space direction="vertical" style={{ width: "100%" }}>
              {ck.appearance.enabled && (
                <div>
                  <div>外觀與油位{opt("appearance")}</div>
                  <Space wrap>
                    <Segmented size={size} value={f.data.color ?? ""} onChange={(v) => setD({ color: (v as string) || undefined })} options={opts(LUBE_COLORS)} data-testid="lb-color" />
                    <Segmented size={size} value={f.data.level ?? ""} onChange={(v) => setD({ level: (v as string) || undefined })} options={opts(LUBE_LEVELS)} data-testid="lb-level" />
                  </Space>
                </div>
              )}
              {ck.contamination.enabled && (
                <div>
                  <div>
                    污染與金屬粉{opt("contamination")}（清淨度上限 {ck.contamination.iso_max || "—"}）
                  </div>
                  <Space wrap>
                    <Input size={size} addonBefore="ISO 4406" placeholder="例如 18/16/13" value={f.data.iso ?? ""} onChange={(e) => setD({ iso: e.target.value || undefined })} style={{ width: 260 }} data-testid="lb-iso" />
                    <Segmented size={size} value={f.data.metal ?? ""} onChange={(v) => setD({ metal: (v as string) || undefined })} options={opts(LUBE_METAL)} data-testid="lb-metal" />
                  </Space>
                </div>
              )}
              {ck.viscosity.enabled && (
                <div>
                  <div>
                    黏度變化{opt("viscosity")}（40 °C，新油 {specOil?.nu40 ?? "—"} mm²/s，上限 ±{ck.viscosity.change_max}%）
                  </div>
                  <InputNumber size={size} min={0} addonBefore="量測" addonAfter="mm²/s" value={f.data.nu40 ?? null} onChange={(v) => setD({ nu40: v === null ? undefined : Number(v) })} style={{ width: 240 }} data-testid="lb-nu40" />
                </div>
              )}
              {ck.leak.enabled && (
                <div>
                  <div>漏油{opt("leak")}</div>
                  <Space wrap>
                    <Segmented
                      size={size}
                      value={f.data.leak === undefined ? "" : f.data.leak ? "y" : "n"}
                      onChange={(v) => setD({ leak: v === "" ? undefined : v === "y" })}
                      options={[
                        { value: "", label: "未填" },
                        { value: "n", label: "沒有漏油" },
                        { value: "y", label: "有漏油" },
                      ]}
                      data-testid="lb-leak"
                    />
                    {f.data.leak && (
                      <>
                        <Input size={size} placeholder="漏油位置" value={f.data.leak_where ?? ""} onChange={(e) => setD({ leak_where: e.target.value })} style={{ width: 200 }} data-testid="lb-leak-where" />
                        <Input size={size} placeholder="油封型號，例如 TC60x80x8" value={f.data.seal ?? ""} onChange={(e) => setD({ seal: e.target.value })} style={{ width: 240 }} data-testid="lb-seal" />
                      </>
                    )}
                  </Space>
                </div>
              )}
            </Space>
          </Col>
        )}
      </Row>
      <Input.TextArea rows={1} placeholder="備註（用替代品時寫原因）" value={f.note} onChange={(e) => set({ note: e.target.value })} style={{ marginTop: 8 }} data-testid="lb-note" />
      {err && <Alert type="error" showIcon message={err} style={{ marginTop: 8 }} />}
      {pv && (
        <Descriptions size="small" bordered column={1} style={{ marginTop: 8 }} data-testid="lb-preview">
          <Descriptions.Item label="判定">
            <Tag color={LUBE_JUDGE[pv.judge]?.color} data-testid="lb-judge" style={tablet ? { fontSize: 18, padding: "4px 10px" } : undefined}>
              {LUBE_JUDGE[pv.judge]?.label}
            </Tag>
          </Descriptions.Item>
          <Descriptions.Item label="結果">
            <LubeResultLines res={pv.results} unit={p.unit} />
          </Descriptions.Item>
        </Descriptions>
      )}
      <Button type="primary" size={size} style={{ marginTop: 12, ...(tablet ? { height: 56, fontSize: 20, minWidth: 200 } : {}) }} loading={busy} onClick={save} data-testid="lb-save">
        儲存 {p.name}
      </Button>
    </div>
  );
}
