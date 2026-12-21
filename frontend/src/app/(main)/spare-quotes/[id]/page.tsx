"use client";

import { ArrowLeftOutlined, DeleteOutlined, DownloadOutlined, PlusOutlined, SaveOutlined } from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  DatePicker,
  Descriptions,
  Input,
  InputNumber,
  List,
  Modal,
  Popconfirm,
  Space,
  Table,
  Tag,
  Typography,
} from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import LangExportButton from "@/components/LangExport";
import { money } from "@/components/MachineSpares";
import { api, SPARE_CATEGORY, SPARE_QUOTE_STATUS, type SpareQuote, type SpareQuoteLine } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

type Row = Partial<SpareQuoteLine> & { key: string; quantity: number; unit_price: number | null; number: string };

const dt = (v: string | null) => (v ? dayjs(v).format("YYYY-MM-DD HH:mm") : "—");

export default function SpareQuotePage() {
  const { id } = useParams<{ id: string }>();
  const { message } = App.useApp();
  const user = useCurrentUser();
  const [q, setQ] = useState<SpareQuote | null>(null);
  const [rows, setRows] = useState<Row[]>([]);
  const [head, setHead] = useState<{ customer: string; currency: string; valid_until: string | null; note: string }>({
    customer: "",
    currency: "TWD",
    valid_until: null,
    note: "",
  });
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [back, setBack] = useState(false);
  const [reason, setReason] = useState("");

  const apply = useCallback((x: SpareQuote) => {
    setQ(x);
    setRows((x.lines ?? []).map((l) => ({ ...l, key: String(l.id) })));
    setHead({ customer: x.customer, currency: x.currency, valid_until: x.valid_until, note: x.note });
    setDirty(false);
  }, []);

  const load = useCallback(async () => {
    try {
      apply(await api<SpareQuote>(`/api/spare-quotes/${id}`));
    } catch (e) {
      message.error((e as Error).message);
    }
  }, [id, apply, message]);

  useEffect(() => {
    load();
  }, [load]);

  if (!q) return <Card loading />;
  const editable = canEdit(user) && q.status === "draft";

  function patch(key: string, p: Partial<Row>) {
    setRows((rs) => rs.map((r) => (r.key === key ? { ...r, ...p } : r)));
    setDirty(true);
  }

  async function save() {
    setBusy(true);
    try {
      apply(
        await api<SpareQuote>(`/api/spare-quotes/${id}`, {
          method: "PUT",
          json: {
            ...head,
            lines: rows.map((r) => ({
              id: r.id,
              number: r.number,
              name: r.name,
              unit: r.unit,
              quantity: r.quantity,
              unit_price: r.unit_price,
              lead_time_days: r.lead_time_days ?? null,
            })),
          },
        }),
      );
      message.success("已儲存");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function status(s: string, r = "") {
    if (dirty) {
      message.warning("請先儲存修改");
      return;
    }
    setBusy(true);
    try {
      apply(await api<SpareQuote>(`/api/spare-quotes/${id}/status`, { method: "POST", json: { status: s, reason: r } }));
      message.success(`已改成${SPARE_QUOTE_STATUS[s as keyof typeof SPARE_QUOTE_STATUS].label}`);
      setBack(false);
      setReason("");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const total = rows.reduce((s, r) => s + (r.unit_price != null ? r.quantity * r.unit_price : 0), 0);
  return (
    <Space direction="vertical" size="middle" style={{ width: "100%" }}>
      <Link href="/spare-quotes">
        <ArrowLeftOutlined /> 回備品報價
      </Link>
      <Card
        title={
          <Space>
            <span data-testid="sq-title">備品報價單 {q.number}</span>
            <Tag color={SPARE_QUOTE_STATUS[q.status].color} data-testid="sq-status">
              {q.status_label}
            </Tag>
          </Space>
        }
        extra={
          <Space wrap>
            <LangExportButton url={`/api/spare-quotes/${q.id}/export.xlsx`} follow="跟隨機台的出貨文件語言" testid="quote-export" />
            {canEdit(user) && q.status === "draft" && (
              <Popconfirm title="送出報價？送出後不能修改明細" onConfirm={() => status("sent")}>
                <Button type="primary" loading={busy} data-testid="sq-send">
                  送出報價
                </Button>
              </Popconfirm>
            )}
            {canEdit(user) && q.status === "sent" && (
              <>
                <Popconfirm title="客戶已下單？會送到 ERP" onConfirm={() => status("ordered")}>
                  <Button type="primary" loading={busy} data-testid="sq-order">
                    客戶已下單
                  </Button>
                </Popconfirm>
                <Button onClick={() => setBack(true)} data-testid="sq-back">
                  退回草稿
                </Button>
              </>
            )}
            {canEdit(user) && (q.status === "draft" || q.status === "sent") && (
              <Popconfirm title="取消這張報價單？" onConfirm={() => status("cancelled")}>
                <Button danger>取消報價</Button>
              </Popconfirm>
            )}
          </Space>
        }
      >
        <Descriptions size="small" column={3}>
          <Descriptions.Item label="客戶">
            {editable ? (
              <Input
                size="small"
                value={head.customer}
                maxLength={100}
                onChange={(e) => {
                  setHead({ ...head, customer: e.target.value });
                  setDirty(true);
                }}
              />
            ) : (
              q.customer || "—"
            )}
          </Descriptions.Item>
          <Descriptions.Item label="幣別">
            {editable ? (
              <Input
                size="small"
                style={{ width: 80 }}
                value={head.currency}
                maxLength={8}
                onChange={(e) => {
                  setHead({ ...head, currency: e.target.value });
                  setDirty(true);
                }}
              />
            ) : (
              q.currency
            )}
          </Descriptions.Item>
          <Descriptions.Item label="有效期限">
            {editable ? (
              <DatePicker
                size="small"
                value={head.valid_until ? dayjs(head.valid_until) : null}
                onChange={(d) => {
                  setHead({ ...head, valid_until: d ? d.format("YYYY-MM-DD") : null });
                  setDirty(true);
                }}
              />
            ) : (
              q.valid_until ?? "—"
            )}
          </Descriptions.Item>
          <Descriptions.Item label="機台">
            <Space size={4} wrap>
              {q.machines.map((m) => (
                <Link key={m.id} href={`/machines/${m.id}`}>
                  {m.serial}
                </Link>
              ))}
            </Space>
          </Descriptions.Item>
          <Descriptions.Item label="報價">{dt(q.sent_at)}</Descriptions.Item>
          <Descriptions.Item label="下單">{dt(q.ordered_at)}</Descriptions.Item>
          <Descriptions.Item label="建立">
            {q.created_by?.display_name ?? "—"} {dt(q.created_at)}
          </Descriptions.Item>
          <Descriptions.Item label="說明" span={2}>
            {editable ? (
              <Input.TextArea
                autoSize
                value={head.note}
                maxLength={4000}
                onChange={(e) => {
                  setHead({ ...head, note: e.target.value });
                  setDirty(true);
                }}
              />
            ) : (
              <span style={{ whiteSpace: "pre-wrap" }}>{q.note || "—"}</span>
            )}
          </Descriptions.Item>
        </Descriptions>
        {q.status === "ordered" && <Alert type="success" showIcon message="客戶已下單，已排入 ERP 送出（spare.ordered）" />}
      </Card>

      {(q.warnings?.length ?? 0) > 0 && (
        <Card title={`提醒（${q.warnings!.length}）`} size="small" data-testid="sq-warnings">
          <List
            size="small"
            dataSource={q.warnings}
            renderItem={(w) => (
              <List.Item>
                <Typography.Text type="warning">
                  {w.number} {w.name}：{w.message}
                </Typography.Text>
              </List.Item>
            )}
          />
        </Card>
      )}

      <Card
        title={`明細（${rows.length} 項）`}
        data-testid="sq-lines"
        extra={
          editable && (
            <Space>
              <Button
                icon={<PlusOutlined />}
                onClick={() => {
                  setRows((rs) => [...rs, { key: `new-${Date.now()}`, number: "", name: "", unit: "PCS", quantity: 1, unit_price: null, kind: "manual" }]);
                  setDirty(true);
                }}
              >
                加一列
              </Button>
              <Button type="primary" icon={<SaveOutlined />} disabled={!dirty} loading={busy} onClick={save} data-testid="sq-save">
                儲存
              </Button>
            </Space>
          )
        }
      >
        <Table<Row>
          rowKey="key"
          size="small"
          pagination={false}
          dataSource={rows}
          summary={() => (
            <Table.Summary.Row>
              <Table.Summary.Cell index={0} colSpan={6} align="right">
                合計（{q.currency}）
              </Table.Summary.Cell>
              <Table.Summary.Cell index={1} align="right">
                <strong data-testid="sq-total">{money(Math.round(total * 100) / 100)}</strong>
              </Table.Summary.Cell>
              <Table.Summary.Cell index={2} colSpan={3} />
            </Table.Summary.Row>
          )}
          columns={[
            { title: "項次", width: 55, render: (_, __, i) => i + 1 },
            {
              title: "圖號／料號",
              width: 170,
              render: (_, r) =>
                r.kind === "manual" && editable && !r.id ? (
                  <Input size="small" value={r.number} onChange={(e) => patch(r.key, { number: e.target.value })} placeholder="料號" />
                ) : r.link ? (
                  <Link href={r.link}>{r.number}</Link>
                ) : (
                  r.number
                ),
            },
            {
              title: "名稱",
              width: 220,
              render: (_, r) =>
                r.kind === "manual" && editable && !r.id ? (
                  <Input size="small" value={r.name} onChange={(e) => patch(r.key, { name: e.target.value })} />
                ) : (
                  r.name
                ),
            },
            {
              title: "類別",
              width: 90,
              render: (_, r) => (r.category ? <Tag color={SPARE_CATEGORY[r.category]?.color}>{r.category_label}</Tag> : "—"),
            },
            {
              title: "數量",
              width: 120,
              align: "right",
              render: (_, r) =>
                editable ? (
                  <InputNumber
                    size="small"
                    min={0.01}
                    style={{ width: 80 }}
                    value={r.quantity}
                    onChange={(v) => patch(r.key, { quantity: v ?? 0 })}
                    data-testid={`sq-qty-${r.number}`}
                  />
                ) : (
                  `${r.quantity} ${r.unit ?? ""}`
                ),
            },
            {
              title: "單價",
              width: 120,
              align: "right",
              render: (_, r) =>
                editable ? (
                  <InputNumber
                    size="small"
                    min={0}
                    style={{ width: 100 }}
                    value={r.unit_price}
                    onChange={(v) => patch(r.key, { unit_price: v ?? null })}
                    data-testid={`sq-price-${r.number}`}
                  />
                ) : (
                  money(r.unit_price)
                ),
            },
            {
              title: "金額",
              width: 110,
              align: "right",
              render: (_, r) => money(r.unit_price != null ? Math.round(r.quantity * r.unit_price * 100) / 100 : null),
            },
            { title: "交期", width: 70, render: (_, r) => (r.lead_time_days != null ? `${r.lead_time_days} 天` : "—") },
            { title: "機台", dataIndex: "machines" },
            ...(editable
              ? [
                  {
                    title: "",
                    width: 40,
                    render: (_: unknown, r: Row) => (
                      <Button
                        type="text"
                        size="small"
                        danger
                        icon={<DeleteOutlined />}
                        onClick={() => {
                          setRows((rs) => rs.filter((x) => x.key !== r.key));
                          setDirty(true);
                        }}
                      />
                    ),
                  },
                ]
              : []),
          ]}
        />
      </Card>

      <Modal
        title={`退回 ${q.number} 為草稿`}
        open={back}
        onCancel={() => setBack(false)}
        onOk={() => status("draft", reason.trim())}
        okButtonProps={{ disabled: !reason.trim(), loading: busy, "data-testid": "sq-back-ok" } as never}
      >
        <Typography.Paragraph type="secondary">請寫原因（例如客戶要求改數量），會記在報價單說明與稽核紀錄。</Typography.Paragraph>
        <Input.TextArea rows={3} value={reason} onChange={(e) => setReason(e.target.value)} data-testid="sq-back-reason" />
      </Modal>
    </Space>
  );
}
