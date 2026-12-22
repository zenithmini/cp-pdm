"use client";

import { DownloadOutlined } from "@ant-design/icons";
import { App, Button, Modal, Space, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type CamCase, type CamCompare } from "@/lib/api";

export const VERDICT_COLOR: Record<string, string> = { good: "green", issue: "red", unknown: "default" };
const n = (v: unknown) => (v === null || v === undefined || v === "" ? "—" : String(v));

export function Issues({ c }: { c: CamCase }) {
  if (!c.issues || c.issues.total === 0) return <Typography.Text type="secondary">0</Typography.Text>;
  return (
    <Space size={4}>
      {c.issues.total}
      {c.issues.open > 0 && <Tag color="orange">未結 {c.issues.open}</Tag>}
    </Space>
  );
}

export function CompareModal({ ids, onClose }: { ids: number[] | null; onClose: () => void }) {
  const { message } = App.useApp();
  const [data, setData] = useState<CamCompare | null>(null);
  useEffect(() => {
    if (!ids) return;
    setData(null);
    api<CamCompare>(`/api/cam-cases/compare?ids=${ids.join(",")}`)
      .then(setData)
      .catch((e) => message.error((e as Error).message));
  }, [ids, message]);
  return (
    <Modal open={!!ids} title="並排比較" footer={null} onCancel={onClose} width={960} destroyOnClose>
      <Space direction="vertical" style={{ width: "100%" }}>
        <Space>
          <Button icon={<DownloadOutlined />} href={`/api/cam-cases/compare.xlsx?ids=${ids?.join(",") ?? ""}`}>
            匯出 Excel
          </Button>
          <Typography.Text type="secondary">黃底：數值不同</Typography.Text>
        </Space>
        <Table
          size="small"
          rowKey="key"
          pagination={false}
          loading={!data}
          data-testid="cam-compare"
          dataSource={(data?.rows ?? []).filter((r) => r.values.some((v) => v !== null && v !== ""))}
          onRow={(r) => ({ style: r.differs ? { background: "#fff7e0" } : undefined })}
          columns={[
            { title: "項目", dataIndex: "label", width: 160, render: (v, r) => `${v}${r.unit ? `（${r.unit}）` : ""}` },
            ...(data?.cases ?? []).map((c, i) => ({
              title: <Link href={`/cam-cases/${c.id}`}>{`${c.number} ${c.title}`}</Link>,
              key: String(c.id),
              render: (_: unknown, r: CamCompare["rows"][number]) => n(r.values[i]),
            })),
          ]}
        />
      </Space>
    </Modal>
  );
}

