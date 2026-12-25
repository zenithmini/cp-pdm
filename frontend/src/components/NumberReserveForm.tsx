"use client";

import { CopyOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Col, Form, Input, InputNumber, Row, Segmented, Select, Space, Tag, Typography } from "antd";
import { useEffect, useMemo, useState } from "react";
import FamilyParamsInput, { compactParams } from "@/components/FamilyParamsInput";
import ReuseSuggest from "@/components/ReuseSuggest";
import { api, DOC_TYPES, type Deliverable, type ItemFamily, type NumberItem, type NumberRule, type Project } from "@/lib/api";

type Preview = { key: string; numbers: string[]; exhausted: boolean; message?: string };

/** 申請圖號：選規則、依分段填值，即時預覽下一個號碼。 */
export default function NumberReserveForm({ rules, onReserved }: { rules: NumberRule[]; onReserved: () => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [mode, setMode] = useState<"free" | "deliverable">("free");
  const [projects, setProjects] = useState<Project[]>([]);
  const [deliverables, setDeliverables] = useState<Deliverable[]>([]);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [result, setResult] = useState<NumberItem[]>([]);
  const [busy, setBusy] = useState(false);
  const [nonce, setNonce] = useState(0);
  const [fams, setFams] = useState<ItemFamily[]>([]);
  const [familyId, setFamilyId] = useState<number | undefined>();
  const [fparams, setFparams] = useState<Record<string, string | number | null | undefined>>({});

  const ruleId = Form.useWatch("rule_id", form) as number | undefined;
  const values = Form.useWatch("values", form) as (string | null)[] | undefined;
  const projectId = Form.useWatch("project_id", form) as number | undefined;
  const count = (Form.useWatch("count", form) as number | undefined) ?? 1;
  const deliverableId = Form.useWatch("deliverable_id", form) as number | undefined;
  const title = (Form.useWatch("title", form) as string | undefined) ?? "";
  const rule = rules.find((r) => r.id === ruleId);
  const single = !!rule && !rule.has_seq; // 沒有流水號：一次一個號碼

  useEffect(() => {
    api<Project[]>("/api/projects").then(setProjects).catch(() => undefined);
    api<ItemFamily[]>("/api/item-families?active_only=true").then(setFams).catch(() => undefined);
  }, []);
  const fam = fams.find((f) => f.id === familyId);
  useEffect(() => {
    if (!form.getFieldValue("rule_id") && rules.length) form.setFieldValue("rule_id", rules[0].id);
  }, [rules, form]);

  useEffect(() => {
    if (mode !== "deliverable" || !projectId) {
      setDeliverables([]);
      return;
    }
    api<{ items: Deliverable[] }>(`/api/projects/${projectId}/deliverables`)
      .then((r) => setDeliverables(r.items.filter((d) => !d.doc_number && !d.waived)))
      .catch(() => setDeliverables([]));
  }, [mode, projectId]);

  const valuesKey = JSON.stringify(values ?? []);
  useEffect(() => {
    if (!rule) return;
    const filled = rule.segments.every((s, i) => {
      const v = values?.[i];
      if (s.type === "select") return !!v;
      if (s.type === "input") return !!v && v.length === s.length;
      if (s.type === "project") return !!projectId;
      return true;
    });
    if (!filled) {
      setPreview(null);
      setPreviewError(null);
      return;
    }
    const t = setTimeout(() => {
      api<Preview>(`/api/number-rules/${rule.id}/preview`, {
        method: "POST",
        json: { values: values ?? [], project_id: projectId ?? null, count: mode === "deliverable" || single ? 1 : count },
      })
        .then((p) => {
          setPreview(p);
          setPreviewError(null);
        })
        .catch((e) => {
          setPreview(null);
          setPreviewError(e.message);
        });
    }, 250);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rule, valuesKey, projectId, count, mode, nonce]);

  const needsProject = useMemo(() => !!rule?.segments.some((s) => s.type === "project"), [rule]);

  async function submit() {
    const v = await form.validateFields().catch(() => null);
    if (!v || !rule) return;
    setBusy(true);
    try {
      const res = await api<NumberItem[]>("/api/numbers/reserve", {
        method: "POST",
        json: {
          rule_id: rule.id,
          values: v.values ?? [],
          project_id: v.project_id ?? null,
          count: mode === "deliverable" || single ? 1 : v.count ?? 1,
          title: v.title ?? "",
          doc_type: v.doc_type ?? null,
          deliverable_id: mode === "deliverable" ? v.deliverable_id ?? null : null,
          note: v.note ?? "",
        },
      });
      setResult(res);
      message.success(`已預約 ${res.length} 個圖號`);
      form.setFieldsValue({ title: "", note: "", deliverable_id: undefined });
      setNonce((n) => n + 1);
      onReserved();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (!rules.length) return <Alert type="info" showIcon message="還沒有啟用的編碼規則，請管理員到「編碼規則」分頁建立" />;

  return (
    <Row gutter={24}>
      <Col xs={24} lg={14}>
        <Form form={form} layout="vertical" initialValues={{ count: 1 }}>
          <Form.Item label="申請方式">
            <Segmented
              value={mode}
              onChange={(m) => setMode(m as "free" | "deliverable")}
              options={[
                { value: "free", label: "一般申請" },
                { value: "deliverable", label: "依交付清單申請" },
              ]}
            />
          </Form.Item>
          <Form.Item name="rule_id" label="編碼規則" rules={[{ required: true }]}>
            <Select
              aria-label="編碼規則"
              options={rules.map((r) => ({ value: r.id, label: `${r.name}（例：${r.example}）` }))}
              onChange={() => form.setFieldValue("values", [])}
            />
          </Form.Item>
          {rule?.description && <Typography.Paragraph type="secondary">{rule.description}</Typography.Paragraph>}
          {rule && (
            <Space wrap align="start" size={[12, 0]}>
              {rule.segments.map((s, i) =>
                s.type === "select" ? (
                  <Form.Item key={i} name={["values", i]} label={s.label} rules={[{ required: true, message: `請選擇${s.label}` }]}>
                    <Select
                      aria-label={s.label}
                      style={{ minWidth: 160 }}
                      options={s.options?.map((o) => ({ value: o.value, label: o.label ? `${o.value}　${o.label}` : o.value }))}
                    />
                  </Form.Item>
                ) : s.type === "input" ? (
                  <Form.Item key={i} name={["values", i]} label={`${s.label}（${s.length} 碼）`} rules={[{ required: true, len: s.length, message: `請填 ${s.length} 碼` }]}>
                    <Input aria-label={s.label} maxLength={s.length} style={{ width: 120, textTransform: "uppercase" }} />
                  </Form.Item>
                ) : null,
              )}
            </Space>
          )}
          <Row gutter={12}>
            <Col span={12}>
              <Form.Item name="project_id" label="專案" rules={needsProject || mode === "deliverable" ? [{ required: true, message: "請選擇專案" }] : []}>
                <Select
                  aria-label="專案"
                  allowClear
                  showSearch
                  optionFilterProp="label"
                  options={projects.map((p) => ({ value: p.id, label: `${p.code} ${p.name}` }))}
                />
              </Form.Item>
            </Col>
            <Col span={12}>
              {mode === "free" ? (
                <Form.Item name="count" label="數量" extra={single ? "這個規則沒有流水號，一次一個號碼" : undefined}>
                  <InputNumber aria-label="數量" min={1} max={50} disabled={single} style={{ width: "100%" }} />
                </Form.Item>
              ) : (
                <Form.Item name="deliverable_id" label="交付項目（尚未編號的）" rules={[{ required: true, message: "請選擇交付項目" }]}>
                  <Select
                    aria-label="交付項目"
                    disabled={!projectId}
                    placeholder={projectId ? (deliverables.length ? "選擇交付項目" : "這個專案沒有尚未編號的交付項目") : "先選專案"}
                    options={deliverables.map((d) => ({
                      value: d.id,
                      label: `${d.milestone ? d.milestone + "・" : ""}${d.title}${d.doc_type ? `（${DOC_TYPES[d.doc_type]}）` : ""}`,
                    }))}
                    onChange={(id) => {
                      const d = deliverables.find((x) => x.id === id);
                      if (d) form.setFieldsValue({ title: d.title, doc_type: d.doc_type ?? undefined });
                    }}
                  />
                </Form.Item>
              )}
            </Col>
          </Row>
          <Row gutter={12}>
            <Col span={12}>
              <Form.Item name="title" label="預定品名">
                <Input aria-label="預定品名" placeholder={mode === "free" && !single && count > 1 ? "批次申請時所有號碼共用" : ""} />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="doc_type" label="類型">
                <Select
                  aria-label="類型"
                  allowClear
                  options={Object.entries(DOC_TYPES)
                    .filter(([v]) => !rule?.doc_types.length || rule.doc_types.includes(v as never))
                    .map(([value, label]) => ({ value, label }))}
                />
              </Form.Item>
            </Col>
          </Row>
          <Space direction="vertical" size={8} style={{ width: "100%", marginBottom: 16 }}>
            <Space wrap>
              <Typography.Text>零件族（選填，用參數找現成零件）</Typography.Text>
              <Select
                allowClear
                placeholder="例如：軸"
                style={{ width: 160 }}
                value={familyId}
                onChange={(v) => {
                  setFamilyId(v);
                  setFparams({});
                }}
                options={fams.map((f) => ({ value: f.id, label: f.name }))}
                data-testid="number-family"
              />
            </Space>
            {fam && <FamilyParamsInput fields={fam.fields} value={fparams} onChange={setFparams} only="number" testid="number-param" width={130} />}
          </Space>
          <ReuseSuggest
            query={{ kind: "item", name: title, family_id: familyId ?? null, params: compactParams(fparams) }}
            hint="申請新圖號前，先看看有沒有現成的零件可以沿用"
            testid="number-reuse"
          />
          <Form.Item name="note" label="備註">
            <Input.TextArea rows={2} />
          </Form.Item>
          <Button type="primary" onClick={submit} loading={busy} disabled={!preview || preview.exhausted}>
            申請
          </Button>
        </Form>
      </Col>
      <Col xs={24} lg={10}>
        <Card size="small" title="預覽" data-testid="number-preview">
          {previewError ? (
            <Typography.Text type="danger">{previewError}</Typography.Text>
          ) : preview ? (
            <>
              <Typography.Text type="secondary">{single ? "圖號" : "下一個號碼"}</Typography.Text>
              <div style={{ fontSize: 24, fontWeight: 600, fontFamily: "monospace", margin: "4px 0 8px" }}>{preview.numbers[0] ?? (single ? preview.key : "—")}</div>
              {preview.numbers.length > 1 && (
                <Typography.Text type="secondary">
                  共 {preview.numbers.length} 個：{preview.numbers.join("、")}
                </Typography.Text>
              )}
              {preview.exhausted && result.some((r) => r.number === preview.key) && (
                <Alert style={{ marginTop: 8 }} type="success" showIcon message={`已經申請到 ${preview.key}；要申請別的號碼請改選項`} />
              )}
              {preview.exhausted && !result.some((r) => r.number === preview.key) && <Alert style={{ marginTop: 8 }} type="error" showIcon message={preview.message || "這個組合的流水號不夠，請改選其他組合或減少數量"} />}
              <div style={{ marginTop: 8 }}>
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  {single ? "預覽不會佔用號碼；送出時才實際登記。" : "預覽不會佔用號碼；送出時才實際取號，可能因為別人同時申請而往後順延。"}
                </Typography.Text>
              </div>
            </>
          ) : (
            <Typography.Text type="secondary">填完規則的欄位後顯示</Typography.Text>
          )}
        </Card>
        {result.length > 0 && (
          <Card size="small" title="剛剛取得的號碼" style={{ marginTop: 16 }} data-testid="reserved-result">
            <Space wrap>
              {result.map((r) => (
                <Tag key={r.id} color="blue" style={{ fontSize: 14, padding: "2px 8px", fontFamily: "monospace" }}>
                  {r.number}
                </Tag>
              ))}
            </Space>
            <div style={{ marginTop: 8 }}>
              <Button
                size="small"
                icon={<CopyOutlined />}
                onClick={() => {
                  navigator.clipboard?.writeText(result.map((r) => r.number).join("\n"));
                  message.success("已複製");
                }}
              >
                複製
              </Button>
              <Typography.Text type="secondary" style={{ marginLeft: 8, fontSize: 12 }}>
                上傳文件時在「文件編號」可以直接選這些號碼
              </Typography.Text>
            </div>
          </Card>
        )}
      </Col>
    </Row>
  );
}
