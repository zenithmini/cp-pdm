"use client";

import { CheckCircleOutlined, DeleteOutlined, DownloadOutlined, EditOutlined, PlusOutlined, WarningOutlined } from "@ant-design/icons";
import {
  App,
  Button,
  Card,
  Checkbox,
  DatePicker,
  Form,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Select,
  Space,
  Statistic,
  Table,
  Tag,
  Typography,
} from "antd";
import dayjs from "dayjs";
import { useCallback, useEffect, useState } from "react";
import {
  api,
  type Disposition,
  type DispAction,
  type DispLocation,
  type EcnEffectivity,
  type EcnEffItem,
  type EffectivityKind,
  type User,
} from "@/lib/api";
import { useCurrentUser } from "@/lib/session";

export const money = (v: number | null | undefined) => (v == null ? "—" : `$${Math.round(v).toLocaleString()}`);
const day = (v: string | null) => (v ? dayjs(v).format("YYYY-MM-DD") : "");

function useUsers() {
  const [users, setUsers] = useState<{ value: number; label: string }[]>([]);
  useEffect(() => {
    api<User[]>("/api/users")
      .then((u) => setUsers(u.filter((x) => x.is_active).map((x) => ({ value: x.id, label: x.display_name }))))
      .catch(() => undefined);
  }, []);
  return users;
}

/** 一個受影響文件的生效點設定。 */
function EffectivityEditor({ ecnId, item, data, onSaved }: { ecnId: number; item: EcnEffItem; data: EcnEffectivity; onSaved: (d: EcnEffectivity) => void }) {
  const { message } = App.useApp();
  const [kind, setKind] = useState<EffectivityKind>(item.effectivity);
  const [date, setDate] = useState<string | null>(item.effective_date);
  const [serial, setSerial] = useState(item.effective_serial);
  const [note, setNote] = useState(item.effectivity_note);
  const [saving, setSaving] = useState(false);
  const dirty =
    kind !== item.effectivity || date !== item.effective_date || serial !== item.effective_serial || note !== item.effectivity_note || !item.effectivity_set;

  async function save() {
    setSaving(true);
    try {
      onSaved(
        await api<EcnEffectivity>(`/api/changes/ecn/${ecnId}/items/${item.id}/effectivity`, {
          method: "PUT",
          json: { effectivity: kind, effective_date: date, effective_serial: serial, effectivity_note: note },
        }),
      );
      message.success("已儲存生效點");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  if (!data.can_edit) {
    return (
      <Space wrap>
        <Typography.Text strong>生效：</Typography.Text>
        <span>{item.effectivity_text}</span>
        {item.effectivity_note && <Typography.Text type="secondary">（{item.effectivity_note}）</Typography.Text>}
      </Space>
    );
  }
  return (
    <Space wrap align="start">
      <Typography.Text strong style={{ lineHeight: "32px" }}>
        生效：
      </Typography.Text>
      <Select
        style={{ width: 160 }}
        value={kind}
        onChange={setKind}
        options={data.options.effectivity}
        data-testid={`eff-kind-${item.document.full_number}`}
      />
      {(kind === "date" || kind === "use_up") && (
        <DatePicker
          value={date ? dayjs(date) : null}
          onChange={(d) => setDate(d ? d.format("YYYY-MM-DD") : null)}
          placeholder={kind === "date" ? "生效日期" : "預估用完日（選填）"}
          data-testid={`eff-date-${item.document.full_number}`}
        />
      )}
      {kind === "serial" && (
        <Input
          style={{ width: 170 }}
          value={serial}
          onChange={(e) => setSerial(e.target.value)}
          placeholder="起始機台序號"
          maxLength={64}
          data-testid={`eff-serial-${item.document.full_number}`}
        />
      )}
      <Input style={{ width: 240 }} value={note} onChange={(e) => setNote(e.target.value)} placeholder="說明（選填）" />
      <Button type={dirty ? "primary" : "default"} onClick={save} loading={saving} data-testid={`eff-save-${item.document.full_number}`}>
        {item.effectivity_set ? "儲存" : "設定生效點"}
      </Button>
    </Space>
  );
}

interface DispValues {
  location: DispLocation;
  action: DispAction;
  qty: number;
  unit_cost?: number | null;
  extra_cost?: number | null;
  owner_id?: number | null;
  due_date?: dayjs.Dayjs | null;
  note?: string;
}

function DispositionModal({
  target,
  data,
  users,
  onClose,
  onSaved,
}: {
  target: { item: EcnEffItem; row?: Disposition } | null;
  data: EcnEffectivity;
  users: { value: number; label: string }[];
  onClose: () => void;
  onSaved: (d: EcnEffectivity) => void;
}) {
  const { message } = App.useApp();
  const [form] = Form.useForm<DispValues>();
  const [saving, setSaving] = useState(false);
  const location = Form.useWatch("location", form);
  const action = Form.useWatch("action", form);
  const allowed = data.options.locations.find((l) => l.value === location)?.actions ?? [];

  useEffect(() => {
    if (!target) return;
    const r = target.row;
    form.resetFields();
    form.setFieldsValue(
      r
        ? { ...r, owner_id: r.owner?.id ?? null, due_date: r.due_date ? dayjs(r.due_date) : null }
        : { location: "stock", action: "scrap", qty: undefined, unit_cost: null, extra_cost: null, owner_id: null, due_date: null, note: "" },
    );
  }, [target, form]);

  async function save() {
    let v: DispValues;
    try {
      v = await form.validateFields();
    } catch {
      return;
    }
    if (!target) return;
    const body = { ...v, due_date: v.due_date ? v.due_date.format("YYYY-MM-DD") : null };
    setSaving(true);
    try {
      const res = target.row
        ? await api<EcnEffectivity>(`/api/changes/ecn/dispositions/${target.row.id}`, { method: "PUT", json: body })
        : await api<EcnEffectivity>(`/api/changes/ecn/${data.ecn.id}/items/${target.item.id}/dispositions`, { method: "POST", json: body });
      message.success("已儲存處置");
      onSaved(res);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  const defaultCost = target?.item.default_unit_cost;
  return (
    <Modal
      title={target ? `${target.row ? "修改" : "新增"}舊版處置：${target.item.document.full_number} ${target.item.document.title}` : ""}
      open={!!target}
      onCancel={onClose}
      onOk={save}
      confirmLoading={saving}
      okText="儲存"
      width={620}
      destroyOnHidden
      okButtonProps={{ "data-testid": "disp-save" } as never}
    >
      <Form form={form} layout="vertical" requiredMark={false}>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 12 }}>
          <Form.Item name="location" label="地點" rules={[{ required: true }]}>
            <Select
              data-testid="disp-location"
              options={data.options.locations.map((l) => ({ value: l.value, label: l.label }))}
              onChange={(v: DispLocation) => {
                const acts = data.options.locations.find((l) => l.value === v)?.actions ?? [];
                if (!acts.includes(form.getFieldValue("action"))) form.setFieldValue("action", acts[0]);
              }}
            />
          </Form.Item>
          <Form.Item name="action" label="處置" rules={[{ required: true }]}>
            <Select data-testid="disp-action" options={data.options.actions.filter((a) => allowed.includes(a.value))} />
          </Form.Item>
          <Form.Item name="qty" label="數量" rules={[{ required: true, message: "請填數量" }]}>
            <InputNumber data-testid="disp-qty" min={0} style={{ width: "100%" }} />
          </Form.Item>
          <Form.Item
            name="unit_cost"
            label="單價（報廢用）"
            extra={defaultCost != null ? `空白時帶入料號單價 ${money(defaultCost)}` : "找不到料號單價，請自行填寫"}
          >
            <InputNumber min={0} style={{ width: "100%" }} disabled={action !== "scrap"} placeholder={defaultCost != null ? String(defaultCost) : ""} />
          </Form.Item>
          <Form.Item name="extra_cost" label="每單位額外費用" extra="重工、改裝工時或運費">
            <InputNumber data-testid="disp-extra" min={0} style={{ width: "100%" }} disabled={action === "use_as_is" || action === "scrap"} />
          </Form.Item>
          <Form.Item name="due_date" label="預定完成日">
            <DatePicker style={{ width: "100%" }} />
          </Form.Item>
        </div>
        <Form.Item name="owner_id" label="負責人（生管、採購或現場）">
          <Select data-testid="disp-owner" allowClear showSearch optionFilterProp="label" options={users} placeholder="選填；指派後對方會收到通知" />
        </Form.Item>
        <Form.Item name="note" label="備註">
          <Input.TextArea rows={2} maxLength={2000} />
        </Form.Item>
      </Form>
    </Modal>
  );
}

/** ECN 頁「生效與處置」（P44）。 */
export default function EcnEffectivityPanel({ ecnId }: { ecnId: number }) {
  const { message } = App.useApp();
  const user = useCurrentUser();
  const users = useUsers();
  const [data, setData] = useState<EcnEffectivity | null>(null);
  const [target, setTarget] = useState<{ item: EcnEffItem; row?: Disposition } | null>(null);

  const load = useCallback(() => {
    api<EcnEffectivity>(`/api/changes/ecn/${ecnId}/effectivity`)
      .then(setData)
      .catch((e) => message.error(e.message));
  }, [ecnId, message]);
  useEffect(load, [load]);

  async function call(path: string, init: { method: string; json?: unknown }, ok: string) {
    try {
      setData(await api<EcnEffectivity>(path, init));
      message.success(ok);
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  if (!data) return <Card loading />;
  const t = data.totals;
  const executed = !!data.ecn.executed_at;
  return (
    <Card
      title="生效與舊版處置"
      data-testid="ecn-effectivity"
      extra={
        <Button icon={<DownloadOutlined />} href={`/api/changes/ecn/${ecnId}/disposition.xlsx`}>
          匯出處置單
        </Button>
      }
    >
      <Space size={40} wrap style={{ marginBottom: 16 }} data-testid="disp-totals">
        <Statistic title="報廢數量" value={t.scrap_qty} />
        <Statistic title="報廢成本" value={money(t.scrap_cost)} />
        <Statistic title="重工／改裝成本" value={money(t.rework_cost)} />
        <Statistic title="處置合計" value={money(t.cost)} />
        <Statistic
          title="處置進度"
          value={t.rows ? `${t.rows - t.open} / ${t.rows}` : "—"}
          suffix={t.rows && !t.open ? <CheckCircleOutlined style={{ color: "#52c41a" }} /> : null}
        />
      </Space>
      {t.missing_cost > 0 && (
        <Typography.Paragraph type="warning">
          <WarningOutlined /> 有 {t.missing_cost} 項報廢沒有單價，成本沒算進去。
        </Typography.Paragraph>
      )}
      <Space direction="vertical" size={12} style={{ width: "100%" }}>
        {data.items.map((it) => {
          const columns = [
            { title: "地點", dataIndex: "location_label", width: 110 },
            { title: "處置", dataIndex: "action_label", width: 90 },
            { title: "數量", dataIndex: "qty", width: 70, align: "right" as const },
            {
              title: "單價／每單位費用",
              key: "unit",
              width: 130,
              align: "right" as const,
              render: (_: unknown, d: Disposition) =>
                d.action === "scrap" ? money(d.unit_cost) : d.action === "use_as_is" ? "—" : money(d.extra_cost),
            },
            { title: "成本", dataIndex: "cost", width: 100, align: "right" as const, render: (v: number) => money(v) },
            { title: "負責人", key: "owner", width: 90, render: (_: unknown, d: Disposition) => d.owner?.display_name ?? "—" },
            {
              title: "預定完成",
              key: "due",
              width: 150,
              render: (_: unknown, d: Disposition) => (
                <span>
                  {d.due_date ?? "—"}
                  {d.overdue_days > 0 && (
                    <Typography.Text type="danger" style={{ marginLeft: 6 }}>
                      逾期 {d.overdue_days} 天
                    </Typography.Text>
                  )}
                </span>
              ),
            },
            {
              title: "完成",
              key: "done",
              width: 150,
              render: (_: unknown, d: Disposition) => (
                <Space size={4}>
                  <Checkbox
                    data-testid={`disp-done-${d.id}`}
                    checked={!!d.done_at}
                    disabled={!(data.can_edit || d.owner?.id === user.id) || user.role === "viewer"}
                    onChange={(e) =>
                      call(`/api/changes/ecn/dispositions/${d.id}/done`, { method: "POST", json: { done: e.target.checked } }, e.target.checked ? "已標示完成" : "已取消完成")
                    }
                  />
                  {d.done_at && (
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      {day(d.done_at)} {d.done_by?.display_name}
                    </Typography.Text>
                  )}
                </Space>
              ),
            },
            { title: "備註", dataIndex: "note", ellipsis: true },
            ...(data.can_edit
              ? [
                  {
                    title: "",
                    key: "ops",
                    width: 80,
                    render: (_: unknown, d: Disposition) => (
                      <Space size={2}>
                        <Button size="small" type="text" icon={<EditOutlined />} aria-label="修改" onClick={() => setTarget({ item: it, row: d })} />
                        <Popconfirm title="刪除這項處置？" onConfirm={() => call(`/api/changes/ecn/dispositions/${d.id}`, { method: "DELETE" }, "已刪除")}>
                          <Button size="small" type="text" danger icon={<DeleteOutlined />} aria-label="刪除" />
                        </Popconfirm>
                      </Space>
                    ),
                  },
                ]
              : []),
          ];
          return (
            <Card
              key={it.id}
              size="small"
              type="inner"
              data-testid={`eff-item-${it.document.full_number}`}
              title={
                <Space wrap>
                  <span>
                    {it.document.full_number} {it.document.title}
                  </span>
                  <Typography.Text type="secondary" style={{ fontWeight: "normal" }}>
                    {it.from_revision} → {it.to_revision ?? "（執行後開新版）"}
                  </Typography.Text>
                </Space>
              }
              extra={
                it.effective_at ? (
                  <Tag color="green" data-testid={`effective-${it.document.full_number}`}>
                    已生效 {day(it.effective_at)}
                  </Tag>
                ) : executed && data.can_edit ? (
                  <Popconfirm
                    title="標示新版已生效？會通知 ERP"
                    onConfirm={() => call(`/api/changes/ecn/${ecnId}/items/${it.id}/effective`, { method: "POST" }, "已標示生效")}
                  >
                    <Button size="small" data-testid={`mark-effective-${it.document.full_number}`}>
                      標示已生效
                    </Button>
                  </Popconfirm>
                ) : (
                  <Tag>{executed ? "未生效" : "ECN 未執行"}</Tag>
                )
              }
            >
              <Space direction="vertical" size={10} style={{ width: "100%" }}>
                <EffectivityEditor key={`${it.id}-${it.effectivity}-${it.effective_date}-${it.effective_serial}`} ecnId={ecnId} item={it} data={data} onSaved={setData} />
                <Table<Disposition>
                  size="small"
                  rowKey="id"
                  pagination={false}
                  dataSource={it.dispositions}
                  columns={columns}
                  scroll={{ x: 1000 }}
                  locale={{ emptyText: "沒有舊版需要處置（庫存、在製品、廠商、已出貨都沒有舊版時不用填）" }}
                  summary={() =>
                    it.dispositions.length > 1 ? (
                      <Table.Summary.Row>
                        <Table.Summary.Cell index={0} colSpan={4}>
                          小計
                        </Table.Summary.Cell>
                        <Table.Summary.Cell index={4} align="right">
                          {money(it.totals.cost)}
                        </Table.Summary.Cell>
                        <Table.Summary.Cell index={5} colSpan={columns.length - 5} />
                      </Table.Summary.Row>
                    ) : null
                  }
                />
                {data.can_edit && (
                  <Button size="small" icon={<PlusOutlined />} onClick={() => setTarget({ item: it })} data-testid={`disp-add-${it.document.full_number}`}>
                    新增舊版處置
                  </Button>
                )}
              </Space>
            </Card>
          );
        })}
      </Space>
      <DispositionModal
        target={target}
        data={data}
        users={users}
        onClose={() => setTarget(null)}
        onSaved={(d) => {
          setTarget(null);
          setData(d);
        }}
      />
    </Card>
  );
}
