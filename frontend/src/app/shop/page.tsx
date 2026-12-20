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
import { Button, ConfigProvider, Drawer, Empty, Input, Result, Space, Spin, Tag, Typography } from "antd";
import dayjs from "dayjs";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import FieldReportForm from "@/components/FieldReportForm";
import ShopScanner, { canScan } from "@/components/ShopScanner";
import {
  api,
  ApiError,
  auth,
  type QrLookup,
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
          placeholder="掃描 QR 碼，或輸入圖號、料號、機台序號"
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

  useEffect(() => {
    setM(null);
    setError("");
    api<ShopMachine>(`/api/shop/machines/${encodeURIComponent(serial)}`)
      .then(setM)
      .catch((e) => setError(isNetworkError(e) ? "目前離線，機台資料需要連線才能查詢。" : e.message));
  }, [serial, online]);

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

  return (
    <ConfigProvider theme={{ token: { fontSize: 18, controlHeightLG: 56 } }}>
      <div style={{ minHeight: "100dvh", background: "#f5f7fa" }}>
        <div style={{ height: 64, display: "flex", alignItems: "center", gap: 16, padding: "0 16px", background: "#1f5fa8", color: "#fff" }}>
          <button
            type="button"
            onClick={() => go("/shop")}
            style={{ background: "none", border: 0, color: "#fff", fontSize: 24, fontWeight: 700, cursor: "pointer", padding: 0 }}
          >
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

export default function ShopPage() {
  return (
    <Suspense fallback={<Spin size="large" style={{ display: "block", marginTop: 80 }} />}>
      <Shop />
    </Suspense>
  );
}
