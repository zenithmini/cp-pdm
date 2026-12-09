"use client";

import { PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, DatePicker, Form, Input, Modal, Popconfirm, Select, Space, Switch, Table, Tag, Typography } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import { useCallback, useEffect, useState } from "react";
import { api, type Delegation, type User } from "@/lib/api";
import { useCurrentUser } from "@/lib/session";

/** 代理人設定：請假時指定代理人，期間內輪到你簽的審核單由代理人代為簽核。 */
export default function DelegationsPage() {
  const { message } = App.useApp();
  const me = useCurrentUser();
  const isAdmin = me.role === "admin";
  const [rows, setRows] = useState<Delegation[]>([]);
  const [users, setUsers] = useState<User[]>([]);
  const [showAll, setShowAll] = useState(false);
  const [loading, setLoading] = useState(false);
  const [open, setOpen] = useState(false);
  const [form] = Form.useForm();

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setRows(await api<Delegation[]>(`/api/delegations${showAll ? "?all=true" : ""}`));
    } finally {
      setLoading(false);
    }
  }, [showAll]);
  useEffect(() => {
    load().catch((e) => message.error(e.message));
  }, [load, message]);
  useEffect(() => {
    api<User[]>("/api/users").then(setUsers);
  }, []);

  async function save() {
    const v = await form.validateFields();
    const [start, end] = v.period as [Dayjs, Dayjs];
    try {
      await api("/api/delegations", {
        method: "POST",
        json: {
          user_id: v.user_id ?? null,
          delegate_id: v.delegate_id,
          starts_on: start.format("YYYY-MM-DD"),
          ends_on: end.format("YYYY-MM-DD"),
          note: v.note ?? "",
        },
      });
      message.success("已設定代理人，代理人會收到通知");
      setOpen(false);
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function remove(d: Delegation) {
    try {
      await api(`/api/delegations/${d.id}`, { method: "DELETE" });
      message.success("已取消代理");
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  const today = dayjs().format("YYYY-MM-DD");
  const state = (d: Delegation) =>
    d.active ? <Tag color="green">代理中</Tag> : d.starts_on > today ? <Tag color="blue">尚未開始</Tag> : <Tag>已結束</Tag>;

  return (
    <Card
      title="代理人設定"
      extra={
        <Space>
          {isAdmin && (
            <Space size={4}>
              <Switch size="small" checked={showAll} onChange={setShowAll} aria-label="顯示全部人員的代理" />
              <span>全部人員</span>
            </Space>
          )}
          <Button
            type="primary"
            icon={<PlusOutlined />}
            onClick={() => {
              form.resetFields();
              setOpen(true);
            }}
          >
            指定代理人
          </Button>
        </Space>
      }
    >
      <Typography.Paragraph type="secondary">
        請假或出差前指定代理人：代理期間（含開始與結束當天）輪到你簽核的審核單，會出現在代理人的待辦，代理人可以代為核准或退回，紀錄會寫明「代理」並通知你。你本人仍然可以自己簽。代理人不能代簽自己送出的審核單。
      </Typography.Paragraph>
      <Table<Delegation>
        rowKey="id"
        size="small"
        loading={loading}
        dataSource={rows}
        pagination={false}
        locale={{ emptyText: "沒有代理設定" }}
        columns={[
          {
            title: "請假人",
            render: (_, d) => (
              <>
                {d.user.display_name}
                {d.user.id === me.id && <Tag style={{ marginLeft: 6 }}>我</Tag>}
              </>
            ),
          },
          {
            title: "代理人",
            render: (_, d) => (
              <>
                {d.delegate.display_name}
                {d.delegate.id === me.id && <Tag color="purple" style={{ marginLeft: 6 }}>由我代理</Tag>}
              </>
            ),
          },
          { title: "期間", render: (_, d) => `${d.starts_on} ～ ${d.ends_on}` },
          { title: "狀態", width: 100, render: (_, d) => state(d) },
          { title: "說明", dataIndex: "note" },
          { title: "設定人", width: 110, render: (_, d) => d.created_by.display_name },
          {
            title: "",
            width: 90,
            render: (_, d) =>
              (isAdmin || d.user.id === me.id || d.created_by.id === me.id) && (
                <Popconfirm title="取消這筆代理？" description="已經代理簽過的紀錄會保留" onConfirm={() => remove(d)}>
                  <Button type="link" size="small" danger>
                    取消
                  </Button>
                </Popconfirm>
              ),
          },
        ]}
      />

      <Modal title="指定代理人" open={open} onOk={save} onCancel={() => setOpen(false)} destroyOnHidden>
        <Form form={form} layout="vertical">
          {isAdmin && (
            <Form.Item name="user_id" label="請假人" extra="不選就是幫自己設定">
              <Select
                allowClear
                showSearch
                optionFilterProp="label"
                placeholder={`${me.display_name}（我）`}
                aria-label="請假人"
                options={users.filter((u) => u.is_active).map((u) => ({ value: u.id, label: `${u.display_name}（${u.username}）` }))}
              />
            </Form.Item>
          )}
          <Form.Item name="delegate_id" label="代理人" rules={[{ required: true, message: "請選代理人" }]}>
            <Select
              showSearch
              optionFilterProp="label"
              aria-label="代理人"
              options={users
                .filter((u) => u.is_active)
                .map((u) => ({ value: u.id, label: `${u.display_name}（${u.username}）` }))}
            />
          </Form.Item>
          <Form.Item name="period" label="代理期間" rules={[{ required: true, message: "請選期間" }]}>
            <DatePicker.RangePicker
              style={{ width: "100%" }}
              disabledDate={(d) => d.isBefore(dayjs(), "day")}
              aria-label="代理期間"
            />
          </Form.Item>
          <Form.Item name="note" label="說明（選填）">
            <Input placeholder="例：特休、出差到客戶端" />
          </Form.Item>
        </Form>
      </Modal>
    </Card>
  );
}
