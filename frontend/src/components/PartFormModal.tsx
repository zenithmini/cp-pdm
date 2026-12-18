"use client";

import { Alert, App, AutoComplete, Button, Col, Form, Input, InputNumber, Modal, Row, Select, Space, Typography } from "antd";
import { useEffect, useRef, useState } from "react";
import ReuseSuggest from "@/components/ReuseSuggest";
import { api, PART_STATUS, SPARE_CATEGORY, type Part, type PartClass, type SpareCategory, type StdCheck, type Vendor } from "@/lib/api";

export interface PartPrefill {
  part_class_id?: number | null;
  specs?: Record<string, string | number>;
  name?: string;
  model_no?: string;
  notes?: string;
}

interface Props {
  part?: Part; // 沒有傳入就是新增
  open: boolean;
  classes: PartClass[];
  vendors: Vendor[];
  onClose: () => void;
  onSaved: (p: Part) => void;
  prefill?: PartPrefill | null; // P58：機構計算帶出的新外購件預填
}

export default function PartFormModal({ part, open, classes, vendors, onClose, onSaved, prefill }: Props) {
  const [form] = Form.useForm();
  const { message } = App.useApp();
  const [saving, setSaving] = useState(false);
  const classId = Form.useWatch("part_class_id", form);
  const partClass = classes.find((c) => c.id === classId);
  const nameText = (Form.useWatch("name", form) as string | undefined) ?? "";
  const modelText = (Form.useWatch("model_no", form) as string | undefined) ?? "";
  const specsVal = Form.useWatch("specs", form) as Record<string, unknown> | undefined;
  const [std, setStd] = useState<StdCheck | null>(null);
  const auto = useRef<{ name: string; model: string }>({ name: "", model: "" });

  useEffect(() => {
    if (!open) return;
    form.resetFields();
    setStd(null);
    auto.current = { name: "", model: "" };
    if (part) {
      form.setFieldsValue({
        ...part,
        part_class_id: part.part_class?.id,
        vendor_id: part.vendor?.id,
        specs: part.specs,
      });
    } else if (prefill) {
      form.setFieldsValue({ ...prefill, name: prefill.name || undefined, notes: prefill.notes ?? "" });
      auto.current = { name: prefill.name ?? "", model: prefill.model_no ?? "" };
    }
  }, [open, part, prefill, form]);

  // P58：依規格即時產生品名、型號並檢查標準系列
  const specKey = JSON.stringify(specsVal ?? {});
  useEffect(() => {
    if (!open || !partClass) {
      setStd(null);
      return;
    }
    const keys = new Set(partClass.spec_fields.map((f) => f.key));
    const specs = Object.fromEntries(Object.entries(specsVal ?? {}).filter(([k, v]) => keys.has(k) && v !== undefined && v !== null && v !== ""));
    const t = setTimeout(async () => {
      try {
        const r = await api<StdCheck>("/api/std-parts/check", {
          method: "POST",
          json: { part_class_id: partClass.id, specs, name: form.getFieldValue("name") ?? "", model_no: form.getFieldValue("model_no") ?? "" },
        });
        setStd(r);
        // 品名、型號空白或仍是上次自動產生的值時，自動帶入
        const nm = (form.getFieldValue("name") ?? "") as string;
        const md = (form.getFieldValue("model_no") ?? "") as string;
        if (r.name && (!nm || nm === auto.current.name)) form.setFieldValue("name", r.name);
        if (r.model && (!md || md === auto.current.model)) form.setFieldValue("model_no", r.model);
        auto.current = { name: r.name || auto.current.name, model: r.model || auto.current.model };
      } catch {
        setStd(null);
      }
    }, 300);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, partClass?.id, specKey, nameText, modelText]);

  async function parseText() {
    try {
      const r = await api<{ part_class_id: number | null; class_name: string; specs: Record<string, string | number> }>("/api/std-parts/parse", {
        method: "POST",
        json: { part_class_id: classId ?? null, text: `${nameText} ${modelText}` },
      });
      if (!r.part_class_id) {
        message.info("無法從品名、型號判斷分類");
        return;
      }
      form.setFieldsValue({ part_class_id: r.part_class_id, specs: { ...(form.getFieldValue("specs") ?? {}), ...r.specs } });
      message.success(`已解析 ${Object.keys(r.specs).length} 項規格（${r.class_name}）`);
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function submit() {
    let v;
    try {
      v = await form.validateFields();
    } catch {
      return; // 欄位錯誤已顯示在表單上
    }
    // 只送出目前分類有定義的規格欄位
    const keys = new Set(partClass?.spec_fields.map((f) => f.key) ?? []);
    const specs = Object.fromEntries(Object.entries(v.specs ?? {}).filter(([k, val]) => keys.has(k) && val !== undefined && val !== null && val !== ""));
    const body = {
      ...v,
      part_class_id: v.part_class_id ?? null,
      vendor_id: v.vendor_id ?? null,
      unit_price: v.unit_price ?? null,
      lead_time_days: v.lead_time_days ?? null,
      weight: v.weight ?? null,
      specs,
    };
    setSaving(true);
    try {
      const saved = part
        ? await api<Part>(`/api/parts/${part.id}`, { method: "PATCH", json: body })
        : await api<Part>("/api/parts", { method: "POST", json: body });
      message.success("已儲存");
      onSaved(saved);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal title={part ? "編輯外購件" : "新增外購件"} open={open} onCancel={onClose} onOk={submit} confirmLoading={saving} width={760} forceRender>
      <Form form={form} layout="vertical" initialValues={{ currency: "TWD", status: "active", unit: "PCS" }}>
        <Row gutter={16}>
          <Col span={12}>
            <Form.Item name="part_number" label="料號" rules={[{ required: true, message: "請輸入料號" }]}>
              <Input placeholder="依公司料號規則" />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="name" label="品名" rules={[{ required: true, message: "請輸入品名" }]}>
              <Input />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="manufacturer" label="廠牌" initialValue="">
              <Input />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="model_no" label="型號" initialValue="">
              <Input />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="part_class_id" label="分類">
              <Select allowClear options={classes.map((c) => ({ value: c.id, label: c.name }))} />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="vendor_id" label="主要供應商">
              <Select
                allowClear
                showSearch
                optionFilterProp="label"
                options={vendors.map((v) => ({ value: v.id, label: `${v.code} ${v.name}` }))}
              />
            </Form.Item>
          </Col>
        </Row>

        <div style={{ marginTop: -8, marginBottom: 12 }}>
          <Button size="small" onClick={parseText} disabled={!nameText && !modelText} data-testid="part-parse">
            從品名／型號解析規格
          </Button>
        </div>

        {partClass && partClass.spec_fields.length > 0 && (
          <Row gutter={16}>
            {partClass.spec_fields.map((f) => (
              <Col span={8} key={f.key}>
                <Form.Item
                  name={["specs", f.key]}
                  label={`${f.label}${f.unit ? `（${f.unit}）` : ""}`}
                  rules={f.required ? [{ required: true, message: "標準件必填" }] : undefined}
                >
                  {f.type === "number" ? (
                    <InputNumber style={{ width: "100%" }} />
                  ) : f.type === "select" ? (
                    <Select allowClear options={f.options.map((o) => ({ value: o, label: o }))} />
                  ) : (
                    <Input />
                  )}
                </Form.Item>
              </Col>
            ))}
          </Row>
        )}

        {std?.checked && (
          <Alert
            data-testid="part-std"
            style={{ marginBottom: 12 }}
            type={std.standard ? "success" : "warning"}
            showIcon
            message={std.standard ? "符合標準系列" : "非標準規格"}
            description={
              (std.issues.length > 0 || std.warnings.length > 0 || !std.standard) && (
              <Space direction="vertical" size={2} style={{ width: "100%" }}>
                {std.issues.map((i) => (
                  <div key={i.msg}>{i.msg}</div>
                ))}
                {std.warnings.map((w) => (
                  <Typography.Text type="secondary" key={w.msg}>
                    {w.msg}{" "}
                    <Button
                      size="small"
                      type="link"
                      onClick={() => form.setFieldValue(w.key, w.key === "name" ? std.name : std.model)}
                      data-testid={`part-std-apply-${w.key}`}
                    >
                      套用
                    </Button>
                  </Typography.Text>
                ))}
                {!std.standard && (
                  <Form.Item
                    name="std_reason"
                    label={std.config?.on_nonstandard === "block" ? "非標準原因（目前設定只有管理員可建立非標準件）" : "非標準原因"}
                    style={{ marginBottom: 0, marginTop: 4 }}
                    rules={std.config?.require_reason ? [{ required: true, whitespace: true, message: "請填寫非標準原因" }] : undefined}
                  >
                    <Input placeholder="例：客戶指定、空間限制、試作暫用" data-testid="part-std-reason" />
                  </Form.Item>
                )}
              </Space>
              )
            }
          />
        )}

        <Row gutter={16}>
          <Col span={6}>
            <Form.Item name="unit_price" label="參考單價">
              <InputNumber min={0} style={{ width: "100%" }} />
            </Form.Item>
          </Col>
          <Col span={4}>
            <Form.Item name="currency" label="幣別">
              <Select options={["TWD", "USD", "JPY", "CNY", "EUR"].map((c) => ({ value: c, label: c }))} />
            </Form.Item>
          </Col>
          <Col span={4}>
            <Form.Item name="unit" label="單位" rules={[{ required: true, whitespace: true, message: "請輸入單位" }]}>
              <AutoComplete options={["PCS", "SET", "KG", "M"].map((u) => ({ value: u }))} maxLength={16} />
            </Form.Item>
          </Col>
          <Col span={4}>
            <Form.Item name="lead_time_days" label="交期（天）">
              <InputNumber min={0} style={{ width: "100%" }} />
            </Form.Item>
          </Col>
          <Col span={4}>
            <Form.Item name="weight" label="重量（kg）">
              <InputNumber min={0} step={0.1} style={{ width: "100%" }} />
            </Form.Item>
          </Col>
          <Col span={6}>
            <Form.Item name="status" label="狀態" extra="改成停產會通知 ERP 停用">
              <Select options={Object.entries(PART_STATUS).map(([value, s]) => ({ value, label: s.label }))} />
            </Form.Item>
          </Col>
          <Col span={6}>
            <Form.Item name="spare_category" label="預設備品類別" initialValue="" extra="機種從 BOM 帶入備品時會預先勾選">
              <Select
                data-testid="part-spare-category"
                options={[
                  { value: "", label: "不是備品" },
                  ...(Object.keys(SPARE_CATEGORY) as SpareCategory[]).map((k) => ({ value: k, label: SPARE_CATEGORY[k].label })),
                ]}
              />
            </Form.Item>
          </Col>
        </Row>
        <Form.Item name="notes" label="備註" initialValue="">
          <Input.TextArea rows={2} />
        </Form.Item>
        {!part && open && (
          <ReuseSuggest
            query={{ kind: "part", name: nameText, spec: modelText, part_class_id: classId ?? null, specs: specsVal ?? {} }}
            title="現有相似外購件"
            hint="同分類規格接近或型號相同的外購件，優選件排前面"
            testid="part-reuse"
          />
        )}
      </Form>
    </Modal>
  );
}
