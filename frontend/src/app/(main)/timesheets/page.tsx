"use client";

import { DeleteOutlined, DownloadOutlined, EditOutlined, LeftOutlined, PlusOutlined, RightOutlined, WarningOutlined } from "@ant-design/icons";
import {
  App,
  Button,
  Card,
  DatePicker,
  Empty,
  Popconfirm,
  Select,
  Space,
  Statistic,
  Table,
  Tabs,
  Tag,
  Typography,
} from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import { BudgetBar, h, OVER, ShareBar } from "@/components/TsBars";
import TimesheetEntryModal, { draftFromSuggestion, type TsDraft } from "@/components/TimesheetEntryModal";
import { api, type Project, type TsEntry, type TsStats, type TsTeam, type TsWeek, type User } from "@/lib/api";
import { projectFilterOptions } from "@/lib/projects";
import { canEdit, useCurrentUser } from "@/lib/session";

const WEEKDAYS = ["一", "二", "三", "四", "五", "六", "日"];
function docLink(d: TsEntry["document"]) {
  return d ? (
    <Link href={`/documents/${d.id}`}>
      {d.full_number} {d.title}
    </Link>
  ) : (
    "—"
  );
}

function MyWeek() {
  const { message } = App.useApp();
  const user = useCurrentUser();
  const router = useRouter();
  const search = useSearchParams();
  const start = search.get("start") ?? "";
  const [userId, setUserId] = useState<number | undefined>();
  const [users, setUsers] = useState<User[]>([]);
  const [week, setWeek] = useState<TsWeek | null>(null);
  const [draft, setDraft] = useState<TsDraft | null>(null);
  const [showSug, setShowSug] = useState(false);
  const admin = user.role === "admin";

  const load = useCallback(() => {
    const sp = new URLSearchParams();
    if (start) sp.set("start", start);
    if (userId) sp.set("user_id", String(userId));
    api<TsWeek>(`/api/timesheets/week?${sp}`)
      .then(setWeek)
      .catch((e) => message.error(e.message));
  }, [start, userId, message]);
  useEffect(load, [load]);
  useEffect(() => {
    if (admin) api<User[]>("/api/users").then((u) => setUsers(u.filter((x) => x.is_active && x.role !== "viewer")));
  }, [admin]);

  const go = (days: number) => {
    const base = dayjs(week?.start ?? undefined).add(days, "day");
    router.replace(`/timesheets?tab=mine&start=${base.format("YYYY-MM-DD")}`);
  };
  const defaultDate = () => {
    if (!week) return dayjs().format("YYYY-MM-DD");
    const t = dayjs().format("YYYY-MM-DD");
    const end = dayjs(week.start).add(6, "day").format("YYYY-MM-DD");
    return t >= week.start && t <= end ? t : week.start;
  };

  async function remove(id: number) {
    try {
      await api(`/api/timesheets/${id}`, { method: "DELETE" });
      message.success("已刪除");
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  if (!week) return <Card loading />;
  const writable = canEdit(user);
  const target = userId && userId !== user.id ? userId : undefined;
  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Space wrap>
        <Button icon={<LeftOutlined />} onClick={() => go(-7)} data-testid="ts-prev">
          上週
        </Button>
        <Button onClick={() => router.replace("/timesheets?tab=mine")}>本週</Button>
        <Button onClick={() => go(7)} data-testid="ts-next">
          下週 <RightOutlined />
        </Button>
        <Typography.Text strong data-testid="ts-range">
          {week.start} ～ {dayjs(week.start).add(6, "day").format("YYYY-MM-DD")}
        </Typography.Text>
        {admin && (
          <Select
            style={{ width: 180 }}
            placeholder="看其他人的工時"
            allowClear
            value={userId}
            onChange={setUserId}
            showSearch
            optionFilterProp="label"
            options={users.map((u) => ({ value: u.id, label: u.display_name }))}
          />
        )}
        {writable && (
          <>
            <Button type="primary" icon={<PlusOutlined />} data-testid="ts-add" onClick={() => setDraft({ work_date: defaultDate() })}>
              填寫工時
            </Button>
            <Button data-testid="ts-copy" disabled={!week.suggestions.length} onClick={() => setShowSug((s) => !s)}>
              帶入上週組合（{week.suggestions.length}）
            </Button>
          </>
        )}
      </Space>

      <div style={{ display: "grid", gridTemplateColumns: "repeat(7, 1fr) 1.2fr", gap: 8 }} data-testid="ts-days">
        {week.days.map((d, i) => {
          const weekend = i >= 5;
          const empty = !d.future && !weekend && d.hours === 0;
          return (
            <div
              key={d.date}
              data-testid={`ts-day-${d.date}`}
              style={{
                border: `1px solid ${d.over ? OVER : "#f0f0f0"}`,
                borderRadius: 6,
                padding: "8px 10px",
                background: d.future ? "#fafafa" : "#fff",
              }}
            >
              <div style={{ fontSize: 12, color: "#666" }}>
                週{WEEKDAYS[i]} {d.date.slice(5)}
                {d.locked && (
                  <Tag style={{ marginLeft: 4 }} bordered={false}>
                    鎖定
                  </Tag>
                )}
              </div>
              <div style={{ fontSize: 20, fontWeight: 600, color: d.over ? OVER : undefined }}>
                {d.future ? "—" : h(d.hours)}
              </div>
              {d.over && (
                <Typography.Text type="danger" style={{ fontSize: 12 }}>
                  <WarningOutlined /> 超過 {week.config.daily_max} h
                </Typography.Text>
              )}
              {empty && (
                <Typography.Text type="warning" style={{ fontSize: 12 }}>
                  未填
                </Typography.Text>
              )}
            </div>
          );
        })}
        <div style={{ border: "1px solid #f0f0f0", borderRadius: 6, padding: "8px 10px", background: "#fafafa" }}>
          <div style={{ fontSize: 12, color: "#666" }}>本週合計</div>
          <div style={{ fontSize: 20, fontWeight: 600 }} data-testid="ts-total">
            {h(week.total)}
          </div>
        </div>
      </div>

      {showSug && (
        <Card size="small" title="上週常用組合：點「帶入」後填時數" data-testid="ts-suggestions">
          <Table
            size="small"
            rowKey={(_, i) => String(i)}
            pagination={false}
            dataSource={week.suggestions}
            columns={[
              { title: "專案", render: (_, s) => `${s.project.code} ${s.project.name}` },
              { title: "類別", dataIndex: "activity", width: 90 },
              { title: "文件", render: (_, s) => docLink(s.document) },
              { title: "工作／交付／ECN", render: (_, s) => s.task?.title ?? s.deliverable?.title ?? s.change_notice?.number ?? "—" },
              { title: "上週時數", dataIndex: "last_week_hours", width: 90, render: (v: number) => h(v) },
              {
                title: "",
                width: 80,
                render: (_, s) => (
                  <Button size="small" onClick={() => setDraft(draftFromSuggestion(s, defaultDate()))}>
                    帶入
                  </Button>
                ),
              },
            ]}
          />
        </Card>
      )}

      <Table<TsEntry>
        size="small"
        rowKey="id"
        data-testid="ts-entries"
        pagination={false}
        dataSource={week.entries}
        locale={{ emptyText: <Empty description="這週還沒有工時" /> }}
        columns={[
          { title: "日期", dataIndex: "work_date", width: 100 },
          { title: "專案", width: 180, ellipsis: true, render: (_, e) => `${e.project.code} ${e.project.name}` },
          { title: "類別", dataIndex: "activity", width: 90 },
          { title: "時數", dataIndex: "hours", width: 70, align: "right", render: (v: number) => h(v) },
          { title: "文件", ellipsis: true, render: (_, e) => docLink(e.document) },
          {
            title: "交付項目／ECN",
            width: 180,
            ellipsis: true,
            render: (_, e) => (
              <>
                {e.task && <div>{e.task.title}</div>}
                {e.deliverable && <div>{e.deliverable.title}</div>}
                {e.change_notice && <Link href={`/changes/ecn/${e.change_notice.id}`}>{e.change_notice.number}</Link>}
                {!e.task && !e.deliverable && !e.change_notice && "—"}
              </>
            ),
          },
          { title: "備註", dataIndex: "note", ellipsis: true },
          {
            title: "",
            width: 90,
            render: (_, e) =>
              e.can_edit ? (
                <Space size={4}>
                  <Button size="small" type="text" icon={<EditOutlined />} onClick={() => setDraft(e)} aria-label="修改" />
                  <Popconfirm title="刪除這筆工時？" onConfirm={() => remove(e.id)}>
                    <Button size="small" type="text" danger icon={<DeleteOutlined />} aria-label="刪除" />
                  </Popconfirm>
                </Space>
              ) : (
                <Tag bordered={false}>鎖定</Tag>
              ),
          },
        ]}
      />
      <Typography.Text type="secondary">
        每日上限 {week.config.daily_max} 小時；超過 {week.config.lock_days} 天的工時會鎖定，要修改請找管理員。
      </Typography.Text>

      <TimesheetEntryModal
        open={!!draft}
        draft={draft}
        activities={week.config.activities}
        userId={target}
        onClose={() => setDraft(null)}
        onSaved={() => {
          setDraft(null);
          load();
        }}
      />
    </Space>
  );
}

function StatsTab() {
  const { message } = App.useApp();
  const [range, setRange] = useState<[dayjs.Dayjs, dayjs.Dayjs]>([dayjs().startOf("month"), dayjs()]);
  const [projectId, setProjectId] = useState<number | undefined>();
  const [projects, setProjects] = useState<Project[]>([]);
  const [s, setS] = useState<TsStats | null>(null);

  useEffect(() => {
    api<Project[]>("/api/projects").then(setProjects).catch(() => undefined);
  }, []);
  const qs = useCallback(() => {
    const sp = new URLSearchParams({ start: range[0].format("YYYY-MM-DD"), end: range[1].format("YYYY-MM-DD") });
    if (projectId) sp.set("project_id", String(projectId));
    return sp.toString();
  }, [range, projectId]);
  useEffect(() => {
    api<TsStats>(`/api/timesheets/stats?${qs()}`)
      .then(setS)
      .catch((e) => message.error(e.message));
  }, [qs, message]);

  const maxAct = Math.max(0, ...(s?.activities.map((a) => a.hours) ?? []));
  const maxEcn = Math.max(0, ...(s?.ecns.map((a) => a.hours) ?? []));
  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Space wrap>
        <DatePicker.RangePicker
          value={range}
          allowClear={false}
          onChange={(v) => v && v[0] && v[1] && setRange([v[0], v[1]])}
          presets={[
            { label: "本月", value: [dayjs().startOf("month"), dayjs()] },
            { label: "上月", value: [dayjs().subtract(1, "month").startOf("month"), dayjs().subtract(1, "month").endOf("month")] },
            { label: "近 3 個月", value: [dayjs().subtract(3, "month"), dayjs()] },
            { label: "今年", value: [dayjs().startOf("year"), dayjs()] },
          ]}
        />
        <Select
          style={{ width: 220 }}
          allowClear
          placeholder="全部專案"
          value={projectId}
          onChange={setProjectId}
          showSearch
          optionFilterProp="label"
          options={projectFilterOptions(projects)}
        />
        <Button icon={<DownloadOutlined />} href={`/api/timesheets/export.xlsx?${qs()}`}>
          匯出工時明細
        </Button>
      </Space>
      {!s ? (
        <Card loading />
      ) : (
        <>
          <Space size={48} wrap data-testid="ts-stats-head">
            <Statistic title="期間工時" value={s.total_hours} suffix="h" />
            <Statistic title="設計變更工時" value={s.change_hours} suffix="h" />
            <Statistic title="填報人數" value={s.people} />
          </Space>
          <Card size="small" title="各專案：累計工時 vs 預算">
            <Table
              size="small"
              rowKey={(r) => r.project.id}
              pagination={false}
              dataSource={s.projects}
              data-testid="ts-stats-projects"
              columns={[
                {
                  title: "專案",
                  width: 220,
                  render: (_, r) => <Link href={`/projects/${r.project.id}?tab=hours`}>{`${r.project.code} ${r.project.name}`}</Link>,
                },
                { title: "期間工時", dataIndex: "hours", width: 90, align: "right", render: (v: number) => h(v) },
                { title: "累計工時", dataIndex: "total_hours", width: 90, align: "right", render: (v: number) => h(v) },
                { title: "預算", dataIndex: "budget_hours", width: 80, align: "right", render: (v: number | null) => (v ? h(v) : "—") },
                { title: "使用率", render: (_, r) => <BudgetBar hours={r.total_hours} budget={r.budget_hours} /> },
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
            <Card size="small" title="每張圖平均工時（已發行文件，全部期間）">
              <Table
                size="small"
                rowKey="doc_type"
                pagination={false}
                data-testid="ts-per-type"
                dataSource={s.per_type}
                columns={[
                  { title: "類型", dataIndex: "label" },
                  { title: "文件數", dataIndex: "documents", width: 70, align: "right" },
                  { title: "平均", dataIndex: "average", width: 80, align: "right", render: (v: number) => h(v) },
                  { title: "中位數", dataIndex: "median", width: 80, align: "right", render: (v: number) => h(v) },
                  { title: "最多", dataIndex: "max", width: 80, align: "right", render: (v: number) => h(v) },
                ]}
              />
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                只算填工時時有指定文件的部分。
              </Typography.Text>
            </Card>
            <Card size="small" title="ECN 工時前 20 名">
              <Table
                size="small"
                rowKey="id"
                pagination={false}
                dataSource={s.ecns}
                columns={[
                  { title: "ECN", width: 200, ellipsis: true, render: (_, r) => <Link href={`/changes/ecn/${r.id}`}>{`${r.number} ${r.title}`}</Link> },
                  { title: "工時", render: (_, r) => <ShareBar value={r.hours} max={maxEcn} width={120} /> },
                ]}
              />
            </Card>
            <Card size="small" title="工時最多的文件（已發行）">
              <Table
                size="small"
                rowKey="document_id"
                pagination={false}
                dataSource={s.top_documents}
                columns={[
                  {
                    title: "文件",
                    ellipsis: true,
                    render: (_, r) => <Link href={`/documents/${r.document_id}`}>{`${r.full_number} ${r.title}`}</Link>,
                  },
                  { title: "工時", dataIndex: "hours", width: 80, align: "right", render: (v: number) => h(v) },
                ]}
              />
            </Card>
          </div>
        </>
      )}
    </Space>
  );
}

function TeamTab() {
  const { message } = App.useApp();
  const [weeks, setWeeks] = useState(8);
  const [t, setT] = useState<TsTeam | null>(null);
  useEffect(() => {
    api<TsTeam>(`/api/timesheets/team?weeks=${weeks}`)
      .then(setT)
      .catch((e) => message.error(e.message));
  }, [weeks, message]);
  if (!t) return <Card loading />;
  const start = t.weeks[0];
  const end = dayjs(t.weeks[t.weeks.length - 1]).add(6, "day").format("YYYY-MM-DD");
  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card
        size="small"
        title={`上週（${t.missing.week_start}～${t.missing.week_end}）工時不足`}
        data-testid="ts-missing"
        extra={
          <Typography.Text type="secondary">
            {t.missing.threshold > 0 ? `低於 ${t.missing.threshold} 小時` : "列出完全沒填的人；系統頁可設週提醒門檻"}
          </Typography.Text>
        }
      >
        {t.missing.items.length ? (
          <Space wrap>
            {t.missing.items.map((m) => (
              <Tag key={m.user_id} color="orange">
                {m.display_name}：{h(m.hours)}
              </Tag>
            ))}
          </Space>
        ) : (
          <Typography.Text type="success">大家都填了</Typography.Text>
        )}
      </Card>
      <Card
        size="small"
        title="人員 × 週工時"
        extra={
          <Space>
            <Select
              value={weeks}
              onChange={setWeeks}
              style={{ width: 110 }}
              options={[4, 8, 13, 26].map((w) => ({ value: w, label: `近 ${w} 週` }))}
            />
            <Button size="small" icon={<DownloadOutlined />} href={`/api/timesheets/export.xlsx?start=${start}&end=${end}`}>
              匯出明細（含成本）
            </Button>
          </Space>
        }
      >
        <Table
          size="small"
          rowKey="user_id"
          pagination={false}
          data-testid="ts-team"
          scroll={{ x: 160 + t.weeks.length * 72 + 80 }}
          dataSource={t.rows}
          columns={[
            { title: "人員", dataIndex: "display_name", width: 120, fixed: "left" },
            ...t.weeks.map((w, i) => ({
              title: w.slice(5),
              key: w,
              width: 72,
              align: "right" as const,
              render: (_: unknown, r: TsTeam["rows"][number]) => {
                const v = r.hours[i];
                return v ? <span>{Number(v.toFixed(2))}</span> : <Typography.Text type="secondary">0</Typography.Text>;
              },
            })),
            { title: "合計", dataIndex: "total", width: 80, align: "right", render: (v: number) => <strong>{Number(v.toFixed(2))}</strong> },
          ]}
        />
      </Card>
    </Space>
  );
}

function TimesheetsPage() {
  const user = useCurrentUser();
  const router = useRouter();
  const search = useSearchParams();
  const tab = search.get("tab") ?? (user.role === "viewer" ? "stats" : "mine");
  const items = [
    ...(user.role !== "viewer" ? [{ key: "mine", label: "我的工時", children: <MyWeek /> }] : []),
    { key: "stats", label: "統計", children: <StatsTab /> },
    ...(user.role === "admin" ? [{ key: "team", label: "團隊", children: <TeamTab /> }] : []),
  ];
  return (
    <div>
      <Typography.Title level={3} style={{ marginTop: 0 }}>
        設計工時
      </Typography.Title>
      <Tabs activeKey={tab} onChange={(k) => router.replace(`/timesheets?tab=${k}`)} items={items} destroyInactiveTabPane />
    </div>
  );
}

export default function Page() {
  return (
    <Suspense>
      <TimesheetsPage />
    </Suspense>
  );
}
