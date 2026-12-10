"use client";

import { ArrowDownOutlined, ArrowUpOutlined, DeleteOutlined, EditOutlined, PlusOutlined, ThunderboltOutlined } from "@ant-design/icons";
import { App, Button, DatePicker, Form, Input, Modal, Popconfirm, Space, Table, Typography } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import { useCallback, useEffect, useState } from "react";
import { api, type Milestone } from "@/lib/api";

interface FormValues {
  name: string;
  range?: [Dayjs | null, Dayjs | null] | null;
  note?: string;
}

/** 階段管理：新增、編輯、刪除、排序、從交付清單建立。 */
export default function MilestoneModal({
  projectId,
  open,
  onClose,
  onChanged,
}: {
  projectId: number;
  open: boolean;
  onClose: () => void;
  onChanged: () => void;
}) {
  const { message } = App.useApp();
  const [rows, setRows] = useState<Milestone[]>([]);
  const [editing, setEditing] = useState<Milestone | "new" | null>(null);
  const [form] = Form.useForm<FormValues>();

  const load = useCallback(() => {
    api<Milestone[]>(`/api/projects/${projectId}/milestones`)
      .then(setRows)
      .catch((e) => message.error(e.message));
  }, [projectId, message]);
  useEffect(() => {
    if (open) load();
  }, [open, load]);

  async function run(p: Promise<unknown>, ok: string) {
    try {
      await p;
      message.success(ok);
      load();
      onChanged();
      return true;
    } catch (e) {
      message.error((e as Error).message);
      return false;
    }
  }

  function edit(m: Milestone | "new") {
    form.resetFields();
    if (m !== "new")
      form.setFieldsValue({
        name: m.name,
        range: [m.start_date ? dayjs(m.start_date) : null, m.end_date ? dayjs(m.end_date) : null],
        note: m.note,
      });
    setEditing(m);
  }

  async function save() {
    const v = await form.validateFields();
    const body = {
      name: v.name.trim(),
      start_date: v.range?.[0]?.format("YYYY-MM-DD") ?? null,
      end_date: v.range?.[1]?.format("YYYY-MM-DD") ?? null,
      note: v.note ?? "",
    };
    const ok =
      editing === "new"
        ? await run(api(`/api/projects/${projectId}/milestones`, { method: "POST", json: body }), "已新增階段")
        : await run(api(`/api/milestones/${(editing as Milestone).id}`, { method: "PUT", json: body }), "已儲存");
    if (ok) setEditing(null);
  }

  function move(i: number, d: -1 | 1) {
    const ids = rows.map((r) => r.id);
    [ids[i], ids[i + d]] = [ids[i + d], ids[i]];
    run(api(`/api/projects/${projectId}/milestones/reorder`, { method: "POST", json: { ids } }), "已調整順序");
  }

  async function fromDeliverables() {
    try {
      const r = await api<{ created: number }>(`/api/projects/${projectId}/milestones/from-deliverables`, { method: "POST" });
      message.success(r.created ? `已建立 ${r.created} 個階段` : "交付清單用到的階段都已建立");
      load();
      onChanged();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  return (
    <Modal title="階段管理" open={open} onCancel={onClose} footer={<Button onClick={onClose}>關閉</Button>} width={760}>
      <Space direction="vertical" style={{ width: "100%" }}>
        <Typography.Text type="secondary">
          階段和交付項目用名稱對應：改名時交付項目跟著改。沒填日期的階段，時程圖用項目日期推算範圍（虛線框）。
        </Typography.Text>
        <Space>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => edit("new")}>
            新增階段
          </Button>
          <Button icon={<ThunderboltOutlined />} onClick={fromDeliverables}>
            從交付清單建立
          </Button>
        </Space>
        <Table<Milestone>
          rowKey="id"
          size="small"
          pagination={false}
          dataSource={rows}
          locale={{ emptyText: "還沒有階段，可以新增或從交付清單建立" }}
          columns={[
            { title: "名稱", dataIndex: "name" },
            { title: "開始", dataIndex: "start_date", width: 110, render: (v) => v ?? "—" },
            { title: "結束", dataIndex: "end_date", width: 110, render: (v) => v ?? "—" },
            { title: "備註", dataIndex: "note", ellipsis: true },
            {
              title: "",
              width: 150,
              render: (_, m, i) => (
                <Space size={0}>
                  <Button type="text" size="small" icon={<ArrowUpOutlined />} disabled={i === 0} onClick={() => move(i, -1)} aria-label="上移" />
                  <Button
                    type="text"
                    size="small"
                    icon={<ArrowDownOutlined />}
                    disabled={i === rows.length - 1}
                    onClick={() => move(i, 1)}
                    aria-label="下移"
                  />
                  <Button type="text" size="small" icon={<EditOutlined />} onClick={() => edit(m)} aria-label="編輯階段" />
                  <Popconfirm
                    title={`刪除階段「${m.name}」？`}
                    description="交付項目會保留，只是不再屬於任何階段。"
                    onConfirm={() => run(api(`/api/milestones/${m.id}`, { method: "DELETE" }), "已刪除階段")}
                  >
                    <Button type="text" size="small" danger icon={<DeleteOutlined />} aria-label="刪除階段" />
                  </Popconfirm>
                </Space>
              ),
            },
          ]}
        />
      </Space>
      <Modal
        title={editing === "new" ? "新增階段" : "編輯階段"}
        open={!!editing}
        onOk={save}
        onCancel={() => setEditing(null)}
        destroyOnClose
      >
        <Form form={form} layout="vertical" preserve={false}>
          <Form.Item name="name" label="名稱" rules={[{ required: true, whitespace: true, message: "請輸入名稱" }]}>
            <Input placeholder="例如 細部設計" maxLength={100} />
          </Form.Item>
          <Form.Item name="range" label="計畫起訖" extra="可以只填一端，或都不填（用項目日期推算）">
            <DatePicker.RangePicker allowEmpty={[true, true]} style={{ width: "100%" }} />
          </Form.Item>
          <Form.Item name="note" label="備註">
            <Input.TextArea rows={2} />
          </Form.Item>
        </Form>
      </Modal>
    </Modal>
  );
}
