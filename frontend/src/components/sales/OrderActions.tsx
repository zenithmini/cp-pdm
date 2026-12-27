"use client";

import { App, Checkbox, DatePicker, Form, Input, Modal, Radio, Select, Segmented, Typography } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import { useEffect, useState } from "react";
import DocPicker from "@/components/DocPicker";
import { api, type TaskTemplate } from "@/lib/api";
import type { Order, OrderStage } from "@/lib/sales";
import { useCurrentUser } from "@/lib/session";

type Done = (o: Order) => void;

function useSend(o: Order | null, onDone: Done) {
  const { message } = App.useApp();
  const [busy, setBusy] = useState(false);
  async function send(path: string, method: string, json: unknown, ok: string) {
    setBusy(true);
    try {
      const r = await api<Order>(`/api/sales-orders/${o!.id}/${path}`, { method, json });
      message.success(ok);
      onDone(r);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return { busy, send };
}

/** 回報某一階段的進度，或調整預定日。 */
export function StageModal({ order, stage, onClose, onDone }: { order: Order; stage: OrderStage | null; onClose: () => void; onDone: Done }) {
  const [form] = Form.useForm<{ status: string; done_on?: Dayjs | null; planned_on?: Dayjs | null; note?: string }>();
  const { busy, send } = useSend(order, onDone);
  const status = Form.useWatch("status", form);
  useEffect(() => {
    if (!stage) return;
    form.resetFields();
    form.setFieldsValue({
      status: stage.reported,
      done_on: stage.done_on ? dayjs(stage.done_on) : dayjs(),
      planned_on: stage.planned_on ? dayjs(stage.planned_on) : null,
      note: stage.note,
    });
  }, [stage, form]);
  const ship = stage?.key === "ship";
  return (
    <Modal
      title={stage ? `${order.number}　${stage.label}` : ""}
      open={!!stage}
      onCancel={onClose}
      okText="儲存"
      confirmLoading={busy}
      okButtonProps={{ "data-testid": "so-stage-ok" } as never}
      onOk={async () => {
        const v = await form.validateFields().catch(() => null);
        if (!v || !stage) return;
        await send(
          `stages/${stage.key}`,
          "PUT",
          {
            ...(stage.can_report ? { status: v.status, done_on: v.status === "done" ? v.done_on?.format("YYYY-MM-DD") : null } : {}),
            ...(ship || !v.planned_on ? {} : { planned_on: v.planned_on.format("YYYY-MM-DD") }),
            note: v.note ?? "",
          },
          "已更新",
        );
      }}
    >
      <Form form={form} layout="vertical">
        {stage?.can_report && (
          <Form.Item name="status" label="進度">
            <Radio.Group
              options={[
                { value: "", label: stage.source ? "由系統判斷" : "未開始" },
                { value: "in_progress", label: "進行中" },
                { value: "done", label: "完成" },
              ]}
            />
          </Form.Item>
        )}
        {stage?.can_report && status === "done" && (
          <Form.Item name="done_on" label={ship ? "出貨日" : "完成日"} rules={[{ required: true, message: "請填日期" }]}>
            <DatePicker disabledDate={(d) => d.isAfter(dayjs(), "day")} />
          </Form.Item>
        )}
        {!ship && (
          <Form.Item name="planned_on" label="預定完成日" extra="改過之後，重算預定日以外不會再自動調整">
            <DatePicker id="so-planned" allowClear={false} />
          </Form.Item>
        )}
        <Form.Item name="note" label="備註" extra="業務看得到">
          <Input.TextArea id="so-stage-note" rows={2} maxLength={1000} placeholder="例如：凸輪外發熱處理，預計 1/8 回廠" />
        </Form.Item>
      </Form>
    </Modal>
  );
}

/** 由訂單建立專案，可帶入工作範本。 */
export function ProjectModal({ order, open, onClose, onDone }: { order: Order; open: boolean; onClose: () => void; onDone: Done }) {
  const user = useCurrentUser();
  const [form] = Form.useForm<{ code: string; name: string; owner_id: number; template_id?: number | null }>();
  const [people, setPeople] = useState<{ id: number; display_name: string }[]>([]);
  const [templates, setTemplates] = useState<TaskTemplate[]>([]);
  const { busy, send } = useSend(order, onDone);
  const design = order.stages.find((s) => s.key === "design");
  useEffect(() => {
    if (!open) return;
    form.resetFields();
    form.setFieldsValue({ code: order.number.slice(0, 32), name: `${order.customer} ${order.lines.find((l) => !l.accessory)?.model ?? ""}`.trim(), owner_id: user.id });
    api<{ id: number; display_name: string }[]>("/api/tasks/assignees").then(setPeople).catch(() => {});
    api<TaskTemplate[]>("/api/task-templates").then(setTemplates).catch(() => {});
  }, [open, order, form, user.id]);
  return (
    <Modal
      title="由這張訂單建立專案"
      open={open}
      onCancel={onClose}
      okText="建立專案"
      confirmLoading={busy}
      okButtonProps={{ "data-testid": "so-project-ok" } as never}
      onOk={async () => {
        const v = await form.validateFields().catch(() => null);
        if (v) await send("project", "POST", v, `已建立專案 ${v.code}`);
      }}
    >
      <Form form={form} layout="vertical">
        <Form.Item name="code" label="專案代號" rules={[{ required: true, whitespace: true, message: "請填專案代號" }]}>
          <Input id="so-project-code" maxLength={32} />
        </Form.Item>
        <Form.Item name="name" label="專案名稱" rules={[{ required: true, whitespace: true, message: "請填專案名稱" }]}>
          <Input maxLength={200} />
        </Form.Item>
        <Form.Item name="owner_id" label="專案負責人" rules={[{ required: true, message: "請選負責人" }]}>
          <Select showSearch optionFilterProp="label" options={people.map((p) => ({ value: p.id, label: p.display_name }))} />
        </Form.Item>
        <Form.Item
          name="template_id"
          label="帶入工作範本"
          extra={design?.planned_on && design.planned_on > dayjs().format("YYYY-MM-DD") ? `工作會從今天排到設計預定日 ${design.planned_on}，之後可以再調整` : "工作會從今天排到交期，之後可以再調整"}
        >
          <Select id="so-project-template" allowClear placeholder="不帶入" options={templates.map((t) => ({ value: t.id, label: `${t.name}（${t.items.length} 項）` }))} />
        </Form.Item>
        <Typography.Text type="secondary">建立後，設計出圖的進度會由專案的工作與交付項目自動判斷。</Typography.Text>
      </Form>
    </Modal>
  );
}

/** 產生連號：M-015 → M-016、M-017。 */
function serials(first: string, n: number): string[] {
  const m = first.trim().match(/^(.*?)(\d+)$/);
  if (!m) return n > 1 ? Array.from({ length: n }, (_, i) => `${first.trim()}-${i + 1}`) : [first.trim()];
  return Array.from({ length: n }, (_, i) => m[1] + String(Number(m[2]) + i).padStart(m[2].length, "0"));
}

/** 建立機台（連號）或連結已建立的機台。 */
export function MachinesModal({ order, open, onClose, onDone }: { order: Order; open: boolean; onClose: () => void; onDone: Done }) {
  const need = Math.max(order.lines.filter((l) => !l.accessory).reduce((a, l) => a + l.quantity, 0) - order.machines.length, 1);
  const doc = order.lines.find((l) => !l.accessory)?.document;
  const [mode, setMode] = useState<"new" | "link">("new");
  const [form] = Form.useForm<{ model: number[]; first: string; ids: number[] }>();
  const [list, setList] = useState<{ id: number; serial: string; customer: string; model: string }[]>([]);
  const [count, setCount] = useState(need);
  const { busy, send } = useSend(order, onDone);
  const first = Form.useWatch("first", form) ?? "";
  const made = first.trim() ? serials(first, count) : [];
  useEffect(() => {
    if (!open) return;
    setMode("new");
    setCount(need);
    form.resetFields();
    form.setFieldsValue({ model: doc ? [doc.id] : [] });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, form]);
  const search = (q: string) =>
    api<{ items: { id: number; serial: string; customer: string; status: string; model: { full_number: string } }[] }>(`/api/machines?q=${encodeURIComponent(q)}`)
      .then((r) => setList(r.items.filter((m) => m.status !== "retired" && !order.machines.some((x) => x.id === m.id)).map((m) => ({ ...m, model: m.model.full_number }))))
      .catch(() => {});
  useEffect(() => {
    if (open && mode === "link") void search("");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, mode]);
  return (
    <Modal
      title="這張訂單的機台"
      open={open}
      onCancel={onClose}
      okText={mode === "new" ? `建立 ${count} 台` : "連結"}
      confirmLoading={busy}
      okButtonProps={{ "data-testid": "so-machines-ok" } as never}
      onOk={async () => {
        const v = await form.validateFields().catch(() => null);
        if (!v) return;
        if (mode === "new") await send("machines", "POST", { model_document_id: v.model[0], serials: made }, `已建立 ${made.length} 台`);
        else await send("machines/link", "POST", { ids: v.ids }, "已連結");
      }}
    >
      <Segmented
        style={{ marginBottom: 16 }}
        value={mode}
        onChange={(v) => setMode(v as "new" | "link")}
        options={[
          { value: "new", label: "建立新機台" },
          { value: "link", label: "連結已有的機台" },
        ]}
      />
      <Form form={form} layout="vertical">
        {mode === "new" ? (
          <>
            <Form.Item name="model" label="機種（頂層組立圖）" rules={[{ required: true, type: "array", min: 1, message: "請選機種" }]}>
              <DocPicker maxCount={1} initial={doc ? [{ id: doc.id, doc_number: doc.number, title: doc.title } as never] : []} placeholder="輸入組立圖號或名稱" />
            </Form.Item>
            <Form.Item name="first" label="第一台序號" rules={[{ required: true, whitespace: true, message: "請填序號" }]}>
              <Input id="so-serial" maxLength={60} placeholder="例如 M-2027-015" />
            </Form.Item>
            <Form.Item label="台數" extra={made.length ? `會建立：${made.slice(0, 6).join("、")}${made.length > 6 ? `…共 ${made.length} 台` : ""}` : `訂單還缺 ${need} 台`}>
              <Select value={count} onChange={setCount} style={{ width: 100 }} options={Array.from({ length: Math.max(need, 1) }, (_, i) => ({ value: i + 1, label: `${i + 1} 台` }))} />
            </Form.Item>
          </>
        ) : (
          <Form.Item name="ids" label="機台" rules={[{ required: true, message: "請選機台" }]} extra="連結後，機台的訂單號會改成這張藍單">
            <Select mode="multiple" showSearch filterOption={false} onSearch={search} placeholder="輸入序號或客戶" options={list.map((m) => ({ value: m.id, label: `${m.serial} ${m.model} ${m.customer}` }))} />
          </Form.Item>
        )}
      </Form>
    </Modal>
  );
}

/** 業務核對：無誤，或寫出要修改的地方。 */
export function CheckModal({ order, open, onClose, onDone }: { order: Order; open: boolean; onClose: () => void; onDone: Done }) {
  const [text, setText] = useState("");
  const { busy, send } = useSend(order, onDone);
  useEffect(() => {
    if (open) setText("");
  }, [open]);
  return (
    <Modal
      title={`回報要修改：${order.number}`}
      open={open}
      onCancel={onClose}
      okText="送出"
      okButtonProps={{ disabled: !text.trim(), loading: busy, "data-testid": "so-wrong-ok" } as never}
      onOk={() => send("check", "POST", { ok: false, text }, "已通知設計部")}
    >
      <Input.TextArea id="so-wrong" autoFocus rows={4} maxLength={2000} value={text} onChange={(e) => setText(e.target.value)} placeholder="登錄錯的地方，或客戶要改什麼，例如：數量應該是 3 台；客戶要提前到 1/20" />
    </Modal>
  );
}

/** 取消訂單。 */
export function CancelModal({ order, open, onClose, onDone }: { order: Order; open: boolean; onClose: () => void; onDone: Done }) {
  const [text, setText] = useState("");
  const [sure, setSure] = useState(false);
  const { busy, send } = useSend(order, onDone);
  useEffect(() => {
    if (open) {
      setText("");
      setSure(false);
    }
  }, [open]);
  const busyWork = order.machines.length > 0 || !!order.project;
  return (
    <Modal
      title={`取消訂單 ${order.number}`}
      open={open}
      onCancel={onClose}
      okText="取消這張訂單"
      okButtonProps={{ danger: true, disabled: !text.trim() || (busyWork && !sure), loading: busy }}
      onOk={() => send("cancel", "POST", { text }, "已取消，並通知業務與相關同仁")}
    >
      <Input.TextArea autoFocus rows={3} maxLength={1000} value={text} onChange={(e) => setText(e.target.value)} placeholder="取消的原因，業務會看到" />
      {busyWork && (
        <Checkbox style={{ marginTop: 12 }} checked={sure} onChange={(e) => setSure(e.target.checked)}>
          我知道專案與機台不會一起取消，需要另外處理
        </Checkbox>
      )}
    </Modal>
  );
}
