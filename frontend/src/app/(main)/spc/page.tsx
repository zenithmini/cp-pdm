"use client";

import { PlusOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Form, Input, InputNumber, Modal, Select, Space, Switch, Table, Tabs, Tag, Typography } from "antd";
import type { ButtonProps } from "antd";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import { CpkTag } from "@/components/Spc";
import { SpecialTag } from "@/components/ControlPlan";
import SpcAlarms from "@/components/SpcAlarms";
import { api, type SpcAlarm, type SpcBrief, type SpcSuggestion, type SpcVendor } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

const SOURCES = [
  { value: "inspection", label: "檢驗項目" },
  { value: "assembly", label: "組裝／出廠檢驗" },
  { value: "calibration", label: "精度校正" },
  { value: "manual", label: "手動輸入" },
];

function ManualModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { message } = App.useApp();
  const router = useRouter();
  const [form] = Form.useForm();
  const [busy, setBusy] = useState(false);
  async function save() {
    const v = await form.validateFields();
    setBusy(true);
    try {
      const r = await api<{ id: number }>("/api/spc", { method: "POST", json: { source: "manual", ...v } });
      router.push(`/spc/${r.id}`);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal title="新增手動管制項目" open={open} onCancel={onClose} onOk={save} okButtonProps={{ loading: busy, "data-testid": "spc-manual-save" } as ButtonProps} destroyOnClose>
      <Typography.Paragraph type="secondary">
        量測值不在系統內（例如外包加工廠的量測報告、三次元量測機匯出）時，用手動輸入或 Excel 匯入。檢驗項目與組裝量測請從「建議項目」建立，量測值會自動彙整。
      </Typography.Paragraph>
      <Form form={form} layout="vertical" preserve={false} initialValues={{ subgroup_size: 1, unit: "mm" }}>
        <Form.Item name="name" label="名稱" rules={[{ required: true, message: "請填寫名稱" }]}>
          <Input placeholder="例：蝸桿節圓徑 φ48" data-testid="spc-manual-name" />
        </Form.Item>
        <Space wrap>
          <Form.Item name="nominal" label="公稱值">
            <InputNumber style={{ width: 120 }} />
          </Form.Item>
          <Form.Item name="lsl" label="規格下限">
            <InputNumber style={{ width: 120 }} data-testid="spc-manual-lsl" />
          </Form.Item>
          <Form.Item name="usl" label="規格上限">
            <InputNumber style={{ width: 120 }} data-testid="spc-manual-usl" />
          </Form.Item>
          <Form.Item name="unit" label="單位">
            <Input style={{ width: 80 }} />
          </Form.Item>
          <Form.Item name="subgroup_size" label="子群組大小" extra="每次量幾個；1 = 個別值 I-MR">
            <InputNumber min={1} max={10} style={{ width: 100 }} />
          </Form.Item>
        </Space>
      </Form>
    </Modal>
  );
}

function List() {
  const me = useCurrentUser();
  const params = useSearchParams();
  const [source, setSource] = useState("");
  const [flag, setFlag] = useState(params.get("flag") ?? "");
  const [mine, setMine] = useState(false);
  const [q, setQ] = useState("");
  const [rows, setRows] = useState<SpcBrief[] | null>(null);
  const [adding, setAdding] = useState(false);
  useEffect(() => {
    setRows(null);
    const p = new URLSearchParams();
    if (source) p.set("source", source);
    if (flag === "alarm") p.set("alarm", "true");
    if (flag === "low") p.set("low", "true");
    if (flag === "paused") p.set("status", "paused");
    if (mine) p.set("owner_id", String(me.id));
    if (q) p.set("q", q);
    api<SpcBrief[]>(`/api/spc?${p}`).then(setRows).catch(() => setRows([]));
  }, [source, flag, mine, q, me.id]);
  return (
    <>
      <Space wrap style={{ marginBottom: 12 }}>
        <Select value={source} onChange={setSource} style={{ width: 160 }} options={[{ value: "", label: "全部來源" }, ...SOURCES]} data-testid="spc-filter-source" />
        <Select
          value={flag}
          onChange={setFlag}
          style={{ width: 160 }}
          data-testid="spc-filter-flag"
          options={[
            { value: "", label: "全部" },
            { value: "alarm", label: "有未處理異常" },
            { value: "low", label: "Cpk 不足" },
            { value: "paused", label: "已暫停" },
          ]}
        />
        <Space size={4}>
          <Switch size="small" checked={mine} onChange={setMine} />
          我負責的
        </Space>
        <Input.Search allowClear placeholder="編號、名稱" onSearch={setQ} style={{ width: 220 }} />
        {canEdit(me) && (
          <Button icon={<PlusOutlined />} onClick={() => setAdding(true)} data-testid="spc-new-manual">
            手動項目
          </Button>
        )}
      </Space>
      <Table<SpcBrief>
        rowKey="id"
        size="small"
        loading={!rows}
        dataSource={rows ?? []}
        pagination={{ pageSize: 50, hideOnSinglePage: true }}
        locale={{ emptyText: "還沒有管制項目，到「建議項目」從既有檢驗與量測資料建立" }}
        data-testid="spc-table"
        columns={[
          { title: "編號", width: 100, render: (_, c) => <Link href={`/spc/${c.id}`}>{c.number}</Link> },
          { title: "名稱", render: (_, c) => <><SpecialTag mark={c.special} />{c.name}{c.supplier && <Tag style={{ marginLeft: 6 }}>{c.supplier}</Tag>}</> },
          { title: "來源", dataIndex: "source_label", width: 120 },
          { title: "規格", dataIndex: "spec_text", width: 180 },
          { title: "點數", dataIndex: "count", width: 70, align: "right" },
          { title: "Cpk", width: 130, render: (_, c) => <CpkTag cpk={c.cpk} target={c.cpk_target} enough={c.enough} /> },
          {
            title: "異常",
            width: 80,
            render: (_, c) => (c.open_alarms ? <Tag color="red">{c.open_alarms} 筆</Tag> : ""),
          },
          { title: "負責人", width: 90, render: (_, c) => c.owner?.name },
          { title: "狀態", width: 80, render: (_, c) => (c.status === "active" ? (c.frozen ? <Tag color="blue">界限凍結</Tag> : "") : <Tag>{c.status_label}</Tag>) },
        ]}
      />
      <ManualModal open={adding} onClose={() => setAdding(false)} />
    </>
  );
}

function Suggestions() {
  const me = useCurrentUser();
  const router = useRouter();
  const params = useSearchParams();
  const { message } = App.useApp();
  const [rows, setRows] = useState<SpcSuggestion[] | null>(null);
  const [busy, setBusy] = useState("");
  useEffect(() => {
    api<SpcSuggestion[]>("/api/spc/suggestions").then(setRows).catch(() => setRows([]));
  }, []);
  async function create(source: string, documentId: number, matchKey: string) {
    setBusy(`${source}|${documentId}|${matchKey}`);
    try {
      const r = await api<{ id: number }>("/api/spc", { method: "POST", json: { source, document_id: documentId, match_key: matchKey } });
      message.success("已建立管制項目");
      router.push(`/spc/${r.id}`);
    } catch (e) {
      message.error((e as Error).message);
      setBusy("");
    }
  }
  const pre = params.get("source") && params.get("document_id") && params.get("match_key");
  return (
    <>
      {pre && canEdit(me) && (
        <Alert
          style={{ marginBottom: 12 }}
          type="info"
          showIcon
          message="建立這個量測項的管制項目"
          description={`來源：${SOURCES.find((s) => s.value === params.get("source"))?.label ?? ""}；量測項：${(params.get("match_key") ?? "").replace(/^[bn]:/, "")}`}
          action={
            <Button type="primary" loading={!!busy} data-testid="spc-create-prefill"
              onClick={() => create(params.get("source")!, Number(params.get("document_id")), params.get("match_key")!)}>
              建立
            </Button>
          }
        />
      )}
      <Typography.Paragraph type="secondary">已完成的檢驗單項目與組裝／出廠檢驗／精度校正量測項中，資料達 5 組以上、尚未建立管制項目的。建立後會自動彙整歷次量測值。</Typography.Paragraph>
      <Table<SpcSuggestion>
        rowKey={(s) => `${s.source}|${s.document.id}|${s.match_key}`}
        size="small"
        loading={!rows}
        dataSource={rows ?? []}
        pagination={{ pageSize: 30, hideOnSinglePage: true }}
        locale={{ emptyText: "目前沒有建議項目" }}
        data-testid="spc-suggestions"
        columns={[
          { title: "來源", dataIndex: "source_label", width: 130 },
          { title: "文件", width: 200, render: (_, s) => <Link href={`/documents/${s.document.id}`}>{s.document.full_number}</Link> },
          { title: "量測項", render: (_, s) => <>{s.document.title}／{s.label}</> },
          { title: "規格", dataIndex: "spec_text", width: 200 },
          { title: "資料組數", dataIndex: "count", width: 90, align: "right" },
          {
            title: "",
            width: 100,
            render: (_, s) =>
              canEdit(me) && (
                <Button size="small" type="primary" loading={busy === `${s.source}|${s.document.id}|${s.match_key}`}
                  onClick={() => create(s.source, s.document.id, s.match_key)} data-testid="spc-suggest-create">
                  建立
                </Button>
              ),
          },
        ]}
      />
    </>
  );
}

function Alarms() {
  const me = useCurrentUser();
  const [status, setStatus] = useState("pending");
  const [rows, setRows] = useState<SpcAlarm[] | null>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    setRows(null);
    api<SpcAlarm[]>(`/api/spc/alarms?status=${status}`).then(setRows).catch(() => setRows([]));
  }, [status, tick]);
  return (
    <>
      <Select value={status} onChange={setStatus} style={{ width: 160, marginBottom: 12 }}
        options={[{ value: "pending", label: "未結案" }, { value: "open", label: "未處理" }, { value: "acknowledged", label: "已確認" }, { value: "closed", label: "已結案" }, { value: "", label: "全部" }]} />
      <SpcAlarms rows={rows ?? []} loading={!rows} showCharacteristic canHandle={() => canEdit(me)} onChanged={() => setTick((t) => t + 1)} />
    </>
  );
}

function Vendors() {
  const [rows, setRows] = useState<SpcVendor[] | null>(null);
  useEffect(() => {
    api<SpcVendor[]>("/api/spc/vendors").then(setRows).catch(() => setRows([]));
  }, []);
  return (
    <>
      <Typography.Paragraph type="secondary">檢驗項目管制項目依檢驗單的廠商分開計算 Cpk；資料點數不足的不列入判定。廠商品質分頁也會顯示 Cpk 不足的項目數。</Typography.Paragraph>
      <Table<SpcVendor>
        rowKey="supplier"
        size="small"
        loading={!rows}
        dataSource={rows ?? []}
        pagination={false}
        locale={{ emptyText: "還沒有檢驗項目的管制項目" }}
        data-testid="spc-vendors"
        expandable={{
          expandedRowRender: (v) => (
            <Table
              rowKey={(i) => i.characteristic.id}
              size="small"
              pagination={false}
              dataSource={v.items}
              columns={[
                { title: "管制項目", render: (_, i) => <Link href={`/spc/${i.characteristic.id}?supplier=${encodeURIComponent(v.supplier)}`}>{i.characteristic.number} {i.characteristic.name}</Link> },
                { title: "值的個數", dataIndex: "count", width: 90, align: "right" },
                { title: "Cpk", width: 140, render: (_, i) => <CpkTag cpk={i.cpk} target={i.target} enough={i.enough} /> },
                { title: "Ppk", width: 80, render: (_, i) => (i.ppk === null ? "—" : i.ppk.toFixed(2)) },
                { title: "超規格", dataIndex: "out_of_spec", width: 80, align: "right" },
              ]}
            />
          ),
        }}
        columns={[
          { title: "廠商", render: (_, v) => (v.vendor ? <Link href="/vendors">{v.supplier}</Link> : v.supplier) },
          { title: "管制項目", width: 100, align: "right", render: (_, v) => v.items.length },
          { title: "可判定", dataIndex: "cpk_items", width: 80, align: "right" },
          { title: "Cpk 不足", width: 100, render: (_, v) => (v.cpk_low ? <Tag color="red">{v.cpk_low} 項</Tag> : v.cpk_items ? <Tag color="green">無</Tag> : "") },
          { title: "最差 Cpk", width: 100, align: "right", render: (_, v) => (v.worst_cpk === null ? "—" : v.worst_cpk.toFixed(2)) },
        ]}
      />
    </>
  );
}

function SpcInner() {
  const router = useRouter();
  const params = useSearchParams();
  const tab = ["suggest", "alarms", "vendors"].includes(params.get("tab") ?? "") ? (params.get("tab") as string) : "list";
  const go = useCallback((k: string) => router.replace(k === "list" ? "/spc" : `/spc?tab=${k}`), [router]);
  return (
    <Card title="量測統計 SPC" data-testid="spc-page" extra={<Typography.Text type="secondary">管制圖（X̄-R／I-MR）、製程能力 Cp／Cpk、判異與異常處理</Typography.Text>}>
      <Tabs
        activeKey={tab}
        onChange={go}
        items={[
          { key: "list", label: "管制項目", children: <List /> },
          { key: "suggest", label: "建議項目", children: <Suggestions /> },
          { key: "alarms", label: "異常", children: <Alarms /> },
          { key: "vendors", label: "廠商能力", children: <Vendors /> },
        ]}
      />
    </Card>
  );
}

export default function SpcPage() {
  return (
    <Suspense>
      <SpcInner />
    </Suspense>
  );
}
