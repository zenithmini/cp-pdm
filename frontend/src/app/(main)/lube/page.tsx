"use client";

// P101：潤滑與油品：紀錄清單、所有機台的換油到期、機種統計（黏度變化、清淨度、漏油、實際換油間隔）。

import { FileExcelOutlined } from "@ant-design/icons";
import { Button, Card, Col, Descriptions, Empty, Row, Select, Space, Table, Tabs, Tag, Typography } from "antd";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useState } from "react";
import MiniHist from "@/components/MiniHist";
import { api, authUrl, LUBE_DUE, LUBE_JUDGE, LUBE_STATUS, type LubeBrief, type LubeDue, type LubeStats } from "@/lib/api";

const KINDS: Record<string, string> = { assembly: "組裝加注", ship: "出貨加注", change: "換油", service: "回廠檢查" };

function ListInner() {
  const params = useSearchParams();
  const [tab, setTab] = useState(params.get("tab") || "records");
  const [models, setModels] = useState<{ value: number; label: string }[]>([]);
  const [model, setModel] = useState<number | null>(Number(params.get("model_id")) || null);
  const [status, setStatus] = useState("");
  const [kind, setKind] = useState("");
  const [rows, setRows] = useState<LubeBrief[] | null>(null);
  const [st, setSt] = useState<LubeStats | null>(null);
  const [due, setDue] = useState<LubeDue[] | null>(null);
  const [dueState, setDueState] = useState("");
  useEffect(() => {
    const q = new URLSearchParams({ ...(status ? { status } : {}), ...(kind ? { kind } : {}), ...(model ? { model_id: String(model) } : {}) });
    api<{ items: LubeBrief[] }>(`/api/lube?${q}`)
      .then((r) => setRows(r.items))
      .catch(() => setRows([]));
  }, [status, kind, model]);
  useEffect(() => {
    if (!model) return setSt(null);
    api<LubeStats>(`/api/lube/stats?model_id=${model}`).then(setSt).catch(() => setSt(null));
  }, [model]);
  useEffect(() => {
    api<{ items: LubeDue[] }>(`/api/lube/due${dueState ? `?state=${dueState}` : ""}`)
      .then((r) => setDue(r.items))
      .catch(() => setDue([]));
  }, [dueState]);
  const ids = useMemo(() => Array.from(new Set((rows ?? []).map((r) => r.model_document_id).filter(Boolean))) as number[], [rows]);
  useEffect(() => {
    Promise.all(ids.map((id) => api<{ model: { id: number; doc_number: string; title: string } }>(`/api/lube/specs/${id}`).catch(() => null))).then((xs) =>
      setModels((old) => {
        const m = new Map(old.map((o) => [o.value, o]));
        xs.forEach((x) => x && m.set(x.model.id, { value: x.model.id, label: `${x.model.doc_number} ${x.model.title}` }));
        return [...m.values()];
      }),
    );
  }, [ids]);

  const records = (
    <>
      <Space style={{ marginBottom: 12 }} wrap>
        <Select allowClear placeholder="機種" value={model ?? undefined} onChange={(v) => setModel(v ?? null)} options={models} style={{ width: 260 }} data-testid="lb-model" />
        <Select value={kind} onChange={setKind} style={{ width: 130 }} options={[{ value: "", label: "全部種類" }, ...Object.entries(KINDS).map(([value, label]) => ({ value, label }))]} />
        <Select value={status} onChange={setStatus} style={{ width: 130 }} options={[{ value: "", label: "全部狀態" }, ...Object.entries(LUBE_STATUS).map(([value, s]) => ({ value, label: s.label }))]} />
        {model && (
          <>
            <Link href={`/lube/specs/${model}`}>機種潤滑點</Link>
            <Button size="small" icon={<FileExcelOutlined />} href={authUrl(`/api/lube/stats.xlsx?model_id=${model}`)}>
              統計 Excel
            </Button>
          </>
        )}
      </Space>
      {st && (
        <Card size="small" title="機種統計（已接受的紀錄）" style={{ marginBottom: 12 }} data-testid="lb-stats">
          {st.count ? (
            <>
              <Descriptions size="small" column={{ xs: 1, md: 3 }}>
                <Descriptions.Item label="紀錄">{`${st.count}（換油 ${st.change}、回廠檢查 ${st.service}、特採 ${st.deviation}）`}</Descriptions.Item>
              </Descriptions>
              {st.points.map((p) => (
                <div key={p.key} style={{ marginTop: 8 }}>
                  <Typography.Text strong>
                    {p.name}（{p.part_label}）：回廠檢查 {p.count} 次，不合格 {p.fail} 次{p.fail_rate !== null && `（${(p.fail_rate * 100).toFixed(0)}%）`}，漏油 {p.leaks} 次
                  </Typography.Text>
                  <Row gutter={16}>
                    <Col xs={24} md={8}>
                      <MiniHist title="黏度變化" values={p.viscosity_change} unit="%" testid="lb-hist" />
                    </Col>
                    <Col xs={24} md={8}>
                      <MiniHist title="清淨度（≥6 µm 代碼）" values={p.iso6} unit="" testid="lb-hist" />
                    </Col>
                    <Col xs={24} md={8}>
                      <MiniHist title={`實際換油間隔（規定 ${p.hours ?? "—"} h）`} values={p.intervals} unit="h" testid="lb-hist" />
                    </Col>
                  </Row>
                </div>
              ))}
            </>
          ) : (
            <Empty description="這個機種還沒有已接受的紀錄" image={Empty.PRESENTED_IMAGE_SIMPLE} />
          )}
        </Card>
      )}
      <Table<LubeBrief>
        className="pdm-sticky"
        rowKey="id"
        size="small"
        loading={rows === null}
        dataSource={rows ?? []}
        columns={[
          { title: "單號", dataIndex: "number", render: (v, r) => <Link href={`/lube/${r.id}`}>{v}</Link> },
          { title: "機台", render: (_, r) => <Link href={`/machines/${r.machine.id}`}>{r.machine.serial}</Link> },
          { title: "種類", dataIndex: "kind_label" },
          { title: "日期", dataIndex: "done_on" },
          { title: "運轉時數", render: (_, r) => (r.run_hours === null ? "—" : `${r.run_hours} h`) },
          { title: "摘要", dataIndex: "summary", render: (v: string) => v.split("、").slice(1).join("、") || "—" },
          {
            title: "狀態",
            render: (_, r) => (
              <Space size={4}>
                <Tag color={LUBE_STATUS[r.status].color}>
                  {r.status_label}
                  {r.result_label && `（${r.result_label}）`}
                </Tag>
                {r.status === "open" && <Tag color={LUBE_JUDGE[r.judge]?.color}>{r.judge_label}</Tag>}
              </Space>
            ),
          },
        ]}
      />
    </>
  );

  const dueTab = (
    <>
      <Space style={{ marginBottom: 12 }}>
        <Select
          value={dueState}
          onChange={setDueState}
          style={{ width: 140 }}
          options={[{ value: "", label: "全部" }, ...["overdue", "due_soon", "ok"].map((k) => ({ value: k, label: LUBE_DUE[k].label }))]}
          data-testid="lb-due-filter"
        />
        <Button size="small" icon={<FileExcelOutlined />} href={authUrl("/api/lube/due.xlsx")}>
          匯出 Excel
        </Button>
      </Space>
      <Table<LubeDue>
        className="pdm-sticky"
        rowKey={(d) => `${d.machine?.id}-${d.key}`}
        size="small"
        loading={due === null}
        dataSource={due ?? []}
        data-testid="lb-due-all"
        columns={[
          { title: "機台", render: (_, d) => <Link href={`/machines/${d.machine!.id}`}>{d.machine!.serial}</Link> },
          { title: "客戶", render: (_, d) => d.machine!.customer },
          { title: "潤滑點", dataIndex: "name" },
          { title: "油品", render: (_, d) => `${d.oil}，${d.qty} ${d.unit}` },
          { title: "預估目前", render: (_, d) => (d.est_hours === null ? "—" : `${d.est_hours} h`) },
          { title: "到期", render: (_, d) => `${d.due_date}${d.due_hours !== null ? `・${d.due_hours} h` : ""}（${d.by === "hours" ? "依時數" : "依時間"}）` },
          {
            title: "狀態",
            render: (_, d) => (
              <Tag color={LUBE_DUE[d.state]?.color}>
                {LUBE_DUE[d.state]?.label}
                {d.days !== null && d.state !== "ok" && (d.days > 0 ? `（${d.days} 天）` : `（逾 ${-d.days} 天）`)}
              </Tag>
            ),
          },
        ]}
      />
    </>
  );

  return (
    <Card title="潤滑與油品" data-testid="lb-list" extra={<Link href="/lube/oils">油品主檔</Link>}>
      <Typography.Paragraph type="secondary">
        依機種潤滑點記錄組裝與出貨加注、換油與回廠檢查。換油到期依時間與運轉時數擇先到，快到期（30 天內）與逾期會通知工程師，也可以從機台頁一鍵建立保養工單；出貨加注紀錄與潤滑保養表會放進出貨文件包。
      </Typography.Paragraph>
      <Tabs
        activeKey={tab}
        onChange={setTab}
        items={[
          { key: "records", label: "紀錄與統計", children: records },
          { key: "due", label: <span data-testid="lb-tab-due">換油到期{due && due.some((d) => d.state !== "ok") ? `（${due.filter((d) => d.state !== "ok").length}）` : ""}</span>, children: dueTab },
        ]}
      />
    </Card>
  );
}

export default function LubeList() {
  return (
    <Suspense fallback={<Card loading />}>
      <ListInner />
    </Suspense>
  );
}
