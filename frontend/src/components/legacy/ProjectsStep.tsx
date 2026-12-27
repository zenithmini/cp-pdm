"use client";

import { ExclamationCircleFilled } from "@ant-design/icons";
import { App, Grid, List, Select, Space, Table, Tag, Typography } from "antd";
import { useCallback, useEffect, useState } from "react";
import SaveInput from "@/components/legacy/SaveInput";
import { api } from "@/lib/api";
import type { LegacyProject, LegacyProjects } from "@/lib/legacy";

const HOW = [
  { value: "create", label: "建立新專案" },
  { value: "merge", label: "併入現有專案" },
  { value: "archive", label: "只封存" },
];
const pct = (v: number | null) => (v === null ? "未設定" : `${v}%`);

/** 第二步：專案。進行中與暫停的帶入，已結案的只封存。 */
export default function ProjectsStep({ id, locked, onChanged }: { id: number; locked: boolean; onChanged: () => void }) {
  const { message } = App.useApp();
  const wide = Grid.useBreakpoint().lg;
  const [data, setData] = useState<LegacyProjects | null>(null);
  const [saving, setSaving] = useState("");
  const load = useCallback(() => {
    api<LegacyProjects>(`/api/legacy/imports/${id}/projects`).then(setData).catch((e) => message.error(e.message));
  }, [id, message]);
  useEffect(load, [load]);

  async function save(r: LegacyProject, v: Partial<LegacyProject>) {
    const x = { ...r, ...v };
    setSaving(r.legacy_id);
    try {
      setData(
        await api<LegacyProjects>(`/api/legacy/imports/${id}/projects/${encodeURIComponent(r.legacy_id)}`, {
          method: "PUT",
          json: { action: x.action, project_id: x.action === "merge" ? x.project_id : null, code: x.code ?? "" },
        }),
      );
      onChanged();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving("");
    }
  }

  if (!data) return <Table loading columns={[]} />;
  const live = data.items.filter((x) => !x.closed);
  const closed = data.items.filter((x) => x.closed);
  const off = (r: LegacyProject) => locked || saving === r.legacy_id;
  const how = (r: LegacyProject) => (
    <Select
      style={{ width: "100%" }}
      value={r.action}
      disabled={off(r)}
      options={HOW.map((h) => ({ ...h, disabled: h.value === "merge" && !data.projects.length }))}
      // 代號相同的直接帶出；沒有的留空，由使用者選
      onChange={(action) => save(r, { action, project_id: r.project_id ?? data.projects.find((p) => p.code.toLowerCase() === r.old_code.toLowerCase())?.id ?? null })}
      aria-label={`${r.old_code}的處理方式`}
    />
  );
  const target = (r: LegacyProject) =>
    r.action === "merge" ? (
      <Select
        style={{ width: "100%" }}
        showSearch
        optionFilterProp="label"
        placeholder="選擇 PDM 專案"
        disabled={off(r)}
        value={r.project_id ?? undefined}
        options={data.projects.map((p) => ({ value: p.id, label: `${p.code} ${p.name}` }))}
        onChange={(project_id) => save(r, { project_id })}
        aria-label={`${r.old_code}要併入的專案`}
      />
    ) : r.action === "create" ? (
      <SaveInput maxLength={100} placeholder="專案代號" value={r.code} disabled={off(r)} onSave={(code) => save(r, { code })} />
    ) : (
      <Typography.Text type="secondary">在「舊系統封存」查詢</Typography.Text>
    );
  const what = (r: LegacyProject) => (
    <Space direction="vertical" size={0}>
      <Space size={4} wrap>
        <Typography.Text strong>
          {r.old_code} {r.name}
        </Typography.Text>
        {r.status !== "進行中" && <Tag color={r.status === "暫停" ? "gold" : undefined}>{r.status}</Tag>}
      </Space>
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        {[r.owner, r.stage, r.end ? `預定 ${r.end}` : ""].filter(Boolean).join("・")}
      </Typography.Text>
    </Space>
  );
  const load3 = (r: LegacyProject) =>
    r.action === "archive" ? "—" : `工作 ${r.tasks}（完成 ${r.done}）${r.forms ? `・ECR ${r.forms}` : ""}`;
  const progress = (r: LegacyProject) => (r.action === "archive" ? "—" : `${pct(r.old_progress)} → ${pct(r.new_progress)}`);
  const remark = (r: LegacyProject) => (
    <Space direction="vertical" size={2}>
      {r.problem && (
        <Typography.Text type="danger">
          <ExclamationCircleFilled /> {r.problem}
        </Typography.Text>
      )}
      {r.problem.includes("請選擇併入") && !locked && (
        <a onClick={() => save(r, { action: "merge" })}>併入「{r.pdm?.code}」</a>
      )}
      {!r.problem && r.notes.map((n) => <Typography.Text type="secondary" key={n}>{n}</Typography.Text>)}
    </Space>
  );

  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }} data-testid="legacy-projects">
      <Typography.Text type="secondary">
        進行中與暫停的專案會帶入，連同已完成的工作，進度才算得準。舊系統用權重算進度，PDM 用預估工時算，兩者會不同，下面並列給主管確認。
      </Typography.Text>
      {wide ? (
        <Table<LegacyProject>
          rowKey="legacy_id"
          size="small"
          dataSource={live}
          pagination={{ pageSize: 50, hideOnSinglePage: true }}
          columns={[
            { title: "舊系統專案", width: 280, render: (_, r) => what(r) },
            { title: "內容", width: 170, render: (_, r) => load3(r) },
            { title: "進度（舊 → PDM）", width: 140, render: (_, r) => progress(r) },
            { title: "處理方式", width: 150, render: (_, r) => how(r) },
            { title: "代號／併入的專案", width: 220, render: (_, r) => target(r) },
            { title: "說明", render: (_, r) => remark(r) },
          ]}
        />
      ) : (
        <List
          dataSource={live}
          renderItem={(r) => (
            <List.Item>
              <Space direction="vertical" style={{ width: "100%" }}>
                {what(r)}
                <Typography.Text>
                  {load3(r)}　進度 {progress(r)}
                </Typography.Text>
                {how(r)}
                {target(r)}
                {remark(r)}
              </Space>
            </List.Item>
          )}
        />
      )}
      {closed.length > 0 && (
        <Typography.Text type="secondary">
          另有 {closed.length} 個已結案專案只封存：{closed.slice(0, 8).map((c) => c.old_code).join("、")}
          {closed.length > 8 ? "…" : ""}
        </Typography.Text>
      )}
    </Space>
  );
}
