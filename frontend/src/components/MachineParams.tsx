"use client";

import { DiffOutlined, DownloadOutlined, FileExcelOutlined, PlusOutlined, RollbackOutlined, UploadOutlined } from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  Checkbox,
  Descriptions,
  Empty,
  Input,
  InputNumber,
  Modal,
  Select,
  Space,
  Table,
  Tabs,
  Tag,
  Typography,
  Upload,
  type UploadFile,
} from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import LinePlot, { fmt } from "@/components/LinePlot";
import {
  api,
  apiForm,
  CNC_CONTROLLERS,
  type CncController,
  type CncParam,
  type CompTable,
  type MachineParamsSummary,
  type ParamCheckRow,
  type ParamDiff,
  type ParamParsePreview,
  type ParamSet,
  type ParamSetBrief,
  type ParamSetDiff,
} from "@/lib/api";
import { gated } from "@/lib/session";

const STATUS_COLOR: Record<string, string> = { ok: "green", out_of_range: "red", differ: "orange", missing: "default" };
const CHANGE: Record<string, { color: string; label: string }> = {
  added: { color: "green", label: "新增" },
  removed: { color: "red", label: "移除" },
  changed: { color: "orange", label: "變更" },
};
const SERIES = ["#2f6fdb", "#e8590c"];
const NO_TEMPLATES: MachineParamsSummary["templates"] = [];

export function DeviationTag({ s }: { s: Pick<ParamSetBrief, "deviation_count" | "critical_count" | "template_rev"> }) {
  if (s.template_rev === null) return <Tag>沒有範本</Tag>;
  if (!s.deviation_count) return <Tag color="green">符合範本</Tag>;
  return (
    <Tag color={s.critical_count ? "red" : "orange"} data-testid="param-deviation-tag">
      偏離 {s.deviation_count} 項{s.critical_count ? `（重要 ${s.critical_count}）` : ""}
    </Tag>
  );
}

/** 補償曲線：每軸每種一張；給 other 時兩版疊圖。 */
export function CompCharts({
  comp,
  other,
  names = ["目前", "比對"],
  width = 380,
}: {
  comp: CompTable[];
  other?: CompTable[];
  names?: [string, string] | string[];
  width?: number;
}) {
  const pitch = comp.filter((c) => c.kind === "pitch");
  const backlash = [...comp, ...(other ?? [])].filter((c) => c.kind === "backlash");
  if (!pitch.length && !backlash.length && !(other ?? []).some((c) => c.kind === "pitch")) return <Empty description="沒有補償資料" />;
  const keys = Array.from(new Set([...pitch, ...(other ?? []).filter((c) => c.kind === "pitch")].map((c) => c.axis)));
  const bl = (list: CompTable[] | undefined, axis: string) => list?.find((c) => c.kind === "backlash" && c.axis === axis)?.points[0]?.value;
  return (
    <Space direction="vertical" style={{ width: "100%" }}>
      <Space wrap align="start">
        {keys.map((axis) => {
          const a = pitch.find((c) => c.axis === axis);
          const b = other?.find((c) => c.kind === "pitch" && c.axis === axis);
          const xs = Array.from(new Set([...(a?.points ?? []), ...(b?.points ?? [])].map((p) => p.pos))).sort((x, y) => x - y);
          const vals = (t?: CompTable) => xs.map((x) => t?.points.find((p) => p.pos === x)?.value ?? null);
          const lines = [
            ...(a ? [{ name: String(names[0]), color: SERIES[0], values: vals(a) }] : []),
            ...(b ? [{ name: String(names[1]), color: SERIES[1], values: vals(b) }] : []),
          ];
          return (
            <LinePlot
              key={axis}
              title={`${axis} 軸 螺距誤差補償`}
              unit={(a ?? b)?.unit ?? ""}
              x={xs}
              xUnit=""
              xLabel="位置"
              lines={lines}
              testid={`comp-chart-${axis}`}
              width={width}
            />
          );
        })}
      </Space>
      {backlash.length > 0 && (
        <Space wrap>
          <Typography.Text type="secondary">反向間隙：</Typography.Text>
          {Array.from(new Set(backlash.map((c) => c.axis))).map((axis) => {
            const x = bl(comp, axis);
            const y = bl(other, axis);
            return (
              <Tag key={axis}>
                {axis} 軸 {fmt(x ?? null, 4)}
                {other ? ` → ${fmt(y ?? null, 4)}` : ""}
              </Tag>
            );
          })}
        </Space>
      )}
    </Space>
  );
}

export function CheckTable({ rows, all = false }: { rows: ParamCheckRow[]; all?: boolean }) {
  const shown = all ? rows : rows.filter((r) => r.status !== "ok");
  return (
    <Table<ParamCheckRow>
      size="small"
      rowKey={(r) => `${r.no}|${r.axis}`}
      dataSource={shown}
      pagination={shown.length > 20 ? { pageSize: 20, size: "small" } : false}
      locale={{ emptyText: "全部符合範本" }}
      data-testid="param-check"
      columns={[
        { title: "參數號", dataIndex: "no", width: 110, render: (v, r) => (r.critical ? <b>{v} ★</b> : v) },
        { title: "軸", dataIndex: "axis", width: 60 },
        { title: "名稱", dataIndex: "name" },
        {
          title: "標準",
          render: (_, r) =>
            r.min !== null || r.max !== null ? `${r.min ?? "…"} ～ ${r.max ?? "…"} ${r.unit}` : `${r.standard || "—"} ${r.unit}`,
        },
        { title: "機台值", dataIndex: "value", render: (v) => v ?? "—" },
        { title: "判定", dataIndex: "status", width: 130, render: (v, r) => <Tag color={STATUS_COLOR[v]}>{r.status_label}</Tag> },
      ]}
    />
  );
}

export function DiffView({ diff, names }: { diff: ParamDiff; names: [string, string] }) {
  const s = diff.summary;
  const comp = (side: "old" | "new"): CompTable[] =>
    diff.comp.map((c) => ({
      axis: c.axis,
      kind: c.kind,
      unit: c.unit,
      points: c.points.filter((p) => p[side] !== null).map((p) => ({ pos: p.pos, value: p[side] as number })),
    }));
  return (
    <Space direction="vertical" style={{ width: "100%" }} data-testid="param-diff">
      <Space wrap>
        <Tag color="orange">參數變更 {s.changed}</Tag>
        <Tag color="green">新增 {s.added}</Tag>
        <Tag color="red">移除 {s.removed}</Tag>
        <Tag color="blue">補償有變動 {s.comp_changed} 份</Tag>
        {diff.comp
          .filter((c) => c.changed)
          .map((c) => (
            <Tag key={`${c.axis}${c.kind}`}>
              {c.axis} 軸{c.kind_label}：{c.changed} 點、最大變化 {fmt(c.max_delta, 4)} {c.unit}
            </Tag>
          ))}
      </Space>
      <Table
        size="small"
        rowKey={(r) => `${r.no}|${r.axis}`}
        dataSource={diff.params}
        pagination={diff.params.length > 20 ? { pageSize: 20, size: "small" } : false}
        locale={{ emptyText: "參數沒有差異" }}
        columns={[
          { title: "參數號", dataIndex: "no", width: 120 },
          { title: "軸", dataIndex: "axis", width: 60 },
          { title: names[0], dataIndex: "old", render: (v) => v ?? "—" },
          { title: names[1], dataIndex: "new", render: (v) => v ?? "—" },
          { title: "差", dataIndex: "delta", render: (v) => (v === null || v === undefined ? "" : (v > 0 ? "+" : "") + fmt(v, 6)) },
          { title: "", dataIndex: "change", width: 70, render: (v) => <Tag color={CHANGE[v].color}>{CHANGE[v].label}</Tag> },
        ]}
      />
      {diff.comp.some((c) => c.kind === "pitch") && <CompCharts comp={comp("new")} other={comp("old")} names={[names[1], names[0]]} />}
    </Space>
  );
}

// ---------------------------------------------------------------- 存新版

export function ParamSaveModal({
  machineId,
  open,
  onClose,
  onSaved,
  orderId,
  phase,
  templates = NO_TEMPLATES,
  title = "存新版參數",
}: {
  machineId: number;
  open: boolean;
  onClose: () => void;
  onSaved: (s: ParamSet) => void;
  orderId?: number;
  phase?: "before" | "after";
  templates?: MachineParamsSummary["templates"];
  title?: string;
}) {
  const { message } = App.useApp();
  const base = `/api/machines/${machineId}/params`;
  const [tab, setTab] = useState<"upload" | "manual" | "template">("upload");
  const [reason, setReason] = useState("");
  const [controller, setController] = useState<CncController | undefined>(undefined);
  const [file, setFile] = useState<UploadFile | null>(null);
  const [preview, setPreview] = useState<ParamParsePreview | null>(null);
  const [cur, setCur] = useState<ParamSet | null>(null);
  const [params, setParams] = useState<CncParam[]>([]);
  const [comp, setComp] = useState<CompTable[]>([]);
  const [q, setQ] = useState("");
  const [compKey, setCompKey] = useState<string | undefined>(undefined);
  const [add, setAdd] = useState<CncParam>({ no: "", axis: "", value: "" });
  const [tpl, setTpl] = useState<number | undefined>(undefined);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    setReason("");
    setFile(null);
    setPreview(null);
    setQ("");
    api<MachineParamsSummary>(base).then((s) => {
      if (s.current) {
        api<ParamSet>(`${base}/${s.current.version}`).then((x) => {
          setCur(x);
          setController(x.controller);
          setParams(x.params.map(({ no, axis, value }) => ({ no, axis, value })));
          setComp(x.comp.map(({ axis, kind, unit, ref_pos, interval, points }) => ({ axis, kind, unit, ref_pos, interval, points })));
          setCompKey(x.comp[0] ? `${x.comp[0].axis}|${x.comp[0].kind}` : undefined);
        });
        setTab(orderId ? "manual" : "upload");
      } else {
        setCur(null);
        setParams([]);
        setComp([]);
        setTab("upload");
      }
      setTpl(templates[0]?.id);
    });
  }, [open, base, orderId, templates]);

  async function doPreview() {
    if (!file?.originFileObj || !controller) return message.warning("請先選控制器與檔案");
    const f = new FormData();
    f.append("file", file.originFileObj);
    f.append("controller", controller);
    setBusy(true);
    try {
      setPreview(await apiForm<ParamParsePreview>(`${base}/parse`, f));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function save() {
    if (!reason.trim()) return message.warning("請填寫修改原因");
    const meta = { service_order_id: orderId ?? null, phase: phase ?? "" };
    setBusy(true);
    try {
      let s: ParamSet;
      if (tab === "upload") {
        if (!file?.originFileObj || !controller) return message.warning("請先選控制器與檔案");
        const f = new FormData();
        f.append("file", file.originFileObj);
        f.append("controller", controller);
        f.append("reason", reason);
        f.append("meta", JSON.stringify(meta));
        s = await apiForm<ParamSet>(`${base}/upload`, f);
      } else if (tab === "template") {
        if (!tpl) return message.warning("請選範本");
        s = await api<ParamSet>(base, { method: "POST", json: { reason, source: "template", template_id: tpl, ...meta } });
      } else {
        if (!controller) return message.warning("請選控制器");
        s = await api<ParamSet>(base, { method: "POST", json: { reason, source: "manual", controller, params, comp, ...meta } });
      }
      message.success(`已存第 ${s.version} 版`);
      onSaved(s);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const changed = useMemo(() => {
    if (!cur) return new Set<string>();
    const m = new Map(cur.params.map((p) => [`${p.no}|${p.axis}`, p.value]));
    return new Set(params.filter((p) => m.get(`${p.no}|${p.axis}`) !== p.value).map((p) => `${p.no}|${p.axis}`));
  }, [cur, params]);
  const shown = params.filter((p) => !q || p.no.includes(q) || p.axis === q || changed.has(`${p.no}|${p.axis}`));
  const ct = comp.find((c) => `${c.axis}|${c.kind}` === compKey);
  const setPoint = (i: number, v: number | null) =>
    setComp((cs) => cs.map((c) => (c === ct ? { ...c, points: c.points.map((p, j) => (j === i ? { ...p, value: v ?? 0 } : p)) } : c)));

  return (
    <Modal
      open={open}
      title={title}
      width={900}
      onCancel={onClose}
      onOk={save}
      okText="存新版"
      confirmLoading={busy}
      okButtonProps={{ "data-testid": "param-save-ok" } as never}
      destroyOnClose
    >
      {phase && (
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message={`這一版會標記為精度校正工單的「${phase === "after" ? "校正後" : "校正前"}」版本。沒有修改也請存一版確認。`}
        />
      )}
      <Tabs
        activeKey={tab}
        onChange={(k) => setTab(k as never)}
        items={[
          {
            key: "upload",
            label: "上傳備份檔",
            children: (
              <Space direction="vertical" style={{ width: "100%" }}>
                <Space wrap>
                  <Select
                    placeholder="控制器"
                    value={controller}
                    onChange={(v) => {
                      setController(v);
                      setPreview(null);
                    }}
                    options={CNC_CONTROLLERS}
                    style={{ width: 180 }}
                    data-testid="param-controller"
                  />
                  <Upload
                    maxCount={1}
                    beforeUpload={() => false}
                    fileList={file ? [file] : []}
                    onChange={(i) => {
                      setFile(i.fileList[0] ?? null);
                      setPreview(null);
                    }}
                  >
                    <Button icon={<UploadOutlined />} data-testid="param-file">
                      選擇備份檔（文字檔或 Excel）
                    </Button>
                  </Upload>
                  <Button onClick={doPreview} loading={busy} disabled={!file || !controller} data-testid="param-preview">
                    預覽解析結果
                  </Button>
                </Space>
                <Typography.Text type="secondary">
                  FANUC：CNC-PARA.TXT（含 PITCH 螺距補償）；Siemens：機床資料 .ARC／.INI；Heidenhain：MP 參數檔或 .COM 補償表；三菱：參數備份文字檔。
                  也可以用 Excel（「參數號、軸、值」或「軸、種類、位置、補償量」欄）。
                </Typography.Text>
                {preview && (
                  <div data-testid="param-preview-result">
                    <Space wrap style={{ marginBottom: 8 }}>
                      <Tag color="blue">參數 {preview.params.length} 項</Tag>
                      <Tag color="blue">補償 {preview.comp.length} 份</Tag>
                      {preview.template ? (
                        <Tag>
                          依範本 {preview.template.name} 第 {preview.template.rev} 版檢查：偏離 {preview.check.filter((r) => r.status !== "ok").length} 項
                        </Tag>
                      ) : (
                        <Tag>這個機種沒有此控制器的範本</Tag>
                      )}
                    </Space>
                    {preview.warnings.length > 0 && (
                      <Alert
                        type="warning"
                        showIcon
                        style={{ marginBottom: 8 }}
                        message={`有 ${preview.warnings.length} 行無法解析（不影響存檔）`}
                        description={preview.warnings.slice(0, 8).join("；")}
                      />
                    )}
                    {preview.check.length > 0 && <CheckTable rows={preview.check} />}
                    <CompCharts comp={preview.comp} width={360} />
                  </div>
                )}
              </Space>
            ),
          },
          {
            key: "manual",
            label: "手動編輯",
            children: (
              <Space direction="vertical" style={{ width: "100%" }}>
                <Space wrap>
                  <Select
                    placeholder="控制器"
                    value={controller}
                    onChange={setController}
                    options={CNC_CONTROLLERS}
                    style={{ width: 180 }}
                  />
                  <Input.Search allowClear placeholder="找參數號" onChange={(e) => setQ(e.target.value)} style={{ width: 180 }} />
                  <Typography.Text type="secondary">
                    從目前版本開始修改；已改 {changed.size} 項
                  </Typography.Text>
                </Space>
                <Table<CncParam>
                  size="small"
                  rowKey={(r) => `${r.no}|${r.axis}`}
                  dataSource={shown}
                  pagination={{ pageSize: 10, size: "small" }}
                  data-testid="param-edit"
                  columns={[
                    { title: "參數號", dataIndex: "no", width: 140 },
                    { title: "軸", dataIndex: "axis", width: 70 },
                    {
                      title: "值",
                      dataIndex: "value",
                      render: (v, r) => (
                        <Input
                          size="small"
                          value={v}
                          status={changed.has(`${r.no}|${r.axis}`) ? "warning" : undefined}
                          onChange={(e) =>
                            setParams((ps) => ps.map((p) => (p.no === r.no && p.axis === r.axis ? { ...p, value: e.target.value } : p)))
                          }
                          data-testid={`param-value-${r.no}-${r.axis}`}
                        />
                      ),
                    },
                  ]}
                />
                <Space>
                  <Input placeholder="參數號" value={add.no} onChange={(e) => setAdd({ ...add, no: e.target.value })} style={{ width: 120 }} />
                  <Input placeholder="軸" value={add.axis} onChange={(e) => setAdd({ ...add, axis: e.target.value })} style={{ width: 70 }} />
                  <Input placeholder="值" value={add.value} onChange={(e) => setAdd({ ...add, value: e.target.value })} style={{ width: 140 }} />
                  <Button
                    icon={<PlusOutlined />}
                    disabled={!add.no.trim()}
                    onClick={() => {
                      setParams((ps) => [...ps.filter((p) => !(p.no === add.no.trim() && p.axis === add.axis.trim())), {
                        no: add.no.trim(),
                        axis: add.axis.trim(),
                        value: add.value.trim(),
                      }]);
                      setAdd({ no: "", axis: "", value: "" });
                    }}
                  >
                    加入
                  </Button>
                </Space>
                {comp.length > 0 && (
                  <>
                    <Space>
                      <Typography.Text strong>補償表</Typography.Text>
                      <Select
                        value={compKey}
                        onChange={setCompKey}
                        style={{ width: 220 }}
                        options={comp.map((c) => ({ value: `${c.axis}|${c.kind}`, label: `${c.axis} 軸 ${c.kind === "pitch" ? "螺距誤差" : "反向間隙"}` }))}
                        data-testid="param-comp-select"
                      />
                    </Space>
                    {ct && (
                      <Table
                        size="small"
                        rowKey="pos"
                        dataSource={ct.points.map((p, i) => ({ ...p, i }))}
                        pagination={{ pageSize: 8, size: "small" }}
                        data-testid="param-comp-edit"
                        columns={[
                          { title: "位置", dataIndex: "pos", width: 140 },
                          {
                            title: `補償量（${ct.unit || "—"}）`,
                            dataIndex: "value",
                            render: (v, r) => (
                              <InputNumber size="small" value={v} onChange={(x) => setPoint(r.i, x)} data-testid={`comp-point-${r.i}`} />
                            ),
                          },
                        ]}
                      />
                    )}
                  </>
                )}
              </Space>
            ),
          },
          {
            key: "template",
            label: "從範本建立",
            disabled: !templates.length,
            children: (
              <Space direction="vertical">
                <Select
                  value={tpl}
                  onChange={setTpl}
                  style={{ width: 360 }}
                  options={templates.map((t) => ({ value: t.id, label: `${t.controller_label}　${t.name}（第 ${t.rev} 版）` }))}
                />
                <Typography.Text type="secondary">參數照範本標準值建立；補償表沿用目前版本（同一種控制器時）。</Typography.Text>
              </Space>
            ),
          },
        ]}
      />
      <Input.TextArea
        rows={2}
        placeholder="修改原因（必填），例如：出廠備份、雷射干涉儀重測後更新螺距補償"
        value={reason}
        onChange={(e) => setReason(e.target.value)}
        maxLength={1000}
        style={{ marginTop: 12 }}
        data-testid="param-reason"
      />
    </Modal>
  );
}

// ---------------------------------------------------------------- 機台頁卡片


function MachineParams({ machineId, tablet = false }: { machineId: number; tablet?: boolean }) {
  const { message, modal } = App.useApp();
  const base = `/api/machines/${machineId}/params`;
  const [sum, setSum] = useState<MachineParamsSummary | null>(null);
  const [ver, setVer] = useState<number | null>(null);
  const [set, setSet] = useState<ParamSet | null>(null);
  const [allCheck, setAllCheck] = useState(false);
  const [saving, setSaving] = useState(false);
  const [cmp, setCmp] = useState<[number, number] | null>(null);
  const [diff, setDiff] = useState<ParamSetDiff | null>(null);

  const load = useCallback(
    (pick?: number) =>
      api<MachineParamsSummary>(base)
        .then((s) => {
          setSum(s);
          const want = pick ?? Number(new URLSearchParams(window.location.search).get("params") || 0);
          setVer(s.versions.some((v) => v.version === want) ? want : (s.current?.version ?? null));
        })
        .catch((e) => message.error(e.message)),
    [base, message],
  );
  useEffect(() => {
    load();
  }, [load]);
  useEffect(() => {
    if (ver) api<ParamSet>(`${base}/${ver}`).then(setSet);
    else setSet(null);
  }, [ver, base]);
  useEffect(() => {
    if (cmp) api<ParamSetDiff>(`${base}/diff?a=${cmp[0]}&b=${cmp[1]}`).then(setDiff);
    else setDiff(null);
  }, [cmp, base]);

  if (!sum) return <Card loading title="控制器參數與補償" />;
  const canEdit = sum.can_edit && !tablet;

  function restore(v: ParamSetBrief) {
    let reason = `還原第 ${v.version} 版`;
    modal.confirm({
      title: `還原第 ${v.version} 版？`,
      content: (
        <Space direction="vertical" style={{ width: "100%" }}>
          <Typography.Text>會複製第 {v.version} 版成為新的一版，舊版都保留。</Typography.Text>
          <Input defaultValue={reason} onChange={(e) => (reason = e.target.value)} data-testid="param-restore-reason" />
        </Space>
      ),
      okText: "還原",
      onOk: async () => {
        const s = await api<ParamSet>(base, { method: "POST", json: { reason, source: "restore", restore_from: v.version } });
        message.success(`已還原為第 ${s.version} 版`);
        await load(s.version);
      },
    });
  }

  const big = tablet ? { height: 48, fontSize: 16 } : undefined;
  return (
    <Card
      title={`控制器參數與補償${sum.current ? `（目前第 ${sum.current.version} 版）` : ""}`}
      data-testid="machine-params"
      extra={
        canEdit && (
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setSaving(true)} data-testid="param-new">
            存新版
          </Button>
        )
      }
    >
      {!sum.current ? (
        <Empty
          description={
            <>
              還沒有參數紀錄。{canEdit ? "出廠前請上傳控制器參數備份檔。" : ""}
              {!sum.templates.length && (
                <div>
                  這個機種還沒有<Link href="/param-templates">參數範本</Link>。
                </div>
              )}
            </>
          }
        />
      ) : (
        <Space direction="vertical" style={{ width: "100%" }} size="middle">
          {set && (
            <>
              <Descriptions size="small" column={tablet ? 1 : 3} bordered>
                <Descriptions.Item label="版本">
                  <Select
                    size="small"
                    value={ver}
                    onChange={setVer}
                    style={{ width: 120 }}
                    options={sum.versions.map((v) => ({ value: v.version, label: `第 ${v.version} 版${v.version === sum.current?.version ? "（目前）" : ""}` }))}
                    data-testid="param-version-select"
                  />
                </Descriptions.Item>
                <Descriptions.Item label="控制器">{set.controller_label}</Descriptions.Item>
                <Descriptions.Item label="範本檢查">
                  <DeviationTag s={set} />
                </Descriptions.Item>
                <Descriptions.Item label="來源">
                  {set.source_label}
                  {set.restored_from ? `（第 ${set.restored_from} 版）` : ""}
                  {set.service_order ? (
                    <>
                      ・
                      {tablet ? set.service_order.number : <Link href={`/service/${set.service_order.id}`}>{set.service_order.number}</Link>}
                      {set.phase_label}
                    </>
                  ) : null}
                </Descriptions.Item>
                <Descriptions.Item label="建立">
                  {set.created_by} {dayjs(set.created_at).format("YYYY-MM-DD HH:mm")}
                </Descriptions.Item>
                <Descriptions.Item label="內容">
                  參數 {set.param_count} 項・補償 {set.comp.length} 份
                </Descriptions.Item>
                <Descriptions.Item label="原因" span={3}>
                  {set.reason}
                </Descriptions.Item>
              </Descriptions>
              <Space wrap>
                <Button
                  icon={<DownloadOutlined />}
                  href={`${base}/${set.version}/file`}
                  disabled={!set.has_file}
                  style={big}
                  data-testid="param-download"
                >
                  下載備份檔{set.file_name ? `（${set.file_name}）` : ""}
                </Button>
                <Button icon={<FileExcelOutlined />} href={`${base}/${set.version}/export.xlsx`} style={big} data-testid="param-excel">
                  下載 Excel
                </Button>
                {canEdit && set.version !== sum.current?.version && (
                  <Button icon={<RollbackOutlined />} onClick={() => restore(set)} data-testid="param-restore">
                    還原這一版
                  </Button>
                )}
                {!tablet && sum.versions.length > 1 && (
                  <Button
                    icon={<DiffOutlined />}
                    onClick={() => {
                      const prev = sum.versions.find((v) => v.version < set.version) ?? sum.versions.find((v) => v.version !== set.version);
                      if (prev) setCmp([Math.min(prev.version, set.version), Math.max(prev.version, set.version)]);
                    }}
                    data-testid="param-compare"
                  >
                    與其他版比對
                  </Button>
                )}
              </Space>
              {set.check.length > 0 && (
                <div>
                  <Space style={{ marginBottom: 8 }}>
                    <Typography.Text strong>範本檢查（{set.template?.name} 第 {set.template?.rev} 版）</Typography.Text>
                    <Checkbox checked={allCheck} onChange={(e) => setAllCheck(e.target.checked)}>
                      顯示全部
                    </Checkbox>
                  </Space>
                  <CheckTable rows={set.check} all={allCheck} />
                </div>
              )}
              <CompCharts comp={set.comp} width={tablet ? 520 : 380} />
              {set.warnings.length > 0 && (
                <Typography.Text type="secondary">
                  備份檔有 {set.warnings.length} 行無法解析：{set.warnings.slice(0, 3).join("；")}
                </Typography.Text>
              )}
            </>
          )}
          <Table<ParamSetBrief>
            size="small"
            rowKey="version"
            dataSource={sum.versions}
            pagination={sum.versions.length > 10 ? { pageSize: 10, size: "small" } : false}
            data-testid="param-versions"
            onRow={(r) => ({ onClick: () => setVer(r.version), style: { cursor: "pointer" } })}
            rowClassName={(r) => (r.version === ver ? "ant-table-row-selected" : "")}
            columns={[
              { title: "版", dataIndex: "version", width: 50 },
              { title: "日期", dataIndex: "created_at", width: 140, render: (v) => dayjs(v).format("YYYY-MM-DD HH:mm") },
              {
                title: "來源",
                dataIndex: "source_label",
                width: 140,
                render: (v, r) => (
                  <>
                    {v}
                    {r.phase_label ? <Tag style={{ marginLeft: 4 }}>{r.phase_label}</Tag> : null}
                  </>
                ),
              },
              { title: "原因", dataIndex: "reason", ellipsis: true },
              { title: "建立者", dataIndex: "created_by", width: 90 },
              { title: "範本", width: 150, render: (_, r) => <DeviationTag s={r} /> },
            ]}
          />
        </Space>
      )}
      <Modal
        open={!!cmp}
        onCancel={() => setCmp(null)}
        footer={null}
        width={960}
        title={
          cmp && (
            <Space>
              版本比對
              <Select
                size="small"
                value={cmp[0]}
                onChange={(v) => setCmp([v, cmp[1]])}
                options={sum.versions.map((v) => ({ value: v.version, label: `第 ${v.version} 版` }))}
                style={{ width: 100 }}
              />
              →
              <Select
                size="small"
                value={cmp[1]}
                onChange={(v) => setCmp([cmp[0], v])}
                options={sum.versions.map((v) => ({ value: v.version, label: `第 ${v.version} 版` }))}
                style={{ width: 100 }}
              />
            </Space>
          )
        }
      >
        {diff && <DiffView diff={diff} names={[`第 ${diff.a.version} 版`, `第 ${diff.b.version} 版`]} />}
      </Modal>
      {canEdit && (
        <ParamSaveModal
          machineId={machineId}
          open={saving}
          onClose={() => setSaving(false)}
          templates={sum.templates}
          onSaved={(s) => {
            setSaving(false);
            load(s.version);
          }}
        />
      )}
    </Card>
  );
}

export default gated("production", MachineParams);
