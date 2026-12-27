"use client";

import { BorderOutlined, DeleteOutlined, FileImageOutlined } from "@ant-design/icons";
import { Alert, App, Button, Modal, Pagination, Space, Spin, Tag, Typography } from "antd";
import { useCallback, useEffect, useRef, useState } from "react";
import DocPicker from "@/components/DocPicker";
import { api, type ChatImage, type Doc, type PageMeta } from "@/lib/api";

const MAX = 4;
type Box = [number, number, number, number];

/** 看圖提問：選整頁，或在頁面上框選公差框格、表格、剖面。 */
export default function AskPageModal({ open, docId, versionId, value, onClose, onDone }: {
  open: boolean;
  docId?: number;
  versionId?: number;
  value: ChatImage[];
  onClose: () => void;
  onDone: (images: ChatImage[]) => void;
}) {
  const { message } = App.useApp();
  const [doc, setDoc] = useState<Doc | null>(null);
  const [picked, setPicked] = useState<number | undefined>(docId);
  const [vid, setVid] = useState<number | null>(null);
  const [meta, setMeta] = useState<PageMeta | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [page, setPage] = useState(0);
  const [items, setItems] = useState<ChatImage[]>(value);
  const [drag, setDrag] = useState<{ a: [number, number]; b: [number, number] } | null>(null);
  const [loading, setLoading] = useState(true);
  const area = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (open) setItems(value);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  useEffect(() => {
    if (!open || !picked) return;
    let on = true;
    setMeta(null);
    setError(null);
    setPage(0);
    (async () => {
      try {
        const d = await api<Doc>(`/api/documents/${picked}`);
        const v = (picked === docId && versionId) || d.latest_version?.id;
        if (!v) throw new Error("這份文件沒有檔案");
        const m = await api<PageMeta>(`/api/documents/${picked}/versions/${v}/pages`);
        if (!on) return;
        setDoc(d);
        setVid(v);
        setMeta(m);
        setLoading(true);
      } catch (e) {
        if (on) setError((e as Error).message.replace("可標註", "可提問"));
      }
    })();
    return () => {
      on = false;
    };
  }, [open, picked, docId, versionId]);

  const add = useCallback((box: Box | null) => {
    if (!vid || !doc) return;
    if (items.length >= MAX) {
      message.warning(`一次最多 ${MAX} 頁或 ${MAX} 個範圍`);
      return;
    }
    if (!box && items.some((x) => x.version_id === vid && x.page === page && !x.box)) return;
    setItems([...items, {
      version_id: vid, page, box, label: `${doc.doc_number} 第 ${page + 1} 頁${box ? "（框選範圍）" : ""}`,
      url: `/api/ai/chat/page-image?version_id=${vid}&page=${page}${box ? `&box=${box.map((n) => n.toFixed(5)).join(",")}` : ""}`,
    }]);
  }, [vid, doc, items, page, message]);

  const at = (e: React.PointerEvent): [number, number] => {
    const r = area.current!.getBoundingClientRect();
    const c = (n: number) => Math.min(1, Math.max(0, n));
    return [c((e.clientX - r.left) / r.width), c((e.clientY - r.top) / r.height)];
  };
  const finish = () => {
    if (!drag) return;
    const { a, b } = drag;
    setDrag(null);
    const box: Box = [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[0], b[0]), Math.max(a[1], b[1])];
    if (box[2] - box[0] >= 0.01 && box[3] - box[1] >= 0.01) add(box);
  };
  const rect = (b: number[]) => ({ left: `${b[0] * 100}%`, top: `${b[1] * 100}%`, width: `${(b[2] - b[0]) * 100}%`, height: `${(b[3] - b[1]) * 100}%` });

  const size = meta?.pages[page];
  return (
    <Modal
      open={open}
      onCancel={onClose}
      title="選頁或框選範圍來問"
      width="min(960px, 96vw)"
      style={{ top: 24 }}
      okText={items.length ? `帶入 ${items.length} 個範圍` : "帶入"}
      cancelText="取消"
      okButtonProps={{ disabled: !items.length, "data-testid": "ask-page-ok" } as never}
      onOk={() => onDone(items)}
      destroyOnClose
    >
      <Space direction="vertical" style={{ width: "100%" }}>
        {!docId && <DocPicker value={picked ? [picked] : []} maxCount={2} onChange={(v) => setPicked(v[v.length - 1])} placeholder="先選一份圖面或文件" />}
        {error && <Alert type="warning" showIcon message={error} />}
        {picked && !meta && !error && <Spin />}
        {meta && (
          <>
            <Space wrap>
              <Button icon={<FileImageOutlined />} onClick={() => add(null)} data-testid="ask-page-whole">加入這一整頁</Button>
              <Typography.Text type="secondary"><BorderOutlined /> 或直接在圖上拖曳框選，框選的範圍會重新轉成清楚的圖</Typography.Text>
            </Space>
            {meta.pages.length > 1 && (
              <Pagination simple size="small" pageSize={1} current={page + 1} total={meta.pages.length} onChange={(p) => { setPage(p - 1); setLoading(true); }} />
            )}
            <div style={{ maxHeight: "60vh", overflow: "auto", background: "#e9ebed", padding: 8 }}>
              <Spin spinning={loading}>
                <div
                  ref={area}
                  data-testid="ask-page-area"
                  className="ask-page"
                  style={{ aspectRatio: size ? `${size.width} / ${size.height}` : undefined, "--page-ratio": size ? size.width / size.height : 1 } as React.CSSProperties}
                  onPointerDown={(e) => {
                    if (e.button !== 0) return;
                    e.currentTarget.setPointerCapture(e.pointerId);
                    const p = at(e);
                    setDrag({ a: p, b: p });
                  }}
                  onPointerMove={(e) => drag && setDrag({ a: drag.a, b: at(e) })}
                  onPointerUp={finish}
                  onPointerCancel={() => setDrag(null)}
                >
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src={`/api/documents/${picked}/versions/${vid}/pages/${page}.png`}
                    alt={`第 ${page + 1} 頁`}
                    draggable={false}
                    onLoad={() => setLoading(false)}
                    onError={() => setLoading(false)}
                    style={{ width: "100%", display: "block", background: "#fff" }}
                  />
                  {items.filter((x) => x.version_id === vid && x.page === page && x.box).map((x, i) => (
                    <div key={i} style={{ position: "absolute", ...rect(x.box!), border: "2px solid var(--cp-orange)", background: "rgba(235,95,9,.12)", pointerEvents: "none" }} />
                  ))}
                  {drag && (
                    <div style={{ position: "absolute", ...rect([Math.min(drag.a[0], drag.b[0]), Math.min(drag.a[1], drag.b[1]), Math.max(drag.a[0], drag.b[0]), Math.max(drag.a[1], drag.b[1])]), border: "2px dashed var(--cp-orange)", pointerEvents: "none" }} />
                  )}
                </div>
              </Spin>
            </div>
          </>
        )}
        <Space wrap>
          {items.map((x, i) => (
            <Tag key={i} closable closeIcon={<DeleteOutlined />} onClose={(e) => { e.preventDefault(); setItems(items.filter((_, j) => j !== i)); }} data-testid="ask-page-item">
              {i + 1}. {x.label}
            </Tag>
          ))}
        </Space>
      </Space>
    </Modal>
  );
}
