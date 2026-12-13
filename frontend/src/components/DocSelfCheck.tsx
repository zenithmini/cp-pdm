"use client";

import { CheckCircleOutlined, DownloadOutlined, SyncOutlined } from "@ant-design/icons";
import { Alert, App, Button, Empty, Input, Segmented, Space, Table, Tag, Tooltip, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { api, SC_RESULT, SC_STATE, type DocSelfCheckInfo, type ScItem, type ScResult } from "@/lib/api";

type Row = { result: ScResult; note: string };

export function ScStateTag({ state, testid }: { state: string; testid?: string }) {
  const s = SC_STATE[state as keyof typeof SC_STATE];
  if (!s) return null;
  return (
    <Tag color={s.color} style={{ marginInlineEnd: 0 }} data-testid={testid}>
      {s.label}
    </Tag>
  );
}

function ItemText({ text, hint, data }: { text: string; hint: string; data: string }) {
  return (
    <Space direction="vertical" size={0} style={{ width: "100%" }}>
      <span>{text}</span>
      {hint && <Typography.Text type="secondary" style={{ fontSize: 12 }}>{hint}</Typography.Text>}
      {data && (
        <Tag color="blue" style={{ marginTop: 2, whiteSpace: "normal" }}>
          {data}
        </Tag>
      )}
    </Space>
  );
}

/** 文件頁「自檢」分頁：逐項填寫符合／不適用／待修正，完成後才能送審（P39）。 */
export default function DocSelfCheck({ docId, onChanged }: { docId: number; onChanged?: () => void }) {
  const { message } = App.useApp();
  const [info, setInfo] = useState<DocSelfCheckInfo | null>(null);
  const [rows, setRows] = useState<Record<number, Row>>({});
  const [busy, setBusy] = useState("");

  const load = useCallback(async () => {
    const r = await api<DocSelfCheckInfo>(`/api/documents/${docId}/self-check`);
    setInfo(r);
    setRows(Object.fromEntries((r.self_check?.items ?? []).map((i) => [i.id, { result: i.result, note: i.note }])));
  }, [docId]);
  useEffect(() => {
    load().catch((e) => message.error((e as Error).message));
  }, [load, message]);

  const sc = info?.self_check ?? null;
  const dirty = useMemo(
    () => (sc?.items ?? []).some((i) => rows[i.id] && (rows[i.id].result !== i.result || rows[i.id].note !== i.note)),
    [sc, rows],
  );

  const run = async (key: string, fn: () => Promise<unknown>, ok: string) => {
    setBusy(key);
    try {
      await fn();
      message.success(ok);
      await load();
      onChanged?.();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy("");
    }
  };
  const saveRows = () =>
    api(`/api/self-checks/${sc!.id}`, {
      method: "PUT",
      json: { items: Object.entries(rows).map(([id, r]) => ({ id: Number(id), ...r })) },
    });

  if (!info) return null;
  if (!info.enabled) return <Alert type="info" showIcon message="系統未開啟逐份自檢，送審時依送審檢查表勾選。" />;
  if (!sc) {
    if (!info.preview.length) return <Empty description="這份文件沒有適用的自檢項目" />;
    return (
      <Space direction="vertical" style={{ width: "100%" }} data-testid="sc-preview">
        <Alert
          type="warning"
          showIcon
          message={`這份文件有 ${info.preview.length} 項送審前要自檢的項目，尚未開始。`}
          description="送審前每份文件都要完成自檢；項目依送審檢查表與料號資料產生。"
          action={
            info.can_start && (
              <Button
                type="primary"
                loading={busy === "start"}
                onClick={() => run("start", () => api(`/api/documents/${docId}/self-check`, { method: "POST" }), "已開始自檢")}
                data-testid="sc-start"
              >
                開始自檢
              </Button>
            )
          }
        />
        <Table
          rowKey="key"
          size="small"
          pagination={false}
          dataSource={info.preview}
          tableLayout="fixed"
          columns={[
            { title: "檢查表", dataIndex: "group", width: 160 },
            { title: "項目", render: (_, i) => <ItemText {...i} /> },
          ]}
        />
      </Space>
    );
  }

  const editable = !!sc.can_edit && !sc.needs_sync;
  const set = (id: number, patch: Partial<Row>) => setRows((r) => ({ ...r, [id]: { ...r[id], ...patch } }));
  const c = sc.counts;

  return (
    <Space direction="vertical" style={{ width: "100%" }} data-testid="sc-sheet">
      <Space wrap>
        <ScStateTag state={sc.state} testid="sc-state" />
        <Typography.Text type="secondary">
          版本 {sc.version?.label ?? "—"} ・ 符合 {c.ok}、不適用 {c.na}、待修正 {c.fix}、未填 {c.blank}
        </Typography.Text>
        {sc.completed_by && (
          <Typography.Text type="secondary">
            ・ {sc.completed_by.display_name} 於 {sc.completed_at?.slice(0, 16).replace("T", " ")} 完成
          </Typography.Text>
        )}
        {sc.review && (
          <Link href={`/reviews/${sc.review.id}`} data-testid="sc-review-link">
            審核單 {sc.review.number}
          </Link>
        )}
      </Space>
      {sc.needs_sync && (
        <Alert
          type="warning"
          showIcon
          message={sc.stale ? `文件已有新版本 ${sc.latest_version?.label ?? ""}，請更新項目後重新確認。` : "送審檢查表的項目已變更，請更新項目。"}
          action={
            sc.can_sync && (
              <Button
                icon={<SyncOutlined />}
                loading={busy === "sync"}
                onClick={() => run("sync", () => api(`/api/self-checks/${sc.id}/sync`, { method: "POST" }), "已更新項目")}
                data-testid="sc-sync"
              >
                更新項目
              </Button>
            )
          }
        />
      )}
      {c.rejected_open > 0 && (
        <Alert type="error" showIcon message={`審核人打回 ${c.rejected_open} 項，請修改圖面後重新填寫並完成自檢。`} data-testid="sc-rejected" />
      )}
      <Table<ScItem>
        rowKey="id"
        size="small"
        pagination={false}
        dataSource={sc.items}
        tableLayout="fixed"
        scroll={{ x: 1000 }}
        onRow={(i) => ({ style: i.review_status === "rejected" && !rows[i.id]?.result ? { background: "#fff1f0" } : undefined })}
        columns={[
          { title: "檢查表", dataIndex: "group", width: 130 },
          { title: "項目", render: (_, i) => <ItemText {...i} /> },
          {
            title: "判定",
            width: 230,
            render: (_, i) => {
              const r = rows[i.id] ?? { result: "", note: "" };
              return editable ? (
                <Segmented<ScResult>
                  size="small"
                  value={r.result || ("" as ScResult)}
                  onChange={(v) => set(i.id, { result: v })}
                  options={(Object.keys(SC_RESULT) as (keyof typeof SC_RESULT)[]).map((k) => ({ value: k, label: SC_RESULT[k] }))}
                  data-testid={`sc-result-${i.id}`}
                />
              ) : r.result ? (
                <Tag color={r.result === "ok" ? "success" : r.result === "fix" ? "error" : "default"}>{SC_RESULT[r.result as keyof typeof SC_RESULT]}</Tag>
              ) : (
                <Typography.Text type="secondary">未填</Typography.Text>
              );
            },
          },
          {
            title: "備註",
            width: 220,
            render: (_, i) => {
              const r = rows[i.id] ?? { result: "", note: "" };
              return editable ? (
                <Input
                  size="small"
                  value={r.note}
                  status={r.result === "na" && !r.note.trim() ? "warning" : undefined}
                  placeholder={r.result === "na" ? "請寫不適用的原因" : ""}
                  onChange={(e) => set(i.id, { note: e.target.value })}
                  data-testid={`sc-note-${i.id}`}
                />
              ) : (
                r.note
              );
            },
          },
          {
            title: "審核",
            width: 170,
            render: (_, i) =>
              i.review_status ? (
                <Space direction="vertical" size={0}>
                  <span>
                    <Tag color={i.review_status === "accepted" ? "success" : "error"}>{i.review_status === "accepted" ? "確認" : "打回"}</Tag>
                    {i.reviewed_by?.display_name}
                  </span>
                  {i.review_note && <Typography.Text type="danger" style={{ fontSize: 12 }}>{i.review_note}</Typography.Text>}
                  {i.rejected_count > 0 && (
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      累計打回 {i.rejected_count} 次
                    </Typography.Text>
                  )}
                </Space>
              ) : i.rejected_count > 0 ? (
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>累計打回 {i.rejected_count} 次</Typography.Text>
              ) : null,
          },
        ]}
      />
      <Space>
        {editable && (
          <>
            <Button disabled={!dirty} loading={busy === "save"} onClick={() => run("save", saveRows, "已儲存")} data-testid="sc-save">
              儲存
            </Button>
            <Tooltip title="每一項都要是「符合」或「不適用」">
              <Button
                type="primary"
                icon={<CheckCircleOutlined />}
                loading={busy === "complete"}
                onClick={() =>
                  run(
                    "complete",
                    async () => {
                      if (dirty) await saveRows();
                      await api(`/api/self-checks/${sc.id}/complete`, { method: "POST" });
                    },
                    "已完成自檢",
                  )
                }
                data-testid="sc-complete"
              >
                完成自檢
              </Button>
            </Tooltip>
          </>
        )}
        {sc.can_reopen && (
          <Button loading={busy === "reopen"} onClick={() => run("reopen", () => api(`/api/self-checks/${sc.id}/reopen`, { method: "POST" }), "已重新開啟")} data-testid="sc-reopen">
            重新開啟
          </Button>
        )}
        <Button icon={<DownloadOutlined />} href={`/api/self-checks/${sc.id}/export.xlsx`} data-testid="sc-export">
          匯出
        </Button>
      </Space>
    </Space>
  );
}
