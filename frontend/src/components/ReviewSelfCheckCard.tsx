"use client";

import { CheckOutlined, RollbackOutlined } from "@ant-design/icons";
import { App, Button, Card, Empty, Input, Modal, Space, Table, Tabs, Tag, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { api, SC_RESULT, type ScItem, type ScReviewCard } from "@/lib/api";
import { ScStateTag } from "./DocSelfCheck";

/** 審核單上的「自檢表」：依文件分頁，目前關卡的審核人可以逐項確認或打回（P39）。 */
export default function ReviewSelfCheckCard({ reviewId, refreshKey }: { reviewId: number; refreshKey?: string }) {
  const { message } = App.useApp();
  const [data, setData] = useState<ScReviewCard | null>(null);
  const [rejecting, setRejecting] = useState<{ sid: number; item: ScItem } | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api<ScReviewCard>(`/api/reviews/${reviewId}/self-checks`)
      .then(setData)
      .catch(() => setData(null));
  }, [reviewId]);
  useEffect(load, [load, refreshKey]);

  const review = async (sid: number, item: ScItem, status: "accepted" | "rejected" | "", text = "") => {
    setBusy(true);
    try {
      await api(`/api/self-checks/${sid}/items/${item.id}/review`, { method: "POST", json: { status, note: text } });
      message.success(status === "rejected" ? "已打回，已通知送審人" : status === "accepted" ? "已確認" : "已清除");
      setRejecting(null);
      load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (!data || !data.enabled || !data.items.length) return null;

  return (
    <Card size="small" title="自檢表" style={{ marginBottom: 16 }} data-testid="review-sc">
      <Tabs
        size="small"
        items={data.items.map((r) => {
          const sc = r.self_check;
          return {
            key: String(r.document_id),
            label: (
              <span>
                {r.full_number} <ScStateTag state={r.state} />
              </span>
            ),
            children: !sc ? (
              <Empty description="尚未開始自檢" />
            ) : (
              <Space direction="vertical" style={{ width: "100%" }}>
                <Typography.Text type="secondary">
                  版本 {sc.version?.label} ・ {sc.completed_by ? `${sc.completed_by.display_name} 於 ${sc.completed_at?.slice(0, 16).replace("T", " ")} 完成` : "尚未完成"}
                  {" ・ "}
                  <Link href={`/documents/${r.document_id}?tab=selfcheck`}>到文件頁</Link>
                </Typography.Text>
                <Table<ScItem>
                  rowKey="id"
                  size="small"
                  pagination={false}
                  tableLayout="fixed"
                  dataSource={sc.items}
                  columns={[
                    {
                      title: "項目",
                      render: (_, i) => (
                        <Space direction="vertical" size={0}>
                          <span>{i.text}</span>
                          {i.data && <Typography.Text type="secondary" style={{ fontSize: 12 }}>{i.data}</Typography.Text>}
                        </Space>
                      ),
                    },
                    {
                      title: "判定",
                      width: 80,
                      render: (_, i) =>
                        i.result ? (
                          <Tag color={i.result === "ok" ? "success" : i.result === "fix" ? "error" : "default"}>{SC_RESULT[i.result]}</Tag>
                        ) : (
                          <Typography.Text type="secondary">未填</Typography.Text>
                        ),
                    },
                    { title: "備註", dataIndex: "note", width: 180 },
                    {
                      title: "審核",
                      width: 230,
                      render: (_, i) => (
                        <Space direction="vertical" size={2}>
                          {i.review_status && (
                            <span>
                              <Tag color={i.review_status === "accepted" ? "success" : "error"}>{i.review_status === "accepted" ? "確認" : "打回"}</Tag>
                              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                                {i.reviewed_by?.display_name}
                              </Typography.Text>
                              {i.review_note && <div style={{ fontSize: 12, color: "#cf1322" }}>{i.review_note}</div>}
                            </span>
                          )}
                          {data.can_review && (
                            <Space size={4}>
                              <Button
                                size="small"
                                icon={<CheckOutlined />}
                                disabled={busy || i.review_status === "accepted"}
                                onClick={() => review(sc.id!, i, "accepted")}
                                data-testid={`review-sc-accept-${i.id}`}
                              >
                                確認
                              </Button>
                              <Button
                                size="small"
                                danger
                                icon={<RollbackOutlined />}
                                disabled={busy}
                                onClick={() => {
                                  setNote(i.review_status === "rejected" ? i.review_note : "");
                                  setRejecting({ sid: sc.id!, item: i });
                                }}
                                data-testid={`review-sc-reject-${i.id}`}
                              >
                                打回
                              </Button>
                            </Space>
                          )}
                        </Space>
                      ),
                    },
                  ]}
                />
              </Space>
            ),
          };
        })}
      />
      <Modal
        title={`打回自檢項目：${rejecting?.item.text ?? ""}`}
        open={!!rejecting}
        okText="打回"
        okButtonProps={{ danger: true, disabled: !note.trim(), loading: busy }}
        onOk={() => rejecting && review(rejecting.sid, rejecting.item, "rejected", note)}
        onCancel={() => setRejecting(null)}
        destroyOnHidden
      >
        <Typography.Paragraph type="secondary">送審人會收到通知；退回送審人時，被打回的項目會清空，要重新填寫並完成自檢才能重新送出。</Typography.Paragraph>
        <Input.TextArea rows={3} value={note} onChange={(e) => setNote(e.target.value)} placeholder="例如：軸承座內徑公差未標" data-testid="review-sc-note" />
      </Modal>
    </Card>
  );
}
