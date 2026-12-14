"use client";

import { CheckCircleOutlined, CopyOutlined, DownloadOutlined, PlusOutlined, SaveOutlined, SyncOutlined, UndoOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Checkbox, Descriptions, Empty, Input, Popconfirm, Segmented, Select, Space, Table, Tag, Typography } from "antd";
import { useCallback, useEffect, useMemo, useState } from "react";
import DfaTable from "@/components/DfaTable";
import { DfmProgress, ProcessTags, ResultTag, ReviewStatusTag, SeverityTag, fmtIndex } from "@/components/DfmParts";
import { api, authUrl, DFM_PROCESSES, type DfaAnalysis, type DfmItem, type DfmProcess, type DocDfmState } from "@/lib/api";

type Edit = Pick<DfmItem, "result" | "note" | "countermeasure" | "resolved">;
const FIELDS: (keyof Edit)[] = ["result", "note", "countermeasure", "resolved"];
const PROC_OPTS = Object.entries(DFM_PROCESSES).map(([value, label]) => ({ value, label }));

/** 文件頁「DFM／DFA」分頁（P53）：零件的可製造性檢查，以及組立的可組裝性分析。 */
export default function DocDfm({ docId, editable }: { docId: number; editable: boolean }) {
  const { message } = App.useApp();
  const [st, setSt] = useState<DocDfmState | null>(null);
  const [procs, setProcs] = useState<DfmProcess[]>([]);
  const [edits, setEdits] = useState<Record<number, Edit>>({});
  const [busy, setBusy] = useState("");
  const [dfa, setDfa] = useState<DfaAnalysis | null>(null);
  const [dfaId, setDfaId] = useState<number | null>(null);

  const load = useCallback(async () => {
    const s = await api<DocDfmState>(`/api/documents/${docId}/dfm`);
    setSt(s);
    setProcs(s.review?.processes ?? s.suggested);
    setEdits(Object.fromEntries((s.review?.items ?? []).map((i) => [i.id, { result: i.result, note: i.note, countermeasure: i.countermeasure, resolved: i.resolved }])));
    setDfaId((cur) => (cur && s.dfa.some((x) => x.id === cur) ? cur : (s.dfa[0]?.id ?? null)));
  }, [docId]);
  const loadDfa = useCallback(async () => {
    setDfa(dfaId ? await api<DfaAnalysis>(`/api/dfa/${dfaId}`) : null);
  }, [dfaId]);
  useEffect(() => {
    load().catch((e) => message.error((e as Error).message));
  }, [load, message]);
  useEffect(() => {
    loadDfa().catch((e) => message.error((e as Error).message));
  }, [loadDfa, message]);

  const rv = st?.review ?? null;
  const items = rv?.items ?? [];
  const draft = !!rv && rv.status === "draft" && editable;
  const dirty = items.some((i) => edits[i.id] && FIELDS.some((f) => edits[i.id][f] !== i[f]));
  const groups = useMemo(() => {
    const g: { process: DfmProcess; items: DfmItem[] }[] = [];
    for (const it of items) {
      const last = g[g.length - 1];
      if (last && last.process === it.process) last.items.push(it);
      else g.push({ process: it.process, items: [it] });
    }
    return g;
  }, [items]);
  const set = (id: number, patch: Partial<Edit>) => setEdits((s) => ({ ...s, [id]: { ...s[id], ...patch } }));

  const run = async (key: string, fn: () => Promise<unknown>, ok: string, after?: () => Promise<void>) => {
    setBusy(key);
    try {
      await fn();
      message.success(ok);
      await load();
      await after?.();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy("");
    }
  };
  const save = () =>
    api(`/api/dfm/reviews/${rv!.id}`, { method: "PUT", json: { items: items.map((i) => ({ id: i.id, ...edits[i.id] })) } });

  if (!st) return null;

  const params = st.item?.params ?? {};
  const paramText = Object.entries(params)
    .map(([k, v]) => `${k}=${v}`)
    .join("、");

  const dfmCard = (
    <Card
      size="small"
      title={
        <Space>
          DFM 可製造性檢查
          {rv && <ReviewStatusTag status={rv.status} stale={rv.stale} />}
        </Space>
      }
      extra={rv && <DfmProgress counts={rv.counts} />}
      data-testid="doc-dfm"
    >
      <Descriptions size="small" column={{ xs: 1, md: 3 }} style={{ marginBottom: 12 }}>
        <Descriptions.Item label="料號">{st.item ? st.item.number : <Typography.Text type="secondary">未建立料號</Typography.Text>}</Descriptions.Item>
        <Descriptions.Item label="材質">{st.item?.material || "—"}</Descriptions.Item>
        <Descriptions.Item label={st.item?.family ? `參數（${st.item.family}）` : "參數"}>
          {paramText || <Typography.Text type="secondary">沒有零件族參數，自動判定的項目改為人工判定</Typography.Text>}
        </Descriptions.Item>
      </Descriptions>
      {!rv ? (
        editable ? (
          <Space direction="vertical" style={{ width: "100%" }}>
            <Typography.Text>
              依材質與品名建議的製程：<ProcessTags processes={st.suggested} />，可以調整後開始。
            </Typography.Text>
            <Checkbox.Group options={PROC_OPTS} value={procs} onChange={(v) => setProcs(v as DfmProcess[])} data-testid="doc-dfm-procs" />
            <Button
              type="primary"
              icon={<PlusOutlined />}
              disabled={!procs.length}
              loading={busy === "start"}
              onClick={() => run("start", () => api(`/api/documents/${docId}/dfm`, { method: "POST", json: { processes: procs } }), "已建立 DFM 檢查")}
              data-testid="doc-dfm-start"
            >
              開始 DFM 檢查
            </Button>
          </Space>
        ) : (
          <Empty description="尚未做 DFM 檢查" />
        )
      ) : (
        <Space direction="vertical" size={12} style={{ width: "100%" }}>
          {rv.stale && (
            <Alert
              type="warning"
              showIcon
              message={`文件已有新版本（檢查對應 ${rv.version_label}），請按「重新檢查」更新自動判定後再完成。`}
              data-testid="doc-dfm-stale"
            />
          )}
          <Space wrap>
            <Typography.Text type="secondary">製程：</Typography.Text>
            {draft ? (
              <>
                <Select mode="multiple" style={{ minWidth: 280 }} value={procs} options={PROC_OPTS} onChange={(v) => setProcs(v)} data-testid="doc-dfm-procs-edit" />
                {procs.join() !== rv.processes.join() && (
                  <Button
                    disabled={!procs.length}
                    onClick={() =>
                      run("procs", () => api(`/api/dfm/reviews/${rv.id}/processes`, { method: "PUT", json: { processes: procs } }), "已更新製程")
                    }
                  >
                    套用製程
                  </Button>
                )}
              </>
            ) : (
              <ProcessTags processes={rv.processes} />
            )}
          </Space>
          <Space wrap>
            {draft && (
              <>
                <Button type="primary" icon={<SaveOutlined />} disabled={!dirty} loading={busy === "save"} onClick={() => run("save", save, "已儲存")} data-testid="doc-dfm-save">
                  儲存
                </Button>
                <Button
                  icon={<CheckCircleOutlined />}
                  loading={busy === "complete"}
                  onClick={() =>
                    run(
                      "complete",
                      async () => {
                        if (dirty) await save();
                        await api(`/api/dfm/reviews/${rv.id}/complete`, { method: "POST" });
                      },
                      "DFM 檢查已完成",
                    )
                  }
                  data-testid="doc-dfm-complete"
                >
                  完成檢查
                </Button>
              </>
            )}
            {editable && (
              <Button
                icon={<SyncOutlined />}
                loading={busy === "recheck"}
                onClick={() => run("recheck", () => api(`/api/dfm/reviews/${rv.id}/recheck`, { method: "POST" }), "已重新檢查")}
                data-testid="doc-dfm-recheck"
              >
                重新檢查
              </Button>
            )}
            {rv.status === "completed" && editable && (
              <Button icon={<UndoOutlined />} onClick={() => run("reopen", () => api(`/api/dfm/reviews/${rv.id}/reopen`, { method: "POST" }), "已重新開啟")} data-testid="doc-dfm-reopen">
                重新開啟
              </Button>
            )}
            <Button icon={<DownloadOutlined />} href={authUrl(`/api/dfm/reviews/${rv.id}/export.xlsx`)} data-testid="doc-dfm-export">
              匯出 Excel
            </Button>
            {draft && (
              <Popconfirm title="刪除這份 DFM 檢查？" onConfirm={() => run("del", () => api(`/api/dfm/reviews/${rv.id}`, { method: "DELETE" }), "已刪除")}>
                <Button danger>刪除</Button>
              </Popconfirm>
            )}
            {dirty && <Typography.Text type="warning">有未儲存的變更</Typography.Text>}
          </Space>
          {draft && !!rv.problems?.length && !dirty && (
            <Alert
              type="info"
              showIcon
              message={`完成前還要處理 ${rv.problems.length} 項`}
              description={rv.problems.slice(0, 6).join("；") + (rv.problems.length > 6 ? "…" : "")}
              data-testid="doc-dfm-problems"
            />
          )}
          {groups.map((g) => (
            <div key={g.process}>
              <Typography.Title level={5} style={{ margin: "4px 0 8px" }}>
                {DFM_PROCESSES[g.process]}
              </Typography.Title>
              <Table<DfmItem>
                rowKey="id"
                size="small"
                pagination={false}
                dataSource={g.items}
                tableLayout="fixed"
                columns={[
                  { title: "代號", dataIndex: "code", width: 64 },
                  {
                    title: "檢查項目",
                    render: (_, it) => (
                      <Space direction="vertical" size={2} style={{ width: "100%" }}>
                        <span>
                          {it.title} <SeverityTag severity={it.severity} />
                        </span>
                        {it.guidance && (
                          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                            {it.guidance}
                          </Typography.Text>
                        )}
                        {it.auto_text && (
                          <Tag color={it.auto_result === "ng" ? "red" : it.auto_result === "ok" ? "green" : "default"} style={{ whiteSpace: "normal" }} data-testid={`dfm-auto-${it.code}`}>
                            自動判定：{it.auto_text}
                          </Tag>
                        )}
                      </Space>
                    ),
                  },
                  {
                    title: "判定",
                    width: 230,
                    render: (_, it) =>
                      draft ? (
                        <Segmented
                          size="small"
                          value={edits[it.id]?.result || "none"}
                          options={[
                            { value: "ok", label: "符合" },
                            { value: "ng", label: "不符合" },
                            { value: "na", label: "不適用" },
                            ...(edits[it.id]?.result ? [] : [{ value: "none", label: "未判定", disabled: true }]),
                          ]}
                          onChange={(v) => set(it.id, { result: v as Edit["result"] })}
                          data-testid={`dfm-res-${it.code}`}
                        />
                      ) : (
                        <ResultTag result={it.result} />
                      ),
                  },
                  {
                    title: "改善或說明",
                    width: 320,
                    render: (_, it) => {
                      const e = edits[it.id];
                      if (!e) return null;
                      if (!draft)
                        return (
                          <Space direction="vertical" size={0}>
                            {it.countermeasure && <span>{it.countermeasure}</span>}
                            {it.note && <Typography.Text type="secondary">{it.note}</Typography.Text>}
                            {it.result === "ng" && it.resolved && <Tag color="green">已解決</Tag>}
                          </Space>
                        );
                      if (e.result === "ng")
                        return (
                          <Space direction="vertical" size={4} style={{ width: "100%" }}>
                            <Input.TextArea
                              autoSize={{ minRows: 1, maxRows: 3 }}
                              placeholder="改善方式，或可接受的理由"
                              value={e.countermeasure}
                              onChange={(x) => set(it.id, { countermeasure: x.target.value })}
                              data-testid={`dfm-cm-${it.code}`}
                            />
                            <Checkbox checked={e.resolved} onChange={(x) => set(it.id, { resolved: x.target.checked })} data-testid={`dfm-resolved-${it.code}`}>
                              已解決（已改圖或已確認可接受）
                            </Checkbox>
                          </Space>
                        );
                      return (
                        <Input
                          size="small"
                          placeholder={e.result === "na" ? "不適用的原因（必填）" : "備註"}
                          value={e.note}
                          status={e.result === "na" && !e.note.trim() ? "warning" : undefined}
                          onChange={(x) => set(it.id, { note: x.target.value })}
                          data-testid={`dfm-note-${it.code}`}
                        />
                      );
                    },
                  },
                ]}
              />
            </div>
          ))}
          {rv.completed_by && (
            <Typography.Text type="secondary">
              {rv.completed_by.display_name} 於 {rv.completed_at?.slice(0, 10)} 完成
            </Typography.Text>
          )}
        </Space>
      )}
    </Card>
  );

  const latestDfa = st.dfa[0];
  const dfaCard = (st.has_bom || st.dfa.length > 0) && (
    <Card
      size="small"
      title="DFA 可組裝性分析"
      data-testid="doc-dfa"
      extra={
        <Space>
          {st.dfa.length > 1 && (
            <Select
              size="small"
              style={{ width: 240 }}
              value={dfaId}
              onChange={setDfaId}
              options={st.dfa.map((x) => ({
                value: x.id,
                label: `${x.version_label} 版（${x.status === "completed" ? "已完成" : "填寫中"}）指標 ${fmtIndex(x.totals.index)}`,
              }))}
              data-testid="doc-dfa-pick"
            />
          )}
          {editable && st.has_bom && !latestDfa && (
            <Button
              size="small"
              type="primary"
              icon={<PlusOutlined />}
              loading={busy === "dfa"}
              onClick={() =>
                run("dfa", async () => setDfaId((await api<DfaAnalysis>(`/api/documents/${docId}/dfa`, { method: "POST" })).id), "已從 BOM 建立 DFA 分析")
              }
              data-testid="doc-dfa-new"
            >
              從 BOM 建立 DFA
            </Button>
          )}
          {editable && latestDfa?.stale && (
            <Button
              size="small"
              icon={<CopyOutlined />}
              loading={busy === "dfa"}
              onClick={() =>
                run("dfa", async () => setDfaId((await api<DfaAnalysis>(`/api/dfa/${latestDfa.id}/copy`, { method: "POST" })).id), "已依新版 BOM 複製一份")
              }
              data-testid="doc-dfa-copy"
            >
              依新版 BOM 重新評估
            </Button>
          )}
        </Space>
      }
    >
      {dfa ? (
        <DfaTable a={dfa} editable={editable} onChanged={() => load().then(loadDfa)} />
      ) : (
        <Empty description="尚未做 DFA 分析：依 BOM 第一階逐個子件評估必要性與組裝難度，算出理論最少零件數與 DFA 指標。" />
      )}
    </Card>
  );

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      {st.config.submit_check !== "off" && (
        <Typography.Text type="secondary">
          送審設定：{st.config.submit_check === "block" ? "DFM 檢查未完成或有必須項目不符合時不能送審" : "送審時提示未完成的 DFM 檢查"}
        </Typography.Text>
      )}
      {dfmCard}
      {dfaCard}
    </Space>
  );
}
