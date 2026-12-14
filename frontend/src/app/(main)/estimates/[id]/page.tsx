"use client";

import { CopyOutlined, DeleteOutlined, DownloadOutlined, EditOutlined, MinusCircleOutlined, PlusOutlined, ReloadOutlined } from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  Col,
  Descriptions,
  Form,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Row,
  Select,
  Space,
  Spin,
  Statistic,
  Table,
  Tabs,
  Typography,
} from "antd";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { CostBar, CostTree, EstimateStatusTag, MissingTable } from "@/components/CostParts";
import { ADJ_CATS, api, authUrl, fmtMoney, type CostEstimate, type CostOp } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

function ParamsModal({ e, open, onClose, onSaved }: { e: CostEstimate; open: boolean; onClose: () => void; onSaved: (e: CostEstimate) => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [saving, setSaving] = useState(false);
  async function ok() {
    const v = await form.validateFields();
    setSaving(true);
    try {
      onSaved(
        await api<CostEstimate>(`/api/cost-estimates/${e.id}`, {
          method: "PATCH",
          json: { ...v, adjustments: (v.adjustments ?? []).map((a: { label: string; category?: string; amount: number }) => ({ ...a, category: a.category ?? "other" })) },
        }),
      );
      message.success("已更新估算單");
    } catch (err) {
      message.error((err as Error).message);
    } finally {
      setSaving(false);
    }
  }
  return (
    <Modal
      title="修改參數與調整"
      open={open}
      onOk={ok}
      onCancel={onClose}
      confirmLoading={saving}
      destroyOnHidden
      width={680}
      okButtonProps={{ "data-testid": "params-save" } as never}
    >
      <Form
        form={form}
        layout="vertical"
        preserve={false}
        key={e.id}
        initialValues={{
          title: e.title,
          customer: e.customer,
          note: e.note,
          batch_qty: e.batch_qty,
          overhead_pct: e.overhead_pct,
          contingency_pct: e.contingency_pct,
          margin_pct: e.margin_pct,
          adjustments: e.adjustments.map(({ label, category, amount }) => ({ label, category, amount })),
        }}
      >
        <Row gutter={12}>
          <Col span={14}>
            <Form.Item name="title" label="標題">
              <Input maxLength={200} />
            </Form.Item>
          </Col>
          <Col span={10}>
            <Form.Item name="customer" label="客戶">
              <Input maxLength={100} />
            </Form.Item>
          </Col>
          <Col span={6}>
            <Form.Item name="batch_qty" label="批量（台）" rules={[{ required: true }]}>
              <InputNumber min={1} style={{ width: "100%" }} />
            </Form.Item>
          </Col>
          <Col span={6}>
            <Form.Item name="overhead_pct" label="管銷 %">
              <InputNumber min={0} style={{ width: "100%" }} />
            </Form.Item>
          </Col>
          <Col span={6}>
            <Form.Item name="contingency_pct" label="預備 %">
              <InputNumber min={0} style={{ width: "100%" }} />
            </Form.Item>
          </Col>
          <Col span={6}>
            <Form.Item name="margin_pct" label="利潤率 %">
              <InputNumber min={-100} max={99} style={{ width: "100%" }} data-testid="params-margin" />
            </Form.Item>
          </Col>
        </Row>
        <Typography.Text strong>手動調整（每台，可為負數）</Typography.Text>
        <Form.List name="adjustments">
          {(fields, { add, remove }) => (
            <div style={{ marginTop: 8 }}>
              {fields.map((f, i) => (
                <Space key={f.key} align="baseline" style={{ display: "flex" }}>
                  <Form.Item name={[f.name, "label"]} rules={[{ required: true, message: "請填寫項目" }]}>
                    <Input placeholder="包裝運費、安裝試車…" style={{ width: 240 }} data-testid={`adj-label-${i}`} />
                  </Form.Item>
                  <Form.Item name={[f.name, "category"]} initialValue="other">
                    <Select style={{ width: 100 }} options={Object.entries(ADJ_CATS).map(([value, label]) => ({ value, label }))} />
                  </Form.Item>
                  <Form.Item name={[f.name, "amount"]} rules={[{ required: true, message: "請填寫金額" }]}>
                    <InputNumber placeholder="金額" style={{ width: 140 }} data-testid={`adj-amount-${i}`} />
                  </Form.Item>
                  <MinusCircleOutlined onClick={() => remove(f.name)} />
                </Space>
              ))}
              <Button type="dashed" icon={<PlusOutlined />} onClick={() => add()} data-testid="adj-add">
                新增調整列
              </Button>
            </div>
          )}
        </Form.List>
        <Form.Item name="note" label="備註" style={{ marginTop: 12 }}>
          <Input.TextArea rows={2} />
        </Form.Item>
      </Form>
    </Modal>
  );
}

function TopOps({ ops }: { ops: CostOp[] }) {
  return (
    <Table<CostOp>
      size="small"
      rowKey="seq"
      pagination={false}
      dataSource={ops}
      locale={{ emptyText: "整機料號沒有途程（可在料號頁設定總組立、配線、試車等工序）" }}
      columns={[
        { title: "序", dataIndex: "seq", width: 50 },
        { title: "工作中心", dataIndex: "work_center", width: 140, render: (v: string) => v || "委外" },
        { title: "說明", dataIndex: "description" },
        { title: "換線(分)", dataIndex: "setup_min", width: 90, align: "right" },
        { title: "每台(分)", dataIndex: "cycle_min", width: 90, align: "right" },
        { title: "每台費用", dataIndex: "unit_cost", width: 110, align: "right", render: (v: number | null) => (v == null ? "缺費率" : fmtMoney(v, 1)) },
      ]}
    />
  );
}

export default function EstimatePage() {
  const { message } = App.useApp();
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const user = useCurrentUser();
  const [e, setE] = useState<CostEstimate | null>(null);
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState("");

  const load = useCallback(() => api<CostEstimate>(`/api/cost-estimates/${id}`).then(setE), [id]);
  useEffect(() => {
    load().catch((err) => message.error(err.message));
  }, [load, message]);

  async function act(action: string, ok: string) {
    setBusy(action);
    try {
      const r = await api<CostEstimate>(`/api/cost-estimates/${id}/${action}`, { method: "POST" });
      message.success(ok);
      if (action === "copy") router.push(`/estimates/${r.id}`);
      else setE(r);
    } catch (err) {
      message.error((err as Error).message);
    } finally {
      setBusy("");
    }
  }
  async function remove() {
    try {
      await api(`/api/cost-estimates/${id}`, { method: "DELETE" });
      message.success("已刪除");
      router.push("/estimates");
    } catch (err) {
      message.error((err as Error).message);
    }
  }

  if (!e) return <Spin />;
  const s = e.summary;
  const editor = canEdit(user);
  const draft = e.status === "draft";
  const errors = (e.missing ?? []).filter((m) => m.level === "error").length;
  const warns = (e.missing ?? []).length - errors;

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card
        title={
          <Space>
            <span data-testid="estimate-number">{e.number}</span>
            <EstimateStatusTag status={e.status} />
            <Typography.Text type="secondary" style={{ fontWeight: 400 }}>
              {e.title}
            </Typography.Text>
          </Space>
        }
        extra={
          <Space wrap>
            {editor && draft && (
              <>
                <Button icon={<EditOutlined />} onClick={() => setEditing(true)} data-testid="estimate-edit">
                  參數與調整
                </Button>
                <Button icon={<ReloadOutlined />} loading={busy === "recalc"} onClick={() => act("recalc", "已依目前資料重新計算")} data-testid="estimate-recalc">
                  重新計算
                </Button>
              </>
            )}
            {user.role === "admin" && draft && (
              <Popconfirm title="核定後不能再修改或重新計算。確定核定？" onConfirm={() => act("approve", "已核定")}>
                <Button type="primary" data-testid="estimate-approve">
                  核定
                </Button>
              </Popconfirm>
            )}
            {editor && (
              <Button icon={<CopyOutlined />} loading={busy === "copy"} onClick={() => act("copy", "已複製成新版")} data-testid="estimate-copy">
                複製成新版
              </Button>
            )}
            <Button icon={<DownloadOutlined />} href={authUrl(`/api/cost-estimates/${e.id}.xlsx`)} data-testid="estimate-export">
              匯出
            </Button>
            {editor && draft && (
              <Popconfirm title="刪除這張草稿？" onConfirm={remove}>
                <Button danger icon={<DeleteOutlined />} />
              </Popconfirm>
            )}
            {(e.status === "approved" ? user.role === "admin" : editor && draft) && (
              <Popconfirm title="作廢這張估算單？" onConfirm={() => act("void", "已作廢")}>
                <Button danger>作廢</Button>
              </Popconfirm>
            )}
          </Space>
        }
      >
        <Descriptions size="small" column={3}>
          <Descriptions.Item label="整機">
            {e.top_document ? <Link href={`/documents/${e.top_document.id}`}>{e.number_label || e.top_document.full_number}</Link> : "—"}
            {e.version_label && <Typography.Text type="secondary">（{e.version_label} 版）</Typography.Text>}
          </Descriptions.Item>
          <Descriptions.Item label="客戶">{e.customer || "—"}</Descriptions.Item>
          <Descriptions.Item label="專案">{e.project?.name ?? "—"}</Descriptions.Item>
          <Descriptions.Item label="選配">{e.option_snapshot.length ? e.option_snapshot.map((o) => `${o.group_name}：${o.name}`).join("、") : "—"}</Descriptions.Item>
          <Descriptions.Item label="參數">
            批量 {e.batch_qty} 台・管銷 {e.overhead_pct}%・預備 {e.contingency_pct}%・利潤率 {e.margin_pct}%
          </Descriptions.Item>
          <Descriptions.Item label="凍結時間">{e.frozen_at ? new Date(e.frozen_at).toLocaleString("zh-TW") : "—"}</Descriptions.Item>
          {e.copied_from && (
            <Descriptions.Item label="複製自">
              <Link href={`/estimates/${e.copied_from.id}`}>{e.copied_from.number}</Link>
            </Descriptions.Item>
          )}
          {!!e.copies?.length && (
            <Descriptions.Item label="新版">
              <Space size={4}>
                {e.copies.map((c) => (
                  <Link key={c.id} href={`/estimates/${c.id}`}>
                    {c.number}
                  </Link>
                ))}
                <Link href={`/estimates/compare?a=${e.id}&b=${e.copies[e.copies.length - 1].id}`}>比較</Link>
              </Space>
            </Descriptions.Item>
          )}
          {e.approved_by && (
            <Descriptions.Item label="核定">
              {e.approved_by.display_name}（{e.approved_at ? new Date(e.approved_at).toLocaleDateString("zh-TW") : ""}）
            </Descriptions.Item>
          )}
          {e.note && <Descriptions.Item label="備註">{e.note}</Descriptions.Item>}
        </Descriptions>
      </Card>

      {!!e.stale && (
        <Alert
          type="info"
          showIcon
          data-testid="estimate-stale"
          message={`凍結後 BOM、料號、途程、費率或匯率有變動（${e.stale} 列與目前不同）`}
          description="估算單仍顯示凍結時的數字；按「重新計算」會依目前資料更新。"
          action={
            editor && (
              <Button size="small" onClick={() => act("recalc", "已依目前資料重新計算")}>
                重新計算
              </Button>
            )
          }
        />
      )}
      {errors > 0 && (
        <Alert type="warning" showIcon message={`有 ${errors} 項缺成本資料，未計入（見「缺資料」）`} data-testid="estimate-incomplete" />
      )}

      <Row gutter={16}>
        <Col span={6}>
          <Card size="small">
            <Statistic title="每台總成本" value={s.total_cost} precision={0} suffix="元" />
            <Typography.Text type="secondary">直接成本 {fmtMoney(s.direct)} 元</Typography.Text>
          </Card>
        </Col>
        <Col span={6}>
          <Card size="small">
            <div data-testid="estimate-price">
              <Statistic title="建議售價（每台）" value={s.price} precision={0} suffix="元" valueStyle={{ fontWeight: 600 }} />
            </div>
            <Typography.Text type="secondary">利潤率 {e.margin_pct}%</Typography.Text>
          </Card>
        </Col>
        <Col span={6}>
          <Card size="small">
            <Statistic title="每台利潤" value={s.profit} precision={0} suffix="元" />
          </Card>
        </Col>
        <Col span={6}>
          <Card size="small">
            <Statistic title={`批量 ${e.batch_qty} 台售價`} value={s.batch_price} precision={0} suffix="元" />
            <Typography.Text type="secondary">成本 {fmtMoney(s.batch_cost)} 元</Typography.Text>
          </Card>
        </Col>
      </Row>

      <Card size="small" title="每台成本結構">
        <CostBar summary={s} />
      </Card>

      <Card size="small">
        <Tabs
          items={[
            { key: "rows", label: "成本明細", children: <CostTree rows={e.rows ?? []} /> },
            {
              key: "top",
              label: `整機組裝途程${e.top_ops?.length ? `（${e.top_ops.length}）` : ""}`,
              children: <TopOps ops={e.top_ops ?? []} />,
            },
            {
              key: "missing",
              label: (
                <span data-testid="tab-missing">
                  缺資料{errors ? `（${errors}）` : ""}
                  {warns ? <Typography.Text type="secondary">・提醒 {warns}</Typography.Text> : null}
                </span>
              ),
              children: <MissingTable rows={e.missing ?? []} />,
            },
            {
              key: "adj",
              label: `手動調整（${e.adjustments.length}）`,
              children: (
                <Table
                  size="small"
                  rowKey="id"
                  pagination={false}
                  dataSource={e.adjustments}
                  locale={{ emptyText: "沒有調整列" }}
                  columns={[
                    { title: "項目", dataIndex: "label" },
                    { title: "類別", dataIndex: "category", width: 90, render: (c: string) => ADJ_CATS[c] ?? c },
                    { title: "每台金額", dataIndex: "amount", width: 120, align: "right", render: (v: number) => fmtMoney(v) },
                  ]}
                />
              ),
            },
          ]}
        />
      </Card>
      <ParamsModal
        e={e}
        open={editing}
        onClose={() => setEditing(false)}
        onSaved={(r) => {
          setE(r);
          setEditing(false);
        }}
      />
    </Space>
  );
}
