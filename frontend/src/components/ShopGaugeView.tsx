"use client";

import { ArrowLeftOutlined } from "@ant-design/icons";
import { App, Button, Result, Spin, Tag } from "antd";
import { useCallback, useEffect, useState } from "react";
import { VALIDITY_COLOR } from "@/components/Gauges";
import { api, type GaugeDetail, type ShopLookup } from "@/lib/api";

/** 現場平板：掃量具 QR 看狀態並借用／歸還（P79）。 */
export default function ShopGaugeView({ number }: { number: string }) {
  const { message } = App.useApp();
  const [g, setG] = useState<GaugeDetail | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api<ShopLookup>(`/api/shop/lookup?code=${encodeURIComponent(number)}`)
      .then((r) => {
        if (r.kind !== "gauge" || !r.gauge_id) throw new Error(`找不到量具「${number}」`);
        return api<GaugeDetail>(`/api/gauges/${r.gauge_id}`);
      })
      .then(setG)
      .catch((e) => setErr((e as Error).message));
  }, [number]);
  const act = useCallback(
    async (path: "borrow" | "return") => {
      if (!g) return;
      setBusy(true);
      try {
        setG(await api<GaugeDetail>(`/api/gauges/${g.id}/${path}`, { method: "POST", json: {} }));
        message.success(path === "borrow" ? "已借用" : "已歸還");
      } catch (e) {
        message.error((e as Error).message);
      } finally {
        setBusy(false);
      }
    },
    [g, message],
  );
  const back = (
    <Button icon={<ArrowLeftOutlined />} style={{ height: 56, fontSize: 18, marginBottom: 12 }} onClick={() => (window.location.href = "/shop")}>
      回首頁
    </Button>
  );
  if (err) return <div style={{ padding: 16 }}>{back}<Result status="warning" title={err} /></div>;
  if (!g) return <Spin size="large" style={{ display: "block", marginTop: 80 }} />;
  const measuring = g.kind === "gauge" || g.kind === "instrument";
  const big = { fontSize: 22, margin: "6px 0" } as const;
  return (
    <div style={{ padding: 16, maxWidth: 820, margin: "0 auto" }} data-testid="shop-gauge">
      {back}
      <div style={{ background: "#fff", borderRadius: 12, padding: 20, border: `3px solid ${g.validity === "invalid" ? "#ff4d4f" : g.validity === "due_soon" ? "#faad14" : "#95de64"}` }}>
        <div style={{ fontSize: 30, fontWeight: 700 }}>{g.number} {g.name}</div>
        <div style={{ fontSize: 20, color: "#595959" }}>{g.kind_label}{g.spec && `・${g.spec}`}</div>
        <div style={{ margin: "12px 0" }}>
          <Tag color={VALIDITY_COLOR[g.validity]} style={{ fontSize: 22, padding: "6px 14px" }} data-testid="shop-gauge-validity">{g.validity_label}</Tag>
          <Tag style={{ fontSize: 20, padding: "6px 12px" }}>{g.status_label}</Tag>
        </div>
        {g.validity_reason && <div style={{ ...big, color: g.validity === "invalid" ? "#a8071a" : "#ad6800" }}>{g.validity_reason}</div>}
        <div style={big}>{measuring ? "下次校正" : "下次點檢"}：{g.due_on ?? "—"}</div>
        {g.location && <div style={big}>位置：{g.location}</div>}
        {g.borrowed_by ? (
          <div style={{ ...big, color: g.borrow_overdue ? "#a8071a" : undefined }} data-testid="shop-gauge-borrower">
            借用中：{g.borrowed_by.name}（預計 {g.due_back_on} 歸還{g.borrow_overdue ? "，已逾期" : ""}）
          </div>
        ) : (
          <div style={big}>目前在庫</div>
        )}
        <div style={{ display: "flex", gap: 12, marginTop: 16 }}>
          {g.can_borrow && (
            <Button type="primary" size="large" loading={busy} onClick={() => act("borrow")} style={{ height: 64, fontSize: 24, minWidth: 160 }} data-testid="shop-gauge-borrow">
              借用
            </Button>
          )}
          {g.can_return && (
            <Button size="large" loading={busy} onClick={() => act("return")} style={{ height: 64, fontSize: 24, minWidth: 160 }} data-testid="shop-gauge-return">
              歸還
            </Button>
          )}
        </div>
      </div>
    </div>
  );
}
