"use client";

import {
  ArrowLeftOutlined,
  CameraOutlined,
  CheckCircleFilled,
  CloseCircleFilled,
  CloudDownloadOutlined,
  DisconnectOutlined,
  ExclamationCircleFilled,
  ExpandOutlined,
  LogoutOutlined,
  NotificationOutlined,
  SearchOutlined,
  StopOutlined,
  WarningFilled,
  WifiOutlined,
} from "@ant-design/icons";
import { Button, ConfigProvider, Drawer, Empty, Input, Progress, Result, Space, Spin, Tag, Typography } from "antd";
import dayjs from "dayjs";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import FieldReportForm from "@/components/FieldReportForm";
import { GaugeSelect, useGaugeOverride } from "@/components/Gauges";
import ShopGaugeView from "@/components/ShopGaugeView";
import { SpecialTag } from "@/components/ControlPlan";
import ServiceOrderView from "@/components/ServiceOrderView";
import Step3DButton from "@/components/wi/Step3D";
import MachineParams from "@/components/MachineParams";
import ShopScanner, { canScan } from "@/components/ShopScanner";
import PrecisionTablet from "@/components/precision/PrecisionTablet";
import PreloadView from "@/components/preload/PreloadView";
import BrandLogo from "@/components/BrandLogo";
import ClampView from "@/components/clamp/ClampView";
import LubeView from "@/components/lube/LubeView";
import {
  api,
  ApiError,
  auth,
  type AssemblyCheck,
  type AssemblyRecord,
  ASSEMBLY_STATE,
  type MachineAssemblyStatus,
  type MachinePrecision,
  SERVICE_STATUS,
  type ServiceMachineView,
  type WiKind,
  type QrLookup,
  wiJudge,
  type ShopDoc,
  type ShopLookup,
  type ShopMachine,
  type ShopMatch,
  type ShopRecent,
  type ShopSettings,
  type User,
} from "@/lib/api";
import * as shopCache from "@/lib/shopCache";

const BIG = 20;
const USER_KEY = "pdm_shop_user";

function useOnline() {
  const [online, setOnline] = useState(true);
  useEffect(() => {
    setOnline(navigator.onLine);
    const on = () => setOnline(true);
    const off = () => setOnline(false);
    window.addEventListener("online", on);
    window.addEventListener("offline", off);
    return () => {
      window.removeEventListener("online", on);
      window.removeEventListener("offline", off);
    };
  }, []);
  return online;
}

/** 現場頁內切換（看圖、機台、首頁）只改網址參數，不向伺服器要頁面資料，離線也能切換。 */
function go(url: string) {
  window.history.pushState(null, "", url);
  window.scrollTo(0, 0);
}

function isNetworkError(e: unknown) {
  return !(e instanceof ApiError);
}

function Banner({ color, bg, icon, children }: { color: string; bg: string; icon: React.ReactNode; children: React.ReactNode }) {
  return (
    <div
      data-testid="shop-banner"
      style={{ background: bg, color, borderBottom: `3px solid ${color}`, padding: "10px 16px", fontSize: 22, fontWeight: 600, display: "flex", gap: 12, alignItems: "center" }}
    >
      <span style={{ fontSize: 28 }}>{icon}</span>
      <div style={{ flex: 1 }}>{children}</div>
    </div>
  );
}

async function logout(router: ReturnType<typeof useRouter>) {
  await api("/api/auth/logout", { method: "POST" }).catch(() => undefined);
  auth.clear();
  localStorage.removeItem(USER_KEY);
  await shopCache.clear();
  router.replace("/login?next=/shop");
}

// ---------------------------------------------------------------- 首頁：掃描或輸入

function Home({ online, settings, onOpen }: { online: boolean; settings: ShopSettings; onOpen: (q: string) => void }) {
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [choices, setChoices] = useState<ShopMatch[] | null>(null);
  const [scanning, setScanning] = useState(false);
  const [recent, setRecent] = useState<ShopRecent[] | null>(null);
  const [cached, setCached] = useState<shopCache.CachedDrawing[]>([]);
  const input = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    setCached(shopCache.list());
    if (!online) return;
    api<ShopRecent[]>("/api/shop/recent")
      .then(setRecent)
      .catch(() => setRecent(null));
    const ids = shopCache.list().map((r) => r.document_id);
    if (ids.length)
      api<Record<string, { latest_version_id: number | null }>>(`/api/shop/check?ids=${ids.join(",")}`)
        .then((x) => setCached(shopCache.markChecked(x)))
        .catch(() => undefined);
  }, [online]);

  useEffect(() => input.current?.focus(), []);

  const openMatch = useCallback(
    (m: ShopMatch, source: string) => {
      const old = m.verdict === "superseded" || m.verdict === "unknown_revision" ? `&old=${encodeURIComponent(m.scanned_revision ?? "")}` : "";
      onOpen(`d=${m.document_id}&src=${source}${old}`);
    },
    [onOpen],
  );

  const search = useCallback(
    async (raw: string, source: "scan" | "number") => {
      const text = raw.trim();
      if (!text) return;
      setBusy(true);
      setError("");
      setChoices(null);
      try {
        const r = await api<ShopLookup>(`/api/shop/lookup?code=${encodeURIComponent(text)}`);
        if (r.kind === "machine" && r.serial) return onOpen(`m=${encodeURIComponent(r.serial)}`);
        if (r.kind === "gauge" && r.number) return onOpen(`g=${encodeURIComponent(r.number)}`);
        const viewable = r.matches.filter((m) => m.latest);
        if (r.matches.length === 1 && viewable.length === 1) return openMatch(viewable[0], r.kind === "qr" ? "scan" : source);
        setChoices(r.matches);
      } catch (e) {
        setError(isNetworkError(e) ? "目前離線，只能開下方「離線可用」的圖面。" : (e as Error).message);
      } finally {
        setBusy(false);
        setCode("");
      }
    },
    [onOpen, openMatch],
  );

  const cachedIds = new Set(cached.map((c) => c.document_id));
  const cards: { id: number; number: string; title: string; sub: string; thumb?: string; stale?: boolean }[] =
    online && recent
      ? recent.map((r) => ({
          id: r.document_id,
          number: r.number,
          title: r.title,
          sub: `${r.doc_type_label}・${dayjs(r.viewed_at).format("MM/DD HH:mm")} 看過`,
          thumb: r.latest?.thumbnail_url,
          stale: cached.find((c) => c.document_id === r.document_id)?.stale,
        }))
      : cached.map((c) => ({ id: c.document_id, number: c.number, title: c.title, sub: `${c.revision} 版・${dayjs(c.cached_at).format("MM/DD HH:mm")} 下載`, stale: c.stale }));

  return (
    <div style={{ padding: 20, maxWidth: 1200, margin: "0 auto" }}>
      <Space.Compact style={{ width: "100%" }}>
        <Input
          ref={(el) => {
            input.current = el?.input ?? null;
          }}
          data-testid="shop-input"
          size="large"
          value={code}
          onChange={(e) => setCode(e.target.value)}
          onPressEnter={() => search(code, "number")}
          placeholder="掃描 QR 碼，或輸入圖號、料號、機台序號、量具編號"
          style={{ height: 72, fontSize: 26 }}
          prefix={<SearchOutlined style={{ fontSize: 26, color: "#999" }} />}
          disabled={busy}
          autoComplete="off"
          autoCapitalize="characters"
        />
        <Button type="primary" style={{ height: 72, fontSize: 24, padding: "0 28px" }} loading={busy} onClick={() => search(code, "number")}>
          開啟
        </Button>
      </Space.Compact>
      <Space style={{ marginTop: 12 }} wrap>
        {canScan() && (
          <Button icon={<CameraOutlined />} style={{ height: 60, fontSize: BIG, padding: "0 24px" }} onClick={() => setScanning(true)}>
            相機掃描
          </Button>
        )}
        <Typography.Text type="secondary" style={{ fontSize: 16 }}>
          掃描槍掃完會自動開啟；手動輸入後按「開啟」。
        </Typography.Text>
      </Space>
      <ShopScanner
        open={scanning}
        onClose={() => setScanning(false)}
        onCode={(c) => {
          setScanning(false);
          search(c, "scan");
        }}
      />

      {error && (
        <div data-testid="shop-error" style={{ marginTop: 16, fontSize: 22, color: "#a8071a", background: "#fff1f0", padding: 16, borderRadius: 8 }}>
          <ExclamationCircleFilled /> {error}
        </div>
      )}

      {choices && (
        <div style={{ marginTop: 16 }} data-testid="shop-choices">
          {choices.map((m) => (
            <div key={m.document_id} style={{ display: "flex", alignItems: "center", gap: 16, padding: 16, border: "1px solid #d9d9d9", borderRadius: 10, marginBottom: 12, background: "#fff" }}>
              <div style={{ flex: 1 }}>
                <div style={{ fontSize: 24, fontWeight: 600 }}>
                  {m.number} <Tag style={{ fontSize: 16, padding: "2px 8px" }}>{m.doc_type_label}</Tag>
                </div>
                <div style={{ fontSize: 20 }}>{m.title}</div>
                {!m.latest && <div style={{ fontSize: 18, color: "#ad4e00" }}>尚未發行，請洽設計單位</div>}
                {m.verdict === "obsolete" && <div style={{ fontSize: 18, color: "#434343" }}>已作廢，請勿使用</div>}
              </div>
              <Button type="primary" disabled={!m.latest} style={{ height: 60, fontSize: BIG, padding: "0 28px" }} onClick={() => openMatch(m, "number")}>
                看圖
              </Button>
            </div>
          ))}
        </div>
      )}

      <Typography.Title level={3} style={{ marginTop: 28 }}>
        最近看過
        {settings.offline_limit > 0 && (
          <Typography.Text type="secondary" style={{ fontSize: 16, marginLeft: 12, fontWeight: 400 }}>
            最近 {settings.offline_limit} 份可離線開啟
          </Typography.Text>
        )}
      </Typography.Title>
      {cards.length === 0 ? (
        <Empty description={<span style={{ fontSize: 18 }}>{online ? "還沒有看過的圖面" : "離線中，沒有可用的快取圖面"}</span>} />
      ) : (
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(260px, 1fr))", gap: 16 }} data-testid="shop-recent">
          {cards.map((c) => (
            <button
              key={c.id}
              type="button"
              onClick={() => onOpen(`d=${c.id}&src=recent`)}
              style={{ textAlign: "left", border: "1px solid #d9d9d9", borderRadius: 10, padding: 12, background: "#fff", cursor: "pointer", minHeight: 120 }}
            >
              {c.thumb && online && (
                // eslint-disable-next-line @next/next/no-img-element
                <img src={c.thumb} alt="" style={{ width: "100%", height: 120, objectFit: "contain", background: "#fafafa", marginBottom: 8 }} onError={(e) => (e.currentTarget.style.display = "none")} />
              )}
              <div style={{ fontSize: 20, fontWeight: 600 }}>{c.number}</div>
              <div style={{ fontSize: 18 }}>{c.title}</div>
              <div style={{ fontSize: 15, color: "#888" }}>{c.sub}</div>
              <Space size={4} style={{ marginTop: 4 }}>
                {cachedIds.has(c.id) && (
                  <Tag color="blue" icon={<CloudDownloadOutlined />}>
                    離線可用
                  </Tag>
                )}
                {c.stale && <Tag color="red">已有新版</Tag>}
              </Space>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- 看圖

function DrawingView({ docId, versionId, source, old, from, online, settings }: {
  docId: number;
  versionId: number | null;
  source: string;
  old: string | null;
  from: string | null;
  online: boolean;
  settings: ShopSettings;
}) {
  const [doc, setDoc] = useState<ShopDoc | null>(null);
  const [offline, setOffline] = useState<shopCache.CachedDrawing | null>(null);
  const [pdf, setPdf] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [report, setReport] = useState<QrLookup | null>(null);
  const [reportErr, setReportErr] = useState("");

  useEffect(() => {
    let url: string | null = null;
    let gone = false;
    setDoc(null);
    setPdf(null);
    setOffline(null);
    setError("");
    const fromCache = async () => {
      const entry = shopCache.find(docId, versionId);
      if (!entry) {
        setError("目前離線，這份圖面沒有離線快取。");
        return;
      }
      const b = await shopCache.blob(entry);
      if (gone) return;
      setOffline(entry);
      setDoc(entry.doc);
      if (b) setPdf((url = URL.createObjectURL(b)));
      else setError("離線快取的檔案已被瀏覽器清除。");
    };
    (async () => {
      let d: ShopDoc;
      try {
        d = await api<ShopDoc>(`/api/shop/documents/${docId}${versionId ? `?v=${versionId}` : ""}`);
      } catch (e) {
        if (isNetworkError(e)) return fromCache();
        setError((e as Error).message);
        return;
      }
      if (gone) return;
      setDoc(d);
      const v = d.selected;
      if (!v) return;
      api("/api/shop/views", { method: "POST", json: { document_id: d.document_id, version_id: v.id, source } }).catch(() => undefined);
      if (!v.pdf_url) return;
      try {
        const res = await fetch(v.pdf_url, { credentials: "same-origin" });
        if (!res.ok) throw new ApiError(res.status, (await res.json().catch(() => null))?.detail || `無法開啟圖面（${res.status}）`);
        const b = await res.blob();
        if (gone) return;
        setPdf((url = URL.createObjectURL(b)));
        shopCache.put(d, b, settings.offline_limit);
      } catch (e) {
        if (isNetworkError(e)) return fromCache();
        setError((e as Error).message);
      }
    })();
    return () => {
      gone = true;
      if (url) URL.revokeObjectURL(url);
    };
  }, [docId, versionId, source, settings.offline_limit]);

  async function openReport() {
    if (!doc?.selected) return;
    setReportErr("");
    try {
      const q = await api<QrLookup>(`/api/qr/${encodeURIComponent(doc.selected.qr_token)}`);
      if (!q.report_enabled) return setReportErr("系統目前沒有開放現場回報，請洽管理員。");
      setReport(q);
    } catch (e) {
      setReportErr(isNetworkError(e) ? "離線時不能送出回報，請連線後再試。" : (e as Error).message);
    }
  }

  const back = () => (from ? go(`/shop?m=${encodeURIComponent(from)}`) : go("/shop"));
  const sel = doc?.selected ?? null;
  const latest = doc?.latest ?? null;

  let banner: React.ReactNode = null;
  if (doc) {
    if (offline) {
      banner = offline.stale ? (
        <Banner color="#a8071a" bg="#fff1f0" icon={<CloseCircleFilled />}>
          離線快取 {offline.revision} 版已有新版，請連線後重新開啟
        </Banner>
      ) : (
        <Banner color="#434343" bg="#f0f0f0" icon={<DisconnectOutlined />}>
          離線快取 {offline.revision} 版（{dayjs(offline.cached_at).format("YYYY-MM-DD HH:mm")} 下載），可能不是最新
        </Banner>
      );
    } else if (doc.verdict === "obsolete") {
      banner = (
        <Banner color="#434343" bg="#f5f5f5" icon={<StopOutlined />}>
          已作廢，請勿使用
        </Banner>
      );
    } else if (sel && latest && sel.id !== latest.id) {
      banner =
        source === "machine" ? (
          <Banner color="#ad4e00" bg="#fff7e6" icon={<WarningFilled />}>
            此機台組態 {sel.revision} 版（目前最新 {latest.revision} 版）：維修請照機台實際組態
          </Banner>
        ) : (
          <Banner color="#a8071a" bg="#fff1f0" icon={<CloseCircleFilled />}>
            <Space wrap>
              這是舊版 {sel.revision} 版，最新是 {latest.revision} 版
              <Button size="large" danger onClick={() => go(`/shop?d=${docId}&src=${source}`)}>
                改看最新版
              </Button>
            </Space>
          </Banner>
        );
    } else if (sel) {
      banner = (
        <Banner color="#237804" bg="#f6ffed" icon={<CheckCircleFilled />}>
          最新發行版 {sel.revision} 版
          {old && <div style={{ fontSize: 18, color: "#a8071a" }}>你掃描的是 {old} 版，已有新版；下方是最新版，手上的舊圖請勿使用。</div>}
        </Banner>
      );
    }
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "calc(100dvh - 64px)" }}>
      {banner}
      {doc && (
        <div style={{ padding: "8px 16px", background: "#fff", borderBottom: "1px solid #f0f0f0" }}>
          <span style={{ fontSize: 24, fontWeight: 700 }} data-testid="shop-doc-number">
            {sel?.full_number || doc.number}
          </span>
          <span style={{ fontSize: 22, marginLeft: 12 }}>{doc.title}</span>
          <Tag style={{ marginLeft: 12, fontSize: 15 }}>{doc.doc_type_label}</Tag>
          {doc.changes.length > 0 && !offline && (
            <div style={{ fontSize: 17, color: "#ad4e00" }}>
              <ExclamationCircleFilled /> 設計變更進行中：{doc.changes.map((c) => `${c.label} ${c.number}`).join("、")}
            </div>
          )}
        </div>
      )}
      <div style={{ flex: 1, background: "#525659", position: "relative" }}>
        {error ? (
          <Result status="warning" title={<span style={{ color: "#fff" }}>{error}</span>} />
        ) : !doc ? (
          <Spin size="large" style={{ position: "absolute", top: "40%", left: "50%" }} />
        ) : !sel ? (
          <Result status="info" title={<span style={{ color: "#fff" }}>這份文件尚未發行，請洽設計單位</span>} />
        ) : !sel.pdf_url && !offline ? (
          <Result
            status="info"
            title={<span style={{ color: "#fff" }}>這份文件沒有 PDF 可看（{sel.ext.toUpperCase()}）</span>}
            subTitle={<span style={{ color: "#ddd" }}>請看同圖號的 2D 工程圖，或在電腦上開啟 3D 模型。</span>}
          />
        ) : pdf ? (
          <iframe data-testid="shop-pdf" src={pdf} title={sel.filename} style={{ width: "100%", height: "100%", border: 0, display: "block" }} />
        ) : (
          <Spin size="large" tip="下載圖面中…" style={{ position: "absolute", top: "40%", left: "50%" }} />
        )}
      </div>
      <div style={{ display: "flex", gap: 12, padding: 12, background: "#fff", borderTop: "1px solid #f0f0f0" }}>
        <Button icon={<ArrowLeftOutlined />} style={{ height: 64, fontSize: BIG, flex: 1 }} onClick={back}>
          返回
        </Button>
        <Button icon={<ExpandOutlined />} disabled={!pdf} style={{ height: 64, fontSize: BIG, flex: 1 }} onClick={() => pdf && window.open(pdf, "_blank")}>
          全螢幕
        </Button>
        <Button danger icon={<NotificationOutlined />} disabled={!sel || !!offline || !online} style={{ height: 64, fontSize: BIG, flex: 1 }} onClick={openReport}>
          現場回報
        </Button>
      </div>
      {reportErr && <div style={{ padding: "0 16px 12px", fontSize: 18, color: "#a8071a", background: "#fff" }}>{reportErr}</div>}
      <Drawer open={!!report} onClose={() => setReport(null)} width="min(640px, 100vw)" title="現場回報" destroyOnClose>
        {report && sel && <FieldReportForm token={sel.qr_token} data={report} onCancel={() => setReport(null)} />}
      </Drawer>
    </div>
  );
}

// ---------------------------------------------------------------- 機台

function MachineView({ serial, online }: { serial: string; online: boolean }) {
  const [m, setM] = useState<ShopMachine | null>(null);
  const [error, setError] = useState("");
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [asm, setAsm] = useState<MachineAssemblyStatus | null>(null);
  const [starting, setStarting] = useState<string | null>(null);
  const [asmErr, setAsmErr] = useState("");
  const [svc, setSvc] = useState<ServiceMachineView | null>(null);
  const [prec, setPrec] = useState<MachinePrecision | null>(null);

  useEffect(() => {
    api<ServiceMachineView>(`/api/service/machines/${encodeURIComponent(serial)}`)
      .then(setSvc)
      .catch(() => setSvc(null));
  }, [serial, online]);

  useEffect(() => {
    setM(null);
    setError("");
    api<ShopMachine>(`/api/shop/machines/${encodeURIComponent(serial)}`)
      .then(setM)
      .catch((e) => setError(isNetworkError(e) ? "目前離線，機台資料需要連線才能查詢。" : e.message));
    api<MachineAssemblyStatus>(`/api/assembly/machines/${encodeURIComponent(serial)}`)
      .then(setAsm)
      .catch(() => setAsm(null));
  }, [serial, online]);

  useEffect(() => {
    if (!m?.id) return;
    api<MachinePrecision>(`/api/machines/${m.id}/precision-tests`)
      .then(setPrec)
      .catch(() => setPrec(null));
  }, [m?.id, online]);

  async function openPrecision() {
    const cur = prec?.tests.find((x) => x.status !== "cancelled");
    if (cur) return go(`/shop?pt=${cur.id}`);
    try {
      const t = await api<{ id: number }>(`/api/machines/${m!.id}/precision-tests`, { method: "POST" });
      go(`/shop?pt=${t.id}`);
    } catch (e) {
      setAsmErr((e as Error).message);
    }
  }

  async function startAssembly(docId: number, kind: WiKind = "assembly") {
    const existing = asm?.items.find((x) => x.document.id === docId && x.kind === kind)?.record;
    if (existing) return go(`/shop?r=${existing.id}`);
    setStarting(`${docId}-${kind}`);
    setAsmErr("");
    try {
      const r = await api<AssemblyRecord>("/api/assembly/records", { method: "POST", json: { serial, document_id: docId, kind } });
      go(`/shop?r=${r.id}`);
    } catch (e) {
      setAsmErr(isNetworkError(e) ? "目前離線，組裝紀錄需要連線才能填寫。" : (e as Error).message);
    } finally {
      setStarting(null);
    }
  }
  const wiDocs = new Set((asm?.items ?? []).filter((x) => x.wi && x.kind === "assembly").map((x) => x.document.id));

  if (error) return <Result status="warning" title={<span style={{ fontSize: 24 }}>{error}</span>} extra={<Button size="large" onClick={() => go("/shop")}>返回</Button>} />;
  if (!m) return <Spin size="large" style={{ display: "block", marginTop: 80 }} />;

  // 預設展開第一層；點組立展開下一層
  const visible = m.rows.filter((r) => {
    if (r.level <= 1) return true;
    const parts = r.path.split(".");
    for (let i = 1; i < parts.length; i++) if (!open.has(parts.slice(0, i).join("."))) return false;
    return true;
  });
  const hasKids = (r: (typeof m.rows)[number]) => m.rows.some((x) => x.level === r.level + 1 && x.path.startsWith(`${r.path}.`));

  return (
    <div style={{ padding: 20, maxWidth: 1200, margin: "0 auto" }} data-testid="shop-machine">
      <Button icon={<ArrowLeftOutlined />} style={{ height: 56, fontSize: 18, marginBottom: 12 }} onClick={() => go("/shop")}>
        返回
      </Button>
      <div style={{ background: "#fff", borderRadius: 10, padding: 16, border: "1px solid #f0f0f0" }}>
        <div style={{ fontSize: 28, fontWeight: 700 }}>
          機台 {m.serial} <Tag style={{ fontSize: 16, padding: "2px 8px" }}>{m.status_label}</Tag>
        </div>
        <div style={{ fontSize: 20 }}>
          {m.model.number} {m.model.title}
          {m.customer && `・${m.customer}`}
          {m.shipped_on && `・出貨 ${m.shipped_on}`}
        </div>
        {m.options_label && <div style={{ fontSize: 18 }}>選配：{m.options_label}</div>}
        <div style={{ fontSize: 17, color: m.basis === "frozen" ? "#595959" : "#ad4e00" }}>
          {m.basis === "frozen"
            ? `出貨組態（${dayjs(m.config_frozen_at).format("YYYY-MM-DD")} 凍結）：圖面版次照這台機台實際裝的版次`
            : "尚未凍結組態：顯示目前最新發行版"}
          {m.lag_count > 0 && `；${m.lag_count} 項已有新版`}
        </div>
      </div>
      {asm && asm.items.length > 0 && (
        <div style={{ marginTop: 16, background: "#fff", borderRadius: 10, padding: 16, border: "1px solid #f0f0f0" }} data-testid="shop-assembly">
          <div style={{ fontSize: 24, fontWeight: 700, marginBottom: 8 }}>
            組裝與出廠檢驗
            <span style={{ fontSize: 17, fontWeight: 400, color: asm.missing ? "#ad4e00" : "#237804", marginLeft: 12 }}>
              {asm.missing ? `還有 ${asm.missing} 份未完成` : "全部完成"}
            </span>
          </div>
          {asmErr && <div style={{ fontSize: 18, color: "#a8071a", marginBottom: 8 }}>{asmErr}</div>}
          {asm.items.map((x) => (
            <div key={`${x.document.id}-${x.kind}`} data-testid="shop-assembly-item" style={{ display: "flex", alignItems: "center", gap: 12, padding: "10px 0", borderTop: "1px solid #f0f0f0" }}>
              <div style={{ flex: 1 }}>
                <div style={{ fontSize: 20, fontWeight: 600 }}>
                  <Tag color={x.kind === "final_test" ? "purple" : "blue"} style={{ fontSize: 15, marginRight: 8 }}>
                    {x.kind_label}
                  </Tag>
                  {x.document.full_number} {x.document.title}
                  <Tag color={ASSEMBLY_STATE[x.state].color} style={{ marginLeft: 8, fontSize: 15 }}>
                    {ASSEMBLY_STATE[x.state].label}
                  </Tag>
                </div>
                <div style={{ fontSize: 16, color: "#888" }}>
                  {x.wi ? `${x.wi.number} 第 ${x.wi.rev} 版・${x.wi.step_count} 步` : "指導書已不在使用中"}
                  {x.record && `・進度 ${x.record.done}/${x.record.step_total}`}
                  {x.record?.fail ? `・NG ${x.record.fail}` : ""}
                </div>
              </div>
              <Button
                type={x.state === "not_started" || x.state === "in_progress" ? "primary" : "default"}
                disabled={!online || (!x.record && !x.wi)}
                loading={starting === `${x.document.id}-${x.kind}`}
                style={{ height: 56, fontSize: 19, padding: "0 22px" }}
                onClick={() => startAssembly(x.document.id, x.kind)}
              >
                {x.state === "not_started" ? "開始" : x.state === "in_progress" ? "繼續" : "查看"}
              </Button>
            </div>
          ))}
        </div>
      )}
      {prec && (prec.has_template || prec.tests.length > 0) && (
        <div style={{ marginTop: 16, background: "#fff", borderRadius: 10, padding: 16, border: "1px solid #f0f0f0", display: "flex", alignItems: "center", gap: 12 }} data-testid="shop-precision-entry">
          <div style={{ flex: 1 }}>
            <div style={{ fontSize: 24, fontWeight: 700 }}>出貨精度檢驗</div>
            <div style={{ fontSize: 17, color: "#888" }}>
              {(() => {
                const cur = prec.tests.find((x) => x.status !== "cancelled");
                return cur ? `${cur.number}・${cur.status_label}・進度 ${cur.progress.done}/${cur.progress.total}${cur.progress.fail ? `・NG ${cur.progress.fail}` : ""}` : "還沒有檢驗單";
              })()}
            </div>
          </div>
          <Button type="primary" disabled={!online} style={{ height: 56, fontSize: 19, padding: "0 22px" }} onClick={openPrecision} data-testid="shop-precision-open">
            {prec.tests.some((x) => x.status !== "cancelled") ? "開啟" : "開始檢驗"}
          </Button>
        </div>
      )}
      {online && m.id ? (
        <div style={{ marginTop: 16 }}>
          <MachineParams machineId={m.id} tablet />
        </div>
      ) : null}
      {svc && svc.orders.some((o) => o.status === "open" || o.status === "in_progress") && (
        <div style={{ marginTop: 16, background: "#fff", borderRadius: 10, padding: 16, border: "1px solid #f0f0f0" }} data-testid="shop-service">
          <div style={{ fontSize: 24, fontWeight: 700, marginBottom: 8 }}>
            服務工單
            <Tag color={svc.warranty.state === "active" || svc.warranty.state === "expiring" ? "green" : "default"} style={{ fontSize: 15, marginLeft: 12 }}>
              {svc.warranty.state_label}
              {svc.warranty.end ? ` 到 ${svc.warranty.end}` : ""}
            </Tag>
          </div>
          {svc.orders
            .filter((o) => o.status === "open" || o.status === "in_progress")
            .map((o) => (
              <div key={o.id} data-testid="shop-service-item" style={{ display: "flex", alignItems: "center", gap: 12, padding: "10px 0", borderTop: "1px solid #f0f0f0" }}>
                <div style={{ flex: 1 }}>
                  <div style={{ fontSize: 20, fontWeight: 600 }}>
                    <Tag style={{ fontSize: 15, marginRight: 8 }}>{o.type_label}</Tag>
                    {o.number}
                    <Tag color={SERVICE_STATUS[o.status].color} style={{ marginLeft: 8, fontSize: 15 }}>
                      {o.status_label}
                    </Tag>
                  </div>
                  <div style={{ fontSize: 16, color: "#888" }}>
                    {o.problem.slice(0, 80)}
                    {o.assignee && `・${o.assignee.name}`}
                  </div>
                </div>
                <Button type="primary" disabled={!online} style={{ height: 56, fontSize: 19, padding: "0 22px" }} onClick={() => go(`/shop?so=${o.id}`)}>
                  {o.status === "open" ? "開始" : "繼續"}
                </Button>
              </div>
            ))}
        </div>
      )}
      <div style={{ marginTop: 16 }}>
        {visible.map((r, i) => {
          const kids = hasKids(r);
          const expanded = open.has(r.path);
          return (
            <div
              key={`${r.path}-${i}`}
              data-testid="shop-machine-row"
              style={{ display: "flex", alignItems: "center", gap: 12, padding: "10px 12px", marginLeft: r.level * 28, background: "#fff", border: "1px solid #f0f0f0", borderRadius: 8, marginBottom: 8 }}
            >
              {kids ? (
                <Button
                  style={{ width: 52, height: 52, fontSize: 22 }}
                  aria-label={expanded ? "收合" : "展開"}
                  onClick={() => setOpen((s) => {
                    const n = new Set(s);
                    if (n.has(r.path)) n.delete(r.path);
                    else n.add(r.path);
                    return n;
                  })}
                >
                  {expanded ? "−" : "+"}
                </Button>
              ) : (
                <span style={{ width: 52 }} />
              )}
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ fontSize: 21, fontWeight: 600 }}>
                  {r.number}
                  {r.lag && (
                    <Tag color="orange" style={{ marginLeft: 8, fontSize: 15 }}>
                      最新 {r.current_revision} 版
                    </Tag>
                  )}
                  {r.obsolete && (
                    <Tag style={{ marginLeft: 8, fontSize: 15 }}>已作廢</Tag>
                  )}
                </div>
                <div style={{ fontSize: 18 }}>
                  {r.name}
                  <span style={{ color: "#888", marginLeft: 8 }}>
                    × {r.total_quantity} {r.unit}
                  </span>
                </div>
              </div>
              {r.document_id && wiDocs.has(r.document_id) && (
                <Button style={{ height: 56, fontSize: 19, padding: "0 18px" }} disabled={!online} onClick={() => startAssembly(r.document_id!)}>
                  組裝
                </Button>
              )}
              {r.version ? (
                <Button
                  type="primary"
                  style={{ height: 56, fontSize: 19, padding: "0 22px" }}
                  onClick={() => go(`/shop?d=${r.document_id}&v=${r.version!.id}&src=machine&from=${encodeURIComponent(m.serial)}`)}
                >
                  看圖
                </Button>
              ) : (
                <span style={{ fontSize: 16, color: "#999", minWidth: 80, textAlign: "right" }}>{r.kind === "part" ? "外購件" : r.document_id ? "未發行" : ""}</span>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- 組裝作業（P75）

const OKNG = {
  pass: { label: "OK", color: "#237804", bg: "#f6ffed" },
  fail: { label: "NG", color: "#a8071a", bg: "#fff1f0" },
  na: { label: "不適用", color: "#595959", bg: "#f5f5f5" },
};

function ResultBadge({ result }: { result: "pass" | "fail" | "na" | "" | null }) {
  if (!result) return null;
  const x = OKNG[result];
  return (
    <span data-testid="asm-result" style={{ fontSize: 26, fontWeight: 800, color: x.color, background: x.bg, border: `2px solid ${x.color}`, borderRadius: 8, padding: "2px 14px" }}>
      {x.label}
    </span>
  );
}

let SHOP_ADMIN = false; // 量具無效時是否可以特准（登入者是管理員）

function CheckCard({ recordId, seq, c, disabled, onSaved }: {
  recordId: number;
  seq: number;
  c: AssemblyCheck;
  disabled: boolean;
  onSaved: (r: AssemblyRecord) => void;
}) {
  const e = c.entry;
  const numeric = c.kind === "torque" || c.kind === "measure";
  const [value, setValue] = useState(e?.value != null ? String(e.value) : "");
  const [text, setText] = useState(e?.text ?? "");
  const [note, setNote] = useState(e?.note ?? "");
  const [pick, setPick] = useState<"pass" | "fail" | "na" | "">(c.kind === "check" ? e?.result ?? "" : "");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [gauge, setGauge] = useState<number | null>(e?.gauge_id ?? null);
  const withOverride = useGaugeOverride(SHOP_ADMIN);
  const file = useRef<HTMLInputElement | null>(null);

  const num = value.trim() === "" ? null : Number(value.replace(",", "."));
  const predicted = numeric ? wiJudge(c, num) : c.kind === "check" ? pick || null : null;
  const needNote = predicted === "fail";
  const dirty =
    (numeric ? num !== (e?.value ?? null) || gauge !== (e?.gauge_id ?? null) : c.kind === "text" ? text.trim() !== (e?.text ?? "") : pick !== (e?.result ?? ""));
  const noteDirty = note.trim() !== (e?.note ?? "");

  async function openPreload() {
    setBusy(true);
    setErr("");
    try {
      const path = c.kind === "clamp" || c.kind === "lube" ? c.kind : "preload";
      const p = await api<{ id: number }>(`/api/assembly/records/${recordId}/steps/${seq}/${path}?key=${encodeURIComponent(c.key)}`, { method: "POST" });
      go(c.kind === "clamp" ? `/shop?ct=${p.id}` : c.kind === "lube" ? `/shop?lb=${p.id}` : `/shop?pl=${p.id}`);
    } catch (x) {
      setErr(isNetworkError(x) ? "連線中斷，請連線後再按一次。" : (x as Error).message);
      setBusy(false);
    }
  }

  async function save(result?: "pass" | "fail" | "na") {
    setBusy(true);
    setErr("");
    try {
      const body = { step_seq: seq, key: c.key, value: numeric ? num : null, text, result: result ?? pick, note, ...(numeric ? { gauge_id: gauge } : {}) };
      onSaved(
        await withOverride((reason) =>
          api<AssemblyRecord>(`/api/assembly/records/${recordId}/entries`, { method: "POST", json: reason ? { ...body, override_reason: reason } : body }),
        ),
      );
    } catch (x) {
      setErr(isNetworkError(x) ? "連線中斷，沒有儲存，請連線後再按一次。" : (x as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function upload(f: File) {
    setBusy(true);
    setErr("");
    const fd = new FormData();
    fd.append("step_seq", String(seq));
    fd.append("key", c.key);
    fd.append("file", f);
    try {
      onSaved(await api<AssemblyRecord>(`/api/assembly/records/${recordId}/photos`, { method: "POST", body: fd }));
    } catch (x) {
      setErr(isNetworkError(x) ? "連線中斷，照片沒有上傳。" : (x as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div data-testid="asm-check" style={{ background: "#fff", border: `2px solid ${e?.result === "fail" ? "#ff4d4f" : e?.result ? "#95de64" : "#e8e8e8"}`, borderRadius: 12, padding: 16, marginBottom: 12 }}>
      <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
        <div style={{ flex: 1, minWidth: 220 }}>
          <div style={{ fontSize: 22, fontWeight: 700 }}>
            <SpecialTag mark={c.special} style={{ fontSize: 16, padding: "2px 8px", verticalAlign: "middle" }} />
            {c.label}
            {c.required && <span style={{ color: "#ff4d4f", marginLeft: 6 }}>*</span>}
          </div>
          <div style={{ fontSize: 18, color: "#595959" }}>
            {c.kind_label}
            {c.spec && <span data-testid="asm-spec">・規格 {c.spec}</span>}
          </div>
        </div>
        <ResultBadge result={e?.result ?? null} />
      </div>
      <div style={{ display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap", marginTop: 12 }}>
        {numeric && (
          <>
            <Input
              data-testid="asm-value"
              inputMode="decimal"
              size="large"
              value={value}
              disabled={disabled || busy}
              onChange={(x) => setValue(x.target.value)}
              onPressEnter={() => num != null && !needNote && save()}
              suffix={<span style={{ fontSize: 20 }}>{c.unit}</span>}
              style={{ width: 240, height: 64, fontSize: 30, fontWeight: 600, borderColor: predicted === "fail" ? "#ff4d4f" : predicted === "pass" ? "#52c41a" : undefined }}
              placeholder="輸入實測值"
            />
            <GaugeSelect value={gauge} onChange={(id) => setGauge(id)} size="large" disabled={disabled || busy} style={{ width: 260 }} testid="asm-gauge" />
            {predicted && dirty && <ResultBadge result={predicted} />}
          </>
        )}
        {c.kind === "preload" && (
          <>
            <Button type="primary" disabled={busy} onClick={openPreload} style={{ height: 64, fontSize: 22, fontWeight: 700 }} data-testid="asm-preload">
              {e?.result ? "查看預壓調整紀錄" : "開啟預壓調整"}
            </Button>
            {e?.text ? <span style={{ fontSize: 18 }} data-testid="asm-preload-text">{e.text}</span> : <span style={{ fontSize: 17, color: "#ad4e00" }}>預壓調整紀錄接受後自動填入</span>}
          </>
        )}
        {c.kind === "clamp" && (
          <>
            <Button type="primary" disabled={busy} onClick={openPreload} style={{ height: 64, fontSize: 22, fontWeight: 700 }} data-testid="asm-clamp">
              {e?.result ? "查看夾緊測試" : "開啟夾緊測試"}
            </Button>
            {e?.text ? <span style={{ fontSize: 18 }} data-testid="asm-clamp-text">{e.text}</span> : <span style={{ fontSize: 17, color: "#ad4e00" }}>夾緊測試單接受後自動填入</span>}
          </>
        )}
        {c.kind === "lube" && (
          <>
            <Button type="primary" disabled={busy} onClick={openPreload} style={{ height: 64, fontSize: 22, fontWeight: 700 }} data-testid="asm-lube">
              {e?.result ? "查看加注紀錄" : "開啟加注紀錄"}
            </Button>
            {e?.text ? <span style={{ fontSize: 18 }} data-testid="asm-lube-text">{e.text}</span> : <span style={{ fontSize: 17, color: "#ad4e00" }}>加注紀錄接受後自動填入</span>}
          </>
        )}
        {c.kind === "text" && (
          <Input size="large" data-testid="asm-text" value={text} disabled={disabled || busy} onChange={(x) => setText(x.target.value)} style={{ width: 360, height: 64, fontSize: 24 }} placeholder="輸入內容" />
        )}
        {c.kind === "check" && (
          <>
            <Button data-testid="asm-ok" disabled={disabled || busy} onClick={() => (setPick("pass"), save("pass"))} style={{ height: 64, minWidth: 120, fontSize: 24, fontWeight: 700, color: "#237804", borderColor: "#52c41a", background: pick === "pass" ? "#d9f7be" : undefined }}>
              OK
            </Button>
            <Button data-testid="asm-ng" disabled={disabled || busy} onClick={() => setPick("fail")} style={{ height: 64, minWidth: 120, fontSize: 24, fontWeight: 700, color: "#a8071a", borderColor: "#ff4d4f", background: pick === "fail" ? "#ffccc7" : undefined }}>
              NG
            </Button>
          </>
        )}
        {c.photo && (
          <>
            <input
              ref={file}
              type="file"
              accept="image/*"
              capture="environment"
              data-testid="asm-photo-input"
              style={{ display: "none" }}
              onChange={(x) => {
                const f = x.target.files?.[0];
                if (f) upload(f);
                x.target.value = "";
              }}
            />
            <Button icon={<CameraOutlined />} disabled={disabled || busy} onClick={() => file.current?.click()} style={{ height: 64, fontSize: 20 }} data-testid="asm-photo">
              {e?.photo_url ? "重拍" : "拍照"}
            </Button>
            {e?.photo_url && (
              // eslint-disable-next-line @next/next/no-img-element
              <img src={e.photo_url} alt="" style={{ height: 64, borderRadius: 6, border: "1px solid #d9d9d9" }} data-testid="asm-photo-thumb" />
            )}
            {!e?.photo_url && <span style={{ fontSize: 17, color: "#ad4e00" }}>需要拍照</span>}
          </>
        )}
      </div>
      {(needNote || note || e?.result === "fail") && (
        <Input.TextArea
          data-testid="asm-note"
          disabled={disabled || busy}
          value={note}
          onChange={(x) => setNote(x.target.value)}
          placeholder="NG 請說明狀況與處理方式（必填）"
          style={{ marginTop: 12, fontSize: 20 }}
          autoSize={{ minRows: 2 }}
        />
      )}
      {c.kind !== "preload" && c.kind !== "clamp" && c.kind !== "lube" && (c.kind !== "check" || pick === "fail") && (dirty || noteDirty) && (
        <Button
          type="primary"
          data-testid="asm-save"
          loading={busy}
          disabled={disabled || (numeric && num == null) || (needNote && !note.trim()) || (numeric && num != null && Number.isNaN(num))}
          onClick={() => save()}
          style={{ marginTop: 12, height: 56, fontSize: 20, padding: "0 28px" }}
        >
          記錄
        </Button>
      )}
      {e && (
        <div style={{ fontSize: 15, color: "#888", marginTop: 8 }}>
          {e.by} {e.at ? dayjs(e.at).format("MM/DD HH:mm") : ""} 記錄
          {e.value != null && `：${e.value} ${c.unit}`}
          {e.text && `：${e.text}`}
        </div>
      )}
      {err && <div style={{ fontSize: 18, color: "#a8071a", marginTop: 8 }}>{err}</div>}
    </div>
  );
}

function AssemblyView({ recordId, stepSeq, online }: { recordId: number; stepSeq: number | null; online: boolean }) {
  const [rec, setRec] = useState<AssemblyRecord | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [deviation, setDeviation] = useState("");

  useEffect(() => {
    setError("");
    api<AssemblyRecord>(`/api/assembly/records/${recordId}`)
      .then(setRec)
      .catch((e) => setError(isNetworkError(e) ? "目前離線，組裝紀錄需要連線才能填寫。" : e.message));
  }, [recordId, online]);

  if (error) return <Result status="warning" title={<span style={{ fontSize: 24 }}>{error}</span>} extra={<Button size="large" onClick={() => go("/shop")}>返回</Button>} />;
  if (!rec) return <Spin size="large" style={{ display: "block", marginTop: 80 }} />;

  const steps = rec.steps;
  const firstOpen = steps.find((s) => !s.done)?.seq ?? null;
  const summary = stepSeq === 0 || (stepSeq == null && firstOpen == null);
  const step = summary ? null : steps.find((s) => s.seq === (stepSeq ?? firstOpen)) ?? steps[0];
  const idx = step ? steps.indexOf(step) : steps.length;
  const locked = rec.status !== "in_progress" || !online;
  const to = (seq: number) => go(`/shop?r=${rec.id}&s=${seq}`);
  const saved = (r: AssemblyRecord) => {
    setRec(r);
    setMsg("");
  };

  async function finish() {
    if (!step) return;
    setBusy(true);
    setMsg("");
    try {
      const r = await api<AssemblyRecord>(`/api/assembly/records/${rec!.id}/steps/${step.seq}/done`, { method: "POST" });
      setRec(r);
      const next = r.steps.find((s) => s.seq > step.seq && !s.done) ?? r.steps.find((s) => !s.done);
      go(next ? `/shop?r=${r.id}&s=${next.seq}` : `/shop?r=${r.id}&s=0`);
    } catch (e) {
      setMsg(isNetworkError(e) ? "連線中斷，請連線後再按一次。" : (e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function complete() {
    setBusy(true);
    setMsg("");
    try {
      setRec(await api<AssemblyRecord>(`/api/assembly/records/${rec!.id}/complete`, { method: "POST", json: { deviation_note: deviation } }));
    } catch (e) {
      setMsg(isNetworkError(e) ? "連線中斷，請連線後再按一次。" : (e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={{ padding: 16, maxWidth: 1200, margin: "0 auto" }} data-testid="shop-asm">
      <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
        <Button icon={<ArrowLeftOutlined />} style={{ height: 56, fontSize: 18 }} onClick={() => go(rec.service_order_id ? `/shop?so=${rec.service_order_id}` : `/shop?m=${encodeURIComponent(rec.machine.serial)}`)}>
          {rec.service_order_id ? "服務工單" : "機台"}
        </Button>
        <div style={{ flex: 1 }}>
          <div style={{ fontSize: 24, fontWeight: 700 }}>
            {rec.document.full_number} {rec.document.title}
          </div>
          <div style={{ fontSize: 17, color: "#595959" }}>
            機台 {rec.machine.serial}・{rec.number}・{rec.wi.number} 第 {rec.wi.rev} 版
          </div>
        </div>
        <Progress type="circle" size={64} percent={Math.round((100 * rec.done) / Math.max(1, rec.step_total))} format={() => `${rec.done}/${rec.step_total}`} />
      </div>
      {!online && (
        <Banner color="#434343" bg="#f0f0f0" icon={<DisconnectOutlined />}>
          離線中：組裝紀錄要連線才能填寫，避免資料遺失
        </Banner>
      )}
      {rec.status === "completed" && (
        <Banner color="#237804" bg="#f6ffed" icon={<CheckCircleFilled />}>
          組裝紀錄已完成（{rec.completed_by} {dayjs(rec.completed_at).format("MM/DD HH:mm")}）{rec.deviation && `・特採放行：${rec.deviation_note}`}
        </Banner>
      )}
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", margin: "12px 0" }} data-testid="asm-steps">
        {steps.map((s) => {
          const fail = s.checks.some((c) => c.entry?.result === "fail");
          const cur = step?.seq === s.seq;
          return (
            <button
              key={s.seq}
              type="button"
              onClick={() => to(s.seq)}
              style={{
                width: 56,
                height: 56,
                borderRadius: 28,
                fontSize: 22,
                fontWeight: 700,
                cursor: "pointer",
                border: cur ? "3px solid var(--cp-orange)" : "1px solid #d9d9d9",
                color: s.done ? "#fff" : "#262626",
                background: s.done ? (fail ? "#ff4d4f" : "#52c41a") : "#fff",
              }}
              aria-label={`步驟 ${s.seq}`}
            >
              {s.seq}
            </button>
          );
        })}
        <button
          type="button"
          onClick={() => go(`/shop?r=${rec.id}&s=0`)}
          style={{ height: 56, borderRadius: 28, fontSize: 18, padding: "0 18px", cursor: "pointer", border: summary ? "3px solid var(--cp-orange)" : "1px solid #d9d9d9", background: "#fff" }}
        >
          摘要
        </button>
      </div>

      {step ? (
        <>
          <div style={{ background: "#fff", borderRadius: 12, padding: 16, border: "1px solid #f0f0f0", marginBottom: 12 }}>
            <div style={{ fontSize: 28, fontWeight: 800 }} data-testid="asm-step-title">
              步驟 {step.seq}／{steps.length}　{step.title}
            </div>
            {step.caution && (
              <div style={{ background: "#fff1f0", color: "#a8071a", border: "2px solid #ff4d4f", borderRadius: 8, padding: 12, fontSize: 22, fontWeight: 700, margin: "12px 0" }}>
                <WarningFilled /> {step.caution}
              </div>
            )}
            <div style={{ display: "flex", gap: 16, flexWrap: "wrap" }}>
              {step.image_url && (
                // eslint-disable-next-line @next/next/no-img-element
                <img src={step.image_url} alt={step.title} style={{ maxWidth: "min(560px, 100%)", maxHeight: 420, objectFit: "contain", borderRadius: 8, background: "#fafafa" }} />
              )}
              <div style={{ flex: 1, minWidth: 280, fontSize: 21 }}>
                {step.body && <div style={{ whiteSpace: "pre-wrap", marginBottom: 8 }}>{step.body}</div>}
                {step.tools && <div><b>工具／治具：</b>{step.tools}</div>}
                {(step.bom_items ?? []).length > 0 && (
                  <div data-testid="asm-step-items">
                    <b>零件：</b>
                    {step.bom_items.map((x) => `${x.find_no ? x.find_no + " " : ""}${x.name || x.number} × ${x.qty}`).join("；")}
                  </div>
                )}
                {step.parts && <div><b>{(step.bom_items ?? []).length ? "其他零件" : "零件"}：</b>{step.parts}</div>}
                {(step.fasteners ?? []).length > 0 && (
                  <div data-testid="asm-step-fasteners">
                    <b>螺絲：</b>
                    {step.fasteners.map((f) => `${f.size} ${f.grade} × ${f.qty}${f.torque != null ? `　${f.torque} N·m` : ""}${f.note ? `（${f.note}）` : ""}`).join("；")}
                  </div>
                )}
                <div style={{ marginTop: 8 }}>
                  <Step3DButton model={rec.model} view={step.view3d ?? null} title={`步驟 ${step.seq}　${step.title}`} />
                </div>
              </div>
            </div>
          </div>
          {step.checks.map((c) => (
            <CheckCard key={`${rec.id}-${step.seq}-${c.key}-${c.entry?.at ?? ""}`} recordId={rec.id} seq={step.seq} c={c} disabled={locked} onSaved={saved} />
          ))}
          {step.done && (
            <div style={{ fontSize: 18, color: "#237804", marginBottom: 8 }} data-testid="asm-step-done">
              <CheckCircleFilled /> {step.done.by} {dayjs(step.done.at).format("MM/DD HH:mm")} 完成這一步
            </div>
          )}
          {msg && <div style={{ fontSize: 20, color: "#a8071a", marginBottom: 8 }} data-testid="asm-msg">{msg}</div>}
          <div style={{ display: "flex", gap: 12, marginTop: 8 }}>
            <Button style={{ height: 64, fontSize: BIG, flex: 1 }} disabled={idx === 0} onClick={() => to(steps[idx - 1].seq)}>
              上一步
            </Button>
            {step.done ? (
              <Button style={{ height: 64, fontSize: BIG, flex: 2 }} onClick={() => (idx + 1 < steps.length ? to(steps[idx + 1].seq) : go(`/shop?r=${rec.id}&s=0`))}>
                下一步
              </Button>
            ) : (
              <Button type="primary" style={{ height: 64, fontSize: 22, flex: 2 }} loading={busy} disabled={locked} onClick={finish} data-testid="asm-finish-step">
                完成這一步
              </Button>
            )}
          </div>
        </>
      ) : (
        <div style={{ background: "#fff", borderRadius: 12, padding: 16, border: "1px solid #f0f0f0" }} data-testid="asm-summary">
          <div style={{ fontSize: 26, fontWeight: 800, marginBottom: 8 }}>摘要</div>
          {steps.map((s) => (
            <div key={s.seq} style={{ fontSize: 20, padding: "6px 0", borderTop: "1px solid #f5f5f5" }}>
              {s.done ? <CheckCircleFilled style={{ color: "#52c41a" }} /> : <ExclamationCircleFilled style={{ color: "#faad14" }} />} 步驟 {s.seq} {s.title}
              {s.checks
                .filter((c) => c.entry?.result === "fail")
                .map((c) => (
                  <Tag key={c.key} color="red" style={{ marginLeft: 8, fontSize: 15 }}>
                    NG {c.label}
                  </Tag>
                ))}
            </div>
          ))}
          {rec.status === "in_progress" && (
            <>
              {rec.done < rec.step_total ? (
                <div style={{ fontSize: 20, color: "#ad4e00", marginTop: 12 }}>還有 {rec.step_total - rec.done} 個步驟沒完成。</div>
              ) : rec.fail > 0 ? (
                <div style={{ marginTop: 12 }}>
                  <div style={{ fontSize: 20, color: "#a8071a" }} data-testid="asm-need-deviation">
                    <WarningFilled /> 有 {rec.fail} 個 NG 項目，需工程師特採放行才能完成。請通知工程師到電腦或平板上處理。
                  </div>
                  <Input.TextArea
                    value={deviation}
                    onChange={(e) => setDeviation(e.target.value)}
                    placeholder="特採原因（工程師填寫）"
                    style={{ fontSize: 20, marginTop: 8 }}
                    autoSize={{ minRows: 2 }}
                    disabled={!online}
                  />
                </div>
              ) : null}
              {msg && <div style={{ fontSize: 20, color: "#a8071a", marginTop: 8 }} data-testid="asm-msg">{msg}</div>}
              <Button
                type="primary"
                data-testid="asm-complete"
                style={{ height: 64, fontSize: 22, marginTop: 12, width: "100%" }}
                loading={busy}
                disabled={!online || rec.done < rec.step_total}
                onClick={complete}
              >
                {rec.fail > 0 ? "特採放行並完成" : "完成組裝紀錄"}
              </Button>
            </>
          )}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- 外框：登入、連線狀態、閒置登出

function Shop() {
  const router = useRouter();
  const params = useSearchParams();
  const online = useOnline();
  const [user, setUser] = useState<{ display_name: string } | null>(null);
  const [settings, setSettings] = useState<ShopSettings>({ offline_limit: 20, idle_logout_minutes: 0 });
  const [ready, setReady] = useState(false);

  useEffect(() => {
    if (!auth.token) {
      router.replace("/login?next=/shop");
      return;
    }
    (async () => {
      try {
        await api("/api/auth/session", { method: "POST" });
        const u = await api<User>("/api/auth/me");
        SHOP_ADMIN = u.role === "admin";
        setUser(u);
        localStorage.setItem(USER_KEY, JSON.stringify({ display_name: u.display_name }));
        const s = await api<ShopSettings>("/api/shop/settings");
        setSettings(s);
        localStorage.setItem("pdm_shop_settings", JSON.stringify(s));
      } catch (e) {
        if (e instanceof ApiError && e.status === 401) return; // 已由 api() 導向登入頁
        // 離線或伺服器錯誤：沿用上次的登入者與設定
        try {
          setUser(JSON.parse(localStorage.getItem(USER_KEY) || "null"));
          const s = localStorage.getItem("pdm_shop_settings");
          if (s) setSettings(JSON.parse(s));
        } catch {
          // ignore
        }
      }
      setReady(true);
    })();
    if ("serviceWorker" in navigator) navigator.serviceWorker.register("/shop-sw.js", { scope: "/shop" }).catch(() => undefined);
  }, [router]);

  // 共用平板：閒置太久自動登出並清除離線快取
  useEffect(() => {
    const minutes = settings.idle_logout_minutes;
    if (!minutes) return;
    let timer: ReturnType<typeof setTimeout>;
    const reset = () => {
      clearTimeout(timer);
      timer = setTimeout(() => logout(router), minutes * 60_000);
    };
    const events = ["pointerdown", "keydown", "touchstart"];
    events.forEach((ev) => window.addEventListener(ev, reset));
    reset();
    return () => {
      clearTimeout(timer);
      events.forEach((ev) => window.removeEventListener(ev, reset));
    };
  }, [settings.idle_logout_minutes, router]);

  const open = useCallback((q: string) => go(`/shop?${q}`), []);
  const d = Number(params.get("d")) || null;
  const v = Number(params.get("v")) || null;
  const m = params.get("m");
  const r = Number(params.get("r")) || null;
  const so = Number(params.get("so")) || null;
  const pt = Number(params.get("pt")) || null;
  const pl = Number(params.get("pl")) || null;
  const ctId = Number(params.get("ct")) || null;
  const lbId = Number(params.get("lb")) || null;
  const gnum = params.get("g");

  return (
    <ConfigProvider theme={{ token: { fontSize: 18, controlHeightLG: 56 } }}>
      <div style={{ minHeight: "100dvh", background: "var(--cp-mist)" }}>
        <div style={{ height: 64, display: "flex", alignItems: "center", gap: 16, padding: "0 16px", background: "var(--cp-ink)", borderBottom: "3px solid var(--cp-orange)", color: "#fff" }}>
          <button
            type="button"
            onClick={() => go("/shop")}
            style={{ background: "none", border: 0, color: "#fff", fontSize: 22, fontWeight: 700, cursor: "pointer", padding: 0, display: "flex", alignItems: "center", gap: 16 }}
          >
            <BrandLogo height={40} />
            PDM 現場看圖
          </button>
          <div style={{ flex: 1 }} />
          <span data-testid="shop-online" style={{ fontSize: 18 }}>
            {online ? (
              <>
                <WifiOutlined /> 連線中
              </>
            ) : (
              <span style={{ background: "#fff", color: "#a8071a", borderRadius: 6, padding: "4px 10px", fontWeight: 600 }}>
                <DisconnectOutlined /> 離線
              </span>
            )}
          </span>
          {user && <span style={{ fontSize: 18 }}>{user.display_name}</span>}
          <Button icon={<LogoutOutlined />} size="large" onClick={() => logout(router)} data-testid="shop-logout">
            登出
          </Button>
        </div>
        {!ready ? (
          <Spin size="large" style={{ display: "block", marginTop: 80 }} />
        ) : gnum ? (
          <ShopGaugeView number={gnum} />
        ) : so ? (
          <ServiceTabletView id={so} />
        ) : pl ? (
          <PreloadTabletView id={pl} />
        ) : ctId ? (
          <ClampTabletView id={ctId} />
        ) : lbId ? (
          <LubeTabletView id={lbId} />
        ) : pt ? (
          <PrecisionTablet id={pt} onBack={(serial) => go(`/shop?m=${encodeURIComponent(serial)}`)} />
        ) : r ? (
          <AssemblyView recordId={r} stepSeq={Number(params.get("s")) || null} online={online} />
        ) : d ? (
          <DrawingView docId={d} versionId={v} source={params.get("src") || "number"} old={params.get("old")} from={params.get("from")} online={online} settings={settings} />
        ) : m ? (
          <MachineView serial={m} online={online} />
        ) : (
          <Home online={online} settings={settings} onOpen={open} />
        )}
      </div>
    </ConfigProvider>
  );
}

// ---------------------------------------------------------------- 凸輪預壓調整（P99）

function PreloadTabletView({ id }: { id: number }) {
  const [back, setBack] = useState<string>("/shop");
  return (
    <div style={{ padding: 20, maxWidth: 1200, margin: "0 auto" }} data-testid="shop-preload">
      <Button icon={<ArrowLeftOutlined />} style={{ height: 56, fontSize: 18, marginBottom: 12 }} onClick={() => go(back)}>
        返回
      </Button>
      <PreloadView
        id={id}
        tablet
        onLoaded={(r) =>
          setBack(
            r.assembly ? `/shop?r=${r.assembly.id}&s=${r.assembly.step_seq}` : r.service_order ? `/shop?so=${r.service_order.id}` : `/shop?m=${encodeURIComponent(r.machine.serial)}`,
          )
        }
      />
    </div>
  );
}

// ---------------------------------------------------------------- 夾緊與剎車測試（P100）

function ClampTabletView({ id }: { id: number }) {
  const [back, setBack] = useState<string>("/shop");
  return (
    <div style={{ padding: 20, maxWidth: 1200, margin: "0 auto" }} data-testid="shop-clamp">
      <Button icon={<ArrowLeftOutlined />} style={{ height: 56, fontSize: 18, marginBottom: 12 }} onClick={() => go(back)}>
        返回
      </Button>
      <ClampView
        id={id}
        tablet
        onLoaded={(t) =>
          setBack(
            t.assembly ? `/shop?r=${t.assembly.id}&s=${t.assembly.step_seq}` : t.service_order ? `/shop?so=${t.service_order.id}` : `/shop?m=${encodeURIComponent(t.machine.serial)}`,
          )
        }
      />
    </div>
  );
}

// ---------------------------------------------------------------- 服務工單（P77）

function ServiceTabletView({ id }: { id: number }) {
  const [serial, setSerial] = useState<string | null>(null);
  return (
    <div style={{ padding: 20, maxWidth: 1200, margin: "0 auto" }} data-testid="shop-service-order">
      <Button icon={<ArrowLeftOutlined />} style={{ height: 56, fontSize: 18, marginBottom: 12 }} onClick={() => go(serial ? `/shop?m=${encodeURIComponent(serial)}` : "/shop")}>
        返回機台
      </Button>
      <ServiceOrderView id={id} tablet onLoaded={(o) => setSerial(o.machine.serial)} />
    </div>
  );
}

export default function ShopPage() {
  return (
    <Suspense fallback={<Spin size="large" style={{ display: "block", marginTop: 80 }} />}>
      <Shop />
    </Suspense>
  );
}

// ---------------------------------------------------------------- 潤滑加注與回廠檢查（P101）

function LubeTabletView({ id }: { id: number }) {
  const [back, setBack] = useState<string>("/shop");
  return (
    <div style={{ padding: 20, maxWidth: 1200, margin: "0 auto" }} data-testid="shop-lube">
      <Button icon={<ArrowLeftOutlined />} style={{ height: 56, fontSize: 18, marginBottom: 12 }} onClick={() => go(back)}>
        返回
      </Button>
      <LubeView
        id={id}
        tablet
        onLoaded={(r) =>
          setBack(
            r.assembly ? `/shop?r=${r.assembly.id}&s=${r.assembly.step_seq}` : r.service_order ? `/shop?so=${r.service_order.id}` : `/shop?m=${encodeURIComponent(r.machine.serial)}`,
          )
        }
      />
    </div>
  );
}
