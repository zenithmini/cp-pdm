"use client";

import {
  ArrowLeftOutlined,
  BranchesOutlined,
  CheckCircleOutlined,
  CloudUploadOutlined,
  DiffOutlined,
  DownloadOutlined,
  StopOutlined,
  EditOutlined,
  EyeOutlined,
  FileAddOutlined,
  LockOutlined,
  RollbackOutlined,
  SendOutlined,
  UnlockOutlined,
  ScanOutlined,
} from "@ant-design/icons";
import { Alert, App, Badge, Button, Card, Descriptions, Popconfirm, Space, Spin, Table, Tabs, Tag, Tooltip, Typography } from "antd";
import AskAiButton from "@/components/ai/AskAiButton";
import dayjs from "dayjs";
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import TranslationCard from "@/components/TranslationCard";
import GaugeDocCard from "@/components/GaugeDocCard";
import QualityIssueCard from "@/components/QualityIssueCard";
import HoursSummary from "@/components/HoursSummary";
import BomPanel from "@/components/BomPanel";
import CheckinModal from "@/components/CheckinModal";
import EditDocumentModal from "@/components/EditDocumentModal";
import FileViewer from "@/components/FileViewer";
import SubmitReviewModal from "@/components/SubmitReviewModal";
import DocItemCard from "@/components/DocItemCard";
import CalcSheetPanel from "@/components/CalcSheetPanel";
import DocCalcs from "@/components/DocCalcs";
import DocDesignReviews from "@/components/DocDesignReviews";
import DocInspections from "@/components/DocInspections";
import DocToleranceStacks from "@/components/DocToleranceStacks";
import DocDfm from "@/components/DocDfm";
import DocFmeas from "@/components/DocFmeas";
import DocRequirements from "@/components/DocRequirements";
import DocSelfCheck, { ScStateTag } from "@/components/DocSelfCheck";
import DocLessons from "@/components/DocLessons";
import DocPaperCopies from "@/components/DocPaperCopies";
import DocTasks from "@/components/DocTasks";
import DocMachines from "@/components/DocMachines";
import DocOptions from "@/components/DocOptions";
import DocSpares from "@/components/DocSpares";
import ShipDocDefsTab from "@/components/ShipDocDefs";
import WorkInstructionTab from "@/components/WorkInstructionTab";
import ControlPlanTab from "@/components/ControlPlan";
import CalcPackList from "@/components/CalcPackList";
import DocTransmittals from "@/components/DocTransmittals";
import WhereUsed from "@/components/WhereUsed";
import AiSuggestions from "@/components/ai/AiSuggestions";
import SimilarItems from "@/components/ai/SimilarItems";
import VersionCompare from "@/components/ai/VersionCompare";
import {
  ACTIONS,
  api,
  QC_RESULT,
  type QcResult,
  CAD_STATUS,
  DOC_STATES,
  CONTENT_STATUS,
  WATERMARK_COLORS,
  contentText,
  DOC_TYPES,
  fileUrl,
  formatSize,
  versionText,
  type AuditEntry,
  type Category,
  type Doc,
  type ImpactResult,
  type Project,
  type Version,
} from "@/lib/api";
import type { ModuleKey } from "@/lib/api";
import { Can, can, canEdit, useCurrentUser } from "@/lib/session";
import { useWatermark } from "@/lib/watermark";
import DownloadButton from "@/components/DownloadButton";
import MarkupViewer from "@/components/MarkupViewer";
import ImpactPanel from "@/components/ImpactPanel";
import TitleblockCard from "@/components/TitleblockCard";
import DocAnnotations from "@/components/DocAnnotations";
import DocProtoIssues from "@/components/DocProtoIssues";
import PeriodicReviewCard from "@/components/PeriodicReviewCard";
import PeriodicReviewTag from "@/components/PeriodicReviewTag";

const fmt = (t: string) => dayjs(t).format("YYYY-MM-DD HH:mm");

/** P104：分頁內容屬於別的模組，沒有查看權限就不顯示；沒列到的屬於圖面與文件 */
const TAB_MODULE: Partial<Record<string, ModuleKey>> = {
  calc: "design",
  dr: "release",
  selfcheck: "release",
  qc: "quality",
  ts: "design",
  fmea: "design",
  dfm: "design",
  spares: "service",
  wi: "production",
  cp: "quality",
  "ship-docs": "production",
  "calc-packs": "design",
  requirements: "design",
  impact: "change",
  transmittals: "release",
  prototypes: "quality",
  machines: "production",
  paper: "release",
  lessons: "design",
};

export default function DocumentPage() {
  const { id } = useParams<{ id: string }>();
  const search = useSearchParams();
  const user = useCurrentUser();
  const { message } = App.useApp();
  const [doc, setDoc] = useState<Doc | null>(null);
  const [versions, setVersions] = useState<Version[]>([]);
  const [history, setHistory] = useState<AuditEntry[]>([]);
  // AI 問答的出處連結帶 ?version=&page=，直接預覽到那一頁
  const [previewId, setPreviewId] = useState<number | null>(search.get("version") ? Number(search.get("version")) : null);
  const page = search.get("page") ? Number(search.get("page")) : undefined;
  const [tab, setTab] = useState(search.get("tab") ?? "preview");
  // 沒有查看權限的模組不查詢分頁上的數字
  const see = { design: can(user, "design"), release: can(user, "release"), quality: can(user, "quality") };
  const [calcPending, setCalcPending] = useState(0);
  const loadCalcPending = useCallback(() => {
    if (!see.design) return;
    api<{ pending: number; items: { status: string }[] }>(`/api/documents/${id}/calcs`)
      .then((r) => setCalcPending(r.items.filter((x) => x.status === "pending").length))
      .catch(() => setCalcPending(0));
  }, [id, see.design]);
  useEffect(loadCalcPending, [loadCalcPending]);
  const [drOpen, setDrOpen] = useState(0);
  const loadDrOpen = useCallback(() => {
    if (!see.release) return;
    api<{ open: number }>(`/api/documents/${id}/design-reviews`)
      .then((r) => setDrOpen(r.open))
      .catch(() => setDrOpen(0));
  }, [id, see.release]);
  useEffect(loadDrOpen, [loadDrOpen]);
  const [qcResult, setQcResult] = useState<"" | QcResult>("");
  useEffect(() => {
    if (!see.quality) return;
    api<{ latest_result: "" | QcResult }>(`/api/documents/${id}/inspections`)
      .then((r) => setQcResult(r.latest_result))
      .catch(() => setQcResult(""));
  }, [id, see.quality]);
  const [tsStale, setTsStale] = useState(0);
  const loadTsStale = useCallback(() => {
    if (!see.design) return;
    api<{ stale: number }>(`/api/documents/${id}/tolerance-stacks`)
      .then((r) => setTsStale(r.stale))
      .catch(() => setTsStale(0));
  }, [id, see.design]);
  useEffect(loadTsStale, [loadTsStale]);
  const [fmeaOpenH, setFmeaOpenH] = useState(0);
  const loadFmea = useCallback(() => {
    if (!see.design) return;
    api<{ open_h: number }>(`/api/documents/${id}/fmeas`)
      .then((r) => setFmeaOpenH(r.open_h))
      .catch(() => setFmeaOpenH(0));
  }, [id, see.design]);
  useEffect(loadFmea, [loadFmea]);
  const [reqInfo, setReqInfo] = useState<{ count: number; failed: number }>({ count: 0, failed: 0 });
  useEffect(() => {
    if (!see.design) return;
    api<{ items: unknown[]; failed: number }>(`/api/documents/${id}/requirements`)
      .then((r) => setReqInfo({ count: r.items.length, failed: r.failed }))
      .catch(() => setReqInfo({ count: 0, failed: 0 }));
  }, [id, see.design]);
  const [sc, setSc] = useState<{ enabled: boolean; applicable: boolean; state: string } | null>(null);
  const loadSc = useCallback(() => {
    if (!see.release) return;
    api<{ enabled: boolean; applicable: boolean; state: string }>(`/api/documents/${id}/self-check`)
      .then(setSc)
      .catch(() => setSc(null));
  }, [id, see.release]);
  useEffect(loadSc, [loadSc]);
  const [checkinOpen, setCheckinOpen] = useState(false);
  const [editOpen, setEditOpen] = useState(false);
  const [submitOpen, setSubmitOpen] = useState(false);
  const [projects, setProjects] = useState<Project[]>([]);
  const [categories, setCategories] = useState<Category[]>([]);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    const [d, vs, h] = await Promise.all([
      api<Doc>(`/api/documents/${id}`),
      api<Version[]>(`/api/documents/${id}/versions`),
      api<AuditEntry[]>(`/api/documents/${id}/history`),
    ]);
    setDoc(d);
    setVersions(vs);
    setHistory(h);
    loadCalcPending();
    loadDrOpen();
    loadSc();
  }, [id, loadCalcPending, loadDrOpen, loadSc]);

  useEffect(() => {
    load().catch((e) => message.error(e.message));
    api<Project[]>("/api/projects").then(setProjects);
    api<Category[]>("/api/categories").then(setCategories);
  }, [load, message]);

  async function act(path: string, success: string, json?: unknown) {
    setBusy(true);
    try {
      await api(`/api/documents/${id}/${path}`, { method: "POST", json: json ?? {} });
      message.success(success);
      await load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const wm = useWatermark();

  if (!doc) return <Spin />;

  const latest = doc.latest_version!;
  const preview = versions.find((v) => v.id === previewId) ?? latest;
  const editable = canEdit(user) && doc.state === "in_work";
  const mine = doc.checkout?.user.id === user.id;
  const lockedByOther = !!doc.checkout && !mine;
  const released = doc.latest_released_version;
  const isAdmin = user.role === "admin";

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Link href="/documents">
        <ArrowLeftOutlined /> 回文件庫
      </Link>

      <Card
        title={
          <Space>
            <span>{doc.doc_number}</span>
            <span>{doc.title}</span>
            <Tag>{versionText(latest)}</Tag>
            <Tag color={DOC_STATES[doc.state].color}>{DOC_STATES[doc.state].label}</Tag>
            <PeriodicReviewTag info={doc.periodic_review} onlyAttention />
            {!!doc.open_field_reports && (
              <Link href={`/field-reports?document=${doc.id}&status=open`}>
                <Tag color="red" data-testid="doc-field-reports">
                  現場回報 {doc.open_field_reports} 件未結
                </Tag>
              </Link>
            )}
            {!!doc.paper_recall_count && (
              <Tag color="orange" style={{ cursor: "pointer" }} onClick={() => setTab("paper")} data-testid="doc-paper-recall">
                {doc.paper_recall_count} 份舊版紙本待回收
              </Tag>
            )}
          </Space>
        }
        extra={
          <Space wrap>
            <AskAiButton target={{ type: "document", id: doc.id, title: `${doc.doc_number ?? ""} ${doc.title}`.trim(), versionId: preview?.id }} />
            {editable && !doc.checkout && (
              <Button icon={<LockOutlined />} loading={busy} onClick={() => act("checkout", "已簽出，現在只有你能簽入新版")}>
                簽出
              </Button>
            )}
            {editable && mine && (
              <>
                <Button type="primary" icon={<CloudUploadOutlined />} onClick={() => setCheckinOpen(true)}>
                  簽入新版
                </Button>
                <Popconfirm title="取消簽出？未簽入的修改不會儲存在系統中。" onConfirm={() => act("undo-checkout", "已取消簽出")}>
                  <Button icon={<UnlockOutlined />}>取消簽出</Button>
                </Popconfirm>
              </>
            )}
            {lockedByOther && user.role === "admin" && (
              <Popconfirm title={`強制解除 ${doc.checkout!.user.display_name} 的簽出？`} onConfirm={() => act("undo-checkout", "已強制解鎖")}>
                <Button danger icon={<UnlockOutlined />}>
                  強制解鎖
                </Button>
              </Popconfirm>
            )}
            {editable && !lockedByOther && (
              <Button icon={<EditOutlined />} onClick={() => setEditOpen(true)}>
                編輯資料
              </Button>
            )}
            {canEdit(user) && doc.state === "in_work" && !doc.checkout && doc.active_review?.status === "returned" && (
              <Button type="primary" icon={<SendOutlined />} href={`/reviews/${doc.active_review.id}`}>
                到審核單重新送出
              </Button>
            )}
            {canEdit(user) && doc.state === "in_work" && !doc.checkout && doc.active_review?.status !== "returned" && (
              <Button type="primary" icon={<SendOutlined />} onClick={() => setSubmitOpen(true)}>
                送審
              </Button>
            )}
            {isAdmin && doc.state === "in_work" && !doc.checkout && (
              <Popconfirm
                title={`略過審核，直接發行為 ${latest.revision} 版？`}
                description="供匯入的舊圖使用；一般文件請走送審流程。會記錄在稽核紀錄。"
                onConfirm={() => act("release", `已發行 ${latest.revision} 版`)}
              >
                <Button icon={<CheckCircleOutlined />}>直接發行</Button>
              </Popconfirm>
            )}
            {canEdit(user) && doc.state === "released" && (
              <Popconfirm
                title="開新版次？"
                description={`會以 ${released?.revision} 版內容建立下一個版次，狀態回到工作中。需要留下變更紀錄時，請改用 ECR／ECN。`}
                onConfirm={() => act("revise", "已開新版次")}
              >
                <Button icon={<BranchesOutlined />}>開新版次</Button>
              </Popconfirm>
            )}
            {released && released.id !== latest.id && (
              <DownloadButton docId={doc.id} version={released}>
                下載發行版（{released.revision} 版）
              </DownloadButton>
            )}
            <DownloadButton docId={doc.id} version={latest}>
              下載最新版
            </DownloadButton>
            {isAdmin && doc.state !== "obsolete" && !doc.checkout && (
              <Popconfirm title="作廢這份文件？" description="保留所有歷史，但不能再修改或開新版次" onConfirm={() => act("obsolete", "已作廢")}>
                <Button danger icon={<StopOutlined />}>
                  作廢
                </Button>
              </Popconfirm>
            )}
          </Space>
        }
      >
        {doc.active_review && doc.active_review.status === "returned" ? (
          <Alert
            style={{ marginBottom: 16 }}
            type="warning"
            showIcon
            message={
              <span>
                退回修改中：<Link href={`/reviews/${doc.active_review.id}`}>{doc.active_review.number}</Link>
                在「{doc.active_review.current_step_name}」關卡退回。可以簽出修改，改好簽入後到審核單按「重新送出」。
              </span>
            }
          />
        ) : (
          doc.active_review && (
            <Alert
              style={{ marginBottom: 16 }}
              type="info"
              showIcon
              message={
                <span>
                  審核中：<Link href={`/reviews/${doc.active_review.id}`}>{doc.active_review.number}</Link>
                  ，目前在「{doc.active_review.current_step_name}」關卡（{doc.active_review.submitted_by.display_name} 送審）。審核期間文件鎖定。
                </span>
              }
            />
          )
        )}
        {doc.checkout && (
          <Alert
            style={{ marginBottom: 16 }}
            type={mine ? "warning" : "error"}
            showIcon
            message={`${mine ? "你" : doc.checkout.user.display_name} 於 ${fmt(doc.checkout.checked_out_at)} 簽出這份文件${doc.checkout.note ? `：${doc.checkout.note}` : ""}`}
          />
        )}
        <Descriptions column={{ xs: 1, md: 2, xl: 3 }} size="small">
          <Descriptions.Item label="類型">{DOC_TYPES[doc.doc_type]}</Descriptions.Item>
          <Descriptions.Item label="專案">{doc.project ? `${doc.project.code} ${doc.project.name}` : "—"}</Descriptions.Item>
          <Descriptions.Item label="分類">{doc.category?.name ?? "—"}</Descriptions.Item>
          <Descriptions.Item label="檔案">{latest.filename}</Descriptions.Item>
          <Descriptions.Item label="大小">{formatSize(latest.size)}</Descriptions.Item>
          <Descriptions.Item label="建立">
            {doc.created_by.display_name}・{fmt(doc.created_at)}
          </Descriptions.Item>
          <Descriptions.Item label="最新發行版">
            {released
              ? `${released.full_number}（${released.revision} 版）・${released.released_by?.display_name ?? ""} ${fmt(released.released_at!)}`
              : "尚未發行"}
          </Descriptions.Item>
          {can(user, "timesheet") && (
            <Descriptions.Item label="累計設計工時">
              <HoursSummary url={`/api/documents/${doc.id}/hours`} testId="doc-hours" />
            </Descriptions.Item>
          )}
          {doc.parts.length > 0 && (
            <Descriptions.Item label="使用的外購件" span={2}>
              <Space wrap size={4}>
                {doc.parts.map((p) => (
                  <Link key={p.id} href={`/parts/${p.id}`}>
                    <Tag>
                      {p.part_number} {p.name}
                    </Tag>
                  </Link>
                ))}
              </Space>
            </Descriptions.Item>
          )}
          {doc.description && (
            <Descriptions.Item label="說明" span={3}>
              {doc.description}
            </Descriptions.Item>
          )}
          {Object.entries(doc.attributes).map(([k, v]) => (
            <Descriptions.Item key={k} label={k}>
              {v}
            </Descriptions.Item>
          ))}
        </Descriptions>
      </Card>

      <DocItemCard docId={doc.id} editable={canEdit(user)} refresh={`${doc.state}-${latest.id}-${doc.title}`} />

      <DocTasks docId={doc.id} refresh={`${doc.state}-${latest.id}`} />

      <TranslationCard kind="document" id={doc.id} editable={canEdit(user)} />

      {doc.doc_type === "drawing_2d" && (
        <TitleblockCard
          docId={doc.id}
          canCheck={canEdit(user) && doc.state !== "obsolete"}
          isAdmin={user.role === "admin"}
          refresh={`${latest.id}-${doc.title}-${doc.doc_number}-${latest.content_status}`}
        />
      )}

      {doc.periodic_review && (
        <PeriodicReviewCard
          docId={doc.id}
          editable={canEdit(user)}
          released={doc.state === "released"}
          refresh={`${doc.state}-${latest.id}`}
          onChanged={load}
        />
      )}

      <AiSuggestions
        key={`${latest.id}-${latest.cad?.status ?? ""}`}
        targetType="document"
        targetId={doc.id}
        editable={canEdit(user) && doc.state !== "obsolete" && !lockedByOther}
        onApplied={load}
      />

      <Card>
        <Tabs
          activeKey={tab}
          onChange={setTab}
          items={[
            {
              key: "preview",
              label: `預覽（${versionText(preview)}）`,
              children: (
                <>
                {wm?.enabled && (
                  <div style={{ marginBottom: 8 }}>
                    <Tooltip title="預覽、下載與列印的 PDF 會蓋上這個浮水印">
                      <Tag color={WATERMARK_COLORS[preview.watermark_state]}>浮水印：{wm.labels[preview.watermark_state]}</Tag>
                    </Tooltip>
                  </div>
                )}
                <FileViewer
                  key={preview.id}
                  docId={doc.id}
                  version={preview}
                  page={preview.id === previewId ? page : undefined}
                  isAdmin={isAdmin}
                  onChanged={load}
                />
                </>
              ),
            },
            ...(doc.doc_type === "drawing_2d"
              ? [
                  {
                    key: "annotations",
                    label: "標註檢查",
                    children:
                      tab === "annotations" ? (
                        <DocAnnotations key={latest.id} docId={doc.id} canCheck={canEdit(user) && doc.state !== "obsolete"} />
                      ) : null,
                  },
                ]
              : []),
            doc.doc_type === "calculation"
              ? {
                  key: "calc",
                  label: "計算資料",
                  children:
                    tab === "calc" ? (
                      <CalcSheetPanel doc={doc} editable={editable && !lockedByOther} canLink={canEdit(user, "design")} />
                    ) : null,
                }
              : {
                  key: "calc",
                  label: (
                    <Badge count={calcPending} size="small" offset={[8, -2]}>
                      計算書
                    </Badge>
                  ),
                  children:
                    tab === "calc" ? <DocCalcs docId={doc.id} editable={canEdit(user, "design")} onChanged={loadCalcPending} /> : null,
                },
            {
              key: "dr",
              label: (
                <Badge count={drOpen} size="small" offset={[8, -2]}>
                  設計審查
                </Badge>
              ),
              children: tab === "dr" ? <DocDesignReviews docId={doc.id} canEditUser={canEdit(user, "release")} onChanged={loadDrOpen} /> : null,
            },
            ...(sc?.enabled && sc.applicable
              ? [
                  {
                    key: "selfcheck",
                    label: (
                      <span>
                        自檢 <ScStateTag state={sc.state} testid="doc-sc-tag" />
                      </span>
                    ),
                    children: tab === "selfcheck" ? <DocSelfCheck key={doc.latest_version?.id} docId={doc.id} onChanged={loadSc} /> : null,
                  },
                ]
              : []),
            ...(doc.doc_type === "model_3d" || doc.doc_type === "drawing_2d"
              ? [
                  {
                    key: "qc",
                    label: (
                      <span>
                        檢驗
                        {qcResult && (
                          <Tag color={QC_RESULT[qcResult].color} style={{ marginInlineStart: 6, marginInlineEnd: 0 }} data-testid="doc-qc-tag">
                            {QC_RESULT[qcResult].label}
                          </Tag>
                        )}
                      </span>
                    ),
                    children:
                      tab === "qc" ? (
                        <Space direction="vertical" style={{ width: "100%" }}>
                          <DocInspections docId={doc.id} canCreate={canEdit(user, "quality")} />
                          <QualityIssueCard documentId={doc.id} />
                          <GaugeDocCard documentId={doc.id} />
                        </Space>
                      ) : null,
                  },
                  {
                    key: "ts",
                    label: (
                      <Badge count={tsStale} size="small" offset={[8, -2]} data-testid="doc-ts-badge">
                        公差
                      </Badge>
                    ),
                    children: tab === "ts" ? <DocToleranceStacks docId={doc.id} canCreate={canEdit(user, "design")} /> : null,
                  },
                  {
                    key: "fmea",
                    label: (
                      <Badge count={fmeaOpenH} size="small" offset={[8, -2]} data-testid="doc-fmea-badge">
                        DFMEA
                      </Badge>
                    ),
                    children: tab === "fmea" ? <DocFmeas docId={doc.id} canCreate={canEdit(user, "design")} onChanged={loadFmea} /> : null,
                  },
                  {
                    key: "dfm",
                    label: "DFM／DFA",
                    children: tab === "dfm" ? <DocDfm key={latest.id} docId={doc.id} editable={canEdit(user, "design")} /> : null,
                  },
                ]
              : []),
            ...(doc.doc_type === "model_3d" || doc.doc_type === "drawing_2d"
              ? [
                  {
                    key: "bom",
                    label: "BOM",
                    children: (
                      <BomPanel
                        key={`${latest.id}-${doc.state}-${latest.cad?.status ?? ""}`}
                        docId={doc.id}
                        editable={editable && !lockedByOther}
                        ownFileIsStep={/\.(step|stp)$/i.test(latest.filename)}
                        initialView={search.get("view")}
                        compareLeft={search.get("left") ? Number(search.get("left")) : undefined}
                        compareRight={search.get("right") ? Number(search.get("right")) : undefined}
                      />
                    ),
                  },
                  { key: "where-used", label: "被引用", children: <WhereUsed docId={doc.id} /> },
                  {
                    key: "options",
                    label: "選配",
                    children: tab === "options" ? <DocOptions docId={doc.id} editable={canEdit(user)} /> : null,
                  },
                  {
                    key: "spares",
                    label: "備品",
                    children: tab === "spares" ? <DocSpares docId={doc.id} editable={canEdit(user, "service")} /> : null,
                  },
                  {
                    key: "wi",
                    label: "作業指導書",
                    children: tab === "wi" ? <WorkInstructionTab docId={doc.id} editable={canEdit(user, "production")} /> : null,
                  },
                  {
                    key: "cp",
                    label: "管制計畫",
                    children: tab === "cp" ? <ControlPlanTab docId={doc.id} /> : null,
                  },
                  {
                    key: "ship-docs",
                    label: "隨機文件",
                    children: tab === "ship-docs" ? <ShipDocDefsTab docId={doc.id} editable={canEdit(user, "production")} /> : null,
                  },
                  {
                    key: "calc-packs",
                    label: "計算包",
                    children: tab === "calc-packs" ? <CalcPackList modelId={doc.id} /> : null,
                  },
                ]
              : []),
            ...(reqInfo.count > 0 || tab === "requirements"
              ? [
                  {
                    key: "requirements",
                    label: (
                      <Badge
                        count={reqInfo.count}
                        size="small"
                        offset={[8, -2]}
                        color={reqInfo.failed ? "#cf1322" : "#1677ff"}
                        title={reqInfo.failed ? `${reqInfo.failed} 條不符合` : undefined}
                        data-testid="doc-req-badge"
                      >
                        需求
                      </Badge>
                    ),
                    children: tab === "requirements" ? <DocRequirements docId={doc.id} /> : null,
                  },
                ]
              : []),
            {
              key: "impact",
              label: "變更影響",
              children: tab === "impact" ? <DocImpact docId={doc.id} canRaise={canEdit(user, "change")} /> : null,
            },
            {
              key: "versions",
              label: `版本歷史（${versions.length}）`,
              children: (
                <Table<Version>
                  rowKey="id"
                  size="small"
                  pagination={false}
                  dataSource={versions}
                  columns={[
                    {
                      title: "版本",
                      dataIndex: "label",
                      width: 230,
                      render: (_, r) => (
                        <Space size={4} wrap>
                          {r.id === latest.id ? <Tag color="blue">{versionText(r)}・最新</Tag> : versionText(r)}
                          {r.released_at &&
                            (r.approval ? (
                              <Tooltip
                                title={
                                  <div data-testid="approval-tooltip">
                                    {r.approval.review ? `審核單 ${r.approval.review}` : "管理員直接發行"}
                                    {r.approval.rows.map((a, i) => (
                                      <div key={i}>
                                        {a.role}：{a.name}
                                        {a.proxy ? `（${a.proxy} 代）` : ""} {a.date}
                                      </div>
                                    ))}
                                    {r.qr_token && (
                                      <div style={{ marginTop: 4 }}>
                                        <a href={`/q/${r.qr_token}`} target="_blank" rel="noreferrer" style={{ color: "#91caff" }}>
                                          QR 查詢頁
                                        </a>
                                      </div>
                                    )}
                                  </div>
                                }
                              >
                                <Tag color="green" data-testid="approval-tag">
                                  發行・{r.approval.review ?? "直接發行"}
                                </Tag>
                              </Tooltip>
                            ) : (
                              <Tag color="green">發行</Tag>
                            ))}
                          {r.cad && (
                            <Tooltip title={r.cad.error || r.cad.notes.join("；") || undefined}>
                              <Tag color={CAD_STATUS[r.cad.status].color}>{CAD_STATUS[r.cad.status].label}</Tag>
                            </Tooltip>
                          )}
                          {r.ecn && (
                            <Link href={`/changes/ecn/${r.ecn.id}`}>
                              <Tag color="purple">{r.ecn.number}</Tag>
                            </Link>
                          )}
                          {(r.content_status || r.id === latest.id) && (
                            <Tooltip title="檔案內容（文件庫內容搜尋、規範問答使用）">
                              <Tag color={CONTENT_STATUS[r.content_status]?.color}>{contentText(r)}</Tag>
                            </Tooltip>
                          )}
                        </Space>
                      ),
                    },
                    { title: "檔名", dataIndex: "filename" },
                    { title: "大小", dataIndex: "size", width: 100, render: formatSize },
                    {
                      title: "說明",
                      dataIndex: "comment",
                      render: (c, r) => (
                        <>
                          {c}
                          {r.restored_from_id && <Tag style={{ marginLeft: 8 }}>還原</Tag>}
                        </>
                      ),
                    },
                    { title: "建立者", width: 110, render: (_, r) => r.created_by.display_name },
                    { title: "時間", dataIndex: "created_at", width: 140, render: fmt },
                    {
                      title: "",
                      width: 320,
                      render: (_, r) => (
                        <Space size={0}>
                          <Button
                            type="link"
                            size="small"
                            icon={<EyeOutlined />}
                            onClick={() => {
                              setPreviewId(r.id);
                              setTab("preview");
                            }}
                          >
                            預覽
                          </Button>
                          <DownloadButton type="link" size="small" docId={doc.id} version={r} />
                          {versions.some((v) => v.id < r.id) && (
                            <Link href={`/documents/${doc.id}/compare?to=${r.id}`}>
                              <Button type="link" size="small" icon={<DiffOutlined />}>
                                與前版比對
                              </Button>
                            </Link>
                          )}
                          {isAdmin && r.content_status && r.content_status !== "unsupported" && (r.id === latest.id || r.id === doc.latest_released_version?.id) && (
                            <Popconfirm
                              title="重新抽取這個版本的檔案內容？"
                              description="掃描頁會重新文字辨識，在背景處理"
                              onConfirm={() => act(`versions/${r.id}/content`, "已排入重新辨識")}
                            >
                              <Button type="link" size="small" icon={<ScanOutlined />}>
                                重新辨識
                              </Button>
                            </Popconfirm>
                          )}
                          {editable && !lockedByOther && r.id !== latest.id && (
                            <Popconfirm
                              title={`以 ${versionText(r)} 的內容建立新的工作版本？`}
                              description="不會刪除任何歷史版本"
                              onConfirm={() => act(`versions/${r.id}/restore`, `已還原 ${r.label}`)}
                            >
                              <Button type="link" size="small" icon={<RollbackOutlined />}>
                                還原
                              </Button>
                            </Popconfirm>
                          )}
                        </Space>
                      ),
                    },
                  ]}
                />
              ),
            },
            {
              key: "markups",
              label: "審查意見",
              children:
                tab === "markups" && versions.length > 0 ? (
                  <MarkupViewer
                    docId={doc.id}
                    versions={versions.map((v) => ({ id: v.id, label: v.label }))}
                    defaultVersionId={versions[0].id}
                  />
                ) : null,
            },
            {
              key: "compare",
              label: "版本比較",
              children: <VersionCompare docId={doc.id} versions={versions} />,
            },
            {
              key: "similar",
              label: "相似件",
              children: tab === "similar" ? <SimilarItems kind="document" id={doc.id} /> : null,
            },
            {
              key: "transmittals",
              label: "發圖紀錄",
              children: tab === "transmittals" ? <DocTransmittals docId={doc.id} /> : null,
            },
            {
              key: "prototypes",
              label: "試作問題",
              children: tab === "prototypes" ? <DocProtoIssues docId={doc.id} /> : null,
            },
            {
              key: "machines",
              label: "出貨機台",
              children:
                tab === "machines" ? (
                  <Space direction="vertical" style={{ width: "100%" }}>
                    <Link href={`/precision-tests/templates/${doc.id}`} data-testid="doc-precision-template">
                      出貨精度檢驗範本（本機種）
                    </Link>
                    <Link href={`/preload/specs/${doc.id}`} data-testid="doc-preload-spec">
                      凸輪預壓規格（本機種）
                    </Link>
                    <Link href={`/clamp/specs/${doc.id}`} data-testid="doc-clamp-spec">
                      夾緊器規格（本機種）
                    </Link>
                    <Link href={`/lube/specs/${doc.id}`} data-testid="doc-lube-spec">
                      潤滑點（本機種）
                    </Link>
                    <DocMachines documentId={doc.id} />
                  </Space>
                ) : null,
            },
            {
              key: "paper",
              label: "紙本",
              children: tab === "paper" ? <DocPaperCopies doc={doc} editable={canEdit(user, "release")} onChanged={load} /> : null,
            },
            {
              key: "lessons",
              label: "設計經驗",
              children: tab === "lessons" ? <DocLessons doc={doc} editable={canEdit(user, "design")} /> : null,
            },
            {
              key: "history",
              label: "操作紀錄",
              children: (
                <Table<AuditEntry>
                  rowKey="id"
                  size="small"
                  dataSource={history}
                  pagination={{ pageSize: 20 }}
                  columns={[
                    { title: "時間", dataIndex: "created_at", width: 160, render: fmt },
                    { title: "使用者", width: 120, render: (_, r) => r.user?.display_name ?? "—" },
                    { title: "動作", dataIndex: "action", width: 100, render: (a) => ACTIONS[a] ?? a },
                    {
                      title: "內容",
                      render: (_, r) => (
                        <Typography.Text type="secondary">
                          {Object.entries(r.detail)
                            .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(", ") : v}`)
                            .join("　")}
                        </Typography.Text>
                      ),
                    },
                  ]}
                />
              ),
            },
          ]
            .filter((t) => can(user, TAB_MODULE[t.key]))
            .map((t) => (TAB_MODULE[t.key] ? { ...t, children: <Can module={TAB_MODULE[t.key]}>{t.children}</Can> } : t))}
        />
      </Card>

      <SubmitReviewModal
        open={submitOpen}
        onClose={() => setSubmitOpen(false)}
        docs={[{ id: doc.id, doc_number: doc.doc_number, title: doc.title, doc_type: doc.doc_type, version: versionText(latest) }]}
      />
      <CheckinModal
        doc={doc}
        open={checkinOpen}
        onClose={() => setCheckinOpen(false)}
        onDone={async () => {
          setCheckinOpen(false);
          setPreviewId(null);
          await load();
        }}
      />
      {editOpen && (
        <EditDocumentModal
          doc={doc}
          open
          projects={projects}
          categories={categories}
          onClose={() => setEditOpen(false)}
          onSaved={async () => {
            setEditOpen(false);
            await load();
          }}
        />
      )}
    </Space>
  );
}

/** 文件頁「變更影響」：改這份文件會影響哪些組立、發圖、交付項目與進行中的工作。 */
function DocImpact({ docId, canRaise }: { docId: number; canRaise: boolean }) {
  const [impact, setImpact] = useState<ImpactResult | null>(null);
  useEffect(() => {
    api<ImpactResult>(`/api/documents/${docId}/impact`).then(setImpact);
  }, [docId]);
  if (!impact) return <Spin />;
  return (
    <Space direction="vertical" style={{ width: "100%" }}>
      {canRaise && (
        <Link href={`/changes?new=ecr&doc=${docId}`}>
          <Button icon={<FileAddOutlined />}>對這份文件提出 ECR</Button>
        </Link>
      )}
      <ImpactPanel live={impact} exportHref={() => `/api/documents/${docId}/impact.xlsx`} />
    </Space>
  );
}
