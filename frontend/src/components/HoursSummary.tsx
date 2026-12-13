"use client";

import { Popover, Table, Typography } from "antd";
import { useEffect, useState } from "react";
import { h } from "@/components/TsBars";
import { api, type TsHours } from "@/lib/api";

/** 文件頁、ECN 頁的累計設計工時（P43）；有工時時可點開看依人員、依類別分佈。 */
export default function HoursSummary({ url, testId }: { url: string; testId?: string }) {
  const [d, setD] = useState<TsHours | null>(null);
  useEffect(() => {
    api<TsHours>(url)
      .then(setD)
      .catch(() => setD(null));
  }, [url]);
  if (!d) return <span>—</span>;
  if (!d.total_hours) return <Typography.Text type="secondary" data-testid={testId}>尚無工時</Typography.Text>;
  const content = (
    <div style={{ display: "flex", gap: 16 }}>
      <Table
        size="small"
        rowKey="user_id"
        pagination={false}
        dataSource={d.users}
        columns={[
          { title: "人員", dataIndex: "display_name", width: 100 },
          { title: "工時", dataIndex: "hours", width: 80, align: "right", render: (v: number) => h(v) },
        ]}
      />
      <Table
        size="small"
        rowKey="activity"
        pagination={false}
        dataSource={d.activities}
        columns={[
          { title: "類別", dataIndex: "activity", width: 90 },
          { title: "工時", dataIndex: "hours", width: 80, align: "right", render: (v: number) => h(v) },
        ]}
      />
    </div>
  );
  return (
    <Popover content={content} title="工時分佈" trigger="click">
      <Typography.Link data-testid={testId}>
        {h(d.total_hours)}（{d.users.length} 人）
      </Typography.Link>
    </Popover>
  );
}
