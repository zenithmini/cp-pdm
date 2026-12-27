"use client";

import { DownloadOutlined, PlusOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Checkbox, Input, Select, Space, Tabs, Tag } from "antd";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { RegisterModal } from "@/components/PaperCopyModals";
import PaperCopyTable from "@/components/PaperCopyTable";
import { api, type PaperCopyList, type Project } from "@/lib/api";
import { projectFilterOptions } from "@/lib/projects";
import { canEdit, useCurrentUser } from "@/lib/session";

const TABS: Record<string, Record<string, string>> = {
  recall: { status: "recall" },
  active: { status: "active", kind: "issued" },
  master: { status: "open", kind: "master" },
  closed: { status: "closed" },
  all: {},
};

function PaperCopiesPage() {
  const user = useCurrentUser();
  const editable = canEdit(user);
  const search = useSearchParams();
  const { message } = App.useApp();
  const [tab, setTab] = useState(search.get("tab") && TABS[search.get("tab")!] ? search.get("tab")! : "recall");
  const [data, setData] = useState<PaperCopyList | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [filters, setFilters] = useState<Record<string, string>>({
    transmittal_id: search.get("transmittal_id") ?? "",
    document_id: search.get("document_id") ?? "",
  });
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(false);

  const query = useMemo(() => {
    const sp = new URLSearchParams();
    for (const [k, v] of Object.entries(filters)) if (v) sp.set(k, v);
    if (q) sp.set("q", q);
    for (const [k, v] of Object.entries(TABS[tab])) sp.set(k, v);
    return sp;
  }, [filters, q, tab]);

  const load = useCallback(() => {
    setLoading(true);
    const sp = new URLSearchParams(query);
    sp.set("page", String(page));
    api<PaperCopyList>(`/api/paper-copies?${sp}`)
      .then(setData)
      .catch((e) => message.error(e.message))
      .finally(() => setLoading(false));
  }, [query, page, message]);
  useEffect(load, [load]);
  useEffect(() => {
    api<Project[]>("/api/projects").then(setProjects).catch(() => {});
  }, []);

  const setF = (k: string) => (v: string | number | boolean | undefined) => {
    setPage(1);
    setFilters((f) => ({ ...f, [k]: v == null || v === false ? "" : String(v) }));
  };
  const c = data?.counts;

  return (
    <Card
      title="紙本圖"
      extra={
        <Space>
          <Button icon={<DownloadOutlined />} href={`/api/paper-copies/export.xlsx?${query}`}>
            匯出紙本登記表
          </Button>
          {editable && data?.enabled !== false && (
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreating(true)}>
              登記紙本
            </Button>
          )}
        </Space>
      }
    >
      {data?.enabled === false && <Alert type="info" showIcon style={{ marginBottom: 12 }} message="紙本圖登記目前沒有開放（系統管理員可在系統狀態頁開啟），以下是過去的紀錄。" />}
      <Tabs
        activeKey={tab}
        onChange={(k) => (setPage(1), setTab(k))}
        items={[
          {
            key: "recall",
            label: (
              <span>
                待回收（{c?.recall ?? 0}）
                {!!c?.recall_overdue && (
                  <Tag color="red" style={{ marginLeft: 4 }}>
                    逾期 {c.recall_overdue}
                  </Tag>
                )}
              </span>
            ),
          },
          { key: "active", label: `在外使用中（${c?.active ?? 0}）` },
          {
            key: "master",
            label: (
              <span>
                正本與借閱（{c?.master ?? 0}）
                {!!c?.lent && (
                  <Tag color={c.loan_overdue ? "red" : "cyan"} style={{ marginLeft: 4 }}>
                    借出 {c.lent}
                  </Tag>
                )}
              </span>
            ),
          },
          { key: "closed", label: `已結束（${c?.closed ?? 0}）` },
          { key: "all", label: `全部（${c?.all ?? 0}）` },
        ]}
      />
      <Space wrap style={{ marginBottom: 12 }}>
        <Input.Search placeholder="編號、圖號、名稱、持有者、位置" allowClear style={{ width: 260 }} onSearch={(v) => (setPage(1), setQ(v))} />
        <Select
          style={{ width: 200 }}
          placeholder="專案"
          allowClear
          showSearch
          optionFilterProp="label"
          onChange={setF("project_id")}
          options={projectFilterOptions(projects, String)}
        />
        <Checkbox checked={!!filters.overdue} onChange={(e) => setF("overdue")(e.target.checked)}>
          只看逾期
        </Checkbox>
        {filters.transmittal_id && (
          <Tag closable onClose={() => setF("transmittal_id")("")}>
            只看這張發圖單帶入的
          </Tag>
        )}
        {filters.document_id && (
          <Tag closable onClose={() => setF("document_id")("")}>
            只看這份文件
          </Tag>
        )}
      </Space>
      <PaperCopyTable
        rows={data?.items ?? []}
        loading={loading}
        editable={editable}
        selectable={tab === "recall" || tab === "active"}
        loanDays={data?.loan_days}
        onChanged={load}
        pagination={{ current: page, total: data?.total ?? 0, onChange: setPage }}
      />
      <RegisterModal
        open={creating}
        onClose={() => setCreating(false)}
        onSaved={() => {
          setCreating(false);
          load();
        }}
      />
    </Card>
  );
}

export default function Page() {
  return (
    <Suspense>
      <PaperCopiesPage />
    </Suspense>
  );
}
