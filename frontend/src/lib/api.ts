// 後端 API 用戶端。所有 /api/* 請求由 Next.js 的 route handler 轉發到後端。

export type Role = "admin" | "engineer" | "viewer";
export type DocType = "model_3d" | "drawing_2d" | "standard" | "form" | "catalog" | "other";
export type DocState = "in_work" | "in_review" | "released" | "obsolete";

export interface UserBrief {
  id: number;
  username: string;
  display_name: string;
}
export interface User extends UserBrief {
  role: Role;
  is_active: boolean;
}
export interface Project {
  id: number;
  code: string;
  name: string;
  description: string;
}
export interface Category {
  id: number;
  name: string;
  parent_id: number | null;
}
export interface Version {
  id: number;
  label: string;
  revision: string;
  iteration: number;
  filename: string;
  content_type: string;
  size: number;
  sha256: string;
  comment: string;
  has_thumbnail: boolean;
  preview_status: string;
  restored_from_id: number | null;
  released_at: string | null;
  released_by: UserBrief | null;
  created_by: UserBrief;
  created_at: string;
}
export interface Doc {
  id: number;
  doc_number: string;
  title: string;
  doc_type: DocType;
  state: DocState;
  description: string;
  attributes: Record<string, string>;
  project: Project | null;
  category: Category | null;
  created_by: UserBrief;
  created_at: string;
  updated_at: string;
  latest_version: Version | null;
  latest_released_version: Version | null;
  parts: PartBrief[];
  checkout: { user: UserBrief; note: string; checked_out_at: string } | null;
}
export interface AuditEntry {
  id: number;
  action: string;
  detail: Record<string, unknown>;
  user: UserBrief | null;
  created_at: string;
}

export const DOC_TYPES: Record<DocType, string> = {
  model_3d: "3D 模型",
  drawing_2d: "2D 圖面",
  standard: "設計規範",
  form: "文書表單",
  catalog: "外購件型錄",
  other: "其他",
};

export const DOC_STATES: Record<DocState, { label: string; color: string }> = {
  in_work: { label: "工作中", color: "blue" },
  in_review: { label: "審核中", color: "orange" },
  released: { label: "已發行", color: "green" },
  obsolete: { label: "作廢", color: "default" },
};

export const ROLES: Record<Role, string> = { admin: "管理員", engineer: "工程師", viewer: "唯讀" };

export const ACTIONS: Record<string, string> = {
  create: "建立",
  update: "修改資料",
  checkout: "簽出",
  checkin: "簽入",
  undo_checkout: "取消簽出",
  force_unlock: "強制解鎖",
  restore: "還原",
  download: "下載",
  preview: "預覽",
  release: "發行",
  revise: "開新版次",
  obsolete: "作廢",
  attach: "掛上文件",
  detach: "移除文件",
};

const TOKEN_KEY = "pdm_token";

export const auth = {
  get token() {
    return typeof window === "undefined" ? null : localStorage.getItem(TOKEN_KEY);
  },
  set(token: string) {
    localStorage.setItem(TOKEN_KEY, token);
  },
  clear() {
    localStorage.removeItem(TOKEN_KEY);
  },
};

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

function detailMessage(body: unknown, status: number): string {
  const detail = (body as { detail?: unknown })?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return detail.map((d) => d.msg).join("；");
  return `請求失敗（${status}）`;
}

export async function api<T>(path: string, init: RequestInit & { json?: unknown } = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (auth.token) headers.set("Authorization", `Bearer ${auth.token}`);
  let body = init.body;
  if (init.json !== undefined) {
    headers.set("Content-Type", "application/json");
    body = JSON.stringify(init.json);
  }
  const res = await fetch(path, { ...init, headers, body });
  if (res.status === 401 && typeof window !== "undefined" && !path.endsWith("/auth/login")) {
    auth.clear();
    window.location.href = "/login";
  }
  const data = res.status === 204 ? null : await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(res.status, detailMessage(data, res.status));
  return data as T;
}

/** 可以直接放在 <a href> 或 <iframe src> 的檔案網址 */
export function fileUrl(docId: number, versionId: number, kind: "download" | "preview" | "thumbnail") {
  const token = encodeURIComponent(auth.token ?? "");
  if (kind === "thumbnail") return `/api/documents/${docId}/versions/${versionId}/thumbnail?access_token=${token}`;
  const inline = kind === "preview" ? "inline=true&" : "";
  return `/api/documents/${docId}/versions/${versionId}/download?${inline}access_token=${token}`;
}

export function formatSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 ** 3) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
}

export function extOf(filename: string) {
  const i = filename.lastIndexOf(".");
  return i < 0 ? "" : filename.slice(i + 1).toLowerCase();
}

// ---------------------------------------------------------------- P2：外購件

export interface Vendor {
  id: number;
  code: string;
  name: string;
  contact: string;
  phone: string;
  email: string;
  website: string;
  notes: string;
  is_active: boolean;
}

export type SpecFieldType = "number" | "text" | "select";
export interface SpecField {
  key: string;
  label: string;
  type: SpecFieldType;
  unit: string;
  options: string[];
}
export interface PartClass {
  id: number;
  name: string;
  description: string;
  spec_fields: SpecField[];
}

export type PartStatus = "active" | "discontinued";
export type PartDocRole = "datasheet" | "model" | "drawing" | "other";

export interface PartBrief {
  id: number;
  part_number: string;
  name: string;
}
export interface Part extends PartBrief {
  manufacturer: string;
  model_no: string;
  part_class: PartClass | null;
  vendor: { id: number; code: string; name: string } | null;
  specs: Record<string, string | number>;
  unit_price: number | null;
  currency: string;
  lead_time_days: number | null;
  status: PartStatus;
  notes: string;
  created_by: UserBrief;
  created_at: string;
  updated_at: string;
  documents: { role: PartDocRole; document: Doc }[];
}

export const PART_STATUS: Record<PartStatus, { label: string; color: string }> = {
  active: { label: "使用中", color: "green" },
  discontinued: { label: "停產／停用", color: "default" },
};

export const PART_DOC_ROLES: Record<PartDocRole, string> = {
  datasheet: "規格書",
  model: "3D 模型",
  drawing: "圖面",
  other: "其他",
};

export const SPEC_TYPES: Record<SpecFieldType, string> = { number: "數字", text: "文字", select: "選項" };

export function formatSpec(field: SpecField, value: string | number | undefined) {
  if (value === undefined || value === null || value === "") return "—";
  return field.unit ? `${value} ${field.unit}` : String(value);
}
