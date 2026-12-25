"use client";

import { ArrowDownOutlined, ArrowUpOutlined, DeleteOutlined, PlusOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Form, Input, InputNumber, Modal, Select, Space, Switch, Typography } from "antd";
import { useEffect, useState } from "react";
import { api, DOC_TYPES, SEGMENT_TYPES, type NumberRule, type RuleSegment, type SegmentType } from "@/lib/api";

type EditSeg = RuleSegment & { optionsText?: string };

const toEdit = (s: RuleSegment): EditSeg =>
  s.type === "select" ? { ...s, optionsText: (s.options ?? []).map((o) => (o.label ? `${o.value} ${o.label}` : o.value)).join("\n") } : { ...s };

function fromEdit(s: EditSeg): RuleSegment {
  if (s.type === "select") {
    const options = (s.optionsText ?? "")
      .split("\n")
      .map((l) => l.trim())
      .filter(Boolean)
      .map((l) => {
        const [value, ...rest] = l.split(/\s+/);
        return { value, label: rest.join(" ") };
      });
    return { type: "select", label: s.label ?? "", options };
  }
  if (s.type === "text") return { type: "text", value: s.value ?? "" };
  if (s.type === "input") return { type: "input", label: s.label ?? "", length: s.length ?? 2, pattern: s.pattern ?? "" };
  if (s.type === "seq") return { type: "seq", width: s.width ?? 2, start: s.start ?? 0 };
  return { type: "project" };
}

function example(segs: EditSeg[]) {
  return segs
    .map((s) => {
      const f = fromEdit(s);
      if (f.type === "text") return f.value || "?";
      if (f.type === "select") return f.options?.[0]?.value ?? "?";
      if (f.type === "project") return "PRJ";
      if (f.type === "input") return "X".repeat(f.length ?? 0);
      return String(f.start ?? 0).padStart(f.width ?? 1, "0");
    })
    .join("");
}

const NEW: Record<SegmentType, EditSeg> = {
  text: { type: "text", value: "" },
  select: { type: "select", label: "", optionsText: "" },
  project: { type: "project" },
  input: { type: "input", label: "", length: 2, pattern: "" },
  seq: { type: "seq", width: 2, start: 0 },
};

/** 編碼規則編輯：分段可以新增、刪除、上下移動，即時顯示範例。 */
export default function NumberRuleModal({ rule, open, onClose, onSaved }: { rule: NumberRule | null; open: boolean; onClose: () => void; onSaved: () => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [segs, setSegs] = useState<EditSeg[]>([]);
  const [busy, setBusy] = useState(false);
  const locked = !!rule && rule.issued > 0;

  useEffect(() => {
    if (!open) return;
    setSegs(
      rule
        ? rule.segments.map(toEdit)
        : [{ type: "text", value: "" }, { type: "select", label: "部位", optionsText: "" }, { type: "seq", width: 2, start: 0 }],
    );
    form.setFieldsValue(
      rule
        ? { name: rule.name, description: rule.description, doc_types: rule.doc_types, is_active: rule.is_active, sort: rule.sort }
        : { name: "", description: "", doc_types: ["model_3d", "drawing_2d"], is_active: true, sort: 0 },
    );
  }, [open, rule, form]);

  const set = (i: number, patch: Partial<EditSeg>) => setSegs((s) => s.map((x, j) => (j === i ? { ...x, ...patch } : x)));
  const move = (i: number, d: number) =>
    setSegs((s) => {
      const n = [...s];
      [n[i], n[i + d]] = [n[i + d], n[i]];
      return n;
    });

  async function save() {
    const v = await form.validateFields().catch(() => null);
    if (!v) return;
    setBusy(true);
    try {
      await api(rule ? `/api/number-rules/${rule.id}` : "/api/number-rules", {
        method: rule ? "PUT" : "POST",
        json: { ...v, segments: segs.map(fromEdit) },
      });
      message.success("已儲存編碼規則");
      onSaved();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal title={rule ? `編輯規則：${rule.name}` : "新增編碼規則"} open={open} onOk={save} okText="儲存" confirmLoading={busy} onCancel={onClose} width={760} destroyOnHidden>
      {locked && (
        <Alert
          style={{ marginBottom: 12 }}
          type="info"
          showIcon
          message={`這個規則已經發出 ${rule!.issued} 個號碼`}
          description="分段結構不能再改，只能改名稱、說明、適用類型、新增下拉選項或停用。要換新的編碼方式請另外建立規則。"
        />
      )}
      <Form form={form} layout="vertical">
        <Space align="start" wrap>
          <Form.Item name="name" label="規則名稱" rules={[{ required: true, message: "請填寫名稱" }]}>
            <Input aria-label="規則名稱" style={{ width: 240 }} />
          </Form.Item>
          <Form.Item name="doc_types" label="適用類型（不選＝全部）">
            <Select aria-label="適用類型" mode="multiple" style={{ width: 300 }} options={Object.entries(DOC_TYPES).map(([value, label]) => ({ value, label }))} />
          </Form.Item>
          <Form.Item name="sort" label="排序">
            <InputNumber style={{ width: 80 }} />
          </Form.Item>
          <Form.Item name="is_active" label="啟用" valuePropName="checked">
            <Switch />
          </Form.Item>
        </Space>
        <Form.Item name="description" label="說明（申請時顯示）">
          <Input.TextArea rows={2} placeholder="例：RSH320 機型零件。部位 AB 主體、AC 蓋板。" />
        </Form.Item>
      </Form>
      <Typography.Text strong>分段</Typography.Text>
      <Space direction="vertical" style={{ width: "100%", marginTop: 8 }}>
        {segs.map((s, i) => (
          <Card key={i} size="small" data-testid={`segment-${i}`} styles={{ body: { padding: 8 } }}>
            <Space align="start" wrap>
              <Select
                aria-label={`第 ${i + 1} 段種類`}
                value={s.type}
                disabled={locked}
                style={{ width: 120 }}
                onChange={(t: SegmentType) => setSegs((x) => x.map((y, j) => (j === i ? { ...NEW[t] } : y)))}
                options={Object.entries(SEGMENT_TYPES).map(([value, label]) => ({ value, label }))}
              />
              {s.type === "text" && (
                <Input aria-label={`第 ${i + 1} 段文字`} disabled={locked} placeholder="例：RSH320" value={s.value} onChange={(e) => set(i, { value: e.target.value.toUpperCase() })} style={{ width: 160 }} />
              )}
              {s.type === "select" && (
                <>
                  <Input aria-label={`第 ${i + 1} 段名稱`} placeholder="欄位名稱，例：部位" value={s.label} onChange={(e) => set(i, { label: e.target.value })} style={{ width: 140 }} />
                  <Input.TextArea
                    aria-label={`第 ${i + 1} 段選項`}
                    placeholder={"每行一個：代碼 說明\nAB 主體\nAC 蓋板"}
                    autoSize={{ minRows: 2, maxRows: 6 }}
                    value={s.optionsText}
                    onChange={(e) => set(i, { optionsText: e.target.value })}
                    style={{ width: 260 }}
                  />
                </>
              )}
              {s.type === "project" && <Typography.Text type="secondary">申請時選專案，帶入專案代碼</Typography.Text>}
              {s.type === "input" && (
                <>
                  <Input aria-label={`第 ${i + 1} 段名稱`} placeholder="欄位名稱" value={s.label} onChange={(e) => set(i, { label: e.target.value })} style={{ width: 120 }} />
                  <InputNumber aria-label={`第 ${i + 1} 段長度`} disabled={locked} min={1} max={10} addonAfter="碼" value={s.length} onChange={(v) => set(i, { length: v ?? 1 })} style={{ width: 100 }} />
                  <Input aria-label={`第 ${i + 1} 段格式`} disabled={locked} placeholder="格式（正規表示式，選填）" value={s.pattern} onChange={(e) => set(i, { pattern: e.target.value })} style={{ width: 200 }} />
                </>
              )}
              {s.type === "seq" && (
                <>
                  <InputNumber aria-label="流水號位數" disabled={locked} min={1} max={8} addonAfter="位" value={s.width} onChange={(v) => set(i, { width: v ?? 1 })} style={{ width: 100 }} />
                  <InputNumber aria-label="流水號起始值" disabled={locked} min={0} addonBefore="從" value={s.start} onChange={(v) => set(i, { start: v ?? 0 })} style={{ width: 120 }} />
                </>
              )}
              {!locked && (
                <Space size={0}>
                  <Button type="text" size="small" aria-label="上移" icon={<ArrowUpOutlined />} disabled={i === 0} onClick={() => move(i, -1)} />
                  <Button type="text" size="small" aria-label="下移" icon={<ArrowDownOutlined />} disabled={i === segs.length - 1} onClick={() => move(i, 1)} />
                  <Button type="text" size="small" danger aria-label="刪除分段" icon={<DeleteOutlined />} onClick={() => setSegs((x) => x.filter((_, j) => j !== i))} />
                </Space>
              )}
            </Space>
          </Card>
        ))}
        {!locked && (
          <Select<SegmentType>
            aria-label="新增分段"
            placeholder={
              <span>
                <PlusOutlined /> 新增分段
              </span>
            }
            value={null as unknown as SegmentType}
            style={{ width: 160 }}
            onChange={(t) => setSegs((x) => [...x, { ...NEW[t] }])}
            options={Object.entries(SEGMENT_TYPES).map(([value, label]) => ({ value, label }))}
          />
        )}
        <Typography.Text>
          範例：<Typography.Text code data-testid="rule-example">{example(segs)}</Typography.Text>
          {segs.length > 0 && !segs.some((s) => s.type === "seq") && (
            <Typography.Text type="secondary" style={{ marginLeft: 8, fontSize: 12 }}>
              沒有流水號：每個組合只有一個號碼。
            </Typography.Text>
          )}
          <Typography.Text type="secondary" style={{ marginLeft: 8, fontSize: 12 }}>
            號碼是圖號主體，圖面與 3D 上傳時再接版次（例：{example(segs)}00）
          </Typography.Text>
        </Typography.Text>
      </Space>
    </Modal>
  );
}
