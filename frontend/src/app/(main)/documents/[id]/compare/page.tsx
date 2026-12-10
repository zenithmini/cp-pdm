"use client";

import { ArrowLeftOutlined, SwapOutlined } from "@ant-design/icons";
import { Alert, Badge, Button, Card, Col, Empty, List, Row, Segmented, Select, Space, Spin, Tag, Typography } from "antd";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, type ComparePage, type CompareRegion, type Doc, type Version, versionText, type VisualCompare } from "@/lib/api";

// 與後端疊圖相同的顏色（藍橘一組，色盲也分得出來）
const ADDED = "#257de0";
const REMOVED = "#f47230";
const COMMON = "#b4b4b4";
const REGION_KIND: Record<CompareRegion["kind"], { label: string; color: string }> = {
  added: { label: "新增", color: ADDED },
  removed: { label: "刪除", color: REMOVED },
  changed: { label: "修改", color: "#191919" },
};
const PAGE_STATUS: Record<ComparePage["status"], { label: string; color: string }> = {
  same: { label: "相同", color: "default" },
  changed: { label: "有變更", color: "blue" },
  only_a: { label: "只有舊版", color: "orange" },
  only_b: { label: "只有新版", color: "blue" },
};

/** 區域中心在頁面的大略位置，例如「右上」。 */
function position(r: CompareRegion) {
  const cx = r.x + r.w / 2;
  const cy = r.y + r.h / 2;
  const h = cx < 1 / 3 ? "左" : cx > 2 / 3 ? "右" : "中";
  const v = cy < 1 / 3 ? "上" : cy > 2 / 3 ? "下" : "中";
  return h === "中" && v === "中" ? "中央" : v === "中" ? `${h}側` : h === "中" ? `${v}方` : `${h}${v}`;
}

type Mode = "overlay" | "side" | "flip";
type Zoom = "fit" | 1 | 2;

function Swatch({ color, label }: { color: string; label: string }) {
  return (
    <span style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12 }}>
      <span style={{ width: 12, height: 12, borderRadius: 2, background: color, display: "inline-block" }} />
      {label}
    </span>
  );
}

/** 一張比對圖：可依縮放顯示，變更區域畫細框，點選的區域加粗。 */
function PageImage({
  srcs,
  show = 0,
  fullH,
  page,
  zoom,
  regions,
  active,
  scrollRef,
  onScroll,
  label,
}: {
  srcs: string[];
  show?: number;
  fullH: number;
  page: ComparePage;
  zoom: Zoom;
  regions: CompareRegion[];
  active: number | null;
  scrollRef?: React.Ref<HTMLDivElement>;
  onScroll?: (e: React.UIEvent<HTMLDivElement>) => void;
  label?: string;
}) {
  const width = zoom === "fit" ? "100%" : page.width * (zoom / 2); // 原圖約 200 DPI，100% 約等於螢幕上的實際大小
  return (
    <div>
      {label && (
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          {label}
        </Typography.Text>
      )}
      <div
        ref={scrollRef}
        onScroll={onScroll}
        style={{ overflow: "auto", maxHeight: "75vh", border: "1px solid #f0f0f0", background: "#fafafa" }}
      >
        <div style={{ position: "relative", width, minWidth: zoom === "fit" ? undefined : width }}>
          {/* 切換模式時兩張都載入、只顯示一張，不會每次切換都重新下載 */}
          {srcs.map((s, i) => (
            // eslint-disable-next-line @next/next/no-img-element
            <img key={s} src={s} alt={label ?? "比對圖"} style={{ width: "100%", display: i === show ? "block" : "none" }} draggable={false} />
          ))}
          {regions.map((r, i) => (
            <div
              key={i}
              data-region={i}
              style={{
                position: "absolute",
                left: `${r.x * 100}%`,
                top: `${(r.y * page.height * 100) / fullH}%`,
                width: `${r.w * 100}%`,
                height: `${(r.h * page.height * 100) / fullH}%`,
                border: `${active === i ? 3 : 1}px solid ${REGION_KIND[r.kind].color}`,
                borderRadius: 4,
                pointerEvents: "none",
              }}
            />
          ))}
        </div>
      </div>
    </div>
  );
}

function Compare() {
  const { id } = useParams<{ id: string }>();
  const search = useSearchParams();
  const router = useRouter();
  const from = search.get("from");
  const to = search.get("to");
  const [doc, setDoc] = useState<Doc | null>(null);
  const [versions, setVersions] = useState<Version[]>([]);
  const [data, setData] = useState<VisualCompare | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [pageIdx, setPageIdx] = useState(0);
  const [mode, setMode] = useState<Mode>("overlay");
  const [zoom, setZoom] = useState<Zoom>("fit");
  const [active, setActive] = useState<number | null>(null);
  const [flipB, setFlipB] = useState(true);
  const [naturalH, setNaturalH] = useState<number | null>(null); // 實際圖高（含浮水印說明列）
  const mainRef = useRef<HTMLDivElement>(null);
  const leftRef = useRef<HTMLDivElement>(null);
  const rightRef = useRef<HTMLDivElement>(null);
  const syncing = useRef(false);

  useEffect(() => {
    api<Doc>(`/api/documents/${id}`).then(setDoc).catch(() => {});
    api<Version[]>(`/api/documents/${id}/versions`).then(setVersions).catch(() => {});
  }, [id]);

  useEffect(() => {
    const sp = new URLSearchParams();
    if (from) sp.set("from", from);
    if (to) sp.set("to", to);
    setLoading(true);
    setError(null);
    setActive(null);
    api<VisualCompare>(`/api/documents/${id}/visual-compare?${sp}`)
      .then((d) => {
        setData(d);
        setPageIdx(Math.max(0, d.pages.findIndex((p) => p.status !== "same")));
      })
      .catch((e) => {
        setData(null);
        setError(e.message);
      })
      .finally(() => setLoading(false));
  }, [id, from, to]);

  // 切換模式：每 0.8 秒或按空白鍵換一次
  useEffect(() => {
    if (mode !== "flip") return;
    const t = setInterval(() => setFlipB((b) => !b), 800);
    const key = (e: KeyboardEvent) => {
      if (e.code === "Space" && !(e.target instanceof HTMLInputElement)) {
        e.preventDefault();
        setFlipB((b) => !b);
      }
    };
    window.addEventListener("keydown", key);
    return () => {
      clearInterval(t);
      window.removeEventListener("keydown", key);
    };
  }, [mode]);

  const page = data?.pages[pageIdx];
  const qs = useMemo(() => (data ? `from=${data.from.id}&to=${data.to.id}` : ""), [data]);
  const src = (m: "overlay" | "a" | "b") => `/api/documents/${id}/visual-compare/${pageIdx}.png?${qs}&mode=${m}`;

  // 浮水印開啟時圖片下緣多一條說明列；從實際圖片取得高度，區域框才對得準
  const fullH = naturalH ?? page?.height ?? 1;
  useEffect(() => {
    if (!page) return;
    setNaturalH(null);
    const img = new Image();
    img.onload = () => setNaturalH(img.naturalHeight);
    img.src = src("overlay");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [page, qs]);

  const go = (f: string | number, t: string | number) => router.replace(`/documents/${id}/compare?from=${f}&to=${t}`);

  const focus = useCallback(
    (i: number) => {
      if (!page) return;
      setActive(i);
      if (zoom === "fit") setZoom(1);
      const r = page.regions[i];
      // 等縮放套用後再捲到區域中心
      setTimeout(() => {
        for (const el of [mainRef.current, leftRef.current, rightRef.current]) {
          if (!el) continue;
          const inner = el.firstElementChild as HTMLElement;
          el.scrollTo({
            left: (r.x + r.w / 2) * inner.scrollWidth - el.clientWidth / 2,
            top: ((r.y + r.h / 2) * page.height * inner.scrollHeight) / fullH - el.clientHeight / 2,
            behavior: "smooth",
          });
        }
      }, 50);
    },
    [page, zoom, fullH],
  );

  const sync = (from: React.RefObject<HTMLDivElement>, other: React.RefObject<HTMLDivElement>) => () => {
    if (syncing.current || !from.current || !other.current) return;
    syncing.current = true;
    other.current.scrollTop = from.current.scrollTop;
    other.current.scrollLeft = from.current.scrollLeft;
    requestAnimationFrame(() => (syncing.current = false));
  };

  const options = versions.map((v) => ({ value: v.id, label: `${versionText(v)}・${v.filename}` }));
  const sourceNote = data
    ? (["a", "b"] as const)
        .filter((k) => data.sources[k].kind === "rendition")
        .map((k) => `${k === "a" ? "舊版" : "新版"}使用 CAD Worker 轉出的 PDF`)
        .join("；")
    : "";

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card
        title={
          <Space>
            <Link href={`/documents/${id}`}>
              <ArrowLeftOutlined />
            </Link>
            圖面比對
            {doc && (
              <Typography.Text type="secondary">
                {doc.doc_number} {doc.title}
              </Typography.Text>
            )}
          </Space>
        }
        extra={
          <Space size={16}>
            <Swatch color={ADDED} label="新增（只在新版）" />
            <Swatch color={REMOVED} label="刪除（只在舊版）" />
            <Swatch color={COMMON} label="未變更" />
          </Space>
        }
      >
        <Space wrap size={16}>
          <Space>
            舊版
            <Select
              style={{ width: 260 }}
              value={data?.from.id}
              options={options}
              onChange={(v) => data && go(v, data.to.id)}
              aria-label="舊版"
            />
            <Button icon={<SwapOutlined />} disabled={!data} onClick={() => data && go(data.to.id, data.from.id)} title="對調" />
            新版
            <Select
              style={{ width: 260 }}
              value={data?.to.id}
              options={options}
              onChange={(v) => data && go(data.from.id, v)}
              aria-label="新版"
            />
          </Space>
          <Segmented<Mode>
            value={mode}
            onChange={setMode}
            options={[
              { value: "overlay", label: "疊圖" },
              { value: "side", label: "並排" },
              { value: "flip", label: "切換" },
            ]}
          />
          <Segmented<string>
            value={String(zoom)}
            onChange={(v) => setZoom(v === "fit" ? "fit" : (Number(v) as 1 | 2))}
            options={[
              { value: "fit", label: "適合寬度" },
              { value: "1", label: "100%" },
              { value: "2", label: "200%" },
            ]}
          />
        </Space>
        {data && (
          <div style={{ marginTop: 8 }}>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {[
                sourceNote,
                page && (page.shift.dx || page.shift.dy) ? `本頁已自動對位（新版平移 ${page.shift.dx}, ${page.shift.dy} px）` : "",
                data.truncated ? `只比對前 ${data.max_pages} 頁（共 ${Math.max(data.pages_a, data.pages_b)} 頁）` : "",
                mode === "flip" ? "切換模式：每 0.8 秒或按空白鍵切換舊版／新版" : "",
              ]
                .filter(Boolean)
                .join("　")}
            </Typography.Text>
          </div>
        )}
      </Card>

      {error && <Alert type="error" showIcon message={error} />}
      {loading && !data && (
        <Card>
          <Space>
            <Spin /> 第一次比對需要把兩個版本轉成圖片，請稍候…
          </Space>
        </Card>
      )}

      {data && page && (
        <Spin spinning={loading}>
          <Row gutter={16}>
            <Col xs={24} lg={5}>
              <Card size="small" title={`頁面（${data.pages.length}）`} style={{ marginBottom: 16 }}>
                <List
                  size="small"
                  dataSource={data.pages}
                  renderItem={(p) => (
                    <List.Item
                      onClick={() => {
                        setPageIdx(p.index);
                        setActive(null);
                      }}
                      style={{ cursor: "pointer", background: p.index === pageIdx ? "#e6f4ff" : undefined, paddingInline: 8 }}
                    >
                      <Space>
                        第 {p.index + 1} 頁
                        <Tag color={PAGE_STATUS[p.status].color}>{PAGE_STATUS[p.status].label}</Tag>
                        {p.regions.length > 0 && <Badge count={p.regions.length} color="#595959" />}
                      </Space>
                    </List.Item>
                  )}
                />
              </Card>
              <Card size="small" title={`變更區域（${page.regions.length}）`}>
                {page.regions.length === 0 ? (
                  <Empty
                    image={Empty.PRESENTED_IMAGE_SIMPLE}
                    description={page.status === "same" ? "這一頁沒有差異" : PAGE_STATUS[page.status].label}
                  />
                ) : (
                  <List
                    size="small"
                    dataSource={page.regions}
                    renderItem={(r, i) => (
                      <List.Item
                        data-testid={`region-${i}`}
                        onClick={() => focus(i)}
                        style={{ cursor: "pointer", background: active === i ? "#e6f4ff" : undefined, paddingInline: 8 }}
                      >
                        <Space>
                          <span>#{i + 1}</span>
                          <Swatch color={REGION_KIND[r.kind].color} label={REGION_KIND[r.kind].label} />
                          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                            {position(r)}
                          </Typography.Text>
                        </Space>
                      </List.Item>
                    )}
                  />
                )}
              </Card>
            </Col>
            <Col xs={24} lg={19}>
              {mode === "side" ? (
                <Row gutter={8}>
                  <Col span={12}>
                    <PageImage
                      srcs={[src("a")]}
                      fullH={fullH}
                      page={page}
                      zoom={zoom}
                      regions={page.regions}
                      active={active}
                      scrollRef={leftRef}
                      onScroll={sync(leftRef, rightRef)}
                      label={`舊版 ${data.from.label}`}
                    />
                  </Col>
                  <Col span={12}>
                    <PageImage
                      srcs={[src("b")]}
                      fullH={fullH}
                      page={page}
                      zoom={zoom}
                      regions={page.regions}
                      active={active}
                      scrollRef={rightRef}
                      onScroll={sync(rightRef, leftRef)}
                      label={`新版 ${data.to.label}`}
                    />
                  </Col>
                </Row>
              ) : (
                <PageImage
                  srcs={mode === "flip" ? [src("a"), src("b")] : [src("overlay")]}
                  show={mode === "flip" && flipB ? 1 : 0}
                  fullH={fullH}
                  page={page}
                  zoom={zoom}
                  regions={page.regions}
                  active={active}
                  scrollRef={mainRef}
                  label={
                    mode === "flip"
                      ? `目前顯示：${flipB ? `新版 ${data.to.label}` : `舊版 ${data.from.label}`}`
                      : `${data.from.label} → ${data.to.label}`
                  }
                />
              )}
            </Col>
          </Row>
        </Spin>
      )}
    </Space>
  );
}

export default function ComparePageRoute() {
  return (
    <Suspense>
      <Compare />
    </Suspense>
  );
}
