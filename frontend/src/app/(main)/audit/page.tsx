"use client";

import { DownloadOutlined } from "@ant-design/icons";
import { App, Button, Card, DatePicker, Select, Space, Table, Typography } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { ACTIONS, api, auth, ENTITY_TYPES, type AuditEntry, type User } from "@/lib/api";

const PAGE_SIZE = 50;

function entityLink(e: AuditEntry) {
  if (!e.entity_id) return null;
  const href =
    e.entity_type === "document"
      ? `/documents/${e.entity_id}`
      : e.entity_type === "review"
        ? `/reviews/${e.entity_id}`
        : e.entity_type === "ecr"
          ? `/changes/ecr/${e.entity_id}`
          : e.entity_type === "ecn"
            ? `/changes/ecn/${e.entity_id}`
            : e.entity_type === "part"
              ? `/parts/${e.entity_id}`
              : null;
  return href ? <Link href={href}>#{e.entity_id}</Link> : `#${e.entity_id}`;
}

export default function AuditPage() {
  const { message } = App.useApp();
  const [users, setUsers] = useState<User[]>([]);
  const [meta, setMeta] = useState<{ actions: string[]; entity_types: string[] }>({ actions: [], entity_types: [] });
  const [userId, setUserId] = useState<number>();
  const [action, setAction] = useState<string>();
  const [entityType, setEntityType] = useState<string>();
  const [range, setRange] = useState<[Dayjs | null, Dayjs | null] | null>(null);
  const [page, setPage] = useState(1);
  const [data, setData] = useState<{ total: number; items: AuditEntry[] }>({ total: 0, items: [] });
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    api<User[]>("/api/users").then(setUsers);
    api<typeof meta>("/api/audit/actions").then(setMeta);
  }, []);

  const filters = useCallback(() => {
    const sp = new URLSearchParams();
    if (userId) sp.set("user_id", String(userId));
    if (action) sp.set("action", action);
    if (entityType) sp.set("entity_type", entityType);
    if (range?.[0]) sp.set("date_from", range[0].format("YYYY-MM-DD"));
    if (range?.[1]) sp.set("date_to", range[1].format("YYYY-MM-DD"));
    return sp;
  }, [userId, action, entityType, range]);

  const load = useCallback(async () => {
    setLoading(true);
    const sp = filters();
    sp.set("offset", String((page - 1) * PAGE_SIZE));
    sp.set("limit", String(PAGE_SIZE));
    try {
      setData(await api(`/api/audit?${sp}`));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [filters, page, message]);

  useEffect(() => {
    load();
  }, [load]);

  async function exportCsv() {
    const res = await fetch(`/api/audit/export?${filters()}`, { headers: { Authorization: `Bearer ${auth.token}` } });
    if (!res.ok) {
      message.error("匯出失敗");
      return;
    }
    const url = URL.createObjectURL(await res.blob());
    const a = document.createElement("a");
    a.href = url;
    a.download = `audit-${dayjs().format("YYYYMMDD-HHmm")}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  }

  const reset = <T,>(setter: (v: T) => void) => (v: T) => {
    setPage(1);
    setter(v);
  };

  return (
    <Card
      title="稽核紀錄"
      extra={
        <Button icon={<DownloadOutlined />} onClick={exportCsv}>
          匯出 CSV
        </Button>
      }
    >
      <Space wrap style={{ marginBottom: 16 }}>
        <Select
          placeholder="使用者"
          allowClear
          showSearch
          optionFilterProp="label"
          style={{ width: 160 }}
          value={userId}
          onChange={reset(setUserId)}
          options={users.map((u) => ({ value: u.id, label: u.display_name }))}
        />
        <Select
          placeholder="對象"
          allowClear
          style={{ width: 130 }}
          popupMatchSelectWidth={180}
          value={entityType}
          onChange={reset(setEntityType)}
          options={meta.entity_types.map((t) => ({ value: t, label: ENTITY_TYPES[t] ?? t }))}
        />
        <Select
          placeholder="動作"
          allowClear
          style={{ width: 140 }}
          popupMatchSelectWidth={270}
          value={action}
          onChange={reset(setAction)}
          options={meta.actions.map((a) => ({ value: a, label: ACTIONS[a] ?? a }))}
        />
        <DatePicker.RangePicker value={range} onChange={reset(setRange)} />
      </Space>
      <Table<AuditEntry>
        rowKey="id"
        size="small"
        loading={loading}
        dataSource={data.items}
        pagination={{ current: page, pageSize: PAGE_SIZE, total: data.total, onChange: setPage, showTotal: (t) => `共 ${t} 筆` }}
        columns={[
          { title: "時間", dataIndex: "created_at", width: 160, render: (v) => dayjs(v).format("YYYY-MM-DD HH:mm:ss") },
          { title: "使用者", width: 110, render: (_, r) => r.user?.display_name ?? "系統" },
          { title: "動作", dataIndex: "action", width: 100, render: (a) => ACTIONS[a] ?? a },
          {
            title: "對象",
            width: 130,
            render: (_, r) => (
              <>
                {ENTITY_TYPES[r.entity_type ?? ""] ?? r.entity_type} {entityLink(r)}
              </>
            ),
          },
          {
            title: "內容",
            render: (_, r) => (
              <Typography.Text type="secondary">
                {Object.entries(r.detail)
                  .filter(([, v]) => v !== null && v !== undefined)
                  .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(", ") : v}`)
                  .join("　")}
              </Typography.Text>
            ),
          },
        ]}
      />
    </Card>
  );
}
