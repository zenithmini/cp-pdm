"use client";

import { DownloadOutlined, PlusOutlined, WarningOutlined } from "@ant-design/icons";
import { Alert, Badge, Button, Empty, Segmented, Space, Statistic, Table, Tabs, Tag, Typography } from "antd";
import type { ColumnsType } from "antd/es/table";
import dayjs from "dayjs";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import {
  DOC_STATES,
  DOC_TYPES,
  type ImpactCategory,
  type ImpactDiff,
  type ImpactResult,
  type ImpactSuggestion,
  REQ_VERIFY,
} from "@/lib/api";

type Marked<T> = T & { _diff?: "added" | "removed" };

function mark<T extends { key: string }>(rows: T[], cat: ImpactCategory, diff: ImpactDiff | null | undefined): Marked<T>[] {
  if (!diff) return rows;
  const added = new Set(diff[cat]?.added ?? []);
  const out: Marked<T>[] = rows.map((r) => (added.has(r.key) ? { ...r, _diff: "added" } : r));
  for (const r of (diff[cat]?.removed ?? []) as unknown as T[]) out.push({ ...r, _diff: "removed" });
  return out;
}

function diffColumn<T>(on: boolean): ColumnsType<Marked<T>> {
  if (!on) return [];
  return [
    {
      title: "差異",
      width: 80,
      render: (_, r) =>
        r._diff === "added" ? <Tag color="green">新增</Tag> : r._diff === "removed" ? <Tag>已移除</Tag> : null,
    },
  ];
}

const srcCol = {
  title: "變更文件",
  width: 150,
  render: (_: unknown, r: { source_id: number; source_number: string }) => <Link href={`/documents/${r.source_id}`}>{r.source_number}</Link>,
};

function StateTag({ state }: { state: keyof typeof DOC_STATES }) {
  const s = DOC_STATES[state];
  return s ? <Tag color={s.color}>{s.label}</Tag> : null;
}

interface Props {
  live: ImpactResult;
  frozen?: ImpactResult | null;
  frozenAt?: string | null;
  diff?: ImpactDiff | null;
  /** 可勾選建議文件加入（ECR 草稿）；existing 是已在清單中的文件 */
  onAddDocs?: (ids: number[]) => Promise<void> | void;
  exportHref?: (frozen: boolean) => string;
}

/** 變更影響：建議一起改、上層組立、發圖紀錄、交付項目、料號／外購件、進行中的工作。 */
export default function ImpactPanel({ live, frozen, frozenAt, diff, onAddDocs, exportHref }: Props) {
  const [mode, setMode] = useState<"frozen" | "live">(frozen ? "frozen" : "live");
  const r = mode === "frozen" && frozen ? frozen : live;
  const d = mode === "live" ? diff : null;
  const showDiff = !!d;
  const [picked, setPicked] = useState<number[]>([]);
  const [adding, setAdding] = useState(false);

  useEffect(() => {
    setPicked(live.suggestions.filter((s) => s.suggest).map((s) => s.id));
  }, [live]);

  const suggestions = useMemo(() => mark(r.suggestions, "suggestions", d), [r, d]);
  const parents = useMemo(() => mark(r.parents, "parents", d), [r, d]);
  const trans = useMemo(() => mark(r.transmittals, "transmittals", d), [r, d]);
  const delivs = useMemo(() => mark(r.deliverables, "deliverables", d), [r, d]);
  const warnings = useMemo(() => mark(r.warnings, "warnings", d), [r, d]);
  const stacks = useMemo(() => mark(r.stacks ?? [], "stacks", d), [r, d]);
  const fmeas = useMemo(() => mark(r.fmeas ?? [], "fmeas", d), [r, d]);
  const reqs = useMemo(() => mark(r.requirements ?? [], "requirements", d), [r, d]);
  const others = useMemo(
    () => [
      ...mark(r.items, "items", d).map((x) => ({ ...x, kind: "料號", code: x.number, label: x.status_label, href: `/items?q=${x.number}` })),
      ...mark(r.parts, "parts", d).map((x) => ({ ...x, kind: "外購件", code: x.part_number, label: x.role_label, note: "", href: `/parts/${x.id}` })),
    ],
    [r, d],
  );
  const s = r.summary;
  const count = (n: number, added?: string[]) => (
    <Badge count={n} showZero color={added && added.length ? "green" : "#bfbfbf"} size="small" style={{ marginLeft: 4 }} />
  );

  async function add() {
    if (!onAddDocs) return;
    setAdding(true);
    try {
      await onAddDocs(picked);
    } finally {
      setAdding(false);
    }
  }

  const sugCols: ColumnsType<Marked<ImpactSuggestion>> = [
    ...diffColumn<ImpactSuggestion>(showDiff),
    { title: "圖號", render: (_, x) => <Link href={`/documents/${x.id}`}>{x.number}</Link> },
    { title: "品名", dataIndex: "title" },
    { title: "類型", width: 90, render: (_, x) => DOC_TYPES[x.doc_type] },
    { title: "狀態", width: 90, render: (_, x) => <StateTag state={x.state} /> },
    {
      title: "原因",
      render: (_, x) => (
        <Space size={4}>
          <Tag color={x.kind === "companion" ? "blue" : "default"}>{x.kind === "companion" ? "同圖號" : "上層組立"}</Tag>
          {x.reason}
        </Space>
      ),
    },
  ];

  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }} data-testid="impact-panel">
      <Space wrap style={{ justifyContent: "space-between", width: "100%" }}>
        <Space wrap size={32}>
          <Statistic title="建議一起改" value={s.suggestions} />
          <Statistic title="上層組立" value={s.parents} suffix={s.top_assemblies ? <small>（頂層 {s.top_assemblies}）</small> : null} />
          <Statistic title="收件單位" value={s.recipients} suffix={s.transmittals ? <small>（{s.transmittals} 張發圖單）</small> : null} />
          <Statistic title="專案" value={s.projects} />
          <Statistic title="警示" value={s.warnings} valueStyle={s.warnings ? { color: "#d46b08" } : undefined} />
        </Space>
        <Space wrap>
          {frozen && (
            <Segmented
              data-testid="impact-mode"
              value={mode}
              onChange={(v) => setMode(v as "frozen" | "live")}
              options={[
                { value: "frozen", label: `送審時${frozenAt ? `（${dayjs(frozenAt).format("MM-DD HH:mm")}）` : ""}` },
                { value: "live", label: "目前" },
              ]}
            />
          )}
          {exportHref && (
            <Button icon={<DownloadOutlined />} href={exportHref(mode === "frozen" && !!frozen)}>
              匯出 Excel
            </Button>
          )}
        </Space>
      </Space>
      {mode === "frozen" && frozen && diff?.changed && (
        <Alert type="info" showIcon message="送審之後影響範圍有變動，切換到「目前」可以看到新增與移除的項目。" />
      )}
      {mode === "live" && diff && !diff.changed && <Alert type="success" showIcon message="和送審時相比沒有變動。" />}
      {warnings.length > 0 && (
        <Alert
          type="warning"
          icon={<WarningOutlined />}
          showIcon
          message="進行中的工作"
          description={
            <ul style={{ margin: 0, paddingLeft: 18 }} data-testid="impact-warnings">
              {warnings.map((w) => (
                <li key={w.key} style={w._diff === "removed" ? { textDecoration: "line-through", color: "#999" } : undefined}>
                  <Tag>{w.label}</Tag>
                  {w.source_number}：{w.link ? <Link href={w.link}>{w.text}</Link> : w.text}
                  {w._diff === "added" && (
                    <Tag color="green" style={{ marginLeft: 6 }}>
                      新增
                    </Tag>
                  )}
                </li>
              ))}
            </ul>
          }
        />
      )}
      <Tabs
        items={[
          {
            key: "suggestions",
            label: <span>建議一起改{count(suggestions.length, d?.suggestions.added)}</span>,
            children: suggestions.length ? (
              <Space direction="vertical" style={{ width: "100%" }}>
                {onAddDocs && mode === "live" && (
                  <Space>
                    <Button type="primary" icon={<PlusOutlined />} disabled={!picked.length} loading={adding} onClick={add}>
                      加入受影響文件（{picked.length}）
                    </Button>
                    <Typography.Text type="secondary">同圖號的 3D／2D 預設勾選；上層組立請依變更內容判斷是否要一起改。</Typography.Text>
                  </Space>
                )}
                <Table
                  rowKey="key"
                  size="small"
                  pagination={false}
                  dataSource={suggestions}
                  columns={sugCols}
                  rowSelection={
                    onAddDocs && mode === "live"
                      ? {
                          selectedRowKeys: picked.map((i) => `s${i}`),
                          getCheckboxProps: (x) => ({ disabled: x._diff === "removed" || x.state === "obsolete" }),
                          onChange: (_, rows) => setPicked(rows.map((x) => x.id)),
                        }
                      : undefined
                  }
                />
              </Space>
            ) : (
              <Empty description="沒有同圖號文件或上層組立" />
            ),
          },
          {
            key: "parents",
            label: <span>上層組立{count(parents.length, d?.parents.added)}</span>,
            children: (
              <Table
                rowKey="key"
                size="small"
                pagination={false}
                dataSource={parents}
                locale={{ emptyText: "沒有組立的 BOM 用到這些文件" }}
                columns={[
                  ...diffColumn<(typeof parents)[number]>(showDiff),
                  srcCol,
                  {
                    title: "組立",
                    render: (_, x) => (
                      <Space size={4}>
                        <Link href={`/documents/${x.id}`}>{x.number}</Link>
                        {x.top && <Tag color="purple">頂層</Tag>}
                        {x.cycle && <Tag color="red">循環參照</Tag>}
                      </Space>
                    ),
                  },
                  { title: "名稱", dataIndex: "title" },
                  { title: "階層", width: 70, render: (_, x) => `第 ${x.level} 層` },
                  { title: "路徑", render: (_, x) => <Typography.Text type="secondary">{x.path.join(" › ")}</Typography.Text> },
                  { title: "用量", width: 90, render: (_, x) => `${x.quantity} ${x.unit}` },
                  { title: "狀態", width: 90, render: (_, x) => <StateTag state={x.state} /> },
                ]}
              />
            ),
          },
          {
            key: "transmittals",
            label: <span>發圖紀錄{count(trans.length, d?.transmittals.added)}</span>,
            children: (
              <Table
                rowKey="key"
                size="small"
                pagination={false}
                dataSource={trans}
                locale={{ emptyText: "沒有發給外部單位的紀錄" }}
                columns={[
                  ...diffColumn<(typeof trans)[number]>(showDiff),
                  srcCol,
                  { title: "發圖單", render: (_, x) => <Link href={`/transmittals/${x.transmittal_id}`}>{x.number}</Link> },
                  { title: "收件單位", dataIndex: "recipient_name" },
                  { title: "目的", dataIndex: "purpose_label", width: 110 },
                  { title: "發出版次", dataIndex: "revision", width: 90 },
                  { title: "發出日", dataIndex: "issued_on", width: 110 },
                  { title: "回覆", width: 70, render: (_, x) => x.reply_code || "—" },
                ]}
              />
            ),
          },
          {
            key: "deliverables",
            label: <span>交付項目{count(delivs.length, d?.deliverables.added)}</span>,
            children: (
              <Table
                rowKey="key"
                size="small"
                pagination={false}
                dataSource={delivs}
                locale={{ emptyText: "沒有專案交付項目連到這些文件" }}
                columns={[
                  ...diffColumn<(typeof delivs)[number]>(showDiff),
                  srcCol,
                  { title: "專案", render: (_, x) => <Link href={`/projects/${x.project_id}?tab=deliverables`}>{x.project}</Link> },
                  { title: "階段", dataIndex: "milestone", width: 120 },
                  { title: "交付項目", dataIndex: "title" },
                  { title: "到期日", width: 110, render: (_, x) => (x.waived ? "不需交付" : x.due_date || "—") },
                ]}
              />
            ),
          },
          {
            key: "stacks",
            label: <span>公差分析{count(new Set(stacks.map((x) => x.id)).size, d?.stacks?.added)}</span>,
            children: (
              <Table
                rowKey="key"
                size="small"
                pagination={false}
                dataSource={stacks}
                locale={{ emptyText: "沒有公差分析用到這些文件" }}
                columns={[
                  ...diffColumn<(typeof stacks)[number]>(showDiff),
                  srcCol,
                  { title: "分析", width: 110, render: (_, x) => <Link href={`/tolerance-stacks/${x.id}`}>{x.number}</Link> },
                  { title: "標題", dataIndex: "title" },
                  { title: "關係", dataIndex: "role_label", width: 110 },
                  { title: "狀態", dataIndex: "status_label", width: 90 },
                  { title: "判定", dataIndex: "result_label", width: 90, render: (v: string) => v || "—" },
                ]}
              />
            ),
          },
          {
            key: "fmeas",
            label: <span>DFMEA{count(new Set(fmeas.map((x) => x.id)).size, d?.fmeas?.added)}</span>,
            children: (
              <Table
                rowKey="key"
                size="small"
                pagination={false}
                dataSource={fmeas}
                locale={{ emptyText: "沒有 DFMEA 用到這些文件" }}
                columns={[
                  ...diffColumn<(typeof fmeas)[number]>(showDiff),
                  srcCol,
                  { title: "分析", width: 110, render: (_, x) => <Link href={`/fmeas/${x.id}`}>{x.number}</Link> },
                  { title: "標題", dataIndex: "title" },
                  { title: "關係", dataIndex: "role_label", width: 120 },
                  { title: "狀態", dataIndex: "status_label", width: 150 },
                  { title: "AP 高／未結案", width: 120, render: (_, x) => `${x.h}／${x.open_h}` },
                ]}
              />
            ),
          },
          {
            key: "requirements",
            label: <span>需求{count(new Set(reqs.map((x) => x.id)).size, d?.requirements?.added)}</span>,
            children: (
              <Table
                rowKey="key"
                size="small"
                pagination={false}
                dataSource={reqs}
                locale={{ emptyText: "沒有需求關聯到這些文件" }}
                data-testid="impact-requirements"
                columns={[
                  ...diffColumn<(typeof reqs)[number]>(showDiff),
                  srcCol,
                  { title: "需求", width: 110, render: (_, x) => <Link href={`/requirements/${x.id}`}>{x.number}</Link> },
                  { title: "條號", dataIndex: "code", width: 70 },
                  { title: "標題", dataIndex: "title" },
                  { title: "目標", dataIndex: "target_text", width: 130 },
                  { title: "關聯方式", dataIndex: "via", width: 160 },
                  { title: "驗證", width: 90, render: (_, x) => <Tag color={REQ_VERIFY[x.verify].color}>{x.verify_label}</Tag> },
                ]}
              />
            ),
          },
          {
            key: "others",
            label: <span>料號／外購件{count(others.length)}</span>,
            children: (
              <Table
                rowKey="key"
                size="small"
                pagination={false}
                dataSource={others}
                locale={{ emptyText: "沒有料號或外購件連到這些文件" }}
                columns={[
                  ...diffColumn<(typeof others)[number]>(showDiff),
                  srcCol,
                  { title: "種類", dataIndex: "kind", width: 80 },
                  { title: "編號", render: (_, x) => <Link href={x.href}>{x.code}</Link> },
                  { title: "名稱", dataIndex: "name" },
                  { title: "狀態／關係", dataIndex: "label", width: 120 },
                  { title: "說明", dataIndex: "note" },
                ]}
              />
            ),
          },
        ]}
      />
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        {mode === "frozen" && frozen ? "送審時凍結的清單" : "目前資料計算"}・上層組立只看各組立最新版的 BOM
      </Typography.Text>
    </Space>
  );
}
