"use client";

import { CameraOutlined, DeleteOutlined, PlusOutlined } from "@ant-design/icons";
import { Alert, App, Button, Checkbox, Col, DatePicker, Form, Grid, Input, InputNumber, Modal, Radio, Row, Select, Space, Typography, Upload } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import { useEffect, useMemo, useState } from "react";
import ProjectSelect from "@/components/ProjectSelect";
import { CustomerInput } from "@/components/sales/shared";
import { api, apiForm, type Project } from "@/lib/api";
import { DESIGN_NEED, STAGE_LABEL, type DesignNeed, type Order, type OrderLine, type SalesPerson, type StageKey } from "@/lib/sales";
import { can, useCurrentUser } from "@/lib/session";

interface Values {
  number: string;
  customer: string;
  sales_id: number;
  due_on: Dayjs;
  ordered_on: Dayjs;
  expected_on?: Dayjs | null;
  design_need: DesignNeed;
  special?: string;
  lines: OrderLine[];
  inquiry_id?: number | null;
  project_id?: number | null;
  stage?: StageKey;
  reason?: string;
}
interface Prefill {
  source: string;
  customer: string;
  sales: { id: number; display_name: string } | null;
  inquiry_id: number | null;
  project_id: number | null;
  special: string;
  design_need?: DesignNeed;
  lines: OrderLine[];
}
type InquiryOption = { id: number; number: string; title: string; customer: string; status: string };
const day = (d?: Dayjs | null) => (d ? d.format("YYYY-MM-DD") : null);
const BLANK: OrderLine = { model: "", quantity: 1, accessory: false, spec: "", part_no: "" };

/** 藍單影像：照片直接顯示，PDF 用瀏覽器內建的檢視。 */
export function ScanView({ url, name, image, height = "68vh" }: { url: string; name: string; image: boolean; height?: string }) {
  return image ? (
    <div style={{ height, overflow: "auto", background: "#F3F5F6", border: "1px solid #D5D9DD", borderRadius: 6 }}>
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src={url} alt={`藍單 ${name}`} style={{ width: "100%", display: "block" }} />
    </div>
  ) : (
    <iframe src={url} title={`藍單 ${name}`} style={{ width: "100%", height, border: "1px solid #D5D9DD", borderRadius: 6 }} />
  );
}

/** 登錄藍單與改單：左邊看紙本、右邊填資料。 */
export default function OrderForm({
  open,
  editing,
  inquiryId,
  onClose,
  onSaved,
}: {
  open: boolean;
  editing?: Order | null;
  /** 從詢價頁帶入 */
  inquiryId?: number | null;
  onClose: () => void;
  onSaved: (o: Order) => void;
}) {
  const user = useCurrentUser();
  const { message, modal } = App.useApp();
  const wide = Grid.useBreakpoint().lg;
  const [form] = Form.useForm<Values>();
  const [people, setPeople] = useState<SalesPerson[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [inquiries, setInquiries] = useState<InquiryOption[]>([]);
  const [scan, setScan] = useState<File | null>(null);
  const [last, setLast] = useState<Prefill | null>(null);
  const [running, setRunning] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const url = useMemo(() => (scan ? URL.createObjectURL(scan) : ""), [scan]);
  useEffect(() => () => URL.revokeObjectURL(url), [url]);
  const paper = editing?.files.find((f) => f.scan && f.inline) ?? null;

  function apply(p: Prefill) {
    const cur = form.getFieldsValue();
    const empty = !(cur.lines ?? []).some((l) => l?.model);
    form.setFieldsValue({
      customer: cur.customer || p.customer,
      sales_id: cur.sales_id ?? p.sales?.id,
      ...(p.inquiry_id ? { inquiry_id: p.inquiry_id } : {}),
      ...(p.project_id ? { project_id: p.project_id } : {}),
      ...(p.special && !cur.special ? { special: p.special } : {}),
      ...(p.design_need ? { design_need: p.design_need } : {}),
      lines: empty
        ? p.lines
        : (cur.lines ?? []).map((l) => {
            const same = p.lines.find((x) => x.model.toLowerCase() === (l.model ?? "").trim().toLowerCase());
            return same ? { ...l, spec: l.spec || same.spec, part_no: l.part_no || same.part_no } : l;
          }),
    });
    setLast(null);
    message.success(`已帶入 ${p.source}，請對照紙本確認`);
  }

  useEffect(() => {
    if (!open) return;
    setScan(null);
    setLast(null);
    setRunning(false);
    setError("");
    form.resetFields();
    api<SalesPerson[]>("/api/sales-orders/sales-people").then(setPeople).catch(() => {});
    api<Project[]>("/api/projects").then(setProjects).catch(() => {});
    if (can(user, "inquiry"))
      api<{ items: InquiryOption[] } | InquiryOption[]>("/api/inquiries").then((r) => setInquiries(Array.isArray(r) ? r : r.items)).catch(() => {});
    if (editing)
      form.setFieldsValue({
        number: editing.number,
        customer: editing.customer,
        design_need: editing.design_need,
        special: editing.special,
        lines: editing.lines,
        sales_id: editing.sales?.id,
        due_on: dayjs(editing.due_on),
        ordered_on: dayjs(editing.ordered_on),
        expected_on: editing.expected_on ? dayjs(editing.expected_on) : null,
        inquiry_id: editing.inquiry?.id ?? null,
        project_id: editing.project?.id ?? null,
        reason: "",
      });
    else {
      form.setFieldsValue({ ordered_on: dayjs(), design_need: "reuse", lines: [BLANK] });
      if (inquiryId) api<Prefill>(`/api/sales-orders/prefill?inquiry_id=${inquiryId}`).then(apply).catch((e) => message.error((e as Error).message));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, editing, inquiryId]);

  /** 同客戶（同機型）的上一張，可以直接帶入。 */
  async function lookup() {
    if (editing) return;
    const v = form.getFieldsValue();
    if (!v.customer?.trim()) return;
    const model = v.lines?.find((l) => l?.model?.trim())?.model ?? "";
    try {
      const p = await api<Prefill>(`/api/sales-orders/prefill?customer=${encodeURIComponent(v.customer)}&model=${encodeURIComponent(model)}`);
      if (p.sales && !form.getFieldValue("sales_id")) form.setFieldValue("sales_id", p.sales.id);
      setLast(p.lines.length ? p : null);
    } catch {
      /* 查不到上一張不影響登錄 */
    }
  }

  async function save() {
    let v: Values;
    try {
      v = await form.validateFields();
    } catch {
      return;
    }
    setBusy(true);
    setError("");
    const json = {
      number: v.number,
      customer: v.customer,
      sales_id: v.sales_id,
      due_on: day(v.due_on),
      ordered_on: day(v.ordered_on),
      design_need: v.design_need,
      special: v.special ?? "",
      lines: v.lines.map((l) => ({ model: l.model, quantity: l.quantity, accessory: !!l.accessory, spec: l.spec ?? "", part_no: l.part_no ?? "" })),
      inquiry_id: v.inquiry_id ?? null,
      project_id: v.project_id ?? null,
      ...(editing ? { expected_on: day(v.expected_on), reason: v.reason ?? "" } : { stage: running ? (v.stage ?? "") : "" }),
    };
    try {
      let o = await api<Order>(editing ? `/api/sales-orders/${editing.id}` : "/api/sales-orders", { method: editing ? "PUT" : "POST", json });
      if (scan) {
        const body = new FormData();
        body.append("file", scan);
        body.append("scan", "true");
        try {
          o = await apiForm<Order>(`/api/sales-orders/${o.id}/files`, body);
        } catch (e) {
          modal.warning({ title: "訂單已登錄，但藍單影像沒有上傳成功", content: `${(e as Error).message}。請在訂單頁的附件重新上傳。` });
        }
      }
      message.success(editing ? "已儲存，並通知業務與相關同仁" : `已登錄 ${o.number}，負責業務會收到核對通知`);
      onSaved(o);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const picture = (
    <Space direction="vertical" style={{ width: "100%" }}>
      {scan ? (
        <ScanView url={url} name={scan.name} image={scan.type.startsWith("image/")} height={wide ? "68vh" : "40vh"} />
      ) : paper ? (
        <ScanView url={`/api/sales-requests/files/${paper.id}`} name={paper.name} image={paper.image} height={wide ? "68vh" : "40vh"} />
      ) : null}
      <Upload.Dragger
        accept="image/*,application/pdf"
        showUploadList={false}
        beforeUpload={(f) => {
          setScan(f as File);
          return false;
        }}
        data-testid="so-scan"
      >
        <Space direction="vertical" size={4} style={{ padding: scan || paper ? 0 : "24px 8px" }}>
          <span>
            <CameraOutlined /> {scan || paper ? "換一張" : "拍藍單，或選擇掃描檔"}
          </span>
          {!(scan || paper) && <Typography.Text type="secondary">照片或 PDF。放上來可以一邊看一邊填，業務也能對照</Typography.Text>}
        </Space>
      </Upload.Dragger>
    </Space>
  );

  return (
    <Modal
      title={editing ? `修改訂單 ${editing.number}` : "登錄藍單"}
      open={open}
      onCancel={onClose}
      onOk={save}
      okText={editing ? "儲存並通知" : "登錄"}
      confirmLoading={busy}
      okButtonProps={{ "data-testid": "so-save" } as never}
      width={wide ? 1180 : "100%"}
      style={{ top: 20 }}
      destroyOnClose
      maskClosable={false}
    >
      <Row gutter={20}>
        <Col xs={24} lg={10} style={{ marginBottom: 16 }}>
          {picture}
        </Col>
        <Col xs={24} lg={14}>
          <Form form={form} layout="vertical">
            <Row gutter={12}>
              <Col xs={24} sm={8}>
                <Form.Item name="number" label="藍單號" rules={[{ required: true, whitespace: true, message: "請填藍單號" }]}>
                  <Input id="so-number" maxLength={64} />
                </Form.Item>
              </Col>
              <Col xs={24} sm={16}>
                <Form.Item name="customer" label="客戶" rules={[{ required: true, whitespace: true, message: "請填客戶" }]}>
                  <CustomerInput id="so-customer" onPick={() => void lookup()} />
                </Form.Item>
              </Col>
              <Col xs={24} sm={8}>
                <Form.Item
                  name="due_on"
                  label="交期"
                  rules={[{ required: true, message: "請填交期" }]}
                  extra={editing && !editing.can.due ? "業務已核對，由設計主管修改" : undefined}
                >
                  <DatePicker id="so-due" style={{ width: "100%" }} disabled={!!editing && !editing.can.due} />
                </Form.Item>
              </Col>
              <Col xs={24} sm={8}>
                <Form.Item name="sales_id" label="負責業務" rules={[{ required: true, message: "請選負責業務" }]}>
                  <Select
                    id="so-sales"
                    showSearch
                    optionFilterProp="label"
                    placeholder="選擇業務"
                    notFoundContent="還沒有可以選的業務，請管理員設定職務權限"
                    options={people.map((p) => ({ value: p.id, label: p.display_name }))}
                  />
                </Form.Item>
              </Col>
              <Col xs={24} sm={8}>
                <Form.Item name="ordered_on" label="接單日" rules={[{ required: true, message: "請填接單日" }]}>
                  <DatePicker style={{ width: "100%" }} />
                </Form.Item>
              </Col>
            </Row>

            {last && (
              <Alert
                type="info"
                showIcon
                style={{ marginBottom: 12 }}
                message={`${last.customer} 的上一張：${last.source}`}
                description={last.lines.map((l) => `${l.model} ×${l.quantity}`).join("、")}
                action={
                  <Button size="small" onClick={() => apply(last)} data-testid="so-prefill">
                    帶入規格
                  </Button>
                }
              />
            )}

            <Form.List name="lines">
              {(fields, { add, remove }) => (
                <div style={{ marginBottom: 16 }}>
                  {fields.map((f, i) => (
                    <div key={f.key} style={{ borderLeft: "3px solid #EB5F09", paddingLeft: 12, marginBottom: 12 }}>
                      <Row gutter={12}>
                        <Col xs={16} sm={11}>
                          <Form.Item name={[f.name, "model"]} label={i ? "品名" : "機型"} style={{ marginBottom: 8 }} rules={[{ required: true, whitespace: true, message: "請填機型或品名" }]}>
                            <Input id={`so-model-${i}`} maxLength={200} placeholder="例如 RT-200" onBlur={() => i === 0 && void lookup()} />
                          </Form.Item>
                        </Col>
                        <Col xs={8} sm={4}>
                          <Form.Item name={[f.name, "quantity"]} label="數量" style={{ marginBottom: 8 }} rules={[{ required: true, message: "請填數量" }]}>
                            <InputNumber id={`so-qty-${i}`} min={1} max={9999} precision={0} style={{ width: "100%" }} />
                          </Form.Item>
                        </Col>
                        <Col xs={24} sm={9}>
                          <Form.Item name={[f.name, "part_no"]} label="圖號／料號" style={{ marginBottom: 8 }}>
                            <Input maxLength={200} placeholder="選填" />
                          </Form.Item>
                        </Col>
                        <Col span={24}>
                          <Form.Item name={[f.name, "spec"]} label="規格與選配" style={{ marginBottom: 4 }}>
                            <Input.TextArea id={`so-spec-${i}`} autoSize={{ minRows: 1, maxRows: 6 }} maxLength={5000} placeholder="選填，可以之後再補" />
                          </Form.Item>
                        </Col>
                      </Row>
                      <Space>
                        <Form.Item name={[f.name, "accessory"]} valuePropName="checked" noStyle>
                          <Checkbox>配件，不算台數</Checkbox>
                        </Form.Item>
                        {fields.length > 1 && (
                          <Button type="link" size="small" danger icon={<DeleteOutlined />} onClick={() => remove(f.name)}>
                            移除
                          </Button>
                        )}
                      </Space>
                    </div>
                  ))}
                  <Button size="small" icon={<PlusOutlined />} onClick={() => add({ ...BLANK })}>
                    加一項
                  </Button>
                </div>
              )}
            </Form.List>

            <Form.Item name="design_need" label="圖面">
              <Radio.Group options={Object.entries(DESIGN_NEED).map(([value, label]) => ({ value, label }))} />
            </Form.Item>
            <Form.Item name="special" label="特殊要求">
              <Input.TextArea autoSize={{ minRows: 2, maxRows: 6 }} maxLength={5000} placeholder="包裝、文件、交貨地點等（選填）" />
            </Form.Item>
            <Row gutter={12}>
              {can(user, "inquiry") && (
                <Col xs={24} sm={12}>
                  <Form.Item name="inquiry_id" label="來自哪張詢價">
                    <Select
                      allowClear
                      showSearch
                      optionFilterProp="label"
                      placeholder="沒有就留空"
                      options={inquiries.map((i) => ({ value: i.id, label: `${i.number} ${i.customer} ${i.title}` }))}
                      onChange={(id) => {
                        if (id && !editing) api<Prefill>(`/api/sales-orders/prefill?inquiry_id=${id}`).then(apply).catch((e) => message.error((e as Error).message));
                      }}
                    />
                  </Form.Item>
                </Col>
              )}
              <Col xs={24} sm={12}>
                <Form.Item name="project_id" label="專案" extra={editing ? undefined : "還沒有專案的，登錄後可以一鍵建立"}>
                  <ProjectSelect projects={projects} allowClear placeholder="沒有就留空" />
                </Form.Item>
              </Col>
              {editing && (
                <Col xs={24} sm={12}>
                  <Form.Item name="expected_on" label="預計出貨日" extra="和交期不同時才填；晚於交期會通知業務">
                    <DatePicker id="so-expected" style={{ width: "100%" }} />
                  </Form.Item>
                </Col>
              )}
            </Row>
            {!editing && (
              <Space wrap style={{ marginBottom: 8 }}>
                <Checkbox checked={running} onChange={(e) => setRunning(e.target.checked)} data-testid="so-running">
                  這是進行中的舊訂單，目前做到
                </Checkbox>
                <Form.Item name="stage" noStyle rules={[{ required: running, message: "請選目前的階段" }]}>
                  <Select disabled={!running} style={{ width: 130 }} placeholder="階段" options={Object.entries(STAGE_LABEL).map(([value, label]) => ({ value, label }))} />
                </Form.Item>
              </Space>
            )}
            {editing && (
              <Form.Item
                name="reason"
                label="改單原因"
                extra={editing.check_status === "wrong" ? `業務回報：${editing.check_note}。更正後會請業務再核對` : "改藍單號、客戶、交期、機型數量、規格或特殊要求時必填，業務會看到"}
              >
                <Input id="so-reason" maxLength={500} placeholder="例如：客戶要求提前交機" />
              </Form.Item>
            )}
            {error && <Alert type="error" showIcon message={error} data-testid="so-error" />}
          </Form>
        </Col>
      </Row>
    </Modal>
  );
}
