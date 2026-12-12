"use client";

import { CheckOutlined, DeleteOutlined, PlusOutlined, SaveOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Input, InputNumber, Popconfirm, Select, Space, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  api,
  CALC_KINDS,
  CALC_STATUS,
  DOC_TYPES,
  type CalcKind,
  type CalcLink,
  type CalcResult,
  type CalcSheet,
  type Doc,
} from "@/lib/api";

type Row = CalcResult & { key: number };

export function judge(r: CalcResult): boolean | null {
  if (!r.criterion || r.value === null || r.value === undefined || r.limit === null || r.limit === undefined) return null;
  return r.criterion === ">=" ? r.value >= r.limit : r.value <= r.limit;
}

export function OkTag({ ok }: { ok: boolean | null | undefined }) {
  if (ok === null || ok === undefined) return <Typography.Text type="secondary">—</Typography.Text>;
  return ok ? <Tag color="green">合格</Tag> : <Tag color="red">NG</Tag>;
}

export function fmtNum(v: number | null | undefined) {
  return v === null || v === undefined ? "" : v.toLocaleString("zh-TW", { maximumFractionDigits: 6 });
}

/** 計算書文件頁「計算資料」：類別、摘要、關鍵結果，以及關聯的零件與組立。 */
export default function CalcSheetPanel({
  doc,
  editable,
  canLink,
}: {
  doc: { id: number; state: string };
  editable: boolean;
  canLink: boolean;
}) {
  const { message } = App.useApp();
  const [sheet, setSheet] = useState<CalcSheet | null>(null);
  const [kind, setKind] = useState<CalcKind>("other");
  const [summary, setSummary] = useState("");
  const [rows, setRows] = useState<Row[]>([]);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [links, setLinks] = useState<CalcLink[] | null>(null);
  const seq = useRef(0);

  const loadSheet = useCallback(() => {
    api<CalcSheet>(`/api/documents/${doc.id}/calc-sheet`)
      .then((s) => {
        setSheet(s);
        setKind(s.kind);
        setSummary(s.summary);
        setRows(s.results.map((r) => ({ ...r, key: ++seq.current })));
        setDirty(false);
      })
      .catch((e) => message.error(e.message));
  }, [doc.id, message]);
  const loadLinks = useCallback(() => {
    api<CalcLink[]>(`/api/documents/${doc.id}/calc-links`)
      .then(setLinks)
      .catch(() => setLinks([]));
  }, [doc.id]);
  useEffect(loadSheet, [loadSheet]);
  useEffect(loadLinks, [loadLinks]);

  const patch = (key: number, p: Partial<CalcResult>) => {
    setRows((rs) => rs.map((r) => (r.key === key ? { ...r, ...p } : r)));
    setDirty(true);
  };
  const addRow = () => {
    setRows((rs) => [...rs, { key: ++seq.current, name: "", value: null, unit: "", criterion: "", limit: null }]);
    setDirty(true);
  };

  async function save() {
    setSaving(true);
    try {
      const s = await api<CalcSheet>(`/api/documents/${doc.id}/calc-sheet`, {
        method: "PUT",
        json: { kind, summary, results: rows.map(({ key: _k, ok: _o, ...r }) => r) },
      });
      setSheet(s);
      setRows(s.results.map((r) => ({ ...r, key: ++seq.current })));
      setDirty(false);
      message.success(s.ng_count ? `已儲存計算資料（${s.ng_count} 項 NG）` : "已儲存計算資料");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  const ng = rows.filter((r) => judge(r) === false).length;

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card size="small" title="計算資料" data-testid="calc-sheet"
        extra={
          editable ? (
            <Button type="primary" icon={<SaveOutlined />} onClick={save} loading={saving} disabled={!dirty} data-testid="calc-save">
              儲存
            </Button>
          ) : sheet?.updated_by ? (
            <Typography.Text type="secondary">最後修改：{sheet.updated_by}</Typography.Text>
          ) : null
        }
      >
        {!editable && doc.state === "released" && (
          <Alert style={{ marginBottom: 12 }} type="info" showIcon message="計算書已發行，計算資料已凍結；要修改請開新版次。" />
        )}
        <Space wrap style={{ marginBottom: 12 }} align="start">
          <div>
            <div style={{ marginBottom: 4 }}>類別</div>
            <Select<CalcKind>
              style={{ width: 160 }}
              value={kind}
              disabled={!editable}
              data-testid="calc-kind"
              onChange={(v) => {
                setKind(v);
                setDirty(true);
              }}
              options={Object.entries(CALC_KINDS).map(([value, label]) => ({ value, label }))}
            />
          </div>
          <div style={{ width: 560, maxWidth: "100%" }}>
            <div style={{ marginBottom: 4 }}>摘要</div>
            <Input.TextArea
              autoSize={{ minRows: 1, maxRows: 4 }}
              value={summary}
              disabled={!editable}
              placeholder="例如：6204ZZ 在 1500 rpm、徑向負荷 3.2 kN 下的額定壽命"
              data-testid="calc-summary"
              onChange={(e) => {
                setSummary(e.target.value);
                setDirty(true);
              }}
            />
          </div>
        </Space>
        <Table<Row>
          rowKey="key"
          size="small"
          pagination={false}
          dataSource={rows}
          locale={{ emptyText: editable ? "還沒有關鍵結果，按下方「新增一列」" : "沒有關鍵結果" }}
          columns={[
            {
              title: "項目",
              dataIndex: "name",
              render: (v, r, i) =>
                editable ? (
                  <Input value={v} maxLength={100} placeholder="例如 L10 壽命、安全係數" data-testid={`calc-name-${i}`}
                    onChange={(e) => patch(r.key, { name: e.target.value })} />
                ) : (
                  v
                ),
            },
            {
              title: "數值",
              dataIndex: "value",
              width: 140,
              align: "right",
              render: (v, r, i) =>
                editable ? (
                  <InputNumber style={{ width: "100%" }} value={v} data-testid={`calc-value-${i}`}
                    onChange={(x) => patch(r.key, { value: x as number | null })} />
                ) : (
                  fmtNum(v)
                ),
            },
            {
              title: "單位",
              dataIndex: "unit",
              width: 90,
              render: (v, r, i) =>
                editable ? (
                  <Input value={v} maxLength={20} data-testid={`calc-unit-${i}`} onChange={(e) => patch(r.key, { unit: e.target.value })} />
                ) : (
                  v
                ),
            },
            {
              title: "判定",
              dataIndex: "criterion",
              width: 110,
              render: (v, r, i) =>
                editable ? (
                  <Select style={{ width: "100%" }} value={v} data-testid={`calc-crit-${i}`}
                    onChange={(x) => patch(r.key, { criterion: x })}
                    options={[
                      { value: "", label: "只記錄" },
                      { value: ">=", label: "≥ 限值" },
                      { value: "<=", label: "≤ 限值" },
                    ]}
                  />
                ) : v ? (
                  v === ">=" ? "≥" : "≤"
                ) : (
                  "—"
                ),
            },
            {
              title: "限值",
              dataIndex: "limit",
              width: 130,
              align: "right",
              render: (v, r, i) =>
                editable ? (
                  <InputNumber style={{ width: "100%" }} value={v} disabled={!r.criterion} data-testid={`calc-limit-${i}`}
                    onChange={(x) => patch(r.key, { limit: x as number | null })} />
                ) : (
                  fmtNum(v)
                ),
            },
            { title: "結果", width: 80, render: (_, r) => <OkTag ok={judge(r)} /> },
            ...(editable
              ? [
                  {
                    title: "",
                    width: 48,
                    render: (_: unknown, r: Row) => (
                      <Button type="text" danger icon={<DeleteOutlined />} aria-label="刪除這一列"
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
        <Space style={{ marginTop: 8, justifyContent: "space-between", width: "100%" }}>
          {editable ? (
            <Button icon={<PlusOutlined />} onClick={addRow} data-testid="calc-add-row">
              新增一列
            </Button>
          ) : (
            <span />
          )}
          <Typography.Text type={ng ? "danger" : "secondary"} data-testid="calc-ng-summary">
            {rows.length ? (ng ? `${ng} 項 NG` : "判定項目全部合格") : ""}
          </Typography.Text>
        </Space>
      </Card>

      <CalcLinksCard docId={doc.id} links={links} canLink={canLink && doc.state !== "obsolete"} onChanged={loadLinks} />
    </Space>
  );
}

function CalcLinksCard({
  docId,
  links,
  canLink,
  onChanged,
}: {
  docId: number;
  links: CalcLink[] | null;
  canLink: boolean;
  onChanged: () => void;
}) {
  const { message } = App.useApp();
  const [target, setTarget] = useState<number | null>(null);
  const [note, setNote] = useState("");
  const [options, setOptions] = useState<{ value: number; label: string }[]>([]);
  const timer = useRef<ReturnType<typeof setTimeout>>();

  const search = (q: string) => {
    clearTimeout(timer.current);
    timer.current = setTimeout(async () => {
      const sp = new URLSearchParams({ limit: "30", include_obsolete: "false" });
      if (q) sp.set("q", q);
      try {
        const page = await api<{ items: Doc[] }>(`/api/documents?${sp}`);
        setOptions(
          page.items
            .filter((d) => d.doc_type !== "calculation" && d.id !== docId)
            .map((d) => ({ value: d.id, label: `${d.doc_number} ${d.title}（${DOC_TYPES[d.doc_type]}）` })),
        );
      } catch {
        setOptions([]);
      }
    }, 250);
  };
  useEffect(() => {
    if (canLink) search("");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [canLink]);

  async function add() {
    if (!target) return;
    try {
      await api(`/api/documents/${docId}/calc-links`, { method: "POST", json: { target_document_id: target, note } });
      setTarget(null);
      setNote("");
      message.success("已新增關聯");
      onChanged();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  return (
    <Card size="small" title="適用的零件與組立" data-testid="calc-links">
      {canLink && (
        <Space wrap style={{ marginBottom: 12 }}>
          <Select<number>
            showSearch
            allowClear
            style={{ width: 380 }}
            placeholder="輸入圖號或名稱搜尋零件、組立"
            filterOption={false}
            onSearch={search}
            value={target ?? undefined}
            onChange={(v) => setTarget(v ?? null)}
            options={options}
            data-testid="calc-link-target"
          />
          <Input style={{ width: 240 }} placeholder="備註（例如：適用條件）" value={note} onChange={(e) => setNote(e.target.value)} />
          <Button icon={<PlusOutlined />} disabled={!target} onClick={add} data-testid="calc-link-add">
            新增關聯
          </Button>
        </Space>
      )}
      <CalcLinkTable
        rows={links ?? []}
        loading={links === null}
        side="calc"
        canEdit={canLink}
        onChanged={onChanged}
      />
      <Typography.Paragraph type="secondary" style={{ marginTop: 8, marginBottom: 0 }}>
        關聯的文件開新版次後狀態會變成「待確認」，確認計算仍適用後恢復「有效」。
      </Typography.Paragraph>
    </Card>
  );
}

/** 計算書關聯表：side=calc 時列出零件／組立，side=target 時列出計算書與關鍵結果。 */
export function CalcLinkTable({
  rows,
  loading,
  side,
  canEdit,
  onChanged,
}: {
  rows: CalcLink[];
  loading?: boolean;
  side: "calc" | "target";
  canEdit: boolean;
  onChanged: () => void;
}) {
  const { message, modal } = App.useApp();

  const confirm = (l: CalcLink) => {
    let note = "";
    modal.confirm({
      title: `確認計算書 ${l.calc.full_number} 仍適用？`,
      content: (
        <div>
          <p>
            {l.target.full_number}（{l.checked_revision ?? "未確認"} 版 → {l.target.revision} 版）
          </p>
          <Input.TextArea rows={2} placeholder="說明（選填）：例如 軸徑與負荷不變" onChange={(e) => (note = e.target.value)} />
        </div>
      ),
      okText: "確認仍適用",
      cancelText: "取消",
      onOk: async () => {
        try {
          await api(`/api/calc-links/${l.id}/confirm`, { method: "POST", json: { note } });
          message.success("已確認");
          onChanged();
        } catch (e) {
          message.error((e as Error).message);
          throw e;
        }
      },
    });
  };
  const remove = async (l: CalcLink) => {
    try {
      await api(`/api/calc-links/${l.id}`, { method: "DELETE" });
      message.success("已刪除關聯");
      onChanged();
    } catch (e) {
      message.error((e as Error).message);
    }
  };

  const other = (l: CalcLink) => (side === "calc" ? l.target : l.calc);
  return (
    <Table<CalcLink>
      rowKey="id"
      size="small"
      loading={loading}
      pagination={false}
      dataSource={rows}
      locale={{ emptyText: side === "calc" ? "還沒有關聯的零件或組立" : "沒有關聯的計算書" }}
      columns={[
        {
          title: side === "calc" ? "零件／組立" : "計算書",
          render: (_, l) => (
            <span>
              <Link href={`/documents/${other(l).id}${side === "target" ? "?tab=calc" : ""}`}>{other(l).full_number}</Link>{" "}
              {other(l).title}
            </span>
          ),
        },
        ...(side === "target"
          ? [
              {
                title: "類別",
                width: 90,
                render: (_: unknown, l: CalcLink) => l.sheet?.kind_label ?? "—",
              },
              {
                title: "關鍵結果",
                render: (_: unknown, l: CalcLink) => {
                  const rs = (l.sheet?.results ?? []).filter((r) => r.criterion);
                  if (!rs.length) return <Typography.Text type="secondary">—</Typography.Text>;
                  return (
                    <Space size={[4, 4]} wrap>
                      {rs.slice(0, 4).map((r) => (
                        <Tag key={r.name} color={r.ok === false ? "red" : undefined}>
                          {r.name} {fmtNum(r.value)}
                          {r.unit ? ` ${r.unit}` : ""}
                        </Tag>
                      ))}
                    </Space>
                  );
                },
              },
            ]
          : [{ title: "備註", dataIndex: "note", render: (v: string) => v || "—" }]),
        { title: "目前版次", width: 90, render: (_, l) => other(l).revision },
        {
          title: "確認",
          width: 170,
          render: (_, l) =>
            l.checked_by ? (
              <span>
                {l.checked_revision} 版・{l.checked_by}
              </span>
            ) : (
              "—"
            ),
        },
        {
          title: "狀態",
          width: 120,
          render: (_, l) => <Tag color={CALC_STATUS[l.status].color}>{CALC_STATUS[l.status].label}</Tag>,
        },
        ...(canEdit
          ? [
              {
                title: "",
                width: side === "calc" ? 190 : 130,
                render: (_: unknown, l: CalcLink) => (
                  <Space size={4}>
                    {l.status === "pending" && (
                      <Button size="small" icon={<CheckOutlined />} onClick={() => confirm(l)} data-testid={`calc-confirm-${l.id}`}>
                        確認仍適用
                      </Button>
                    )}
                    {side === "calc" && (
                      <Popconfirm title="刪除這個關聯？" onConfirm={() => remove(l)}>
                        <Button size="small" type="text" danger icon={<DeleteOutlined />} aria-label="刪除關聯" />
                      </Popconfirm>
                    )}
                  </Space>
                ),
              },
            ]
          : []),
      ]}
    />
  );
}
