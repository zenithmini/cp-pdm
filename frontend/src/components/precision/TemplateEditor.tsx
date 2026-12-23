"use client";

// P97：機種精度檢驗範本編輯：項目、分類、種類、容許值、選填；可載入轉台預設項目或從其他機種複製。

import { ArrowDownOutlined, ArrowUpOutlined, CopyOutlined, DeleteOutlined, PlusOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Input, InputNumber, Modal, Select, Space, Switch, Table, Typography } from "antd";
import { useEffect, useState } from "react";
import DocPicker from "@/components/DocPicker";
import {
  api,
  PRECISION_GROUPS,
  PRECISION_KINDS,
  PRECISION_READ_MODES,
  type PrecisionGroup,
  type PrecisionItemBase,
  type PrecisionKind,
  type PrecisionTemplate,
} from "@/lib/api";

const blank = (): PrecisionItemBase => ({
  group: "geometry", name: "", method: "", standard: "", unit: "mm", kind: "value",
  spec_max: null, spec_min: null, spec_a: null, spec_r: null, spec_b: null, required: true, params: {},
});

const num = (v: number | string | null | undefined) => (v === null || v === undefined || v === "" ? null : Number(v));

export default function TemplateEditor({ modelId, canEdit }: { modelId: number; canEdit: boolean }) {
  const { message } = App.useApp();
  const [tpl, setTpl] = useState<PrecisionTemplate | null>(null);
  const [items, setItems] = useState<PrecisionItemBase[]>([]);
  const [head, setHead] = useState({ name: "", description: "", environment: "" });
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [copyOpen, setCopyOpen] = useState(false);
  const [copyFrom, setCopyFrom] = useState<number | null>(null);

  function load(t: PrecisionTemplate) {
    setTpl(t);
    setItems(t.items);
    setHead({ name: t.name, description: t.description, environment: t.environment });
    setDirty(false);
  }
  useEffect(() => {
    api<PrecisionTemplate>(`/api/precision/templates/${modelId}`).then(load).catch((e) => message.error(e.message));
  }, [modelId, message]);

  const set = (i: number, patch: Partial<PrecisionItemBase>) => {
    setItems((o) => o.map((x, j) => (j === i ? { ...x, ...patch } : x)));
    setDirty(true);
  };
  const setP = (i: number, patch: Partial<PrecisionItemBase["params"]>) => set(i, { params: { ...items[i].params, ...patch } });
  const move = (i: number, d: number) => {
    const j = i + d;
    if (j < 0 || j >= items.length) return;
    const n = [...items];
    [n[i], n[j]] = [n[j], n[i]];
    setItems(n);
    setDirty(true);
  };

  async function save() {
    setSaving(true);
    try {
      load(await api<PrecisionTemplate>(`/api/precision/templates/${modelId}`, { method: "PUT", json: { ...head, items } }));
      message.success("範本已儲存");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  if (!tpl) return <Card loading />;
  const ro = !canEdit;
  return (
    <Card
      title={`精度檢驗範本：${tpl.model.doc_number} ${tpl.model.title}`}
      extra={
        <Typography.Text type="secondary">
          {tpl.exists ? `第 ${tpl.rev} 版・${tpl.updated_by ?? ""} ${tpl.updated_at?.slice(0, 10) ?? ""}・已建立 ${tpl.tests} 張檢驗單` : "尚未建立"}
        </Typography.Text>
      }
      data-testid="pt-template"
    >
      {canEdit && (
        <Space wrap style={{ marginBottom: 12 }}>
          <Button
            data-testid="pt-tpl-defaults"
            onClick={async () => {
              const d = await api<{ name: string; environment: string; items: PrecisionItemBase[] }>(`/api/precision/templates/${modelId}/defaults`);
              const apply = () => {
                setItems(d.items);
                setHead((h) => ({ ...h, name: h.name || d.name, environment: h.environment || d.environment }));
                setDirty(true);
              };
              if (items.length) Modal.confirm({ title: "用轉台預設項目取代目前的項目？", content: "按儲存才會生效。", onOk: apply });
              else apply();
            }}
          >
            載入轉台預設項目
          </Button>
          <Button icon={<CopyOutlined />} onClick={() => setCopyOpen(true)}>
            從其他機種複製
          </Button>
          <Button icon={<PlusOutlined />} onClick={() => (setItems((o) => [...o, blank()]), setDirty(true))} data-testid="pt-tpl-add">
            新增項目
          </Button>
        </Space>
      )}
      <Alert type="info" showIcon style={{ marginBottom: 12 }} message="預設項目的容許值是參考值，請依機種規格修改。改範本不影響已建立的檢驗單；選填項目在檢驗單上可以標「不適用」。" />
      <Space direction="vertical" style={{ width: "100%", marginBottom: 12 }}>
        <Input addonBefore="範本名稱" value={head.name} disabled={ro} onChange={(e) => (setHead({ ...head, name: e.target.value }), setDirty(true))} />
        <Input addonBefore="環境與量具要求" value={head.environment} disabled={ro} onChange={(e) => (setHead({ ...head, environment: e.target.value }), setDirty(true))} />
      </Space>
      <Table<PrecisionItemBase>
        size="small"
        rowKey={(_, i) => String(i)}
        pagination={false}
        dataSource={items}
        scroll={{ x: 1300 }}
        data-testid="pt-tpl-items"
        columns={[
          { title: "#", width: 40, render: (_, __, i) => i + 1 },
          { title: "分類", width: 120, render: (_, x, i) => <Select size="small" disabled={ro} value={x.group} style={{ width: 110 }} onChange={(v: PrecisionGroup) => set(i, { group: v })} options={Object.entries(PRECISION_GROUPS).map(([value, label]) => ({ value, label }))} /> },
          { title: "項目", width: 200, render: (_, x, i) => <Input size="small" disabled={ro} value={x.name} onChange={(e) => set(i, { name: e.target.value })} data-testid="pt-tpl-name" /> },
          {
            title: "種類",
            width: 170,
            render: (_, x, i) => (
              <Select size="small" disabled={ro} value={x.kind} style={{ width: 160 }} popupMatchSelectWidth={false}
                onChange={(v: PrecisionKind) => set(i, { kind: v, params: v === "iso230" ? { targets: [0, 90, 180, 270], runs: 5, unit: "arcsec" } : v === "readings" ? { mode: "tir", points: 8 } : {} })}
                options={Object.entries(PRECISION_KINDS).map(([value, label]) => ({ value, label }))} />
            ),
          },
          {
            title: "設定",
            width: 230,
            render: (_, x, i) =>
              x.kind === "iso230" ? (
                <Space direction="vertical" size={2}>
                  <Input size="small" disabled={ro} addonBefore="目標°" value={(x.params.targets ?? []).join(",")}
                    onChange={(e) => setP(i, { targets: e.target.value.split(/[,，\s]+/).filter(Boolean).map(Number) })} />
                  <InputNumber size="small" disabled={ro} addonBefore="往返" min={2} max={10} value={x.params.runs ?? 5} onChange={(v) => setP(i, { runs: Number(v) || 5 })} />
                </Space>
              ) : x.kind === "readings" ? (
                <Space size={2}>
                  <Select size="small" disabled={ro} value={x.params.mode ?? "tir"} style={{ width: 120 }} onChange={(v) => setP(i, { mode: v })} options={Object.entries(PRECISION_READ_MODES).map(([value, label]) => ({ value, label }))} />
                  <InputNumber size="small" disabled={ro} addonAfter="點" min={0} value={x.params.points ?? 0} style={{ width: 90 }} onChange={(v) => setP(i, { points: Number(v) || 0 })} />
                </Space>
              ) : x.kind === "temp" ? (
                <Input size="small" disabled={ro} addonBefore="感測器" value={(x.params.sensors ?? []).join("、")} onChange={(e) => setP(i, { sensors: e.target.value.split(/[、,，]/).map((s) => s.trim()).filter(Boolean) })} />
              ) : x.kind === "stiffness" ? (
                <Select size="small" disabled={ro} value={x.params.disp_unit ?? "arcmin"} style={{ width: 140 }} onChange={(v) => setP(i, { disp_unit: v })} options={[{ value: "arcmin", label: "角位移 arcmin" }, { value: "arcsec", label: "角位移 arcsec" }]} />
              ) : null,
          },
          {
            title: "容許值",
            width: 230,
            render: (_, x, i) =>
              x.kind === "iso230" ? (
                <Space size={2}>
                  {(["spec_a", "spec_r", "spec_b"] as const).map((k) => (
                    <InputNumber key={k} size="small" disabled={ro} placeholder={k.slice(5).toUpperCase()} value={x[k]} style={{ width: 70 }} onChange={(v) => set(i, { [k]: num(v) })} />
                  ))}
                </Space>
              ) : (
                <Space size={2}>
                  <InputNumber size="small" disabled={ro} placeholder="下限" value={x.spec_min} style={{ width: 90 }} onChange={(v) => set(i, { spec_min: num(v) })} />
                  <InputNumber size="small" disabled={ro} placeholder="上限" value={x.spec_max} style={{ width: 90 }} onChange={(v) => set(i, { spec_max: num(v) })} data-testid="pt-tpl-max" />
                </Space>
              ),
          },
          { title: "單位", width: 80, render: (_, x, i) => <Input size="small" disabled={ro} value={x.unit} onChange={(e) => set(i, { unit: e.target.value })} /> },
          { title: "標準", width: 130, render: (_, x, i) => <Input size="small" disabled={ro} value={x.standard} onChange={(e) => set(i, { standard: e.target.value })} /> },
          { title: "量測方法", width: 260, render: (_, x, i) => <Input.TextArea size="small" disabled={ro} autoSize={{ maxRows: 3 }} value={x.method} onChange={(e) => set(i, { method: e.target.value })} /> },
          { title: "必填", width: 60, render: (_, x, i) => <Switch size="small" disabled={ro} checked={x.required} onChange={(v) => set(i, { required: v })} /> },
          {
            title: "",
            width: 100,
            fixed: "right",
            render: (_, __, i) =>
              canEdit && (
                <Space size={0}>
                  <Button size="small" type="text" icon={<ArrowUpOutlined />} onClick={() => move(i, -1)} aria-label="上移" />
                  <Button size="small" type="text" icon={<ArrowDownOutlined />} onClick={() => move(i, 1)} aria-label="下移" />
                  <Button size="small" type="text" danger icon={<DeleteOutlined />} onClick={() => (setItems((o) => o.filter((_, j) => j !== i)), setDirty(true))} aria-label="刪除" />
                </Space>
              ),
          },
        ]}
      />
      {canEdit && (
        <div style={{ marginTop: 12 }}>
          <Button type="primary" disabled={!dirty || !items.length} loading={saving} onClick={save} data-testid="pt-tpl-save">
            儲存範本
          </Button>
        </div>
      )}
      <Modal
        title="從其他機種複製範本"
        open={copyOpen}
        onCancel={() => setCopyOpen(false)}
        okButtonProps={{ disabled: !copyFrom }}
        onOk={async () => {
          try {
            load(await api<PrecisionTemplate>(`/api/precision/templates/${modelId}/copy-from/${copyFrom}`, { method: "POST" }));
            setCopyOpen(false);
            message.success("已複製");
          } catch (e) {
            message.error((e as Error).message);
          }
        }}
      >
        <DocPicker value={copyFrom ? [copyFrom] : []} onChange={(ids) => setCopyFrom(ids[ids.length - 1] ?? null)} placeholder="來源機種（頂層組立）" />
      </Modal>
    </Card>
  );
}
