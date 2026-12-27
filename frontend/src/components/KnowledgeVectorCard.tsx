"use client";

import { ReloadOutlined } from "@ant-design/icons";
import { App, Button, Card, Descriptions, Table, Tag, Typography } from "antd";
import { useCallback, useEffect, useState } from "react";
import { api, type KnowledgeVectorStatus } from "@/lib/api";

/** AI 設定頁：設計知識搜尋的向量狀態與重建（P86） */
export default function KnowledgeVectorCard({ reloadKey }: { reloadKey?: unknown }) {
  const { message } = App.useApp();
  const [st, setSt] = useState<KnowledgeVectorStatus | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api<KnowledgeVectorStatus>("/api/knowledge/vectors").then(setSt).catch(() => {});
  }, []);
  useEffect(() => {
    load();
  }, [load, reloadKey]);

  async function sync() {
    setBusy(true);
    try {
      const r = await api<{ embedded?: number; removed?: number; pending?: number; queued?: boolean }>("/api/knowledge/vectors/sync", { method: "POST" });
      message.success(r.queued ? "已排入背景處理" : `已建立 ${r.embedded ?? 0} 筆、刪除 ${r.removed ?? 0} 筆${r.pending ? `，還有 ${r.pending} 筆下次處理` : ""}`);
      load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card
      title="設計知識向量（知識搜尋的語意相近）"
      extra={
        <Button icon={<ReloadOutlined />} loading={busy} disabled={!st?.enabled} onClick={sync} data-testid="kv-sync">
          重建知識向量
        </Button>
      }
      data-testid="kv-card"
    >
      {st && (
        <>
          <Descriptions size="small" column={{ xs: 1, md: 4 }}>
            <Descriptions.Item label="狀態">{st.enabled ? <Tag color="green">已開啟</Tag> : <Tag>未開啟</Tag>}</Descriptions.Item>
            <Descriptions.Item label="模型">{st.model}</Descriptions.Item>
            <Descriptions.Item label="已建向量">
              {st.vectors} ／ {st.records} 筆
            </Descriptions.Item>
            <Descriptions.Item label="待更新">{st.pending} 筆</Descriptions.Item>
          </Descriptions>
          <Table
            rowKey="type"
            size="small"
            pagination={false}
            dataSource={st.types}
            columns={[
              { title: "來源", dataIndex: "label" },
              { title: "記錄", dataIndex: "records", align: "right" },
              { title: "已建向量", dataIndex: "vectors", align: "right" },
              { title: "待更新", align: "right", render: (_, x) => (x.blocked ? "不能送外部，只用關鍵字" : x.pending) },
            ]}
          />
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            開啟上方「向量搜尋」後生效；背景每 15 分鐘自動更新有變動的記錄。圖面與文件內容使用全文索引，不在這裡建向量。
          </Typography.Text>
        </>
      )}
    </Card>
  );
}
