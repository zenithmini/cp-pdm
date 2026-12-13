"use client";

import { App, Card, Checkbox, Table, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { api, type DispositionRow } from "@/lib/api";

/** 我的待辦：我負責、還沒完成的 ECN 舊版處置（P44）。沒有時不顯示。 */
export default function MyDispositions() {
  const { message } = App.useApp();
  const [rows, setRows] = useState<DispositionRow[]>([]);
  const load = useCallback(() => {
    api<{ items: DispositionRow[] }>("/api/changes/dispositions/mine")
      .then((r) => setRows(r.items))
      .catch(() => setRows([]));
  }, []);
  useEffect(load, [load]);

  async function done(id: number) {
    try {
      await api(`/api/changes/ecn/dispositions/${id}/done`, { method: "POST", json: { done: true } });
      message.success("已標示完成");
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  if (!rows.length) return null;
  return (
    <Card size="small" title={`我負責的 ECN 舊版處置（${rows.length}）`} style={{ marginBottom: 16 }} data-testid="my-dispositions">
      <Table<DispositionRow>
        size="small"
        rowKey="id"
        pagination={false}
        dataSource={rows}
        columns={[
          { title: "ECN", width: 220, ellipsis: true, render: (_, x) => <Link href={`/changes/ecn/${x.ecn.id}`}>{`${x.ecn.number} ${x.ecn.title}`}</Link> },
          { title: "文件", width: 220, ellipsis: true, render: (_, x) => `${x.document.full_number} ${x.document.title}` },
          { title: "處置", render: (_, x) => `${x.location_label} ${x.qty} → ${x.action_label}` },
          {
            title: "預定完成",
            width: 170,
            render: (_, x) => (
              <span>
                {x.due_date ?? "—"}
                {x.overdue_days > 0 && (
                  <Typography.Text type="danger" style={{ marginLeft: 6 }}>
                    逾期 {x.overdue_days} 天
                  </Typography.Text>
                )}
              </span>
            ),
          },
          {
            title: "完成",
            width: 70,
            render: (_, x) => <Checkbox data-testid={`my-disp-done-${x.id}`} checked={false} onChange={() => done(x.id)} />,
          },
        ]}
      />
    </Card>
  );
}
