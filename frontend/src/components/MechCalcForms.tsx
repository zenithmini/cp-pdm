"use client";

import { LinkOutlined, UploadOutlined } from "@ant-design/icons";
import { App, Button, Col, Input, InputNumber, Row, Select, Space, Tag, Tooltip, Typography } from "antd";
import { useEffect, useState } from "react";
import { api, type CommonFit, type FitParse, type Material, type MechField, type MechToolDef, type MechTools, type MechValue } from "@/lib/api";

export type MechValues = Record<string, MechValue>;

export function defaults(tool: MechToolDef): MechValues {
  return Object.fromEntries(tool.fields.map((f) => [f.key, f.default ?? null]));
}

const STRENGTH = ["yield_strength", "tensile_strength", "elastic_modulus", "shear_modulus"];

function FieldInput({
  f,
  value,
  onChange,
  materials,
}: {
  f: MechField;
  value: MechValue;
  onChange: (v: MechValue) => void;
  materials: Material[];
}) {
  const testid = `mech-f-${f.key}`;
  if (f.type === "textarea")
    return (
      <Space direction="vertical" style={{ width: "100%" }} size={4}>
        <Input.TextArea
          value={value === null ? "" : String(value)}
          onChange={(e) => onChange(e.target.value)}
          autoSize={{ minRows: 6, maxRows: 16 }}
          style={{ fontFamily: "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace", fontSize: 12 }}
          data-testid={testid}
        />
        <span>
          <input
            type="file"
            accept=".csv,.txt,.tsv,text/csv,text/plain"
            style={{ display: "none" }}
            data-testid={`${testid}-file`}
            onChange={async (e) => {
              const file = e.target.files?.[0];
              if (file) onChange((await file.text()).replace(/^\uFEFF/, ""));
              e.target.value = "";
            }}
          />
          <Button size="small" icon={<UploadOutlined />} onClick={(e) => (e.currentTarget.previousElementSibling as HTMLInputElement | null)?.click()}>
            上傳 CSV／TXT
          </Button>
        </span>
      </Space>
    );
  if (f.type === "select")
    return (
      <Select
        showSearch
        allowClear={!f.required}
        placeholder={f.required ? undefined : "選填"}
        optionFilterProp="label"
        style={{ width: "100%" }}
        value={value === null || value === "" ? undefined : String(value)}
        onChange={(v) => onChange(v ?? null)}
        options={f.options}
        data-testid={testid}
      />
    );
  if (f.type === "material")
    return (
      <Select
        allowClear
        showSearch
        placeholder="選材料"
        style={{ width: "100%" }}
        value={value ? String(value) : undefined}
        onChange={(v) => onChange(v ?? "")}
        options={materials.map((m) => ({ value: m.code, label: `${m.code} ${m.name}` }))}
        data-testid={testid}
      />
    );
  return (
    <InputNumber
      style={{ width: "100%" }}
      value={value === null || value === "" ? null : Number(value)}
      onChange={(v) => onChange(v ?? null)}
      addonAfter={f.unit || undefined}
      placeholder={f.required ? "" : "選填"}
      data-testid={testid}
    />
  );
}

/** 依後端欄位定義產生的計算表單；帶入的欄位標示來源，O 型環可套用建議溝尺寸，油封列出常用尺寸。 */
export default function MechCalcForm({
  tool,
  meta,
  values,
  onChange,
  sources,
  onSourceClear,
}: {
  tool: MechToolDef;
  meta: MechTools;
  values: MechValues;
  onChange: (v: MechValues) => void;
  sources: Record<string, string>;
  onSourceClear: (keys: string[]) => void;
}) {
  const { message } = App.useApp();
  const [materials, setMaterials] = useState<Material[]>([]);
  useEffect(() => {
    if (tool.fields.some((f) => f.type === "material"))
      api<{ items: Material[] }>("/api/materials")
        .then((r) => setMaterials(r.items.filter((m) => m.is_active)))
        .catch(() => setMaterials([]));
  }, [tool]);

  const set = async (key: string, v: MechValue) => {
    const next = { ...values, [key]: v };
    const isMat = tool.fields.find((f) => f.key === key)?.type === "material";
    // material → 強度欄位；shaft_material → shaft_ 開頭的強度欄位
    const prefix = isMat ? key.slice(0, -"material".length) : "";
    if (isMat && v) {
      try {
        const st = await api<Record<string, number | null>>(`/api/mech-calc/material/${encodeURIComponent(String(v))}`);
        const keys = tool.fields.map((f) => f.key).filter((k) => k.startsWith(prefix) && STRENGTH.includes(k.slice(prefix.length)));
        const val = (k: string) => st[k.slice(prefix.length)];
        const missing = keys.filter((k) => val(k) === null || val(k) === undefined);
        for (const k of keys) if (val(k) !== null && val(k) !== undefined) next[k] = val(k);
        if (missing.length) message.warning(`材料 ${v} 沒有${missing.map((k) => tool.fields.find((f) => f.key === k)?.label).join("、")}，請手動填寫`);
      } catch (e) {
        message.error((e as Error).message);
      }
    }
    onSourceClear(isMat ? [] : [key]);
    onChange(next);
  };

  const fitTool = tool.key === "fit" || tool.key === "press_fit";
  const [common, setCommon] = useState<CommonFit[]>([]);
  const [spec, setSpec] = useState("");
  useEffect(() => {
    if (fitTool)
      api<{ items: CommonFit[] }>("/api/fits/common?active=true")
        .then((r) => setCommon(r.items))
        .catch(() => setCommon([]));
  }, [fitTool]);
  const sizeKey = tool.key === "fit" ? "size" : "d";
  const applySpec = async () => {
    try {
      const p = await api<FitParse>(`/api/fits/parse?text=${encodeURIComponent(spec)}`);
      const next: MechValues = { ...values, [sizeKey]: p.size };
      if (p.hole && p.shaft) Object.assign(next, { hole: p.hole, shaft: p.shaft });
      else if (p.code) next[/^[A-Z]/.test(p.code) ? "hole" : "shaft"] = p.code;
      if (tool.key === "press_fit") next.mode = "grade";
      onChange(next);
    } catch (e) {
      message.error((e as Error).message);
    }
  };

  const suggest = async () => {
    if (!values.size || values.size === "custom") {
      message.warning("自訂尺寸沒有建議溝尺寸，請直接填寫");
      return;
    }
    try {
      const s = await api<Record<string, number | null>>(
        `/api/mech-calc/oring-suggest?size=${values.size}&usage=${values.usage}&backups=${values.backups ?? 0}`,
      );
      onChange({ ...values, mate_dia: s.mate_dia, groove_dia: s.groove_dia, width: s.width, depth: s.depth });
    } catch (e) {
      message.error((e as Error).message);
    }
  };

  const hidden = (f: MechField) => {
    if (Object.entries(f.show ?? {}).some(([k, vals]) => !vals.includes(String(values[k] ?? "")))) return true;
    if (tool.key === "oring") {
      if (values.size !== "custom" && (f.key === "d1" || f.key === "d2")) return true;
      if (values.usage === "face" && ["mate_dia", "groove_dia", "gap"].includes(f.key)) return true;
      if (values.usage !== "face" && f.key === "depth") return true;
    }
    return false;
  };
  const seals = tool.key === "oil_seal" && values.d ? meta.seal_sizes[String(Number(values.d))] ?? [] : [];

  return (
    <div data-testid="mech-form">
      <Row gutter={[12, 4]}>
        {tool.fields.filter((f) => !hidden(f)).map((f) => (
          <Col xs={24} sm={f.type === "textarea" ? 24 : 12} lg={f.type === "textarea" ? 24 : 8} key={f.key}>
            <div style={{ marginBottom: 2 }}>
              <Space size={4}>
                <Typography.Text>{f.label}</Typography.Text>
                {f.help && (
                  <Tooltip title={f.help}>
                    <Typography.Text type="secondary" style={{ cursor: "help" }}>
                      ⓘ
                    </Typography.Text>
                  </Tooltip>
                )}
                {sources[f.key] && (
                  <Tooltip title={sources[f.key]}>
                    <Tag color="blue" icon={<LinkOutlined />} style={{ marginInlineEnd: 0 }} data-testid={`mech-src-${f.key}`}>
                      帶入
                    </Tag>
                  </Tooltip>
                )}
              </Space>
            </div>
            <FieldInput f={f} value={values[f.key] ?? null} onChange={(v) => set(f.key, v)} materials={materials} />
          </Col>
        ))}
      </Row>
      {fitTool && (
        <div style={{ marginTop: 12 }} data-testid="mech-fit-common">
          <Space wrap style={{ marginBottom: 6 }}>
            <Input
              style={{ width: 220 }}
              placeholder="貼上標註，例：Ø50H7/k6"
              value={spec}
              onChange={(e) => setSpec(e.target.value)}
              onPressEnter={applySpec}
              data-testid="mech-fit-spec"
            />
            <Button onClick={applySpec} disabled={!spec.trim()} data-testid="mech-fit-spec-apply">
              解析帶入
            </Button>
          </Space>
          <div>
            <Typography.Text type="secondary">公司常用配合：</Typography.Text>
            {common.map((c) => (
              <Tooltip key={c.id} title={`${c.kind_label}｜${c.usage}`}>
                <Tag.CheckableTag
                  checked={values.hole === c.hole && values.shaft === c.shaft}
                  onChange={() => onChange({ ...values, hole: c.hole, shaft: c.shaft, ...(tool.key === "press_fit" ? { mode: "grade" } : {}) })}
                  data-testid={`mech-fit-${c.hole}-${c.shaft}`}
                >
                  {c.hole}/{c.shaft}
                </Tag.CheckableTag>
              </Tooltip>
            ))}
          </div>
        </div>
      )}
      {tool.key === "oring" && (
        <Space style={{ marginTop: 12 }} wrap>
          <Button onClick={suggest} data-testid="mech-oring-suggest">
            套用建議溝尺寸
          </Button>
          <Typography.Text type="secondary">依 O 型環規格、用途與背環數量帶入配合面直徑、溝底徑、溝寬（常用值，正式設計請對照 JIS B 2401 或廠商型錄）</Typography.Text>
        </Space>
      )}
      {tool.key === "oil_seal" && (
        <div style={{ marginTop: 12 }} data-testid="mech-seal-sizes">
          <Typography.Text type="secondary">常用尺寸 d × D × b：</Typography.Text>
          {seals.length === 0 ? (
            <Typography.Text type="secondary">這個軸徑沒有常用尺寸</Typography.Text>
          ) : (
            seals.map((s) => {
              const on = Number(values.bore) === s.D && Number(values.width) === s.b;
              return (
                <Tag.CheckableTag key={`${s.D}-${s.b}`} checked={on} onChange={() => onChange({ ...values, bore: s.D, width: s.b })}>
                  {`${values.d}×${s.D}×${s.b}`}
                </Tag.CheckableTag>
              );
            })
          )}
        </div>
      )}
      {tool.key === "key" && values.d ? (
        <Typography.Paragraph type="secondary" style={{ marginTop: 12, marginBottom: 0 }}>
          {(() => {
            const k = meta.keys.find((x) => Number(values.d) > x.lo && Number(values.d) <= x.hi);
            return k ? `JIS B 1301：軸徑 ${k.lo}～${k.hi} mm 用鍵 b × h = ${k.b} × ${k.h}，軸槽深 t1 = ${k.t1}` : "軸徑超出鍵尺寸表範圍（6～130 mm）";
          })()}
        </Typography.Paragraph>
      ) : null}
    </div>
  );
}
