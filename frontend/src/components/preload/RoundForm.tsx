"use client";

// P99：一回合的輸入：偏心套角度、凸輪軸向位置、各位置背隙（量錶 µm）與啟動扭矩、選填的剛性、軸承摩擦扭矩與溫升。
// 輸入時即時評估並顯示下一回合的建議。

import { Alert, Button, Col, Descriptions, Input, InputNumber, Row, Space, Table, Tag, Typography } from "antd";
import { useEffect, useMemo, useState } from "react";
import {
  api,
  PRELOAD_ITEMS,
  PRELOAD_JUDGE,
  type PreloadItemKey,
  type PreloadPreview,
  type PreloadRecord,
  type PreloadRound,
  type PreloadSuggestion,
} from "@/lib/api";

type Form = {
  ecc_angle: number | null;
  axial_pos: number | null;
  backlash_um: (number | null)[];
  torque: (number | null)[];
  stiffness: string;
  bearing_torque: number | null;
  temp: { start: number | null; end: number | null; minutes: number | null };
  note: string;
};

export const ACTION: Record<string, string> = { tighten: "縮小中心距（加預壓）", loosen: "放大中心距（放鬆）", keep: "維持目前位置", "": "" };

function blank(n: number, prev?: PreloadRound | null): Form {
  return {
    ecc_angle: prev?.suggestion?.angle ?? prev?.ecc_angle ?? null,
    axial_pos: prev?.axial_pos ?? null,
    backlash_um: Array(n).fill(null),
    torque: Array(n).fill(null),
    stiffness: "",
    bearing_torque: null,
    temp: { start: null, end: null, minutes: null },
    note: "",
  };
}

function fromRound(r: PreloadRound): Form {
  return {
    ecc_angle: r.ecc_angle,
    axial_pos: r.axial_pos,
    backlash_um: [...r.data.backlash_um],
    torque: [...r.data.torque],
    stiffness: (r.data.stiffness ?? []).map((p) => p.join(", ")).join("\n"),
    bearing_torque: r.data.bearing_torque,
    temp: { ...r.data.temp },
    note: r.note,
  };
}

function body(f: Form) {
  const stiffness = f.stiffness
    .split(/\n/)
    .map((l) => l.split(/[,\t\s]+/).filter(Boolean).map(Number))
    .filter((p) => p.length >= 2 && p.every((x) => Number.isFinite(x)));
  return {
    ecc_angle: f.ecc_angle,
    axial_pos: f.axial_pos,
    note: f.note,
    data: { backlash_um: f.backlash_um, torque: f.torque, stiffness, bearing_torque: f.bearing_torque, temp: f.temp },
  };
}

export function SuggestionCard({ s, onApply, tablet }: { s: PreloadSuggestion; onApply?: () => void; tablet?: boolean }) {
  const fs = tablet ? 20 : undefined;
  return (
    <div data-testid="pl-suggestion" style={{ background: "#f6f9ff", border: "1px solid #c7dcf7", borderRadius: 8, padding: 12, fontSize: fs }}>
      <Space wrap align="center">
        <b>下一回合建議：{ACTION[s.action]}</b>
        {s.angle !== null && (
          <span data-testid="pl-sug-angle">
            偏心套轉到 <b style={{ fontSize: tablet ? 26 : 18 }}>{s.angle}°</b>（{s.divisions! > 0 ? "+" : ""}
            {s.divisions} 格）
          </span>
        )}
        {s.da !== null && <span>中心距 {s.da > 0 ? "+" : ""}{(s.da * 1000).toFixed(1)} µm</span>}
        {s.predicted.backlash_mean !== undefined && <span>預估平均背隙 {s.predicted.backlash_mean}″</span>}
        {s.predicted.torque_mean !== undefined && <span>預估平均扭矩 {s.predicted.torque_mean} N·cm</span>}
        <Tag color={s.source === "history" ? "purple" : "default"}>
          {s.source === "history" ? `歷史回歸（${s.history.n} 組，R² ${s.history.r2}）` : "理論係數"} {s.k_used}″/mm
        </Tag>
        {onApply && s.angle !== null && s.action !== "keep" && (
          <Button size={tablet ? "large" : "small"} type="primary" onClick={onApply} data-testid="pl-apply">
            帶入建議角度
          </Button>
        )}
      </Space>
      {s.warnings.map((w) => (
        <Alert key={w} type="warning" showIcon message={w} style={{ marginTop: 6 }} />
      ))}
    </div>
  );
}

export default function RoundForm({
  rec,
  round,
  tablet,
  onSaved,
}: {
  rec: PreloadRecord;
  round: PreloadRound | null; // 編輯既有回合；null 表示新增
  tablet?: boolean;
  onSaved: (r: PreloadRecord) => void;
}) {
  const n = rec.spec.positions;
  const prev = rec.rounds_detail[rec.rounds_detail.length - 1] ?? null;
  const [f, setF] = useState<Form>(() => (round ? fromRound(round) : blank(n, prev)));
  const [pv, setPv] = useState<PreloadPreview | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const items = rec.spec.items;
  const size = tablet ? "large" : "middle";
  const big = tablet ? { fontSize: 22, height: 52 } : {};

  const json = useMemo(() => body(f), [f]);
  useEffect(() => {
    const h = setTimeout(() => {
      api<PreloadPreview>(`/api/preload/${rec.id}/preview`, { method: "POST", json })
        .then((p) => (setPv(p), setErr("")))
        .catch((e) => setErr(e.message));
    }, 300);
    return () => clearTimeout(h);
  }, [json, rec.id]);

  const set = (p: Partial<Form>) => setF((o) => ({ ...o, ...p }));
  const setCell = (k: "backlash_um" | "torque", i: number, v: number | null) =>
    setF((o) => {
      const arr = [...o[k]];
      arr[i] = v;
      return { ...o, [k]: arr };
    });
  const res = pv?.results ?? {};
  const deg = (i: number) => Math.round((i * 3600) / n) / 10;

  async function save() {
    setBusy(true);
    try {
      const r = round
        ? await api<PreloadRecord>(`/api/preload/${rec.id}/rounds/${round.seq}`, { method: "PUT", json })
        : await api<PreloadRecord>(`/api/preload/${rec.id}/rounds`, { method: "POST", json });
      onSaved(r);
      if (!round) setF(blank(n, r.rounds_detail[r.rounds_detail.length - 1]));
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div data-testid="pl-round-form" style={{ fontSize: tablet ? 20 : undefined }}>
      {!round && prev?.suggestion && prev.suggestion.action !== "keep" && (
        <div style={{ marginBottom: 12 }}>
          <Typography.Text type="secondary">上一回合（第 {prev.seq} 回合）的建議：</Typography.Text>
          <SuggestionCard s={prev.suggestion} tablet={tablet} onApply={() => set({ ecc_angle: prev.suggestion!.angle })} />
        </div>
      )}
      <Space wrap size="large" style={{ marginBottom: 12 }}>
        <InputNumber
          size={size}
          addonBefore="偏心套角度"
          addonAfter="°"
          min={0}
          max={359.9}
          value={f.ecc_angle}
          onChange={(v) => set({ ecc_angle: v === null ? null : Number(v) })}
          style={{ width: tablet ? 300 : 220, ...big }}
          data-testid="pl-ecc"
        />
        <InputNumber
          size={size}
          addonBefore="凸輪軸向位置"
          addonAfter="mm"
          step={0.01}
          value={f.axial_pos}
          onChange={(v) => set({ axial_pos: v === null ? null : Number(v) })}
          style={{ width: tablet ? 320 : 240, ...big }}
          data-testid="pl-axial"
        />
        <Typography.Text type="secondary">
          偏心量 e {rec.spec.geometry.ecc} mm、刻度每格 {rec.spec.geometry.scale_deg}°、量錶半徑 {rec.spec.geometry.indicator_r} mm
        </Typography.Text>
      </Space>
      <Table
        size={tablet ? "large" : "small"}
        pagination={false}
        rowKey="i"
        bordered
        data-testid="pl-positions"
        dataSource={Array.from({ length: n }, (_, i) => ({ i }))}
        columns={[
          { title: "轉盤位置", width: 90, render: (_, r) => `${deg(r.i)}°` },
          ...(items.backlash.enabled
            ? [
                {
                  title: `背隙量錶讀值（µm）${items.backlash.required ? "" : "（選填）"}`,
                  render: (_: unknown, r: { i: number }) => (
                    <InputNumber
                      size={size}
                      min={0}
                      value={f.backlash_um[r.i]}
                      onChange={(v) => setCell("backlash_um", r.i, v === null ? null : Number(v))}
                      style={{ width: tablet ? 160 : 110, ...(tablet ? { fontSize: 22 } : {}) }}
                      data-testid="pl-bl"
                    />
                  ),
                },
                { title: "換算（″）", width: 90, render: (_: unknown, r: { i: number }) => res.backlash?.values?.[r.i] ?? "" },
              ]
            : []),
          ...(items.start_torque.enabled
            ? [
                {
                  title: `啟動扭矩（N·cm）${items.start_torque.required ? "" : "（選填）"}`,
                  render: (_: unknown, r: { i: number }) => (
                    <InputNumber
                      size={size}
                      min={0}
                      value={f.torque[r.i]}
                      onChange={(v) => setCell("torque", r.i, v === null ? null : Number(v))}
                      style={{ width: tablet ? 160 : 110, ...(tablet ? { fontSize: 22 } : {}) }}
                      data-testid="pl-tq"
                    />
                  ),
                },
              ]
            : []),
        ]}
      />
      <Row gutter={16} style={{ marginTop: 12 }}>
        {items.stiffness.enabled && (
          <Col xs={24} md={8}>
            <div>輸出軸扭轉剛性{items.stiffness.required ? "" : "（選填）"}：每行「扭矩 N·m, 角位移 arcmin」</div>
            <Input.TextArea rows={3} value={f.stiffness} onChange={(e) => set({ stiffness: e.target.value })} placeholder={"0, 0\n200, 0.8\n400, 1.6"} data-testid="pl-stiff" />
          </Col>
        )}
        {items.bearing_torque.enabled && (
          <Col xs={24} md={6}>
            <div>軸承摩擦扭矩{items.bearing_torque.required ? "" : "（選填）"}</div>
            <InputNumber size={size} addonAfter="N·m" value={f.bearing_torque} onChange={(v) => set({ bearing_torque: v === null ? null : Number(v) })} />
          </Col>
        )}
        {items.temp_rise.enabled && (
          <Col xs={24} md={10}>
            <div>試運轉溫升{items.temp_rise.required ? "" : "（選填）"}</div>
            <Space wrap>
              <InputNumber size={size} addonBefore="起始" addonAfter="°C" value={f.temp.start} onChange={(v) => set({ temp: { ...f.temp, start: v === null ? null : Number(v) } })} style={{ width: 160 }} />
              <InputNumber size={size} addonBefore="結束" addonAfter="°C" value={f.temp.end} onChange={(v) => set({ temp: { ...f.temp, end: v === null ? null : Number(v) } })} style={{ width: 160 }} />
              <InputNumber size={size} addonBefore="時間" addonAfter="分" value={f.temp.minutes} onChange={(v) => set({ temp: { ...f.temp, minutes: v === null ? null : Number(v) } })} style={{ width: 150 }} />
            </Space>
          </Col>
        )}
      </Row>
      <Input.TextArea rows={1} placeholder="備註（選填）" value={f.note} onChange={(e) => set({ note: e.target.value })} style={{ marginTop: 8 }} />
      {err && <Alert type="error" showIcon message={err} style={{ marginTop: 8 }} />}
      {pv && (
        <div style={{ marginTop: 12 }} data-testid="pl-preview">
          <Descriptions size="small" column={{ xs: 1, md: 3 }} bordered>
            <Descriptions.Item label="本回合判定">
              <Tag color={PRELOAD_JUDGE[pv.judge]?.color} data-testid="pl-judge" style={tablet ? { fontSize: 20, padding: "4px 10px" } : undefined}>
                {PRELOAD_JUDGE[pv.judge]?.label}
              </Tag>
              {pv.results._missing?.length ? <span>未量：{pv.results._missing.join("、")}</span> : null}
            </Descriptions.Item>
            {(Object.keys(PRELOAD_ITEMS) as PreloadItemKey[])
              .filter((k) => pv.results[k])
              .map((k) => {
                const x = pv.results[k]!;
                const sp = items[k];
                const lim = [sp.min != null ? `≥ ${sp.min}` : "", sp.max != null ? `≤ ${sp.max}` : "", sp.spread != null ? `差 ≤ ${sp.spread}` : ""].filter(Boolean).join("、");
                return (
                  <Descriptions.Item key={k} label={`${PRELOAD_ITEMS[k].label}（${lim}）`}>
                    <span style={{ color: x.judge === "fail" ? "#cf1322" : undefined }}>
                      {x.max !== undefined ? `${x.min}～${x.max}（差 ${x.range}）` : x.value} {PRELOAD_ITEMS[k].unit}
                    </span>
                  </Descriptions.Item>
                );
              })}
          </Descriptions>
          {pv.suggestion && pv.judge !== "pass" && (
            <div style={{ marginTop: 8 }}>
              <SuggestionCard s={pv.suggestion} tablet={tablet} />
            </div>
          )}
        </div>
      )}
      <Button type="primary" size={tablet ? "large" : "middle"} style={{ marginTop: 12, ...(tablet ? { height: 60, fontSize: 22, minWidth: 220 } : {}) }} loading={busy} onClick={save} data-testid="pl-save">
        {round ? `儲存第 ${round.seq} 回合` : `儲存第 ${rec.rounds_detail.length + 1} 回合`}
      </Button>
    </div>
  );
}
