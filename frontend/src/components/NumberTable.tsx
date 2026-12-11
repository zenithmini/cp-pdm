"use client";

import { DownloadOutlined, ReloadOutlined } from "@ant-design/icons";
import { App, Button, Checkbox, Input, InputNumber, Modal, Select, Space, Table, Tag, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { api, DOC_TYPES, NUMBER_STATUS, type NumberItem, type NumberRule, type User } from "@/lib/api";
import { useCurrentUser } from "@/lib/session";

const day = (v: string | null) => (v ? dayjs(v).format("YYYY-MM-DD") : "—");

type Action = { kind: "void" | "release" | "reassign" | "extend"; rows: NumberItem[] };
const ACTION_LABEL = { void: "作廢", release: "釋出", reassign: "轉給別人", extend: "延長期限" };

/** 號碼清單：篩選、預約人作廢／延長，管理員處理過期號碼（延長、轉移、釋出）。 */
export default function NumberTable({ rules, initialMine, initialExpired, refreshKey }: { rules: NumberRule[]; initialMine?: boolean; initialExpired?: boolean; refreshKey: number }) {
  const me = useCurrentUser();
  const admin = me.role === "admin";
  const { message } = App.useApp();
  const [data, setData] = useState<{ total: number; items: NumberItem[] }>({ total: 0, items: [] });
  const [loading, setLoading] = useState(false);
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<string | undefined>();
  const [ruleId, setRuleId] = useState<number | undefined>();
  const [mine, setMine] = useState(!!initialMine);
  const [expired, setExpired] = useState(!!initialExpired);
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<NumberItem[]>([]);
  const [action, setAction] = useState<Action | null>(null);
  const [note, setNote] = useState("");
  const [days, setDays] = useState<number | null>(30);
  const [toUser, setToUser] = useState<number | undefined>();
  const [users, setUsers] = useState<User[]>([]);
  const [busy, setBusy] = useState(false);

  const params = new URLSearchParams();
  if (q) params.set("q", q);
  if (status && !expired) params.set("status", status);
  if (ruleId) params.set("rule_id", String(ruleId));
  if (mine) params.set("mine", "true");
  if (expired) params.set("expired", "true");

  const query = params.toString();
  const load = useCallback(async () => {
    setLoading(true);
    try {
      const p = new URLSearchParams(query);
      p.set("offset", String((page - 1) * 50));
      p.set("limit", "50");
      setData(await api(`/api/numbers?${p}`));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [query, page, message]);

  useEffect(() => {
    load();
  }, [load, refreshKey]);

  useEffect(() => {
    if (admin) api<User[]>("/api/users").then(setUsers).catch(() => undefined);
  }, [admin]);

  function open(kind: Action["kind"], rows: NumberItem[]) {
    setNote("");
    setDays(30);
    setToUser(undefined);
    setAction({ kind, rows });
  }

  async function run() {
    if (!action) return;
    if (action.kind === "reassign" && !toUser) {
      message.warning("請選擇要轉給誰");
      return;
    }
    setBusy(true);
    let ok = 0;
    try {
      for (const r of action.rows) {
        const body =
          action.kind === "reassign" ? { user_id: toUser, note } : action.kind === "extend" ? (admin ? { days } : {}) : { note };
        await api(`/api/numbers/${r.id}/${action.kind}`, { method: "POST", json: body });
        ok++;
      }
      message.success(`已${ACTION_LABEL[action.kind]} ${ok} 個號碼`);
      setAction(null);
      setSelected([]);
      load();
    } catch (e) {
      message.error(`${ok ? `完成 ${ok} 個後` : ""}失敗：${(e as Error).message}`);
      load();
    } finally {
      setBusy(false);
    }
  }

  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }}>
      <Space wrap>
        <Input.Search aria-label="搜尋圖號" placeholder="圖號或品名" allowClear style={{ width: 220 }} onSearch={(v) => { setQ(v); setPage(1); }} />
        <Select
          aria-label="狀態"
          placeholder="全部狀態"
          allowClear
          disabled={expired}
          style={{ width: 130 }}
          value={status}
          onChange={(v) => { setStatus(v); setPage(1); }}
          options={(["reserved", "expiring", "used", "released", "void"] as const).map((k) => ({ value: k, label: NUMBER_STATUS[k].label }))}
        />
        <Select
          aria-label="規則"
          placeholder="全部規則"
          allowClear
          style={{ width: 160 }}
          value={ruleId}
          onChange={(v) => { setRuleId(v); setPage(1); }}
          options={rules.map((r) => ({ value: r.id, label: r.name }))}
        />
        <Checkbox checked={mine} onChange={(e) => { setMine(e.target.checked); setPage(1); }}>
          只看我的
        </Checkbox>
        <Checkbox checked={expired} onChange={(e) => { setExpired(e.target.checked); setPage(1); setSelected([]); }}>
          已過期
        </Checkbox>
        <Button icon={<ReloadOutlined />} onClick={load} aria-label="重新整理" />
        <Button icon={<DownloadOutlined />} href={`/api/numbers/export.xlsx?${query}`}>
          匯出 Excel
        </Button>
      </Space>
      {admin && selected.length > 0 && (
        <Space>
          <Typography.Text>已選 {selected.length} 個：</Typography.Text>
          <Button size="small" onClick={() => open("extend", selected)}>延長期限</Button>
          <Button size="small" onClick={() => open("reassign", selected)}>轉給別人</Button>
          <Button size="small" danger onClick={() => open("release", selected)}>釋出</Button>
        </Space>
      )}
      <Table<NumberItem>
        rowKey="id"
        size="small"
        loading={loading}
        dataSource={data.items}
        rowSelection={
          admin
            ? {
                selectedRowKeys: selected.map((r) => r.id),
                onChange: (_, rows) => setSelected(rows),
                getCheckboxProps: (r) => ({ disabled: !r.can_admin }),
              }
            : undefined
        }
        pagination={{ current: page, pageSize: 50, total: data.total, onChange: setPage, showSizeChanger: false, showTotal: (t) => `共 ${t} 筆` }}
        scroll={{ x: 1150 }}
        columns={[
          {
            title: "圖號",
            width: 140,
            render: (_, r) => <Typography.Text strong style={{ fontFamily: "monospace" }}>{r.number}</Typography.Text>,
          },
          {
            title: "狀態",
            width: 100,
            render: (_, r) => <Tag color={NUMBER_STATUS[r.display_status].color}>{NUMBER_STATUS[r.display_status].label}</Tag>,
          },
          { title: "品名", render: (_, r) => r.title || <Typography.Text type="secondary">—</Typography.Text> },
          { title: "類型", width: 90, render: (_, r) => (r.doc_type ? DOC_TYPES[r.doc_type] : "—") },
          { title: "專案", width: 90, render: (_, r) => r.project?.code ?? "—" },
          { title: "規則", width: 110, render: (_, r) => r.rule?.name ?? <Typography.Text type="secondary">（無規則）</Typography.Text> },
          { title: "預約人", width: 90, render: (_, r) => r.reserved_by.display_name },
          {
            title: "期限／使用",
            width: 170,
            render: (_, r) =>
              r.used_document ? (
                <Link href={`/documents/${r.used_document.id}`}>{r.used_document.doc_number}</Link>
              ) : r.status === "reserved" ? (
                <span>
                  {day(r.expires_at)} 到期{r.extend_count ? <Typography.Text type="secondary">（延長 {r.extend_count} 次）</Typography.Text> : null}
                </span>
              ) : r.released_by ? (
                <Typography.Text type="secondary">
                  {r.released_by.display_name} {day(r.released_at)}
                  {r.release_note ? `：${r.release_note}` : ""}
                </Typography.Text>
              ) : (
                "—"
              ),
          },
          {
            title: "",
            width: 230,
            fixed: "right" as const,
            render: (_, r) => (
              <Space size={0} wrap>
                {r.can_extend && (
                  <Button type="link" size="small" onClick={() => open("extend", [r])}>
                    延長
                  </Button>
                )}
                {r.can_admin && <Button type="link" size="small" onClick={() => open("reassign", [r])}>轉給別人</Button>}
                {r.can_admin && <Button type="link" size="small" onClick={() => open("release", [r])}>釋出</Button>}
                {r.can_void && <Button type="link" size="small" danger onClick={() => open("void", [r])}>作廢</Button>}
              </Space>
            ),
          },
        ]}
      />
      <Modal
        title={action ? `${ACTION_LABEL[action.kind]}：${action.rows.map((r) => r.number).join("、")}` : ""}
        open={!!action}
        onOk={run}
        okText="確定"
        okButtonProps={{ danger: action?.kind === "void" || action?.kind === "release" }}
        confirmLoading={busy}
        onCancel={() => setAction(null)}
        destroyOnHidden
      >
        {action?.kind === "void" && <Typography.Paragraph>作廢的號碼不會再發出，也不能用來上傳文件。</Typography.Paragraph>}
        {action?.kind === "release" && <Typography.Paragraph>釋出後號碼回到可申請狀態，之後申請同一組合時會優先發出，原預約人會收到通知。</Typography.Paragraph>}
        {action?.kind === "extend" && !admin && <Typography.Paragraph>延長同樣天數，預約人只能延長一次。</Typography.Paragraph>}
        {action?.kind === "extend" && admin && (
          <Space>
            延長
            <InputNumber aria-label="延長天數" min={1} max={3650} value={days} onChange={setDays} />天（從今天或原到期日較晚者起算）
          </Space>
        )}
        {action?.kind === "reassign" && (
          <Select
            aria-label="轉給"
            showSearch
            optionFilterProp="label"
            placeholder="選擇工程師"
            style={{ width: "100%", marginBottom: 12 }}
            value={toUser}
            onChange={setToUser}
            options={users.filter((u) => u.is_active && u.role !== "viewer").map((u) => ({ value: u.id, label: `${u.display_name}（${u.username}）` }))}
          />
        )}
        {action && action.kind !== "extend" && (
          <Input.TextArea aria-label="說明" rows={2} placeholder="說明（選填）" value={note} onChange={(e) => setNote(e.target.value)} />
        )}
      </Modal>
    </Space>
  );
}
