/**
 * 現場平板離線快取（P74）：最近看過的圖面 PDF 存在瀏覽器 Cache Storage，
 * 中繼資料（圖號、版次、下載時間、看圖頁資料）存在 localStorage。
 * 只存發行版；超過份數上限刪最舊的；登出時全部清除（共用平板不殘留圖面）。
 */
import type { ShopDoc } from "@/lib/api";

const CACHE = "pdm-shop-drawings-v1";
const META = "pdm_shop_cache";

export interface CachedDrawing {
  document_id: number;
  version_id: number;
  revision: string;
  number: string;
  title: string;
  cached_at: string;
  /** 連線後檢查到已有新版 */
  stale: boolean;
  /** 看圖頁資料（離線時顯示狀態與標題用） */
  doc: ShopDoc;
}

function hasCaches() {
  return typeof window !== "undefined" && "caches" in window;
}

function key(docId: number, versionId: number) {
  return `/shop-offline/${docId}/${versionId}.pdf`;
}

export function list(): CachedDrawing[] {
  if (typeof window === "undefined") return [];
  try {
    const rows = JSON.parse(localStorage.getItem(META) || "[]");
    return Array.isArray(rows) ? rows : [];
  } catch {
    return [];
  }
}

function save(rows: CachedDrawing[]) {
  localStorage.setItem(META, JSON.stringify(rows));
}

/** 這份文件的快取；指定版次時只找該版次，否則取最近存的一筆。 */
export function find(docId: number, versionId?: number | null): CachedDrawing | undefined {
  return list().find((r) => r.document_id === docId && (!versionId || r.version_id === versionId));
}

export async function put(doc: ShopDoc, blob: Blob, limit: number): Promise<void> {
  const v = doc.selected;
  if (!v || !hasCaches() || limit <= 0) return;
  try {
    const cache = await caches.open(CACHE);
    await cache.put(key(doc.document_id, v.id), new Response(blob, { headers: { "Content-Type": "application/pdf" } }));
    const rows = list().filter((r) => !(r.document_id === doc.document_id && r.version_id === v.id));
    rows.unshift({
      document_id: doc.document_id,
      version_id: v.id,
      revision: v.revision,
      number: v.full_number || doc.number,
      title: doc.title,
      cached_at: new Date().toISOString(),
      stale: false,
      doc,
    });
    const keep = rows.slice(0, limit);
    for (const r of rows.slice(limit)) await cache.delete(key(r.document_id, r.version_id));
    save(keep);
  } catch {
    // 空間不足或瀏覽器不支援：不影響看圖
  }
}

export async function blob(entry: CachedDrawing): Promise<Blob | null> {
  if (!hasCaches()) return null;
  try {
    const res = await (await caches.open(CACHE)).match(key(entry.document_id, entry.version_id));
    return res ? await res.blob() : null;
  } catch {
    return null;
  }
}

/** 連線後比對：快取的版次不是目前最新發行版就標示過期。 */
export function markChecked(latest: Record<string, { latest_version_id: number | null }>) {
  const rows = list().map((r) => {
    const x = latest[String(r.document_id)];
    return x ? { ...r, stale: x.latest_version_id !== r.version_id } : r;
  });
  save(rows);
  return rows;
}

export async function clear(): Promise<void> {
  if (typeof window === "undefined") return;
  localStorage.removeItem(META);
  if (hasCaches()) await caches.delete(CACHE).catch(() => false);
}
