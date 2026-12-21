"use client";

import { EditOutlined, PrinterOutlined } from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  DatePicker,
  Descriptions,
  Input,
  InputNumber,
  Modal,
  Radio,
  Select,
  Space,
  Table,
  Tabs,
  Tag,
  Typography,
  Upload,
} from "antd";
import dayjs, { type Dayjs } from "dayjs";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import GaugeForm from "@/components/GaugeForm";
import { GaugeValidityTag } from "@/components/Gauges";
import QualityFromSource from "@/components/QualityFromSource";
import { api, apiForm, authUrl, type GaugeBrief, type GaugeDetail, type GaugeEvent, type GaugePoint, type GaugeUseRow, type User } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

const RESULT_COLOR: Record<string, string> = { pass: "green", adjusted: "blue", fail: "red" };
const USE_STATUS: Record<string, { label: string; color: string }> = {
  valid: { label: "有效", color: "green" },
  warn: { label: "過期提醒", color: "orange" },
  override: { label: "特准", color: "red" },
};
const ymd = (d: Dayjs | null) => (d ? d.format("YYYY-MM-DD") : null);

type Mode = null | "edit" | "send" | "cal" | "check" | "borrow" | "status" | "review";

function useAct(id: number, setG: (g: GaugeDetail) => void) {
  const { message } = App.useApp();
  const [busy, setBusy] = useState(false);
  const act = useCallback(
    async (path: string, json: unknown, ok: string) => {
      setBusy(true);
      try {
        const g = await api<GaugeDetail>(`/api/gauges/${id}/${path}`, { method: "POST", json });
        setG(g);
        message.success(ok);
        return g;
      } catch (e) {
        message.error((e as Error).message);
        return null;
      } finally {
        setBusy(false);
      }
    },
    [id, message, setG],
  );
  return { act, busy, setBusy };
}

function CalibrateModal({ g, open, onClose, setG }: { g: GaugeDetail; open: boolean; onClose: () => void; setG: (g: GaugeDetail) => void }) {
  const { message } = App.useApp();
  const { act, busy } = useAct(g.id, setG);
  const [type, setType] = useState<"external" | "internal">(g.cal_type === "internal" ? "internal" : "external");
  const [on, setOn] = useState<Dayjs | null>(dayjs());
  const [result, setResult] = useState<string>("pass");
  const [vendor, setVendor] = useState<number | null>(null);
  const [cert, setCert] = useState("");
  const [cost, setCost] = useState<number | null>(null);
  const [note, setNote] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [vendors, setVendors] = useState<{ id: number; name: string }[]>([]);
  const [stds, setStds] = useState<GaugeBrief[]>([]);
  const [stdIds, setStdIds] = useState<number[]>([]);
  const [pts, setPts] = useState<GaugePoint[]>([{ label: "", nominal: 0, measured: 0, tol: 0.002 }]);
  useEffect(() => {
    if (!open) return;
    api<{ id: number; name: string }[]>("/api/vendors").then(setVendors).catch(() => undefined);
    api<GaugeBrief[]>("/api/gauges?standard=true").then((r) => setStds(r.filter((x) => x.id !== g.id))).catch(() => undefined);
  }, [open, g.id]);
  const setPt = (i: number, k: keyof GaugePoint, v: unknown) => setPts((p) => p.map((x, j) => (j === i ? { ...x, [k]: v } : x)));
  const judge = (p: GaugePoint) => (p.measured == null || p.nominal == null || p.tol == null ? null : Math.abs(p.measured - p.nominal) <= p.tol + 1e-12);
  async function save() {
    const body =
      type === "external"
        ? { cal_type: type, on_date: ymd(on), result, vendor_id: vendor, cert_no: cert, cost, note }
        : { cal_type: type, on_date: ymd(on), standard_ids: stdIds, points: pts, note };
    const x = await act("calibrations", body, "已登錄校正結果");
    if (!x) return;
    if (file && type === "external") {
      const ev = x.events.find((e) => e.kind === "calibration");
      if (ev) {
        const fd = new FormData();
        fd.append("file", file);
        try {
          setG(await apiForm<GaugeDetail>(`/api/gauges/${g.id}/events/${ev.id}/cert`, fd));
        } catch (e) {
          message.error((e as Error).message);
        }
      }
    }
    onClose();
  }
  return (
    <Modal title={`登錄校正：${g.number}`} open={open} onCancel={onClose} onOk={save} okText="儲存" confirmLoading={busy} width={720} destroyOnClose>
      <Space direction="vertical" style={{ width: "100%" }}>
        <Space wrap>
          <Radio.Group value={type} onChange={(e) => setType(e.target.value)} optionType="button" data-testid="cal-type"
            options={[{ value: "external", label: "外校（收回）" }, { value: "internal", label: "內校" }]} />
          <DatePicker value={on} onChange={setOn} allowClear={false} disabledDate={(d) => d.isAfter(dayjs(), "day")} />
        </Space>
        {type === "external" ? (
          <>
            <Space wrap>
              <Select value={result} onChange={setResult} style={{ width: 140 }} data-testid="cal-result"
                options={[{ value: "pass", label: "合格" }, { value: "adjusted", label: "調整後合格" }, { value: "fail", label: "不合格" }]} />
              <Select allowClear showSearch optionFilterProp="label" placeholder="校正機構（空白沿用送校）" value={vendor ?? undefined}
                onChange={(v) => setVendor(v ?? null)} options={vendors.map((v) => ({ value: v.id, label: v.name }))} style={{ width: 240 }} />
            </Space>
            <Space wrap>
              <Input placeholder="證書號碼" value={cert} onChange={(e) => setCert(e.target.value)} style={{ width: 200 }} data-testid="cal-cert-no" />
              <InputNumber placeholder="費用" min={0} value={cost} onChange={(v) => setCost(v)} style={{ width: 140 }} />
              <Upload beforeUpload={(f) => { setFile(f); return false; }} maxCount={1} onRemove={() => setFile(null)} accept=".pdf,image/*">
                <Button data-testid="cal-cert-file">上傳證書</Button>
              </Upload>
            </Space>
          </>
        ) : (
          <>
            <Select mode="multiple" placeholder="使用的標準件" value={stdIds} onChange={setStdIds} style={{ width: "100%" }} data-testid="cal-standards"
              options={stds.map((s) => ({ value: s.id, label: `${s.number} ${s.name}${s.validity === "invalid" ? "（無效）" : ""}`, disabled: s.validity === "invalid" }))} />
            <Table<GaugePoint>
              size="small"
              pagination={false}
              rowKey={(_, i) => String(i)}
              dataSource={pts}
              data-testid="cal-points"
              columns={[
                { title: "量測點", render: (_, p, i) => <Input size="small" value={p.label} onChange={(e) => setPt(i, "label", e.target.value)} placeholder="例如 10 mm" /> },
                { title: "標稱值", width: 110, render: (_, p, i) => <InputNumber size="small" value={p.nominal} onChange={(v) => setPt(i, "nominal", v)} data-testid={`pt-nominal-${i}`} /> },
                { title: "實測值", width: 110, render: (_, p, i) => <InputNumber size="small" value={p.measured} onChange={(v) => setPt(i, "measured", v)} data-testid={`pt-measured-${i}`} /> },
                { title: "允差 ±", width: 100, render: (_, p, i) => <InputNumber size="small" min={0} value={p.tol} onChange={(v) => setPt(i, "tol", v)} data-testid={`pt-tol-${i}`} /> },
                { title: "判定", width: 70, render: (_, p) => { const j = judge(p); return j == null ? "" : <Tag color={j ? "green" : "red"}>{j ? "OK" : "NG"}</Tag>; } },
                { title: "", width: 40, render: (_, __, i) => pts.length > 1 && <Button size="small" type="text" onClick={() => setPts((p) => p.filter((_, j) => j !== i))}>✕</Button> },
              ]}
            />
            <Button size="small" onClick={() => setPts((p) => [...p, { label: "", nominal: 0, measured: 0, tol: p[p.length - 1]?.tol ?? 0.002 }])} data-testid="cal-add-point">
              加量測點
            </Button>
          </>
        )}
        <Input.TextArea rows={2} placeholder="說明" value={note} onChange={(e) => setNote(e.target.value)} />
        <Typography.Text type="secondary">合格：下次校正日＝校正日＋週期（{g.cal_interval_days ?? 365} 天）。不合格：量具停用，並列出受影響的量測紀錄。</Typography.Text>
      </Space>
    </Modal>
  );
}

function CheckModal({ g, open, onClose, setG }: { g: GaugeDetail; open: boolean; onClose: () => void; setG: (g: GaugeDetail) => void }) {
  const { message } = App.useApp();
  const [result, setResult] = useState("pass");
  const [on, setOn] = useState<Dayjs | null>(dayjs());
  const [note, setNote] = useState("");
  const [photo, setPhoto] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  async function save() {
    setBusy(true);
    try {
      const fd = new FormData();
      fd.append("data", JSON.stringify({ result, on_date: ymd(on), note }));
      if (photo) fd.append("photo", photo);
      setG(await apiForm<GaugeDetail>(`/api/gauges/${g.id}/checks`, fd));
      message.success("已登錄點檢");
      onClose();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal title={`點檢：${g.number}`} open={open} onCancel={onClose} onOk={save} okText="儲存" confirmLoading={busy} destroyOnClose>
      <Space direction="vertical" style={{ width: "100%" }}>
        <Space>
          <Radio.Group value={result} onChange={(e) => setResult(e.target.value)} optionType="button" data-testid="check-result"
            options={[{ value: "pass", label: "合格" }, { value: "adjusted", label: "調整後合格" }, { value: "fail", label: "不合格" }]} />
          <DatePicker value={on} onChange={setOn} allowClear={false} />
        </Space>
        <Input.TextArea rows={2} placeholder="點檢內容（不合格必填）" value={note} onChange={(e) => setNote(e.target.value)} data-testid="check-note" />
        <Upload beforeUpload={(f) => { setPhoto(f); return false; }} maxCount={1} onRemove={() => setPhoto(null)} accept="image/*">
          <Button>附照片</Button>
        </Upload>
      </Space>
    </Modal>
  );
}

function BorrowModal({ g, open, onClose, setG }: { g: GaugeDetail; open: boolean; onClose: () => void; setG: (g: GaugeDetail) => void }) {
  const me = useCurrentUser();
  const { act, busy } = useAct(g.id, setG);
  const [users, setUsers] = useState<User[]>([]);
  const [who, setWho] = useState<number>(me.id);
  const [due, setDue] = useState<Dayjs | null>(null);
  const [note, setNote] = useState("");
  useEffect(() => {
    if (open && canEdit(me) && !users.length) api<User[]>("/api/users").then((u) => setUsers(u.filter((x) => x.is_active))).catch(() => undefined);
  }, [open, me, users.length]);
  async function save() {
    if (await act("borrow", { user_id: who, due_back_on: ymd(due), note }, "已登記借用")) onClose();
  }
  return (
    <Modal title={`借用：${g.number} ${g.name}`} open={open} onCancel={onClose} onOk={save} okText="借用" confirmLoading={busy} destroyOnClose>
      <Space direction="vertical" style={{ width: "100%" }}>
        {canEdit(me) && (
          <Select showSearch optionFilterProp="label" value={who} onChange={setWho} style={{ width: 220 }}
            options={(users.length ? users : [me]).map((u) => ({ value: u.id, label: u.display_name || u.username }))} />
        )}
        <Space>
          <span>預計歸還</span>
          <DatePicker value={due} onChange={setDue} placeholder="空白依預設天數" disabledDate={(d) => d.isBefore(dayjs(), "day")} />
        </Space>
        <Input placeholder="用途（例如 RT-320 組裝）" value={note} onChange={(e) => setNote(e.target.value)} />
      </Space>
    </Modal>
  );
}

function SmallModal({ title, open, onClose, onOk, busy, children }: {
  title: string; open: boolean; onClose: () => void; onOk: () => void; busy: boolean; children: React.ReactNode;
}) {
  return (
    <Modal title={title} open={open} onCancel={onClose} onOk={onOk} okText="確定" confirmLoading={busy} destroyOnClose>
      <Space direction="vertical" style={{ width: "100%" }}>{children}</Space>
    </Modal>
  );
}

function UseTable({ rows, testid }: { rows: GaugeUseRow[]; testid: string }) {
  return (
    <Table<GaugeUseRow>
      rowKey="id"
      size="small"
      dataSource={rows}
      pagination={{ pageSize: 20, hideOnSinglePage: true }}
      locale={{ emptyText: "沒有使用紀錄" }}
      data-testid={testid}
      columns={[
        { title: "日期", width: 110, dataIndex: "used_on" },
        { title: "紀錄", render: (_, u) => (u.link ? <Link href={u.link}>{u.label}</Link> : u.label) },
        { title: "機台", width: 110, render: (_, u) => u.machine && <Link href={`/machines/${u.machine.id}`}>{u.machine.serial}</Link> },
        { title: "文件", dataIndex: "document", ellipsis: true },
        { title: "使用時", width: 120, render: (_, u) => <Tag color={USE_STATUS[u.status]?.color} title={u.override_reason}>{USE_STATUS[u.status]?.label}</Tag> },
      ]}
    />
  );
}

export default function GaugePage() {
  const { id } = useParams<{ id: string }>();
  const gid = Number(id);
  const me = useCurrentUser();
  const { message } = App.useApp();
  const [g, setG] = useState<GaugeDetail | null>(null);
  const [mode, setMode] = useState<Mode>(null);
  const [vendors, setVendors] = useState<{ id: number; name: string }[]>([]);
  const [f, setF] = useState<Record<string, unknown>>({});
  const { act, busy } = useAct(gid, setG);
  useEffect(() => {
    api<GaugeDetail>(`/api/gauges/${gid}`).then(setG).catch((e) => message.error(e.message));
  }, [gid, message]);
  useEffect(() => {
    if (mode === "send" && !vendors.length) api<{ id: number; name: string }[]>("/api/vendors").then(setVendors).catch(() => undefined);
    setF({});
  }, [mode, vendors.length]);
  if (!g) return <Card loading />;
  const close = () => setMode(null);
  const measuring = g.kind === "gauge" || g.kind === "instrument";
  const edit = g.can_edit && g.status !== "scrapped";
  const set = (k: string, v: unknown) => setF((p) => ({ ...p, [k]: v }));

  return (
    <Space direction="vertical" style={{ width: "100%" }} size={12} data-testid="gauge-page">
      <Card
        title={
          <Space wrap>
            <span data-testid="gauge-title">{g.number} {g.name}</span>
            <Tag>{g.kind_label}</Tag>
            <Tag color={g.status === "active" ? "default" : g.status === "calibrating" ? "blue" : "red"} data-testid="gauge-status">{g.status_label}</Tag>
            <GaugeValidityTag g={g} />
            {g.is_standard && <Tag color="purple">標準件</Tag>}
            {g.borrowed_by && <Tag color={g.borrow_overdue ? "red" : "gold"} data-testid="gauge-borrowed-tag">借用中：{g.borrowed_by.name}</Tag>}
          </Space>
        }
        extra={<Link href="/gauges">量具清單</Link>}
      >
        <Space wrap style={{ marginBottom: 12 }}>
          {edit && <Button icon={<EditOutlined />} onClick={() => setMode("edit")}>編輯</Button>}
          {edit && measuring && g.cal_type !== "none" && g.status !== "calibrating" && g.cal_type === "external" && !g.borrowed_by && (
            <Button onClick={() => setMode("send")} data-testid="gauge-send">送校</Button>
          )}
          {edit && measuring && g.cal_type !== "none" && !g.borrowed_by && (
            <Button type="primary" onClick={() => setMode("cal")} data-testid="gauge-calibrate">登錄校正</Button>
          )}
          {edit && !measuring && <Button type="primary" onClick={() => setMode("check")} data-testid="gauge-check">點檢</Button>}
          {g.can_borrow && <Button onClick={() => setMode("borrow")} data-testid="gauge-borrow">借用</Button>}
          {g.can_return && (
            <Button onClick={() => act("return", {}, "已歸還")} loading={busy} data-testid="gauge-return">歸還</Button>
          )}
          {edit && <Button onClick={() => setMode("status")} data-testid="gauge-status-btn">停用／報廢</Button>}
          <Button icon={<PrinterOutlined />} href={authUrl(`/api/gauges/labels.pdf?ids=${g.id}`)} target="_blank">標籤</Button>
        </Space>

        {g.needs_review && (
          <Alert type="warning" showIcon style={{ marginBottom: 12 }} data-testid="gauge-review-alert" message="對應圖面已改版，請確認治具是否仍適用"
            description={g.review_note}
            action={g.can_edit && <Button size="small" onClick={() => setMode("review")} data-testid="gauge-review">確認</Button>} />
        )}
        {g.cal_result === "fail" && (
          <Alert type="error" showIcon style={{ marginBottom: 12 }} data-testid="gauge-fail-alert"
            message={`校正不合格：可能影響 ${g.affected.length} 筆量測紀錄`}
            description={
              <Space direction="vertical" style={{ width: "100%" }}>
                <UseTable rows={g.affected} testid="gauge-affected" />
                <QualityFromSource sourceType="gauge" sourceId={g.id} />
              </Space>
            } />
        )}
        {g.status !== "active" && g.status_note && <Alert type="info" showIcon style={{ marginBottom: 12 }} message={g.status_note} />}

        <Descriptions size="small" column={{ xs: 1, sm: 2, lg: 3 }} bordered>
          <Descriptions.Item label="規格">{g.spec || "—"}</Descriptions.Item>
          <Descriptions.Item label="廠牌／型號">{[g.maker, g.model_no].filter(Boolean).join(" ") || "—"}</Descriptions.Item>
          <Descriptions.Item label="序號">{g.serial_no || "—"}</Descriptions.Item>
          <Descriptions.Item label="位置">{g.location || "—"}</Descriptions.Item>
          <Descriptions.Item label="保管人">{g.owner?.name ?? "—"}</Descriptions.Item>
          {measuring ? (
            <>
              <Descriptions.Item label="校正方式">{g.cal_type_label}{g.cal_interval_days && g.cal_type !== "none" ? `，每 ${g.cal_interval_days} 天` : ""}</Descriptions.Item>
              <Descriptions.Item label="上次校正">{g.last_cal_on ?? "—"}</Descriptions.Item>
              <Descriptions.Item label="下次校正"><span data-testid="gauge-next-due">{g.next_due_on ?? "—"}</span>{g.cal_result === "fail" ? "（校正不合格，重新校正合格後才有效）" : g.days_left != null && `（${g.days_left >= 0 ? `剩 ${g.days_left} 天` : `過期 ${-g.days_left} 天`}）`}</Descriptions.Item>
            </>
          ) : (
            <>
              <Descriptions.Item label="對應圖號">{g.document ? <Link href={`/documents/${g.document.id}`}>{g.document.full_number}</Link> : "—"}{g.revision && `（依 ${g.revision} 版）`}</Descriptions.Item>
              <Descriptions.Item label="上次點檢">{g.last_check_on ?? "—"}</Descriptions.Item>
              <Descriptions.Item label="下次點檢">{g.next_check_due_on ?? "—"}{g.check_interval_days ? `（每 ${g.check_interval_days} 天）` : ""}</Descriptions.Item>
            </>
          )}
          {g.borrowed_by && <Descriptions.Item label="預計歸還">{g.due_back_on}{g.borrow_note && `；${g.borrow_note}`}</Descriptions.Item>}
          {g.notes && <Descriptions.Item label="備註" span={3}>{g.notes}</Descriptions.Item>}
        </Descriptions>
      </Card>

      <Card>
        <Tabs items={[
          {
            key: "events", label: `履歷（${g.events.length}）`,
            children: (
              <Table<GaugeEvent>
                rowKey="id" size="small" dataSource={g.events} pagination={{ pageSize: 20, hideOnSinglePage: true }} data-testid="gauge-events"
                expandable={{
                  rowExpandable: (e) => e.points.length > 0,
                  expandedRowRender: (e) => (
                    <Table<GaugePoint> size="small" pagination={false} rowKey={(_, i) => String(i)} dataSource={e.points}
                      columns={[
                        { title: "量測點", dataIndex: "label" },
                        { title: "標稱值", dataIndex: "nominal" },
                        { title: "實測值", dataIndex: "measured" },
                        { title: "誤差", dataIndex: "error", render: (v: number) => (v > 0 ? `+${v}` : v) },
                        { title: "允差", dataIndex: "tol", render: (v: number) => `±${v}` },
                        { title: "判定", dataIndex: "result", render: (v: string) => <Tag color={v === "pass" ? "green" : "red"}>{v === "pass" ? "OK" : "NG"}</Tag> },
                      ]} />
                  ),
                }}
                columns={[
                  { title: "日期", width: 110, dataIndex: "on_date" },
                  { title: "項目", width: 110, render: (_, e) => <>{e.kind_label}{e.cal_type_label && e.kind === "calibration" && `（${e.cal_type_label}）`}</> },
                  { title: "結果", width: 100, render: (_, e) => e.result && <Tag color={RESULT_COLOR[e.result]}>{e.result_label}</Tag> },
                  {
                    title: "內容",
                    render: (_, e) => (
                      <Space direction="vertical" size={0}>
                        {(e.vendor || e.cert_no) && <span>{[e.vendor, e.cert_no && `證書 ${e.cert_no}`, e.cost != null && `費用 ${e.cost.toLocaleString()}`].filter(Boolean).join("，")}</span>}
                        {e.standards && e.standards.length > 0 && <span>標準件：{e.standards.join("、")}</span>}
                        {e.user && <span>借用人：{e.user}</span>}
                        {e.note && <span>{e.note}</span>}
                        <Space>
                          {e.cert_url && <a href={authUrl(e.cert_url)} target="_blank" rel="noreferrer">{e.cert_name || "證書"}</a>}
                          {e.photo_url && <a href={authUrl(e.photo_url)} target="_blank" rel="noreferrer">照片</a>}
                        </Space>
                      </Space>
                    ),
                  },
                  { title: "登錄人", width: 90, dataIndex: "by" },
                  {
                    title: "", width: 90,
                    render: (_, e) => e.kind === "calibration" && e.cal_type === "external" && !e.cert_url && edit && (
                      <Upload showUploadList={false} accept=".pdf,image/*" beforeUpload={(file) => {
                        const fd = new FormData();
                        fd.append("file", file);
                        apiForm<GaugeDetail>(`/api/gauges/${g.id}/events/${e.id}/cert`, fd).then(setG).catch((err) => message.error(err.message));
                        return false;
                      }}>
                        <Button size="small">補證書</Button>
                      </Upload>
                    ),
                  },
                ]}
              />
            ),
          },
          { key: "uses", label: `使用紀錄（${g.uses.length}）`, children: <UseTable rows={g.uses} testid="gauge-uses" /> },
        ]} />
        <Typography.Text type="secondary">建立：{g.created_by}　{g.created_at ? dayjs(g.created_at).format("YYYY-MM-DD") : ""}</Typography.Text>
      </Card>

      <GaugeForm open={mode === "edit"} onClose={close} initial={g} onSaved={(x) => { setG(x); close(); }} />
      {mode === "cal" && <CalibrateModal g={g} open onClose={close} setG={setG} />}
      {mode === "check" && <CheckModal g={g} open onClose={close} setG={setG} />}
      {mode === "borrow" && <BorrowModal g={g} open onClose={close} setG={setG} />}
      <SmallModal title={`送校：${g.number}`} open={mode === "send"} onClose={close} busy={busy}
        onOk={async () => { if (await act("send", f, "已送校")) close(); }}>
        <Select allowClear showSearch optionFilterProp="label" placeholder="校正機構" onChange={(v) => set("vendor_id", v ?? null)}
          options={vendors.map((v) => ({ value: v.id, label: v.name }))} style={{ width: 260 }} data-testid="send-vendor" />
        <Input.TextArea rows={2} placeholder="說明" onChange={(e) => set("note", e.target.value)} />
      </SmallModal>
      <SmallModal title="變更狀態" open={mode === "status"} onClose={close} busy={busy}
        onOk={async () => { if (await act("status", { status: f.status ?? "out_of_service", note: f.note ?? "" }, "已變更狀態")) close(); }}>
        <Radio.Group defaultValue="out_of_service" onChange={(e) => set("status", e.target.value)}
          options={[{ value: "out_of_service", label: "停用" }, { value: "scrapped", label: "報廢" }, ...(g.status === "out_of_service" ? [{ value: "active", label: "恢復可用" }] : [])]} />
        <Input.TextArea rows={2} placeholder="原因（停用、報廢必填）" onChange={(e) => set("note", e.target.value)} data-testid="status-note" />
        {g.status === "out_of_service" && g.cal_result === "fail" && <Typography.Text type="secondary">校正不合格的量具請重新校正合格後再使用。</Typography.Text>}
      </SmallModal>
      <SmallModal title="圖面改版確認" open={mode === "review"} onClose={close} busy={busy}
        onOk={async () => { if (await act("review", { action: f.action ?? "still_ok", note: f.note ?? "" }, "已確認")) close(); }}>
        <Typography.Text>{g.review_note}</Typography.Text>
        <Radio.Group defaultValue="still_ok" onChange={(e) => set("action", e.target.value)} data-testid="review-action"
          options={[{ value: "still_ok", label: "不受影響，沿用" }, { value: "modified", label: "已修改治具" }, { value: "out_of_service", label: "停用" }]} />
        <Input.TextArea rows={2} placeholder="確認說明" onChange={(e) => set("note", e.target.value)} data-testid="review-note" />
      </SmallModal>
    </Space>
  );
}
