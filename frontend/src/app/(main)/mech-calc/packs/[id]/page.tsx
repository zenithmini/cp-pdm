"use client";

import {
  ArrowDownOutlined,
  ArrowUpOutlined,
  DeleteOutlined,
  DownloadOutlined,
  EditOutlined,
  FileAddOutlined,
  PlusOutlined,
  SendOutlined,
} from "@ant-design/icons";
import { Alert, App, Button, Card, Descriptions, Dropdown, Empty, Form, Input, InputNumber, Modal, Popconfirm, Radio, Select, Space, Table, Tabs, Tag, Typography } from "antd";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import DocPicker from "@/components/DocPicker";
import { PackStatusTags } from "@/components/CalcPackList";
import { fmtNum, OkTag } from "@/components/MechCalcResult";
import { api, authUrl, CALC_PACK_AXES, type CalcPack, type CalcPackAxis, type CalcPackSpec, type MechRunRow, type Requirement } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

const KIND_LABEL = { added: "新增", changed: "變更", removed: "移除", requirement: "需求改版", updated: "紀錄更新" } as const;

function fmtVal(v: number | null | undefined, digits = 3) {
  if (v === null || v === undefined) return "—";
  return fmtNum(Number(v.toFixed(Math.min(6, digits))));
}

/** 從計算紀錄搜尋並加入軸。 */
function AddRun({ axis, onDone }: { axis: CalcPackAxis; onDone: (p: CalcPack & { specs_added?: string[] }) => void }) {
  const { message } = App.useApp();
  const [opts, setOpts] = useState<MechRunRow[]>([]);
  const [loading, setLoading] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout>>();
  const search = (q: string) => {
    clearTimeout(timer.current);
    timer.current = setTimeout(async () => {
      setLoading(true);
      try {
        const sp = new URLSearchParams();
        if (q.trim()) sp.set("q", q.trim());
        setOpts((await api<{ items: MechRunRow[] }>(`/api/mech-calc/runs?${sp}`)).items.slice(0, 40));
      } finally {
        setLoading(false);
      }
    }, 250);
  };
  useEffect(() => search(""), []); // eslint-disable-line react-hooks/exhaustive-deps
  const have = new Set(axis.runs.map((r) => r.id));
  return (
    <Select
      showSearch
      value={null}
      placeholder="加入計算紀錄（搜尋編號或標題）"
      style={{ width: 320 }}
      filterOption={false}
      onSearch={search}
      loading={loading}
      data-testid={`pack-add-run-${axis.id}`}
      options={opts.filter((r) => !have.has(r.id)).map((r) => ({ value: r.id, label: `${r.number} ${r.title}（${r.tool_label}）` }))}
      onChange={async (rid: number) => {
        try {
          const p = await api<CalcPack & { specs_added: string[] }>(`/api/calc-packs/axes/${axis.id}/runs`, { method: "POST", json: { run_id: rid } });
          message.success(p.specs_added.length ? `已加入，規格表新增：${p.specs_added.join("、")}` : "已加入");
          onDone(p);
        } catch (e) {
          message.error((e as Error).message);
        }
      }}
    />
  );
}

function AxisCard({ axis, editable, onChange }: { axis: CalcPackAxis; editable: boolean; onChange: (p: CalcPack) => void }) {
  const { message } = App.useApp();
  const act = async (fn: () => Promise<CalcPack>) => {
    try {
      onChange(await fn());
    } catch (e) {
      message.error((e as Error).message);
    }
  };
  return (
    <Card
      size="small"
      style={{ marginBottom: 12 }}
      data-testid={`pack-axis-${axis.name}`}
      title={
        <Space>
          {axis.name}
          <Typography.Text type="secondary" style={{ fontWeight: 400, fontSize: 12 }}>
            {axis.axis_label}
          </Typography.Text>
        </Space>
      }
      extra={
        editable && (
          <Space>
            <AddRun axis={axis} onDone={onChange} />
            <Link href="/mech-calc">新增計算</Link>
            <Popconfirm title={`刪除「${axis.name}」？這個軸的規格項目也會刪除`} onConfirm={() => act(() => api(`/api/calc-packs/axes/${axis.id}`, { method: "DELETE" }))}>
              <Button size="small" type="text" danger icon={<DeleteOutlined />} />
            </Popconfirm>
          </Space>
        )
      }
    >
      <Table
        rowKey="id"
        size="small"
        pagination={false}
        dataSource={axis.runs}
        locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="還沒有計算紀錄" /> }}
        columns={[
          { title: "編號", dataIndex: "number", width: 130, render: (v, r) => <Link href={`/mech-calc/runs/${r.id}`}>{v}</Link> },
          { title: "工具", dataIndex: "tool_label", width: 180 },
          { title: "標題", dataIndex: "title" },
          {
            title: "結果",
            width: 260,
            render: (_, r) => (
              <Space size={4} wrap>
                <OkTag ok={r.ok} />
                {!r.ok && <Typography.Text type="secondary" style={{ fontSize: 12 }}>{r.ng.join("、")}</Typography.Text>}
                {r.stale && <Tag color="orange">需重新計算</Tag>}
              </Space>
            ),
          },
          { title: "更新", dataIndex: "updated_at", width: 100, render: (v: string | null) => (v ? v.slice(0, 10) : "") },
          ...(editable
            ? [
                {
                  title: "",
                  width: 50,
                  render: (_: unknown, r: { id: number }) => (
                    <Popconfirm title="從這個軸移除？" onConfirm={() => act(() => api(`/api/calc-packs/axes/${axis.id}/runs/${r.id}`, { method: "DELETE" }))}>
                      <Button size="small" type="text" icon={<DeleteOutlined />} />
                    </Popconfirm>
                  ),
                },
              ]
            : []),
        ]}
      />
    </Card>
  );
}

function SpecModal({ pack, spec, open, onClose, onDone }: { pack: CalcPack; spec: CalcPackSpec | null; open: boolean; onClose: () => void; onDone: (p: CalcPack) => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [reqs, setReqs] = useState<Requirement[]>([]);
  const [saving, setSaving] = useState(false);
  const mode = Form.useWatch("mode", form);
  useEffect(() => {
    if (!open) return;
    const sp = new URLSearchParams();
    if (pack.project) sp.set("project_id", String(pack.project.id));
    api<{ items: Requirement[] }>(`/api/requirements?${sp}`)
      .then((r) => setReqs(r.items))
      .catch(() => setReqs([]));
  }, [open, pack.project]);
  const initial = spec
    ? { ...spec, requirement_id: spec.requirement?.id ?? null }
    : { label: "", label_en: "", unit: "", value_key: "", run_id: null, public_value: null, mode: "public", digits: 1, better: "", axis_id: pack.axes[0]?.id ?? null, requirement_id: null };
  useEffect(() => {
    if (open) {
      form.resetFields();
      form.setFieldsValue(initial);
    }
  }, [open, spec]); // eslint-disable-line react-hooks/exhaustive-deps
  const runs = pack.axes.flatMap((a) => a.runs.map((r) => ({ ...r, axis: a.name })));
  const save = async () => {
    const v = await form.validateFields();
    setSaving(true);
    try {
      const json = { ...v, public_value: v.mode === "public" ? v.public_value : null, run_id: v.run_id ?? null, axis_id: v.axis_id ?? null, requirement_id: v.requirement_id ?? null };
      const p = spec
        ? await api<CalcPack>(`/api/calc-packs/specs/${spec.id}`, { method: "PUT", json })
        : await api<CalcPack>(`/api/calc-packs/${pack.id}/specs`, { method: "POST", json });
      message.success("已儲存規格項目");
      onDone(p);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  };
  return (
    <Modal
      title={spec ? `規格項目：${spec.label}` : "新增規格項目"}
      open={open}
      onOk={save}
      onCancel={onClose}
      okText="儲存"
      confirmLoading={saving}
      destroyOnHidden
      width={620}
      okButtonProps={{ "data-testid": "pack-spec-ok" } as never}
    >
      {spec && spec.calc_value !== null && (
        <Alert type="info" showIcon style={{ marginBottom: 12 }} message={`計算值 ${fmtVal(spec.calc_value, spec.digits + 2)} ${spec.unit}（${spec.run?.number}）`} />
      )}
      <Form
        form={form}
        layout="vertical"
        preserve={false}
        initialValues={initial}
      >
        <Space.Compact block>
          <Form.Item name="label" label="項目" rules={[{ required: true, whitespace: true, message: "請填名稱" }]} style={{ width: "40%" }}>
            <Input maxLength={100} />
          </Form.Item>
          <Form.Item name="label_en" label="英文" style={{ width: "40%" }}>
            <Input maxLength={100} />
          </Form.Item>
          <Form.Item name="unit" label="單位" style={{ width: "20%" }}>
            <Input maxLength={20} />
          </Form.Item>
        </Space.Compact>
        <Form.Item name="mode" label="數值">
          <Radio.Group
            options={[
              { value: "auto", label: "用計算值" },
              { value: "public", label: "對外公告值（手填）" },
            ]}
            data-testid="pack-spec-mode"
          />
        </Form.Item>
        {mode === "public" && (
          <Form.Item name="public_value" label="對外公告值" rules={[{ required: true, message: "請填數值" }]} extra="一般取比計算值保守的整數，例如計算 512 kg 對外寫 500 kg">
            <InputNumber style={{ width: 200 }} data-testid="pack-spec-public" />
          </Form.Item>
        )}
        <Space.Compact block>
          <Form.Item name="better" label="比較方向" style={{ width: "40%" }} extra="判斷對外值是否保守">
            <Select
              options={[
                { value: "high", label: "越大越好" },
                { value: "low", label: "越小越好" },
                { value: "", label: "不判斷" },
              ]}
            />
          </Form.Item>
          <Form.Item name="digits" label="小數位數" style={{ width: "20%" }}>
            <InputNumber min={0} max={6} />
          </Form.Item>
          <Form.Item name="axis_id" label="軸" style={{ width: "40%" }}>
            <Select allowClear options={pack.axes.map((a) => ({ value: a.id, label: a.name }))} />
          </Form.Item>
        </Space.Compact>
        <Space.Compact block>
          <Form.Item name="run_id" label="來源紀錄" style={{ width: "60%" }}>
            <Select allowClear options={runs.map((r) => ({ value: r.id, label: `${r.axis}｜${r.number} ${r.tool_label}` }))} />
          </Form.Item>
          <Form.Item name="value_key" label="輸出鍵" style={{ width: "40%" }} extra="紀錄的輸出或輸入代號">
            <Input maxLength={64} />
          </Form.Item>
        </Space.Compact>
        <Form.Item name="requirement_id" label="對照需求（P42）" extra={pack.project ? `專案 ${pack.project.code} 的需求` : "計算包沒有關聯專案，列出全部需求"}>
          <Select
            allowClear
            showSearch
            optionFilterProp="label"
            options={reqs.map((r) => ({ value: r.id, label: `${r.number} ${r.code} ${r.title}` }))}
            data-testid="pack-spec-req"
          />
        </Form.Item>
      </Form>
    </Modal>
  );
}

function SpecTable({ pack, editable, onChange }: { pack: CalcPack; editable: boolean; onChange: (p: CalcPack) => void }) {
  const { message } = App.useApp();
  const [edit, setEdit] = useState<CalcPackSpec | null | "new">(null);
  const move = async (i: number, d: number) => {
    const ids = pack.specs.map((s) => s.id);
    const j = i + d;
    if (j < 0 || j >= ids.length) return;
    [ids[i], ids[j]] = [ids[j], ids[i]];
    try {
      onChange(await api<CalcPack>(`/api/calc-packs/${pack.id}/spec-order`, { method: "PUT", json: { ids } }));
    } catch (e) {
      message.error((e as Error).message);
    }
  };
  return (
    <>
      <Space style={{ marginBottom: 12 }} wrap>
        {editable && (
          <Button icon={<PlusOutlined />} onClick={() => setEdit("new")} data-testid="pack-spec-add">
            新增項目
          </Button>
        )}
        <Typography.Text type="secondary">加入計算紀錄時依範本自動建立項目；可改成對外公告值、調整順序或對照設計需求。</Typography.Text>
      </Space>
      <Table<CalcPackSpec>
        rowKey="id"
        size="small"
        pagination={false}
        dataSource={pack.specs}
        data-testid="pack-spec-table"
        locale={{ emptyText: <Empty description="加入計算紀錄後會自動產生規格項目" /> }}
        columns={[
          { title: "軸", dataIndex: "axis", width: 70 },
          {
            title: "項目",
            width: 220,
            render: (_, s) => (
              <>
                {s.label}
                <div style={{ fontSize: 12, color: "rgba(0,0,0,0.45)" }}>{s.label_en}</div>
              </>
            ),
          },
          {
            title: "規格值",
            width: 110,
            align: "right",
            render: (_, s) => (
              <span data-testid={`pack-spec-value-${s.key || s.id}`}>
                <b>{fmtVal(s.value, s.digits)}</b> {s.mode === "public" && <Tag style={{ marginInlineEnd: 0 }}>公告</Tag>}
              </span>
            ),
          },
          { title: "計算值", width: 90, align: "right", render: (_, s) => <Typography.Text type="secondary">{fmtVal(s.calc_value, s.digits + 1)}</Typography.Text> },
          { title: "單位", dataIndex: "unit", width: 80 },
          {
            title: "來源",
            width: 180,
            render: (_, s) =>
              s.run ? (
                <Space size={4} wrap>
                  <Link href={`/mech-calc/runs/${s.run.id}`}>{s.run.number}</Link>
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>{s.run.tool_label}</Typography.Text>
                  {!s.run.ok && <Tag color="red">不合格</Tag>}
                  {s.run.stale && <Tag color="orange">需重新計算</Tag>}
                </Space>
              ) : (
                "—"
              ),
          },
          {
            title: "需求",
            width: 170,
            render: (_, s) =>
              s.requirement ? (
                <Space size={4} wrap>
                  <Link href={`/requirements/${s.requirement.id}`}>{s.requirement.number}</Link>
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>{s.requirement.target}</Typography.Text>
                  {s.requirement.ok === true && <Tag color="green">符合</Tag>}
                  {s.requirement.ok === false && <Tag color="red">不符合</Tag>}
                </Space>
              ) : (
                "—"
              ),
          },
          {
            title: "注意",
            width: 160,
            render: (_, s) => (
              <Space size={4} wrap>
                {s.warnings.map((w) => (
                  <Tag key={w} color="gold" data-testid="pack-spec-warn">
                    {w}
                  </Tag>
                ))}
              </Space>
            ),
          },
          ...(editable
            ? [
                {
                  title: "",
                  width: 130,
                  render: (_: unknown, s: CalcPackSpec, i: number) => (
                    <Space size={0}>
                      <Button size="small" type="text" icon={<ArrowUpOutlined />} disabled={i === 0} onClick={() => move(i, -1)} aria-label="上移" />
                      <Button size="small" type="text" icon={<ArrowDownOutlined />} disabled={i === pack.specs.length - 1} onClick={() => move(i, 1)} aria-label="下移" />
                      <Button size="small" type="text" icon={<EditOutlined />} onClick={() => setEdit(s)} data-testid={`pack-spec-edit-${s.key || s.id}`} aria-label="編輯" />
                      <Popconfirm
                        title="刪除這個規格項目？"
                        onConfirm={async () => {
                          try {
                            onChange(await api<CalcPack>(`/api/calc-packs/specs/${s.id}`, { method: "DELETE" }));
                          } catch (e) {
                            message.error((e as Error).message);
                          }
                        }}
                      >
                        <Button size="small" type="text" icon={<DeleteOutlined />} aria-label="刪除" />
                      </Popconfirm>
                    </Space>
                  ),
                },
              ]
            : []),
        ]}
      />
      <SpecModal
        pack={pack}
        spec={edit === "new" ? null : edit}
        open={edit !== null}
        onClose={() => setEdit(null)}
        onDone={(p) => {
          setEdit(null);
          onChange(p);
        }}
      />
    </>
  );
}

function Versions({ pack }: { pack: CalcPack }) {
  const d = pack.diff;
  return (
    <>
      {pack.releases.length > 0 &&
        (d.changed ? (
          <Alert
            type="warning"
            showIcon
            style={{ marginBottom: 12 }}
            data-testid="pack-diff"
            message={`和第 ${d.rev} 版相比有變更，請確認後再發行新版`}
            description={
              <ul style={{ margin: 0, paddingLeft: 18 }}>
                {d.specs.map((x, i) => (
                  <li key={`s${i}`}>
                    {KIND_LABEL[x.kind]}：{x.axis} {x.label}
                    {x.kind === "changed" || x.kind === "requirement" ? `　${x.old ?? "—"} → ${x.new ?? "—"}` : ""}
                  </li>
                ))}
                {d.runs.map((x, i) => (
                  <li key={`r${i}`}>
                    {KIND_LABEL[x.kind]}：{x.number}
                  </li>
                ))}
              </ul>
            }
          />
        ) : (
          <Alert type="success" showIcon style={{ marginBottom: 12 }} message={`規格表和第 ${d.rev} 版相同`} />
        ))}
      <Table
        rowKey="rev"
        size="small"
        pagination={false}
        dataSource={[...pack.releases].reverse()}
        data-testid="pack-releases"
        locale={{ emptyText: <Empty description="規格表還沒發行" /> }}
        columns={[
          { title: "版次", dataIndex: "rev", width: 80, render: (v) => `第 ${v} 版` },
          { title: "發行日", dataIndex: "released_at", width: 160, render: (v: string | null) => (v ? v.slice(0, 16).replace("T", " ") : "") },
          { title: "發行人", dataIndex: "released_by", width: 100 },
          { title: "項目數", dataIndex: "count", width: 80 },
          { title: "說明", dataIndex: "note" },
          {
            title: "匯出",
            width: 200,
            render: (_, r) => (
              <Space>
                <a href={authUrl(`/api/calc-packs/${pack.id}/spec.pdf?rev=${r.rev}`)}>PDF</a>
                <a href={authUrl(`/api/calc-packs/${pack.id}/spec.xlsx?rev=${r.rev}`)}>Excel</a>
                <a href={authUrl(`/api/calc-packs/${pack.id}/spec.xlsx?rev=${r.rev}&audience=internal`)}>內部版</a>
              </Space>
            ),
          },
        ]}
      />
    </>
  );
}

function ToCalcModal({ pack, open, onClose, onDone }: { pack: CalcPack; open: boolean; onClose: () => void; onDone: (p: CalcPack) => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [mode, setMode] = useState<"new" | "existing">(pack.calc_document ? "existing" : "new");
  const [saving, setSaving] = useState(false);
  const save = async () => {
    const v = await form.validateFields();
    setSaving(true);
    try {
      const json = mode === "existing" ? { calc_document_id: v.calc?.[0] } : { doc_number: v.doc_number?.trim() || null, title: v.title ?? "", force_new: true };
      const r = await api<{ calc_document: { full_number: string }; pack: CalcPack }>(`/api/calc-packs/${pack.id}/to-calc`, { method: "POST", json });
      message.success(`已寫入計算書 ${r.calc_document.full_number}`);
      onDone(r.pack);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  };
  return (
    <Modal
      title="整包寫入計算書"
      open={open}
      onOk={save}
      onCancel={onClose}
      okText="寫入"
      confirmLoading={saving}
      destroyOnHidden
      okButtonProps={{ "data-testid": "pack-tocalc-ok" } as never}
    >
      <Typography.Paragraph type="secondary">
        規格項目（前綴「規格：」）與各紀錄的判定項目寫入計算書的關鍵結果；計算書關聯到機種 {pack.model_document.full_number}。規格項目有對照需求時，需求會自動建立計算書驗證關聯。
      </Typography.Paragraph>
      <Radio.Group
        value={mode}
        onChange={(e) => setMode(e.target.value)}
        style={{ marginBottom: 12 }}
        options={[
          { value: "new", label: "建立新的計算書" },
          { value: "existing", label: "寫入既有計算書" },
        ]}
      />
      <Form
        form={form}
        layout="vertical"
        preserve={false}
        key={`${open}-${mode}`}
        initialValues={{ title: `${pack.model_document.title} ${pack.variant} 計算書`.replace("  ", " "), calc: pack.calc_document ? [pack.calc_document.id] : [] }}
      >
        {mode === "new" ? (
          <>
            <Form.Item name="title" label="計算書名稱" rules={[{ required: true, whitespace: true, message: "請填名稱" }]}>
              <Input maxLength={255} />
            </Form.Item>
            <Form.Item name="doc_number" label="圖號" extra="空白時依編碼規則自動給號；檔案為整包 Excel（總表＋每筆紀錄一頁）">
              <Input maxLength={40} data-testid="pack-tocalc-number" />
            </Form.Item>
          </>
        ) : (
          <Form.Item name="calc" label="計算書文件" rules={[{ required: true, type: "array", min: 1, message: "請選計算書" }]}>
            <DocPicker
              maxCount={1}
              initial={pack.calc_document ? [{ id: pack.calc_document.id, doc_number: pack.calc_document.full_number, title: pack.calc_document.title } as never] : []}
            />
          </Form.Item>
        )}
      </Form>
    </Modal>
  );
}

export default function PackPage() {
  const { message, modal } = App.useApp();
  const router = useRouter();
  const { id } = useParams<{ id: string }>();
  const user = useCurrentUser();
  const editable = canEdit(user);
  const [pack, setPack] = useState<CalcPack | null>(null);
  const [tab, setTab] = useState("runs");
  const [axisOpen, setAxisOpen] = useState(false);
  const [toCalc, setToCalc] = useState(false);
  const [relOpen, setRelOpen] = useState(false);
  const [relNote, setRelNote] = useState("");
  const [axisForm] = Form.useForm();
  const load = useCallback(() => {
    api<CalcPack>(`/api/calc-packs/${id}`)
      .then(setPack)
      .catch((e) => message.error(e.message));
  }, [id, message]);
  useEffect(load, [load]);
  if (!pack) return <Card loading />;

  const release = async () => {
    try {
      const p = await api<CalcPack>(`/api/calc-packs/${pack.id}/release`, { method: "POST", json: { note: relNote } });
      message.success(`已發行規格表第 ${p.status.rev} 版`);
      setPack(p);
      setRelOpen(false);
      setRelNote("");
    } catch (e) {
      message.error((e as Error).message);
    }
  };
  const s = pack.status;
  return (
    <Card
      title={
        <Space wrap>
          <span>
            {pack.number}　{pack.title}
            {pack.variant && `（${pack.variant}）`}
          </span>
        </Space>
      }
      extra={
        <Space wrap>
          <Dropdown
            menu={{
              items: [
                { key: "pdf", label: <a href={authUrl(`/api/calc-packs/${pack.id}/spec.pdf`)}>規格表 PDF</a> },
                { key: "xlsx", label: <a href={authUrl(`/api/calc-packs/${pack.id}/spec.xlsx`)}>規格表 Excel（客戶版）</a> },
                { key: "int", label: <a href={authUrl(`/api/calc-packs/${pack.id}/spec.xlsx?audience=internal`)}>規格表 Excel（內部版）</a> },
              ],
            }}
          >
            <Button icon={<DownloadOutlined />} data-testid="pack-export">
              匯出
            </Button>
          </Dropdown>
          {editable && (
            <>
              <Button icon={<FileAddOutlined />} onClick={() => setToCalc(true)} data-testid="pack-tocalc">
                寫入計算書
              </Button>
              <Button type="primary" icon={<SendOutlined />} onClick={() => setRelOpen(true)} disabled={s.released && !s.changed} data-testid="pack-release">
                發行規格表
              </Button>
              <Popconfirm
                title="刪除這個計算包？計算紀錄本身不會刪除"
                onConfirm={async () => {
                  try {
                    await api(`/api/calc-packs/${pack.id}`, { method: "DELETE" });
                    router.push("/mech-calc?tab=packs");
                  } catch (e) {
                    message.error((e as Error).message);
                  }
                }}
              >
                <Button danger icon={<DeleteOutlined />} />
              </Popconfirm>
            </>
          )}
        </Space>
      }
    >
      <Descriptions size="small" bordered column={{ xs: 1, md: 3 }} style={{ marginBottom: 12 }}>
        <Descriptions.Item label="機種">
          <Link href={`/documents/${pack.model_document.id}`}>
            {pack.model_document.full_number} {pack.model_document.title}
          </Link>
        </Descriptions.Item>
        <Descriptions.Item label="專案">{pack.project ? `${pack.project.code} ${pack.project.name}` : "—"}</Descriptions.Item>
        <Descriptions.Item label="計算書">
          {pack.calc_document ? <Link href={`/documents/${pack.calc_document.id}?tab=calc`}>{pack.calc_document.full_number}</Link> : "—"}
        </Descriptions.Item>
        <Descriptions.Item label="狀態" span={3}>
          <PackStatusTags s={s} />
        </Descriptions.Item>
      </Descriptions>
      <Tabs
        activeKey={tab}
        onChange={setTab}
        items={[
          {
            key: "runs",
            label: `計算紀錄（${s.runs}）`,
            children: (
              <>
                {pack.axes.map((a) => (
                  <AxisCard key={a.id} axis={a} editable={editable} onChange={setPack} />
                ))}
                {pack.axes.length === 0 && <Empty description="還沒有軸" style={{ marginBottom: 12 }} />}
                {editable && (
                  <Button icon={<PlusOutlined />} onClick={() => setAxisOpen(true)} data-testid="pack-axis-add">
                    新增軸
                  </Button>
                )}
              </>
            ),
          },
          { key: "spec", label: `規格表（${pack.specs.length}）`, children: <SpecTable pack={pack} editable={editable} onChange={setPack} /> },
          { key: "versions", label: `版次${s.released ? `（第 ${s.rev} 版）` : ""}`, children: <Versions pack={pack} /> },
        ]}
      />
      <Modal
        title="新增軸"
        open={axisOpen}
        onCancel={() => setAxisOpen(false)}
        destroyOnHidden
        onOk={async () => {
          const v = await axisForm.validateFields();
          try {
            setPack(await api<CalcPack>(`/api/calc-packs/${pack.id}/axes`, { method: "POST", json: v }));
            setAxisOpen(false);
          } catch (e) {
            message.error((e as Error).message);
          }
        }}
      >
        <Form form={axisForm} layout="vertical" preserve={false} initialValues={{ axis_type: "tilt" }}>
          <Form.Item name="axis_type" label="軸型式">
            <Select options={CALC_PACK_AXES} />
          </Form.Item>
          <Form.Item name="name" label="名稱" extra="例如 A 軸、B 軸；空白用軸型式">
            <Input maxLength={100} />
          </Form.Item>
        </Form>
      </Modal>
      <Modal
        title="發行規格表"
        open={relOpen}
        onCancel={() => setRelOpen(false)}
        onOk={() => {
          if (s.ng || s.stale || s.unmet)
            modal.confirm({
              title: "計算包有不合格、需重新計算或不符合需求的項目",
              content: "仍要發行嗎？",
              okText: "仍要發行",
              onOk: release,
            });
          else release();
        }}
        okText="發行"
        okButtonProps={{ "data-testid": "pack-release-ok" } as never}
      >
        <Typography.Paragraph type="secondary">發行後凍結目前的規格值與來源紀錄，之後計算有變動時會顯示和這一版的差異。</Typography.Paragraph>
        <Input.TextArea rows={2} placeholder="發行說明（例如報價用、型錄改版）" value={relNote} onChange={(e) => setRelNote(e.target.value)} data-testid="pack-release-note" />
      </Modal>
      <ToCalcModal
        pack={pack}
        open={toCalc}
        onClose={() => setToCalc(false)}
        onDone={(p) => {
          setToCalc(false);
          setPack(p);
        }}
      />
    </Card>
  );
}
