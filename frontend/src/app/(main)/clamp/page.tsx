"use client";

// P100：夾緊與剎車測試清單與機種統計（各夾緊器保持扭矩、安全係數、動作時間分佈與不合格率）。

import { FileExcelOutlined } from "@ant-design/icons";
import { Button, Card, Col, Descriptions, Empty, Row, Select, Space, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useState } from "react";
import MiniHist from "@/components/MiniHist";
import { api, authUrl, CLAMP_JUDGE, CLAMP_STATUS, type ClampBrief, type ClampStats } from "@/lib/api";

function ListInner() {
  const params = useSearchParams();
  const [models, setModels] = useState<{ value: number; label: string }[]>([]);
  const [model, setModel] = useState<number | null>(Number(params.get("model_id")) || null);
  const [status, setStatus] = useState("");
  const [rows, setRows] = useState<ClampBrief[] | null>(null);
  const [st, setSt] = useState<ClampStats | null>(null);
  useEffect(() => {
    api<{ items: ClampBrief[] }>(`/api/clamp?${new URLSearchParams({ ...(status ? { status } : {}), ...(model ? { model_id: String(model) } : {}) })}`)
      .then((r) => setRows(r.items))
      .catch(() => setRows([]));
  }, [status, model]);
  useEffect(() => {
    if (!model) return setSt(null);
    api<ClampStats>(`/api/clamp/stats?model_id=${model}`).then(setSt).catch(() => setSt(null));
  }, [model]);
  const ids = useMemo(() => Array.from(new Set((rows ?? []).map((r) => r.model_document_id).filter(Boolean))) as number[], [rows]);
  useEffect(() => {
    Promise.all(ids.map((id) => api<{ model: { id: number; doc_number: string; title: string } }>(`/api/clamp/specs/${id}`).catch(() => null))).then((xs) =>
      setModels((old) => {
        const m = new Map(old.map((o) => [o.value, o]));
        xs.forEach((x) => x && m.set(x.model.id, { value: x.model.id, label: `${x.model.doc_number} ${x.model.title}` }));
        return [...m.values()];
      }),
    );
  }, [ids]);

  return (
    <Card title="夾緊與剎車測試" data-testid="cl-list">
      <Typography.Paragraph type="secondary">
        依機種的夾緊器規格，逐組測保持扭矩（扭矩－角位移，求滑動扭矩與安全係數）、夾緊角度偏移、動作時間、壓力與洩漏。可從組裝紀錄的「夾緊測試」檢查項、機台頁或服務工單開始；接受後的出貨測試會放進出貨文件包。
      </Typography.Paragraph>
      <Space style={{ marginBottom: 12 }} wrap>
        <Select allowClear placeholder="機種" value={model ?? undefined} onChange={(v) => setModel(v ?? null)} options={models} style={{ width: 260 }} data-testid="cl-model" />
        <Select value={status} onChange={setStatus} style={{ width: 140 }} options={[{ value: "", label: "全部狀態" }, ...Object.entries(CLAMP_STATUS).map(([value, s]) => ({ value, label: s.label }))]} />
        {model && (
          <>
            <Link href={`/clamp/specs/${model}`}>機種夾緊器規格</Link>
            <Button size="small" icon={<FileExcelOutlined />} href={authUrl(`/api/clamp/stats.xlsx?model_id=${model}`)}>
              統計 Excel
            </Button>
          </>
        )}
      </Space>
      {st && (
        <Card size="small" title="機種統計（已接受的測試）" style={{ marginBottom: 12 }} data-testid="cl-stats">
          {st.count ? (
            <>
              <Descriptions size="small" column={{ xs: 1, md: 3 }}>
                <Descriptions.Item label="測試單">{`${st.count}（回廠複測 ${st.service}、特採 ${st.deviation}）`}</Descriptions.Item>
              </Descriptions>
              {st.clampers.map((c) => (
                <div key={c.key} style={{ marginTop: 8 }}>
                  <Typography.Text strong>
                    {c.name}（{c.type_label}，設計 {c.design_torque ?? "—"} N·m）：{c.count} 次，不合格 {c.fail} 次
                    {c.fail_rate !== null && `（${(c.fail_rate * 100).toFixed(0)}%）`}
                  </Typography.Text>
                  <Row gutter={16}>
                    <Col xs={24} md={8}>
                      <MiniHist title="滑動扭矩" values={c.holding} unit="N·m" testid="cl-hist" />
                    </Col>
                    <Col xs={24} md={8}>
                      <MiniHist title="安全係數" values={c.sf} unit="" testid="cl-hist" />
                    </Col>
                    <Col xs={24} md={8}>
                      <MiniHist title="釋放時間（最大）" values={c.release_ms} unit="ms" testid="cl-hist" />
                    </Col>
                  </Row>
                </div>
              ))}
            </>
          ) : (
            <Empty description="這個機種還沒有已接受的測試" image={Empty.PRESENTED_IMAGE_SIMPLE} />
          )}
        </Card>
      )}
      <Table<ClampBrief>
        rowKey="id"
        size="small"
        loading={rows === null}
        dataSource={rows ?? []}
        columns={[
          { title: "單號", dataIndex: "number", render: (v, r) => <Link href={`/clamp/${r.id}`}>{v}</Link> },
          { title: "機台", render: (_, r) => <Link href={`/machines/${r.machine.id}`}>{r.machine.serial}</Link> },
          { title: "種類", dataIndex: "kind_label" },
          { title: "已量", render: (_, r) => `${r.measured}／${r.clampers}` },
          { title: "摘要", dataIndex: "summary", render: (v: string) => v.split("、").slice(1).join("、") || "—" },
          {
            title: "狀態",
            render: (_, r) => (
              <Space size={4}>
                <Tag color={CLAMP_STATUS[r.status].color}>
                  {r.status_label}
                  {r.result_label && `（${r.result_label}）`}
                </Tag>
                {r.status === "open" && <Tag color={CLAMP_JUDGE[r.judge]?.color}>{r.judge_label}</Tag>}
              </Space>
            ),
          },
          { title: "建立", render: (_, r) => `${r.created_by ?? ""} ${r.created_at?.slice(0, 10) ?? ""}` },
        ]}
      />
    </Card>
  );
}

export default function ClampList() {
  return (
    <Suspense fallback={<Card loading />}>
      <ListInner />
    </Suspense>
  );
}
