"use client";

import { DeleteOutlined, DownloadOutlined, FilePdfOutlined, LockOutlined, UnlockOutlined, UploadOutlined } from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  Checkbox,
  Col,
  DatePicker,
  Descriptions,
  Form,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Row,
  Select,
  Space,
  Table,
  Tabs,
  Tag,
  Typography,
  Upload,
} from "antd";
import type { ButtonProps } from "antd";
import type { Dayjs } from "dayjs";
import dayjs from "dayjs";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import { CapabilityCards, ControlChart, Histogram, SPC_COLORS as C, fmt } from "@/components/Spc";
import SpcAlarms from "@/components/SpcAlarms";
import { SpecialTag } from "@/components/ControlPlan";
import { api, apiForm, authUrl, type SpcDetail, type SpcImportResult, type SpcPoint, type SpcRule, type User } from "@/lib/api";

const KIND_FILTERS: Record<string, { value: string; label: string }[]> = {
  inspection: [
    { value: "", label: "全部檢驗種類" },
    { value: "incoming", label: "進料抽驗" },
    { value: "first_article", label: "首件檢驗" },
    { value: "prototype", label: "試作檢驗" },
  ],
  assembly: [
    { value: "", label: "組裝與出廠檢驗" },
    { value: "assembly", label: "只看組裝" },
    { value: "final_test", label: "只看出廠檢驗" },
  ],
};

function SettingsForm({ d, onSaved }: { d: SpcDetail; onSaved: (x: SpcDetail) => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [users, setUsers] = useState<User[]>([]);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api<User[]>("/api/users").then((u) => setUsers(u.filter((x) => x.is_active))).catch(() => undefined);
  }, []);
  async function save() {
    const v = await form.validateFields();
    setBusy(true);
    try {
      onSaved(await api<SpcDetail>(`/api/spc/${d.id}`, { method: "PATCH", json: { ...v, owner_id: v.owner_id ?? null } }));
      message.success("已儲存");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const fixedN = d.source === "assembly" || d.source === "calibration";
  return (
    <Form
      form={form}
      layout="vertical"
      disabled={!d.can_edit}
      style={{ maxWidth: 760 }}
      initialValues={{
        name: d.name,
        nominal: d.nominal,
        usl: d.usl,
        lsl: d.lsl,
        unit: d.unit,
        subgroup_size: d.subgroup_size,
        baseline_size: d.baseline_size,
        cpk_target: d.cpk_target,
        rules: d.rules,
        owner_id: d.owner?.id,
        kind_filter: d.kind_filter,
        supplier: d.supplier,
        note: d.note,
      }}
    >
      <Form.Item name="name" label="名稱" rules={[{ required: true }]}>
        <Input />
      </Form.Item>
      <Space wrap align="start">
        <Form.Item name="nominal" label="公稱值">
          <InputNumber style={{ width: 130 }} />
        </Form.Item>
        <Form.Item name="lsl" label="規格下限" extra="單邊規格可留空">
          <InputNumber style={{ width: 130 }} />
        </Form.Item>
        <Form.Item name="usl" label="規格上限">
          <InputNumber style={{ width: 130 }} data-testid="spc-set-usl" />
        </Form.Item>
        <Form.Item name="unit" label="單位">
          <Input style={{ width: 80 }} />
        </Form.Item>
      </Space>
      <Space wrap align="start">
        <Form.Item name="subgroup_size" label="子群組大小" extra={fixedN ? "每台一個值，固定 I-MR" : "1 = I-MR；2～10 = X̄-R"}>
          <InputNumber min={1} max={10} disabled={fixedN} style={{ width: 110 }} />
        </Form.Item>
        <Form.Item name="baseline_size" label="計算界限的組數" extra="自動界限用最前面的 N 組">
          <InputNumber min={5} max={500} style={{ width: 130 }} />
        </Form.Item>
        <Form.Item name="cpk_target" label="Cpk 目標">
          <InputNumber min={0.5} max={5} step={0.01} style={{ width: 110 }} />
        </Form.Item>
        <Form.Item name="owner_id" label="負責人" extra="收到異常通知">
          <Select allowClear style={{ width: 160 }} showSearch optionFilterProp="label" options={users.map((u) => ({ value: u.id, label: u.display_name || u.username }))} />
        </Form.Item>
      </Space>
      {KIND_FILTERS[d.source] && (
        <Space wrap align="start">
          <Form.Item name="kind_filter" label="紀錄種類">
            <Select style={{ width: 180 }} options={KIND_FILTERS[d.source]} />
          </Form.Item>
          {d.source === "inspection" && (
            <Form.Item name="supplier" label="只看這個廠商" extra="空白＝全部廠商（單頁上方也能暫時篩選）">
              <Input style={{ width: 200 }} />
            </Form.Item>
          )}
        </Space>
      )}
      <Form.Item name="rules" label="判異規則">
        <Checkbox.Group options={(Object.keys(d.rule_labels) as SpcRule[]).map((r) => ({ value: r, label: d.rule_labels[r] }))} style={{ display: "grid", gap: 4 }} />
      </Form.Item>
      <Form.Item name="note" label="備註">
        <Input.TextArea rows={2} />
      </Form.Item>
      {d.can_edit && (
        <Button type="primary" onClick={save} loading={busy} data-testid="spc-settings-save">
          儲存
        </Button>
      )}
    </Form>
  );
}

function ManualEntry({ d, onChanged }: { d: SpcDetail; onChanged: (x?: SpcDetail) => void }) {
  const { message } = App.useApp();
  const [on, setOn] = useState<Dayjs>(dayjs());
  const [label, setLabel] = useState("");
  const [vals, setVals] = useState<(number | null)[]>(Array(d.n).fill(null));
  const [busy, setBusy] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [res, setRes] = useState<SpcImportResult | null>(null);
  async function add() {
    setBusy(true);
    try {
      const x = await api<SpcDetail>(`/api/spc/${d.id}/points`, { method: "POST", json: { measured_on: on.format("YYYY-MM-DD"), label, values: vals } });
      setVals(Array(d.n).fill(null));
      setLabel("");
      message.success("已新增");
      onChanged(x);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function run(apply: boolean) {
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    fd.append("apply", apply ? "true" : "false");
    try {
      const r = await apiForm<SpcImportResult>(`/api/spc/${d.id}/import`, fd);
      setRes(r);
      if (apply) {
        message.success(`已匯入 ${r.ok} 組`);
        onChanged();
      }
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  return (
    <Space direction="vertical" style={{ width: "100%" }} size="large">
      <Card size="small" title="新增一組量測值">
        <Space wrap>
          <DatePicker value={on} allowClear={false} onChange={(v) => v && setOn(v)} />
          <Input placeholder="標籤（批號、序號）" value={label} onChange={(e) => setLabel(e.target.value)} style={{ width: 160 }} data-testid="spc-point-label" />
          {vals.map((v, i) => (
            <InputNumber key={i} placeholder={`值${i + 1}`} value={v} onChange={(x) => setVals(vals.map((y, j) => (j === i ? x : y)))} style={{ width: 110 }} data-testid={`spc-point-v${i}`} />
          ))}
          <Button type="primary" onClick={add} loading={busy} disabled={vals.some((v) => v === null)} data-testid="spc-point-add">
            新增
          </Button>
        </Space>
      </Card>
      <Card size="small" title="Excel 匯入">
        <Space direction="vertical" style={{ width: "100%" }}>
          <Typography.Text type="secondary">第一列標題：日期、標籤、{Array.from({ length: d.n }, (_, i) => `值${i + 1}`).join("、")}、備註。先「檢查」再「套用」。</Typography.Text>
          <Space>
            <Upload beforeUpload={(f) => { setFile(f); setRes(null); return false; }} maxCount={1} accept=".xlsx" onRemove={() => setFile(null)}>
              <Button icon={<UploadOutlined />}>選擇檔案</Button>
            </Upload>
            <Button onClick={() => run(false)} disabled={!file}>檢查</Button>
            <Button type="primary" onClick={() => run(true)} disabled={!file || !res || res.errors > 0}>套用</Button>
          </Space>
          {res && (
            <Alert type={res.errors ? "warning" : "success"} showIcon message={`可匯入 ${res.ok} 組，錯誤 ${res.errors} 列`}
              description={res.errors ? res.rows.filter((r) => r.error).map((r) => <div key={r.row}>第 {r.row} 列：{r.error}</div>) : undefined} />
          )}
        </Space>
      </Card>
    </Space>
  );
}

function PointsTable({ d, onExclude, onInclude, onDelete }: {
  d: SpcDetail;
  onExclude: (p: SpcPoint) => void;
  onInclude: (p: SpcPoint) => void;
  onDelete: (p: SpcPoint) => void;
}) {
  const xl = d.mode === "xbar_r" ? "X̄" : "I";
  const rl = d.mode === "xbar_r" ? "R" : "MR";
  return (
    <Table<SpcPoint>
      rowKey="key"
      size="small"
      dataSource={[...d.points].reverse()}
      pagination={{ pageSize: 30, hideOnSinglePage: true }}
      data-testid="spc-points"
      rowClassName={(p) => (p.excluded || p.short ? "ant-table-row-disabled" : "")}
      columns={[
        { title: "日期", dataIndex: "date", width: 100 },
        { title: "標籤", render: (_, p) => (p.link ? <Link href={p.link}>{p.label}</Link> : p.label) },
        ...(d.n > 1 ? [{ title: "量測值", render: (_: unknown, p: SpcPoint) => p.values.map((v) => fmt(v, 6)).join("、") }] : []),
        { title: xl, width: 100, align: "right" as const, render: (_: unknown, p: SpcPoint) => fmt(p.x, 6) },
        { title: rl, width: 90, align: "right" as const, render: (_: unknown, p: SpcPoint) => fmt(p.r, 6) },
        ...(d.filters.suppliers.length ? [{ title: "廠商", dataIndex: "supplier", width: 110 }] : []),
        ...(d.filters.gauges.length ? [{ title: "量具", dataIndex: "gauge", width: 90 }] : []),
        {
          title: "判異",
          width: 150,
          render: (_: unknown, p: SpcPoint) =>
            p.excluded || p.short ? (
              <Typography.Text type="secondary">排除：{p.exclude_reason}</Typography.Text>
            ) : (
              p.rules.map((r) => (
                <Tag key={r} color="red" title={d.rule_labels[r]}>
                  ◆ {r.toUpperCase()}
                </Tag>
              ))
            ),
        },
        {
          title: "",
          width: 120,
          render: (_: unknown, p: SpcPoint) =>
            d.can_edit && (
              <Space size={4}>
                {!p.short &&
                  (p.excluded ? (
                    <Button size="small" type="link" onClick={() => onInclude(p)}>
                      取消排除
                    </Button>
                  ) : (
                    <Button size="small" type="link" onClick={() => onExclude(p)} data-testid="spc-exclude">
                      排除
                    </Button>
                  ))}
                {p.point_id && (
                  <Popconfirm title="刪除這組量測值？" onConfirm={() => onDelete(p)}>
                    <Button size="small" type="link" danger icon={<DeleteOutlined />} aria-label="刪除" />
                  </Popconfirm>
                )}
              </Space>
            ),
        },
      ]}
    />
  );
}

function SpcDetailInner() {
  const { id } = useParams<{ id: string }>();
  const params = useSearchParams();
  const router = useRouter();
  const { message } = App.useApp();
  const [d, setD] = useState<SpcDetail | null>(null);
  const [range, setRange] = useState<[Dayjs | null, Dayjs | null] | null>(null);
  const [supplier, setSupplier] = useState(params.get("supplier") ?? "");
  const [gauge, setGauge] = useState<number | undefined>();
  const [tab, setTab] = useState("points");
  const [ex, setEx] = useState<SpcPoint | null>(null);
  const [reason, setReason] = useState("");
  const [err, setErr] = useState("");

  const qs = useCallback(() => {
    const p = new URLSearchParams();
    if (range?.[0]) p.set("since", range[0].format("YYYY-MM-DD"));
    if (range?.[1]) p.set("until", range[1].format("YYYY-MM-DD"));
    if (supplier) p.set("supplier", supplier);
    if (gauge) p.set("gauge_id", String(gauge));
    return p.toString();
  }, [range, supplier, gauge]);
  const filtered = !!(range?.[0] || range?.[1] || supplier || gauge);

  const load = useCallback(() => {
    api<SpcDetail>(`/api/spc/${id}?${qs()}`)
      .then(setD)
      .catch((e) => setErr(e.message));
  }, [id, qs]);
  useEffect(load, [load]);

  // 修改後重新套用篩選
  const after = (x?: SpcDetail) => (x && !filtered ? setD(x) : load());
  async function post(path: string, json?: unknown, okMsg?: string) {
    try {
      const x = await api<SpcDetail>(`/api/spc/${id}${path}`, { method: "POST", json: json ?? {} });
      if (okMsg) message.success(okMsg);
      after(x);
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  if (err) return <Alert type="error" message={err} />;
  if (!d) return <Card loading />;
  const lim = d.limits;
  const xl = d.mode === "xbar_r" ? "X̄" : "I";
  const rl = d.mode === "xbar_r" ? "R" : "MR";
  const openAlarms = d.alarms.filter((a) => a.status !== "closed").length;
  return (
    <Space direction="vertical" style={{ width: "100%" }} size="middle" data-testid="spc-detail">
      <Card
        title={
          <Space wrap>
            <Link href="/spc">量測統計 SPC</Link>
            <span>/</span>
            <span>
              {d.number} {d.name}
            </span>
            <SpecialTag mark={d.special} />
            <Tag>{d.source_label}</Tag>
            {d.status === "paused" && <Tag>已暫停</Tag>}
            {d.frozen && (
              <Tag color="blue" icon={<LockOutlined />}>
                界限凍結
              </Tag>
            )}
          </Space>
        }
        extra={
          <Space wrap>
            <Button icon={<DownloadOutlined />} href={authUrl(`/api/spc/${d.id}/export.xlsx?${qs()}`)}>
              Excel
            </Button>
            <Button icon={<FilePdfOutlined />} href={authUrl(`/api/spc/${d.id}/report.pdf?${qs()}`)} target="_blank">
              報告 PDF
            </Button>
            {d.can_edit &&
              (d.frozen ? (
                <Popconfirm title="改回自動計算管制界限？" onConfirm={() => post("/recalc", {}, "已改回自動計算")}>
                  <Button icon={<UnlockOutlined />}>重新計算界限</Button>
                </Popconfirm>
              ) : (
                <Popconfirm title="以目前的界限凍結？之後新的量測不會改變管制界限。" onConfirm={() => post("/freeze", {}, "已凍結管制界限")}>
                  <Button icon={<LockOutlined />} disabled={!lim} data-testid="spc-freeze">
                    凍結界限
                  </Button>
                </Popconfirm>
              ))}
            {d.can_edit && (
              <Button onClick={() => post("/status", { status: d.status === "active" ? "paused" : "active" })}>{d.status === "active" ? "暫停" : "啟用"}</Button>
            )}
            {d.can_delete && (
              <Popconfirm
                title="刪除這個管制項目？手動量測點與異常紀錄會一起刪除。"
                onConfirm={async () => {
                  await api(`/api/spc/${d.id}`, { method: "DELETE" });
                  router.push("/spc");
                }}
              >
                <Button danger icon={<DeleteOutlined />} aria-label="刪除" />
              </Popconfirm>
            )}
          </Space>
        }
      >
        <Descriptions size="small" column={{ xs: 1, sm: 2, lg: 4 }}>
          <Descriptions.Item label="規格">{d.spec_text || "—"}</Descriptions.Item>
          <Descriptions.Item label="文件">{d.document ? <Link href={`/documents/${d.document.id}`}>{d.document.full_number} {d.document.title}</Link> : "—"}</Descriptions.Item>
          <Descriptions.Item label="管制圖">
            {d.mode === "xbar_r" ? `X̄-R（n = ${d.n}）` : "個別值 I-MR"}
          </Descriptions.Item>
          <Descriptions.Item label="負責人">{d.owner?.name ?? "—"}</Descriptions.Item>
          <Descriptions.Item label="管制界限">
            {lim ? `${lim.source === "frozen" ? `凍結（${lim.by ?? ""} ${lim.at?.slice(0, 10) ?? ""}）` : "自動"}，依 ${lim.based_on} 組` : "資料不足（至少 5 組）"}
          </Descriptions.Item>
          {d.supplier && <Descriptions.Item label="廠商">{d.supplier}</Descriptions.Item>}
        </Descriptions>
        {openAlarms > 0 && (
          <Alert
            type="error"
            showIcon
            style={{ marginTop: 8 }}
            message={`${openAlarms} 筆異常未結案`}
            action={
              <Button size="small" onClick={() => setTab("alarms")}>
                查看
              </Button>
            }
          />
        )}
      </Card>

      <Space wrap data-testid="spc-filters">
        <DatePicker.RangePicker value={range as [Dayjs, Dayjs] | null} onChange={(v) => setRange(v as [Dayjs | null, Dayjs | null] | null)} allowEmpty={[true, true]} />
        {d.filters.suppliers.length > 0 && (
          <Select value={supplier} onChange={setSupplier} style={{ width: 160 }} data-testid="spc-filter-supplier"
            options={[{ value: "", label: "全部廠商" }, ...d.filters.suppliers.map((s) => ({ value: s, label: s }))]} />
        )}
        {d.filters.gauges.length > 0 && (
          <Select allowClear placeholder="全部量具" value={gauge} onChange={setGauge} style={{ width: 180 }}
            options={d.filters.gauges.map((g) => ({ value: g.id, label: `${g.number} ${g.name}` }))} />
        )}
        {filtered && <Typography.Text type="secondary">篩選中：管制界限{d.frozen ? "維持凍結值" : "依篩選後的資料計算"}</Typography.Text>}
      </Space>

      <CapabilityCards cap={d.capability} unit={d.unit} />

      <Card size="small">
        <ControlChart
          title={`${xl} 管制圖`}
          testId="spc-chart-x"
          unit={d.unit}
          points={d.points}
          value={(p) => p.x}
          lines={[
            { y: lim?.ucl, label: "UCL", color: C.limit, dash: "6 4" },
            { y: lim?.cl, label: "CL", color: C.cl },
            { y: lim?.lcl, label: "LCL", color: C.limit, dash: "6 4" },
            ...(d.mode === "imr" || d.n === 1
              ? [
                  { y: d.usl, label: "USL", color: C.spec, dash: "2 3" },
                  { y: d.lsl, label: "LSL", color: C.spec, dash: "2 3" },
                ]
              : []),
          ]}
        />
        <ControlChart
          title={`${rl} 管制圖`}
          testId="spc-chart-r"
          height={170}
          unit={d.unit}
          points={d.points}
          value={(p) => p.r}
          flag={(p) => p.rules.includes("r6")}
          lines={[
            { y: lim?.r_ucl, label: "UCL", color: C.limit, dash: "6 4" },
            { y: lim?.r_cl, label: "CL", color: C.cl },
          ]}
        />
        <Space size="large" wrap style={{ fontSize: 12, color: C.muted }}>
          <span>
            <svg width="22" height="10" aria-hidden>
              <line x1="0" x2="22" y1="5" y2="5" stroke={C.data} strokeWidth="2" />
              <circle cx="11" cy="5" r="3.5" fill={C.data} />
            </svg>{" "}
            量測點
          </span>
          <span>
            <svg width="14" height="14" aria-hidden>
              <path d="M7 1 L13 7 L7 13 L1 7 Z" fill={C.alarm} />
            </svg>{" "}
            判異點
          </span>
          <span>
            <svg width="12" height="12" aria-hidden>
              <circle cx="6" cy="6" r="4" fill="#fff" stroke={C.excluded} strokeWidth="1.5" />
            </svg>{" "}
            已排除
          </span>
          <span>
            <svg width="22" height="10" aria-hidden>
              <line x1="0" x2="22" y1="5" y2="5" stroke={C.limit} strokeWidth="1.25" strokeDasharray="6 4" />
            </svg>{" "}
            管制界限
          </span>
          {(d.mode === "imr" || d.n === 1) && (
            <span>
              <svg width="22" height="10" aria-hidden>
                <line x1="0" x2="22" y1="5" y2="5" stroke={C.spec} strokeWidth="1.25" strokeDasharray="2 3" />
              </svg>{" "}
              規格界限
            </span>
          )}
          {d.mode === "xbar_r" && <span>X̄ 圖是子群組平均，規格界限只畫在分布圖</span>}
        </Space>
      </Card>

      <Row gutter={16}>
        <Col xs={24} lg={14}>
          <Card size="small">
            <Histogram d={d} />
          </Card>
        </Col>
        <Col xs={24} lg={10}>
          <Card size="small" title="怎麼看">
            <Typography.Paragraph style={{ fontSize: 13, marginBottom: 6 }}>
              <b>管制圖</b>看製程穩不穩定：點超出 UCL／LCL 或出現連續偏一側、持續上升等型態，代表有特殊原因（刀具磨耗、換料、量具偏差），要找原因。
            </Typography.Paragraph>
            <Typography.Paragraph style={{ fontSize: 13, marginBottom: 6 }}>
              <b>Cpk</b> 看製程夠不夠好：≥ 1.33 一般視為足夠，1～1.33 要注意，&lt; 1 會持續產生不良。Cp 高但 Cpk 低表示分散夠小但偏離中心，調整中心即可改善。
            </Typography.Paragraph>
            <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginBottom: 0 }}>
              管制界限是製程自己的表現，規格界限是圖面要求，兩者不同。製程穩定後建議凍結界限，之後的點才有比較基準。
            </Typography.Paragraph>
          </Card>
        </Col>
      </Row>

      <Card size="small">
        <Tabs
          activeKey={tab}
          onChange={setTab}
          items={[
            { key: "points", label: `點資料（${d.points.length}）`, children: (
              <PointsTable d={d} onExclude={(p) => { setEx(p); setReason(""); }} onInclude={(p) => post("/include", { key: p.key }, "已取消排除")}
                onDelete={async (p) => {
                  try {
                    after(await api<SpcDetail>(`/api/spc/${id}/points/${p.point_id}`, { method: "DELETE" }));
                  } catch (e) {
                    message.error((e as Error).message);
                  }
                }} />
            ) },
            { key: "alarms", label: `異常（${d.alarms.length}）`, children: <SpcAlarms rows={d.alarms} canHandle={() => d.can_handle} onChanged={load} /> },
            ...(d.source === "manual" && d.can_edit ? [{ key: "manual", label: "輸入與匯入", children: <ManualEntry d={d} onChanged={after} /> }] : []),
            { key: "settings", label: "設定", children: <SettingsForm key={`${d.id}-${d.subgroup_size}-${d.usl}-${d.lsl}`} d={d} onSaved={(x) => after(x)} /> },
          ]}
        />
      </Card>

      <Modal title="排除量測點" open={!!ex} onCancel={() => setEx(null)} destroyOnClose
        okButtonProps={{ disabled: !reason.trim(), "data-testid": "spc-exclude-ok" } as ButtonProps}
        onOk={async () => {
          if (!ex) return;
          await post("/exclude", { key: ex.key, reason }, "已排除");
          setEx(null);
        }}>
        <Typography.Paragraph>
          {ex?.label}（{ex?.date}）：排除後不納入管制界限與製程能力計算，圖上以空心點顯示。
        </Typography.Paragraph>
        <Input.TextArea rows={2} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="原因（必填），例如：量具掉落後量測、試切件" data-testid="spc-exclude-reason" />
      </Modal>
    </Space>
  );
}

export default function SpcDetailPage() {
  return (
    <Suspense>
      <SpcDetailInner />
    </Suspense>
  );
}
