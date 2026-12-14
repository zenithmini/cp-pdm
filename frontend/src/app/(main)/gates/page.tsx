"use client";

import { App, Card, InputNumber, Radio, Segmented, Space, Switch, Table, Tabs, Tag, Typography } from "antd";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import GateTemplateEditor from "@/components/GateTemplateEditor";
import { GateLightTag } from "@/components/ProjectGates";
import { api, GATE_STATUS_COLOR, type GateConfig, type GateOverview, type GateOverviewCell } from "@/lib/api";
import { useCurrentUser } from "@/lib/session";

function Cell({ c, pid }: { c: GateOverviewCell | undefined; pid: number }) {
  if (!c) return <Typography.Text type="secondary">—</Typography.Text>;
  return (
    <Link href={`/projects/${pid}?tab=gates&stage=${c.key}`} data-testid={`gate-cell-${pid}-${c.key}`}>
      <Space direction="vertical" size={2}>
        <span>
          <Tag color={GATE_STATUS_COLOR[c.status]}>{c.status_label}</Tag>
          {c.requested && <Tag color="purple">待簽核</Tag>}
        </span>
        {c.light && (
          <span style={{ fontSize: 12, color: "rgba(0,0,0,0.65)" }}>
            <GateLightTag light={c.light} />
          </span>
        )}
        {c.conditions_open > 0 && (
          <span style={{ fontSize: 12, color: c.conditions_overdue ? "#d6336c" : "rgba(0,0,0,0.65)" }}>
            條件未完成 {c.conditions_open}
            {c.conditions_overdue ? `（逾期 ${c.conditions_overdue}）` : ""}
          </span>
        )}
      </Space>
    </Link>
  );
}

function OverviewTab() {
  const { message } = App.useApp();
  const [filter, setFilter] = useState<"all" | "mine" | "overdue">("all");
  const [data, setData] = useState<GateOverview | null>(null);

  useEffect(() => {
    const q = filter === "mine" ? "?mine=true" : filter === "overdue" ? "?overdue=true" : "";
    setData(null);
    api<GateOverview>(`/api/gates/overview${q}`)
      .then(setData)
      .catch((e) => message.error((e as Error).message));
  }, [filter, message]);

  const names = data?.stage_names ?? [];
  return (
    <Space direction="vertical" style={{ width: "100%" }}>
      <Segmented
        value={filter}
        onChange={(v) => setFilter(v as typeof filter)}
        data-testid="gate-filter"
        options={[
          { value: "all", label: "全部專案" },
          { value: "mine", label: "待我簽核" },
          { value: "overdue", label: "條件逾期" },
        ]}
      />
      <Table
        rowKey={(r) => r.project.id}
        size="small"
        loading={!data}
        pagination={false}
        dataSource={data?.rows ?? []}
        data-testid="gate-overview"
        scroll={{ x: 200 + names.length * 180 }}
        columns={[
          {
            title: "專案",
            width: 200,
            fixed: "left",
            render: (_, r) => (
              <Space direction="vertical" size={0}>
                <Link href={`/projects/${r.project.id}?tab=gates`}>
                  {r.project.code} {r.project.name}
                </Link>
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  目前：{r.current}
                </Typography.Text>
              </Space>
            ),
          },
          ...names.map((n) => ({
            title: n,
            width: 180,
            render: (_: unknown, r: GateOverview["rows"][number]) => <Cell c={r.cells.find((c) => c.name === n)} pid={r.project.id} />,
          })),
        ]}
      />
    </Space>
  );
}

function ConfigTab({ admin }: { admin: boolean }) {
  const { message } = App.useApp();
  const [cfg, setCfg] = useState<GateConfig | null>(null);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    api<GateConfig>("/api/gates/config")
      .then(setCfg)
      .catch((e) => message.error((e as Error).message));
  }, [message]);

  const save = useCallback(
    async (patch: Partial<GateConfig>) => {
      if (!cfg) return;
      setSaving(true);
      try {
        setCfg(await api<GateConfig>("/api/gates/config", { method: "PUT", json: { ...cfg, ...patch } }));
        message.success("已儲存閘門設定");
      } catch (e) {
        message.error((e as Error).message);
      } finally {
        setSaving(false);
      }
    },
    [cfg, message],
  );

  const disabled = !admin || !cfg?.enabled || saving;
  return (
    <Card size="small" data-testid="gate-config">
      <Space direction="vertical" size={12}>
        <Space align="start">
          <Switch aria-label="啟用閘門提醒" checked={!!cfg?.enabled} disabled={!admin} loading={!cfg || saving} onChange={(v) => save({ enabled: v })} />
          <div>
            <Typography.Text strong>啟用送審提醒與附帶條件到期提醒</Typography.Text>
            <div>
              <Typography.Text type="secondary">關閉後送審不檢查閘門，也不發附帶條件到期提醒；閘門檢查與簽核照常可用。</Typography.Text>
            </div>
          </div>
        </Space>
        <div>
          <Typography.Text strong>送審文件所屬交付階段之前，還有閘門沒通過（不含有條件通過、豁免）</Typography.Text>
          <div style={{ marginTop: 4 }}>
            <Radio.Group
              value={cfg?.on_submit}
              disabled={disabled}
              onChange={(e) => save({ on_submit: e.target.value })}
              data-testid="gate-on-submit"
              options={[
                { value: "off", label: "不檢查" },
                { value: "warn", label: "提醒但可送出" },
                { value: "block", label: "擋下" },
              ]}
            />
          </div>
        </div>
        <Space>
          <Typography.Text strong>附帶條件提前提醒天數</Typography.Text>
          <InputNumber min={0} max={30} value={cfg?.remind_days} disabled={disabled} onChange={(v) => v !== null && save({ remind_days: v })} />
        </Space>
      </Space>
    </Card>
  );
}

function GatesPage() {
  const user = useCurrentUser();
  const router = useRouter();
  const search = useSearchParams();
  const tab = search.get("tab") ?? "overview";
  const admin = user.role === "admin";
  return (
    <Card title="設計階段閘門">
      <Typography.Paragraph type="secondary">
        每個專案依閘門範本分成幾個階段（預設 DR0 構想、DR1 基本設計、DR2 細部設計、DR3 試作）。系統自動彙整交付、設計審查與待辦、需求驗證、計算、DFMEA、試作問題、成本、圖面標註與自檢表，加上人工確認，由專案核准人簽核；前面階段的閘門沒過時，下一階段的文件送審會提醒。
      </Typography.Paragraph>
      <Tabs
        activeKey={tab}
        onChange={(k) => router.replace(`/gates?tab=${k}`)}
        items={[
          { key: "overview", label: "專案總覽", children: <OverviewTab /> },
          { key: "templates", label: "閘門範本", children: <GateTemplateEditor admin={admin} /> },
          { key: "config", label: "設定", children: <ConfigTab admin={admin} /> },
        ]}
      />
    </Card>
  );
}

export default function Page() {
  return (
    <Suspense>
      <GatesPage />
    </Suspense>
  );
}
