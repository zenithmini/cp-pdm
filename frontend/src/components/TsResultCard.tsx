"use client";

import { Alert, Card, Col, Row, Statistic, Tag, Tooltip, Typography } from "antd";
import { TS_RESULT, tsFmt, type TsCalc } from "@/lib/api";

const INK = "#1f1f1f";
const MUTED = "#8c8c8c";
const GRID = "#e8e8e8";
const WC_COLOR = "#2f5c8f";
const RSS_COLOR = "#6b9bd1";
const REQ_FILL = "#e6f4e6";
const REQ_EDGE = "#52a352";

/** 數線：設計要求範圍（綠底）、WC 與 RSS 範圍各一條，直接標示數值。 */
function RangeChart({ calc, reqLower, reqUpper, unit }: { calc: TsCalc; reqLower: number | null; reqUpper: number | null; unit: string }) {
  if (!calc.wc || !calc.rss) return null;
  const pts = [calc.wc.min, calc.wc.max, calc.rss.min, calc.rss.max, ...(reqLower !== null ? [reqLower] : []), ...(reqUpper !== null ? [reqUpper] : [])];
  let lo = Math.min(...pts);
  let hi = Math.max(...pts);
  const span = hi - lo || Math.abs(hi) || 1;
  lo -= span * 0.12;
  hi += span * 0.12;
  const W = 640;
  const L = 56;
  const R = 16;
  const x = (v: number) => L + ((v - lo) / (hi - lo)) * (W - L - R);
  const rows = [
    { y: 34, label: "WC", min: calc.wc.min, max: calc.wc.max, color: WC_COLOR },
    { y: 74, label: "RSS", min: calc.rss.min, max: calc.rss.max, color: RSS_COLOR },
  ];
  const H = 112;
  const rl = reqLower !== null ? x(reqLower) : L;
  const ru = reqUpper !== null ? x(reqUpper) : W - R;
  return (
    <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img" aria-label="封閉尺寸範圍與設計要求" data-testid="ts-range-chart" style={{ maxWidth: W }}>
      {(reqLower !== null || reqUpper !== null) && (
        <g>
          <rect x={rl} y={14} width={Math.max(0, ru - rl)} height={H - 34} fill={REQ_FILL} />
          {reqLower !== null && <line x1={rl} x2={rl} y1={14} y2={H - 20} stroke={REQ_EDGE} strokeWidth={2} strokeDasharray="4 3" />}
          {reqUpper !== null && <line x1={ru} x2={ru} y1={14} y2={H - 20} stroke={REQ_EDGE} strokeWidth={2} strokeDasharray="4 3" />}
          <text x={(rl + ru) / 2} y={10} fontSize={11} fill={MUTED} textAnchor="middle">
            設計要求 {reqLower !== null ? tsFmt(reqLower) : "−∞"} ～ {reqUpper !== null ? tsFmt(reqUpper) : "+∞"} {unit}
          </text>
        </g>
      )}
      <line x1={L} x2={W - R} y1={H - 20} y2={H - 20} stroke={GRID} />
      {calc.nominal !== null && (
        <g>
          <line x1={x(calc.nominal)} x2={x(calc.nominal)} y1={18} y2={H - 20} stroke={MUTED} strokeWidth={1} />
          <text x={x(calc.nominal)} y={H - 6} fontSize={11} fill={MUTED} textAnchor="middle">
            公稱 {tsFmt(calc.nominal)}
          </text>
        </g>
      )}
      {rows.map((r) => (
        <Tooltip key={r.label} title={`${r.label}：${tsFmt(r.min)} ～ ${tsFmt(r.max)} ${unit}`}>
          <g>
            <text x={L - 8} y={r.y + 4} fontSize={12} fill={INK} textAnchor="end">
              {r.label}
            </text>
            <rect x={x(r.min)} y={r.y - 6} width={Math.max(2, x(r.max) - x(r.min))} height={12} rx={4} fill={r.color} />
            <rect x={L} y={r.y - 14} width={W - L - R} height={28} fill="transparent" />
            <text x={x(r.min) - 4} y={r.y + 4} fontSize={11} fill={INK} textAnchor="end">
              {tsFmt(r.min)}
            </text>
            <text x={x(r.max) + 4} y={r.y + 4} fontSize={11} fill={INK}>
              {tsFmt(r.max)}
            </text>
          </g>
        </Tooltip>
      ))}
    </svg>
  );
}

/** 貢獻度橫條：單一顏色，依 RSS 貢獻度由大到小，直接標出百分比。 */
function ContributionBars({ labels, calc }: { labels: string[]; calc: TsCalc }) {
  const rows = labels
    .map((label, i) => ({ label: label || `第 ${i + 1} 項`, c: calc.contributions?.[i] ?? null, i }))
    .filter((r) => r.c !== null)
    .sort((a, b) => (b.c?.rss_pct ?? 0) - (a.c?.rss_pct ?? 0));
  if (!rows.length) return null;
  return (
    <div data-testid="ts-contrib">
      {rows.map((r) => (
        <Tooltip key={r.i} title={`RSS ${r.c!.rss_pct.toFixed(2)}%・WC ${r.c!.wc_pct.toFixed(2)}%`} placement="topLeft">
          <div style={{ display: "flex", alignItems: "center", gap: 8, padding: "3px 0", cursor: "default" }}>
            <div style={{ width: 150, flex: "none", fontSize: 12, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", color: INK }}>
              {r.label}
            </div>
            <div style={{ flex: 1, height: 12, background: "#f5f5f5", borderRadius: 4 }}>
              <div style={{ width: `${Math.max(r.c!.rss_pct, 0.5)}%`, height: 12, background: WC_COLOR, borderRadius: 4 }} />
            </div>
            <div style={{ width: 52, textAlign: "right", fontSize: 12, fontVariantNumeric: "tabular-nums", color: INK }}>{r.c!.rss_pct.toFixed(1)}%</div>
          </div>
        </Tooltip>
      ))}
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        依 RSS 貢獻度排序；排在前面的尺寸最值得收緊公差。
      </Typography.Text>
    </div>
  );
}

export default function TsResultCard({
  calc,
  labels,
  reqLower,
  reqUpper,
  unit,
  live,
}: {
  calc: TsCalc;
  labels: string[];
  reqLower: number | null;
  reqUpper: number | null;
  unit: string;
  /** 編輯中的即時計算（尚未儲存） */
  live?: boolean;
}) {
  const r = calc.result ? TS_RESULT[calc.result] : null;
  return (
    <Card
      size="small"
      title="計算結果"
      data-testid="ts-result"
      extra={
        <span>
          {live && (
            <Typography.Text type="secondary" style={{ fontSize: 12, marginRight: 8 }}>
              尚未儲存
            </Typography.Text>
          )}
          {r ? (
            <Tag color={r.color} data-testid="ts-verdict">
              {r.label}
            </Tag>
          ) : (
            <Tag data-testid="ts-verdict">{reqLower === null && reqUpper === null ? "未設定要求" : calc.missing ? "尺寸未填完" : "未判定"}</Tag>
          )}
        </span>
      }
    >
      {calc.missing > 0 && <Alert type="info" showIcon style={{ marginBottom: 12 }} message={`${calc.missing} 項還沒填公稱值：下方只計算已填的項目，填完才會判定`} />}
      {!calc.wc || !calc.rss ? (
        <Typography.Text type="secondary">填入尺寸後會顯示結果</Typography.Text>
      ) : (
        <>
          <Row gutter={[16, 12]}>
            <Col xs={12} md={6}>
              <Statistic title={`公稱（${unit}）`} value={tsFmt(calc.nominal)} />
            </Col>
            <Col xs={12} md={6}>
              <Statistic title="WC 最差狀況" value={`${tsFmt(calc.wc.min)} ～ ${tsFmt(calc.wc.max)}`} valueStyle={{ fontSize: 18 }} />
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                ±{tsFmt(calc.wc.tol)}
              </Typography.Text>
            </Col>
            <Col xs={12} md={6}>
              <Statistic title="RSS 統計（±3σ）" value={`${tsFmt(calc.rss.min)} ～ ${tsFmt(calc.rss.max)}`} valueStyle={{ fontSize: 18 }} />
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                中心 {tsFmt(calc.rss.mean)}・±{tsFmt(calc.rss.tol)}
              </Typography.Text>
            </Col>
            <Col xs={12} md={6}>
              <Statistic
                title="估計合格率"
                value={calc.yield_pct === null ? "—" : `${calc.yield_pct >= 99.99 ? calc.yield_pct.toFixed(4) : calc.yield_pct.toFixed(2)}%`}
                valueStyle={{ fontSize: 18 }}
              />
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                常態分佈、置中假設
              </Typography.Text>
            </Col>
          </Row>
          <div style={{ marginTop: 16 }}>
            <RangeChart calc={calc} reqLower={reqLower} reqUpper={reqUpper} unit={unit} />
          </div>
          <Typography.Title level={5} style={{ marginTop: 12 }}>
            貢獻度
          </Typography.Title>
          <ContributionBars labels={labels} calc={calc} />
        </>
      )}
    </Card>
  );
}
