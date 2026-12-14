"use client";

import { CheckCircleOutlined, DeleteOutlined, DownloadOutlined, SaveOutlined, UndoOutlined } from "@ant-design/icons";
import { Alert, App, Button, Checkbox, Input, Popconfirm, Select, Space, Table, Tag, Tooltip, Typography } from "antd";
import { useEffect, useMemo, useState } from "react";
import { DfaTiles } from "@/components/DfmParts";
import { api, authUrl, DFA_HANDLING, DFA_INSERTION, DFA_KINDS, type DfaAnalysis, type DfaRow, type DfaTotals } from "@/lib/api";

type Edit = Pick<DfaRow, "kind" | "moves" | "diff_material" | "separate" | "all_needed" | "handling" | "insertion" | "idea">;
const FIELDS: (keyof Edit)[] = ["kind", "moves", "diff_material", "separate", "all_needed", "handling", "insertion", "idea"];

/** 與後端 row_calc 相同的算法，讓勾選後立即看到秒數與指標。 */
function calc(r: DfaRow, e: Edit) {
  const each = (DFA_HANDLING[e.handling]?.seconds ?? 1.5) + (DFA_INSERTION[e.insertion]?.seconds ?? 3.5);
  const needed = e.moves || e.diff_material || e.separate;
  const qty = Math.max(r.quantity, 0);
  const n = needed ? (e.all_needed ? qty : Math.min(qty, 1)) : 0;
  return { each, seconds: each * qty, needed, n, removable: qty - n };
}

function totals(rows: DfaRow[], edits: Record<number, Edit>, base: DfaTotals): DfaTotals {
  let parts = 0, nmin = 0, fasteners = 0, secs = 0, removableSecs = 0;
  const types = new Set<string>();
  for (const r of rows) {
    const e = edits[r.id];
    const c = calc(r, e);
    parts += r.quantity;
    nmin += c.n;
    secs += c.seconds;
    if (c.removable > 0) removableSecs += c.each * c.removable;
    if (e.kind === "fastener") {
      fasteners += r.quantity;
      types.add(r.number);
    }
  }
  nmin = parts ? Math.max(nmin, 1) : 0;
  return {
    ...base,
    parts,
    theoretical_min: nmin,
    fasteners,
    fastener_types: types.size,
    seconds: Math.round(secs * 100) / 100,
    minutes: Math.round((secs / 60) * 100) / 100,
    index: secs ? (3 * nmin) / secs : null,
    removable: parts - nmin,
    removable_seconds: removableSecs,
    fastener_share: parts ? fasteners / parts : 0,
    assembly_cost: base.assembly_rate != null ? (secs / 3600) * base.assembly_rate : null,
  };
}

const opts = (m: Record<string, { label: string; seconds: number }>) =>
  Object.entries(m).map(([k, v]) => ({ value: k, label: `${v.label}（${v.seconds} 秒）` }));

/** DFA 分析表：逐個子件評估必要性與取放、裝入難度（P53）。 */
export default function DfaTable({ a, editable, onChanged }: { a: DfaAnalysis; editable: boolean; onChanged: () => void }) {
  const { message } = App.useApp();
  const rows = a.rows ?? [];
  const init = useMemo(() => Object.fromEntries(rows.map((r) => [r.id, Object.fromEntries(FIELDS.map((f) => [f, r[f]])) as Edit])), [rows]);
  const [edits, setEdits] = useState<Record<number, Edit>>(init);
  const [busy, setBusy] = useState("");
  useEffect(() => setEdits(init), [init]);
  const draft = a.status === "draft" && editable;
  const dirty = rows.some((r) => FIELDS.some((f) => edits[r.id] && edits[r.id][f] !== r[f]));
  const live = useMemo(() => (rows.length && Object.keys(edits).length === rows.length ? totals(rows, edits, a.totals) : a.totals), [rows, edits, a.totals]);
  const set = (id: number, patch: Partial<Edit>) => setEdits((s) => ({ ...s, [id]: { ...s[id], ...patch } }));

  const run = async (key: string, fn: () => Promise<unknown>, ok: string) => {
    setBusy(key);
    try {
      await fn();
      message.success(ok);
      onChanged();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy("");
    }
  };
  const save = () =>
    api(`/api/dfa/${a.id}`, { method: "PUT", json: { rows: rows.map((r) => ({ id: r.id, ...edits[r.id] })) } });

  const candidates = rows
    .map((r) => ({ r, c: calc(r, edits[r.id] ?? (r as Edit)) }))
    .filter((x) => x.c.removable > 0)
    .sort((x, y) => y.c.each * y.c.removable - x.c.each * x.c.removable);

  const check = (r: DfaRow, f: "moves" | "diff_material" | "separate" | "all_needed") => (
    <Checkbox
      checked={!!edits[r.id]?.[f]}
      disabled={!draft || (f === "all_needed" && r.quantity <= 1)}
      onChange={(e) => set(r.id, { [f]: e.target.checked })}
      data-testid={`dfa-${f}-${r.path}`}
    />
  );

  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }} data-testid={`dfa-${a.id}`}>
      {a.stale && (
        <Alert type="warning" showIcon message="組立已有新版本，這份 DFA 是舊版的 BOM。可複製一份重新評估並比較前後指標。" />
      )}
      <DfaTiles t={live} prev={a.previous?.totals} />
      {a.previous && (
        <Typography.Text type="secondary">
          與 {a.previous.version_label} 版的分析比較：括號內為增減（零件數與時間減少、指標提高為綠色）。
        </Typography.Text>
      )}
      <Space wrap>
        {draft && (
          <>
            <Button type="primary" icon={<SaveOutlined />} disabled={!dirty} loading={busy === "save"} onClick={() => run("save", save, "已儲存")} data-testid="dfa-save">
              儲存
            </Button>
            <Button
              icon={<CheckCircleOutlined />}
              loading={busy === "complete"}
              onClick={() =>
                run(
                  "complete",
                  async () => {
                    if (dirty) await save();
                    await api(`/api/dfa/${a.id}/complete`, { method: "POST" });
                  },
                  "DFA 分析已完成",
                )
              }
              data-testid="dfa-complete"
            >
              完成
            </Button>
            <Popconfirm title="刪除這份 DFA 分析？" onConfirm={() => run("del", () => api(`/api/dfa/${a.id}`, { method: "DELETE" }), "已刪除")}>
              <Button danger icon={<DeleteOutlined />}>
                刪除
              </Button>
            </Popconfirm>
          </>
        )}
        {a.status === "completed" && editable && (
          <Button icon={<UndoOutlined />} onClick={() => run("reopen", () => api(`/api/dfa/${a.id}/reopen`, { method: "POST" }), "已重新開啟")} data-testid="dfa-reopen">
            重新開啟
          </Button>
        )}
        <Button icon={<DownloadOutlined />} href={authUrl(`/api/dfa/${a.id}/export.xlsx`)} data-testid="dfa-export">
          匯出 Excel
        </Button>
        {dirty && <Typography.Text type="warning">有未儲存的變更</Typography.Text>}
      </Space>
      <Table<DfaRow>
        rowKey="id"
        size="small"
        pagination={false}
        dataSource={rows}
        scroll={{ x: 1560 }}
        data-testid="dfa-table"
        columns={[
          { title: "項次", dataIndex: "path", width: 56, fixed: "left" },
          {
            title: "圖號／名稱",
            width: 200,
            fixed: "left",
            render: (_, r) => (
              <Space direction="vertical" size={0}>
                <Typography.Text strong>{r.number}</Typography.Text>
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  {r.name}
                </Typography.Text>
              </Space>
            ),
          },
          {
            title: "類型",
            width: 100,
            render: (_, r) => (
              <Select
                size="small"
                style={{ width: 88 }}
                disabled={!draft}
                value={edits[r.id]?.kind}
                options={Object.entries(DFA_KINDS).map(([value, label]) => ({ value, label }))}
                onChange={(v) => set(r.id, { kind: v })}
                data-testid={`dfa-kind-${r.path}`}
              />
            ),
          },
          { title: "數量", dataIndex: "quantity", width: 56, align: "right" },
          {
            title: <Tooltip title="與其他零件有相對運動（轉動、滑動）">相對運動</Tooltip>,
            width: 72,
            align: "center",
            render: (_, r) => check(r, "moves"),
          },
          {
            title: <Tooltip title="功能上必須是不同材質（絕緣、耐磨、彈性…）">不同材質</Tooltip>,
            width: 72,
            align: "center",
            render: (_, r) => check(r, "diff_material"),
          },
          {
            title: <Tooltip title="組裝、調整或維修時必須能拆開">必須可拆</Tooltip>,
            width: 72,
            align: "center",
            render: (_, r) => check(r, "separate"),
          },
          {
            title: <Tooltip title="數量大於 1 時，是否每一個都必要（否則只算 1 個）">每個都必要</Tooltip>,
            width: 84,
            align: "center",
            render: (_, r) => check(r, "all_needed"),
          },
          {
            title: "取放",
            width: 200,
            render: (_, r) => (
              <Select
                size="small"
                style={{ width: 188 }}
                disabled={!draft}
                value={edits[r.id]?.handling}
                options={opts(DFA_HANDLING)}
                onChange={(v) => set(r.id, { handling: v })}
                data-testid={`dfa-handling-${r.path}`}
              />
            ),
          },
          {
            title: "裝入",
            width: 190,
            render: (_, r) => (
              <Select
                size="small"
                style={{ width: 178 }}
                disabled={!draft}
                value={edits[r.id]?.insertion}
                options={opts(DFA_INSERTION)}
                onChange={(v) => set(r.id, { insertion: v })}
                data-testid={`dfa-insertion-${r.path}`}
              />
            ),
          },
          {
            title: "秒數",
            width: 64,
            align: "right",
            render: (_, r) => (edits[r.id] ? calc(r, edits[r.id]).seconds.toFixed(1) : "—"),
          },
          {
            title: "必要數",
            width: 64,
            align: "center",
            render: (_, r) => {
              if (!edits[r.id]) return null;
              const c = calc(r, edits[r.id]);
              return c.n > 0 ? <Tag color="green" style={{ marginInlineEnd: 0 }}>{c.n}</Tag> : <Tag style={{ marginInlineEnd: 0 }}>0</Tag>;
            },
          },
          {
            title: "改善構想",
            width: 240,
            render: (_, r) => (
              <Input
                size="small"
                disabled={!draft}
                value={edits[r.id]?.idea}
                placeholder={edits[r.id] && calc(r, edits[r.id]).removable > 0 ? "例如：與上一件合併為一體" : ""}
                onChange={(e) => set(r.id, { idea: e.target.value })}
                data-testid={`dfa-idea-${r.path}`}
              />
            ),
          },
        ]}
      />
      <div data-testid="dfa-candidates">
        <Typography.Title level={5} style={{ marginTop: 8 }}>
          可刪減候選（{live.removable} 件，約 {live.removable_seconds.toFixed(1)} 秒）
        </Typography.Title>
        {candidates.length === 0 ? (
          <Typography.Text type="secondary">每個子件都有存在的理由，沒有可刪減的候選。</Typography.Text>
        ) : (
          <ul style={{ margin: 0, paddingLeft: 18 }}>
            {candidates.map(({ r, c }) => (
              <li key={r.id}>
                <Typography.Text strong>{r.path}</Typography.Text> {r.number} {r.name}：可減 {c.removable} 件，省 {(c.each * c.removable).toFixed(1)} 秒
                {edits[r.id]?.idea && <Typography.Text type="secondary">（{edits[r.id].idea}）</Typography.Text>}
              </li>
            ))}
          </ul>
        )}
      </div>
    </Space>
  );
}
