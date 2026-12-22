"use client";

import { CheckSquareOutlined, DiffOutlined, DownloadOutlined, PlusOutlined, SearchOutlined, UploadOutlined } from "@ant-design/icons";
import { App, Button, Card, Col, Form, InputNumber, Input, Modal, Row, Select, Space, Table, Tabs, Tag, Tooltip, Typography, Upload } from "antd";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import { CamChecklistModal } from "@/components/CamAi";
import CamCaseModal from "@/components/CamCaseModal";
import { CompareModal, Issues, VERDICT_COLOR } from "@/components/CamShared";
import {
  api,
  apiForm,
  type CamCase,
  type CamMeta,
  type CamRange,
  type CamSimilar,
  type CamSimilarRow,
} from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

const n = (v: unknown) => (v === null || v === undefined || v === "" ? "—" : String(v));

function SimilarTab({ meta, initial }: { meta: CamMeta | null; initial?: Record<string, unknown> }) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [res, setRes] = useState<CamSimilar | null>(null);
  const [busy, setBusy] = useState(false);
  const [sel, setSel] = useState<number[]>([]);
  const [cmp, setCmp] = useState<number[] | null>(null);
  const [chk, setChk] = useState<number[] | null>(null);
  const camType = Form.useWatch("cam_type", form);
  useEffect(() => {
    form.setFieldsValue({ cam_type: "lead", same_type: false, ...initial });
  }, [form, initial]);
  async function run() {
    const v = await form.validateFields();
    setBusy(true);
    try {
      setRes(await api<CamSimilar>(`/api/cam-cases/similar?same_type=${!!v.same_type}`, { method: "POST", json: v }));
      setSel([]);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const num = (k: string, label: string, unit: string) => (
    <Col xs={12} md={6} key={k}>
      <Form.Item name={k} label={label}>
        <InputNumber min={0} style={{ width: "100%" }} addonAfter={unit || undefined} data-testid={`sim-${k}`} />
      </Form.Item>
    </Col>
  );
  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card size="small">
        <Form form={form} layout="vertical" size="small">
          <Row gutter={12}>
            <Col xs={12} md={6}>
              <Form.Item name="cam_type" label="型式">
                <Select options={Object.entries(meta?.cam_types ?? {}).map(([value, label]) => ({ value, label }))} />
              </Form.Item>
            </Col>
            {num("center", "中心距 C", "mm")}
            {num("turret_r", "滾子節圓半徑 R", "mm")}
            {camType === "index" ? num("stops", "分度數 N", "等分") : num("z", "轉塔滾子數 Z", "顆")}
            {num("roller_d", "滾子外徑", "mm")}
            {camType !== "index" && num("wrap", "凸輪包角", "°")}
            {num("preload", "每顆滾子預壓力", "N")}
            {num("t_max", "最大輸出扭矩", "N·m")}
            {num("max_rpm", "轉盤最高轉速", "rpm")}
            <Col xs={12} md={6}>
              <Form.Item name="same_type" label="範圍">
                <Select options={[{ value: false, label: "所有型式（不同型式打 7 折）" }, { value: true, label: "只找同型式" }]} />
              </Form.Item>
            </Col>
          </Row>
          <Space>
            <Button type="primary" icon={<SearchOutlined />} loading={busy} onClick={run} data-testid="sim-run">
              找相似設計
            </Button>
            <Button icon={<DiffOutlined />} disabled={sel.length < 2 || sel.length > 4} onClick={() => setCmp(sel)} data-testid="sim-compare">
              並排比較（{sel.length}）
            </Button>
            <Button icon={<CheckSquareOutlined />} disabled={sel.length < 1 || sel.length > 8} onClick={() => setChk(sel)} data-testid="sim-checklist">
              整理設計檢查清單
            </Button>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              權重：{meta?.weights.map((w) => `${w.label} ${w.weight}`).join("、")}；只比兩邊都有填的參數
            </Typography.Text>
          </Space>
        </Form>
      </Card>
      {res && (
        <Table<CamSimilarRow>
          rowKey="id"
          size="small"
          pagination={false}
          dataSource={res.results}
          data-testid="sim-results"
          rowSelection={{ selectedRowKeys: sel, onChange: (k) => setSel(k as number[]) }}
          locale={{ emptyText: "沒有可比較的案例（案例要填中心距、R 與滾子數或分度數）" }}
          columns={[
            { title: "相似度", dataIndex: "similarity", width: 80, render: (v: number) => <Tag color={v >= 0.9 ? "green" : v >= 0.75 ? "blue" : "default"}>{(Math.round(v * 1000) / 10).toFixed(1)}%</Tag> },
            { title: "案例", render: (_, c) => <Link href={`/cam-cases/${c.id}`}>{`${c.number} ${c.title}`}</Link> },
            { title: "型式", dataIndex: "cam_type_label", width: 130, ellipsis: true },
            {
              title: "差異",
              render: (_, c) => (
                <Space size={[4, 4]} wrap>
                  {c.diffs.map((d) => (
                    <Tooltip key={d.key} title={`${d.label}：查詢 ${d.query}、案例 ${d.case}`}>
                      <Tag color={d.pct === 0 ? "default" : Math.abs(d.pct ?? 100) <= 10 ? "blue" : "orange"}>
                        {d.label} {d.pct === null ? "" : d.pct > 0 ? `+${d.pct}%` : `${d.pct}%`}
                      </Tag>
                    </Tooltip>
                  ))}
                </Space>
              ),
            },
            { title: "精度實測", dataIndex: "acc_measured", width: 90, render: (v) => (v == null ? "—" : `${v}″`) },
            { title: "判定", dataIndex: "verdict_label", width: 80, render: (v, c) => <Tag color={VERDICT_COLOR[c.verdict]}>{v}</Tag> },
            { title: "問題數", width: 110, render: (_, c) => <Issues c={c} /> },
          ]}
        />
      )}
      <CompareModal ids={cmp} onClose={() => setCmp(null)} />
      <CamChecklistModal ids={chk} onClose={() => setChk(null)} />
    </Space>
  );
}

function RangesTab() {
  const [data, setData] = useState<CamRange[]>([]);
  useEffect(() => {
    api<CamRange[]>("/api/cam-cases/ranges").then(setData).catch(() => {});
  }, []);
  return (
    <Row gutter={16}>
      {data.map((g) => (
        <Col xs={24} lg={12} key={g.cam_type}>
          <Card size="small" title={`${g.label}：${g.count} 筆（良好 ${g.good}、有問題 ${g.issue}）`} data-testid={`range-${g.cam_type}`}>
            <Table
              size="small"
              rowKey="key"
              pagination={false}
              dataSource={g.params}
              columns={[
                { title: "參數", dataIndex: "label", render: (v, r) => `${v}${r.unit ? `（${r.unit}）` : ""}` },
                { title: "筆數", dataIndex: "n", width: 60, align: "right" },
                { title: "最小", dataIndex: "min", width: 80, align: "right" },
                { title: "中位數", dataIndex: "median", width: 80, align: "right" },
                { title: "最大", dataIndex: "max", width: 80, align: "right" },
              ]}
            />
          </Card>
        </Col>
      ))}
    </Row>
  );
}

function CamCasesPage() {
  const { message } = App.useApp();
  const router = useRouter();
  const params = useSearchParams();
  const user = useCurrentUser();
  const editor = canEdit(user);
  const [meta, setMeta] = useState<CamMeta | null>(null);
  const [rows, setRows] = useState<CamCase[]>([]);
  const [loading, setLoading] = useState(false);
  const [filters, setFilters] = useState<Record<string, string>>({});
  const [sel, setSel] = useState<number[]>([]);
  const [cmp, setCmp] = useState<number[] | null>(null);
  const [chk, setChk] = useState<number[] | null>(null);
  const initialRuns = (params.get("runs") ?? "").split(",").filter(Boolean).map(Number);
  const [adding, setAdding] = useState(params.get("new") === "1");
  const tab = params.get("tab") ?? "list";

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const sp = new URLSearchParams(Object.entries(filters).filter(([, v]) => v));
      setRows(await api<CamCase[]>(`/api/cam-cases?${sp}`));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [filters, message]);
  useEffect(() => {
    api<CamMeta>("/api/cam-cases/meta").then(setMeta).catch(() => {});
  }, []);
  useEffect(() => {
    load();
  }, [load]);

  const opt = (o?: Record<string, string>) => Object.entries(o ?? {}).map(([value, label]) => ({ value, label }));
  const filt = (k: string, ph: string, o?: Record<string, string>) => (
    <Select allowClear placeholder={ph} style={{ width: 150 }} options={opt(o)} value={filters[k] || undefined} onChange={(v) => setFilters((f) => ({ ...f, [k]: v ?? "" }))} />
  );

  const list = (
    <Space direction="vertical" style={{ width: "100%" }}>
      <Space wrap>
        <Input.Search allowClear placeholder="編號、名稱、經驗摘要、材料" style={{ width: 260 }} onSearch={(q) => setFilters((f) => ({ ...f, q }))} />
        {filt("cam_type", "型式", meta?.cam_types)}
        {filt("axis", "軸", meta?.axes)}
        {filt("status", "狀態", meta?.status)}
        {filt("verdict", "判定", meta?.verdict)}
        <Button icon={<DiffOutlined />} disabled={sel.length < 2 || sel.length > 4} onClick={() => setCmp(sel)}>
          並排比較（{sel.length}）
        </Button>
        <Button icon={<CheckSquareOutlined />} disabled={sel.length < 1 || sel.length > 8} onClick={() => setChk(sel)} data-testid="cam-checklist-open-btn">
          整理設計檢查清單
        </Button>
      </Space>
      <Table<CamCase>
        rowKey="id"
        size="small"
        loading={loading}
        dataSource={rows}
        data-testid="cam-table"
        rowSelection={{ selectedRowKeys: sel, onChange: (k) => setSel(k as number[]) }}
        pagination={{ pageSize: 50, hideOnSinglePage: true }}
        columns={[
          { title: "編號", dataIndex: "number", width: 90, render: (v, c) => <Link href={`/cam-cases/${c.id}`}>{v}</Link> },
          { title: "名稱", dataIndex: "title", render: (v, c) => <Link href={`/cam-cases/${c.id}`}>{v}</Link> },
          { title: "型式", dataIndex: "cam_type", width: 90, render: (v) => (v === "index" ? "分度凸輪" : "等導程") },
          { title: "機種", width: 140, render: (_, c) => c.model?.number ?? "—" },
          {
            title: "Z／N · C · R",
            width: 150,
            render: (_, c) => `${n(c.cam_type === "index" ? c.stops : c.z)} · ${n(c.center)} · ${n(c.turret_r)}`,
          },
          {
            title: "精度 設計／實測",
            width: 130,
            render: (_, c) => (
              <span style={c.acc_over ? { color: "#cf1322" } : undefined}>
                {n(c.acc_design)}／{n(c.acc_measured)}″
              </span>
            ),
          },
          { title: "狀態", dataIndex: "status_label", width: 80 },
          { title: "判定", dataIndex: "verdict_label", width: 80, render: (v, c) => <Tag color={VERDICT_COLOR[c.verdict]}>{v}</Tag> },
          { title: "問題數", width: 110, render: (_, c) => <Issues c={c} /> },
        ]}
      />
    </Space>
  );

  return (
    <Card
      title="滾齒凸輪設計案例庫"
      extra={
        <Space>
          {editor && (
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setAdding(true)} data-testid="cam-add">
              新增案例
            </Button>
          )}
          <Button icon={<DownloadOutlined />} href="/api/cam-cases/export.xlsx">
            匯出 Excel
          </Button>
          {editor && (
            <Upload
              accept=".xlsx"
              showUploadList={false}
              customRequest={async ({ file }) => {
                const f = new FormData();
                f.append("file", file as File);
                try {
                  const r = await apiForm<{ created: number; updated: number; warnings: string[] }>("/api/cam-cases/import", f);
                  message.success(`新增 ${r.created}、更新 ${r.updated} 筆`);
                  if (r.warnings.length) message.warning(r.warnings.slice(0, 5).join("；"), 8);
                  load();
                } catch (e) {
                  message.error((e as Error).message);
                }
              }}
            >
              <Button icon={<UploadOutlined />} data-testid="cam-import">
                匯入 Excel
              </Button>
            </Upload>
          )}
        </Space>
      }
    >
      <Tabs
        activeKey={tab}
        onChange={(t) => router.push(t === "list" ? "/cam-cases" : `/cam-cases?tab=${t}`)}
        items={[
          { key: "list", label: "案例清單", children: list },
          { key: "similar", label: <span data-testid="cam-tab-similar">找相似設計</span>, children: <SimilarTab meta={meta} /> },
          { key: "ranges", label: <span data-testid="cam-tab-ranges">設計範圍</span>, children: <RangesTab /> },
        ]}
      />
      <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginTop: 12 }}>
        Excel 匯入：一列一案；編號已存在就更新，空白儲存格不改原值；機種用圖號、滾子用料號對應。
      </Typography.Paragraph>
      <CamCaseModal
        open={adding}
        meta={meta}
        initialRuns={initialRuns}
        onClose={() => setAdding(false)}
        onSaved={(c) => {
          setAdding(false);
          router.push(`/cam-cases/${c.id}`);
        }}
      />
      <CompareModal ids={cmp} onClose={() => setCmp(null)} />
      <CamChecklistModal ids={chk} onClose={() => setChk(null)} />
    </Card>
  );
}

export default function Page() {
  return (
    <Suspense>
      <CamCasesPage />
    </Suspense>
  );
}
