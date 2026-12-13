"use client";

import { DownloadOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Checkbox, Input, Select, Space, Table, Tag, Tooltip, Typography } from "antd";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import NewDocumentModal from "@/components/NewDocumentModal";
import {
  api,
  CALC_KINDS,
  DOC_STATES,
  type CalcKind,
  type CalcRow,
  type CalcSettings,
  type Category,
  type Project,
} from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

const STATUS_FILTERS = [
  { value: "", label: "全部" },
  { value: "pending", label: "有待確認" },
  { value: "ng", label: "有 NG" },
];

export default function CalcsPage() {
  const user = useCurrentUser();
  const router = useRouter();
  const { message } = App.useApp();
  const [rows, setRows] = useState<CalcRow[] | null>(null);
  const [cfg, setCfg] = useState<CalcSettings | null>(null);
  const [q, setQ] = useState("");
  const [kind, setKind] = useState<CalcKind | "">("");
  const [status, setStatus] = useState("");
  const [mine, setMine] = useState(false);
  const [creating, setCreating] = useState(false);
  const [projects, setProjects] = useState<Project[]>([]);
  const [categories, setCategories] = useState<Category[]>([]);

  const query = useMemo(() => {
    const sp = new URLSearchParams();
    if (q.trim()) sp.set("q", q.trim());
    if (kind) sp.set("kind", kind);
    if (status) sp.set("status", status);
    if (mine) sp.set("mine", "true");
    return sp.toString();
  }, [q, kind, status, mine]);

  const load = useCallback(() => {
    setRows(null);
    api<{ items: CalcRow[]; config: CalcSettings }>(`/api/calcs?${query}`)
      .then((r) => {
        setRows(r.items);
        setCfg(r.config);
      })
      .catch((e) => {
        message.error(e.message);
        setRows([]);
      });
  }, [query, message]);
  useEffect(load, [load]);

  const openCreate = () => {
    if (!projects.length) api<Project[]>("/api/projects").then(setProjects).catch(() => undefined);
    if (!categories.length) api<Category[]>("/api/categories").then(setCategories).catch(() => undefined);
    setCreating(true);
  };

  const pendingTotal = (rows ?? []).reduce((n, r) => n + r.pending_count, 0);

  return (
    <Card
      title="設計計算書"
      extra={
        <Space>
          <Button icon={<DownloadOutlined />} href={`/api/calcs/export.xlsx?${query}`} data-testid="calc-export">
            匯出 Excel
          </Button>
          {canEdit(user) && (
            <Button type="primary" icon={<PlusOutlined />} onClick={openCreate} data-testid="calc-new">
              新增計算書
            </Button>
          )}
        </Space>
      }
    >
      <Typography.Paragraph type="secondary">
        強度、軸承壽命、馬達選型等計算書。關聯的零件或組立改版後要重新確認計算是否仍適用
        {cfg && cfg.enabled ? `；目前送審時${cfg.on_submit === "block" ? "擋下" : cfg.on_submit === "warn" ? "提醒" : "不檢查"}待確認的計算書。` : "。"}
      </Typography.Paragraph>
      <Space wrap style={{ marginBottom: 12 }}>
        <Input.Search
          allowClear
          placeholder="編號、名稱、說明"
          style={{ width: 240 }}
          onSearch={setQ}
          data-testid="calc-search"
        />
        <Select<CalcKind | "">
          style={{ width: 140 }}
          value={kind}
          onChange={setKind}
          data-testid="calc-filter-kind"
          options={[{ value: "", label: "全部類別" }, ...Object.entries(CALC_KINDS).map(([value, label]) => ({ value: value as CalcKind, label }))]}
        />
        <Select style={{ width: 130 }} value={status} onChange={setStatus} options={STATUS_FILTERS} data-testid="calc-filter-status" />
        <Checkbox checked={mine} onChange={(e) => setMine(e.target.checked)}>
          我建立的
        </Checkbox>
        {pendingTotal > 0 && <Tag color="orange">共 {pendingTotal} 項待確認</Tag>}
      </Space>
      <Table<CalcRow>
        rowKey="id"
        size="small"
        loading={rows === null}
        dataSource={rows ?? []}
        pagination={{ pageSize: 30, hideOnSinglePage: true }}
        columns={[
          {
            title: "編號",
            width: 150,
            render: (_, r) => <Link href={`/documents/${r.id}?tab=calc`}>{r.full_number}</Link>,
          },
          {
            title: "名稱",
            render: (_, r) => (
              <div>
                <div>{r.title}</div>
                {r.summary && (
                  <Typography.Text type="secondary" style={{ fontSize: 12 }} ellipsis={{ tooltip: r.summary }}>
                    {r.summary}
                  </Typography.Text>
                )}
              </div>
            ),
          },
          { title: "類別", dataIndex: "kind_label", width: 90 },
          {
            title: "版次",
            width: 120,
            render: (_, r) => (
              <Space size={4}>
                <span>{r.revision}</span>
                <Tag color={DOC_STATES[r.state].color}>{DOC_STATES[r.state].label}</Tag>
              </Space>
            ),
          },
          {
            title: "NG",
            width: 70,
            align: "center",
            render: (_, r) => {
              if (!r.ng_count) return <Typography.Text type="secondary">0</Typography.Text>;
              const names = r.results.filter((x) => x.ok === false).map((x) => x.name).join("、");
              return (
                <Tooltip title={names}>
                  <Tag color="red">{r.ng_count}</Tag>
                </Tooltip>
              );
            },
          },
          {
            title: "最小安全係數",
            width: 110,
            align: "right",
            render: (_, r) => (r.min_safety === null ? "—" : r.min_safety.toLocaleString("zh-TW", { maximumFractionDigits: 3 })),
          },
          {
            title: "關聯",
            width: 70,
            align: "center",
            render: (_, r) =>
              r.link_count ? <Tooltip title={r.targets.join("、")}>{r.link_count}</Tooltip> : <Typography.Text type="secondary">0</Typography.Text>,
          },
          {
            title: "待確認",
            width: 80,
            align: "center",
            render: (_, r) =>
              r.pending_count ? <Tag color="orange">{r.pending_count}</Tag> : <Typography.Text type="secondary">0</Typography.Text>,
          },
          { title: "建立人", dataIndex: "owner", width: 100 },
        ]}
      />
      <NewDocumentModal
        open={creating}
        defaultType="calculation"
        projects={projects}
        categories={categories}
        onClose={() => setCreating(false)}
        onCreated={(doc) => {
          setCreating(false);
          router.push(`/documents/${doc.id}?tab=calc`);
        }}
      />
    </Card>
  );
}
