"use client";

import { DownloadOutlined, InboxOutlined, SearchOutlined, SyncOutlined } from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  Checkbox,
  Col,
  Empty,
  Input,
  InputNumber,
  Progress,
  Row,
  Select,
  Space,
  Spin,
  Table,
  Tabs,
  Tag,
  Typography,
  Upload,
} from "antd";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import PreferenceTag from "@/components/PreferenceTag";
import ReuseThumb from "@/components/ReuseThumb";
import {
  api,
  apiForm,
  auth,
  DOC_STATES,
  fmtDims,
  type GeometryFilters,
  type GeometryHit,
  type GeometryResult,
  type ItemFamily,
  type ParamSearchResult,
  type ParamSearchRow,
} from "@/lib/api";
import type { GeometrySignature } from "@/lib/geometry";
import { useCurrentUser } from "@/lib/session";

type Range = [number | null, number | null];

async function downloadPost(path: string, json: unknown, filename: string) {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (auth.token) headers.Authorization = `Bearer ${auth.token}`;
  const res = await fetch(path, { method: "POST", headers, body: JSON.stringify(json) });
  if (!res.ok) throw new Error(`匯出失敗（${res.status}）`);
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

// ---------------------------------------------------------------- 參數搜尋

function ParamSearch() {
  const { message } = App.useApp();
  const router = useRouter();
  const sp = useSearchParams();
  const [fams, setFams] = useState<ItemFamily[]>([]);
  const [familyId, setFamilyId] = useState<number | undefined>(sp.get("family") ? Number(sp.get("family")) : undefined);
  const [ranges, setRanges] = useState<Record<string, Range>>(() => {
    const out: Record<string, Range> = {};
    for (const r of sp.getAll("r")) {
      const [k, lo, hi] = r.split(":");
      out[k] = [lo ? Number(lo) : null, hi ? Number(hi) : null];
    }
    return out;
  });
  const [selects, setSelects] = useState<Record<string, string | undefined>>(() =>
    Object.fromEntries(sp.getAll("s").map((s) => [s.slice(0, s.indexOf(":")), s.slice(s.indexOf(":") + 1)])),
  );
  const [material, setMaterial] = useState(sp.get("material") ?? "");
  const [q, setQ] = useState(sp.get("q") ?? "");
  const [restricted, setRestricted] = useState(sp.get("restricted") !== "false");
  const [result, setResult] = useState<ParamSearchResult | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    api<ItemFamily[]>("/api/item-families?active_only=true")
      .then(setFams)
      .catch((e) => message.error(e.message));
  }, [message]);
  const fam = fams.find((f) => f.id === familyId);

  const qs = useCallback(() => {
    const p = new URLSearchParams();
    if (!familyId) return p;
    p.set("family", String(familyId));
    for (const [k, [lo, hi]] of Object.entries(ranges)) if (lo !== null || hi !== null) p.append("r", `${k}:${lo ?? ""}:${hi ?? ""}`);
    for (const [k, v] of Object.entries(selects)) if (v) p.append("s", `${k}:${v}`);
    if (material.trim()) p.set("material", material.trim());
    if (q.trim()) p.set("q", q.trim());
    if (!restricted) p.set("restricted", "false");
    return p;
  }, [familyId, ranges, selects, material, q, restricted]);

  const run = useCallback(
    (push = true) => {
      if (!familyId) return;
      const p = qs();
      if (push) router.replace(`/part-search?tab=params&${p}`);
      setLoading(true);
      api<ParamSearchResult>(`/api/part-search/params?${p}`)
        .then(setResult)
        .catch((e) => message.error(e.message))
        .finally(() => setLoading(false));
    },
    [familyId, qs, router, message],
  );

  // 從網址帶條件進來時直接搜尋一次
  useEffect(() => {
    if (familyId) run(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const paramCols = (fam?.fields ?? []).map((f) => ({
    title: `${f.label}${f.unit && f.type === "number" ? `（${f.unit}）` : ""}`,
    key: f.key,
    width: 90,
    render: (_: unknown, r: ParamSearchRow) => {
      const v = r.params?.[f.key];
      const dev = r.deviations.find((d) => d.key === f.key);
      return v === undefined ? <Typography.Text type="secondary">—</Typography.Text> : dev ? <Tag color="orange">{v}</Tag> : v;
    },
  }));
  const columns = [
    { title: "", width: 56, render: (_: unknown, r: ParamSearchRow) => <ReuseThumb c={r} size={40} /> },
    {
      title: "料號",
      width: 130,
      render: (_: unknown, r: ParamSearchRow) => (
        <Link href={r.link} style={{ fontFamily: "monospace" }} data-testid={`ps-row-${r.number}`}>
          {r.number}
        </Link>
      ),
    },
    { title: "品名", dataIndex: "name", width: 130 },
    { title: "材質", dataIndex: "material", width: 80, render: (v: string) => v || "—" },
    ...paramCols,
    { title: "標記", width: 90, render: (_: unknown, r: ParamSearchRow) => <PreferenceTag mark={r} /> },
    {
      title: "使用",
      dataIndex: "uses",
      width: 80,
      render: (n: number) => (n ? `${n} 個組立` : <Typography.Text type="secondary">—</Typography.Text>),
    },
  ];

  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }}>
      <Card size="small">
        <Space direction="vertical" size={10} style={{ width: "100%" }}>
          <Space wrap>
            零件族
            <Select
              placeholder="選擇零件族"
              style={{ width: 200 }}
              value={familyId}
              onChange={(v) => {
                setFamilyId(v);
                setRanges({});
                setSelects({});
                setResult(null);
              }}
              options={fams.map((f) => ({ value: f.id, label: `${f.name}（${f.item_count} 個料號）` }))}
              data-testid="ps-family"
            />
            <Link href="/item-families">零件族與參數範本</Link>
          </Space>
          {fam && (
            <Space wrap size={[16, 8]}>
              {fam.fields.map((f) =>
                f.type === "number" ? (
                  <Space key={f.key} size={4}>
                    {f.label}
                    <InputNumber
                      min={0}
                      placeholder="最小"
                      style={{ width: 90 }}
                      value={ranges[f.key]?.[0] ?? null}
                      onChange={(v) => setRanges({ ...ranges, [f.key]: [v, ranges[f.key]?.[1] ?? null] })}
                      data-testid={`ps-min-${f.key}`}
                    />
                    ～
                    <InputNumber
                      min={0}
                      placeholder="最大"
                      style={{ width: 90 }}
                      value={ranges[f.key]?.[1] ?? null}
                      onChange={(v) => setRanges({ ...ranges, [f.key]: [ranges[f.key]?.[0] ?? null, v] })}
                      data-testid={`ps-max-${f.key}`}
                    />
                    <Typography.Text type="secondary">{f.unit}</Typography.Text>
                  </Space>
                ) : f.type === "select" ? (
                  <Space key={f.key} size={4}>
                    {f.label}
                    <Select
                      allowClear
                      style={{ width: 120 }}
                      value={selects[f.key]}
                      onChange={(v) => setSelects({ ...selects, [f.key]: v })}
                      options={(f.options ?? []).map((o) => ({ value: o, label: o }))}
                      data-testid={`ps-sel-${f.key}`}
                    />
                  </Space>
                ) : null,
              )}
            </Space>
          )}
          <Space wrap>
            <Input placeholder="材質（例如 S45C）" style={{ width: 160 }} value={material} onChange={(e) => setMaterial(e.target.value)} data-testid="ps-material" />
            <Input placeholder="料號、品名、規格" style={{ width: 180 }} value={q} onChange={(e) => setQ(e.target.value)} />
            <Checkbox checked={restricted} onChange={(e) => setRestricted(e.target.checked)}>
              含限用件
            </Checkbox>
            <Button type="primary" icon={<SearchOutlined />} disabled={!familyId} onClick={() => run()} data-testid="ps-search">
              搜尋
            </Button>
            {result && (
              <Button icon={<DownloadOutlined />} href={`/api/part-search/params.xlsx?${qs()}`}>
                匯出 Excel
              </Button>
            )}
          </Space>
        </Space>
      </Card>
      {!familyId && <Alert type="info" showIcon message="先選零件族，再填參數範圍（可以只填一邊），例如軸的外徑 18～22、長度 140～160。" />}
      {result && (
        <>
          <Card
            size="small"
            title={`符合條件（${result.matches.length}）`}
            extra={<Typography.Text type="secondary">共比對 {result.searched} 個「{result.family.name}」料號；優選件、用得多的排前面</Typography.Text>}
            data-testid="ps-matches"
          >
            <Table<ParamSearchRow>
              size="small"
              rowKey="id"
              loading={loading}
              pagination={false}
              scroll={{ x: 800 }}
              dataSource={result.matches}
              columns={columns}
              locale={{ emptyText: "沒有完全符合的料號" }}
            />
          </Card>
          <Card
            size="small"
            title={`接近的料號（${result.near.length}）`}
            extra={<Typography.Text type="secondary">超出範圍 {Math.round(result.near_pct * 100)}% 以內</Typography.Text>}
            data-testid="ps-near"
          >
            <Table<ParamSearchRow>
              size="small"
              rowKey="id"
              pagination={false}
              scroll={{ x: 800 }}
              dataSource={result.near}
              columns={[
                ...columns,
                {
                  title: "超出",
                  width: 260,
                  render: (_: unknown, r: ParamSearchRow) => (
                    <Space direction="vertical" size={0}>
                      {r.deviations.map((d) => (
                        <Typography.Text key={d.key} type="warning" style={{ fontSize: 12 }}>
                          {d.text}
                        </Typography.Text>
                      ))}
                    </Space>
                  ),
                },
              ]}
              locale={{ emptyText: "沒有" }}
            />
          </Card>
        </>
      )}
    </Space>
  );
}

// ---------------------------------------------------------------- 3D 搜尋

type Source = { kind: "doc"; docId: number; label: string } | { kind: "stl"; file: File } | { kind: "sig"; sig: GeometrySignature; label: string };

function GeometrySearch() {
  const { message } = App.useApp();
  const user = useCurrentUser();
  const router = useRouter();
  const sp = useSearchParams();
  const [fams, setFams] = useState<ItemFamily[]>([]);
  const [source, setSource] = useState<Source | null>(sp.get("doc") ? { kind: "doc", docId: Number(sp.get("doc")), label: "" } : null);
  const [filters, setFilters] = useState<GeometryFilters>({ include_restricted: true });
  const [result, setResult] = useState<GeometryResult | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [docQ, setDocQ] = useState("");
  const [docOpts, setDocOpts] = useState<{ value: number; label: string }[]>([]);

  useEffect(() => {
    api<ItemFamily[]>("/api/item-families?active_only=true")
      .then(setFams)
      .catch(() => setFams([]));
  }, []);

  const run = useCallback(
    async (src: Source | null, f: GeometryFilters) => {
      if (!src) return;
      setBusy("搜尋中…");
      try {
        let r: GeometryResult;
        if (src.kind === "stl") {
          const form = new FormData();
          form.append("file", src.file);
          form.append("filters", JSON.stringify(f));
          r = await apiForm<GeometryResult>("/api/part-search/geometry-file", form);
        } else {
          r = await api<GeometryResult>("/api/part-search/geometry", {
            method: "POST",
            json: src.kind === "doc" ? { doc_id: src.docId, ...f } : { signature: src.sig, ...f },
          });
        }
        setResult(r);
      } catch (e) {
        message.error((e as Error).message);
        setResult(null);
      } finally {
        setBusy(null);
      }
    },
    [message],
  );

  useEffect(() => {
    if (source?.kind === "doc") run(source, filters);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function onFile(file: File) {
    const ext = file.name.split(".").pop()?.toLowerCase() ?? "";
    if (ext === "stl") {
      const src: Source = { kind: "stl", file };
      setSource(src);
      await run(src, filters);
      return;
    }
    setBusy("在瀏覽器計算外形（檔案不會上傳）…");
    try {
      const { signatureFromFile } = await import("@/lib/modelLoader");
      const sig = await signatureFromFile(file);
      const src: Source = { kind: "sig", sig, label: file.name };
      setSource(src);
      await run(src, filters);
    } catch (e) {
      message.error((e as Error).message);
      setBusy(null);
    }
  }

  async function searchDocs(text: string) {
    setDocQ(text);
    if (text.trim().length < 2) return setDocOpts([]);
    const r = await api<{ items: { id: number; full_number: string; title: string }[] }>(
      `/api/documents?limit=20&doc_type=model_3d&q=${encodeURIComponent(text.trim())}`,
    ).catch(() => ({ items: [] }));
    setDocOpts(r.items.map((d) => ({ value: d.id, label: `${d.full_number} ${d.title}` })));
  }

  async function exportXlsx() {
    if (!source) return;
    try {
      let body: Record<string, unknown>;
      if (source.kind === "doc") body = { doc_id: source.docId };
      else if (source.kind === "sig") body = { signature: source.sig };
      else {
        const { signatureFromFile } = await import("@/lib/modelLoader");
        body = { signature: await signatureFromFile(source.file) };
      }
      await downloadPost("/api/part-search/geometry.xlsx", { ...body, ...filters }, "3D 相似件.xlsx");
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function backfill() {
    try {
      const r = await api<{ queued: boolean; missing_stl: number }>("/api/part-search/backfill", { method: "POST" });
      message.success(r.queued ? "已在背景補算 STL 外形特徵，完成後重新搜尋即可" : "已補算完成");
      if (source) run(source, filters);
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  const setF = (patch: Partial<GeometryFilters>) => {
    const next = { ...filters, ...patch };
    setFilters(next);
    if (source) run(source, next);
  };
  const srcLabel =
    source?.kind === "doc" ? source.label || `文件 #${source.docId}` : source?.kind === "stl" ? source.file.name : source?.kind === "sig" ? source.label : "";
  const cov = result?.coverage;

  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }}>
      <Row gutter={12}>
        <Col xs={24} md={10}>
          <Upload.Dragger
            accept=".stl,.step,.stp,.glb,.gltf"
            showUploadList={false}
            beforeUpload={(f) => {
              onFile(f);
              return false;
            }}
            data-testid="geo-drop"
          >
            <p className="ant-upload-drag-icon">
              <InboxOutlined />
            </p>
            <p>拖入 STL、STEP 或 glTF 找庫內相似的零件</p>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              STL 由伺服器計算、STEP／glTF 在瀏覽器計算，檔案都不會存進系統
            </Typography.Text>
          </Upload.Dragger>
        </Col>
        <Col xs={24} md={14}>
          <Card size="small" title="或選庫內的 3D 模型" style={{ height: "100%" }}>
            <Select
              showSearch
              filterOption={false}
              placeholder="輸入圖號或名稱"
              style={{ width: "100%" }}
              searchValue={docQ}
              onSearch={searchDocs}
              options={docOpts}
              onChange={(v, opt) => {
                const src: Source = { kind: "doc", docId: v, label: (opt as { label: string }).label };
                setSource(src);
                router.replace(`/part-search?tab=geometry&doc=${v}`);
                run(src, filters);
              }}
              data-testid="geo-doc"
            />
            <Space wrap style={{ marginTop: 12 }}>
              外框最大尺寸
              <InputNumber min={0} placeholder="最小" style={{ width: 90 }} value={filters.size_min} onChange={(v) => setF({ size_min: v })} />
              ～
              <InputNumber min={0} placeholder="最大" style={{ width: 90 }} value={filters.size_max} onChange={(v) => setF({ size_max: v })} data-testid="geo-size-max" />
              mm
              <Input
                placeholder="材質"
                style={{ width: 100 }}
                defaultValue={filters.material}
                onBlur={(e) => e.target.value !== (filters.material ?? "") && setF({ material: e.target.value })}
                onPressEnter={(e) => setF({ material: (e.target as HTMLInputElement).value })}
              />
              <Select
                allowClear
                placeholder="零件族"
                style={{ width: 110 }}
                value={filters.family_id ?? undefined}
                onChange={(v) => setF({ family_id: v ?? null })}
                options={fams.map((f) => ({ value: f.id, label: f.name }))}
              />
              <Checkbox checked={!!filters.released_only} onChange={(e) => setF({ released_only: e.target.checked })}>
                只看已發行
              </Checkbox>
              <Checkbox checked={filters.include_restricted !== false} onChange={(e) => setF({ include_restricted: e.target.checked })}>
                含限用件
              </Checkbox>
            </Space>
          </Card>
        </Col>
      </Row>
      {busy && (
        <Space>
          <Spin size="small" />
          {busy}
        </Space>
      )}
      {result && (
        <Card
          size="small"
          title={
            <Space wrap>
              相似件（{result.items.length}）
              <Typography.Text type="secondary" style={{ fontWeight: 400 }} data-testid="geo-query">
                查詢件 {srcLabel}：外框 {fmtDims(result.query.dims)} mm
              </Typography.Text>
            </Space>
          }
          extra={
            <Button size="small" icon={<DownloadOutlined />} onClick={exportXlsx}>
              匯出 Excel
            </Button>
          }
        >
          {cov && (cov.missing_stl > 0 || cov.missing_other > 0) && (
            <Alert
              type="info"
              showIcon
              style={{ marginBottom: 12 }}
              message={
                <Space wrap>
                  庫內 {cov.total} 個 3D 中有 {cov.with_signature} 個有外形特徵。
                  {cov.missing_stl > 0 && `${cov.missing_stl} 個 STL 還沒計算。`}
                  {cov.missing_other > 0 && `${cov.missing_other} 個 STEP／原檔要在 3D 預覽開啟一次才有特徵。`}
                  {user.role === "admin" && cov.missing_stl > 0 && (
                    <Button size="small" icon={<SyncOutlined />} onClick={backfill}>
                      補算全部 STL
                    </Button>
                  )}
                </Space>
              }
            />
          )}
          {result.items.length ? (
            <Row gutter={[12, 12]}>
              {result.items.map((h) => (
                <Col key={h.document_id} xs={24} sm={12} lg={8} xl={6}>
                  <GeoCard h={h} query={result.query.dims} />
                </Col>
              ))}
            </Row>
          ) : (
            <Empty description="沒有符合篩選條件、有外形特徵的 3D 模型" />
          )}
        </Card>
      )}
      {!source && !busy && <Alert type="info" showIcon message="拖入 3D 檔，或從庫內選一個模型開始。比對整體外形（不分方向與位置），再用外框尺寸、材質、零件族篩選。" />}
    </Space>
  );
}

function GeoCard({ h, query }: { h: GeometryHit; query: number[] }) {
  const pct = Math.round(h.score * 100);
  return (
    <Card size="small" data-testid={`geo-hit-${h.number}`} styles={{ body: { padding: 10 } }}>
      <Space align="start" size={10}>
        <ReuseThumb c={{ kind: "item", document_id: h.document_id, version_id: h.version_id, has_thumbnail: h.has_thumbnail }} size={64} />
        <Space direction="vertical" size={2} style={{ minWidth: 0 }}>
          <Space size={4} wrap>
            <Link href={`/documents/${h.document_id}`} style={{ fontFamily: "monospace" }}>
              {h.number}
            </Link>
            <Tag color={DOC_STATES[h.state]?.color}>{DOC_STATES[h.state]?.label ?? h.state}</Tag>
          </Space>
          <Typography.Text>{h.title}</Typography.Text>
          <Progress percent={pct} size="small" strokeColor={pct >= 90 ? "#52c41a" : pct >= 75 ? "#1677ff" : "#faad14"} format={(p) => `相似 ${p}%`} />
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            外框 {fmtDims(h.dims)}（查詢 {fmtDims(query)}）
          </Typography.Text>
          {h.item ? (
            <Space size={4} wrap>
              {h.item.material && <Tag style={{ marginInlineEnd: 0 }}>{h.item.material}</Tag>}
              {h.item.family && <Tag color="geekblue" style={{ marginInlineEnd: 0 }}>{h.item.family.name}</Tag>}
              <PreferenceTag mark={h.item} />
              {h.item.params_text && (
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  {h.item.params_text}
                </Typography.Text>
              )}
            </Space>
          ) : (
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              還沒有料號
            </Typography.Text>
          )}
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {h.uses ? `用在 ${h.uses} 個組立` : "尚未用在 BOM"}
          </Typography.Text>
        </Space>
      </Space>
    </Card>
  );
}

function PartSearchInner() {
  const sp = useSearchParams();
  const router = useRouter();
  const tab = sp.get("tab") ?? (sp.get("doc") ? "geometry" : "params");
  const items = useMemo(
    () => [
      { key: "params", label: "參數搜尋", children: <ParamSearch /> },
      { key: "geometry", label: "3D 外形搜尋", children: <GeometrySearch /> },
    ],
    [],
  );
  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }}>
      <Typography.Title level={4} style={{ margin: 0 }}>
        相似件搜尋
      </Typography.Title>
      <Typography.Text type="secondary">
        新設計前先找現成的零件：依零件族參數範圍找，或拿 3D 檔比對整個庫的外形。找到可以沿用的，就不用再出新圖、開新料號。
      </Typography.Text>
      <Tabs activeKey={tab} onChange={(k) => router.replace(`/part-search?tab=${k}`)} items={items} destroyInactiveTabPane={false} />
    </Space>
  );
}

export default function PartSearchPage() {
  return (
    <Suspense>
      <PartSearchInner />
    </Suspense>
  );
}
