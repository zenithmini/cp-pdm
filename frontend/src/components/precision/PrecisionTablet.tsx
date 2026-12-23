"use client";

// P97：現場平板的精度檢驗：大字逐項輸入，存檔後立即顯示 OK／NG，可拍照附在項目上。

import { ArrowLeftOutlined, CameraOutlined } from "@ant-design/icons";
import { App, Button, Result, Spin, Tag } from "antd";
import { useEffect, useRef, useState } from "react";
import PrecisionItemCard from "@/components/precision/PrecisionItemCard";
import { api, apiForm, PRECISION_GROUPS, PRECISION_STATUS, type PrecisionGroup, type PrecisionTest } from "@/lib/api";

export default function PrecisionTablet({ id, onBack }: { id: number; onBack: (serial: string) => void }) {
  const { message } = App.useApp();
  const [t, setT] = useState<PrecisionTest | null>(null);
  const [err, setErr] = useState("");
  const file = useRef<HTMLInputElement>(null);
  const [photoFor, setPhotoFor] = useState<number | null>(null);
  useEffect(() => {
    api<PrecisionTest>(`/api/precision-tests/${id}`).then(setT).catch((e) => setErr(e.message));
  }, [id]);
  if (err) return <Result status="warning" title={<span style={{ fontSize: 24 }}>{err}</span>} />;
  if (!t) return <Spin size="large" style={{ display: "block", marginTop: 80 }} />;
  const editable = !!t.can_edit;
  return (
    <div style={{ padding: 20, maxWidth: 1200, margin: "0 auto" }} data-testid="shop-precision">
      <Button icon={<ArrowLeftOutlined />} style={{ height: 56, fontSize: 18, marginBottom: 12 }} onClick={() => onBack(t.machine.serial)}>
        返回機台
      </Button>
      <div style={{ background: "#fff", borderRadius: 10, padding: 16, border: "1px solid #f0f0f0" }}>
        <div style={{ fontSize: 28, fontWeight: 700 }}>
          精度檢驗 {t.number}
          <Tag color={PRECISION_STATUS[t.status].color} style={{ fontSize: 16, marginLeft: 10 }}>
            {t.status_label}
          </Tag>
        </div>
        <div style={{ fontSize: 20 }}>
          機台 {t.machine.serial}・進度 {t.progress.done}/{t.progress.total}
          {t.progress.fail ? <span style={{ color: "#cf1322" }}>・NG {t.progress.fail}</span> : null}
        </div>
        {!editable && <div style={{ fontSize: 17, color: "#ad4e00" }}>檢驗單已完成或核准，只能查看。</div>}
      </div>
      <input
        ref={file}
        type="file"
        accept="image/*"
        capture="environment"
        style={{ display: "none" }}
        onChange={async (e) => {
          const f = e.target.files?.[0];
          e.target.value = "";
          if (!f || photoFor === null) return;
          const fd = new FormData();
          fd.append("file", f);
          try {
            setT(await apiForm<PrecisionTest>(`/api/precision-tests/${t.id}/items/${photoFor}/photo`, fd));
            message.success("照片已附上");
          } catch (er) {
            message.error((er as Error).message);
          }
        }}
      />
      {(Object.keys(PRECISION_GROUPS) as PrecisionGroup[]).map((g) => {
        const its = t.items.filter((x) => x.group === g);
        if (!its.length) return null;
        return (
          <div key={g} style={{ marginTop: 16, background: "#fff", borderRadius: 10, border: "1px solid #f0f0f0" }}>
            <div style={{ fontSize: 24, fontWeight: 700, padding: "12px 16px" }}>{PRECISION_GROUPS[g]}</div>
            {its.map((it) => (
              <div key={it.id}>
                <PrecisionItemCard test={t} item={it} editable={editable} tablet onChange={setT} />
                {editable && !it.na && (
                  <div style={{ padding: "0 16px 12px" }}>
                    <Button size="large" icon={<CameraOutlined />} onClick={() => (setPhotoFor(it.id), file.current?.click())}>
                      {it.photo_key ? "重拍照片" : "拍照"}
                    </Button>
                    {it.photo_key && <Tag color="blue" style={{ marginLeft: 8, fontSize: 15 }}>已附照片</Tag>}
                  </div>
                )}
              </div>
            ))}
          </div>
        );
      })}
    </div>
  );
}
