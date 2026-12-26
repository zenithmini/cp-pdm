"use client";

import { DownloadOutlined } from "@ant-design/icons";
import { App, Button, Card, Empty, InputNumber, Space, Statistic, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { BudgetBar, h, ShareBar } from "@/components/TsBars";
import { api, type TsProjectSummary } from "@/lib/api";
import { gated } from "@/lib/session";

const money = (v: number | null | undefined) => (v == null ? "—" : `$${Math.round(v).toLocaleString()}`);

/** 專案頁「工時」分頁（P43）：預算與實際、依階段／類別／人員／文件；成本只有管理員看得到。 */
function ProjectHours({ projectId }: { projectId: number }) {
  const { message } = App.useApp();
  const [s, setS] = useState<TsProjectSummary | null>(null);
  const [saving, setSaving] = useState(false);

  const load = useCallback(() => {
    api<TsProjectSummary>(`/api/projects/${projectId}/hours`)
      .then(setS)
      .catch((e) => message.error(e.message));
  }, [projectId, message]);
  useEffect(load, [load]);

  async function saveBudget(body: { budget_hours?: number | null; milestones?: { id: number; budget_hours: number | null }[] }) {
    setSaving(true);
    try {
      setS(await api<TsProjectSummary>(`/api/projects/${projectId}/budget`, { method: "PUT", json: body }));
      message.success("已更新預算工時");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  if (!s) return <Card loading />;
  const admin = s.is_admin;
  const maxAct = Math.max(0, ...s.activities.map((a) => a.hours));
  const maxUser = Math.max(0, ...s.users.map((a) => a.hours));
  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }} data-testid="project-hours">
      <Space size={40} wrap align="start">
        <Statistic title="累計工時" value={s.total_hours} suffix="h" />
        <div>
          <div style={{ color: "rgba(0,0,0,0.45)", marginBottom: 4 }}>專案預算工時</div>
          {admin ? (
            <InputNumber
              data-testid="budget-input"
              min={0}
              step={10}
              value={s.budget_hours ?? undefined}
              placeholder="未設定"
              addonAfter="h"
              disabled={saving}
              style={{ width: 150 }}
              onBlur={(e) => {
                const raw = e.target.value.replace(/,/g, "");
                const v = raw === "" ? null : Number(raw);
                if (v !== s.budget_hours && (v === null || !Number.isNaN(v))) saveBudget({ budget_hours: v });
              }}
            />
          ) : (
            <span style={{ fontSize: 24 }}>{s.budget_hours != null ? h(s.budget_hours) : "未設定"}</span>
          )}
        </div>
        <div>
          <div style={{ color: "rgba(0,0,0,0.45)", marginBottom: 8 }}>使用率</div>
          <BudgetBar hours={s.total_hours} budget={s.budget_hours} />
        </div>
        <Statistic title="設計變更工時" value={s.change_hours} suffix="h" />
        <Statistic title="填報人數" value={s.people} />
        {admin && <Statistic title="人工成本" value={money(s.cost)} />}
        <Button icon={<DownloadOutlined />} href={`/api/projects/${projectId}/hours.xlsx`}>
          匯出 Excel
        </Button>
      </Space>
      {admin && !!s.hours_without_rate && (
        <Typography.Text type="warning">
          有 {h(s.hours_without_rate)} 的填報人沒有時薪，成本沒算進去；可在使用者管理設定時薪，或在系統頁設預設時薪。
        </Typography.Text>
      )}
      {!s.entries ? (
        <Empty description="這個專案還沒有人填工時" />
      ) : null}
      <Card size="small" title="依階段" extra={<Typography.Text type="secondary">交付項目的階段對應到時程的階段；沒選交付項目的工時歸「未分階段」</Typography.Text>}>
        <Table
          size="small"
          rowKey="name"
          pagination={false}
          data-testid="hours-milestones"
          dataSource={s.milestones}
          columns={[
            { title: "階段", dataIndex: "name", width: 160 },
            { title: "實際", dataIndex: "hours", width: 90, align: "right", render: (v: number) => h(v) },
            {
              title: "預算",
              width: 140,
              render: (_, m) =>
                admin && m.id ? (
                  <InputNumber
                    size="small"
                    min={0}
                    step={10}
                    value={m.budget_hours ?? undefined}
                    placeholder="未設定"
                    disabled={saving}
                    data-testid={`ms-budget-${m.name}`}
                    style={{ width: 110 }}
                    onBlur={(e) => {
                      const raw = e.target.value.replace(/,/g, "");
                      const v = raw === "" ? null : Number(raw);
                      if (v !== m.budget_hours && (v === null || !Number.isNaN(v)))
                        saveBudget({ milestones: [{ id: m.id as number, budget_hours: v }] });
                    }}
                  />
                ) : m.budget_hours != null ? (
                  h(m.budget_hours)
                ) : (
                  "—"
                ),
            },
            { title: "使用率", render: (_, m) => (m.id ? <BudgetBar hours={m.hours} budget={m.budget_hours} width={200} /> : "—") },
            ...(admin ? [{ title: "成本", key: "cost", width: 110, align: "right" as const, render: (_: unknown, m: { cost?: number }) => money(m.cost) }] : []),
          ]}
        />
      </Card>
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 16 }}>
        <Card size="small" title="依作業類別">
          <Table
            size="small"
            rowKey="activity"
            pagination={false}
            dataSource={s.activities}
            columns={[
              { title: "類別", dataIndex: "activity", width: 100 },
              { title: "工時", render: (_, r) => <ShareBar value={r.hours} max={maxAct} /> },
            ]}
          />
        </Card>
        <Card size="small" title="依人員">
          <Table
            size="small"
            rowKey="user_id"
            pagination={false}
            dataSource={s.users}
            data-testid="hours-users"
            columns={[
              { title: "人員", dataIndex: "display_name", width: 100 },
              { title: "工時", render: (_, r) => <ShareBar value={r.hours} max={maxUser} width={120} /> },
              ...(admin
                ? [
                    { title: "時薪", key: "rate", width: 80, align: "right" as const, render: (_: unknown, r: { rate?: number | null }) => money(r.rate) },
                    { title: "成本", key: "cost", width: 100, align: "right" as const, render: (_: unknown, r: { cost?: number | null }) => money(r.cost) },
                  ]
                : []),
            ]}
          />
        </Card>
      </div>
      <Card size="small" title="依文件">
        <Table
          size="small"
          rowKey="document_id"
          pagination={{ pageSize: 20, hideOnSinglePage: true }}
          dataSource={s.documents}
          data-testid="hours-documents"
          columns={[
            {
              title: "文件",
              render: (_, d) => <Link href={`/documents/${d.document_id}`}>{`${d.full_number} ${d.title}`}</Link>,
            },
            { title: "狀態", width: 90, render: (_, d) => (d.released ? <Tag color="green">已發行</Tag> : <Tag>未發行</Tag>) },
            { title: "工時", dataIndex: "hours", width: 90, align: "right", render: (v: number) => h(v) },
          ]}
        />
      </Card>
    </Space>
  );
}

export default gated("timesheet", ProjectHours);
