"use client";

import { ExclamationCircleFilled } from "@ant-design/icons";
import { Alert, App, Button, Grid, List, Select, Space, Table, Tag, Typography } from "antd";
import { useCallback, useEffect, useState } from "react";
import SaveInput from "@/components/legacy/SaveInput";
import { api } from "@/lib/api";
import type { LegacyUser, LegacyUsers } from "@/lib/legacy";

const HOW = [
  { value: "link", label: "對應現有帳號" },
  { value: "create", label: "建立新帳號" },
  { value: "skip", label: "不帶入" },
];

/** 第一步：人員。每個人對應現有帳號、建立新帳號，或不帶入。 */
export default function UsersStep({ id, locked, onChanged }: { id: number; locked: boolean; onChanged: () => void }) {
  const { message } = App.useApp();
  const wide = Grid.useBreakpoint().lg;
  const [data, setData] = useState<LegacyUsers | null>(null);
  const [picked, setPicked] = useState<string[]>([]);
  const [job, setJob] = useState<number>();
  const [saving, setSaving] = useState("");

  const load = useCallback(() => {
    api<LegacyUsers>(`/api/legacy/imports/${id}/users`).then(setData).catch((e) => message.error(e.message));
  }, [id, message]);
  useEffect(load, [load]);

  async function send(key: string, path: string, method: string, json: unknown) {
    setSaving(key);
    try {
      setData(await api<LegacyUsers>(`/api/legacy/imports/${id}/users${path}`, { method, json }));
      onChanged();
      return true;
    } catch (e) {
      message.error((e as Error).message);
      return false;
    } finally {
      setSaving("");
    }
  }
  const save = (r: LegacyUser, v: Partial<LegacyUser>) => {
    const x = { ...r, ...v };
    return send(r.legacy_id, `/${encodeURIComponent(r.legacy_id)}`, "PUT", {
      action: x.action, user_id: x.action === "link" ? x.user_id : null, username: x.username ?? "", group_id: x.group_id ?? null, heir: x.heir ?? "",
    });
  };

  if (!data) return <Table loading columns={[]} />;
  const people = (r: LegacyUser) => data.items.filter((x) => x.legacy_id !== r.legacy_id && x.action !== "skip").map((x) => ({ value: x.legacy_id, label: x.name }));
  const off = (r: LegacyUser) => locked || saving === r.legacy_id;

  const how = (r: LegacyUser) => (
    <Select style={{ width: "100%" }} value={r.action} options={HOW} disabled={off(r)} onChange={(action) => save(r, { action })} aria-label={`${r.name}的處理方式`} />
  );
  const account = (r: LegacyUser) =>
    r.action === "link" ? (
      <Select
        style={{ width: "100%" }}
        showSearch
        optionFilterProp="label"
        placeholder="選擇 PDM 帳號"
        disabled={off(r)}
        value={r.user_id ?? undefined}
        options={data.users.map((u) => ({ value: u.id, label: `${u.username}　${u.display_name}${u.is_active ? "" : "（停用）"}` }))}
        onChange={(user_id) => save(r, { user_id })}
        aria-label={`${r.name}對應的帳號`}
      />
    ) : r.action === "create" ? (
      <SaveInput maxLength={64} value={r.username} disabled={off(r)} placeholder="新帳號名稱" onSave={(username) => save(r, { username })} />
    ) : r.items ? (
      <Select
        style={{ width: "100%" }}
        placeholder="由誰接手"
        disabled={off(r)}
        value={r.heir || undefined}
        options={people(r)}
        onChange={(heir) => save(r, { heir })}
        aria-label={`${r.name}的工作由誰接手`}
      />
    ) : (
      <Typography.Text type="secondary">只在封存顯示姓名</Typography.Text>
    );
  const jobSelect = (r: LegacyUser) =>
    r.action === "skip" ? (
      <Typography.Text type="secondary">—</Typography.Text>
    ) : (
      <Select
        style={{ width: "100%" }}
        allowClear={r.action === "link"}
        placeholder={r.pdm && !r.pdm.needs_job ? r.pdm.jobs.join("、") || "不變更" : "選擇職務"}
        disabled={off(r)}
        value={r.group_id ?? undefined}
        options={data.jobs.map((g) => ({ value: g.id, label: g.name }))}
        onChange={(group_id) => save(r, { group_id: group_id ?? null })}
        aria-label={`${r.name}的職務`}
      />
    );
  const who = (r: LegacyUser) => (
    <Space direction="vertical" size={0}>
      <Space size={4} wrap>
        <Typography.Text strong>{r.name}</Typography.Text>
        {!r.active && <Tag>舊系統已停用</Tag>}
      </Space>
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        {[r.old_username, r.job_title, `舊角色 ${r.old_role}`, r.open_tasks ? `未完成 ${r.open_tasks} 項` : ""].filter(Boolean).join("・")}
      </Typography.Text>
    </Space>
  );
  const remark = (r: LegacyUser) => (
    <Space direction="vertical" size={2}>
      {r.problem ? (
        <Typography.Text type="danger">
          <ExclamationCircleFilled /> {r.problem}
        </Typography.Text>
      ) : (
        r.why && r.suggested && <Typography.Text type="secondary">建議：{r.why}</Typography.Text>
      )}
      {r.problem.includes("同一個人") && !locked && (
        <Button size="small" onClick={() => save(r, {})}>
          是同一個人
        </Button>
      )}
      {r.notes.map((n) => (
        <Typography.Text type="secondary" key={n}>
          {n}
        </Typography.Text>
      ))}
    </Space>
  );

  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }} data-testid="legacy-users">
      <Typography.Text type="secondary">
        帳號名稱沿用舊系統，密碼不沿用：匯入後在這裡產生臨時密碼，首次登入要修改。每個人的職務決定他在 PDM 看得到、改得了什麼。
      </Typography.Text>
      {!data.jobs.length && (
        <Alert type="warning" showIcon message="還沒有設定職務" description={<>請先到<a href="/groups">群組／職務</a>建立「研發主管」「機構工程師」等職務，再回來選。</>} />
      )}
      {!locked && (
        <Space wrap>
          <Select style={{ width: 180 }} placeholder="選擇職務" value={job} onChange={setJob} options={data.jobs.map((g) => ({ value: g.id, label: g.name }))} data-testid="legacy-bulk-job" />
          <Button
            disabled={!job || !picked.length}
            loading={saving === "bulk"}
            onClick={async () => (await send("bulk", "/job", "POST", { ids: picked, group_id: job })) && setPicked([])}
          >
            套用到選取的 {picked.length} 人
          </Button>
        </Space>
      )}
      {wide ? (
        <Table<LegacyUser>
          rowKey="legacy_id"
          size="small"
          dataSource={data.items}
          pagination={{ pageSize: 50, hideOnSinglePage: true }}
          rowSelection={locked ? undefined : { selectedRowKeys: picked, onChange: (k) => setPicked(k as string[]), getCheckboxProps: (r) => ({ disabled: r.action === "skip" }) }}
          columns={[
            { title: "舊系統人員", width: 230, render: (_, r) => who(r) },
            { title: "處理方式", width: 150, render: (_, r) => how(r) },
            { title: "PDM 帳號／接手的人", width: 220, render: (_, r) => account(r) },
            { title: "職務", width: 160, render: (_, r) => jobSelect(r) },
            { title: "說明", render: (_, r) => remark(r) },
          ]}
        />
      ) : (
        <List
          dataSource={data.items}
          renderItem={(r) => (
            <List.Item>
              <Space direction="vertical" style={{ width: "100%" }}>
                {who(r)}
                {how(r)}
                {account(r)}
                {r.action !== "skip" && jobSelect(r)}
                {remark(r)}
              </Space>
            </List.Item>
          )}
        />
      )}
    </Space>
  );
}
