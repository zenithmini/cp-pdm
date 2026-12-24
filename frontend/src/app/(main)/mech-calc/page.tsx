"use client";

import { CalculatorOutlined, DownloadOutlined, ImportOutlined, SaveOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Checkbox, Col, Empty, Form, Input, InputNumber, Modal, Row, Select, Space, Table, Tabs, Tag, Typography } from "antd";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import DocPicker from "@/components/DocPicker";
import MechCalcForm, { defaults, type MechValues } from "@/components/MechCalcForms";
import { CamExportButtons } from "@/components/CamCurveChart";
import MechCalcResult, { OkTag } from "@/components/MechCalcResult";
import { BearingFitTable, CommonFitsAdmin } from "@/components/FitSettings";
import PartSearchSelect from "@/components/PartSearchSelect";
import CalcPackList from "@/components/CalcPackList";
import { api, authUrl, type MechResult, type MechLink, type MechLinkSource, type MechRun, type MechRunRow, type MechSettings, type MechSource, type MechTool, type MechTools } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

/** 計算工具：左側選工具，右側輸入與即時結果。 */
function Calculator({ meta }: { meta: MechTools }) {
  const { message } = App.useApp();
  const router = useRouter();
  const search = useSearchParams();
  const user = useCurrentUser();
  const editable = canEdit(user);
  const runId = search.get("run");
  const [toolKey, setToolKey] = useState<MechTool>((search.get("tool") as MechTool) || "roller_cam");
  const tool = meta.tools.find((t) => t.key === toolKey) ?? meta.tools[0];
  // 網址可帶欄位初值（例如圖面標註的「開啟配合查表」帶 hole、shaft）
  const [values, setValues] = useState<MechValues>(() => {
    const v = defaults(tool);
    for (const f of tool.fields) {
      const q = search.get(f.key);
      if (q !== null && q !== "") v[f.key] = f.type === "number" ? Number(q) : q;
    }
    return v;
  });
  const [sources, setSources] = useState<Record<string, string>>({});
  const [links, setLinks] = useState<Record<string, MechLink>>({});
  const [linkRuns, setLinkRuns] = useState<MechLinkSource[]>([]);
  const [linkRun, setLinkRun] = useState<number | null>(null);
  const [docId, setDocId] = useState<number | null>(search.get("document_id") ? Number(search.get("document_id")) : null);
  const [partId, setPartId] = useState<number | null>(null);
  const [result, setResult] = useState<MechResult | null>(null);
  const [error, setError] = useState<string>();
  const [run, setRun] = useState<MechRun | null>(null);
  const [saveOpen, setSaveOpen] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout>>();

  // 從紀錄編輯
  useEffect(() => {
    if (!runId) return;
    api<MechRun>(`/api/mech-calc/runs/${runId}`)
      .then((r) => {
        setRun(r);
        setToolKey(r.tool);
        const t = meta.tools.find((x) => x.key === r.tool)!;
        setValues({ ...defaults(t), ...r.inputs });
        setSources(Object.fromEntries(r.source_fields.map((k) => [k, r.source_links?.[k] ? `來自紀錄 ${r.source_links[k].number ?? r.source_links[k].run_id}` : "紀錄中為帶入值"])));
        setLinks(r.source_links ?? {});
        setDocId(r.document?.id ?? null);
        setPartId(r.part?.id ?? null);
      })
      .catch((e) => message.error(e.message));
  }, [runId, meta, message]);

  const pick = (k: MechTool) => {
    setToolKey(k);
    const t = meta.tools.find((x) => x.key === k)!;
    setValues(defaults(t));
    setSources({});
    setLinks({});
    setLinkRun(null);
    setRun(null);
    setResult(null);
    router.replace(`/mech-calc?tool=${k}${docId ? `&document_id=${docId}` : ""}`);
  };

  // 可以帶入這個工具的其他計算紀錄
  useEffect(() => {
    api<{ items: MechLinkSource[] }>(`/api/mech-calc/link-sources?tool=${tool.key}`)
      .then((r) => setLinkRuns(r.items))
      .catch(() => setLinkRuns([]));
  }, [tool.key]);

  // 即時試算（防抖）
  useEffect(() => {
    clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      api<MechResult>(`/api/mech-calc/${tool.key}/compute`, { method: "POST", json: { inputs: values } })
        .then((r) => {
          setResult(r);
          setError(undefined);
        })
        .catch((e) => {
          setResult(null);
          setError(e.message);
        });
    }, 300);
    return () => clearTimeout(timer.current);
  }, [tool.key, values]);

  const bringIn = useCallback(async () => {
    if (!docId && !partId && !linkRun) {
      message.warning("請先選零件文件、外購件或計算紀錄");
      return;
    }
    const sp = new URLSearchParams({ tool: tool.key });
    if (docId) sp.set("document_id", String(docId));
    if (partId) sp.set("part_id", String(partId));
    if (linkRun) sp.set("run_id", String(linkRun));
    try {
      const s = await api<MechSource>(`/api/mech-calc/source?${sp}`);
      const n = Object.keys(s.values).length;
      if (!n) {
        message.info("沒有可以帶入這個工具的資料");
        return;
      }
      setValues((v) => ({ ...v, ...s.values }));
      setSources((old) => ({ ...old, ...s.fields }));
      setLinks((old) => {
        const n = { ...old };
        // 這次帶入的欄位若不是來自紀錄，移除舊的紀錄連結
        Object.keys(s.values).forEach((k) => delete n[k]);
        return { ...n, ...(s.links ?? {}) };
      });
      message.success(`已帶入 ${n} 個欄位`);
    } catch (e) {
      message.error((e as Error).message);
    }
  }, [docId, partId, linkRun, tool.key, message]);

  // 從文件頁進來時自動帶入一次
  const auto = useRef(false);
  useEffect(() => {
    if (!auto.current && !runId && search.get("document_id")) {
      auto.current = true;
      bringIn();
    }
  }, [bringIn, runId, search]);

  const groups = useMemo(() => Array.from(new Set(meta.tools.map((t) => t.group))), [meta]);

  return (
    <Row gutter={16}>
      <Col xs={24} lg={6}>
        {groups.map((g) => (
          <div key={g} style={{ marginBottom: 12 }}>
            <Typography.Text type="secondary">{g}</Typography.Text>
            <Space direction="vertical" style={{ width: "100%", marginTop: 4 }} size={6}>
              {meta.tools
                .filter((t) => t.group === g)
                .map((t) => (
                  <Card
                    key={t.key}
                    size="small"
                    hoverable
                    onClick={() => pick(t.key)}
                    data-testid={`mech-tool-${t.key}`}
                    style={{ borderColor: t.key === tool.key ? "var(--cp-orange)" : undefined, background: t.key === tool.key ? "var(--cp-tint)" : undefined }}
                  >
                    <Typography.Text strong>{t.label}</Typography.Text>
                    <br />
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      {t.standard}
                    </Typography.Text>
                  </Card>
                ))}
            </Space>
          </div>
        ))}
      </Col>
      <Col xs={24} lg={18}>
        <Card
          size="small"
          title={
            <Space>
              <CalculatorOutlined />
              {tool.label}
              {run && <Tag color="blue">編輯 {run.number}</Tag>}
            </Space>
          }
          extra={
            editable && (
              <Button type="primary" icon={<SaveOutlined />} disabled={!result} onClick={() => setSaveOpen(true)} data-testid="mech-save">
                {run ? "更新紀錄" : "儲存紀錄"}
              </Button>
            )
          }
        >
          <Space wrap style={{ marginBottom: 12 }}>
            <Typography.Text type="secondary">計算對象／帶入</Typography.Text>
            <div style={{ width: 280 }} data-testid="mech-doc">
              <DocPicker value={docId ? [docId] : []} onChange={(ids) => setDocId(ids[ids.length - 1] ?? null)} placeholder="零件或組立文件" />
            </div>
            <div style={{ width: 240 }}>
              <PartSearchSelect value={partId} onChange={setPartId} placeholder="外購件（軸承、O 型環、油封…）" testid="mech-part" />
            </div>
            {linkRuns.length > 0 && (
              <Select
                style={{ width: 260 }}
                allowClear
                showSearch
                optionFilterProp="label"
                placeholder="從計算紀錄帶入（減速比、扭矩）"
                value={linkRun ?? undefined}
                onChange={(v) => setLinkRun(v ?? null)}
                data-testid="mech-link-run"
                options={linkRuns.map((x) => ({ value: x.id, label: `${x.number} ${x.tool_label}${x.title ? `：${x.title}` : ""}${x.ok ? "" : "（不合格）"}` }))}
              />
            )}
            <Button icon={<ImportOutlined />} onClick={bringIn} data-testid="mech-bring-in">
              帶入
            </Button>
          </Space>
          <MechCalcForm
            tool={tool}
            meta={meta}
            values={values}
            onChange={setValues}
            sources={sources}
            onSourceClear={(keys) => {
              setSources((s) => {
                const n = { ...s };
                keys.forEach((k) => delete n[k]);
                return n;
              });
              setLinks((s) => {
                const n = { ...s };
                keys.forEach((k) => delete n[k]);
                return n;
              });
            }}
          />
        </Card>
        <Card size="small" title="計算結果" style={{ marginTop: 12 }}>
          {result?.extra?.cam && (
            <div style={{ marginBottom: 12 }}>
              <CamExportButtons tool={tool.key} inputs={values} />
            </div>
          )}
          <MechCalcResult result={result} error={error} />
          {result?.extra?.press_preset && (
            <Button
              style={{ marginTop: 12 }}
              onClick={() => {
                const t = meta.tools.find((x) => x.key === "press_fit")!;
                setToolKey("press_fit");
                setValues({ ...defaults(t), ...result.extra.press_preset });
                setSources({});
                setLinks({});
                setLinkRun(null);
                setRun(null);
                setResult(null);
                router.replace(`/mech-calc?tool=press_fit${docId ? `&document_id=${docId}` : ""}`);
                message.info("已帶入內圈干涉量；輪轂外徑以 (3d + D) ÷ 4 估計內圈外徑，請依型錄修正");
              }}
              data-testid="mech-press-preset"
            >
              用內圈配合計算干涉配合強度
            </Button>
          )}
        </Card>
      </Col>
      <SaveModal
        open={saveOpen}
        run={run}
        tool={tool.key}
        label={tool.label}
        values={values}
        docId={docId}
        partId={partId}
        sourceFields={Object.keys(sources)}
        sourceLinks={Object.fromEntries(Object.entries(links).filter(([k]) => k in sources).map(([k, v]) => [k, { run_id: v.run_id, key: v.key }]))}
        onClose={() => setSaveOpen(false)}
        onSaved={(r) => {
          setSaveOpen(false);
          router.push(`/mech-calc/runs/${r.id}`);
        }}
      />
    </Row>
  );
}

function SaveModal(props: {
  open: boolean;
  run: MechRun | null;
  tool: MechTool;
  label: string;
  values: MechValues;
  docId: number | null;
  partId: number | null;
  sourceFields: string[];
  sourceLinks: Record<string, { run_id: number; key: string }>;
  onClose: () => void;
  onSaved: (r: MechRun) => void;
}) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [saving, setSaving] = useState(false);
  const save = async () => {
    const v = await form.validateFields();
    setSaving(true);
    try {
      const json = {
        tool: props.tool,
        title: v.title ?? "",
        note: v.note ?? "",
        inputs: props.values,
        document_id: props.docId,
        part_id: props.partId,
        source_fields: props.sourceFields,
        source_links: props.sourceLinks,
      };
      const r = await api<MechRun>(props.run ? `/api/mech-calc/runs/${props.run.id}` : "/api/mech-calc/runs", {
        method: props.run ? "PUT" : "POST",
        json,
      });
      message.success(`已儲存 ${r.number}`);
      props.onSaved(r);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  };
  return (
    <Modal
      title={props.run ? `更新 ${props.run.number}` : "儲存計算紀錄"}
      open={props.open}
      onOk={save}
      onCancel={props.onClose}
      okText="儲存"
      confirmLoading={saving}
      destroyOnHidden
      okButtonProps={{ "data-testid": "mech-save-ok" } as never}
    >
      <Form form={form} layout="vertical" preserve={false} key={String(props.open)} initialValues={{ title: props.run?.title ?? "", note: props.run?.note ?? "" }}>
        <Form.Item name="title" label="標題">
          <Input maxLength={200} placeholder={props.label} data-testid="mech-save-title" />
        </Form.Item>
        <Form.Item name="note" label="備註">
          <Input.TextArea rows={2} />
        </Form.Item>
        {!props.docId && <Alert type="info" showIcon message="沒有選計算對象文件；要寫入計算書並關聯零件時，請先在上方選零件或組立文件" />}
      </Form>
    </Modal>
  );
}

function Runs({ meta }: { meta: MechTools }) {
  const { message } = App.useApp();
  const [rows, setRows] = useState<MechRunRow[] | null>(null);
  const [tool, setTool] = useState<string | undefined>();
  const [ng, setNg] = useState(false);
  const [stale, setStale] = useState(false);
  const [q, setQ] = useState("");
  const params = useMemo(() => {
    const sp = new URLSearchParams();
    if (tool) sp.set("tool", tool);
    if (ng) sp.set("ng", "true");
    if (stale) sp.set("stale", "true");
    if (q.trim()) sp.set("q", q.trim());
    return sp;
  }, [tool, ng, stale, q]);
  useEffect(() => {
    setRows(null);
    api<{ items: MechRunRow[] }>(`/api/mech-calc/runs?${params}`)
      .then((r) => setRows(r.items))
      .catch((e) => {
        message.error(e.message);
        setRows([]);
      });
  }, [params, message]);
  return (
    <>
      <Space wrap style={{ marginBottom: 12 }}>
        <Input.Search allowClear placeholder="編號或標題" style={{ width: 200 }} onSearch={setQ} />
        <Select allowClear placeholder="工具" style={{ width: 160 }} value={tool} onChange={setTool} options={meta.tools.map((t) => ({ value: t.key, label: t.label }))} />
        <Checkbox checked={ng} onChange={(e) => setNg(e.target.checked)}>
          不合格
        </Checkbox>
        <Checkbox checked={stale} onChange={(e) => setStale(e.target.checked)} data-testid="mech-filter-stale">
          需重新計算
        </Checkbox>
        <Button icon={<DownloadOutlined />} href={authUrl(`/api/mech-calc/runs.xlsx?${params}`)}>
          匯出 Excel
        </Button>
      </Space>
      <Table<MechRunRow>
        rowKey="id"
        size="small"
        loading={rows === null}
        dataSource={rows ?? []}
        data-testid="mech-run-list"
        locale={{ emptyText: <Empty description="沒有計算紀錄" /> }}
        columns={[
          { title: "編號", dataIndex: "number", width: 130, render: (v, r) => <Link href={`/mech-calc/runs/${r.id}`}>{v}</Link> },
          { title: "工具", dataIndex: "tool_label", width: 120 },
          { title: "標題", dataIndex: "title" },
          {
            title: "計算對象",
            width: 180,
            render: (_, r) =>
              r.document ? <Link href={`/documents/${r.document.id}?tab=calc`}>{r.document.full_number}</Link> : r.part ? r.part.part_number : "—",
          },
          {
            title: "結果",
            width: 200,
            render: (_, r) => (
              <Space direction="vertical" size={0}>
                <OkTag ok={r.ok} />
                {!r.ok && <Typography.Text type="secondary" style={{ fontSize: 12 }}>{r.ng.join("、")}</Typography.Text>}
                {r.stale && <Tag color="orange">需重新計算</Tag>}
              </Space>
            ),
          },
          {
            title: "計算書",
            width: 160,
            render: (_, r) => (r.calc_document ? <Link href={`/documents/${r.calc_document.id}`}>{r.calc_document.full_number}</Link> : "—"),
          },
          { title: "建立人", dataIndex: "created_by", width: 90 },
          { title: "更新", dataIndex: "updated_at", width: 100, render: (v: string | null) => (v ? v.slice(0, 10) : "") },
        ]}
      />
    </>
  );
}

function Settings({ meta, onSaved }: { meta: MechTools; onSaved: () => void }) {
  const { message } = App.useApp();
  const user = useCurrentUser();
  const admin = user?.role === "admin";
  const [cfg, setCfg] = useState<MechSettings>(meta.settings);
  const [saving, setSaving] = useState(false);
  const save = async () => {
    setSaving(true);
    try {
      setCfg(await api<MechSettings>("/api/mech-calc/settings", { method: "PUT", json: cfg }));
      message.success("已儲存設定");
      onSaved();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  };
  return (
    <>
      <Typography.Paragraph type="secondary">
        各工具判定用的安全係數與限值。尺寸表與材料典型值僅供設計初期參考，正式設計請對照規範、廠商型錄或材料證明。
        {!admin && " 只有管理員可以修改。"}
      </Typography.Paragraph>
      <Row gutter={[16, 16]}>
        {meta.tools
          .filter((t) => Object.keys(meta.setting_labels[t.key] ?? {}).length > 0)
          .map((t) => (
            <Col xs={24} md={12} xl={8} key={t.key}>
              <Card size="small" title={t.label}>
                {Object.entries(meta.setting_labels[t.key]).map(([k, label]) => (
                  <div key={k} style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 6 }}>
                    <span style={{ flex: 1 }}>{label}</span>
                    <InputNumber
                      disabled={!admin}
                      min={0.0001}
                      style={{ width: 110 }}
                      value={cfg[t.key]?.[k]}
                      onChange={(v) => setCfg((c) => ({ ...c, [t.key]: { ...c[t.key], [k]: v ?? 0 } }))}
                      data-testid={`mech-set-${t.key}-${k}`}
                    />
                  </div>
                ))}
              </Card>
            </Col>
          ))}
      </Row>
      {admin && (
        <Button type="primary" style={{ marginTop: 12 }} loading={saving} onClick={save} data-testid="mech-settings-save">
          儲存設定
        </Button>
      )}
      <CommonFitsAdmin admin={admin} />
      <BearingFitTable admin={admin} />
    </>
  );
}

function MechCalcPage() {
  const search = useSearchParams();
  const [tab, setTab] = useState(search.get("tab") ?? "calc");
  const [meta, setMeta] = useState<MechTools | null>(null);
  const load = useCallback(() => {
    api<MechTools>("/api/mech-calc/tools").then(setMeta);
  }, []);
  useEffect(load, [load]);
  return (
    <Card title="機構計算">
      <Typography.Paragraph type="secondary">
        轉台與搖擺頭（滾齒凸輪、軸馬達選型、主軸承、夾緊扭矩）、配合與公差（ISO 286 查表、干涉配合強度、軸承配合建議），以及螺栓、軸承壽命、軸、平行鍵、壓縮彈簧、O 型環溝與油封的常用計算。輸入、公式、係數與判定都留在系統裡；可從料號參數、材料主檔與外購件規格帶入，
        結果可寫入計算書的關鍵結果。料號參數或材料改了，紀錄會標示「需重新計算」。
      </Typography.Paragraph>
      {!meta ? (
        <Card loading />
      ) : (
        <Tabs
          activeKey={tab}
          onChange={setTab}
          items={[
            { key: "calc", label: "計算工具", children: tab === "calc" ? <Calculator meta={meta} /> : null },
            { key: "runs", label: "計算紀錄", children: tab === "runs" ? <Runs meta={meta} /> : null },
            { key: "packs", label: "機種計算包", children: tab === "packs" ? <CalcPackList /> : null },
            { key: "settings", label: "設定", children: tab === "settings" ? <Settings meta={meta} onSaved={load} /> : null },
          ]}
        />
      )}
    </Card>
  );
}

export default function Page() {
  return (
    <Suspense>
      <MechCalcPage />
    </Suspense>
  );
}
