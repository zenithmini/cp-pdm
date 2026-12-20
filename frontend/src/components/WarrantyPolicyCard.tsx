"use client";

import { App, Button, Card, Input, InputNumber, Popconfirm, Select, Space, Typography } from "antd";
import { useEffect, useState } from "react";
import { api, type WarrantyBasis, type WarrantyPolicy } from "@/lib/api";

/** 機種文件「備品」分頁：機種保固規則（P77）。 */
export default function WarrantyPolicyCard({ docId, editable }: { docId: number; editable: boolean }) {
  const { message } = App.useApp();
  const [p, setP] = useState<WarrantyPolicy | null>(null);
  const [months, setMonths] = useState(12);
  const [basis, setBasis] = useState<WarrantyBasis>("shipped");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);

  const show = (x: WarrantyPolicy) => {
    setP(x);
    setMonths(x.months);
    setBasis(x.basis);
    setNote(x.note);
  };

  useEffect(() => {
    api<WarrantyPolicy>(`/api/service/models/${docId}/warranty`).then(show).catch(() => setP(null));
  }, [docId]);

  async function save(clear = false) {
    setBusy(true);
    try {
      show(await api<WarrantyPolicy>(`/api/service/models/${docId}/warranty`, { method: "PUT", json: clear ? { clear: true } : { months, basis, note } }));
      message.success(clear ? "已改用系統預設" : "已儲存保固規則");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (!p) return null;
  return (
    <Card size="small" title="機種保固規則" data-testid="warranty-policy" style={{ marginBottom: 12 }}>
      <Space wrap>
        <InputNumber min={0} max={120} value={months} disabled={!editable} onChange={(v) => setMonths(v ?? 12)} addonAfter="個月" data-testid="warranty-months" />
        <Select
          style={{ width: 140 }}
          value={basis}
          disabled={!editable}
          onChange={setBasis}
          options={[
            { value: "shipped", label: "出貨日起算" },
            { value: "accepted", label: "驗收日起算" },
          ]}
          data-testid="warranty-basis"
        />
        <Input placeholder="說明（例如：主軸另保 24 個月）" style={{ width: 280 }} value={note} disabled={!editable} onChange={(e) => setNote(e.target.value)} />
        {editable && (
          <Button type="primary" loading={busy} onClick={() => save()} data-testid="warranty-policy-save">
            儲存
          </Button>
        )}
        {editable && p.defined && (
          <Popconfirm title="刪除機種規則，改用系統預設？" onConfirm={() => save(true)}>
            <Button>改用系統預設</Button>
          </Popconfirm>
        )}
      </Space>
      <Typography.Paragraph type="secondary" style={{ margin: "8px 0 0" }}>
        {p.defined ? "已設定機種規則。" : `目前使用系統預設：${p.default.months} 個月、${p.default.basis === "accepted" ? "驗收日" : "出貨日"}起算。`}
        個別機台可在機台頁覆寫到期日。
      </Typography.Paragraph>
    </Card>
  );
}
