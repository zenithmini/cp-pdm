"use client";

import { DownloadOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Input, Select, Space, Tabs, Tag } from "antd";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import ChecklistPanel from "@/components/ChecklistPanel";
import LessonModal from "@/components/LessonModal";
import LessonTable from "@/components/LessonTable";
import { api, DOC_TYPES, LESSON_SEVERITY, LESSON_SOURCES, type Lesson, type LessonList, type LessonSeverity } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

function LessonsPage() {
  const user = useCurrentUser();
  const editable = canEdit(user);
  const search = useSearchParams();
  const { message } = App.useApp();
  const [tab, setTab] = useState(search.get("tab") === "checklists" ? "checklists" : "lessons");
  const [data, setData] = useState<LessonList | null>(null);
  const [tags, setTags] = useState<string[]>([]);
  const [filters, setFilters] = useState<Record<string, string>>({ status: "active" });
  const [q, setQ] = useState(search.get("q") ?? "");
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const [editing, setEditing] = useState<Lesson | null | undefined>(undefined);
  // 知識搜尋統計「找不到資料 → 建立設計經驗」帶進來（P86）
  const newTitle = search.get("new") === "1" ? (search.get("title") ?? "") : undefined;
  useEffect(() => {
    if (newTitle !== undefined && editable) setEditing(null);
  }, [newTitle, editable]);

  const query = useMemo(() => {
    const sp = new URLSearchParams();
    for (const [k, v] of Object.entries(filters)) if (v) sp.set(k, v);
    if (q) sp.set("q", q);
    return sp;
  }, [filters, q]);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const sp = new URLSearchParams(query);
      sp.set("page", String(page));
      setData(await api<LessonList>(`/api/lessons?${sp}`));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [query, page, message]);

  useEffect(() => {
    load();
  }, [load]);
  useEffect(() => {
    api<string[]>("/api/lessons/tags").then(setTags).catch(() => {});
  }, [data]);

  const set = (k: string, v?: string) => {
    setFilters((f) => ({ ...f, [k]: v ?? "" }));
    setPage(1);
  };

  const toggle = async (x: Lesson) => {
    try {
      await api(`/api/lessons/${x.id}/${x.status === "active" ? "archive" : "restore"}`, { method: "POST" });
      message.success(x.status === "active" ? "已封存，送審時不再提示" : "已恢復");
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  };

  const lessonsTab = (
    <>
      <Space wrap style={{ marginBottom: 12 }}>
        <Input.Search
          allowClear
          defaultValue={q}
          placeholder="搜尋標題、內容、編號"
          style={{ width: 240 }}
          onSearch={(v) => {
            setQ(v.trim());
            setPage(1);
          }}
          data-testid="lesson-search"
        />
        <Select
          allowClear
          placeholder="嚴重度"
          style={{ width: 110 }}
          value={filters.severity || undefined}
          onChange={(v) => set("severity", v)}
          options={(Object.keys(LESSON_SEVERITY) as LessonSeverity[]).map((k) => ({ value: k, label: LESSON_SEVERITY[k].label }))}
          data-testid="lesson-severity"
        />
        <Select
          allowClear
          showSearch
          placeholder="標籤"
          style={{ width: 140 }}
          value={filters.tag || undefined}
          onChange={(v) => set("tag", v)}
          options={tags.map((t) => ({ value: t, label: t }))}
        />
        <Select
          allowClear
          placeholder="文件類型"
          style={{ width: 130 }}
          value={filters.doc_type || undefined}
          onChange={(v) => set("doc_type", v)}
          options={Object.entries(DOC_TYPES).map(([value, label]) => ({ value, label }))}
        />
        <Select
          allowClear
          placeholder="來源"
          style={{ width: 120 }}
          value={filters.source_type || undefined}
          onChange={(v) => set("source_type", v)}
          options={Object.entries(LESSON_SOURCES).map(([value, label]) => ({ value, label }))}
        />
        <Select
          style={{ width: 110 }}
          value={filters.status}
          onChange={(v) => set("status", v)}
          options={[
            { value: "active", label: "有效" },
            { value: "archived", label: "已封存" },
            { value: "all", label: "全部" },
          ]}
        />
        <Button icon={<DownloadOutlined />} href={`/api/lessons/export.xlsx?${query}`} data-testid="lesson-export">
          匯出
        </Button>
      </Space>
      {data && (
        <Space style={{ marginBottom: 8 }}>
          <span>共 {data.total} 條</span>
          {(Object.keys(LESSON_SEVERITY) as LessonSeverity[]).map((k) => (
            <Tag key={k} color={LESSON_SEVERITY[k].color}>
              {LESSON_SEVERITY[k].label} {data.counts[k] ?? 0}
            </Tag>
          ))}
        </Space>
      )}
      <LessonTable
        rows={data?.items ?? []}
        loading={loading}
        total={data?.total}
        page={page}
        onPage={setPage}
        onEdit={editable ? setEditing : undefined}
        onToggle={editable ? toggle : undefined}
      />
    </>
  );

  return (
    <Card
      title="設計經驗"
      extra={
        editable &&
        tab === "lessons" && (
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setEditing(null)} data-testid="lesson-new">
            新增經驗
          </Button>
        )
      }
    >
      <Tabs
        activeKey={tab}
        onChange={setTab}
        items={[
          { key: "lessons", label: "經驗條目", children: lessonsTab },
          { key: "checklists", label: "送審檢查表", children: <ChecklistPanel editable={editable} /> },
        ]}
      />
      <LessonModal
        open={editing !== undefined}
        lesson={editing}
        initialTitle={newTitle}
        onClose={() => setEditing(undefined)}
        onSaved={() => {
          setEditing(undefined);
          load();
        }}
      />
    </Card>
  );
}

export default function Page() {
  return (
    <Suspense>
      <LessonsPage />
    </Suspense>
  );
}
