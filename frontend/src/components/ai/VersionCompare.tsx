"use client";

import { BoxPlotOutlined, DiffOutlined } from "@ant-design/icons";
import { Alert, Button, Empty, Select, Space, Table, Tag, Typography } from "antd";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, versionText, type BomDiffRow, type ModelInfo, type Version, type VersionDiff } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

const Compare3D = dynamic(() => import("@/components/model3d/Compare3D"), { ssr: false });

const qty = (q?: number, u?: string) => (q === undefined ? "" : `${Number.isInteger(q) ? q : q.toFixed(3).replace(/0+$/, "")} ${u ?? ""}`);

export function DiffView({ diff }: { diff: VersionDiff }) {
  const rows: (BomDiffRow & { kind: "added" | "removed" | "changed" })[] = [
    ...diff.bom.added.map((r) => ({ ...r, kind: "added" as const })),
    ...diff.bom.removed.map((r) => ({ ...r, kind: "removed" as const })),
    ...diff.bom.changed.map((r) => ({ ...r, kind: "changed" as const })),
  ];
  const KIND = { added: { label: "新增", color: "green" }, removed: { label: "刪除", color: "red" }, changed: { label: "數量變更", color: "orange" } };
  return (
    <Space direction="vertical" style={{ width: "100%" }}>
      {diff.from && (
        <Typography.Text>
          檔案：
          {diff.file_changed ? (
            <Tag color="blue">已更新{diff.filename_changed ? `（${diff.from.filename} → ${diff.to.filename}）` : ""}</Tag>
          ) : (
            <Tag>內容相同</Tag>
          )}
        </Typography.Text>
      )}
      {!diff.has_bom ? (
        <Typography.Text type="secondary">兩個版本都沒有 BOM</Typography.Text>
      ) : rows.length === 0 ? (
        <Typography.Text type="secondary">BOM 沒有差異</Typography.Text>
      ) : (
        <Table
          rowKey={(r) => `${r.kind}-${r.number}-${r.name}`}
          size="small"
          pagination={false}
          dataSource={rows}
          columns={[
            { title: "變更", dataIndex: "kind", width: 90, render: (k: keyof typeof KIND) => <Tag color={KIND[k].color}>{KIND[k].label}</Tag> },
            { title: "料號／圖號", dataIndex: "number", width: 160 },
            { title: "名稱", dataIndex: "name" },
            {
              title: "數量",
              width: 180,
              render: (_, r) =>
                r.kind === "changed" ? `${qty(r.from_quantity, r.from_unit)} → ${qty(r.quantity, r.unit)}` : qty(r.quantity, r.unit),
            },
          ]}
        />
      )}
      {diff.new_comments && diff.new_comments.length > 0 && (
        <Typography.Text type="secondary">簽入說明：{diff.new_comments.join("；")}</Typography.Text>
      )}
    </Space>
  );
}

/** 版本比較：選兩個版本，顯示檔案與 BOM 差異（不需要 AI）。 */
export default function VersionCompare({ docId, versions }: { docId: number; versions: Version[] }) {
  // 文件頁傳入的版本是新到舊；預設比較「前一版 → 最新版」
  const byId = [...versions].sort((x, y) => x.id - y.id);
  const latest = byId[byId.length - 1];
  const [to, setTo] = useState<number | undefined>(latest?.id);
  const [from, setFrom] = useState<number | undefined>(byId.length > 1 ? byId[byId.length - 2].id : undefined);
  const [diff, setDiff] = useState<VersionDiff | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [models, setModels] = useState<{ a: ModelInfo; b: ModelInfo } | null>(null);
  const [show3d, setShow3d] = useState(false);
  const user = useCurrentUser();

  useEffect(() => {
    setModels(null);
    if (!from || !to || from === to) return;
    Promise.all([
      api<ModelInfo>(`/api/documents/${docId}/versions/${from}/model`),
      api<ModelInfo>(`/api/documents/${docId}/versions/${to}/model`),
    ])
      .then(([a, b]) => setModels(a.is_model && b.is_model ? { a, b } : null))
      .catch(() => setModels(null));
  }, [docId, from, to]);

  useEffect(() => {
    if (!from || !to) return;
    setError(null);
    api<VersionDiff>(`/api/documents/${docId}/compare?from=${from}&to=${to}`)
      .then(setDiff)
      .catch((e) => setError(e.message));
  }, [docId, from, to]);

  if (versions.length < 2) return <Empty description="只有一個版本，沒有可以比較的對象" />;
  const options = versions.map((v) => ({ value: v.id, label: `${versionText(v)}・${v.filename}` }));
  return (
    <Space direction="vertical" style={{ width: "100%" }}>
      <Space wrap>
        <Select style={{ width: 280 }} value={from} onChange={setFrom} options={options} aria-label="舊版本" />
        <span>→</span>
        <Select style={{ width: 280 }} value={to} onChange={setTo} options={options} aria-label="新版本" />
        {from && to && from !== to && (
          <Link href={`/documents/${docId}/compare?from=${from}&to=${to}`}>
            <Button type="primary" icon={<DiffOutlined />}>
              圖面比對
            </Button>
          </Link>
        )}
        {models && (
          <Button icon={<BoxPlotOutlined />} type={show3d ? "primary" : "default"} onClick={() => setShow3d((x) => !x)} data-testid="m3-compare-btn">
            3D 比對
          </Button>
        )}
      </Space>
      {models && show3d && <Compare3D docId={docId} from={models.a} to={models.b} canMarkup={canEdit(user)} />}
      {error && <Alert type="error" message={error} />}
      {diff && <DiffView diff={diff} />}
    </Space>
  );
}
