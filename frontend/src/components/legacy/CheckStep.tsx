"use client";

import { CheckCircleFilled, CloseCircleFilled, DownloadOutlined, SearchOutlined } from "@ant-design/icons";
import { Alert, App, Button, Collapse, Descriptions, Drawer, Grid, Input, List, Modal, Popconfirm, Progress, Segmented, Space, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { api, authUrl } from "@/lib/api";
import { busy, LEGACY_ACTION, type LegacyAction, type LegacyCount, type LegacyImport, type LegacyKind, type LegacyRowItem, type PurgeInfo } from "@/lib/legacy";

interface Password {
  username: string;
  display_name: string;
  password: string;
}

/** 某一類的逐筆明細：會怎麼處理、為什麼。 */
function RowsDrawer({ id, kind, label, onClose }: { id: number; kind: LegacyKind | ""; label: string; onClose: () => void }) {
  const { message } = App.useApp();
  const wide = Grid.useBreakpoint().md;
  const [data, setData] = useState<{ total: number; items: LegacyRowItem[]; size: number } | null>(null);
  const [action, setAction] = useState<LegacyAction | "all">("all");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  useEffect(() => {
    const sp = new URLSearchParams({ kind, page: String(page), q });
    if (action !== "all") sp.set("action", action || "pending");
    const t = setTimeout(() => {
      api<{ total: number; items: LegacyRowItem[]; size: number }>(`/api/legacy/imports/${id}/rows?${sp}`).then(setData).catch((e) => message.error(e.message));
    }, 200);
    return () => clearTimeout(t);
  }, [id, kind, action, q, page, message]);
  return (
    <Drawer open onClose={onClose} width={wide ? 900 : "100%"} title={`${label}明細`}>
      <Space wrap style={{ marginBottom: 12 }}>
        <Segmented
          value={action}
          onChange={(v) => { setAction(v as LegacyAction | "all"); setPage(1); }}
          options={[{ value: "all", label: "全部" }, ...(["import", "archive", "skip", ""] as LegacyAction[]).filter((a) => a || kind === "pdf").map((a) => ({ value: a, label: LEGACY_ACTION[a].label }))]}
        />
        <Input allowClear prefix={<SearchOutlined />} placeholder="搜尋" value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} style={{ width: 200 }} />
      </Space>
      <Table<LegacyRowItem>
        rowKey="id"
        size="small"
        loading={!data}
        dataSource={data?.items ?? []}
        pagination={{ current: page, pageSize: data?.size ?? 50, total: data?.total ?? 0, onChange: setPage, showSizeChanger: false, hideOnSinglePage: true }}
        columns={[
          {
            title: "名稱",
            render: (_, r) => (
              <Space direction="vertical" size={0}>
                {r.title}
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>{[r.status, r.owner, r.day].filter(Boolean).join("・")}</Typography.Text>
              </Space>
            ),
          },
          { title: "處理", width: 80, render: (_, r) => <Tag color={LEGACY_ACTION[r.action].color}>{LEGACY_ACTION[r.action].label}</Tag> },
          {
            title: "說明",
            render: (_, r) => (
              <Space direction="vertical" size={0}>
                {r.error && <Typography.Text type="danger">{r.error}</Typography.Text>}
                {[r.reason, ...r.notes].filter(Boolean).map((t) => <Typography.Text type="secondary" key={t}>{t}</Typography.Text>)}
              </Space>
            ),
          },
        ]}
      />
    </Drawer>
  );
}

function PurgeModal({ imp, onClose, onDone }: { imp: LegacyImport; onClose: () => void; onDone: (i: LegacyImport) => void }) {
  const { message } = App.useApp();
  const [info, setInfo] = useState<PurgeInfo | null>(null);
  const [running, setRunning] = useState(false);
  useEffect(() => {
    api<PurgeInfo>(`/api/legacy/imports/${imp.id}/purge`).then(setInfo).catch((e) => { message.error(e.message); onClose(); });
  }, [imp.id, message, onClose]);
  async function run() {
    setRunning(true);
    try {
      onDone(await api<LegacyImport>(`/api/legacy/imports/${imp.id}/purge`, { method: "POST", json: { confirm_extra: true } }));
      message.success("已清除試匯，對應與 PDF 整理結果都還在");
      onClose();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setRunning(false);
    }
  }
  return (
    <Modal open title="清除試匯" onCancel={onClose} onOk={run} okText="清除" okButtonProps={{ danger: true, disabled: !info, loading: running, "data-testid": "legacy-purge-ok" } as never} loading={!info}>
      {info && (
        <Space direction="vertical" size={12} style={{ width: "100%" }}>
          <Typography.Text>會刪除試匯建立的：{info.made.map((m) => `${m.label} ${m.count}`).join("、")}。PDM 原有的資料不變。</Typography.Text>
          {info.extra.length > 0 && (
            <Alert
              type="warning"
              showIcon
              message="試用期間新增、會一起刪除的資料"
              description={info.extra.map((x) => (
                <div key={x.table}>
                  {x.label} {x.count} 筆{x.samples.length ? `：${x.samples.join("、")}${x.count > x.samples.length ? "…" : ""}` : ""}
                </div>
              ))}
            />
          )}
          {info.loose.length > 0 && (
            <Typography.Text type="secondary">
              會保留，但不再屬於試匯的專案：{info.loose.map((x) => `${x.label} ${x.count} 筆`).join("、")}
            </Typography.Text>
          )}
          <Typography.Text type="secondary">試匯時登入或留下紀錄的帳號會停用，下次匯入再啟用；其他試匯帳號刪除。</Typography.Text>
        </Space>
      )}
    </Modal>
  );
}

function PasswordModal({ rows, onClose }: { rows: Password[]; onClose: () => void }) {
  const text = rows.map((r) => `${r.display_name}\t${r.username}\t${r.password}`).join("\n");
  return (
    <Modal open title="臨時密碼" onCancel={onClose} footer={<Button type="primary" onClick={onClose}>已經記下來了</Button>} maskClosable={false} keyboard={false}>
      <Alert type="warning" showIcon message="密碼只在這裡顯示一次，關閉後看不到；再按一次會產生新的，舊的失效" style={{ marginBottom: 12 }} />
      <Table<Password>
        rowKey="username"
        size="small"
        pagination={false}
        dataSource={rows}
        locale={{ emptyText: "所有人都已經改過密碼了" }}
        scroll={{ y: 360 }}
        columns={[
          { title: "姓名", dataIndex: "display_name" },
          { title: "帳號", dataIndex: "username" },
          { title: "臨時密碼", render: (_, r) => <Typography.Text code>{r.password}</Typography.Text> },
        ]}
        data-testid="legacy-passwords"
      />
      {rows.length > 0 && <Typography.Paragraph copyable={{ text }} style={{ marginTop: 12, marginBottom: 0 }}>複製全部，可貼到 Excel</Typography.Paragraph>}
    </Modal>
  );
}

const DAY = [
  "通知同仁停止使用舊系統，在舊系統按「立即備份」",
  "PDM 做一次備份（例行維護或系統狀態可看最近備份時間）",
  "在這一頁換成最新的備份檔，確認沒有要處理的項目，按「正式匯入」",
  "產生臨時密碼發給同仁，請他們登入 PDM 確認自己的工作",
  "停用舊系統：關閉程式與開機自動啟動，備份檔另外保存",
  "隔幾天再從舊系統備份一次，用「切換後檢查」確認沒有人還在用",
];

/** 第四步：總檢查、試匯、清除、正式匯入，與匯入後的處理。 */
export default function CheckStep({ imp, onUpdate, onStep }: { imp: LegacyImport; onUpdate: (i: LegacyImport) => void; onStep: (k: string) => void }) {
  const { message, modal } = App.useApp();
  const wide = Grid.useBreakpoint().md;
  const [rows, setRows] = useState<LegacyCount | null>(null);
  const [purging, setPurging] = useState(false);
  const [passwords, setPasswords] = useState<Password[] | null>(null);
  const [acting, setActing] = useState("");
  const closePurge = useCallback(() => setPurging(false), []);
  const working = busy(imp);
  const pending = imp.counts.find((c) => c.kind === "pdf")?.pending ?? 0;
  const base = `/api/legacy/imports/${imp.id}`;

  async function post(path: string, json?: unknown) {
    setActing(path);
    try {
      onUpdate(await api<LegacyImport>(`${base}${path}`, { method: "POST", json: json ?? {} }));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setActing("");
    }
  }
  const start = (mode: "trial" | "final") => {
    const pdf = pending ? `還有 ${pending} 份 PDF 沒確認，這次不會匯入，之後可以再補。` : "";
    modal.confirm({
      title: mode === "trial" ? "開始試匯？" : "開始正式匯入？",
      content:
        mode === "trial"
          ? `會建立帳號、專案與工作讓同仁試用，不發通知；不滿意可以清除重來。${pdf}`
          : `正式匯入後不能清除，只能靠還原備份退回。每個人會收到一則通知。${pdf}`,
      okText: mode === "trial" ? "開始試匯" : "正式匯入",
      onOk: async () => {
        await post("/start", { mode });
        window.scrollTo({ top: 0, behavior: "smooth" });
      },
    });
  };
  const getPasswords = async () => {
    setActing("pw");
    try {
      setPasswords(await api<Password[]>(`${base}/passwords`, { method: "POST" }));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setActing("");
    }
  };

  const n = (c: LegacyCount, a: "import" | "archive" | "skip" | "pending") => (c[a] ? c[a] : <Typography.Text type="secondary">0</Typography.Text>);
  const verdict = (c: LegacyCount) =>
    c.ok ? <Typography.Text type="success"><CheckCircleFilled /> 相符</Typography.Text> : <Typography.Text type="danger"><CloseCircleFilled /> 不符</Typography.Text>;

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }} data-testid="legacy-check">
      {working && (
        <Alert
          type="info"
          showIcon
          message={imp.message || "匯入中"}
          description={imp.total > 0 && <Progress percent={Math.round((imp.progress / imp.total) * 100)} format={() => `${imp.progress}/${imp.total}`} />}
        />
      )}
      {imp.stalled && (
        <Alert type="warning" showIcon message="超過 30 分鐘沒有進度，可能已經中斷" action={<Button size="small" onClick={() => post("/resume")}>繼續匯入</Button>} />
      )}
      {!working && imp.mode === "" && imp.message && <Alert type="error" showIcon message={imp.message} />}

      {imp.core_done && !working && (
        <Alert
          type={imp.files_failed ? "warning" : "success"}
          showIcon
          message={imp.mode === "final" ? "已正式匯入" : "試匯完成，可以請同仁登入試用"}
          description={
            <Space direction="vertical" size={8}>
              {imp.message && <span>{imp.message}</span>}
              <Space wrap>
                {imp.new_accounts > 0 && <Button onClick={getPasswords} loading={acting === "pw"} data-testid="legacy-password">產生臨時密碼（{imp.new_accounts} 個新帳號）</Button>}
                {(imp.files_failed > 0 || imp.files_waiting > 0) && imp.has_backup && (
                  <Button type="primary" onClick={() => post("/resume")} loading={acting === "/resume"} data-testid="legacy-resume">
                    {imp.files_failed ? `重試失敗的 ${imp.files_failed} 個檔案` : `補匯入 ${imp.files_waiting} 個檔案`}
                  </Button>
                )}
                {imp.mode === "trial" && <Button danger onClick={() => setPurging(true)} data-testid="legacy-purge">清除試匯</Button>}
                <Link href="/projects">查看專案</Link>
                <Link href="/archive">舊系統封存</Link>
              </Space>
              {imp.files_failed > 0 && imp.counts.filter((c) => c.kind === "file" || c.kind === "pdf").map((c) => <a key={c.kind} onClick={() => setRows(c)}>查看{c.label}明細</a>)}
            </Space>
          }
        />
      )}

      {Object.keys(imp.problems).length > 0 && (
        <Alert
          type="error"
          showIcon
          message="還有要先處理的項目"
          description={
            <Space>
              {!!imp.problems.user && <a onClick={() => onStep("user")}>人員 {imp.problems.user} 項</a>}
              {!!imp.problems.project && <a onClick={() => onStep("project")}>專案 {imp.problems.project} 項</a>}
            </Space>
          }
        />
      )}
      {imp.warnings.length > 0 && (
        <Alert type="warning" showIcon message="請留意" description={<ul style={{ margin: 0, paddingInlineStart: 18 }}>{imp.warnings.map((w) => <li key={w}>{w}</li>)}</ul>} />
      )}

      <div>
        <Space style={{ marginBottom: 8, width: "100%", justifyContent: "space-between" }} wrap>
          <Typography.Text strong>對帳：舊系統每一筆都有去處，點一列看明細</Typography.Text>
          <Button size="small" icon={<DownloadOutlined />} href={authUrl(`${base}/reconcile.xlsx`)}>下載對帳 Excel</Button>
        </Space>
        <Table<LegacyCount>
          rowKey="kind"
          size="small"
          pagination={false}
          dataSource={imp.counts}
          onRow={(c) => ({ onClick: () => setRows(c), style: { cursor: "pointer" } })}
          data-testid="legacy-counts"
          columns={!wide ? [
            { title: "類別", render: (_, c) => <a>{c.label}</a> },
            {
              title: "去處",
              render: (_, c) => (["import", "archive", "skip", "pending"] as const).filter((a) => c[a]).map((a) => `${LEGACY_ACTION[a === "pending" ? "" : a].label} ${c[a]}`).join("・") || "—",
            },
            { title: "舊系統", width: 90, render: (_, c) => <Space size={4}>{c.expected}{c.ok ? <CheckCircleFilled style={{ color: "#52c41a" }} /> : <CloseCircleFilled style={{ color: "#cf1322" }} />}</Space> },
          ] : [
            { title: "類別", width: 110, render: (_, c) => <a>{c.label}</a> },
            { title: "舊系統", width: 80, align: "right", dataIndex: "expected" },
            { title: "帶入", width: 70, align: "right", render: (_, c) => n(c, "import") },
            { title: "封存", width: 70, align: "right", render: (_, c) => n(c, "archive") },
            { title: "不帶入", width: 70, align: "right", render: (_, c) => n(c, "skip") },
            { title: "待整理", width: 70, align: "right", render: (_, c) => n(c, "pending") },
            { title: "合計", render: (_, c) => verdict(c) },
          ]}
        />
        {Object.keys(imp.ignored).length > 0 && (
          <Typography.Text type="secondary">
            不帶入 PDM、仍保留在備份檔：{Object.entries(imp.ignored).map(([k, v]) => `${k} ${v} 筆`).join("、")}
          </Typography.Text>
        )}
      </div>

      {imp.blockers && !imp.mode && (
        <Space direction="vertical" size={8} style={{ width: "100%" }}>
          <Space wrap>
            <Button type="primary" disabled={imp.blockers.trial.length > 0} loading={acting === "/start"} onClick={() => start("trial")} data-testid="legacy-trial">試匯</Button>
            <Button disabled={imp.blockers.final.length > 0} loading={acting === "/start"} onClick={() => start("final")} data-testid="legacy-final">正式匯入</Button>
          </Space>
          {[...new Set([...imp.blockers.trial, ...imp.blockers.final])].map((b) => (
            <Typography.Text type="secondary" key={b}>{imp.blockers!.trial.includes(b) ? "" : "正式匯入："}{b}</Typography.Text>
          ))}
        </Space>
      )}
      {imp.mode !== "final" && (
        <Collapse
          size="small"
          items={[{ key: "day", label: "切換當天怎麼做", children: <List size="small" split={false} dataSource={DAY} renderItem={(t, i) => <List.Item style={{ padding: "2px 0" }}>{i + 1}. {t}</List.Item>} /> }]}
        />
      )}
      {imp.has_backup && imp.mode === "final" && !working && (
        <Descriptions size="small" column={1}>
          <Descriptions.Item label="備份檔">
            <Space wrap>
              {imp.source === "upload" ? "含個人資料，30 天後自動刪除；要補匯入 PDF 請在那之前完成" : "放在 NAS，請自行刪除或移到安全的位置"}
              {imp.source === "upload" && (
                <Popconfirm title="刪除備份檔？" description="封存與已匯入的資料不受影響，但不能再補匯入 PDF。" okText="刪除" onConfirm={async () => {
                  try {
                    onUpdate(await api<LegacyImport>(`${base}/backup`, { method: "DELETE" }));
                  } catch (e) {
                    message.error((e as Error).message);
                  }
                }}>
                  <a>現在刪除</a>
                </Popconfirm>
              )}
            </Space>
          </Descriptions.Item>
        </Descriptions>
      )}
      {rows && <RowsDrawer id={imp.id} kind={rows.kind} label={rows.label} onClose={() => setRows(null)} />}
      {purging && <PurgeModal imp={imp} onClose={closePurge} onDone={onUpdate} />}
      {passwords && <PasswordModal rows={passwords} onClose={() => setPasswords(null)} />}
    </Space>
  );
}
