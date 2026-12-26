"use client";

import { DownloadOutlined } from "@ant-design/icons";
import { Button, Card, Progress, Table, Tag } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, ASSEMBLY_STATE, authUrl, type MachineAssemblyItem, type MachineAssemblyStatus } from "@/lib/api";
import { gated } from "@/lib/session";

/** 機台頁：應做與已做的組裝紀錄（P75）。 */
function MachineAssembly({ serial }: { serial: string }) {
  const [data, setData] = useState<MachineAssemblyStatus | null>(null);
  useEffect(() => {
    api<MachineAssemblyStatus>(`/api/assembly/machines/${encodeURIComponent(serial)}`)
      .then(setData)
      .catch(() => setData(null));
  }, [serial]);
  const items = data?.items ?? [];
  return (
    <Card
      title={`組裝與出廠檢驗紀錄（${items.length - (data?.missing ?? 0)}/${items.length}）`}
      data-testid="machine-assembly"
      extra={
        <Button size="small" icon={<DownloadOutlined />} href={authUrl(`/api/assembly/machines/${encodeURIComponent(serial)}/export.xlsx`)}>
          匯出 Excel
        </Button>
      }
    >
      <Table<MachineAssemblyItem>
        rowKey={(x) => `${x.document.id}-${x.kind}`}
        size="small"
        pagination={false}
        loading={!data}
        dataSource={items}
        locale={{ emptyText: "這台機台的 BOM 還沒有發行的作業指導書" }}
        columns={[
          {
            title: "種類",
            width: 90,
            render: (_, x) => <Tag color={x.kind === "final_test" ? "purple" : "blue"}>{x.kind_label}</Tag>,
          },
          {
            title: "文件",
            width: 150,
            render: (_, x) => <Link href={`/documents/${x.document.id}?tab=wi&kind=${x.kind}`}>{x.document.full_number}</Link>,
          },
          { title: "名稱", render: (_, x) => x.document.title },
          { title: "作業指導書", width: 150, render: (_, x) => (x.wi ? `${x.wi.number} 第 ${x.wi.rev} 版` : "—") },
          { title: "狀態", width: 100, render: (_, x) => <Tag color={ASSEMBLY_STATE[x.state].color}>{ASSEMBLY_STATE[x.state].label}</Tag> },
          {
            title: "進度",
            width: 160,
            render: (_, x) =>
              x.record ? (
                <Progress
                  size="small"
                  percent={Math.round((100 * x.record.done) / Math.max(1, x.record.step_total))}
                  format={() => `${x.record!.done}/${x.record!.step_total}`}
                  status={x.record.fail ? "exception" : undefined}
                />
              ) : (
                "—"
              ),
          },
          { title: "NG", width: 50, render: (_, x) => (x.record?.fail ? <Tag color="red">{x.record.fail}</Tag> : "") },
          {
            title: "紀錄",
            width: 170,
            render: (_, x) =>
              x.record ? (
                <Link href={`/assembly/records/${x.record.id}`}>
                  {x.record.number}
                  {x.record.completed_at ? ` ${dayjs(x.record.completed_at).format("MM-DD")}` : ""}
                </Link>
              ) : (
                <Link href={`/shop?m=${encodeURIComponent(serial)}`}>到現場平板開始</Link>
              ),
          },
        ]}
      />
    </Card>
  );
}

export default gated("production", MachineAssembly);
