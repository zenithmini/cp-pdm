"use client";

import { DownloadOutlined, EllipsisOutlined, ImportOutlined, LoadingOutlined } from "@ant-design/icons";
import { Alert, App, Badge, Button, Card, Dropdown, Grid, Result, Space, Spin, Table, Tabs, Tag, Typography, Upload } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import BackupSource from "@/components/legacy/BackupSource";
import CheckStep from "@/components/legacy/CheckStep";
import PdfStep from "@/components/legacy/PdfStep";
import ProjectsStep from "@/components/legacy/ProjectsStep";
import UsersStep from "@/components/legacy/UsersStep";
import { api, authUrl, formatSize } from "@/lib/api";
import { busy, type LegacyBrief, type LegacyChange, type LegacyImport, type LegacyList } from "@/lib/legacy";
import { useCurrentUser } from "@/lib/session";

const WHAT: Record<string, string> = { 新增: "green", 修改: "blue", 刪除: "red" };
const LINK: Record<string, (id: number) => string> = {
  task: (id) => `/tasks?task=${id}`, project: (id) => `/projects/${id}`, ecr: (id) => `/changes/ecr/${id}`, document: (id) => `/documents/${id}`,
};

/** 切換後檢查：再上傳一次舊系統備份，列出正式匯入後還有誰在舊系統輸入。 */
function AfterCheck({ checks, maxMb, onDone }: { checks: LegacyBrief[]; maxMb: number; onDone: () => void }) {
  const { message } = App.useApp();
  const wide = Grid.useBreakpoint().md;
  const [detail, setDetail] = useState<LegacyImport | null>(null);
  const last = checks[0];
  useEffect(() => {
    if (last && last.status === "ready") api<LegacyImport>(`/api/legacy/imports/${last.id}`).then(setDetail).catch((e) => message.error(e.message));
    else setDetail(null);
  }, [last, message]);
  return (
    <Card size="small" title="切換後檢查" data-testid="legacy-after">
      <Space direction="vertical" size={12} style={{ width: "100%" }}>
        <Typography.Text type="secondary">從舊系統再備份一次並上傳，列出正式匯入之後還有誰在舊系統輸入了什麼。只比對，不會寫入 PDM。</Typography.Text>
        <BackupSource purpose="check" maxMb={maxMb} onDone={onDone} />
        {last?.status === "reading" && <Spin tip="比對中"><div style={{ height: 60 }} /></Spin>}
        {last?.status === "failed" && <Alert type="error" showIcon message={last.message} />}
        {detail &&
          (detail.changes.length === 0 ? (
            <Alert type="success" showIcon message={`${detail.backup_at} 的備份和正式匯入時相同，沒有人再輸入資料`} />
          ) : (
            <>
              <Space style={{ width: "100%", justifyContent: "space-between" }} wrap>
                <Typography.Text strong>
                  正式匯入後，舊系統有 {detail.changes.length} 筆變動（比對 {detail.backup_at} 的備份）
                </Typography.Text>
                <Button size="small" icon={<DownloadOutlined />} href={authUrl(`/api/legacy/imports/${detail.id}/reconcile.xlsx`)}>下載 Excel</Button>
              </Space>
              <Table<LegacyChange>
                rowKey={(c) => `${c.kind}-${c.legacy_id}`}
                size="small"
                dataSource={detail.changes}
                pagination={{ pageSize: 20, hideOnSinglePage: true }}
                scroll={wide ? undefined : { x: 620 }}
                columns={[
                  { title: "變動", width: 70, render: (_, c) => <Tag color={WHAT[c.what]}>{c.what}</Tag> },
                  { title: "類別", width: 100, dataIndex: "label" },
                  { title: "名稱", render: (_, c) => (c.target_id && LINK[c.target_type] ? <Link href={LINK[c.target_type](c.target_id)}>{c.title}</Link> : c.title) },
                  { title: "狀態", width: 90, dataIndex: "status" },
                  { title: "負責人", width: 90, dataIndex: "owner" },
                  { title: "時間", width: 140, dataIndex: "at" },
                ]}
              />
            </>
          ))}
      </Space>
    </Card>
  );
}

export default function LegacyImportPage() {
  const user = useCurrentUser();
  const { message, modal } = App.useApp();
  const [list, setList] = useState<LegacyList | null>(null);
  const [imp, setImp] = useState<LegacyImport | null>(null);
  const [step, setStep] = useState("");
  const wide = Grid.useBreakpoint().md;
  const chosen = useRef(false);

  const load = useCallback(async () => {
    try {
      const r = await api<LegacyList>("/api/legacy/imports");
      const now = r.items.find((i) => i.purpose === "import" && i.mode) ?? r.items.find((i) => i.purpose === "import");
      setImp(now ? await api<LegacyImport>(`/api/legacy/imports/${now.id}`) : null);
      setList(r);
    } catch (e) {
      message.error((e as Error).message);
    }
  }, [message]);
  useEffect(() => {
    if (user.role === "admin") load();
  }, [user.role, load]);

  // 背景讀取或匯入時每 2 秒更新一次
  const running = busy(imp) || !!list?.items.some((i) => i.purpose === "check" && busy(i));
  useEffect(() => {
    if (!running) return;
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, [running, load]);

  // 第一次打開時停在還沒處理完的那一步
  useEffect(() => {
    if (!imp || imp.status === "reading" || imp.status === "failed" || chosen.current) return;
    chosen.current = true;
    setStep(imp.mode ? "check" : imp.problems.user ? "user" : imp.problems.project ? "project" : imp.counts.find((c) => c.kind === "pdf")?.pending ? "pdf" : "check");
  }, [imp]);

  if (user.role !== "admin") return <Result status="403" title="只有管理員可以匯入舊系統資料" />;
  if (!list) return <Spin />;

  const refresh = () => imp && api<LegacyImport>(`/api/legacy/imports/${imp.id}`).then(setImp).catch(() => {});
  const got = (i: LegacyImport) => {
    chosen.current = false;
    setImp(i);
    load();
  };
  const replace = () =>
    modal.confirm({
      title: "換一份備份？",
      content: "會刪除目前讀取的內容與備份檔。確認過的人員、專案與 PDF 整理結果都會保留，新的備份會自動套用。",
      okText: "換一份",
      onOk: async () => {
        try {
          await api(`/api/legacy/imports/${imp!.id}`, { method: "DELETE" });
          chosen.current = false;
          await load();
        } catch (e) {
          message.error((e as Error).message);
        }
      },
    });
  const reread = async () => {
    try {
      setImp(await api<LegacyImport>(`/api/legacy/imports/${imp!.id}/reread`, { method: "POST" }));
    } catch (e) {
      message.error((e as Error).message);
    }
  };
  const applyChoices = async (file: File) => {
    const body = new FormData();
    body.append("file", file);
    try {
      const r = await api<{ applied: Record<string, number>; missing: string[] }>("/api/legacy/choices", { method: "POST", body });
      const text = `已套用：人員 ${r.applied.user}、專案 ${r.applied.project}、PDF ${r.applied.pdf}`;
      if (r.missing.length)
        modal.warning({ title: text, width: 560, content: <><p>有 {r.missing.length} 項在這台主機找不到，請重新選擇：</p><ul style={{ maxHeight: 300, overflow: "auto", paddingInlineStart: 18 }}>{r.missing.map((m) => <li key={m}>{m}</li>)}</ul></> });
      else message.success(text);
      chosen.current = false;
      await load();
    } catch (e) {
      message.error((e as Error).message);
    }
  };
  const choicesUpload = (label: React.ReactNode) => (
    <Upload accept=".json" showUploadList={false} customRequest={({ file }) => applyChoices(file as File)}>{label}</Upload>
  );

  const locked = !!imp && (imp.status !== "ready" || !!imp.mode);
  const pdf = imp?.counts.find((c) => c.kind === "pdf");
  const tab = (label: string, n: number | undefined, color?: string) => (
    <Space size={6}>
      {label}
      {n ? <Badge count={n} overflowCount={999} color={color} /> : null}
    </Space>
  );
  const loaded = imp && imp.status !== "reading" && imp.status !== "failed";

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card
        title={
          <Space wrap>
            舊系統匯入
            {imp?.mode === "trial" && <Tag color="gold" data-testid="legacy-mode">試匯資料</Tag>}
            {imp?.mode === "final" && <Tag color="green" data-testid="legacy-mode">已正式匯入</Tag>}
          </Space>
        }
        extra={
          imp && (
            <Dropdown
              trigger={["click"]}
              menu={{
                items: [
                  { key: "export", label: <a href={authUrl("/api/legacy/choices.json")}>匯出整理結果</a> },
                  ...(!imp.mode && !busy(imp)
                    ? [
                        { key: "import", label: choicesUpload("套用整理結果") },
                        ...(imp.has_backup ? [{ key: "reread", label: "重新讀取備份", onClick: reread }] : []),
                        { key: "replace", label: "換一份備份", onClick: replace },
                      ]
                    : []),
                ],
              }}
            >
              <Button icon={<EllipsisOutlined />} aria-label="更多操作" data-testid="legacy-more" />
            </Dropdown>
          )
        }
      >
        {!imp && (
          <Space direction="vertical" size={12} style={{ width: "100%" }}>
            <Typography.Text>
              把研發課專案管理系統的資料搬進 PDM。先上傳舊系統「立即備份」產生的檔案，再依序確認人員、專案與 PDF；按下試匯或正式匯入之前，不會寫入任何正式資料。
            </Typography.Text>
            <Alert type="info" showIcon message="備份檔含個人資料，只在這裡上傳，不要用電子郵件或聊天軟體傳送。系統不會讀取舊密碼。" />
            <BackupSource purpose="import" maxMb={list.max_upload_mb} onDone={got} />
            {choicesUpload(<Button icon={<ImportOutlined />}>套用測試機匯出的整理結果</Button>)}
          </Space>
        )}
        {imp && (
          <Space direction="vertical" size={8} style={{ width: "100%" }}>
            <Typography.Text type="secondary">
              {imp.name}・{formatSize(imp.size)}
              {imp.backup_at && `・舊系統備份時間 ${imp.backup_at}`}・由 {imp.created_by || "已刪除的帳號"} 於 {dayjs(imp.created_at).format("M/D HH:mm")} 上傳
            </Typography.Text>
            {imp.status === "reading" && !imp.stalled && <Alert type="info" showIcon icon={<LoadingOutlined />} message="讀取備份中，可以離開這一頁" />}
            {imp.status === "reading" && imp.stalled && <Alert type="warning" showIcon message="讀取可能已經中斷" action={<Button size="small" onClick={reread}>重新讀取</Button>} />}
            {imp.status === "failed" && <Alert type="error" showIcon message={imp.message} action={<Button size="small" onClick={replace}>換一份備份</Button>} />}
            {loaded && (
              <Tabs
                tabBarGutter={wide ? undefined : 16}
                activeKey={step || "user"}
                onChange={setStep}
                items={[
                  { key: "user", label: tab(wide ? "1. 人員" : "人員", imp.problems.user), children: <UsersStep key={`${imp.id}-${locked}`} id={imp.id} locked={locked} onChanged={refresh} /> },
                  { key: "project", label: tab(wide ? "2. 專案" : "專案", imp.problems.project), children: <ProjectsStep key={`${imp.id}-${locked}`} id={imp.id} locked={locked} onChanged={refresh} /> },
                  {
                    key: "pdf",
                    label: tab(wide ? "3. PDF 整理" : "PDF", pdf?.pending, "#d48806"),
                    children: <PdfStep key={`${imp.id}-${imp.status}`} id={imp.id} locked={busy(imp) || imp.status === "importing" || !imp.has_backup} imported={!!imp.mode} onChanged={refresh} />,
                  },
                  { key: "check", label: wide ? "4. 總檢查與匯入" : "總檢查", children: <CheckStep imp={imp} onUpdate={(i) => { setImp(i); load(); }} onStep={setStep} /> },
                ]}
                destroyOnHidden
              />
            )}
          </Space>
        )}
      </Card>
      {imp?.mode === "final" && imp.status === "done" && (
        <AfterCheck checks={list.items.filter((i) => i.purpose === "check")} maxMb={list.max_upload_mb} onDone={load} />
      )}
    </Space>
  );
}
