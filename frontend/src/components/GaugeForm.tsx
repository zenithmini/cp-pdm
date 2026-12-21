"use client";

import { App, Checkbox, DatePicker, Input, InputNumber, Modal, Select, Space, Typography } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import { useEffect, useState } from "react";
import DocPicker from "@/components/DocPicker";
import { api, type DocRef, type GaugeDetail, type User } from "@/lib/api";

const KINDS = [
  { value: "gauge", label: "量具" },
  { value: "instrument", label: "儀器" },
  { value: "fixture", label: "治具" },
  { value: "checking", label: "檢具" },
];
const CAL = [
  { value: "external", label: "外校" },
  { value: "internal", label: "內校" },
  { value: "none", label: "免校正" },
];
const measuring = (k: string) => k === "gauge" || k === "instrument";

/** 新增／編輯量具與治具（P79）。 */
export default function GaugeForm({ open, onClose, initial, onSaved }: {
  open: boolean;
  onClose: () => void;
  initial?: GaugeDetail | null;
  onSaved: (g: GaugeDetail) => void;
}) {
  const { message } = App.useApp();
  const [f, setF] = useState<Record<string, unknown>>({});
  const [users, setUsers] = useState<User[]>([]);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (!open) return;
    setF(
      initial
        ? {
            number: initial.number, name: initial.name, kind: initial.kind, spec: initial.spec, maker: initial.maker, model_no: initial.model_no,
            serial_no: initial.serial_no, location: initial.location, owner_id: initial.owner?.id ?? null, cal_type: initial.cal_type,
            cal_interval_days: initial.cal_interval_days, check_interval_days: initial.check_interval_days, is_standard: initial.is_standard,
            document_id: initial.document?.id ?? null, notes: initial.notes,
          }
        : { kind: "gauge", cal_type: "external", cal_interval_days: 365 },
    );
    if (!users.length) api<User[]>("/api/users").then((u) => setUsers(u.filter((x) => x.is_active))).catch(() => undefined);
  }, [open, initial, users.length]);
  const set = (k: string, v: unknown) => setF((p) => ({ ...p, [k]: v }));
  const kind = String(f.kind ?? "gauge");
  const docInit = initial?.document
    ? [{ id: initial.document.id, doc_number: initial.document.full_number, title: initial.document.title, doc_type: "drawing_2d", state: "released", revision: "" } as DocRef]
    : [];
  async function save() {
    setSaving(true);
    try {
      const g = initial
        ? await api<GaugeDetail>(`/api/gauges/${initial.id}`, { method: "PATCH", json: f })
        : await api<GaugeDetail>("/api/gauges", { method: "POST", json: f });
      message.success(initial ? "已儲存" : `已建立 ${g.number}`);
      onSaved(g);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }
  const row = (label: string, el: React.ReactNode) => (
    <div style={{ display: "grid", gridTemplateColumns: "110px 1fr", alignItems: "center", gap: 8 }}>
      <span>{label}</span>
      {el}
    </div>
  );
  return (
    <Modal title={initial ? `編輯 ${initial.number}` : "新增量具／治具"} open={open} onCancel={onClose} onOk={save} okText="儲存"
      confirmLoading={saving} width={640} destroyOnClose>
      <Space direction="vertical" style={{ width: "100%" }} size={8}>
        {row("種類", <Select value={kind} options={KINDS} onChange={(v) => set("kind", v)} disabled={!!initial} data-testid="gauge-kind" style={{ width: 160 }} />)}
        {row("編號", <Input value={String(f.number ?? "")} placeholder="空白自動給 GA-流水號" onChange={(e) => set("number", e.target.value)} data-testid="gauge-number" />)}
        {row("名稱", <Input value={String(f.name ?? "")} onChange={(e) => set("name", e.target.value)} data-testid="gauge-name" />)}
        {row("規格", <Input value={String(f.spec ?? "")} placeholder="量程、解析度、精度" onChange={(e) => set("spec", e.target.value)} />)}
        {row("廠牌／型號", (
          <Space.Compact style={{ width: "100%" }}>
            <Input value={String(f.maker ?? "")} placeholder="廠牌" onChange={(e) => set("maker", e.target.value)} />
            <Input value={String(f.model_no ?? "")} placeholder="型號" onChange={(e) => set("model_no", e.target.value)} />
            <Input value={String(f.serial_no ?? "")} placeholder="序號" onChange={(e) => set("serial_no", e.target.value)} />
          </Space.Compact>
        ))}
        {row("位置", <Input value={String(f.location ?? "")} onChange={(e) => set("location", e.target.value)} />)}
        {row("保管人", (
          <Select allowClear showSearch optionFilterProp="label" value={(f.owner_id as number) ?? undefined} onChange={(v) => set("owner_id", v ?? null)}
            options={users.map((u) => ({ value: u.id, label: u.display_name || u.username }))} style={{ width: 220 }} />
        ))}
        {measuring(kind) ? (
          <>
            {row("校正方式", <Select value={String(f.cal_type ?? "external")} options={CAL} onChange={(v) => set("cal_type", v)} style={{ width: 160 }} data-testid="gauge-cal-type" />)}
            {f.cal_type !== "none" &&
              row("校正週期", <InputNumber min={1} max={3650} value={(f.cal_interval_days as number) ?? null} addonAfter="天" onChange={(v) => set("cal_interval_days", v)} />)}
            {!initial && f.cal_type !== "none" &&
              row("下次校正日", (
                <Space>
                  <DatePicker value={f.next_due_on ? dayjs(String(f.next_due_on)) : null} onChange={(v: Dayjs | null) => set("next_due_on", v ? v.format("YYYY-MM-DD") : null)} data-testid="gauge-next-due" />
                  <Typography.Text type="secondary">已有證書時填；未填表示尚未校正</Typography.Text>
                </Space>
              ))}
            {row("標準件", <Checkbox checked={!!f.is_standard} onChange={(e) => set("is_standard", e.target.checked)} data-testid="gauge-standard">可做為內校的標準件（塊規、環規等）</Checkbox>)}
          </>
        ) : (
          <>
            {row("對應圖號", <DocPicker maxCount={1} value={f.document_id ? [f.document_id as number] : []} initial={docInit}
              onChange={(ids) => set("document_id", ids[0] ?? null)} />)}
            {row("點檢週期", <InputNumber min={1} max={3650} value={(f.check_interval_days as number) ?? null} addonAfter="天" onChange={(v) => set("check_interval_days", v)} data-testid="gauge-check-days" />)}
          </>
        )}
        {row("備註", <Input.TextArea rows={2} value={String(f.notes ?? "")} onChange={(e) => set("notes", e.target.value)} />)}
      </Space>
    </Modal>
  );
}
