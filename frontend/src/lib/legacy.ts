/** P108 舊系統匯入與封存共用。 */
import { ApiError, auth, type ProjectStatus } from "@/lib/api";

export type LegacyKind = "user" | "project" | "task" | "issue" | "form" | "overtime" | "leave" | "holiday" | "report" | "file" | "pdf" | "other";
export type LegacyAction = "import" | "archive" | "skip" | "";
export type LegacyMode = "" | "trial" | "final";

export interface LegacyCount {
  kind: LegacyKind;
  label: string;
  expected: number;
  total: number;
  ok: boolean;
  import: number;
  archive: number;
  skip: number;
  pending: number;
}
export interface LegacyChange {
  kind: LegacyKind;
  label: string;
  what: "新增" | "修改" | "刪除";
  title: string;
  status: string;
  owner: string;
  at: string;
  legacy_id: string;
  target_type: string;
  target_id: number | null;
}
export interface LegacyBrief {
  id: number;
  name: string;
  purpose: "import" | "check";
  source: "upload" | "mount";
  size: number;
  status: "reading" | "ready" | "importing" | "done" | "failed";
  mode: LegacyMode;
  core_done: boolean;
  message: string;
  progress: number;
  total: number;
  stalled: boolean;
  has_backup: boolean;
  created_at: string;
  finished_at: string | null;
  created_by: string;
  backup_at: string;
}
export interface LegacyImport extends LegacyBrief {
  counts: LegacyCount[];
  problems: Partial<Record<LegacyKind, number>>;
  warnings: string[];
  ignored: Record<string, number>;
  changes: LegacyChange[];
  base_backup_at: string;
  files_failed: number;
  files_waiting: number;
  new_accounts: number;
  blockers?: { trial: string[]; final: string[] };
}
export interface LegacyList {
  items: LegacyBrief[];
  max_upload_mb: number;
  backup_hours: number | null;
}

export interface LegacyUser {
  legacy_id: string;
  name: string;
  old_username: string;
  job_title: string;
  old_role: string;
  old_admin: boolean;
  active: boolean;
  open_tasks: number;
  items: number;
  problem: string;
  notes: string[];
  action: "link" | "create" | "skip";
  user_id: number | null;
  username: string;
  group_id: number | null;
  heir: string;
  suggested: boolean;
  why: string;
  pdm: { id: number; username: string; display_name: string; is_active: boolean; jobs: string[]; needs_job: boolean } | null;
}
export interface LegacyUsers {
  items: LegacyUser[];
  users: { id: number; username: string; display_name: string; is_active: boolean }[];
  jobs: { id: number; name: string }[];
}
export interface LegacyProject {
  legacy_id: string;
  old_code: string;
  name: string;
  status: string;
  stage: string;
  end: string | null;
  owner: string;
  tasks: number;
  done: number;
  forms: number;
  problem: string;
  notes: string[];
  reason: string;
  action: "create" | "merge" | "archive";
  code: string;
  project_id: number | null;
  suggested: boolean;
  closed: boolean;
  old_progress: number | null;
  new_progress: number | null;
  pdm: { id: number; code: string; name: string; status: ProjectStatus } | null;
}
export interface LegacyProjects {
  items: LegacyProject[];
  projects: { id: number; code: string; name: string; status: ProjectStatus }[];
}
export type PdfAction = "import" | "revision" | "existing" | "skip";
export interface LegacyPdf {
  legacy_id: string;
  filename: string;
  old_title: string;
  category: string;
  pages: number | null;
  size: number;
  status: string;
  problem: string;
  result: "" | "done" | "error";
  error: string;
  target_id: number | null;
  action: PdfAction;
  title: string;
  doc_type: "standard" | "catalog" | "form" | "other";
  standard_no: string;
  edition: string;
  maker: string;
  document_id: number | null;
  document: { id: number; number: string; title: string } | null;
  obsolete: boolean;
  confirmed: boolean;
  flags: string[];
  match: { id: number; number: string; title: string; edition?: string } | null;
}
export interface LegacyPdfs {
  items: LegacyPdf[];
  types: Record<string, string>;
  actions: Record<PdfAction, string>;
  flags: Record<string, string>;
}
export interface LegacyRowItem {
  id: number;
  kind: LegacyKind;
  label: string;
  title: string;
  status: string;
  day: string | null;
  owner: string;
  action: LegacyAction;
  reason: string;
  notes: string[];
  error: string;
}
export interface PurgeInfo {
  made: { label: string; count: number }[];
  extra: { table: string; label: string; count: number; samples: string[] }[];
  loose: { table: string; label: string; count: number }[];
}

export interface ArchiveInfo {
  available: boolean;
  trial?: boolean;
  backup_at?: string;
  kinds: { key: LegacyKind; label: string; count: number }[];
  projects?: { id: string; title: string }[];
}
export interface ArchiveItem {
  id: number;
  kind: LegacyKind;
  title: string;
  status: string;
  day: string | null;
  owner: string;
  project: string;
  reason: string;
  /** 已帶入 PDM 的項目，連到 PDM 的頁面 */
  link: string;
}
export interface ArchiveDetail extends ArchiveItem {
  fields: { label: string; value: string }[];
  texts: { label: string; text: string }[];
  sections: { title: string; rows: string[] }[];
  related: ArchiveItem[];
  files: { id: number; name: string; size: number; by: string; at: string }[];
}

export const LEGACY_ACTION: Record<string, { label: string; color: string }> = {
  import: { label: "帶入", color: "green" },
  archive: { label: "封存", color: "blue" },
  skip: { label: "不帶入", color: "default" },
  "": { label: "待整理", color: "orange" },
};

export const busy = (i: LegacyBrief | null | undefined) => !!i && (i.status === "reading" || i.status === "importing") && !i.stalled;

/** 上傳備份檔：用 XMLHttpRequest 才能顯示進度。 */
export function uploadBackup(file: File, purpose: "import" | "check", onProgress: (pct: number) => void): Promise<LegacyImport> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/legacy/imports");
    if (auth.token) xhr.setRequestHeader("Authorization", `Bearer ${auth.token}`);
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(Math.round((e.loaded / e.total) * 100));
    xhr.onload = () => {
      let body: unknown = null;
      try {
        body = JSON.parse(xhr.responseText);
      } catch {
        /* 不是 JSON */
      }
      if (xhr.status < 300 && body) resolve(body as LegacyImport);
      else reject(new ApiError(xhr.status, (body as { detail?: string } | null)?.detail || `上傳失敗（${xhr.status}）`));
    };
    xhr.onerror = () => reject(new ApiError(0, "上傳中斷，請確認網路後重試；檔案很大時可以改放 NAS"));
    const fd = new FormData();
    fd.append("purpose", purpose);
    fd.append("file", file);
    xhr.send(fd);
  });
}
