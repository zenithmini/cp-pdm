"use client";

// P100：一組夾緊器的量測輸入：保持扭矩（扭矩－角位移點）、角度偏移、動作時間、壓力與洩漏、耐久。
// 輸入時即時評估，顯示判定、滑動扭矩、安全係數與曲線。

import { PlusOutlined } from "@ant-design/icons";
import { Alert, Button, Col, Descriptions, Input, InputNumber, Row, Segmented, Space, Table, Tag, Typography } from "antd";
import { useEffect, useMemo, useState } from "react";
import HoldingChart from "@/components/clamp/HoldingChart";
import { api, CLAMP_JUDGE, type ClampData, type ClampItem, type ClampPreview, type ClampResults, type ClampTest } from "@/lib/api";

type Form = {
  unit: "um" | "sec";
  holding: [number | null, number | null][];
  shift: string;
  tc: string;
  tr: string;
  leak: { supply: number | null; p_start: number | null; p_end: number | null; minutes: number | null };
  cycles: { count: number | null; holding_after: number | null };
  note: string;
};

const join = (a?: number[]) => (a ?? []).join(", ");
const nums = (s: string) =>
  s
    .split(/[,，\s]+/)
    .filter(Boolean)
    .map(Number)
    .filter((x) => Number.isFinite(x));

function init(it: ClampItem): Form {
  const d = it.data;
  const rows: [number | null, number | null][] = (d?.holding ?? []).map((p) => [p[0], p[1]]);
  while (rows.length < 8) rows.push([null, null]);
  return {
    unit: d?.unit ?? "um",
    holding: rows,
    shift: join(d?.shift),
    tc: join(d?.timing.clamp),
    tr: join(d?.timing.release),
    leak: d?.leak ?? { supply: it.clamper.pressure, p_start: null, p_end: null, minutes: null },
    cycles: d?.cycles ?? { count: null, holding_after: null },
    note: it.note ?? "",
  };
}

function data(f: Form): Partial<ClampData> {
  return {
    unit: f.unit,
    holding: f.holding.filter((p) => p[0] !== null && p[1] !== null) as number[][],
    shift: nums(f.shift),
    timing: { clamp: nums(f.tc), release: nums(f.tr) },
    leak: f.leak,
    cycles: f.cycles,
  };
}

export function ResultLines({ res }: { res: ClampResults }) {
  const h = res.holding;
  return (
    <Space direction="vertical" size={2} data-testid="cl-result">
      {h && (
        <span data-testid="cl-slip" style={{ color: h.judge === "fail" ? "#cf1322" : undefined }}>
          保持扭矩 {h.slipped ? "" : "≥ "}
          <b>{h.slip_torque} N·m</b>
          {h.sf !== null && `（安全係數 ${h.sf}）`}
          {h.stiffness !== null && `、夾緊剛性 ${h.stiffness} N·m/arcmin`}
          {h.notes.length > 0 && `：${h.notes.join("、")}`}
        </span>
      )}
      {res.shift && <span style={{ color: res.shift.judge === "fail" ? "#cf1322" : undefined }}>角度偏移最大 {res.shift.max}″</span>}
      {res.timing && (
        <span style={{ color: res.timing.judge === "fail" ? "#cf1322" : undefined }}>
          {res.timing.clamp && `夾緊 平均 ${res.timing.clamp.mean}／最大 ${res.timing.clamp.max} ms`}
          {res.timing.clamp && res.timing.release && "；"}
          {res.timing.release && `釋放 平均 ${res.timing.release.mean}／最大 ${res.timing.release.max} ms`}
        </span>
      )}
      {res.leak && (
        <span style={{ color: res.leak.judge === "fail" ? "#cf1322" : undefined }}>
          {res.leak.supply !== null && `供給 ${res.leak.supply} MPa、`}保壓 {res.leak.minutes} 分鐘壓降 {res.leak.drop} MPa
        </span>
      )}
      {res.cycles && (
        <span style={{ color: res.cycles.judge === "fail" ? "#cf1322" : undefined }}>
          耐久 {res.cycles.count} 次{res.cycles.decay !== null && `，保持扭矩衰退 ${res.cycles.decay}%`}
        </span>
      )}
      {res._missing?.length ? <Typography.Text type="warning">未量：{res._missing.join("、")}</Typography.Text> : null}
    </Space>
  );
}

export default function ClamperForm({ test, item, tablet, onSaved }: { test: ClampTest; item: ClampItem; tablet?: boolean; onSaved: (t: ClampTest) => void }) {
  const c = item.clamper;
  const its = c.items;
  const [f, setF] = useState<Form>(() => init(item));
  const [pv, setPv] = useState<ClampPreview | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const size = tablet ? "large" : "middle";
  const w = tablet ? 170 : 120;
  const json = useMemo(() => data(f), [f]);
  useEffect(() => {
    const h = setTimeout(() => {
      api<ClampPreview>(`/api/clamp/${test.id}/preview`, { method: "POST", json: { key: c.key, data: json } })
        .then((p) => (setPv(p), setErr("")))
        .catch((e) => setErr(e.message));
    }, 300);
    return () => clearTimeout(h);
  }, [json, test.id, c.key]);
  const set = (p: Partial<Form>) => setF((o) => ({ ...o, ...p }));
  const setPt = (i: number, k: 0 | 1, v: number | null) =>
    setF((o) => {
      const h = o.holding.map((p) => [...p] as [number | null, number | null]);
      h[i][k] = v;
      return { ...o, holding: h };
    });
  const opt = (k: keyof typeof its) => (its[k].required ? "" : "（選填）");
  const unitLabel = f.unit === "um" ? "量錶讀值（µm）" : "角位移（″）";
  const hold = pv?.results.holding;

  async function save() {
    setBusy(true);
    try {
      onSaved(await api<ClampTest>(`/api/clamp/${test.id}/items/${c.key}`, { method: "PUT", json: { data: json, note: f.note } }));
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div data-testid="cl-form" data-key={c.key} style={{ fontSize: tablet ? 18 : undefined }}>
      <Space wrap style={{ marginBottom: 8 }}>
        <Typography.Text type="secondary">
          設計扭矩 {c.design_torque ?? "—"} N·m、量錶半徑 {c.indicator_r} mm、滑動門檻 {its.holding.threshold as number}″
          {c.pressure !== null && `、額定壓力 ${c.pressure} MPa`}
        </Typography.Text>
        <Segmented
          size={size}
          value={f.unit}
          onChange={(v) => set({ unit: v as "um" | "sec" })}
          options={[
            { value: "um", label: "量錶 µm" },
            { value: "sec", label: "角秒 ″" },
          ]}
          data-testid="cl-unit"
        />
      </Space>
      <Row gutter={16}>
        {its.holding.enabled && (
          <Col xs={24} lg={11}>
            <div style={{ marginBottom: 4 }}>
              <b>保持扭矩{opt("holding")}</b>：逐步加扭矩，記下每點的{unitLabel}；第一點當零點
            </div>
            <Table
              size={tablet ? "middle" : "small"}
              bordered
              pagination={false}
              rowKey="i"
              dataSource={f.holding.map((_, i) => ({ i }))}
              columns={[
                { title: "#", width: 40, render: (_, r) => r.i + 1 },
                {
                  title: "扭矩（N·m）",
                  render: (_, r) => (
                    <InputNumber size={size} min={0} value={f.holding[r.i][0]} onChange={(v) => setPt(r.i, 0, v === null ? null : Number(v))} style={{ width: w }} data-testid="cl-ht" />
                  ),
                },
                {
                  title: unitLabel,
                  render: (_, r) => (
                    <InputNumber size={size} value={f.holding[r.i][1]} onChange={(v) => setPt(r.i, 1, v === null ? null : Number(v))} style={{ width: w }} data-testid="cl-ha" />
                  ),
                },
                { title: "換算（″）", width: 80, render: (_, r) => hold?.curve[r.i]?.[1] ?? "" },
              ]}
            />
            <Button size="small" icon={<PlusOutlined />} style={{ marginTop: 4 }} onClick={() => set({ holding: [...f.holding, [null, null], [null, null]] })}>
              加兩列
            </Button>
          </Col>
        )}
        <Col xs={24} lg={13}>
          {hold && hold.curve.length >= 2 && <HoldingChart series={[{ label: c.name, curve: hold.curve, threshold: hold.threshold, slip: hold.slip_torque }]} />}
          <Space direction="vertical" style={{ width: "100%", marginTop: 8 }}>
            {its.shift.enabled && (
              <div>
                <div>
                  夾緊角度偏移{opt("shift")}：各位置夾緊前後的{f.unit === "um" ? "量錶差（µm）" : "角度差（″）"}，用逗號分隔
                </div>
                <Input size={size} value={f.shift} onChange={(e) => set({ shift: e.target.value })} placeholder="例如 1.2, -0.8, 2.0" data-testid="cl-shift" />
              </div>
            )}
            {its.timing.enabled && (
              <div>
                <div>
                  動作時間{opt("timing")}（ms，各量 {its.timing.count as number} 次，逗號分隔）
                </div>
                <Space wrap>
                  <Input size={size} addonBefore="夾緊" value={f.tc} onChange={(e) => set({ tc: e.target.value })} style={{ width: tablet ? 340 : 260 }} data-testid="cl-tc" />
                  <Input size={size} addonBefore="釋放" value={f.tr} onChange={(e) => set({ tr: e.target.value })} style={{ width: tablet ? 340 : 260 }} data-testid="cl-tr" />
                </Space>
              </div>
            )}
            {its.leak.enabled && (
              <div>
                <div>壓力與洩漏{opt("leak")}</div>
                <Space wrap>
                  <InputNumber size={size} addonBefore="供給" addonAfter="MPa" value={f.leak.supply} onChange={(v) => set({ leak: { ...f.leak, supply: v === null ? null : Number(v) } })} style={{ width: 180 }} data-testid="cl-supply" />
                  <InputNumber size={size} addonBefore="保壓起始" addonAfter="MPa" value={f.leak.p_start} onChange={(v) => set({ leak: { ...f.leak, p_start: v === null ? null : Number(v) } })} style={{ width: 210 }} data-testid="cl-p0" />
                  <InputNumber size={size} addonBefore="結束" addonAfter="MPa" value={f.leak.p_end} onChange={(v) => set({ leak: { ...f.leak, p_end: v === null ? null : Number(v) } })} style={{ width: 180 }} data-testid="cl-p1" />
                  <InputNumber size={size} addonBefore="時間" addonAfter="分" placeholder={String(its.leak.hold_min ?? "")} value={f.leak.minutes} onChange={(v) => set({ leak: { ...f.leak, minutes: v === null ? null : Number(v) } })} style={{ width: 150 }} />
                </Space>
              </div>
            )}
            {its.cycles.enabled && (
              <div>
                <div>耐久動作{opt("cycles")}</div>
                <Space wrap>
                  <InputNumber size={size} addonBefore="次數" value={f.cycles.count} onChange={(v) => set({ cycles: { ...f.cycles, count: v === null ? null : Number(v) } })} style={{ width: 170 }} />
                  <InputNumber size={size} addonBefore="動作後保持扭矩" addonAfter="N·m" value={f.cycles.holding_after} onChange={(v) => set({ cycles: { ...f.cycles, holding_after: v === null ? null : Number(v) } })} style={{ width: 260 }} />
                </Space>
              </div>
            )}
          </Space>
        </Col>
      </Row>
      <Input.TextArea rows={1} placeholder="備註（選填）" value={f.note} onChange={(e) => set({ note: e.target.value })} style={{ marginTop: 8 }} />
      {err && <Alert type="error" showIcon message={err} style={{ marginTop: 8 }} />}
      {pv && (
        <Descriptions size="small" bordered column={1} style={{ marginTop: 8 }} data-testid="cl-preview">
          <Descriptions.Item label="判定">
            <Tag color={CLAMP_JUDGE[pv.judge]?.color} data-testid="cl-judge" style={tablet ? { fontSize: 18, padding: "4px 10px" } : undefined}>
              {CLAMP_JUDGE[pv.judge]?.label}
            </Tag>
          </Descriptions.Item>
          <Descriptions.Item label="結果">
            <ResultLines res={pv.results} />
          </Descriptions.Item>
        </Descriptions>
      )}
      <Button type="primary" size={size} style={{ marginTop: 12, ...(tablet ? { height: 56, fontSize: 20, minWidth: 200 } : {}) }} loading={busy} onClick={save} data-testid="cl-save">
        儲存 {c.name}
      </Button>
    </div>
  );
}
