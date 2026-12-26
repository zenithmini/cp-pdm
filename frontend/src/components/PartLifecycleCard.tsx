"use client";

import { DeleteOutlined, PlusOutlined, WarningOutlined } from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  Checkbox,
  DatePicker,
  Descriptions,
  Form,
  Input,
  Modal,
  Popconfirm,
  Select,
  Space,
  Switch,
  Table,
  Tag,
  Typography,
} from "antd";
import dayjs, { type Dayjs } from "dayjs";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import LifecycleTag from "@/components/LifecycleTag";
import PartSearchSelect from "@/components/PartSearchSelect";
import {
  api,
  COMPATIBILITY,
  EOL_CASE_STATUS,
  LIFECYCLE,
  type Compatibility,
  type EolAlternate,
  type Lifecycle,
  type PartEolDetail,
} from "@/lib/api";
import { gated } from "@/lib/session";

const fmt = (d: Dayjs | null | undefined) => (d ? d.format("YYYY-MM-DD") : null);

export function DaysLeft({ days, testid }: { days: number | null | undefined; testid?: string }) {
  if (days == null) return null;
  const color = days < 0 ? "red" : days <= 30 ? "orange" : "default";
  return (
    <Tag color={color} data-testid={testid}>
      {days < 0 ? `逾期 ${-days} 天` : `剩 ${days} 天`}
    </Tag>
  );
}

/** 外購件頁：生命週期、替代料與停產處理案（P46）。 */
function PartLifecycleCard({ partId, editable, onChanged }: { partId: number; editable: boolean; onChanged?: () => void }) {
  const { message } = App.useApp();
  const [d, setD] = useState<PartEolDetail | null>(null);
  const [editing, setEditing] = useState(false);
  const [adding, setAdding] = useState(false);
  const [lcForm] = Form.useForm();
  const [altForm] = Form.useForm();
  const lc: Lifecycle | undefined = Form.useWatch("lifecycle", lcForm);

  const load = useCallback(async () => setD(await api<PartEolDetail>(`/api/parts/${partId}/eol`)), [partId]);
  useEffect(() => {
    load().catch((e) => message.error(e.message));
  }, [load, message]);

  if (!d) return null;

  async function saveLifecycle() {
    let v;
    try {
      v = await lcForm.validateFields();
    } catch {
      return;
    }
    try {
      const out = await api<PartEolDetail>(`/api/parts/${partId}/lifecycle`, {
        method: "PUT",
        json: {
          lifecycle: v.lifecycle,
          eol_notice_date: fmt(v.eol_notice_date),
          last_buy_date: fmt(v.last_buy_date),
          obsolete_date: fmt(v.obsolete_date),
          source: v.source ?? "",
          note: v.note ?? "",
        },
      });
      setD(out);
      setEditing(false);
      message.success(out.created_case_id ? "已儲存，並開立停產處理案" : "已儲存");
      onChanged?.();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function addAlternate() {
    let v;
    try {
      v = await altForm.validateFields();
    } catch {
      return;
    }
    try {
      setD(await api<PartEolDetail>(`/api/parts/${partId}/alternates`, { method: "POST", json: { ...v, verified: !!v.verified } }));
      setAdding(false);
      altForm.resetFields();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function updateAlt(a: EolAlternate, body: Record<string, unknown>) {
    try {
      setD(await api<PartEolDetail>(`/api/parts/alternates/${a.id}`, { method: "PUT", json: body }));
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function removeAlt(a: EolAlternate) {
    try {
      setD(await api<PartEolDetail>(`/api/parts/alternates/${a.id}`, { method: "DELETE" }));
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function openCase() {
    try {
      const c = await api<{ id: number; number: string }>(`/api/parts/${partId}/eol-case`, { method: "POST" });
      message.success(`已開立 ${c.number}`);
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  const openCase_ = d.cases.find((c) => c.id === d.open_case_id);
  const bad = d.lifecycle === "eol" || d.lifecycle === "obsolete";

  return (
    <Card
      title="生命週期與替代料"
      data-testid="part-lifecycle"
      extra={
        editable && (
          <Button
            data-testid="lc-edit"
            onClick={() => {
              lcForm.setFieldsValue({
                lifecycle: d.lifecycle,
                eol_notice_date: d.eol_notice_date ? dayjs(d.eol_notice_date) : null,
                last_buy_date: d.last_buy_date ? dayjs(d.last_buy_date) : null,
                obsolete_date: d.obsolete_date ? dayjs(d.obsolete_date) : null,
                source: d.lifecycle_source,
                note: d.lifecycle_note,
              });
              setEditing(true);
            }}
          >
            修改生命週期
          </Button>
        )
      }
    >
      <Space direction="vertical" size={12} style={{ width: "100%" }}>
        {openCase_ && (
          <Alert
            type={bad ? "warning" : "info"}
            showIcon
            data-testid="lc-case-alert"
            message={
              <span>
                停產處理案 <Link href={`/eol/${openCase_.id}`}>{openCase_.number}</Link>（{EOL_CASE_STATUS[openCase_.status].label}
                {openCase_.decision_label ? `，${openCase_.decision_label}` : ""}）
                {openCase_.due_date && (
                  <>
                    {" "}預定 {openCase_.due_date} <DaysLeft days={openCase_.days_left} />
                  </>
                )}
              </span>
            }
          />
        )}
        {!openCase_ && d.lifecycle !== "active" && editable && (
          <Alert
            type="info"
            showIcon
            message="這個料號沒有未結案的停產處理案"
            action={
              <Button size="small" onClick={openCase} data-testid="lc-open-case">
                開處理案
              </Button>
            }
          />
        )}
        <Descriptions column={{ xs: 1, md: 2, xl: 3 }} size="small">
          <Descriptions.Item label="生命週期">
            <LifecycleTag lifecycle={d.lifecycle} showActive testid="lc-tag" />
          </Descriptions.Item>
          {d.lifecycle !== "active" && (
            <>
              <Descriptions.Item label="停產通知日">{d.eol_notice_date ?? "—"}</Descriptions.Item>
              <Descriptions.Item label="最後採購日">
                {d.last_buy_date ?? "—"} {d.last_buy_date && <DaysLeft days={d.days_left} testid="lc-days" />}
              </Descriptions.Item>
              <Descriptions.Item label="停產日">{d.obsolete_date ?? "—"}</Descriptions.Item>
              <Descriptions.Item label="通知來源">{d.lifecycle_source || "—"}</Descriptions.Item>
              <Descriptions.Item label="說明">{d.lifecycle_note || "—"}</Descriptions.Item>
            </>
          )}
          <Descriptions.Item label="影響">
            {d.impact.counts.assemblies} 個組立、{d.impact.counts.tops} 個機種、已出貨機台 {d.impact.counts.machines} 台（共{" "}
            {d.impact.counts.machine_quantity} 個）
          </Descriptions.Item>
          {(d.impact.spare_models?.length ?? 0) > 0 && (
            <Descriptions.Item label="列為備品">
              <span data-testid="lc-spares">
              {d.impact.spare_models!.map((m, i) => (
                <span key={m.id}>
                  {i > 0 && "、"}
                  <Link href={`/documents/${m.id}?tab=spares`}>{m.number}</Link> {m.title}（{m.category_label}，{m.rule_text}）
                </span>
              ))}
              ；已出貨機台備品建議 {d.impact.counts.spare_quantity ?? 0} 個
              </span>
            </Descriptions.Item>
          )}
        </Descriptions>

        <div>
          <Space style={{ marginBottom: 8 }}>
            <Typography.Text strong>替代料</Typography.Text>
            {d.suggest && <Typography.Text type="secondary">建議改用 {d.suggest}</Typography.Text>}
            {editable && (
              <Button size="small" icon={<PlusOutlined />} onClick={() => setAdding(true)} data-testid="alt-add">
                新增替代料
              </Button>
            )}
          </Space>
          <Table<EolAlternate>
            size="small"
            rowKey="id"
            pagination={false}
            dataSource={d.alternates}
            locale={{ emptyText: "沒有登記替代料" }}
            columns={[
              {
                title: "料號",
                render: (_, a) => (
                  <span>
                    <Link href={`/parts/${a.part.id}`}>{a.part.part_number}</Link> {a.part.name}{" "}
                    <LifecycleTag lifecycle={a.part.lifecycle} />
                    {a.warning && (
                      <Typography.Text type="danger" style={{ fontSize: 12 }}>
                        <WarningOutlined /> {a.warning}
                      </Typography.Text>
                    )}
                  </span>
                ),
              },
              {
                title: "相容性",
                width: 130,
                render: (_, a) =>
                  editable ? (
                    <Select<Compatibility>
                      size="small"
                      value={a.compatibility}
                      style={{ width: 110 }}
                      onChange={(v) => updateAlt(a, { compatibility: v })}
                      options={(Object.keys(COMPATIBILITY) as Compatibility[]).map((k) => ({ value: k, label: COMPATIBILITY[k] }))}
                    />
                  ) : (
                    a.compatibility_label
                  ),
              },
              {
                title: "已驗證",
                width: 150,
                render: (_, a) => (
                  <Space size={4}>
                    {editable ? (
                      <Switch size="small" checked={a.verified} onChange={(v) => updateAlt(a, { verified: v })} />
                    ) : a.verified ? (
                      <Tag color="green">已驗證</Tag>
                    ) : (
                      "—"
                    )}
                    {a.verified_by && (
                      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                        {a.verified_by.display_name}
                      </Typography.Text>
                    )}
                  </Space>
                ),
              },
              { title: "說明", dataIndex: "note" },
              ...(editable
                ? [
                    {
                      title: "",
                      width: 50,
                      render: (_: unknown, a: EolAlternate) => (
                        <Popconfirm title={`移除替代料 ${a.part.part_number}？`} onConfirm={() => removeAlt(a)}>
                          <Button size="small" type="text" danger icon={<DeleteOutlined />} />
                        </Popconfirm>
                      ),
                    },
                  ]
                : []),
            ]}
          />
          {d.alternate_of.length > 0 && (
            <Typography.Paragraph type="secondary" style={{ marginTop: 8, marginBottom: 0 }} data-testid="alt-of">
              這個料號是以下料號的替代料：
              {d.alternate_of.map((a, i) => (
                <span key={a.id}>
                  {i > 0 && "、"}
                  <Link href={`/parts/${a.part.id}`}>{a.part.part_number}</Link>（{a.compatibility_label}）
                  <LifecycleTag lifecycle={a.part.lifecycle} />
                </span>
              ))}
            </Typography.Paragraph>
          )}
        </div>

        {d.cases.length > 0 && (
          <Typography.Text type="secondary">
            處理案紀錄：
            {d.cases.map((c, i) => (
              <span key={c.id}>
                {i > 0 && "、"}
                <Link href={`/eol/${c.id}`}>{c.number}</Link>（{c.status_label}
                {c.decision_label ? `，${c.decision_label}` : ""}）
              </span>
            ))}
          </Typography.Text>
        )}
      </Space>

      <Modal
        title="修改生命週期"
        open={editing}
        onCancel={() => setEditing(false)}
        onOk={saveLifecycle}
        okText="儲存"
        okButtonProps={{ "data-testid": "lc-save" } as never}
        destroyOnClose
      >
        <Form form={lcForm} layout="vertical" preserve={false}>
          <Form.Item name="lifecycle" label="生命週期" rules={[{ required: true }]}>
            <Select
              data-testid="lc-select"
              options={(Object.keys(LIFECYCLE) as Lifecycle[]).map((k) => ({ value: k, label: LIFECYCLE[k].label }))}
            />
          </Form.Item>
          {lc && lc !== "active" && (
            <>
              <Space wrap>
                <Form.Item name="eol_notice_date" label="停產通知日">
                  <DatePicker data-testid="lc-notice" />
                </Form.Item>
                <Form.Item
                  name="last_buy_date"
                  label="最後採購日"
                  rules={lc === "eol" ? [({ getFieldValue }) => ({
                    validator: (_, v) => (v || getFieldValue("obsolete_date") ? Promise.resolve() : Promise.reject(new Error("即將停產要填最後採購日或停產日"))),
                  })] : []}
                >
                  <DatePicker data-testid="lc-lastbuy" />
                </Form.Item>
                <Form.Item name="obsolete_date" label="停產日">
                  <DatePicker data-testid="lc-obsolete" />
                </Form.Item>
              </Space>
              <Form.Item name="source" label="通知來源">
                <Input placeholder="例：原廠停產通知、代理商" maxLength={100} data-testid="lc-source" />
              </Form.Item>
              <Form.Item name="note" label="說明">
                <Input.TextArea rows={2} maxLength={2000} />
              </Form.Item>
              {(lc === "eol" || lc === "obsolete") && (
                <Typography.Text type="secondary">
                  有 BOM 用到這個料號時會自動開停產處理案，並通知用到的組立建立人。
                </Typography.Text>
              )}
            </>
          )}
        </Form>
      </Modal>

      <Modal
        title="新增替代料"
        open={adding}
        onCancel={() => setAdding(false)}
        onOk={addAlternate}
        okText="新增"
        okButtonProps={{ "data-testid": "alt-save" } as never}
      >
        <Form form={altForm} layout="vertical" initialValues={{ compatibility: "verify" }}>
          <Form.Item name="alt_part_id" label="替代料" rules={[{ required: true, message: "請選替代料" }]}>
            <PartSearchSelect exclude={[partId]} testid="alt-part" />
          </Form.Item>
          <Form.Item name="compatibility" label="相容性">
            <Select
              data-testid="alt-compat"
              options={(Object.keys(COMPATIBILITY) as Compatibility[]).map((k) => ({ value: k, label: COMPATIBILITY[k] }))}
            />
          </Form.Item>
          <Form.Item name="verified" valuePropName="checked">
            <Checkbox data-testid="alt-verified">已驗證（試裝或測試過）</Checkbox>
          </Form.Item>
          <Form.Item name="note" label="說明">
            <Input placeholder="例：尺寸相同，密封方式不同" maxLength={1000} />
          </Form.Item>
        </Form>
      </Modal>
    </Card>
  );
}

export default gated("change", PartLifecycleCard);
