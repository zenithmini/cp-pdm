"use client";

import { DeleteOutlined, PlusOutlined } from "@ant-design/icons";
import { Alert, App, Button, Checkbox, DatePicker, Input, InputNumber, Modal, Popconfirm, Select, Space, Table } from "antd";
import type { Dayjs } from "dayjs";
import { useCallback, useEffect, useMemo, useState } from "react";
import { api, type Project, type TaskTemplate, type TaskTemplateItem, type WorkTask } from "@/lib/api";
import { useCurrentUser } from "@/lib/session";

interface Row extends TaskTemplateItem {
  key: number;
  use: boolean;
  exists: boolean;
  owner_id?: number;
  start?: Dayjs | null;
  due?: Dayjs | null;
}

/** 專案帶入工作範本：先預覽，可取消勾選、逐項改負責人與日期。 */
export function ApplyTemplateModal({
  project,
  existing,
  open,
  onClose,
  onDone,
}: {
  project: Project;
  existing: WorkTask[];
  open: boolean;
  onClose: () => void;
  onDone: () => void;
}) {
  const user = useCurrentUser();
  const { message } = App.useApp();
  const [templates, setTemplates] = useState<TaskTemplate[]>([]);
  const [people, setPeople] = useState<{ id: number; display_name: string }[]>([]);
  const [tid, setTid] = useState<number>();
  const [rows, setRows] = useState<Row[]>([]);
  const [saving, setSaving] = useState(false);
  const owner = project.owner_id ?? user.id;

  useEffect(() => {
    if (!open) return;
    api<TaskTemplate[]>("/api/task-templates")
      .then((ts) => {
        setTemplates(ts);
        setTid(ts[0]?.id);
      })
      .catch((e) => message.error(e.message));
    api<{ id: number; display_name: string }[]>("/api/tasks/assignees").then(setPeople).catch(() => {});
  }, [open, message]);
  useEffect(() => {
    const have = new Set(existing.map((t) => `${t.stage}\n${t.title}`));
    setRows(
      (templates.find((t) => t.id === tid)?.items ?? []).map((i, key) => {
        const exists = have.has(`${i.stage}\n${i.name}`);
        return { ...i, key, use: !exists, exists, owner_id: owner };
      }),
    );
  }, [tid, templates, existing, owner]);

  const set = (key: number, v: Partial<Row>) => setRows((rs) => rs.map((r) => (r.key === key ? { ...r, ...v } : r)));
  const used = rows.filter((r) => r.use);
  const bad = used.find((r) => !r.owner_id || (r.start && r.due && r.start.isAfter(r.due, "day")));

  async function save() {
    setSaving(true);
    try {
      const r = await api<{ created: number; skipped: number }>(`/api/projects/${project.id}/tasks/bulk`, {
        method: "POST",
        json: {
          items: used.map((u) => ({
            title: u.name,
            stage: u.stage,
            note: u.note,
            hours: u.hours,
            owner_id: u.owner_id,
            start_date: u.start?.format("YYYY-MM-DD") ?? null,
            due_date: u.due?.format("YYYY-MM-DD") ?? null,
          })),
        },
      });
      message.success(`已建立 ${r.created} 項工作`);
      onClose();
      onDone();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal
      title="帶入工作範本"
      open={open}
      onCancel={onClose}
      onOk={save}
      width={920}
      confirmLoading={saving}
      okText={`建立 ${used.length} 項工作`}
      okButtonProps={{ disabled: !used.length || !!bad, "data-testid": "tpl-apply" } as never}
      destroyOnClose
    >
      <Space direction="vertical" style={{ width: "100%" }}>
        <Select style={{ width: 280 }} value={tid} onChange={setTid} options={templates.map((t) => ({ value: t.id, label: `${t.name}（${t.items.length} 項）` }))} />
        {bad && bad.start && <Alert type="error" showIcon message={`「${bad.name}」的開始日晚於完成日`} />}
        <Table<Row>
          rowKey="key"
          size="small"
          pagination={false}
          dataSource={rows}
          scroll={{ x: 820, y: 420 }}
          columns={[
            {
              title: "",
              width: 40,
              render: (_, r) => <Checkbox checked={r.use} disabled={r.exists} onChange={(e) => set(r.key, { use: e.target.checked })} aria-label={`帶入 ${r.name}`} />,
            },
            { title: "階段", dataIndex: "stage", width: 100 },
            { title: "工作", render: (_, r) => (r.exists ? `${r.name}（已有）` : r.name) },
            {
              title: "負責人",
              width: 140,
              render: (_, r) => (
                <Select
                  size="small"
                  style={{ width: "100%" }}
                  disabled={!r.use}
                  value={r.owner_id}
                  showSearch
                  optionFilterProp="label"
                  onChange={(v) => set(r.key, { owner_id: v })}
                  options={people.map((p) => ({ value: p.id, label: p.display_name }))}
                />
              ),
            },
            {
              title: "開始日（選填）",
              width: 140,
              render: (_, r) => <DatePicker size="small" disabled={!r.use} value={r.start} onChange={(v) => set(r.key, { start: v })} />,
            },
            {
              title: "完成日（可以之後再排）",
              width: 170,
              render: (_, r) => <DatePicker size="small" disabled={!r.use} value={r.due} onChange={(v) => set(r.key, { due: v })} />,
            },
          ]}
        />
      </Space>
    </Modal>
  );
}

const blank = (): TaskTemplate => ({ id: 0, name: "", description: "", items: [{ stage: "", name: "", note: "", hours: null }] });

/** 工作範本管理：主管與管理員。可以複製現有範本，改成四軸、五軸或搖擺頭專用。 */
export function TemplateManagerModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { message } = App.useApp();
  const [list, setList] = useState<TaskTemplate[]>([]);
  const [cur, setCur] = useState<TaskTemplate>(blank());
  const [saving, setSaving] = useState(false);

  const load = useCallback(
    async (pick?: number) => {
      try {
        const ts = await api<TaskTemplate[]>("/api/task-templates");
        setList(ts);
        setCur(ts.find((t) => t.id === pick) ?? ts[0] ?? blank());
      } catch (e) {
        message.error((e as Error).message);
      }
    },
    [message],
  );
  useEffect(() => {
    if (open) load();
  }, [open, load]);

  const setItem = (n: number, v: Partial<TaskTemplateItem>) => setCur((c) => ({ ...c, items: c.items.map((i, k) => (k === n ? { ...i, ...v } : i)) }));
  const stages = useMemo(() => [...new Set(cur.items.map((i) => i.stage).filter(Boolean))], [cur]);

  async function save() {
    setSaving(true);
    try {
      const t = await api<TaskTemplate>(cur.id ? `/api/task-templates/${cur.id}` : "/api/task-templates", {
        method: cur.id ? "PUT" : "POST",
        json: { name: cur.name, description: cur.description, items: cur.items },
      });
      message.success("已儲存範本");
      load(t.id);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }
  async function remove() {
    try {
      await api(`/api/task-templates/${cur.id}`, { method: "DELETE" });
      message.success("已刪除範本");
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  return (
    <Modal
      title="工作範本"
      open={open}
      onCancel={onClose}
      width={920}
      footer={[
        ...(cur.id
          ? [
              <Popconfirm key="d" title={`刪除「${cur.name}」？`} description="已經建立的工作不受影響。" onConfirm={remove}>
                <Button danger>刪除範本</Button>
              </Popconfirm>,
            ]
          : []),
        <Button key="c" onClick={onClose}>
          關閉
        </Button>,
        <Button key="s" type="primary" loading={saving} disabled={!cur.name.trim() || cur.items.some((i) => !i.name.trim())} onClick={save} data-testid="tpl-save">
          儲存
        </Button>,
      ]}
    >
      <Space direction="vertical" style={{ width: "100%" }}>
        <Space wrap>
          <Select
            style={{ width: 240 }}
            value={cur.id || undefined}
            placeholder="（新範本）"
            onChange={(id) => setCur(list.find((t) => t.id === id)!)}
            options={list.map((t) => ({ value: t.id, label: t.name }))}
          />
          <Button icon={<PlusOutlined />} onClick={() => setCur(blank())}>
            新範本
          </Button>
          <Button disabled={!cur.id} onClick={() => setCur((c) => ({ ...c, id: 0, name: `${c.name}（複製）` }))}>
            複製成新範本
          </Button>
        </Space>
        <Space wrap>
          <Input style={{ width: 240 }} maxLength={100} value={cur.name} onChange={(e) => setCur({ ...cur, name: e.target.value })} placeholder="範本名稱，例如 搖擺頭" />
          <Input style={{ width: 420 }} value={cur.description} onChange={(e) => setCur({ ...cur, description: e.target.value })} placeholder="說明（選填）" />
        </Space>
        <Table
          rowKey={(_, n) => String(n)}
          size="small"
          pagination={false}
          dataSource={cur.items}
          scroll={{ x: 820, y: 400 }}
          columns={[
            {
              title: "階段",
              width: 150,
              render: (_, i, n) => <Input size="small" list="tpl-stages" value={i.stage} onChange={(e) => setItem(n, { stage: e.target.value })} />,
            },
            { title: "工作", width: 220, render: (_, i, n) => <Input size="small" value={i.name} onChange={(e) => setItem(n, { name: e.target.value })} /> },
            { title: "說明", render: (_, i, n) => <Input size="small" value={i.note} onChange={(e) => setItem(n, { note: e.target.value })} /> },
            {
              title: "預估工時",
              width: 100,
              render: (_, i, n) => <InputNumber size="small" min={0.5} style={{ width: "100%" }} value={i.hours} onChange={(v) => setItem(n, { hours: v })} />,
            },
            {
              title: "",
              width: 48,
              render: (_, __, n) => (
                <Button type="text" size="small" danger icon={<DeleteOutlined />} aria-label="刪除這一項" onClick={() => setCur((c) => ({ ...c, items: c.items.filter((___, k) => k !== n) }))} />
              ),
            },
          ]}
        />
        <datalist id="tpl-stages">
          {stages.map((s) => (
            <option key={s} value={s} />
          ))}
        </datalist>
        <Button
          size="small"
          icon={<PlusOutlined />}
          onClick={() => setCur((c) => ({ ...c, items: [...c.items, { stage: c.items[c.items.length - 1]?.stage ?? "", name: "", note: "", hours: null }] }))}
        >
          加一項
        </Button>
      </Space>
    </Modal>
  );
}
