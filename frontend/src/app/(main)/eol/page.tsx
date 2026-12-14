"use client";

import { DownloadOutlined } from "@ant-design/icons";
import { App, Button, Card, Col, Input, Row, Select, Space, Statistic, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import LifecycleTag from "@/components/LifecycleTag";
import { DaysLeft } from "@/components/PartLifecycleCard";
import { api, EOL_CASE_STATUS, LIFECYCLE, type EolCase, type EolCaseStatus, type EolOverview, type Lifecycle } from "@/lib/api";

function EolInner() {
  const { message } = App.useApp();
  const router = useRouter();
  const sp = useSearchParams();
  const [ov, setOv] = useState<EolOverview | null>(null);
  const [rows, setRows] = useState<EolCase[]>([]);
  const [loading, setLoading] = useState(false);
  const [q, setQ] = useState(sp.get("q") ?? "");
  const [status, setStatus] = useState<string | undefined>(sp.get("status") ?? "active");
  const [lifecycle, setLifecycle] = useState<Lifecycle | undefined>((sp.get("lifecycle") as Lifecycle) ?? undefined);

  const load = useCallback(async () => {
    setLoading(true);
    const p = new URLSearchParams();
    if (q.trim()) p.set("q", q.trim());
    if (status) p.set("status", status);
    if (lifecycle) p.set("lifecycle", lifecycle);
    try {
      const [o, r] = await Promise.all([api<EolOverview>("/api/eol/overview"), api<EolCase[]>(`/api/eol-cases?${p}`)]);
      setOv(o);
      setRows(r);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [q, status, lifecycle, message]);

  useEffect(() => {
    load();
  }, [load]);

  const count = (k: Lifecycle) => ov?.lifecycle.find((x) => x.key === k)?.count ?? 0;

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card
        title="停產管理"
        extra={
          <Button icon={<DownloadOutlined />} href="/api/eol/export.xlsx">
            匯出停產料號
          </Button>
        }
      >
        <Typography.Paragraph type="secondary">
          外購件收到停產通知時，在外購件頁把生命週期改成「即將停產」並填最後採購日；有 BOM 用到的料號會自動開處理案，這裡追蹤決定、ECN 與最後採購日倒數。
        </Typography.Paragraph>
        <Row gutter={[16, 16]}>
          {(["active", "nrnd", "eol", "obsolete"] as Lifecycle[]).map((k) => (
            <Col xs={12} md={8} xl={4} key={k}>
              <Card size="small">
                <Statistic title={LIFECYCLE[k].label} value={count(k)} suffix="項" />
              </Card>
            </Col>
          ))}
          <Col xs={12} md={8} xl={4}>
            <Card size="small">
              <Statistic title="未結案處理案" value={ov?.open_cases ?? 0} data-testid="eol-open-count" />
            </Card>
          </Col>
          <Col xs={12} md={8} xl={4}>
            <Card size="small">
              <Statistic
                title="30 天內到期／逾期"
                value={`${ov?.due_30 ?? 0} / ${ov?.overdue ?? 0}`}
                valueStyle={{ color: (ov?.overdue ?? 0) > 0 ? "#cf1322" : (ov?.due_30 ?? 0) > 0 ? "#d46b08" : undefined }}
              />
            </Card>
          </Col>
        </Row>
      </Card>

      <Card title="停產處理案">
        <Space wrap style={{ marginBottom: 12 }}>
          <Input.Search placeholder="料號、品名、處理案號" allowClear defaultValue={q} style={{ width: 260 }} onSearch={setQ} />
          <Select
            style={{ width: 140 }}
            value={status}
            allowClear
            placeholder="狀態"
            onChange={setStatus}
            data-testid="eol-status"
            options={[
              { value: "active", label: "未結案" },
              ...(Object.keys(EOL_CASE_STATUS) as EolCaseStatus[]).map((k) => ({ value: k, label: EOL_CASE_STATUS[k].label })),
            ]}
          />
          <Select<Lifecycle>
            style={{ width: 140 }}
            value={lifecycle}
            allowClear
            placeholder="生命週期"
            onChange={setLifecycle}
            options={(["nrnd", "eol", "obsolete", "active"] as Lifecycle[]).map((k) => ({ value: k, label: LIFECYCLE[k].label }))}
          />
        </Space>
        <Table<EolCase>
          rowKey="id"
          size="small"
          loading={loading}
          dataSource={rows}
          pagination={{ pageSize: 50, hideOnSinglePage: true }}
          onRow={(c) => ({ onClick: () => router.push(`/eol/${c.id}`), style: { cursor: "pointer" }, "data-testid": `eol-row-${c.number}` } as never)}
          columns={[
            {
              title: "處理案",
              width: 110,
              render: (_, c) => (
                <Link href={`/eol/${c.id}`} onClick={(e) => e.stopPropagation()}>
                  {c.number}
                </Link>
              ),
            },
            {
              title: "料號",
              render: (_, c) => (
                <span>
                  {c.part.part_number} {c.part.name} <LifecycleTag lifecycle={c.part.lifecycle} />
                  {c.part_restored && <Tag>料號已恢復</Tag>}
                </span>
              ),
            },
            {
              title: "最後採購日",
              width: 190,
              render: (_, c) =>
                c.due_date ? (
                  <span>
                    {c.due_date} <DaysLeft days={c.days_left} testid={`eol-days-${c.number}`} />
                  </span>
                ) : (
                  "—"
                ),
            },
            { title: "影響組立", width: 80, align: "right", render: (_, c) => c.counts.assemblies },
            {
              title: "出貨機台",
              width: 90,
              align: "right",
              render: (_, c) => <span data-testid={`eol-machines-${c.number}`}>{c.counts.machines}</span>,
            },
            { title: "負責人", width: 90, render: (_, c) => c.owner?.display_name ?? "—" },
            {
              title: "決定",
              width: 140,
              render: (_, c) => (c.decision_label ? `${c.decision_label}${c.alt_part ? ` ${c.alt_part.part_number}` : ""}` : "—"),
            },
            { title: "ECN", width: 110, render: (_, c) => c.ecns.map((e) => e.number).join("、") || "—" },
            {
              title: "狀態",
              width: 90,
              render: (_, c) => <Tag color={EOL_CASE_STATUS[c.status].color}>{EOL_CASE_STATUS[c.status].label}</Tag>,
            },
          ]}
        />
      </Card>

      {ov && ov.top.length > 0 && (
        <Card title="影響最大的停產風險料號">
          <Table
            rowKey="id"
            size="small"
            pagination={false}
            dataSource={ov.top}
            columns={[
              {
                title: "料號",
                render: (_, p) => (
                  <span>
                    <Link href={`/parts/${p.id}`}>{p.part_number}</Link> {p.name} <LifecycleTag lifecycle={p.lifecycle} />
                  </span>
                ),
              },
              { title: "最後採購日", width: 110, render: (_, p) => p.last_buy_date ?? "—" },
              { title: "組立", width: 70, align: "right", dataIndex: "assemblies" },
              { title: "機種", width: 70, align: "right", dataIndex: "tops" },
              { title: "出貨機台", width: 80, align: "right", dataIndex: "machines" },
              { title: "機台用量", width: 80, align: "right", dataIndex: "machine_quantity" },
              { title: "建議改用", width: 140, render: (_, p) => p.suggest || "—" },
            ]}
          />
        </Card>
      )}
    </Space>
  );
}

export default function EolPage() {
  return (
    <Suspense>
      <EolInner />
    </Suspense>
  );
}
