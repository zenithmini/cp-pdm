"use client";

import { App, AutoComplete, Button, Col, Form, Input, InputNumber, Modal, Row, Space, Typography } from "antd";
import { useEffect, useMemo, useState } from "react";
import TranslationCard from "@/components/TranslationCard";
import ReuseSuggest from "@/components/ReuseSuggest";
import { api, type Item, type ReuseCandidate, type ItemFieldsIn, type Material, type ProcessOption } from "@/lib/api";

const norm = (s?: string) => (s ?? "").replace(/\s/g, "").toUpperCase();

type Values = ItemFieldsIn & { number?: string };

/** 料號新增／編輯。新增時 initial 可帶建議值（文件頁）。 */
export default function ItemFormModal({
  open,
  item,
  initial,
  categories = [],
  onClose,
  onSaved,
}: {
  open: boolean;
  item: Item | null;
  initial?: Values | null;
  categories?: string[];
  onClose: () => void;
  onSaved: (i: Item) => void;
}) {
  const { message, modal } = App.useApp();
  const [form] = Form.useForm<Values>();
  const [saving, setSaving] = useState(false);
  const [materials, setMaterials] = useState<Material[]>([]);
  const [options, setOptions] = useState<ProcessOption[]>([]);
  const [volume, setVolume] = useState<number | null>(null);
  const materialText = Form.useWatch("material", form);
  const nameText = (Form.useWatch("name", form) as string | undefined) ?? "";
  const specText = (Form.useWatch("spec", form) as string | undefined) ?? "";
  const numberText = (Form.useWatch("number", form) as string | undefined) ?? "";
  const [similar, setSimilar] = useState<ReuseCandidate[]>([]);
  const mat = useMemo(() => materials.find((m) => norm(m.code) === norm(materialText)), [materials, materialText]);

  useEffect(() => {
    if (!open) return;
    api<{ items: Material[] }>("/api/materials")
      .then((r) => setMaterials(r.items))
      .catch(() => {});
    api<ProcessOption[]>("/api/process-options")
      .then(setOptions)
      .catch(() => {});
    setVolume(null);
    form.resetFields();
    form.setFieldsValue(item ? { ...item } : { unit: "PCS", ...(initial ?? {}) });
  }, [open, item, initial, form]);

  async function save() {
    const v = await form.validateFields();
    // 新增時已有很像的料號：提醒一次（不擋）
    const near = item ? [] : similar.filter((c) => (c.score ?? 0) >= 0.8 && !norm(v.number).startsWith(norm(c.number)));
    if (near.length) {
      const ok = await new Promise<boolean>((resolve) =>
        modal.confirm({
          title: "已有相似的料號",
          content: `已有 ${near.map((c) => `${c.number} ${c.name}`).slice(0, 3).join("、")}，確定要另外建檔？`,
          okText: "仍要建檔",
          cancelText: "取消",
          onOk: () => resolve(true),
          onCancel: () => resolve(false),
        }),
      );
      if (!ok) return;
    }
    const body = {
      name: v.name?.trim() ?? "",
      spec: v.spec ?? "",
      material: v.material ?? "",
      unit: v.unit || "PCS",
      category: v.category ?? "",
      weight: v.weight ?? null,
      note: v.note ?? "",
      heat_treatment: v.heat_treatment ?? "",
      surface_treatment: v.surface_treatment ?? "",
      unit_cost: v.unit_cost ?? null,
    };
    setSaving(true);
    try {
      const r = item
        ? await api<Item>(`/api/items/${item.id}`, { method: "PUT", json: body })
        : await api<Item>("/api/items", { method: "POST", json: { ...body, number: v.number } });
      message.success(item ? "已儲存" : `已建立料號 ${r.number}`);
      r.warnings?.forEach((w) => message.warning(w));
      onClose();
      onSaved(r);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal title={item ? `編輯料號 ${item.number}` : "建立料號"} open={open} onOk={save} confirmLoading={saving} onCancel={onClose} width={680}>
      <Form form={form} layout="vertical">
        {!item && (
          <Form.Item
            name="number"
            label="料號（圖號主體）"
            extra="輸入圖號主體或完整圖號都可以，例如 RSH320AB00 或 RSH320AB0000；必須已有這個圖號的圖面或 3D"
            rules={[{ required: true, whitespace: true, message: "請輸入料號" }]}
          >
            <Input placeholder="RSH320AB00" maxLength={40} />
          </Form.Item>
        )}
        <Form.Item name="name" label="品名" rules={[{ required: !!item, whitespace: true, message: "請輸入品名" }]} extra={item ? undefined : "空白時用圖面標題"}>
          <Input maxLength={200} />
        </Form.Item>
        <Row gutter={12}>
          <Col span={12}>
            <Form.Item name="spec" label="規格">
              <Input maxLength={255} placeholder="例如 t=2, 300×200" />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item
              name="material"
              label="材質"
              extra={
                mat ? (
                  <span data-testid="item-density">
                    {mat.name} · 密度 {mat.density} g/cm³{mat.price_per_kg != null ? ` · ${mat.price_per_kg} 元/kg` : ""}
                    {!mat.is_active && "（已停用）"}
                  </span>
                ) : materialText ? (
                  "不在材料主檔：無法換算重量與估價"
                ) : undefined
              }
            >
              <AutoComplete
                maxLength={100}
                placeholder="例如 S45C"
                filterOption={(input, o) => norm(String(o?.value)).includes(norm(input)) || String(o?.label ?? "").includes(input)}
                options={materials
                  .filter((m) => m.is_active)
                  .map((m) => ({ value: m.code, label: `${m.code}　${m.name}` }))}
                data-testid="item-material"
              />
            </Form.Item>
          </Col>
        </Row>
        <Row gutter={12}>
          <Col span={8}>
            <Form.Item name="unit" label="單位">
              <AutoComplete options={["PCS", "SET", "KG", "M"].map((u) => ({ value: u }))} maxLength={16} />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="category" label="類別">
              <AutoComplete options={categories.map((c) => ({ value: c }))} filterOption maxLength={100} placeholder="例如 鈑金件" />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="weight" label="重量（kg）">
              <InputNumber min={0} step={0.1} style={{ width: "100%" }} data-testid="item-weight" />
            </Form.Item>
          </Col>
        </Row>
        {mat && (
          <div style={{ marginTop: -8, marginBottom: 16 }}>
            <Space>
              <Typography.Text type="secondary">用體積換算重量</Typography.Text>
              <InputNumber
                min={0}
                value={volume}
                onChange={(v) => setVolume(v)}
                addonAfter="cm³"
                style={{ width: 180 }}
                placeholder="CAD 量測的體積"
                data-testid="item-volume"
              />
              <Button
                disabled={!volume}
                onClick={() => form.setFieldValue("weight", Math.round((volume ?? 0) * mat.density) / 1000)}
                data-testid="item-volume-apply"
              >
                換算（× {mat.density}）
              </Button>
            </Space>
          </div>
        )}
        <Row gutter={12}>
          <Col span={8}>
            <Form.Item name="heat_treatment" label="熱處理">
              <AutoComplete
                allowClear
                maxLength={100}
                filterOption
                options={options.filter((o) => o.kind === "heat" && o.is_active).map((o) => ({ value: o.name }))}
                data-testid="item-heat"
              />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="surface_treatment" label="表面處理">
              <AutoComplete
                allowClear
                maxLength={100}
                filterOption
                options={options.filter((o) => o.kind === "surface" && o.is_active).map((o) => ({ value: o.name }))}
                data-testid="item-surface"
              />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="unit_cost" label="自製件單價（估，元）" tooltip="空白時依 重量 ×（材料＋處理每公斤單價）估算">
              <InputNumber min={0} step={10} style={{ width: "100%" }} data-testid="item-unit-cost" />
            </Form.Item>
          </Col>
        </Row>
        <Form.Item name="note" label="備註">
          <Input.TextArea rows={2} />
        </Form.Item>
        {!item && open && (
          <ReuseSuggest
            query={{ kind: "item", name: nameText, spec: specText, material: materialText ?? "" }}
            onResult={(r) => setSimilar(r.filter((c) => !norm(numberText).startsWith(norm(c.number))))}
            testid="item-reuse"
          />
        )}
      </Form>
      {item && <TranslationCard kind="item" id={item.id} editable />}
    </Modal>
  );
}
