"use client";

import { Alert, Card, Empty, Space, Spin, Table, Tag, Tooltip, Typography } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, INQUIRY_STATUS, INQUIRY_VERDICT, MATCH_STATE, type CamRange, type InquiryMatch, type PackMatch } from "@/lib/api";

const fmt = (v: number | null | undefined) => (v === null || v === undefined ? "—" : Number.isInteger(v) ? String(v) : v.toFixed(2).replace(/\.?0+$/, ""));

/** 需求值在凸輪案例範圍條上的位置 */
function RangeBar({ r }: { r: CamRange }) {
  if (r.min === null || r.max === null) return <Typography.Text type="secondary">沒有案例資料</Typography.Text>;
  const lo = Math.min(r.min, r.value);
  const hi = Math.max(r.max, r.value);
  const span = hi - lo || 1;
  const pos = (v: number) => `${((v - lo) / span) * 100}%`;
  return (
    <div style={{ position: "relative", height: 22, minWidth: 220 }}>
      <div style={{ position: "absolute", top: 9, left: 0, right: 0, height: 4, background: "#f0f0f0", borderRadius: 2 }} />
      <div
        style={{ position: "absolute", top: 7, height: 8, left: pos(r.min), width: `calc(${pos(r.max)} - ${pos(r.min)})`, background: "#91caff", borderRadius: 4, minWidth: 4 }}
      />
      <Tooltip title={`需求 ${fmt(r.value)} ${r.unit}`}>
        <div
          style={{ position: "absolute", top: 3, left: pos(r.value), width: 3, height: 16, marginLeft: -1, background: r.within === false ? "#cf1322" : "#1f1f1f", borderRadius: 1 }}
        />
      </Tooltip>
    </div>
  );
}

export default function MatchView({ id, onPick }: { id: number; onPick?: (p: PackMatch) => void }) {
  const [m, setM] = useState<InquiryMatch | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    api<InquiryMatch>(`/api/inquiries/${id}/match`).then(setM).catch((e) => setErr((e as Error).message));
  }, [id]);
  if (err) return <Alert type="error" message={err} />;
  if (!m) return <Spin />;
  const cmp = m.items.map((it, i) => ({ it, i })).filter(({ it }) => it.key && it.criterion !== "text");
  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }} data-testid="iq-match">
      <Card size="small" title="機種規格對照" extra={<Typography.Text type="secondary">餘裕低於 {m.margin_tight}% 判定為勉強；多軸機種取保守值</Typography.Text>}>
        {m.packs.length === 0 ? (
          <Empty description="沒有同產品類型的機種計算包" />
        ) : (
          <Table<PackMatch>
            rowKey="id"
            size="small"
            pagination={false}
            scroll={{ x: true }}
            dataSource={m.packs}
            data-testid="iq-packs"
            columns={[
              {
                title: "機種",
                fixed: "left",
                render: (_, p) => (
                  <Space direction="vertical" size={0}>
                    <Link href={`/mech-calc/packs/${p.id}`} data-testid={`iq-pack-${p.number}`}>
                      {p.model} {p.variant}
                    </Link>
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      {p.number} {p.released ? `第 ${p.rev} 版` : <Tag color="warning">未發行</Tag>}
                    </Typography.Text>
                  </Space>
                ),
              },
              {
                title: "綜合",
                width: 90,
                render: (_, p) => (
                  <Tag color={MATCH_STATE[p.fit].color} data-testid={`iq-fit-${p.number}`}>
                    {p.must_ng ? `必須不符 ${p.must_ng}` : MATCH_STATE[p.fit].label}
                  </Tag>
                ),
              },
              ...cmp.map(({ it, i }) => ({
                title: (
                  <span>
                    {it.label}
                    <br />
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      {it.criterion === ">=" ? "≥" : "≤"} {fmt(it.value)} {it.unit}
                      {it.priority === "should" ? "（希望）" : ""}
                    </Typography.Text>
                  </span>
                ),
                key: `c${i}`,
                width: 130,
                render: (_: unknown, p: PackMatch) => {
                  const d = p.details.find((x) => x.i === i);
                  if (!d?.state) return "—";
                  return (
                    <Space direction="vertical" size={0}>
                      <Tag color={MATCH_STATE[d.state].color}>{MATCH_STATE[d.state].label}</Tag>
                      {d.value !== null && (
                        <Typography.Text style={{ fontSize: 12 }}>
                          {fmt(d.value)}
                          {d.margin !== null ? `（${d.margin > 0 ? "+" : ""}${d.margin}%）` : ""}
                        </Typography.Text>
                      )}
                    </Space>
                  );
                },
              })),
              ...(onPick ? [{ title: "", width: 80, render: (_: unknown, p: PackMatch) => <a onClick={() => onPick(p)}>設為建議</a> }] : []),
            ]}
          />
        )}
      </Card>
      <Card size="small" title={`滾齒凸輪經驗範圍（${m.cam.case_count} 件案例）`} data-testid="iq-cam">
        {m.cam.ranges.length === 0 ? (
          <Typography.Text type="secondary">需求中沒有可對照凸輪案例的項目（轉速、扭矩、分度精度、重複精度、減速比）</Typography.Text>
        ) : (
          <Table<CamRange>
            rowKey="i"
            size="small"
            pagination={false}
            dataSource={m.cam.ranges}
            columns={[
              { title: "項目", dataIndex: "label", width: 140 },
              { title: "需求", width: 110, render: (_, r) => `${fmt(r.value)} ${r.unit}` },
              { title: "案例範圍", width: 160, render: (_, r) => (r.n ? `${fmt(r.min)}～${fmt(r.max)}（${r.n} 件）` : "—") },
              { title: "位置", render: (_, r) => <RangeBar r={r} /> },
              {
                title: "判定",
                width: 120,
                render: (_, r) => (r.within === null ? "—" : r.within ? <Tag color="green">在經驗範圍內</Tag> : <Tag color="red">超出經驗範圍</Tag>),
              },
            ]}
          />
        )}
        {m.cam.cases.length > 0 && (
          <div style={{ marginTop: 12 }}>
            <Typography.Text strong>可滿足需求的案例：</Typography.Text>
            <ul style={{ margin: "4px 0", paddingLeft: 20 }}>
              {m.cam.cases.map((c) => (
                <li key={c.id}>
                  <Link href={`/cam-cases/${c.id}`}>{c.number}</Link> {c.title}　{c.model}
                  <Typography.Text type="secondary">{c.summary}</Typography.Text>
                </li>
              ))}
            </ul>
          </div>
        )}
        {m.cam.issues.length > 0 && (
          <Alert
            style={{ marginTop: 8 }}
            type="warning"
            showIcon
            message="相關的問題案例"
            description={
              <ul style={{ margin: 0, paddingLeft: 20 }} data-testid="iq-cam-issues">
                {m.cam.issues.map((c) => (
                  <li key={c.id}>
                    <Link href={`/cam-cases/${c.id}`}>{c.number}</Link> {c.title}：{c.summary}
                  </li>
                ))}
              </ul>
            }
          />
        )}
      </Card>
      <Card size="small" title="相關設計經驗" data-testid="iq-lessons">
        {m.lessons.length === 0 ? (
          <Typography.Text type="secondary">沒有找到相關經驗</Typography.Text>
        ) : (
          <ul style={{ margin: 0, paddingLeft: 20 }}>
            {m.lessons.map((x) => (
              <li key={x.id}>
                <Link href={`/lessons?q=${x.number}`}>{x.number}</Link> {x.title}　<Typography.Text type="secondary">{x.recommendation}</Typography.Text>
              </li>
            ))}
          </ul>
        )}
      </Card>
      <Card size="small" title="類似詢價" data-testid="iq-similar">
        {m.similar.length === 0 ? (
          <Typography.Text type="secondary">沒有需求相近的過去詢價</Typography.Text>
        ) : (
          <ul style={{ margin: 0, paddingLeft: 20 }}>
            {m.similar.map((x) => (
              <li key={x.id}>
                <Link href={`/inquiries/${x.id}`}>{x.number}</Link> {x.customer} {x.title}
                <Tag color={INQUIRY_STATUS[x.status].color}>{INQUIRY_STATUS[x.status].label}</Tag>
                {x.verdict && <Tag color={INQUIRY_VERDICT[x.verdict].color}>{INQUIRY_VERDICT[x.verdict].label}</Tag>}
                {x.project && <span>專案 {x.project}</span>}
                <Typography.Text type="secondary">　平均差距 {x.diff}%</Typography.Text>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </Space>
  );
}
