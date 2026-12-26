"use client";

import { DownloadOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, DatePicker, Descriptions, Empty, Form, Input, Modal, Select, Space, Table, Tabs, Tag, Timeline, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { typeOptions } from "@/components/ServiceOrderView";
import {
  api,
  authUrl,
  SERVICE_STATUS,
  WARRANTY_COLOR,
  type ServiceEvent,
  type ServiceMachineView,
  type ServiceOrder,
  type ServiceOrderBrief,
  type User,
} from "@/lib/api";
import { gated } from "@/lib/session";

const EVENT_COLOR: Record<string, string> = {
  shipped: "blue",
  accepted: "blue",
  warranty: "orange",
  service_open: "gray",
  service_done: "green",
  retrofit: "purple",
  field_report: "red",
  record: "cyan",
};

/** 機台頁：保固、服務工單、服務履歷（P77）。 */
function MachineService({ serial }: { serial: string }) {
  const { message } = App.useApp();
  const router = useRouter();
  const [d, setD] = useState<ServiceMachineView | null>(null);
  const [events, setEvents] = useState<ServiceEvent[] | null>(null);
  const [wEdit, setWEdit] = useState(false);
  const [create, setCreate] = useState<{ report?: number } | null>(null);
  const [users, setUsers] = useState<User[]>([]);
  const [busy, setBusy] = useState(false);
  const [wForm] = Form.useForm();
  const [oForm] = Form.useForm();
  const path = `/api/service/machines/${encodeURIComponent(serial)}`;

  const load = useCallback(() => {
    api<ServiceMachineView>(path).then(setD).catch((e) => message.error(e.message));
    api<ServiceEvent[]>(`${path}/history`).then(setEvents).catch(() => setEvents([]));
  }, [path, message]);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    if (create && !users.length) api<User[]>("/api/users").then((u) => setUsers(u.filter((x) => x.is_active))).catch(() => undefined);
  }, [create, users.length]);

  if (!d) return <Card loading title="保固與服務" />;
  const w = d.warranty;

  async function saveWarranty() {
    const v = await wForm.validateFields();
    setBusy(true);
    try {
      setD(
        await api<ServiceMachineView>(`${path}/warranty`, {
          method: "PUT",
          json: {
            accepted_on: v.accepted_on ? v.accepted_on.format("YYYY-MM-DD") : null,
            warranty_until: v.warranty_until ? v.warranty_until.format("YYYY-MM-DD") : null,
            warranty_note: v.warranty_note ?? "",
          },
        }),
      );
      message.success("已更新保固");
      setWEdit(false);
      load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function createOrder() {
    const v = await oForm.validateFields();
    const body = {
      type: v.type,
      problem: v.problem,
      assignee_id: v.assignee_id ?? null,
      scheduled_on: v.scheduled_on ? v.scheduled_on.format("YYYY-MM-DD") : null,
    };
    setBusy(true);
    try {
      const o = create?.report
        ? await api<ServiceOrder>(`/api/service/orders/from-report/${create.report}`, { method: "POST", json: { ...body, problem: v.problem || undefined } })
        : await api<ServiceOrder>("/api/service/orders", { method: "POST", json: { ...body, serial } });
      message.success(`已建立 ${o.number}`);
      router.push(`/service/${o.id}`);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card
      title="保固與服務"
      data-testid="machine-service"
      extra={
        <>
          {d.can_edit && (
            <Button
              size="small"
              onClick={() => {
                wForm.setFieldsValue({
                  accepted_on: w.accepted_on ? dayjs(w.accepted_on) : null,
                  warranty_until: w.source === "override" && w.end ? dayjs(w.end) : null,
                  warranty_note: w.override_note,
                });
                setWEdit(true);
              }}
              data-testid="warranty-edit"
            >
              驗收日／保固設定
            </Button>
          )}
        </>
      }
    >
      <Descriptions size="small" column={3} style={{ marginBottom: 12 }}>
        <Descriptions.Item label="保固">
          <Tag color={WARRANTY_COLOR[w.state]} data-testid="warranty-state">
            {w.state_label}
          </Tag>
          {w.days_left !== null && w.days_left >= 0 && `剩 ${w.days_left} 天`}
        </Descriptions.Item>
        <Descriptions.Item label="期間">
          {w.start ?? "—"} ～ <span data-testid="warranty-end">{w.end ?? "—"}</span>
        </Descriptions.Item>
        <Descriptions.Item label="依據">
          {w.source === "override" ? `個別設定：${w.override_note}` : `${w.source_label}：${w.months} 個月，${w.basis_label}起算`}
          {w.note && <Typography.Text type="warning">（{w.note}）</Typography.Text>}
        </Descriptions.Item>
        <Descriptions.Item label="驗收日">{w.accepted_on ?? "—"}</Descriptions.Item>
      </Descriptions>

      <Tabs
        items={[
          {
            key: "orders",
            label: `服務工單（${d.orders.length}）`,
            children: (
              <>
                {d.can_edit && (
                  <Space style={{ marginBottom: 8 }} wrap>
                    <Button
                      type="primary"
                      icon={<PlusOutlined />}
                      disabled={d.machine.status === "retired"}
                      onClick={() => {
                        oForm.resetFields();
                        oForm.setFieldsValue({ type: "repair" });
                        setCreate({});
                      }}
                      data-testid="service-create"
                    >
                      建立工單
                    </Button>
                    {d.open_reports.map((r) => (
                      <Button
                        key={r.id}
                        onClick={() => {
                          oForm.resetFields();
                          oForm.setFieldsValue({ type: "repair", problem: "" });
                          setCreate({ report: r.id });
                        }}
                      >
                        現場回報 {r.number} 轉工單
                      </Button>
                    ))}
                  </Space>
                )}
                <Table<ServiceOrderBrief>
                  rowKey="id"
                  size="small"
                  pagination={false}
                  dataSource={d.orders}
                  locale={{ emptyText: "沒有服務工單" }}
                  columns={[
                    { title: "工單", width: 130, render: (_, o) => <Link href={`/service/${o.id}`}>{o.number}</Link> },
                    { title: "類型", dataIndex: "type_label", width: 80 },
                    { title: "狀態", width: 90, render: (_, o) => <Tag color={SERVICE_STATUS[o.status].color}>{o.status_label}</Tag> },
                    { title: "報修日", dataIndex: "reported_on", width: 110 },
                    { title: "保固", width: 80, render: (_, o) => (o.in_warranty ? "保固內" : <Tag color="orange">保固外</Tag>) },
                    { title: "問題", dataIndex: "problem", ellipsis: true },
                    { title: "負責人", width: 100, render: (_, o) => o.assignee?.name ?? "—" },
                  ]}
                />
              </>
            ),
          },
          {
            key: "history",
            label: "服務履歷",
            children: (
              <>
                <Space style={{ marginBottom: 12 }}>
                  <Button icon={<DownloadOutlined />} href={authUrl(`${path}/history.xlsx`)}>
                    匯出 Excel
                  </Button>
                </Space>
                {events?.length ? (
                  <Timeline
                    data-testid="service-history"
                    items={events.map((e) => ({
                      color: EVENT_COLOR[e.kind] ?? "gray",
                      children: (
                        <>
                          <Typography.Text type="secondary">{e.at.length > 10 ? dayjs(e.at).format("YYYY-MM-DD HH:mm") : e.at}</Typography.Text>{" "}
                          {e.link ? <Link href={e.link}>{e.title}</Link> : e.title}
                          {e.detail && <div style={{ color: "#666" }}>{e.detail}</div>}
                        </>
                      ),
                    }))}
                  />
                ) : (
                  <Empty description="沒有履歷" />
                )}
              </>
            ),
          },
        ]}
      />

      <Modal title={`${serial} 驗收日與保固`} open={wEdit} onCancel={() => setWEdit(false)} onOk={saveWarranty} okButtonProps={{ loading: busy, "data-testid": "warranty-ok" } as never} destroyOnClose>
        <Form form={wForm} layout="vertical">
          <Form.Item name="accepted_on" label="客戶驗收日">
            <DatePicker />
          </Form.Item>
          <Form.Item name="warranty_until" label="個別保固到期日（空白＝依機種規則或系統預設）">
            <DatePicker />
          </Form.Item>
          <Form.Item name="warranty_note" label="個別設定原因">
            <Input placeholder="例如：合約延長保固 24 個月" data-testid="warranty-note" />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title={create?.report ? "現場回報轉服務工單" : `建立 ${serial} 服務工單`}
        open={!!create}
        onCancel={() => setCreate(null)}
        onOk={createOrder}
        okButtonProps={{ loading: busy, "data-testid": "service-create-ok" } as never}
        destroyOnClose
      >
        <Form form={oForm} layout="vertical">
          <Form.Item name="type" label="類型">
            <Select options={typeOptions} data-testid="service-create-type" />
          </Form.Item>
          <Form.Item
            name="problem"
            label={create?.report ? "問題（空白＝帶入回報描述）" : "問題／服務內容"}
            rules={create?.report ? [] : [{ required: true, whitespace: true, message: "請填寫問題" }]}
          >
            <Input.TextArea rows={3} data-testid="service-create-problem" />
          </Form.Item>
          <Space>
            <Form.Item name="assignee_id" label="負責人">
              <Select
                allowClear
                showSearch
                optionFilterProp="label"
                style={{ width: 200 }}
                options={users.map((u) => ({ value: u.id, label: u.display_name || u.username }))}
                data-testid="service-create-assignee"
              />
            </Form.Item>
            <Form.Item name="scheduled_on" label="預定日">
              <DatePicker />
            </Form.Item>
          </Space>
        </Form>
      </Modal>
    </Card>
  );
}

export default gated("service", MachineService);
