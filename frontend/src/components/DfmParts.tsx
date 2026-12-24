"use client";

// DFM／DFA 共用的小元件（P53）。
// 比率橫條是單一數列，用分類色盤第一色（#257de0）；條尾直接標數值，資訊不只靠顏色。

import { Progress, Space, Statistic, Tag, Tooltip, Typography } from "antd";
import { SERIES_COLORS } from "@/components/BarChart";
import { DFM_PROCESSES, DFM_RESULTS, DFM_SEVERITY, fmtMoney, type DfaTotals, type DfmCounts, type DfmProcess } from "@/lib/api";

export function ProcessTags({ processes }: { processes: DfmProcess[] }) {
  return (
    <>
      {processes.map((p) => (
        <Tag key={p} color="blue" style={{ marginInlineEnd: 4 }}>
          {DFM_PROCESSES[p] ?? p}
        </Tag>
      ))}
    </>
  );
}

export function SeverityTag({ severity }: { severity: string }) {
  const s = DFM_SEVERITY[severity];
  return s ? (
    <Tag color={s.color} style={{ marginInlineEnd: 0 }}>
      {s.label}
    </Tag>
  ) : null;
}

export function ResultTag({ result }: { result: string }) {
  const r = DFM_RESULTS[result];
  return r ? (
    <Tag color={r.color} style={{ marginInlineEnd: 0 }}>
      {r.label}
    </Tag>
  ) : (
    <Tag style={{ marginInlineEnd: 0 }}>未判定</Tag>
  );
}

export function ReviewStatusTag({ status, stale }: { status: string; stale?: boolean }) {
  return (
    <Space size={4}>
      <Tag color={status === "completed" ? "green" : "processing"} style={{ marginInlineEnd: 0 }}>
        {status === "completed" ? "已完成" : "填寫中"}
      </Tag>
      {stale && (
        <Tag color="orange" style={{ marginInlineEnd: 0 }}>
          需重新檢查
        </Tag>
      )}
    </Space>
  );
}

export function DfmProgress({ counts, width = 160 }: { counts: DfmCounts; width?: number }) {
  return (
    <Tooltip title={`已判定 ${counts.done}／${counts.total}：符合 ${counts.ok}、不符合 ${counts.ng}、不適用 ${counts.na}`}>
      <Space size={8}>
        <Progress percent={counts.total ? Math.round((counts.done / counts.total) * 100) : 0} size={[width, 8]} showInfo={false} />
        <Typography.Text style={{ whiteSpace: "nowrap" }}>
          {counts.done}/{counts.total}
        </Typography.Text>
        {counts.ng > 0 && <Tag color="red" style={{ marginInlineEnd: 0 }}>不符合 {counts.ng}</Tag>}
        {counts.must_open > 0 && <Tag color="volcano" style={{ marginInlineEnd: 0 }}>必須未解決 {counts.must_open}</Tag>}
      </Space>
    </Tooltip>
  );
}

export const pct = (v: number | null | undefined, digits = 0) => (v == null ? "—" : `${(v * 100).toFixed(digits)}%`);
export const fmtIndex = (v: number | null | undefined) => (v == null ? "—" : `${(v * 100).toFixed(1)}%`);

/** 比率排行：每列一條橫條（0～100%），條尾標「不符合數／判定數」與比率。 */
export function RateBars({
  rows,
  testid,
}: {
  rows: { key: string; label: React.ReactNode; tip: string; rate: number; ng: number; judged: number }[];
  testid?: string;
}) {
  return (
    <div data-testid={testid} style={{ display: "grid", gridTemplateColumns: "minmax(120px, auto) 1fr auto", gap: "8px 12px", alignItems: "center" }}>
      {rows.map((r) => (
        <div key={r.key} style={{ display: "contents" }}>
          <span>{r.label}</span>
          <Tooltip title={r.tip}>
            <div style={{ height: 12, display: "flex", background: "#f5f5f5", borderRadius: 4 }}>
              {r.rate > 0 && (
                <div style={{ width: `${r.rate * 100}%`, minWidth: 4, background: SERIES_COLORS[0], borderRadius: "0 4px 4px 0" }} />
              )}
            </div>
          </Tooltip>
          <span style={{ textAlign: "right", minWidth: 96, whiteSpace: "nowrap" }}>
            {pct(r.rate)}（{r.ng}/{r.judged}）
          </span>
        </div>
      ))}
    </div>
  );
}

function delta(cur: number | null | undefined, prev: number | null | undefined, digits = 1, scale = 1, better: "up" | "down" = "up") {
  if (cur == null || prev == null || cur === prev) return null;
  const d = (cur - prev) * scale;
  const good = better === "up" ? d > 0 : d < 0;
  return (
    <Typography.Text type={good ? "success" : "danger"} style={{ fontSize: 12, marginInlineStart: 6 }}>
      {d > 0 ? "+" : ""}
      {d.toFixed(digits)}
    </Typography.Text>
  );
}

/** DFA 指標卡：零件數、理論最少、緊固件、組裝時間、組裝費與 DFA 指標；有前一份時顯示增減。 */
export function DfaTiles({ t, prev }: { t: DfaTotals; prev?: DfaTotals | null }) {
  return (
    <div data-testid="dfa-tiles" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(130px, 1fr))", gap: 16 }}>
      <Statistic title="零件數" value={t.parts} suffix={<>件{delta(t.parts, prev?.parts, 0, 1, "down")}</>} />
      <Statistic title="理論最少零件數" value={t.theoretical_min} suffix="件" />
      <Statistic title="可刪減" value={t.removable} suffix="件" valueStyle={t.removable > 0 ? { color: "#d46b08" } : undefined} />
      <Statistic title="緊固件" value={t.fasteners} suffix={`件／${t.fastener_types} 種`} />
      <Statistic
        title="估計組裝時間"
        value={t.seconds}
        precision={1}
        suffix={<>秒{delta(t.seconds, prev?.seconds, 1, 1, "down")}</>}
      />
      <Statistic
        title={t.assembly_center ? `換算組裝費（${t.assembly_center}）` : "換算組裝費"}
        value={t.assembly_cost == null ? "未設費率" : fmtMoney(t.assembly_cost, 1)}
        valueStyle={t.assembly_cost == null ? { fontSize: 16, color: "#999" } : undefined}
      />
      <Statistic
        title={
          <Tooltip title="3 × 理論最少零件數 ÷ 估計組裝秒數（Boothroyd-Dewhurst 簡化）。越高越好，一般產品約 5%～25%。">
            DFA 指標
          </Tooltip>
        }
        value={fmtIndex(t.index)}
        suffix={delta(t.index, prev?.index, 1, 100, "up")}
        valueStyle={{ color: "var(--cp-accent)" }}
      />
    </div>
  );
}
