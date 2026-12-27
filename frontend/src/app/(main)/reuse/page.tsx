"use client";

import { DownloadOutlined, SwapOutlined } from "@ant-design/icons";
import { App, Button, Card, Col, Empty, Input, InputNumber, Modal, Row, Segmented, Select, Space, Statistic, Table, Tabs, Tag, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import PreferenceTag from "@/components/PreferenceTag";
import ReuseThumb from "@/components/ReuseThumb";
import {
  api,
  PREFERENCE,
  REUSE_PAIR_STATUS,
  type Preference,
  type Project,
  type ReuseCandidate,
  type ReuseDecision,
  type ReusePair,
  type ReuseStats,
} from "@/lib/api";
import { projectFilterOptions } from "@/lib/projects";
import { useCurrentUser } from "@/lib/session";

const pct = (v: number | null | undefined) => (v == null ? "—" : `${Math.round(v * 1000) / 10}%`);
const KIND_LABEL = { item: "自製件", part: "外購件" } as const;

function UsesBar({ value, max }: { value: number; max: number }) {
  return (
    <div style={{ display: "grid", gridTemplateColumns: "1fr 28px", alignItems: "center", gap: 8 }}>
      <div style={{ height: 8, background: "#f0f0f0", borderRadius: 4 }}>
        <div style={{ width: `${max ? (value / max) * 100 : 0}%`, height: 8, background: "#1677ff", borderRadius: 4 }} />
      </div>
      <span style={{ textAlign: "right" }}>{value}</span>
    </div>
  );
}

function StatsTab() {
  const [s, setS] = useState<ReuseStats | null>(null);
  const { message } = App.useApp();
  useEffect(() => {
    api<ReuseStats>("/api/reuse/stats")
      .then(setS)
      .catch((e) => message.error(e.message));
  }, [message]);
  if (!s) return <Card loading />;
  const maxUses = Math.max(1, ...s.top.map((t) => t.uses));
  const dup = s.pending_duplicates.item + s.pending_duplicates.part;
  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }} data-testid="reuse-stats">
      <Row gutter={16}>
        <Col xs={12} md={5}>
          <Statistic title="自製件共用率" value={pct(s.items.shared_rate)} />
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {s.items.shared}／{s.items.total} 個料號用在 2 個以上組立
          </Typography.Text>
        </Col>
        <Col xs={12} md={5}>
          <Statistic title="只用一次的自製件" value={pct(s.items.single_rate)} />
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {s.items.single} 個；未用在 BOM {s.items.unused} 個
          </Typography.Text>
        </Col>
        <Col xs={12} md={5}>
          <Statistic title="優選件使用率" value={pct(s.preferred_rate)} />
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            BOM {s.bom_lines} 行中 {s.preferred_lines} 行是優選件
          </Typography.Text>
        </Col>
        <Col xs={12} md={4}>
          <Statistic title="含限用件的 BOM" value={s.restricted_boms.length} suffix="份" valueStyle={s.restricted_boms.length ? { color: "#cf1322" } : undefined} />
        </Col>
        <Col xs={12} md={5}>
          <Statistic title="待處理的重複候選" value={dup} suffix="對" />
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            自製件 {s.pending_duplicates.item}・外購件 {s.pending_duplicates.part}
          </Typography.Text>
        </Col>
      </Row>
      <Row gutter={16}>
        <Col xs={24} lg={13}>
          <Card size="small" title="共用次數前 20 名">
            <Table
              rowKey={(r) => `${r.kind}:${r.number}`}
              size="small"
              pagination={false}
              dataSource={s.top}
              tableLayout="fixed"
              locale={{ emptyText: "還沒有料號用在 2 個以上組立" }}
              columns={[
                { title: "類型", width: 70, render: (_, r) => KIND_LABEL[r.kind] },
                { title: "料號", width: 130, render: (_, r) => <Link href={r.link}>{r.number}</Link> },
                {
                  title: "品名",
                  ellipsis: true,
                  render: (_, r) => (
                    <span>
                      {r.name} <PreferenceTag mark={r} />
                    </span>
                  ),
                },
                { title: "上層組立", width: 150, render: (_, r) => <UsesBar value={r.uses} max={maxUses} /> },
                { title: "專案", dataIndex: "projects", width: 56, align: "right" },
              ]}
            />
          </Card>
        </Col>
        <Col xs={24} lg={11}>
          <Card size="small" title="含限用件的 BOM" data-testid="reuse-restricted-boms">
            {s.restricted_boms.length ? (
              <Table
                rowKey="document_id"
                size="small"
                pagination={false}
                dataSource={s.restricted_boms}
                columns={[
                  {
                    title: "組立",
                    width: 150,
                    render: (_, r) => (
                      <Link href={`/documents/${r.document_id}?tab=bom`}>
                        {r.number}
                      </Link>
                    ),
                  },
                  {
                    title: "限用料號",
                    render: (_, r) =>
                      r.lines.map((ln) => (
                        <div key={ln.number}>
                          {ln.number} {ln.name}
                          {ln.alt_number && <Typography.Text type="secondary">（改用 {ln.alt_number}）</Typography.Text>}
                        </div>
                      )),
                  },
                ]}
              />
            ) : (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="沒有 BOM 用到限用料號" />
            )}
          </Card>
        </Col>
      </Row>
      <Card size="small" title="依專案">
        <Table
          rowKey="project_id"
          size="small"
          pagination={false}
          dataSource={s.projects}
          columns={[
            { title: "專案", render: (_, r) => `${r.code} ${r.name}` },
            { title: "子件數", dataIndex: "child_count", width: 90, align: "right" },
            { title: "共用件", dataIndex: "shared", width: 90, align: "right" },
            { title: "共用率", width: 90, align: "right", render: (_, r) => pct(r.shared_rate) },
            { title: "優選件使用率", width: 120, align: "right", render: (_, r) => pct(r.preferred_rate) },
            {
              title: "限用件",
              dataIndex: "restricted",
              width: 90,
              align: "right",
              render: (n: number) => (n ? <Typography.Text type="danger">{n}</Typography.Text> : 0),
            },
          ]}
        />
      </Card>
    </Space>
  );
}

function UsageTab() {
  const { message } = App.useApp();
  const [rows, setRows] = useState<ReuseCandidate[] | null>(null);
  const [q, setQ] = useState("");
  const [kind, setKind] = useState<"" | "item" | "part">("");
  const [pref, setPref] = useState<"" | Preference>("");
  const [minUses, setMinUses] = useState<number | null>(null);
  const [projectId, setProjectId] = useState<number | undefined>();
  const [projects, setProjects] = useState<Project[]>([]);
  useEffect(() => {
    api<Project[]>("/api/projects")
      .then(setProjects)
      .catch(() => {});
  }, []);
  useEffect(() => {
    const sp = new URLSearchParams({ q, kind, preference: pref, min_uses: String(minUses ?? 0) });
    if (projectId) sp.set("project_id", String(projectId));
    setRows(null);
    api<ReuseCandidate[]>(`/api/reuse/usage?${sp}`)
      .then(setRows)
      .catch((e) => {
        message.error(e.message);
        setRows([]);
      });
  }, [q, kind, pref, minUses, projectId, message]);
  return (
    <>
      <Space wrap style={{ marginBottom: 12, width: "100%", justifyContent: "space-between" }}>
        <Space wrap>
          <Input.Search allowClear placeholder="料號、品名、規格、材質" style={{ width: 240 }} onSearch={setQ} />
          <Select
            style={{ width: 110 }}
            value={kind}
            onChange={setKind}
            options={[{ value: "", label: "全部類型" }, { value: "item", label: "自製件" }, { value: "part", label: "外購件" }]}
          />
          <Select
            style={{ width: 110 }}
            value={pref}
            onChange={setPref}
            options={[{ value: "", label: "全部標記" }, ...(["preferred", "restricted", "normal"] as Preference[]).map((k) => ({ value: k, label: PREFERENCE[k].label }))]}
          />
          <Select
            allowClear
            placeholder="專案"
            style={{ width: 180 }}
            value={projectId}
            onChange={setProjectId}
            options={projectFilterOptions(projects)}
          />
          <InputNumber min={0} placeholder="最少使用次數" value={minUses} onChange={setMinUses} style={{ width: 130 }} />
        </Space>
        <Button icon={<DownloadOutlined />} href="/api/reuse/stats.xlsx">
          匯出 Excel
        </Button>
      </Space>
      <Table<ReuseCandidate>
        rowKey={(r) => `${r.kind}:${r.id}`}
        size="small"
        loading={!rows}
        dataSource={rows ?? []}
        tableLayout="fixed"
        scroll={{ x: 1000 }}
        pagination={{ pageSize: 50, hideOnSinglePage: true, showTotal: (t) => `共 ${t} 筆` }}
        columns={[
          { title: "類型", width: 70, render: (_, r) => KIND_LABEL[r.kind] },
          { title: "料號", width: 140, render: (_, r) => <Link href={r.link}>{r.number}</Link> },
          { title: "品名", dataIndex: "name", width: 180, ellipsis: true },
          { title: "規格／型號", dataIndex: "spec", width: 130, ellipsis: true, render: (v: string) => v || "—" },
          { title: "材質", dataIndex: "material", width: 80, render: (v: string) => v || "—" },
          {
            title: "標記",
            width: 140,
            render: (_, r) => (
              <Space size={2} direction="vertical">
                <PreferenceTag mark={r} />
                {r.preference === "restricted" && r.alt_number && (
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    改用 {r.alt_number}
                  </Typography.Text>
                )}
              </Space>
            ),
          },
          { title: "上層組立", dataIndex: "uses", width: 90, align: "right", sorter: (a, b) => a.uses - b.uses },
          { title: "專案", dataIndex: "projects", width: 70, align: "right", sorter: (a, b) => a.projects - b.projects },
          { title: "總數量", dataIndex: "quantity", width: 80, align: "right" },
        ]}
      />
    </>
  );
}

function Side({ c, keep, suggested }: { c: ReuseCandidate; keep: boolean; suggested: boolean }) {
  return (
    <div style={{ display: "flex", gap: 10, minWidth: 0 }}>
      <ReuseThumb c={c} size={64} />
      <div style={{ minWidth: 0 }}>
        <Space size={4} wrap>
          <Link href={c.link} target="_blank" style={{ fontFamily: "monospace", fontWeight: 600 }}>
            {c.number}
          </Link>
          <PreferenceTag mark={c} />
          {suggested && <Tag color="blue">建議保留</Tag>}
          {keep && <Tag color="green">保留</Tag>}
        </Space>
        <div>{c.name}</div>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          {[c.spec, c.material, c.manufacturer].filter(Boolean).join("・") || "—"}
        </Typography.Text>
        <div style={{ fontSize: 12 }}>
          用在 {c.uses} 個組立・{c.projects} 個專案
        </div>
      </div>
    </div>
  );
}

function DuplicatesTab() {
  const user = useCurrentUser();
  const isAdmin = user.role === "admin";
  const { message, modal } = App.useApp();
  const [kind, setKind] = useState<"item" | "part">("item");
  const [pairs, setPairs] = useState<ReusePair[] | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const load = useCallback(() => {
    setPairs(null);
    api<ReusePair[]>(`/api/reuse/duplicates?kind=${kind}`)
      .then(setPairs)
      .catch((e) => {
        message.error(e.message);
        setPairs([]);
      });
  }, [kind, message]);
  useEffect(load, [load]);

  async function decide(p: ReusePair, status: "merged" | "dismissed", keep?: ReuseCandidate) {
    try {
      const r = await api<{ where_used: { id: number; number: string; title: string }[] }>("/api/reuse/duplicates/decide", {
        method: "POST",
        json: { kind: p.kind, a_id: p.a.id, b_id: p.b.id, status, keep_id: keep?.id ?? null, note: notes[p.key] ?? "" },
      });
      if (status === "merged" && keep) {
        const drop = keep.id === p.a.id ? p.b : p.a;
        modal.info({
          title: `已合併：保留 ${keep.number}，${drop.number} 改為限用`,
          content: r.where_used.length ? (
            <div>
              <p>下列組立的 BOM 還用 {drop.number}，請走變更流程改成 {keep.number}：</p>
              <ul>
                {r.where_used.map((d) => (
                  <li key={d.id}>
                    <Link href={`/documents/${d.id}?tab=bom`} target="_blank">
                      {d.number}
                    </Link>{" "}
                    {d.title}
                  </li>
                ))}
              </ul>
            </div>
          ) : (
            `${drop.number} 目前沒有用在任何 BOM。`
          ),
        });
      } else {
        message.success("已標記為不是重複");
      }
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  return (
    <>
      <Space style={{ marginBottom: 12 }} wrap>
        <Segmented<"item" | "part">
          value={kind}
          onChange={setKind}
          options={[
            { value: "item", label: "自製件" },
            { value: "part", label: "外購件" },
          ]}
          data-testid="dup-kind"
        />
        <Typography.Text type="secondary">
          {kind === "item" ? "同材質（或同類別）、名稱與尺寸相近、3D 外形相似的料號" : "同分類規格相同，或型號相同的外購件"}
        </Typography.Text>
      </Space>
      {pairs === null ? (
        <Card loading />
      ) : pairs.length === 0 ? (
        <Empty description="沒有待處理的重複候選" />
      ) : (
        <Space direction="vertical" style={{ width: "100%" }} size={12}>
          {pairs.map((p, i) => (
            <Card size="small" key={p.key} data-testid={`dup-${i}`}>
              <Row gutter={12} align="middle" wrap={false}>
                <Col flex="1 1 0" style={{ minWidth: 0 }}>
                  <Side c={p.a} keep={false} suggested={p.suggest_keep === "a"} />
                </Col>
                <Col flex="160px" style={{ textAlign: "center" }}>
                  <SwapOutlined style={{ color: "#8c8c8c" }} />
                  <div style={{ fontWeight: 600 }}>相似 {Math.round(p.score * 100)}%</div>
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    {p.reasons.join("・")}
                  </Typography.Text>
                </Col>
                <Col flex="1 1 0" style={{ minWidth: 0 }}>
                  <Side c={p.b} keep={false} suggested={p.suggest_keep === "b"} />
                </Col>
              </Row>
              {isAdmin && (
                <Space wrap style={{ marginTop: 10, width: "100%", justifyContent: "flex-end" }}>
                  <Input
                    placeholder="備註（選填）"
                    style={{ width: 220 }}
                    value={notes[p.key] ?? ""}
                    onChange={(e) => setNotes((n) => ({ ...n, [p.key]: e.target.value }))}
                  />
                  <Button onClick={() => decide(p, "merged", p.a)} data-testid={`dup-keep-a-${i}`}>
                    合併（保留左邊）
                  </Button>
                  <Button onClick={() => decide(p, "merged", p.b)} data-testid={`dup-keep-b-${i}`}>
                    合併（保留右邊）
                  </Button>
                  <Button type="text" onClick={() => decide(p, "dismissed")} data-testid={`dup-dismiss-${i}`}>
                    不是重複
                  </Button>
                </Space>
              )}
            </Card>
          ))}
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            合併只把不保留的料號標成限用並指向保留的料號；BOM 不會自動替換，請依列出的組立走變更流程修改。
          </Typography.Text>
        </Space>
      )}
    </>
  );
}

function DecisionsTab() {
  const user = useCurrentUser();
  const { message } = App.useApp();
  const [rows, setRows] = useState<ReuseDecision[] | null>(null);
  const load = useCallback(() => {
    api<ReuseDecision[]>("/api/reuse/decisions")
      .then(setRows)
      .catch((e) => message.error(e.message));
  }, [message]);
  useEffect(load, [load]);
  const brief = (b: ReuseDecision["a"]) => (b ? <Link href={b.link || "#"}>{b.number}</Link> : "—");
  return (
    <Table<ReuseDecision>
      rowKey="id"
      size="small"
      loading={!rows}
      dataSource={rows ?? []}
      locale={{ emptyText: "還沒有處理紀錄" }}
      columns={[
        { title: "時間", width: 140, render: (_, r) => dayjs(r.decided_at).format("YYYY-MM-DD HH:mm") },
        { title: "類型", width: 70, render: (_, r) => KIND_LABEL[r.kind] },
        {
          title: "料號",
          render: (_, r) => (
            <Space>
              {brief(r.a)}
              <span>／</span>
              {brief(r.b)}
            </Space>
          ),
        },
        { title: "處理", width: 100, render: (_, r) => <Tag color={REUSE_PAIR_STATUS[r.status].color}>{REUSE_PAIR_STATUS[r.status].label}</Tag> },
        { title: "保留", width: 140, render: (_, r) => (r.keep ? r.keep.number : "—") },
        { title: "備註", dataIndex: "note", render: (v: string) => v || "—" },
        { title: "處理人", width: 100, render: (_, r) => r.decided_by.display_name },
        ...(user.role === "admin"
          ? [
              {
                title: "",
                width: 80,
                render: (_: unknown, r: ReuseDecision) => (
                  <Button
                    type="link"
                    size="small"
                    onClick={() =>
                      Modal.confirm({
                        title: "復原這筆處理？",
                        content: "這一對會回到重複候選清單；已設定的限用標記不會自動還原，要在料號頁另外修改。",
                        onOk: async () => {
                          await api(`/api/reuse/decisions/${r.id}`, { method: "DELETE" });
                          message.success("已復原");
                          load();
                        },
                      })
                    }
                  >
                    復原
                  </Button>
                ),
              },
            ]
          : []),
      ]}
    />
  );
}

function ReusePage() {
  const search = useSearchParams();
  const router = useRouter();
  const tab = search.get("tab") || "stats";
  return (
    <Card title="標準件與共用件">
      <Typography.Paragraph type="secondary">
        統計料號用在幾個組立、哪些是共用件，並列出可能重複、可以合併的料號。管理員可以在料號主檔或外購件頁把料號標成「優選」（公司標準、常用件）或「限用」（新設計不要用）；新增料號、申請圖號與
        BOM 加料時會優先推薦優選件與常用件。
      </Typography.Paragraph>
      <Tabs
        activeKey={tab}
        onChange={(k) => router.replace(`/reuse?tab=${k}`)}
        items={[
          { key: "stats", label: "統計", children: tab === "stats" ? <StatsTab /> : null },
          { key: "usage", label: "料號使用", children: tab === "usage" ? <UsageTab /> : null },
          { key: "duplicates", label: "重複候選", children: tab === "duplicates" ? <DuplicatesTab /> : null },
          { key: "decisions", label: "已處理", children: tab === "decisions" ? <DecisionsTab /> : null },
        ]}
      />
    </Card>
  );
}

export default function Page() {
  return (
    <Suspense>
      <ReusePage />
    </Suspense>
  );
}
