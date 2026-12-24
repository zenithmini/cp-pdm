"use client";

import { DownloadOutlined, EditOutlined, PlusOutlined, ReloadOutlined, SyncOutlined, UploadOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Input, Popconfirm, Select, Space, Table, Tabs, Tag, Tooltip, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import ErpStatusTag from "@/components/ErpStatusTag";
import ItemFormModal from "@/components/ItemFormModal";
import ItemImportModal from "@/components/ItemImportModal";
import ItemOperationsModal from "@/components/ItemOperationsModal";
import ItemParamsModal from "@/components/ItemParamsModal";
import PreferenceModal from "@/components/PreferenceModal";
import PreferenceTag from "@/components/PreferenceTag";
import {
  api,
  DOC_STATES,
  DOC_TYPES,
  ERP_STATUS,
  ITEM_STATUS,
  type ErpStatus,
  type Item,
  type ItemFamily,
  type ItemPage,
  type ItemStatus,
  type OutboxEvent,
  type OutboxPage,
  type Preference,
  PREFERENCE,
} from "@/lib/api";
import { HEADER_H } from "@/lib/brand";
import { canEdit, useCurrentUser } from "@/lib/session";

const fmt = (v: string | null) => (v ? dayjs(v).format("YYYY-MM-DD HH:mm") : "—");
const PUSH: Record<OutboxEvent["push_status"], { label: string; color: string }> = {
  pending: { label: "待送", color: "processing" },
  sent: { label: "已送出", color: "blue" },
  failed: { label: "失敗", color: "red" },
  skipped: { label: "未推送（供拉取）", color: "default" },
};

const OUTBOX_EVENTS: Record<string, string> = {
  "item.upsert": "新增／更新",
  "item.inactivated": "停用",
  "ecn.effectivity": "ECN 生效點",
  "ecn.effective": "ECN 已生效",
};

function ItemsTab({ initialQ, initialFamily }: { initialQ: string; initialFamily?: number }) {
  const user = useCurrentUser();
  const editable = canEdit(user);
  const { message } = App.useApp();
  const [q, setQ] = useState(initialQ);
  const [status, setStatus] = useState<ItemStatus | undefined>();
  const [erp, setErp] = useState<ErpStatus | undefined>();
  const [pref, setPref] = useState<Preference | undefined>();
  const [family, setFamily] = useState<number | undefined>(initialFamily);
  const [fams, setFams] = useState<ItemFamily[]>([]);
  const [paramsItem, setParamsItem] = useState<Item | null>(null);
  const [opsItem, setOpsItem] = useState<Item | null>(null);
  const [marking, setMarking] = useState<Item | null>(null);
  const [page, setPage] = useState(1);
  const [data, setData] = useState<ItemPage | null>(null);
  const [loading, setLoading] = useState(false);
  const [editing, setEditing] = useState<Item | "new" | null>(null);
  const [importing, setImporting] = useState(false);

  const load = useCallback(() => {
    const sp = new URLSearchParams({ q, offset: String((page - 1) * 50), limit: "50" });
    if (status) sp.set("status", status);
    if (erp) sp.set("erp", erp);
    if (pref) sp.set("preference", pref);
    if (family !== undefined) sp.set("family", String(family));
    setLoading(true);
    api<ItemPage>(`/api/items?${sp}`)
      .then(setData)
      .catch((e) => message.error(e.message))
      .finally(() => setLoading(false));
  }, [q, status, erp, pref, family, page, message]);
  useEffect(load, [load]);
  useEffect(() => {
    api<ItemFamily[]>("/api/item-families?active_only=true")
      .then(setFams)
      .catch(() => setFams([]));
  }, []);

  async function toggle(i: Item) {
    try {
      await api(`/api/items/${i.id}/${i.status === "inactive" ? "activate" : "inactivate"}`, { method: "POST" });
      message.success(i.status === "inactive" ? "已重新啟用" : "已停用");
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function backfill() {
    try {
      const r = await api<{ created: number }>("/api/items/backfill", { method: "POST" });
      message.success(r.created ? `已補建 ${r.created} 個料號` : "已發行的圖面都已經有料號");
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }}>
      <Space wrap>
        <Input.Search
          allowClear
          placeholder="料號、品名、規格、材質"
          defaultValue={initialQ}
          onSearch={(v) => {
            setQ(v);
            setPage(1);
          }}
          style={{ width: 260 }}
        />
        <Select<ItemStatus>
          allowClear
          placeholder="狀態"
          style={{ width: 120 }}
          value={status}
          onChange={(v) => {
            setStatus(v);
            setPage(1);
          }}
          options={(Object.keys(ITEM_STATUS) as ItemStatus[]).map((k) => ({ value: k, label: ITEM_STATUS[k].label }))}
        />
        <Select<ErpStatus>
          allowClear
          placeholder="ERP 同步"
          style={{ width: 150 }}
          value={erp}
          onChange={(v) => {
            setErp(v);
            setPage(1);
          }}
          options={(Object.keys(ERP_STATUS) as ErpStatus[]).map((k) => ({ value: k, label: ERP_STATUS[k].label }))}
        />
        <Select<Preference>
          allowClear
          placeholder="標記"
          style={{ width: 110 }}
          value={pref}
          onChange={(v) => {
            setPref(v);
            setPage(1);
          }}
          options={(["preferred", "restricted", "normal"] as Preference[]).map((k) => ({ value: k, label: PREFERENCE[k].label }))}
          data-testid="items-pref-filter"
        />
        <Select<number>
          allowClear
          placeholder="零件族"
          style={{ width: 130 }}
          value={family}
          onChange={(v) => {
            setFamily(v);
            setPage(1);
          }}
          options={[{ value: 0, label: "未分類" }, ...fams.map((f) => ({ value: f.id, label: f.name }))]}
          data-testid="items-family-filter"
        />
        <span style={{ flex: 1 }} />
        {editable && (
          <Button icon={<UploadOutlined />} onClick={() => setImporting(true)}>
            Excel 匯入
          </Button>
        )}
        <Button icon={<DownloadOutlined />} href="/api/items/export.xlsx">
          匯出 ERP 物料主檔
        </Button>
        {user.role === "admin" && (
          <Popconfirm
            title="替已發行、還沒有料號的圖面或 3D 補建料號？"
            description="補建的料號直接是「使用中」，並送給 ERP。"
            onConfirm={backfill}
          >
            <Button icon={<SyncOutlined />}>從已發行圖面補建</Button>
          </Popconfirm>
        )}
        {editable && (
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setEditing("new")}>
            建立料號
          </Button>
        )}
      </Space>
      <Table<Item>
        sticky={{ offsetHeader: HEADER_H }}
        rowKey="id"
        size="small"
        loading={loading}
        dataSource={data?.items ?? []}
        scroll={{ x: 1360 }}
        pagination={{ current: page, pageSize: 50, total: data?.total ?? 0, onChange: setPage, hideOnSinglePage: true, showTotal: (t) => `共 ${t} 筆` }}
        locale={{ emptyText: "沒有料號。圖面或 3D 第一次發行時會自動建立" }}
        columns={[
          { title: "料號", dataIndex: "number", width: 130, fixed: "left" },
          { title: "品名", dataIndex: "name", width: 150 },
          {
            title: "標記",
            width: 80,
            render: (_, i) => <PreferenceTag mark={i} testid={`item-pref-${i.number}`} />,
          },
          {
            title: "使用",
            dataIndex: "uses",
            width: 90,
            render: (n?: number) => (n ? <Link href="/reuse?tab=usage">{n} 個組立</Link> : <Typography.Text type="secondary">—</Typography.Text>),
          },
          { title: "規格", dataIndex: "spec", width: 130, render: (v: string) => v || "—" },
          {
            title: "零件族／參數",
            width: 200,
            render: (_, i) =>
              i.family ? (
                <span data-testid={`item-params-${i.number}`}>
                  <Tag style={{ marginInlineEnd: 4 }}>{i.family.name}</Tag>
                  <Typography.Text style={{ fontSize: 12 }}>{i.params_text || "—"}</Typography.Text>
                </span>
              ) : (
                <Typography.Text type="secondary">—</Typography.Text>
              ),
          },
          { title: "材質", dataIndex: "material", width: 90, render: (v: string) => v || "—" },
          { title: "單位", dataIndex: "unit", width: 60 },
          { title: "類別", dataIndex: "category", width: 100, render: (v: string) => v || "—" },
          { title: "版次", dataIndex: "released_revision", width: 60, render: (v: string) => v || "—" },
          {
            title: "狀態",
            dataIndex: "status",
            width: 80,
            render: (s: ItemStatus) => <Tag color={ITEM_STATUS[s].color}>{ITEM_STATUS[s].label}</Tag>,
          },
          { title: "ERP", width: 120, render: (_, i) => (i.status === "draft" && i.erp.status === "none" ? "—" : <ErpStatusTag erp={i.erp} />) },
          {
            title: "文件",
            width: 190,
            render: (_, i) => (
              <Space size={4} wrap>
                {i.documents.map((d) => (
                  <Tooltip key={d.id} title={`${DOC_TYPES[d.doc_type]}・${DOC_STATES[d.state].label}`}>
                    <Link href={`/documents/${d.id}`}>
                      <Tag>
                        {d.doc_type === "model_3d" ? "3D" : "2D"} {d.number}
                      </Tag>
                    </Link>
                  </Tooltip>
                ))}
              </Space>
            ),
          },
          ...(editable
            ? [
                {
                  title: "",
                  width: user.role === "admin" ? 260 : 210,
                  fixed: "right" as const,
                  render: (_: unknown, i: Item) => (
                    <Space size={0}>
                      <Button type="text" size="small" icon={<EditOutlined />} onClick={() => setEditing(i)} aria-label={`編輯 ${i.number}`} />
                      <Button type="link" size="small" onClick={() => setParamsItem(i)} data-testid={`item-params-btn-${i.number}`}>
                        參數
                      </Button>
                      <Button type="link" size="small" onClick={() => setOpsItem(i)} data-testid={`item-ops-btn-${i.number}`}>
                        途程
                      </Button>
                      {user.role === "admin" && (
                        <Button type="link" size="small" onClick={() => setMarking(i)} data-testid={`item-mark-${i.number}`}>
                          標記
                        </Button>
                      )}
                      <Popconfirm
                        title={i.status === "inactive" ? `重新啟用 ${i.number}？` : `停用 ${i.number}？`}
                        description={i.status === "inactive" ? "圖面有發行版時會再送一次給 ERP。" : "會通知 ERP 停用。"}
                        onConfirm={() => toggle(i)}
                      >
                        <Button type="link" size="small">
                          {i.status === "inactive" ? "啟用" : "停用"}
                        </Button>
                      </Popconfirm>
                    </Space>
                  ),
                },
              ]
            : []),
        ]}
      />
      <ItemOperationsModal item={opsItem} editable={editable} onClose={() => setOpsItem(null)} />
      <ItemParamsModal item={paramsItem} onClose={() => setParamsItem(null)} onSaved={() => load()} />
      <ItemFormModal
        open={!!editing}
        item={editing === "new" ? null : editing}
        categories={data?.categories}
        onClose={() => setEditing(null)}
        onSaved={load}
      />
      <ItemImportModal open={importing} onClose={() => setImporting(false)} onDone={load} />
      <PreferenceModal kind="item" target={marking} onClose={() => setMarking(null)} onSaved={load} />
    </Space>
  );
}

function OutboxTab() {
  const { message } = App.useApp();
  const [status, setStatus] = useState<string | undefined>();
  const [number, setNumber] = useState("");
  const [page, setPage] = useState(1);
  const [data, setData] = useState<OutboxPage | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    const sp = new URLSearchParams({ number, offset: String((page - 1) * 50), limit: "50" });
    if (status) sp.set("status", status);
    api<OutboxPage>(`/api/erp/outbox?${sp}`)
      .then(setData)
      .catch((e) => message.error(e.message));
  }, [status, number, page, message]);
  useEffect(load, [load]);

  async function resend(path: string) {
    setBusy(true);
    try {
      const r = await api<{ count: number; ok: number }>(path, { method: "POST" });
      if (r.count === 0) message.info("沒有失敗的事件");
      else if (r.ok === r.count) message.success(`已重送 ${r.count} 筆`);
      else message.warning(`重送 ${r.count} 筆，成功 ${r.ok} 筆`);
      load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }}>
      {data && !data.push_enabled && (
        <Alert
          type="info"
          showIcon
          message="沒有設定 PDM_ITEM_WEBHOOK_URL：事件不主動推送，由 ERP 用 /api/erp/changes 拉取並回報。"
        />
      )}
      {data && data.failed > 0 && (
        <Alert
          type="error"
          showIcon
          message={`有 ${data.failed} 筆事件推送失敗`}
          action={
            <Button size="small" danger loading={busy} onClick={() => resend("/api/erp/outbox/resend-failed")}>
              重送全部失敗
            </Button>
          }
        />
      )}
      <Space wrap>
        <Input.Search
          allowClear
          placeholder="料號"
          onSearch={(v) => {
            setNumber(v);
            setPage(1);
          }}
          style={{ width: 200 }}
        />
        <Select
          allowClear
          placeholder="狀態"
          style={{ width: 160 }}
          value={status}
          onChange={(v) => {
            setStatus(v);
            setPage(1);
          }}
          options={[
            { value: "failed", label: "推送失敗" },
            { value: "pending", label: "待送" },
            { value: "sent", label: "已送出" },
            { value: "skipped", label: "未推送（供拉取）" },
            { value: "unacked", label: "ERP 尚未確認" },
          ]}
        />
        <Button icon={<ReloadOutlined />} onClick={load}>
          重新整理
        </Button>
      </Space>
      <Table<OutboxEvent>
        rowKey="id"
        size="small"
        dataSource={data?.items ?? []}
        scroll={{ x: 1200 }}
        pagination={{ current: page, pageSize: 50, total: data?.total ?? 0, onChange: setPage, hideOnSinglePage: true }}
        expandable={{
          expandedRowRender: (r) => (
            <pre style={{ margin: 0, fontSize: 12, whiteSpace: "pre-wrap" }}>{JSON.stringify(r.payload, null, 2)}</pre>
          ),
        }}
        columns={[
          { title: "#", dataIndex: "id", width: 60 },
          { title: "時間", dataIndex: "created_at", width: 140, render: fmt },
          {
            title: "料號",
            width: 200,
            render: (_, r) => (
              <Space size={4}>
                <Tag>{r.entity_type === "item" ? "自製" : r.entity_type === "ecn" ? "ECN" : "外購"}</Tag>
                {r.entity_type === "part" ? (
                  <Link href={`/parts/${r.entity_id}`}>{r.number}</Link>
                ) : r.entity_type === "ecn" ? (
                  <Link href={`/changes/ecn/${r.entity_id}`}>{r.number}</Link>
                ) : (
                  r.number
                )}
                <Typography.Text type="secondary">{r.name}</Typography.Text>
              </Space>
            ),
          },
          { title: "事件", dataIndex: "event", width: 110, render: (e: string) => OUTBOX_EVENTS[e] ?? e },
          {
            title: "推送",
            width: 200,
            render: (_, r) => (
              <Space direction="vertical" size={0}>
                <Space size={4}>
                  <Tag color={PUSH[r.push_status].color}>{PUSH[r.push_status].label}</Tag>
                  {r.attempts > 0 && <Typography.Text type="secondary">嘗試 {r.attempts} 次</Typography.Text>}
                </Space>
                {r.push_status === "sent" && <Typography.Text type="secondary" style={{ fontSize: 12 }}>{fmt(r.sent_at)}</Typography.Text>}
                {r.push_status === "failed" && (
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    {r.next_attempt_at ? `下次重試 ${fmt(r.next_attempt_at)}` : "已停止自動重試"}
                  </Typography.Text>
                )}
              </Space>
            ),
          },
          {
            title: "錯誤",
            dataIndex: "last_error",
            width: 220,
            ellipsis: true,
            render: (v: string) => (v ? <Typography.Text type="danger">{v}</Typography.Text> : null),
          },
          {
            title: "ERP 回報",
            width: 170,
            render: (_, r) =>
              r.acked_at ? (
                <Tooltip title={r.ack_message || undefined}>
                  <Tag color={r.ack_status === "ok" ? "green" : "red"}>{r.ack_status === "ok" ? "已確認" : "錯誤"}</Tag>
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    {fmt(r.acked_at)}
                  </Typography.Text>
                </Tooltip>
              ) : (
                <Typography.Text type="secondary">尚未回報</Typography.Text>
              ),
          },
          {
            title: "",
            width: 70,
            fixed: "right",
            render: (_, r) =>
              data?.push_enabled && r.push_status !== "pending" ? (
                <Button size="small" onClick={() => resend(`/api/erp/outbox/${r.id}/resend`)} disabled={busy}>
                  重送
                </Button>
              ) : null,
          },
        ]}
      />
    </Space>
  );
}

function ItemsPage() {
  const user = useCurrentUser();
  const search = useSearchParams();
  const router = useRouter();
  const tab = search.get("tab") === "erp" && user.role === "admin" ? "erp" : "items";
  return (
    <Card title="料號主檔">
      <Typography.Paragraph type="secondary">
        自製件料號就是圖號主體：同編號的 3D 與 2D 屬於同一個料號。圖面或 3D 第一次發行時自動建立並啟用，之後每次發行或修改都會通知 ERP。外購件的料號在「外購件庫」維護，一樣會同步到 ERP。
      </Typography.Paragraph>
      <Tabs
        activeKey={tab}
        onChange={(k) => router.replace(k === "erp" ? "/items?tab=erp" : "/items")}
        items={[
          { key: "items", label: "料號", children: <ItemsTab initialQ={search.get("q") ?? ""} initialFamily={search.get("family") ? Number(search.get("family")) : undefined} /> },
          ...(user.role === "admin" ? [{ key: "erp", label: "ERP 同步紀錄", children: <OutboxTab /> }] : []),
        ]}
      />
    </Card>
  );
}

export default function Page() {
  return (
    <Suspense>
      <ItemsPage />
    </Suspense>
  );
}
