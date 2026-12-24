"use client";

import { CameraOutlined, DeleteOutlined, FileDoneOutlined, PlayCircleOutlined, RollbackOutlined, StopOutlined } from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  Checkbox,
  DatePicker,
  Descriptions,
  Empty,
  Form,
  Image,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Select,
  Space,
  Switch,
  Table,
  Tag,
  Typography,
} from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { CheckTable, DeviationTag, DiffView, ParamSaveModal } from "@/components/MachineParams";
import PartSearchSelect from "@/components/PartSearchSelect";
import QualityFromSource from "@/components/QualityFromSource";
import ServicePreloadCard from "@/components/preload/ServicePreloadCard";
import ServiceClampCard from "@/components/clamp/ServiceClampCard";
import ServiceLubeCard from "@/components/lube/ServiceLubeCard";
import SignaturePad from "@/components/SignaturePad";
import {
  api,
  apiForm,
  SERVICE_STATUS,
  SERVICE_TYPES,
  WARRANTY_COLOR,
  type AssemblyRecord,
  type ServiceConfigLine,
  type ServiceOrder,
  type ServicePart,
  type ServiceType,
  type User,
  type Version,
} from "@/lib/api";

const dt = (v: string | null) => (v ? dayjs(v).format("YYYY-MM-DD HH:mm") : "—");

/** 服務工單內容（P77）：電腦版工單頁與車間平板共用。tablet 時按鈕放大，精度校正在平板上填寫。 */
export default function ServiceOrderView({ id, tablet = false, onLoaded }: { id: number; tablet?: boolean; onLoaded?: (o: ServiceOrder) => void }) {
  const { message, modal } = App.useApp();
  const [o, setO] = useState<ServiceOrder | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [form] = Form.useForm();
  const [users, setUsers] = useState<User[]>([]);
  const [partOpen, setPartOpen] = useState(false);
  const [line, setLine] = useState<ServiceConfigLine | null>(null);
  const [revs, setRevs] = useState<string[]>([]);
  const [newRev, setNewRev] = useState<string | undefined>();
  const [altPart, setAltPart] = useState<number | null>(null);
  const [qty, setQty] = useState<number>(1);
  const [chargeable, setChargeable] = useState(true);
  const [partNote, setPartNote] = useState("");
  const [signer, setSigner] = useState("");
  const [sig, setSig] = useState("");
  const [warrantyEdit, setWarrantyEdit] = useState(false);
  const [warrantyReason, setWarrantyReason] = useState("");
  const [completeOpen, setCompleteOpen] = useState(false);
  const [resolveReport, setResolveReport] = useState(true);
  const [paramSave, setParamSave] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const loadedRef = useRef(onLoaded);
  loadedRef.current = onLoaded;
  const big = tablet ? { height: 56, fontSize: 19, padding: "0 20px" } : undefined;

  const show = useCallback(
    (x: ServiceOrder) => {
      setO(x);
      loadedRef.current?.(x);
      form.setFieldsValue({
        problem: x.problem,
        cause: x.cause,
        action: x.action,
        labor_hours: x.labor_hours,
        scheduled_on: x.scheduled_on ? dayjs(x.scheduled_on) : null,
        assignee_id: x.assignee?.id ?? null,
        type: x.type,
      });
    },
    [form],
  );

  const load = useCallback(async () => {
    try {
      show(await api<ServiceOrder>(`/api/service/orders/${id}`));
    } catch (e) {
      setErr((e as Error).message);
    }
  }, [id, show]);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    if (o?.can_edit && !users.length) api<User[]>("/api/users").then((u) => setUsers(u.filter((x) => x.is_active))).catch(() => undefined);
  }, [o?.can_edit, users.length]);

  async function run(key: string, fn: () => Promise<ServiceOrder>, ok?: string) {
    setBusy(key);
    try {
      show(await fn());
      if (ok) message.success(ok);
      return true;
    } catch (e) {
      message.error((e as Error).message);
      return false;
    } finally {
      setBusy(null);
    }
  }
  const post = (path: string, json: unknown = {}) => api<ServiceOrder>(`/api/service/orders/${id}${path}`, { method: "POST", json });

  if (err) return <Alert type="error" message={err} />;
  if (!o) return <Card loading />;

  const open = o.status === "open" || o.status === "in_progress";
  const work = open && o.can_work;

  async function save() {
    const v = await form.validateFields();
    const body: Record<string, unknown> = {
      problem: v.problem,
      cause: v.cause ?? "",
      action: v.action ?? "",
      labor_hours: v.labor_hours ?? null,
      scheduled_on: v.scheduled_on ? v.scheduled_on.format("YYYY-MM-DD") : null,
    };
    if (o!.can_edit) {
      body.assignee_id = v.assignee_id ?? null;
      body.type = v.type;
    }
    return run("save", () => api<ServiceOrder>(`/api/service/orders/${id}`, { method: "PUT", json: body }), "已儲存");
  }

  function pickLine(lid: number) {
    const ln = o!.config.find((x) => x.id === lid) ?? null;
    setLine(ln);
    setAltPart(null);
    setNewRev(undefined);
    setQty(ln?.quantity ?? 1);
    setRevs([]);
    if (ln?.kind === "document" && ln.document_id) {
      api<Version[]>(`/api/documents/${ln.document_id}/versions`)
        .then((vs) => setRevs(Array.from(new Set(vs.filter((x) => x.released_at).map((x) => x.revision)))))
        .catch(() => setRevs([]));
    }
  }

  async function addPart() {
    if (!line) return;
    const body: Record<string, unknown> = { config_line_id: line.id, quantity: qty, chargeable, note: partNote };
    if (line.kind === "document" && newRev) body.new_revision = newRev;
    if (line.kind === "part" && altPart) body.part_id = altPart;
    if (await run("part", () => post("/parts", body), "已加入更換零件")) {
      setPartOpen(false);
      setLine(null);
      setPartNote("");
    }
  }

  async function upload(f: File | undefined) {
    if (!f) return;
    const fd = new FormData();
    fd.append("file", f);
    await run("photo", () => apiForm<ServiceOrder>(`/api/service/orders/${id}/photos`, fd), "已上傳照片");
    if (fileRef.current) fileRef.current.value = "";
  }

  async function calibration() {
    setBusy("cal");
    try {
      const r = await api<AssemblyRecord>(`/api/service/orders/${id}/calibration`, { method: "POST" });
      if (tablet) window.location.href = `/shop?r=${r.id}`;
      else {
        message.success(`校正紀錄 ${r.number}：請在車間平板逐項填寫`);
        load();
      }
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  const chargeableParts = o.parts.filter((p) => p.chargeable).length;
  const usedLines = new Set(o.parts.map((p) => p.config_line_id));

  return (
    <Space direction="vertical" size="middle" style={{ width: "100%" }} data-testid="service-order">
      <Card
        title={
          <Space wrap>
            <span style={{ fontSize: tablet ? 24 : undefined }}>{o.number}</span>
            <Tag>{o.type_label}</Tag>
            <Tag color={SERVICE_STATUS[o.status].color} data-testid="service-status">
              {o.status_label}
            </Tag>
            <Tag color={o.in_warranty ? "green" : "orange"} data-testid="service-warranty">
              {o.in_warranty ? "保固內" : "保固外"}
            </Tag>
            {o.overdue && <Tag color="red">逾期</Tag>}
          </Space>
        }
        extra={
          <Space wrap>
            {o.status === "open" && o.can_work && (
              <Button type="primary" icon={<PlayCircleOutlined />} style={big} loading={busy === "start"} onClick={() => run("start", () => post("/start"), "已開始")} data-testid="service-start">
                開始
              </Button>
            )}
            {work && (
              <Button type="primary" icon={<FileDoneOutlined />} style={big} onClick={() => setCompleteOpen(true)} data-testid="service-complete">
                完成工單
              </Button>
            )}
            {!tablet && o.status !== "cancelled" && <QualityFromSource sourceType="service_order" sourceId={o.id} />}
            {o.can_edit && o.status !== "cancelled" && chargeableParts > 0 && !o.quote && (
              <Popconfirm title={`以 ${chargeableParts} 項計價零件開備品報價單？`} onConfirm={() => run("quote", () => post("/quote"), "已開報價單")}>
                <Button loading={busy === "quote"} style={big} data-testid="service-quote">
                  開備品報價
                </Button>
              </Popconfirm>
            )}
            {o.can_edit && open && (
              <Button
                danger
                icon={<StopOutlined />}
                style={big}
                onClick={() => {
                  let reason = "";
                  modal.confirm({
                    title: `作廢 ${o.number}`,
                    content: <Input.TextArea rows={2} placeholder="作廢原因" onChange={(e) => (reason = e.target.value)} />,
                    onOk: () => run("cancel", () => post("/cancel", { reason }), "已作廢"),
                  });
                }}
              >
                作廢
              </Button>
            )}
            {o.can_reopen && o.status === "done" && (
              <Button
                icon={<RollbackOutlined />}
                onClick={() => {
                  let reason = "";
                  modal.confirm({
                    title: `重新開啟 ${o.number}`,
                    content: (
                      <>
                        <Typography.Paragraph type="secondary">更換零件寫入的組態與自動完成的 ECN 改裝會還原。</Typography.Paragraph>
                        <Input.TextArea rows={2} placeholder="重新開啟原因" onChange={(e) => (reason = e.target.value)} />
                      </>
                    ),
                    onOk: () => run("reopen", () => post("/reopen", { reason }), "已重新開啟"),
                  });
                }}
              >
                重新開啟
              </Button>
            )}
          </Space>
        }
      >
        <Descriptions size="small" column={tablet ? 1 : 3}>
          <Descriptions.Item label="機台">
            {tablet ? (
              o.machine.serial
            ) : (
              <Link href={`/machines/${o.machine.id}`}>{o.machine.serial}</Link>
            )}
            {o.machine.customer && `・${o.machine.customer}`}
          </Descriptions.Item>
          <Descriptions.Item label="機種">
            {o.machine.model.doc_number} {o.machine.model.title}
          </Descriptions.Item>
          <Descriptions.Item label="報修日">{o.reported_on ?? "—"}</Descriptions.Item>
          <Descriptions.Item label="保固">
            <Tag color={WARRANTY_COLOR[o.warranty.state]}>{o.warranty.state_label}</Tag>
            {o.warranty.end ? `到 ${o.warranty.end}（${o.warranty.source_label}）` : ""}
            {o.can_edit && open && (
              <Button type="link" size="small" onClick={() => setWarrantyEdit(true)} data-testid="service-warranty-edit">
                改判斷
              </Button>
            )}
          </Descriptions.Item>
          {o.warranty_reason && <Descriptions.Item label="保固判斷原因">{o.warranty_reason}</Descriptions.Item>}
          {o.field_report && (
            <Descriptions.Item label="現場回報">
              {tablet ? o.field_report.number : <Link href={`/field-reports/${o.field_report.id}`}>{o.field_report.number}</Link>}
            </Descriptions.Item>
          )}
          {o.quote && (
            <Descriptions.Item label="報價單">
              {tablet ? o.quote.number : <Link href={`/spare-quotes/${o.quote.id}`}>{o.quote.number}</Link>}
            </Descriptions.Item>
          )}
          <Descriptions.Item label="建立">
            {o.created_by} {dt(o.created_at)}
          </Descriptions.Item>
          {o.started_at && <Descriptions.Item label="開始">{dt(o.started_at)}</Descriptions.Item>}
          {o.completed_at && (
            <Descriptions.Item label="完成">
              {o.completed_by} {dt(o.completed_at)}
            </Descriptions.Item>
          )}
          {o.cancel_reason && <Descriptions.Item label="作廢原因">{o.cancel_reason}</Descriptions.Item>}
        </Descriptions>
      </Card>

      <Card title="服務內容">
        <Form form={form} layout="vertical" disabled={!work} size={tablet ? "large" : "middle"}>
          <Space wrap align="start">
            <Form.Item name="type" label="類型">
              <Select style={{ width: 140 }} disabled={!o.can_edit || !work} options={Object.entries(SERVICE_TYPES).map(([value, label]) => ({ value, label }))} />
            </Form.Item>
            <Form.Item name="assignee_id" label="負責人">
              <Select
                allowClear
                showSearch
                optionFilterProp="label"
                style={{ width: 180 }}
                disabled={!o.can_edit || !work}
                options={users.length ? users.map((u) => ({ value: u.id, label: u.display_name || u.username })) : o.assignee ? [{ value: o.assignee.id, label: o.assignee.name }] : []}
              />
            </Form.Item>
            <Form.Item name="scheduled_on" label="預定日">
              <DatePicker />
            </Form.Item>
            <Form.Item name="labor_hours" label="工時（小時）">
              <InputNumber min={0} max={1000} step={0.5} data-testid="service-hours" />
            </Form.Item>
          </Space>
          <Form.Item name="problem" label="問題／服務內容" rules={[{ required: true, whitespace: true, message: "請填寫問題" }]}>
            <Input.TextArea rows={2} />
          </Form.Item>
          <Form.Item name="cause" label="原因">
            <Input.TextArea rows={2} data-testid="service-cause" />
          </Form.Item>
          <Form.Item name="action" label="處理內容（完成前必填）">
            <Input.TextArea rows={3} data-testid="service-action" />
          </Form.Item>
          {work && (
            <Button type="primary" onClick={save} loading={busy === "save"} style={big} data-testid="service-save">
              儲存
            </Button>
          )}
        </Form>
      </Card>

      <Card
        title={`更換零件（${o.parts.length}）`}
        extra={
          work && (
            <Button onClick={() => { setChargeable(!o.in_warranty); setPartOpen(true); }} style={big} disabled={!o.config.length} data-testid="service-add-part">
              從組態加入
            </Button>
          )
        }
      >
        {!o.frozen && <Alert type="warning" showIcon style={{ marginBottom: 8 }} message="機台組態尚未凍結：更換零件寫入的是目前的組態清單。" />}
        <Table<ServicePart>
          rowKey="id"
          size="small"
          pagination={false}
          dataSource={o.parts}
          locale={{ emptyText: "沒有更換零件" }}
          columns={[
            { title: "圖號／料號", render: (_, p) => <>{p.number} <Typography.Text type="secondary">{p.name}</Typography.Text></> },
            { title: "變更", dataIndex: "change", width: 220 },
            { title: "數量", dataIndex: "quantity", width: 70 },
            { title: "計價", width: 70, render: (_, p) => (p.chargeable ? <Tag color="orange">計價</Tag> : <Tag>不計價</Tag>) },
            {
              title: "組態",
              width: 120,
              render: (_, p) => (p.applied ? <Tag color="green">已寫入{p.retrofits ? `・改裝 ${p.retrofits}` : ""}</Tag> : p.config_line_id ? "完成時寫入" : "—"),
            },
            { title: "備註", dataIndex: "note", ellipsis: true },
            ...(work
              ? [
                  {
                    title: "",
                    width: 50,
                    render: (_: unknown, p: ServicePart) => (
                      <Popconfirm title="移除這筆？" onConfirm={() => run("delpart", () => api<ServiceOrder>(`/api/service/orders/${id}/parts/${p.id}`, { method: "DELETE" }))}>
                        <Button size="small" type="text" danger icon={<DeleteOutlined />} />
                      </Popconfirm>
                    ),
                  },
                ]
              : []),
          ]}
        />
      </Card>

      <ServicePreloadCard orderId={o.id} canWork={!!work} tablet={tablet} />
      <ServiceClampCard orderId={o.id} canWork={!!work} tablet={tablet} />
      <ServiceLubeCard orderId={o.id} canWork={!!work} tablet={tablet} />

      {o.type === "calibration" && (
        <Card
          title="精度校正（與出廠檢驗比對）"
          data-testid="service-calibration"
          extra={
            work && (
              <Button type="primary" style={big} loading={busy === "cal"} onClick={calibration} data-testid="service-cal-start">
                {o.calibration ? (o.calibration.record.status === "completed" ? "查看校正紀錄" : "繼續校正紀錄") : "開始校正紀錄"}
              </Button>
            )
          }
        >
          {o.calibration ? (
            <>
              <Typography.Paragraph>
                校正紀錄{" "}
                {tablet ? o.calibration.record.number : <Link href={`/assembly/records/${o.calibration.record.id}`}>{o.calibration.record.number}</Link>}
                ・{o.calibration.record.done}/{o.calibration.record.step_total}・{o.calibration.record.status_label}
                {o.calibration.factory ? `；出廠檢驗 ${o.calibration.factory.number}` : "；這台機台沒有出廠檢驗紀錄可比對"}
              </Typography.Paragraph>
              <Table
                rowKey={(r) => `${r.step}-${r.label}`}
                size="small"
                pagination={false}
                dataSource={o.calibration.rows}
                columns={[
                  { title: "步驟", dataIndex: "step", width: 120 },
                  { title: "項目", dataIndex: "label" },
                  { title: "規格", dataIndex: "spec", width: 160 },
                  { title: "出廠值", width: 100, render: (_, r) => (r.factory ?? "—") + (r.factory !== null ? ` ${r.unit}` : "") },
                  { title: "這次", width: 100, render: (_, r) => (r.now ?? "—") + (r.now !== null ? ` ${r.unit}` : "") },
                  {
                    title: "差異",
                    width: 100,
                    render: (_, r) => (r.diff === null ? "—" : `${r.diff > 0 ? "+" : ""}${Number(r.diff.toPrecision(6))}`),
                  },
                  { title: "判定", width: 70, render: (_, r) => (r.result === "fail" ? <Tag color="red">NG</Tag> : r.result === "pass" ? <Tag color="green">OK</Tag> : "") },
                ]}
              />
            </>
          ) : (
            <Empty description="沿用機種的出廠檢驗指導書逐項量測，完成後與出廠值比對" />
          )}
        </Card>
      )}

      {o.type === "calibration" && o.cal_params && (
        <Card
          title="控制器參數與補償（校正前後）"
          data-testid="service-cal-params"
          extra={
            work && (
              <Button style={big} onClick={() => setParamSave(true)} data-testid="service-param-after">
                {o.cal_params.after ? "再存一版校正後參數" : "存校正後參數"}
              </Button>
            )
          }
        >
          <Space wrap style={{ marginBottom: 8 }}>
            <span>
              校正前：
              {o.cal_params.before ? (
                <Tag>
                  第 {o.cal_params.before.version} 版・{dayjs(o.cal_params.before.created_at).format("YYYY-MM-DD")}
                </Tag>
              ) : (
                "—"
              )}
            </span>
            <span>
              校正後：
              {o.cal_params.after ? (
                <>
                  <Tag color="blue">
                    第 {o.cal_params.after.version} 版・{o.cal_params.after.created_by}
                  </Tag>
                  <DeviationTag s={o.cal_params.after} />
                </>
              ) : (
                <Tag color={o.cal_params.required ? "orange" : "default"}>
                  {o.cal_params.required ? "尚未存（完成工單前要存）" : "尚未存"}
                </Tag>
              )}
            </span>
          </Space>
          {o.cal_params.diff && (
            <DiffView
              diff={o.cal_params.diff}
              names={[`校正前（第 ${o.cal_params.before?.version} 版）`, `校正後（第 ${o.cal_params.after?.version} 版）`]}
            />
          )}
          {o.cal_params.after_check.length > 0 && (
            <>
              <Typography.Text strong>校正後偏離範本的項目</Typography.Text>
              <CheckTable rows={o.cal_params.after_check} />
            </>
          )}
          {work && (
            <ParamSaveModal
              machineId={o.machine.id}
              open={paramSave}
              orderId={o.id}
              phase="after"
              title="存校正後參數與補償"
              onClose={() => setParamSave(false)}
              onSaved={() => {
                setParamSave(false);
                load();
              }}
            />
          )}
        </Card>
      )}

      <Card
        title={`照片（${o.photos.length}）`}
        extra={
          work && (
            <>
              <input ref={fileRef} type="file" accept="image/*" capture="environment" hidden onChange={(e) => upload(e.target.files?.[0])} data-testid="service-photo-input" />
              <Button icon={<CameraOutlined />} style={big} loading={busy === "photo"} onClick={() => fileRef.current?.click()}>
                拍照／上傳
              </Button>
            </>
          )
        }
      >
        {o.photos.length ? (
          <Image.PreviewGroup>
            <Space wrap>
              {o.photos.map((p) => (
                <div key={p.id} style={{ textAlign: "center" }}>
                  <Image src={p.url} width={tablet ? 180 : 140} height={tablet ? 135 : 105} style={{ objectFit: "cover" }} alt={p.caption} />
                  <div style={{ fontSize: 12, color: "#888" }}>
                    {p.caption || p.by}
                    {work && (
                      <Popconfirm title="刪除照片？" onConfirm={() => run("delphoto", () => api<ServiceOrder>(`/api/service/orders/${id}/photos/${p.id}`, { method: "DELETE" }))}>
                        <Button size="small" type="link" danger>
                          刪除
                        </Button>
                      </Popconfirm>
                    )}
                  </div>
                </div>
              ))}
            </Space>
          </Image.PreviewGroup>
        ) : (
          <Typography.Text type="secondary">沒有照片</Typography.Text>
        )}
      </Card>

      <Card title="客戶簽名" data-testid="service-signature">
        {o.signature_url && (
          <Space direction="vertical">
            <img src={o.signature_url} alt="客戶簽名" style={{ maxWidth: 360, border: "1px solid #eee" }} />
            <span>
              {o.customer_signer}・{dt(o.signed_at)}
            </span>
          </Space>
        )}
        {work && (
          <Space direction="vertical" style={{ width: "100%", maxWidth: 560, marginTop: o.signature_url ? 16 : 0 }}>
            {o.signature_url && <Typography.Text type="secondary">重新簽名會取代上面的簽名</Typography.Text>}
            <Input placeholder="簽名人姓名" value={signer} onChange={(e) => setSigner(e.target.value)} size={tablet ? "large" : "middle"} data-testid="service-signer" />
            <SignaturePad onChange={setSig} height={tablet ? 220 : 160} />
            <Button
              type="primary"
              style={big}
              disabled={!signer.trim() || !sig}
              loading={busy === "sign"}
              onClick={() => run("sign", () => post("/signature", { signer: signer.trim(), data_url: sig }), "已儲存簽名").then((x) => x && setSig(""))}
              data-testid="service-sign"
            >
              確認簽名
            </Button>
          </Space>
        )}
        {!o.signature_url && !work && <Typography.Text type="secondary">沒有客戶簽名</Typography.Text>}
      </Card>

      <Modal
        title="從機台組態加入更換零件"
        open={partOpen}
        onCancel={() => setPartOpen(false)}
        onOk={addPart}
        okButtonProps={{ disabled: !line, loading: busy === "part", "data-testid": "service-part-ok" } as never}
        destroyOnClose
      >
        <Space direction="vertical" style={{ width: "100%" }}>
          <Select
            showSearch
            optionFilterProp="label"
            placeholder="選組態列"
            style={{ width: "100%" }}
            value={line?.id}
            onChange={pickLine}
            data-testid="service-part-line"
            options={o.config.map((c) => ({
              value: c.id,
              disabled: usedLines.has(c.id),
              label: `${"　".repeat(Math.max(0, c.level - 1))}${c.number} ${c.name} ×${c.quantity}`,
            }))}
          />
          {line?.kind === "document" && (
            <Space>
              新版次
              <Select
                style={{ width: 160 }}
                placeholder={`目前 ${line.revision ?? "—"} 版；預設最新發行`}
                value={newRev}
                onChange={setNewRev}
                allowClear
                options={revs.map((r) => ({ value: r, label: `${r} 版${r === line.revision ? "（同版次）" : ""}` }))}
              />
            </Space>
          )}
          {line?.kind === "part" && (
            <div>
              替代料（不選表示同料號更換）
              <PartSearchSelect value={altPart} onChange={setAltPart} placeholder="搜尋替代外購件" />
            </div>
          )}
          <Space wrap>
            數量 <InputNumber min={0.001} value={qty} onChange={(v) => setQty(Number(v) || 1)} />
            <Checkbox checked={chargeable} onChange={(e) => setChargeable(e.target.checked)}>
              計價（保固外）
            </Checkbox>
          </Space>
          <Input placeholder="備註" value={partNote} onChange={(e) => setPartNote(e.target.value)} />
        </Space>
      </Modal>

      <Modal
        title="變更保固判斷"
        open={warrantyEdit}
        onCancel={() => setWarrantyEdit(false)}
        okButtonProps={{ disabled: !warrantyReason.trim(), loading: busy === "warranty" } as never}
        onOk={async () => {
          if (await run("warranty", () => api<ServiceOrder>(`/api/service/orders/${id}`, { method: "PUT", json: { in_warranty: !o.in_warranty, warranty_reason: warrantyReason.trim() } }), "已變更")) {
            setWarrantyEdit(false);
            setWarrantyReason("");
          }
        }}
      >
        <Typography.Paragraph>
          目前判斷為 <b>{o.in_warranty ? "保固內" : "保固外"}</b>，改為 <b>{o.in_warranty ? "保固外" : "保固內"}</b>；更換零件的計價會一併調整。
        </Typography.Paragraph>
        <Input.TextArea rows={2} placeholder="原因（例如：人為碰撞、合約保養）" value={warrantyReason} onChange={(e) => setWarrantyReason(e.target.value)} />
      </Modal>

      <Modal
        title={`完成 ${o.number}`}
        open={completeOpen}
        onCancel={() => setCompleteOpen(false)}
        okButtonProps={{ loading: busy === "complete", "data-testid": "service-complete-ok" } as never}
        onOk={async () => {
          if (await run("complete", () => post("/complete", { resolve_report: resolveReport }), "工單已完成")) setCompleteOpen(false);
        }}
      >
        <ul style={{ paddingLeft: 18 }}>
          <li>請先儲存處理內容。</li>
          {o.parts.some((p) => p.config_line_id) && <li>更換零件會寫入機台組態，對應的待改裝 ECN 會自動標為已改裝。</li>}
          {o.type === "calibration" && <li>精度校正紀錄要先完成。</li>}
          {o.cal_params?.required && !o.cal_params.after && <li>這台機台有控制器參數紀錄，要先存校正後的參數版本。</li>}
          {!o.signature_url && <li>還沒有客戶簽名（可以不簽）。</li>}
        </ul>
        {o.field_report && (
          <Checkbox checked={resolveReport} onChange={(e) => setResolveReport(e.target.checked)}>
            現場回報 {o.field_report.number} 一併結案
          </Checkbox>
        )}
      </Modal>
    </Space>
  );
}

export const typeOptions = (Object.keys(SERVICE_TYPES) as ServiceType[]).map((k) => ({ value: k, label: SERVICE_TYPES[k] }));
