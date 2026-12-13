"use client";

import { DownloadOutlined, SwapOutlined } from "@ant-design/icons";
import { Alert, App, Button, Checkbox, Empty, Segmented, Select, Space, Spin, Statistic, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  api,
  BOM_CHANGE,
  DOC_TYPES,
  versionText,
  type BomChange,
  type BomCompareResult,
  type BomCompareRow,
  type BomCompareSummary,
  type Doc,
  type Version,
} from "@/lib/api";

const fmt = (v: number | null | undefined) => (v === null || v === undefined ? "" : v.toLocaleString("zh-TW", { maximumFractionDigits: 6 }));

type Row = Omit<BomCompareRow, "children"> & { children?: Row[] };

function prune(rows: BomCompareRow[], onlyChanged: boolean): Row[] {
  const out: Row[] = [];
  for (const r of rows) {
    const kids = r.children.length ? prune(r.children, onlyChanged) : [];
    if (onlyChanged && !r.changes.length && !kids.length) continue;
    out.push({ ...r, children: kids.length ? kids : undefined });
  }
  return out;
}

function keysOf(rows: Row[]): string[] {
  return rows.flatMap((r) => (r.children ? [r.key, ...keysOf(r.children)] : []));
}

export function ChangeTags({ changes, inner }: { changes: BomChange[]; inner?: boolean }) {
  if (!changes.length) return inner ? <Tag>內含變更</Tag> : <Typography.Text type="secondary">—</Typography.Text>;
  return (
    <Space size={[2, 2]} wrap>
      {changes.map((c) => (
        <Tag key={c} color={BOM_CHANGE[c].color}>
          {BOM_CHANGE[c].label}
        </Tag>
      ))}
      {inner && <Tag>內含變更</Tag>}
    </Space>
  );
}

export function SummaryBar({ s, flat }: { s: BomCompareSummary; flat?: boolean }) {
  const items: [BomChange, string][] = [
    ["added", "新增"],
    ["removed", "刪除"],
    ["qty", flat ? "總量變更" : "數量變更"],
    ["revision", "換版"],
    ["unit", "單位變更"],
  ];
  return (
    <Space size={32} wrap data-testid="bom-compare-summary">
      {items.map(([k, label]) => (
        <Statistic key={k} title={label} value={s[k]} valueStyle={{ fontSize: 20, color: s[k] ? undefined : "#bbb" }} />
      ))}
    </Space>
  );
}

/** 差異表格（BOM 比較與 ECN 共用）。 */
export function CompareTable({
  rows,
  flat,
  expanded,
  onExpand,
}: {
  rows: Row[];
  flat: boolean;
  expanded?: string[];
  onExpand?: (k: string[]) => void;
}) {
  const qty = (s: BomCompareRow["left"]) => (s ? fmt(flat ? s.total_quantity : s.quantity) : "—");
  return (
    <Table<Row>
      rowKey="key"
      size="small"
      pagination={false}
      dataSource={rows}
      expandable={expanded && onExpand ? { expandedRowKeys: expanded, onExpandedRowsChange: (k) => onExpand(k as string[]) } : undefined}
      onRow={(r) => ({
        "data-status": r.status,
        style: r.status === "added" ? { background: "#f6ffed" } : r.status === "removed" ? { background: "#fff1f0", color: "#8c8c8c" } : undefined,
      })}
      locale={{ emptyText: "沒有差異" }}
      columns={[
        {
          title: "料號",
          width: 210,
          render: (_, r) => {
            const text = r.status === "removed" ? <del>{r.number}</del> : r.number;
            return r.document_id ? (
              <Link href={`/documents/${r.document_id}`}>{text}</Link>
            ) : r.part_id ? (
              <Link href={`/parts/${r.part_id}`}>{text}</Link>
            ) : (
              text
            );
          },
        },
        { title: "名稱", render: (_, r) => (r.status === "removed" ? <del>{r.name}</del> : r.name) },
        ...(!flat
          ? [
              {
                title: "項次",
                width: 80,
                render: (_: unknown, r: Row) => {
                  const a = r.left?.find_no ?? "",
                    b = r.right?.find_no ?? "";
                  return a === b || !r.left || !r.right ? b || a || "—" : `${a} → ${b}`;
                },
              },
            ]
          : []),
        {
          title: flat ? "總數量" : "數量",
          width: 150,
          align: "right" as const,
          render: (_, r) => {
            const d = r.delta ?? 0;
            const same = r.left && r.right && !r.changes.includes("qty");
            return (
              <span>
                {same ? qty(r.right) : `${qty(r.left)} → ${qty(r.right)}`}
                {!same && d !== 0 && (
                  <Typography.Text type={d > 0 ? "success" : "danger"} style={{ marginLeft: 6 }}>
                    {d > 0 ? `+${fmt(d)}` : fmt(d)}
                  </Typography.Text>
                )}
              </span>
            );
          },
        },
        {
          title: "版次",
          width: 100,
          render: (_, r) => {
            if (r.kind !== "document") return <Typography.Text type="secondary">—</Typography.Text>;
            const a = r.left?.revision,
              b = r.right?.revision;
            return r.changes.includes("revision") ? `${a ?? "—"} → ${b ?? "—"}` : (b ?? a ?? "—");
          },
        },
        {
          title: "單位",
          width: 90,
          render: (_, r) => (r.changes.includes("unit") ? `${r.left?.unit} → ${r.right?.unit}` : (r.right ?? r.left)?.unit),
        },
        { title: "變更", width: 170, render: (_, r) => <ChangeTags changes={r.changes} inner={r.inner_changes} /> },
      ]}
    />
  );
}

/** BOM 版次比較：同一組立的兩個版本，或和另一個組立比較。 */
export default function BomCompare({
  docId,
  currentVersionId,
  initialLeft,
  initialRight,
}: {
  docId: number;
  currentVersionId: number;
  initialLeft?: number;
  initialRight?: number;
}) {
  const { message } = App.useApp();
  const [versions, setVersions] = useState<Version[] | null>(null);
  const [left, setLeft] = useState<number | undefined>(initialLeft);
  const [right, setRight] = useState<number | undefined>(initialRight ?? currentVersionId);
  const [other, setOther] = useState<{ id: number; label: string } | null>(null);
  const [otherOptions, setOtherOptions] = useState<{ value: number; label: string }[]>([]);
  const [mode, setMode] = useState<"tree" | "flat">("tree");
  const [firstLevel, setFirstLevel] = useState(false);
  const [onlyChanged, setOnlyChanged] = useState(true);
  const [details, setDetails] = useState(false);
  const [data, setData] = useState<BomCompareResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [expanded, setExpanded] = useState<string[]>([]);
  const timer = useRef<ReturnType<typeof setTimeout>>();

  useEffect(() => {
    api<Version[]>(`/api/documents/${docId}/versions`)
      .then((raw) => {
        const vs = [...raw].sort((a, b) => a.id - b.id);
        setVersions([...vs].reverse());
        if (initialLeft) return;
        const cur = initialRight ?? currentVersionId;
        const idx = vs.findIndex((v) => v.id === cur);
        const before = vs.slice(0, idx < 0 ? vs.length : idx);
        const pick = [...before].reverse().find((v) => v.released_at) ?? before[before.length - 1];
        setLeft(pick?.id);
      })
      .catch((e) => message.error(e.message));
  }, [docId, currentVersionId, initialLeft, initialRight, message]);

  const query = useMemo(() => {
    if (!left || (!other && !right)) return null;
    const sp = new URLSearchParams({ left_doc: String(docId), left_version: String(left), mode, levels: firstLevel ? "1" : "0" });
    if (other) sp.set("right_doc", String(other.id));
    else if (right) sp.set("right_version", String(right));
    if (details) sp.set("details", "true");
    return sp.toString();
  }, [docId, left, right, other, mode, firstLevel, details]);

  useEffect(() => {
    if (!query) return;
    setLoading(true);
    api<BomCompareResult>(`/api/bom/compare?${query}`)
      .then((r) => {
        setData(r);
        setExpanded(keysOf(prune(r.rows, true)));
      })
      .catch((e) => message.error(e.message))
      .finally(() => setLoading(false));
  }, [query, message]);

  const searchOther = (q: string) => {
    clearTimeout(timer.current);
    timer.current = setTimeout(async () => {
      const sp = new URLSearchParams({ limit: "30", include_obsolete: "false" });
      if (q) sp.set("q", q);
      try {
        const page = await api<{ items: Doc[] }>(`/api/documents?${sp}`);
        setOtherOptions(
          page.items
            .filter((d) => d.id !== docId && (d.doc_type === "model_3d" || d.doc_type === "drawing_2d"))
            .map((d) => ({ value: d.id, label: `${d.doc_number} ${d.title}（${DOC_TYPES[d.doc_type]}）` })),
        );
      } catch {
        setOtherOptions([]);
      }
    }, 250);
  };

  const versionOptions = (versions ?? []).map((v) => ({
    value: v.id,
    label: `${versionText(v)}${v.id === currentVersionId ? "（目前）" : ""}`,
  }));
  const rows = data ? prune(data.rows, onlyChanged) : [];
  const flat = data?.mode === "flat";

  if (!versions) return <Spin />;
  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }} data-testid="bom-compare">
      <Space wrap align="center">
        <span>舊</span>
        <Select<number>
          style={{ width: 200 }}
          value={left}
          onChange={setLeft}
          options={versionOptions}
          placeholder="選擇版本"
          data-testid="bom-compare-left"
        />
        <SwapOutlined />
        <span>新</span>
        <Segmented
          value={other ? "other" : "self"}
          onChange={(v) => {
            if (v === "self") setOther(null);
            else searchOther("");
            if (v === "other" && !other) setOther({ id: 0, label: "" });
          }}
          options={[
            { value: "self", label: "同一組立" },
            { value: "other", label: "其他組立" },
          ]}
          data-testid="bom-compare-target"
        />
        {other ? (
          <Select<number>
            showSearch
            style={{ width: 340 }}
            placeholder="輸入圖號或名稱搜尋組立"
            filterOption={false}
            onSearch={searchOther}
            value={other.id || undefined}
            onChange={(v, opt) => setOther({ id: v, label: (opt as { label: string }).label })}
            options={otherOptions}
            data-testid="bom-compare-other"
          />
        ) : (
          <Select<number>
            style={{ width: 200 }}
            value={right}
            onChange={setRight}
            options={versionOptions}
            data-testid="bom-compare-right"
          />
        )}
      </Space>
      <Space wrap align="center">
        <Segmented
          value={mode}
          onChange={(v) => setMode(v as "tree" | "flat")}
          options={[
            { value: "tree", label: "結構比較" },
            { value: "flat", label: "總量比較" },
          ]}
          data-testid="bom-compare-mode"
        />
        {mode === "tree" && (
          <Checkbox checked={firstLevel} onChange={(e) => setFirstLevel(e.target.checked)} data-testid="bom-compare-first">
            只比第一階
          </Checkbox>
        )}
        <Checkbox checked={onlyChanged} onChange={(e) => setOnlyChanged(e.target.checked)} data-testid="bom-compare-only">
          只顯示有變更
        </Checkbox>
        <Checkbox checked={details} onChange={(e) => setDetails(e.target.checked)}>
          含項次與備註變更
        </Checkbox>
        <Button icon={<DownloadOutlined />} href={query ? `/api/bom/compare.xlsx?${query}` : undefined} disabled={!query}
          data-testid="bom-compare-export">
          匯出 Excel
        </Button>
      </Space>

      {!left ? (
        <Empty description="這份組立只有一個版本：可以選「其他組立」比較，或開新版次後再比較" />
      ) : other && !other.id ? (
        <Empty description="請選擇要比較的組立" />
      ) : !data ? (
        <Spin />
      ) : (
        <Spin spinning={loading}>
          <Space direction="vertical" size={12} style={{ width: "100%" }}>
            <Typography.Text type="secondary" data-testid="bom-compare-heads">
              {data.left.number}（{data.left.label}）→ {data.right.number}
              {data.same_document ? "" : ` ${data.right.title}`}（{data.right.label}）
            </Typography.Text>
            {!data.left.has_bom && !data.right.has_bom ? (
              <Alert type="info" showIcon message="兩邊都沒有 BOM" />
            ) : (
              <>
                <SummaryBar s={data.summary} flat={flat} />
                <CompareTable rows={rows} flat={flat} expanded={flat ? undefined : expanded} onExpand={setExpanded} />
              </>
            )}
            <Typography.Paragraph type="secondary" style={{ marginBottom: 0, fontSize: 12 }}>
              已發行的版本，子組立與零件以發行當時的發行版展開；未發行的版本以目前的最新發行版展開。
              {flat ? "總量比較把所有階層展開，依零件與外購件彙總總數量（不列組立本身）。" : ""}
            </Typography.Paragraph>
          </Space>
        </Spin>
      )}
    </Space>
  );
}
