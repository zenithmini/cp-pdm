"use client";

import { App, Card, Input, Segmented, Select, Space, Table, Tag } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import MyDispositions from "@/components/MyDispositions";
import { api, REVIEW_KINDS, REVIEW_STATUS, type ReviewBrief, type ReviewStatus } from "@/lib/api";

type TabKey = "inbox" | "mine" | "all";
const PAGE_SIZE = 20;

function ReviewList() {
  const router = useRouter();
  const params = useSearchParams();
  const { message } = App.useApp();
  const tab = (params.get("tab") as TabKey) || "all";
  const [status, setStatus] = useState<ReviewStatus | undefined>();
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [data, setData] = useState<{ total: number; items: ReviewBrief[] }>({ total: 0, items: [] });
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      if (tab === "inbox") {
        const items = await api<ReviewBrief[]>("/api/reviews/inbox");
        setData({ total: items.length, items });
      } else {
        const sp = new URLSearchParams({ offset: String((page - 1) * PAGE_SIZE), limit: String(PAGE_SIZE) });
        if (tab === "mine") sp.set("mine", "true");
        if (status) sp.set("status", status);
        if (q) sp.set("q", q);
        setData(await api(`/api/reviews?${sp}`));
      }
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [tab, status, q, page, message]);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <Card title={tab === "inbox" ? "我的待辦" : "審核單"} extra={<Link href="/delegations">代理人設定</Link>}>
      <Space wrap style={{ marginBottom: 16 }}>
        <Segmented
          value={tab}
          onChange={(v) => {
            setPage(1);
            router.push(`/reviews?tab=${v}`);
          }}
          options={[
            { value: "inbox", label: "待我審核" },
            { value: "mine", label: "我送出的" },
            { value: "all", label: "全部" },
          ]}
        />
        {tab !== "inbox" && (
          <>
            <Select
              placeholder="狀態"
              allowClear
              style={{ width: 120 }}
              value={status}
              onChange={(v) => {
                setPage(1);
                setStatus(v);
              }}
              options={Object.entries(REVIEW_STATUS).map(([value, s]) => ({ value, label: s.label }))}
            />
            <Input.Search
              placeholder="搜尋單號、標題"
              allowClear
              style={{ width: 240 }}
              onSearch={(v) => {
                setPage(1);
                setQ(v);
              }}
            />
          </>
        )}
      </Space>
      {tab === "inbox" && <MyDispositions />}
      <Table<ReviewBrief>
        className="pdm-sticky"
        rowKey="id"
        loading={loading}
        dataSource={data.items}
        locale={{ emptyText: tab === "inbox" ? "目前沒有待審核的單" : undefined }}
        onRow={(r) => ({ onClick: () => router.push(`/reviews/${r.id}`), style: { cursor: "pointer" } })}
        pagination={
          tab === "inbox"
            ? false
            : { current: page, pageSize: PAGE_SIZE, total: data.total, onChange: setPage, showTotal: (t) => `共 ${t} 筆` }
        }
        columns={[
          {
            title: "單號",
            dataIndex: "number",
            width: 110,
            render: (v, r) => (
              <Link href={`/reviews/${r.id}`} onClick={(e) => e.stopPropagation()}>
                {v}
              </Link>
            ),
          },
          { title: "類別", dataIndex: "kind", width: 100, render: (k: keyof typeof REVIEW_KINDS) => REVIEW_KINDS[k] },
          {
            title: "標題",
            dataIndex: "title",
            render: (v, r) => (
              <>
                {v}
                {tab === "inbox" && r.status === "returned" && (
                  <Tag color="volcano" style={{ marginLeft: 8 }}>
                    退回修改，請重新送出
                  </Tag>
                )}
                {r.acting_for?.length ? (
                  <Tag color="purple" style={{ marginLeft: 8 }}>
                    代理 {r.acting_for.map((u) => u.display_name).join("、")}
                  </Tag>
                ) : null}
              </>
            ),
          },
          {
            title: "狀態",
            width: 240,
            render: (_, r) => (
              <Space size={4} wrap>
                <Tag color={REVIEW_STATUS[r.status].color}>{REVIEW_STATUS[r.status].label}</Tag>
                {r.current_step_name && <Tag>{r.current_step_name}</Tag>}
                {(r.open_markups ?? 0) > 0 && <Tag color="red">意見 {r.open_markups}</Tag>}
              </Space>
            ),
          },
          { title: "流程", dataIndex: "template_name", width: 120 },
          { title: "送審人", width: 110, render: (_, r) => r.submitted_by.display_name },
          { title: "送審時間", dataIndex: "created_at", width: 150, render: (v) => dayjs(v).format("YYYY-MM-DD HH:mm") },
        ]}
      />
    </Card>
  );
}

export default function ReviewsPage() {
  return (
    <Suspense>
      <ReviewList />
    </Suspense>
  );
}
