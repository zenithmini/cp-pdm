"use client";

// P99：預壓調整清單與機種統計（回合數、最終偏心套角度、背隙與扭矩分佈、係數）。

import { FileExcelOutlined } from "@ant-design/icons";
import { Button, Card, Col, Descriptions, Empty, Row, Select, Space, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useState } from "react";
import { FinalCell } from "@/components/preload/PreloadView";
import { SERIES_COLORS } from "@/components/BarChart";
import { api, authUrl, PRELOAD_STATUS, type PreloadBrief, type PreloadStats, type PreloadStatus } from "@/lib/api";

function Hist({ title, values, unit, bins = 8 }: { title: string; values: number[]; unit: string; bins?: number }) {
  const [hover, setHover] = useState<number | null>(null);
  if (!values.length) return null;
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const w = (hi - lo) / bins || 1;
  const counts = Array(bins).fill(0);
  values.forEach((v) => counts[Math.min(bins - 1, Math.floor((v - lo) / w))]++);
  const W = 300;
  const H = 140;
  const pad = { l: 26, b: 22, t: 8 };
  const top = Math.max(...counts);
  const bw = (W - pad.l) / bins;
  return (
    <div data-testid="pl-hist">
      <Typography.Text strong>{title}</Typography.Text>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" style={{ maxWidth: W, display: "block" }} role="img" aria-label={title}>
        <line x1={pad.l} x2={W} y1={H - pad.b} y2={H - pad.b} stroke="#bfbfbf" />
        <text x={pad.l - 4} y={pad.t + 8} fontSize={10} fill="#666" textAnchor="end">
          {top}
        </text>
        {counts.map((c, i) => {
          const h = ((H - pad.b - pad.t) * c) / top;
          return (
            <g key={i} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}>
              <rect x={pad.l + i * bw} y={pad.t} width={bw} height={H - pad.b - pad.t} fill="transparent" />
              <rect x={pad.l + i * bw + 1} y={H - pad.b - h} width={bw - 2} height={h} rx={3} fill={SERIES_COLORS[0]} />
            </g>
          );
        })}
        <text x={pad.l} y={H - 6} fontSize={10} fill="#666">
          {lo.toFixed(1)}
        </text>
        <text x={W} y={H - 6} fontSize={10} fill="#666" textAnchor="end">
          {hi.toFixed(1)} {unit}
        </text>
      </svg>
      <div style={{ minHeight: 18, fontSize: 12, color: "#666" }}>
        {hover !== null ? `${(lo + hover * w).toFixed(1)}～${(lo + (hover + 1) * w).toFixed(1)} ${unit}：${counts[hover]} 台` : `${values.length} 筆；滑過看各區間台數`}
      </div>
    </div>
  );
}

function ListInner() {
  const params = useSearchParams();
  const [models, setModels] = useState<{ value: number; label: string }[]>([]);
  const [model, setModel] = useState<number | null>(Number(params.get("model_id")) || null);
  const [status, setStatus] = useState("");
  const [rows, setRows] = useState<PreloadBrief[] | null>(null);
  const [st, setSt] = useState<PreloadStats | null>(null);
  useEffect(() => {
    api<{ items: PreloadBrief[] }>(`/api/preload?${new URLSearchParams({ ...(status ? { status } : {}), ...(model ? { model_id: String(model) } : {}) })}`)
      .then((r) => setRows(r.items))
      .catch(() => setRows([]));
  }, [status, model]);
  useEffect(() => {
    if (!model) return setSt(null);
    api<PreloadStats>(`/api/preload/stats?model_id=${model}`).then(setSt).catch(() => setSt(null));
  }, [model]);
  const ids = useMemo(() => Array.from(new Set((rows ?? []).map((r) => r.model_document_id).filter(Boolean))) as number[], [rows]);
  useEffect(() => {
    Promise.all(ids.map((id) => api<{ model: { id: number; doc_number: string; title: string } }>(`/api/preload/specs/${id}`).catch(() => null))).then((xs) =>
      setModels((old) => {
        const m = new Map(old.map((o) => [o.value, o]));
        xs.forEach((x) => x && m.set(x.model.id, { value: x.model.id, label: `${x.model.doc_number} ${x.model.title}` }));
        return [...m.values()];
      }),
    );
  }, [ids]);

  return (
    <Card title="預壓調整" data-testid="pl-list">
      <Typography.Paragraph type="secondary">
        滾齒凸輪的預壓依回合記錄偏心套角度、凸輪軸向位置與各位置背隙、啟動扭矩，系統建議下一回合的調整量。從組裝紀錄的「預壓調整」檢查項、機台頁或服務工單開始；機種規格在文件頁「出貨機台」分頁設定。
      </Typography.Paragraph>
      <Space style={{ marginBottom: 12 }} wrap>
        <Select allowClear placeholder="機種" value={model ?? undefined} onChange={(v) => setModel(v ?? null)} options={models} style={{ width: 260 }} data-testid="pl-model" />
        <Select value={status} onChange={setStatus} style={{ width: 140 }} options={[{ value: "", label: "全部狀態" }, ...Object.entries(PRELOAD_STATUS).map(([value, s]) => ({ value, label: s.label }))]} />
        {model && (
          <>
            <Link href={`/preload/specs/${model}`}>機種預壓規格</Link>
            <Button size="small" icon={<FileExcelOutlined />} href={authUrl(`/api/preload/stats.xlsx?model_id=${model}`)}>
              統計 Excel
            </Button>
          </>
        )}
      </Space>
      {st && (
        <Card size="small" title="機種統計（已接受的紀錄）" style={{ marginBottom: 12 }} data-testid="pl-stats">
          {st.count ? (
            <>
              <Descriptions size="small" column={{ xs: 1, md: 4 }}>
                <Descriptions.Item label="紀錄">{`${st.count}（組裝 ${st.assembly}、回廠 ${st.service}、特採 ${st.deviation}）`}</Descriptions.Item>
                <Descriptions.Item label="平均回合數">{st.avg_rounds}</Descriptions.Item>
                <Descriptions.Item label="理論係數">{st.theory_coef}″/mm</Descriptions.Item>
                <Descriptions.Item label="歷史回歸">
                  {st.history.backlash ? `${st.history.backlash.per_mm}″/mm（R² ${st.history.backlash.r2}${st.history.backlash.used ? "，採用" : ""}）` : `${st.history.n_backlash} 組`}
                </Descriptions.Item>
              </Descriptions>
              <Row gutter={16}>
                <Col xs={24} md={8}>
                  <Hist title="最終偏心套角度" values={st.ecc_angles} unit="°" />
                </Col>
                <Col xs={24} md={8}>
                  <Hist title="最終背隙（最大）" values={st.backlash_max} unit="″" />
                </Col>
                <Col xs={24} md={8}>
                  <Hist title="最終啟動扭矩（平均）" values={st.torque_mean} unit="N·cm" />
                </Col>
              </Row>
            </>
          ) : (
            <Empty description="這個機種還沒有已接受的紀錄" image={Empty.PRESENTED_IMAGE_SIMPLE} />
          )}
        </Card>
      )}
      <Table<PreloadBrief>
        rowKey="id"
        size="small"
        loading={rows === null}
        dataSource={rows ?? []}
        columns={[
          { title: "單號", dataIndex: "number", render: (v, r) => <Link href={`/preload/${r.id}`}>{v}</Link> },
          { title: "機台", render: (_, r) => <Link href={`/machines/${r.machine.id}`}>{r.machine.serial}</Link> },
          { title: "種類", dataIndex: "kind_label" },
          { title: "回合", dataIndex: "rounds" },
          { title: "最終值", render: (_, r) => <FinalCell r={r} /> },
          {
            title: "狀態",
            dataIndex: "status",
            render: (v: PreloadStatus, r) => (
              <Tag color={PRELOAD_STATUS[v].color}>
                {PRELOAD_STATUS[v].label}
                {r.result_label && `（${r.result_label}）`}
              </Tag>
            ),
          },
          { title: "建立", render: (_, r) => `${r.created_by ?? ""} ${r.created_at?.slice(0, 10) ?? ""}` },
        ]}
      />
    </Card>
  );
}

export default function PreloadList() {
  return (
    <Suspense fallback={<Card loading />}>
      <ListInner />
    </Suspense>
  );
}
