"use client";

import { SendOutlined } from "@ant-design/icons";
import { App, Button, Card, Empty, Space, Table, Tag, Tooltip, Typography } from "antd";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { api, DOC_TYPES, TRANSMITTAL_STATUS, type ReissueGroup, type ReissueRow } from "@/lib/api";

/** ECN 的「待重發」：拿到舊版的收件單位，依收件單位開重發的發圖單草稿。 */
export default function ReissueCard({ ecnId, canCreate, refreshKey }: { ecnId: number; canCreate: boolean; refreshKey?: string }) {
  const { message } = App.useApp();
  const router = useRouter();
  const [groups, setGroups] = useState<ReissueGroup[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => setGroups(await api<ReissueGroup[]>(`/api/changes/ecn/${ecnId}/reissue`)), [ecnId]);
  useEffect(() => {
    load().catch((e) => message.error(e.message));
  }, [load, message, refreshKey]);

  async function create(g: ReissueGroup) {
    setBusy(g.key);
    try {
      const t = await api<{ id: number; number: string }>(`/api/changes/ecn/${ecnId}/reissue`, {
        method: "POST",
        json: { group_key: g.key },
      });
      message.success(`已建立發圖單草稿 ${t.number}`);
      router.push(`/transmittals/${t.id}`);
    } catch (e) {
      message.error((e as Error).message);
      setBusy(null);
    }
  }

  if (!groups) return null;
  const pending = groups.filter((g) => g.pending > 0).length;
  return (
    <Card
      title={
        <Space>
          待重發
          {pending > 0 && <Tag color="orange">{pending} 個收件單位</Tag>}
        </Space>
      }
      data-testid="reissue-card"
    >
      {groups.length === 0 ? (
        <Empty description="這些文件沒有發給外部單位的舊版，不需重發" />
      ) : (
        <Space direction="vertical" size={16} style={{ width: "100%" }}>
          <Typography.Text type="secondary">
            以下收件單位先前收到的是舊版次。新版發行後，可依收件單位開發圖單草稿（帶入原目的與最新發行版），確認後再發出。
          </Typography.Text>
          {groups.map((g) => {
            const reason =
              g.ready > 0 ? "" : g.pending === 0 ? "已全部開過重發的發圖單" : "新版次還沒發行，發行後才能重發";
            return (
              <Card
                key={g.key}
                size="small"
                type="inner"
                title={
                  <Space wrap>
                    <span>{g.recipient_name}</span>
                    <Tag>{g.purpose_label}</Tag>
                    {g.reissued.map((t) => (
                      <Link key={t.id} href={`/transmittals/${t.id}`}>
                        {t.number} <Tag color={TRANSMITTAL_STATUS[t.status].color}>{TRANSMITTAL_STATUS[t.status].label}</Tag>
                      </Link>
                    ))}
                  </Space>
                }
                extra={
                  canCreate && (
                    <Tooltip title={reason}>
                      <Button
                        type="primary"
                        size="small"
                        icon={<SendOutlined />}
                        disabled={g.ready === 0}
                        loading={busy === g.key}
                        onClick={() => create(g)}
                      >
                        開發圖單草稿{g.ready > 0 ? `（${g.ready} 份）` : ""}
                      </Button>
                    </Tooltip>
                  )
                }
              >
                <Table<ReissueRow>
                  rowKey={(r) => `${r.document_id}-${r.transmittal_id}`}
                  size="small"
                  pagination={false}
                  dataSource={g.rows}
                  columns={[
                    { title: "文件", render: (_, r) => <Link href={`/documents/${r.document_id}`}>{r.number} {r.title}</Link> },
                    { title: "類型", width: 90, render: (_, r) => DOC_TYPES[r.doc_type] },
                    { title: "原發圖單", render: (_, r) => <Link href={`/transmittals/${r.transmittal_id}`}>{r.transmittal_number}</Link> },
                    { title: "發出版次", dataIndex: "old_revision", width: 90 },
                    { title: "新版次", width: 90, render: (_, r) => r.new_revision ?? "—" },
                    {
                      title: "狀態",
                      width: 120,
                      render: (_, r) =>
                        r.reissued ? (
                          <Tag color="blue">已開重發單</Tag>
                        ) : r.ready ? (
                          <Tag color="orange">待重發</Tag>
                        ) : (
                          <Tag>新版未發行</Tag>
                        ),
                    },
                  ]}
                />
              </Card>
            );
          })}
        </Space>
      )}
    </Card>
  );
}
